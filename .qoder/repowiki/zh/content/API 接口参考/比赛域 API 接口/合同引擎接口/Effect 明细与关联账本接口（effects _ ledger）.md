# Effect 明细与关联账本接口（effects / ledger）

<cite>
**本文引用的文件**   
- [values.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py)
- [models.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py)
- [presenters.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py)
- [ledger.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/ledger.py)
- [engine.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py)
- [views.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py)
- [urls.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py)
- [api.py](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py)
</cite>

## 目录

1. [章节定位](#章节定位)
2. [接口总览](#接口总览)
3. [Effect 值对象与数值校验](#effect-值对象与数值校验)
4. [ContractFieldEffect 不可变审计语义](#contractfeildeffect-不可变审计语义)
5. [落账并发与行锁语义](#落账并发与行锁语义)
6. [GET contracts/{pk}/effects](#get-contractspkeffects)
7. [GET contracts/{pk}/ledger](#get-contractspkledger)
8. [权限与审计范围](#权限与审计范围)
9. [请求与响应示例](#请求与响应示例)
10. [常见错误与排查建议](#常见错误与排查建议)
11. [排错流程速查](#排错流程速查)

### 章节定位

合同引擎由「插件运行时算子 + 效果值对象 + 落账模型 + 账本重演 + 展示组装」组成。Effect 明细通过 `GET /competitions/{cid}/contracts/{pk}/effects` 暴露，关联账本链通过 `GET /competitions/{cid}/contracts/{pk}/ledger` 暴露；两者都返回以公司为中心的字段落账记录，且对数字字段做统一类型守卫。

需要特别注意的是：URL 中的 `{pk}` 由 Django URL 模板解析为路径参数 `pk`，但完整路由前缀含比赛编号 `cid`，因此实际 REST 地址为：

```text
/competitions/{cid}/contracts/{pk}/effects
/competitions/{cid}/contracts/{pk}/ledger
```

接口注册位置见 [urls.py:10-20](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py#L10-L20)。

[无“节内来源”，因为本节仅作路由约定说明]

### 接口总览

| 接口 | HTTP 方法 | 业务职责 | 主要输出 | 失败典型码 |
|---|---:|---|---|---|
| `GET /competitions/{cid}/contracts/{pk}/effects` | GET | 列出该合同的全部落账效果行，并附带上游重演的前后值 | 二维数组：每行一条 `ContractFieldEffect` | 403、404 |
| `GET /competitions/{cid}/contracts/{pk}/ledger` | GET | 按 `(公司, 字段)` 拼接资金链，并附带四个检查点及依据快照 | `chains` 数组 + `checks` 数组 | 403、404 |

两个接口的视图实现都在同一控制器中：

- 效果接口对应 [ContractEffectsView](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L410-L436)。
- 账本接口对应 [ContractLedgerView](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L438-L460)。

```mermaid
flowchart LR
    Client["客户端"]
    Urls["Django URLs<br/>contracts/urls.py"]
    Views["合同视图<br/>views.py"]
    Ledger["账本与重演<br/>ledger.py"]
    Engine["落账引擎<br/>engine.py"]
    Models["合同与效果模型<br/>models.py"]
    Values["Effect 值与校验<br/>values.py"]

    Client --> Urls
    Urls --> Views
    Views --> Ledger
    Views --> Values
    Views --> Engine
    Ledger --> Models
    Values --> Models
```

**图示来源**
- [urls.py:10-20](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py#L10-L20)
- [views.py:410-460](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L410-L460)
- [engine.py:546-624](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L546-L624)
- [values.py:1-15](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L1-L15)
- [models.py:150-195](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L150-L195)

### Effect 值对象与数值校验

#### 三个操作符的公共入口

`values.py` 是 Effect 层唯一的事实入口：

- `ops.add / ops.sub / ops.set` 定义在插件运行时 API 中，Effect 值对象只是包装器，最终计算全部委托给 `plugins_runtime.ops.apply`。
- `effect_after(before, op, value)` 是对 `ops.apply` 的薄封装，使合同引擎不直接感知插件包内部结构，只关心 `before` → `after` 的结果。
- `op` 的三个合法值是 `ADD`、`SUB`、`SET`；对应的中文名标签通过 `ops.label(...)` 生成，也同步到 `ContractFieldEffect.Op.choices` 中。

这意味着新增操作符时只需修改一处插件运行时逻辑，Model 和引擎会自动使用新标签。

**节内来源**
- [values.py:38-42](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L38-L42)
- [models.py:158-167](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L158-L167)
- [api.py:16-29](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L16-L29)

#### numeric_effect 写入校验规则

`ensure_numeric_effect(field_type, op, value, field_label)` 针对 NUMBER 类型字段执行防御性校验，核心约束如下：

| 场景 | 行为 |
|---|---|
| 非 NUMBER 字段 | 直接放行，不校验 |
| `op == SET` 且 `value is None` | 视为清空，允许 |
| `value` 是布尔值 | 抛 `ContractError`，拒绝静默把 `True` 当作 1 |
| `value` 是容器类型 | 字典、列表、元组、集合一律拒绝 |
| 无法转换为 `Decimal` | 抛 `ContractError` |
| 转换后不是有限数字 | 抛 `ContractError`，拒绝 `nan`、`inf` |

该函数的设计目标是防止前端传参异常被数据库或后续算术运算静默吞掉，例如把字符串 `'abc'` 写进数字字段变成 0。

**节内来源**
- [values.py:20-36](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L20-L36)

#### resolve_effect_company 的公司/角色映射

`resolve_effect_company(effect, companies)` 负责把效果中保存的原始公司标识转成公司对象。它同时接受两种写法：

1. `effect.company` 已经是参与方角色的键，则从传入的公司字典中取对应条目；
2. 否则遍历公司字典的值，用公司 `name` 匹配；
3. 两者都不命中时抛出 `ContractError`，消息中包含原始公司标识。

这种双写法的目的是兼容历史数据：旧落账可能存公司名，新落账可能存角色键，而展示侧希望二者都能还原出 `companyName`、`companyId` 等可读信息。

**节内来源**
- [values.py:10-18](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L10-L18)

### ContractFieldEffect 不可变审计语义

#### 一行落账是一个事实单元

`ContractFieldEffect` 表示一次成功的字段落账结果，而不是待处理任务。它的字段设计体现了“可回溯”的审计目标：

| 字段 | 含义 |
|---|---|
| `id` | 主键，供链路节点定位 |
| `contract` | 所属合同，级联删除 |
| `company` | 落账归属公司，受保护关联 |
| `region` | 区域字段的归属区域，可为空 |
| `field_key` | 字段键 |
| `op` | 操作：`ADD` / `SUB` / `SET` |
| `value_raw` | 本次落账写入的效果值 |
| `before_raw` | 落账前该字段的快照 |
| `after_raw` | 落账后该字段的快照 |
| `round_no` | 轮次 |
| `created_at` | 落账时间，用于同轮内的稳定排序 |

#### 回滚 = 逆序重放

落账本身是幂等的纯函数应用：新的 `after` 由 `apply(before, op, value)` 计算，不依赖外部状态。因此在回滚时不需要维护反向增量表，只要按创建顺序重新运行一遍即可。修改合同的流程会把旧轮次的效果保留在数据库中而不删除，新内容通过后 `round_no` +1 建立新一轮，从而形成“旧链仍可用于回溯，新链继续向前延伸”的双轨结构。

`round_no` 还用于筛选当前生效轮次：只有 `round_no == contract.round_no` 的行为才被视为 ACTIVE，其余标记为 ROLLED_BACK。

**节内来源**
- [models.py:151-198](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L151-L198)
- [ledger.py:178-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/ledger.py#L178-L190)

#### 不可变语义在 ORM 层面强制执行

`ContractFieldEffect.save()` 在已有主键时抛出 `ValueError`，`delete()` 也禁止删除。这是一种自描述式的防御实现：即使未来有人通过 admin 或 ORM 绕过业务层，也会得到明确的 Python 异常而不是无声的数据篡改。这也解释了为什么查询接口可以直接按 `id` 做精确引用——它一定是历史事实而非可变缓存。

**节内来源**
- [models.py:185-191](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L185-L191)

### 落账并发与行锁语义

这一部分描述的是 effects / ledger 背后的落账安全边界。读者在阅读接口文档时需明确一点：**`/contracts/{pk}/effects` 只提供可见的历史记录，真正修改 CompanyFieldValue 的操作发生在落账阶段**，因此接口本身的幂等性并不足以防止并发落账导致的更新丢失；真正的防护集中在引擎层的 `apply_effects` 与 `rollback_round`。

#### 单事务内的行锁策略

`apply_effects(contract, effects, *, source, operator, basis=None)` 在逐条处理效果之前，会先收集本轮落账涉及的所有公司 ID，再通过 `_lock_company_field_rows` 对这些公司的 `CompanyFieldValue` 行加 `select_for_update` 锁：

- 如果交易未落在比赛库连接上，或 `in_atomic_block` 为假（例如单元测试直接调用），则跳过显式加锁；此时仍受数据库唯一约束兜底。
- 加了锁之后，同一笔事务内的每条效果都会先读 `before`，再经 `effect_after` 计算 `after`，然后写入实体字段并落一条 `ContractFieldEffect`。

关键点是：**两份合同若并发落账到同一 `(公司, 字段)`，由于第一份事务已持有该行锁，第二份事务必须等待，读到的是同一个 `before`，因此不会出现“两张表都读到旧值然后各自写回新版本”的丢失更新**。手工写入与股票结算路径此前已有 CAS/行锁，而常规合同落账路径在加入此行锁后才补齐了这一短板。

#### rollback_round 的行锁与冻结检查

`rollback_round(contract, *, operator, round_no=None)` 的逻辑分为三段，其中两段与上面的行锁直接相关：

1. **冻结检查**。先从本轮效果的 `company_id` 集合出发（忽略区域字段效果），调用 `expire_stale_freezes()` 清理过期冻结，然后查询是否存在尚未解冻的 `ContractFreeze` 记录，并且其 `contract` 不是当前合同自身：
   - 若是，说明其他合同正在进行修改，资源处于冻结状态，此时不允许回滚改写字段；
   - 报错信息形如 `其他合同正在修改（合同 {unified_number 或 id}），资源冻结中，不能回滚本合同`。
   - 之所以排除 `contract=contract` 自身，是因为“修改 = 回滚 + 重做”流程需要先解冻并重落账，否则会把自己冻住。
2. **同行锁**。冻结检查通过之后，再以同样的 company ID 集合调用 `_lock_company_field_rows`，保证回滚读-改-写的串行化，与 `apply_effects` 完全同口径。
3. **逆序重放**。按 `created_at` 倒序取出本轮效果，分别按区域字段/普通字段走不同的逆运算：区域字段通过 `ops.inverse_apply` 求逆并写回区域值；普通字段同样用 `ops.inverse_apply` 得到逆操作后的值，再写回实体字段并记 `CONTRACT_ROLLBACK` 源日志。随后调用 `recompute_contract_companies` 重算公式，补录合同额外刷新财年快照。

综合来看，“并发落账同一 (公司, 字段)”和“并发回滚被其他合同冻结的字段”这两类冲突都由数据库行锁解决；而“别的合同正在修改时能否回滚我”这层跨合同语义，则由 `ContractFreeze` 显式拦截。理解这三条规则，对于解释“为何某些落账看似失效”以及“为何回滚报‘资源冻结’”非常有用。

**节内来源**
- [engine.py:532-545](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L532-L545)
- [engine.py:546-624](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L546-L624)
- [engine.py:625-670](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L625-L670)

### GET contracts/{pk}/effects

#### 控制流

```mermaid
sequenceDiagram
    participant C as "客户端"
    participant V as "ContractEffectsView"
    participant A as "audit_company_ids"
    participant D as "_visible_contract_or_none"
    participant L as "annotate_effects"

    C->>V: GET /competitions/{cid}/contracts/{pk}/effects
    V->>V: _require_capability("view.contracts")
    V->>A: 审计可见范围
    A-->>V: scope
    V->>D: 按可见性取合同
    D-->>V: contract 或 None
    V->>L: annotate_effects(contract)
    L-->>V: 效果行数组
    alt 仅部分公司可见
        V->>V: 按 companyId 裁剪
    end
    V-->>C: 效果数组
```

**图示来源**
- [views.py:410-436](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L410-L436)
- [ledger.py:192-213](file://BusinessCompetitionManagerWeb/apps/competition/contracts/ledger.py#L192-L213)

#### 请求

| 项目 | 取值 |
|---|---|
| 方法 | `GET` |
| 路径 | `/competitions/{cid}/contracts/{pk}/effects` |
| 认证 | 必须登录 |
| 能力要求 | `view.contracts` |
| 路径参数 | `cid`：比赛 ID；`pk`：合同主键 |

#### 成功响应

返回值是一个 JSON 数组，每个元素对应一条 `ContractFieldEffect`。主要字段含义如下：

| 字段 | 类型 | 数据来源 |
|---|---|---|
| `id` | 整数 | 效果行主键 |
| `companyId` | 整数 | `company_id` |
| `fieldKey` | 字符串 | `field_key` |
| `target` | 字符串 | 有 `region_id` 时为 `REGION`，否则为 `COMPANY` |
| `regionId` | 可空整数 | `region_id` |
| `regionName` | 字符串 | `region.name`，区域字段时才有效 |
| `op` | 字符串 | 效果操作：`ADD` / `SUB` / `SET` |
| `value` | 可空对象 | `value_raw` |
| `before` | 可空对象 | 落账前的字段快照 |
| `after` | 可空对象 | 落账后的字段快照 |
| `roundNo` | 整数 | 落账轮次 |
| `createdAt` | ISO 时间串 | 效果落库时间 |
| `roundStatus` | 字符串 | `ACTIVE` 或 `ROLLED_BACK` |
| `isCurrent` | 布尔 | 是否属于当前生效轮次 |
| `replayBefore` | 可空对象 | 按合同链重算出的该节点之前的值 |
| `replayAfter` | 可空对象 | 按合同链重算出的该节点之后的值 |

关于前几个字段容易混淆的一点：接口没有提供独立、带外加载的 `company`、`role` 对象。

- `companyId` 直接来自效果的 `company_id`；
- `role` 不在单行效果中，需要调用方按 `companyId` 反查到合同的 `parties` 数组后再取 `role`；
- `reason` 也不在效果行里，它属于修改申请记录；审计日志文本中才会出现原因文案；
- 如果某条效果是区域字段，则 `region` 信息出现在 `regionId` / `regionName` 上，而不会有对应的 `companyId`。

因此，前端若需要展示“哪个公司在哪个角色下产生这条效果”，应先读取合同详情拿 `parties`，再用 `companyId` 做键值匹配。

#### 有效性判定

`roundStatus` 和 `isCurrent` 帮助前端区分：

- `ACTIVE`：该效果落在最新轮次，且合同未软删除、未取消；
- `ROLLED_BACK`：该效果已被更高 `round_no` 的上游修改覆盖，但仍然可回溯。

`replayBefore` 与 `replayAfter` 的意义是“如果当前合同重新落到这一刻会看到什么”。当上游修改被审核通过后，`drift` 不再为零的行就是真正发生了偏移的地方；而 `REPLAY` 系列字段是排错的切入点。

**节内来源**
- [views.py:410-436](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L410-L436)
- [ledger.py:192-213](file://BusinessCompetitionManagerWeb/apps/competition/contracts/ledger.py#L192-L213)

### GET contracts/{pk}/ledger

#### 控制流

```mermaid
flowchart TD
    Start(["GET /competitions/{cid}/contracts/{pk}/ledger"]) --> Cap["检查 view.contracts 能力"]
    Cap --> Scope["取 audit_company_ids"]
    Scope --> Visible{"有可见性？"}
    Visible -- "否" --> F403["返回 403"]
    Visible -- "是" --> Fetch["按可见性取合同"]
    Fetch --> Exists{"存在？"}
    Exists -- "否" --> F404["返回 404"]
    Exists -- "是" --> Chain["active_effects 取本轮效果"]
    Chain --> Pairs["取出 (companyId, fieldKey)"]
    Pairs --> Build["field_chains 组装各字段链"]
    Build --> Checks["annotate_checks 注入依据快照"]
    Checks --> Filter{"scope 是全可见？"}
    Filter -- "否" --> Trim["按 companyId 裁剪 chains"]
    Filter -- "是" --> Return
    Trim --> Return(["返回 { chains, checks }"])
```

**图示来源**
- [views.py:438-460](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L438-L460)
- [ledger.py:178-256](file://BusinessCompetitionManagerWeb/apps/competition/contracts/ledger.py#L178-L256)

#### 请求

| 项目 | 取值 |
|---|---|
| 方法 | `GET` |
| 路径 | `/competitions/{cid}/contracts/{pk}/ledger` |
| 认证 | 必须登录 |
| 能力要求 | `view.contracts` |
| 路径参数 | `cid`：比赛 ID；`pk`：合同主键 |
| 可选参数 | 无 |

#### 成功响应 Schema

| 顶层字段 | 类型 | 说明 |
|---|---|---|
| `chains` | 数组 | 该合同触达的 `(公司, 字段)` 链，按 pair 排序 |
| `checks` | 数组 | 该合同的全部检查点记录 |

每条 chain 的结构：

| 字段 | 含义 |
|---|---|
| `companyId` | 归属公司 |
| `fieldKey` | 字段键 |
| `initialValue` | 链起点的前值 |
| `currentValue` | 实体行的当前值 |
| `replayValue` | 按链重跑后的值 |
| `drift` | `currentValue - replayValue`，为空时表示不可比较 |
| `nodes` | 按落账顺序排列的合同节点 |
| `nonContractChanges` | 其他来源的最近变更 |

每条 node 的结构包含两类关键信息：

- **审计值**：`auditBefore` / `auditAfter` 取自落账时的 `before_raw` / `after_raw`；
- **重演值**：`replayBefore` / `replayAfter` 是从链起点逐节点运行 `ops.apply` 得到的中间值。

这两个数组之间的差异正是定位“落账流水和当前账面不一致”的工具：先看 `drift` 判断是否偏移，再沿 `nodes` 找到第一个 `replayBefore !== auditBefore` 的位置。

#### 四个检查点与 replayBasis

`checks` 中的每个记录由 `check` 行与重演计算共同构造，主要字段：

| 字段 | 来源 |
|---|---|
| `id` | 检查记录主键 |
| `roundNo` | 检查所在轮次 |
| `checkpoint` | `SUBMIT` / `RECHECK` / `MODIFY` / `BACKFILL` |
| `checkpointLabel` | 中文检查点名称 |
| `problems` | 检查发现的问题 |
| `passed` | 是否通过 |
| `checkedBy` | 检查人用户名或系统 |
| `checkedAt` | 检查时间 |
| `roundStatus` | `ACTIVE` 或 `HISTORY` |
| `basis` | 落账当时的依据快照 |
| `replayBasis` | 按当前合同链重算后的依据值 |

`replayBasis` 的生成规则很重要：

1. 先按 `parties` 构建 “角色 → companyId” 索引；
2. 对 `check.basis` 中的每个角色字段，查找对应公司的链；
3. 在链上找到属于当前 `contract.id` 的那个节点；
4. 用该节点的 `replayBefore` 替换原值；
5. 找不到公司或链条时保留原值。

也就是说，`basis` 回答“落账当时看到的是多少”，`replayBasis` 回答“用今天的账本重跑一遍，应该看到多少”。两者相同说明检查仍然成立；两者不同则说明上游数据已发生变化，这是排异的关键线索。

`TIMELINE_MAX` 与 `CHECKS_MAX` 分别来自 Django 配置 `CONTRACT_TIMELINE_MAX` 与 `CONTRACT_CHECKS_MAX`；它们作用于详情页的时间线和检查数组，而不是 ledger 接口本身。不过理解它们的截断语义有助于阅读同一模块下的代码：

- `_cap_latest(items, limit)` 保留最后 limit 条；
- 超出时返回截断列表和 `True`；
- 零或负数限制不会丢弃任何条目；
- 时间线标志位是 `timelineTruncated`，检查标志位是 `checksTruncated`。

这两项只会在 `with_timeline=True` 时写入合同详情，因此普通分页或 thin 模式不会携带它们。

**节内来源**
- [presenters.py:65-85](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py#L65-L85)
- [presenters.py:86-125](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py#L86-L125)
- [presenters.py:127-160](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py#L127-L160)
- [ledger.py:178-256](file://BusinessCompetitionManagerWeb/apps/competition/contracts/ledger.py#L178-L256)

#### 从落账流水反查 ContractFieldEffect

当业务侧发现某个公司的某字段金额不对时，推荐的定位路径如下：

1. 调 ledger 接口拿到该 `(companyId, fieldKey)` 的 chain；
2. 若 `drift` 不为 `null`，说明实体行当前值与账本链推算值不一致；
3. 逐个检查 `nodes[i].auditBefore != nodes[i].replayBefore`，第一个不相同的位置就是导致漂移的第一笔影响；
4. `node.effectId` 可以直接回查到 `ContractFieldEffect.id`；
5. 带着这个 ID 去 effects 接口定位该行，并观察其 `roundNo`、`op`、`before`、`after` 与 `roundStatus`；
6. 若该行属于非活跃轮次，则问题根因通常是上游修改已开启新一轮，而非当前落账失败；
7. 若某条检查记录的 `replayBasis` 与原 `basis` 不同，优先检查对应节点的 `replayBefore` 变化方向。

该流程完全基于接口字段完成，无需查询数据库即可获得落账行号与上下文。

### 权限与审计范围

两个接口都要求登录，并且都会先走 `view.contracts` 能力矩阵：

| 判定阶段 | 条件 | 结果 |
|---|---|---|
| 未登录 | 缺少认证 | 框架拦截 |
| 无能力 | `has_capability(user, 'view.contracts', cid)` 为假 | 返回 403，提示当前角色没有该权限 |
| 无审计可见性 | `audit_company_ids(...)` 返回空集 | 返回 403，提示仅超级管理员可操作 |
| 合同不存在或不在可见范围内 | 可见性过滤无结果 | 返回 404，提示合同不存在或无权查看 |
| 已通过 | 返回效果或账本数据 | 200 |

对于具体公司级别的访问控制：

- 超级管理员的 `scope` 含特殊占位符 `*`，表示查看全部公司，不做第二层裁剪；
- 公司管理员的 `scope` 是该管理员管辖的公司 ID 集合；
- 参赛代表的 `audit_company_ids` 通常为空，会被提前阻止读取效果与账本。

此外，`_visible_contract_or_none` 还会做合同层级过滤：只返回 `deleted_at` 为空的合同，且必须是当前用户可在该比赛中看到的合同；管理员还能看到自己创建的合同。

需要注意：`AuditCompanyIds` 只影响这些只读接口的返回集合，并不等同于细粒度的行级授权。真正的行级裁剪发生在数据组装之后，即 `rows = [row for row in rows if row['companyId'] in scope]` 与 `data['chains'] = [c for c in data.get('chains', []) if c['companyId'] in scope]` 两处。

**节内来源**
- [views.py:25-40](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L25-L40)
- [views.py:70-105](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L70-L105)
- [views.py:410-460](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L410-L460)

### 请求与响应示例

以下示例只给出结构与字段，不含真实数据。

#### effects 的请求

```http
GET /competitions/1/contracts/42/effects HTTP/1.1
Accept: application/json
```

#### effects 的典型响应片段

```json
{
  "id": 1,
  "companyId": 10,
  "fieldKey": "revenue",
  "target": "COMPANY",
  "regionId": null,
  "regionName": "",
  "op": "ADD",
  "value": 12300,
  "before": 10000,
  "after": 22300,
  "roundNo": 1,
  "createdAt": "2026-12-15T10:00:00+08:00",
  "roundStatus": "ACTIVE",
  "isCurrent": true,
  "replayBefore": 10000,
  "replayAfter": 22300
}
```

#### ledger 的典型响应骨架

```json
{
  "chains": [
    {
      "companyId": 10,
      "fieldKey": "revenue",
      "initialValue": 10000,
      "currentValue": 22300,
      "replayValue": 22300,
      "drift": 0,
      "nodes": [
        {
          "effectId": 1,
          "contractId": 42,
          "contractName": "示例销售合同",
          "unifiedNumber": "BK-FY2026-00001",
          "roundNo": 1,
          "op": "ADD",
          "value": 12300,
          "auditBefore": 10000,
          "auditAfter": 22300,
          "replayBefore": 10000,
          "replayAfter": 22300
        }
      ],
      "nonContractChanges": []
    }
  ],
  "checks": [
    {
      "id": 1,
      "roundNo": 1,
      "checkpoint": "RECHECK",
      "checkpointLabel": "落账前再次检查",
      "problems": [],
      "passed": true,
      "checkedBy": "系统",
      "checkedAt": "2026-12-15T10:00:05+08:00",
      "roundStatus": "ACTIVE",
      "basis": {
        "buyer": {
          "revenue": 10000
        }
      },
      "replayBasis": {
        "buyer": {
          "revenue": 10000
        }
      }
    }
  ]
}
```

若 `drift !== 0`，可预期至少一个 `node.auditBefore` 与其对应 `node.replayBefore` 不同。

**节内来源**
- [views.py:410-460](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L410-L460)
- [ledger.py:192-256](file://BusinessCompetitionManagerWeb/apps/competition/contracts/ledger.py#L192-L256)

### 常见错误与排查建议

| 现象 | 最可能的根因 | 排查步骤 |
|---|---|---|
| 403 `view.contracts` | 当前角色没有合同查看能力 | 检查角色能力矩阵，并确认比赛 ID 正确 |
| 403 `仅超级管理员可操作` | `audit_company_ids` 返回空 | 用超级管理员账号验证；参赛代表被设计为不可见效果账本 |
| 404 `合同不存在或无权查看` | 合同软删、不在 visible 范围，或 pk 不正确 | 先用合同列表接口确认 `pk` 是否存在 |
| 数字写入被拒 | `ensure_numeric_effect` 检测到无效值 | 检查入参是否是布尔、容器或非数字字符串，以及是否使用了 NaN 或无穷 |
| `NaN` / `Infinity` 落账失败 | 数值不是有限数字 | 把浮点异常输入归一化为有限数字后再写入 |
| `SET None` 不生效 | 语义误解 | `SET None` 被定义为清空，并非报错；确认字段类型是否为 NUMBER |
| `company` 映射报未知公司 | 效果指向的角色键或公司名称不在线 | 先校验 `companies` 字典是否正确构建，再确认公司名称大小写一致 |
| 公司或角色缺失导致 500 | `resolve_effect_company` 找不到匹配 | 不要直接读取未映射的 company 对象，应让函数抛 `ContractError` 并由上层处理 |
| drift 不为零 | 上游修改改变了链路，但尚未重新落账 | 查看受影响 node 的 `roundStatus`；如为 `ROLLED_BACK`，需完成修改审核 |
| 检查通过但账面不对 | `basis` 与 `replayBasis` 已发生变化 | 比较两者对应字段；`replayBasis` 由当前账本链重算，更接近“应该看到”的状态 |
| 效果行很多但界面过长 | 效果总数随修改轮次增长 | ledger 本身不做上限裁剪；可用 `companyId` 在客户端按字段分组 |
| 并发落账更新丢失 | 多个合同落账到同一 `(公司, 字段)` 并发裸读-改-写 | 确认调用方是否在 `comp_atomic` 内执行 `apply_effects`；若无事务，引擎会跳过显式行锁 |
| 回滚报“资源冻结中” | 其他合同正在修改，对应公司 `ContractFreeze` 未解冻 | 找到报错中的统一编号，检查对方合同的修改流程状态；本合同自己的冻结会被自动排除 |

`resolve_effect_company` 在找不到公司/角色时会抛出 `ContractError`，这是显式失败而非静默降级。排查这类问题时，应打印 `effect.company` 原文，并在上游加载 `companies` 字典时确认：

- 键是来自参与方的 `role`；
- 值是完整的公司对象；
- 公司名称与历史落账中保存的原始名称完全一致。

数值校验失败时应优先确认入参来源：如果是批量导入脚本，通常需要显式把值转成有限浮点数或小数类型，而不能依赖后端自动转换。

**节内来源**
- [values.py:10-36](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L10-L36)
- [views.py:410-460](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L410-L460)

### 排错流程速查

```mermaid
flowchart TD
    Problem["发现字段金额异常"]
    PickEndpoint["选择 ledger 接口"]
    CheckDrift{"chain.drift 是否非空？"}
    DriftYes["定位第一个审计值与重演值不同的节点"]
    DriftNo["核对 current_value 与 replay_value"]
    LocateRow["用 effectId 回查 effects 行"]
    RoundCheck{"round_status 是否 ROLLED_BACK？"}
    Active["可能是上游变更引发偏移"]
    History["定位已回滚轮次的真实原因"]
    BasisCompare["对比 check.basis 与 replayBasis"]

    Problem --> PickEndpoint
    PickEndpoint --> CheckDrift
    CheckDrift -->|是| DriftYes
    CheckDrift -->|否| DriftNo
    DriftYes --> LocateRow
    DriftNo --> LocateRow
    LocateRow --> RoundCheck
    RoundCheck -->|ACTIVE| Active
    RoundCheck -->|ROLLED_BACK| History
    Active --> BasisCompare
    History --> BasisCompare
```

[本图为通用排障思路图，不直接映射具体源码结构，因此不附图示来源]

## 结论

`GET /competitions/{cid}/contracts/{pk}/effects` 是合同引擎的审计基线：每一行都是不可变的落地事实，并提供 `before`、`after`、`roundStatus` 与 `isCurrent` 四类基本信息。`GET /competitions/{cid}/contracts/{pk}/ledger` 在此基础上把多笔效果连成公司级资金链，并用 `replayBefore` / `replayAfter` / `replayBasis` 提供“现在重跑一遍会得到什么”的能力。

两个接口的安全边界都很清晰：`view.contracts` 控制入口，`audit_company_ids` 决定全局可见范围，随后再按 `companyId` 裁剪最终返回结果。落账端的并发安全性则由 `apply_effects` 与 `rollback_round` 上的 `select_for_update` 行锁，以及回滚前对 `ContractFreeze` 的跨合同冻结检查共同保障。遇到异常时，先通过 `drift` 与 `replayBasis` 区分“数据已经变化”还是“落账确实出错”，再通过 `effectId` 精确定位到 `ContractFieldEffect` 行，通常就能完成闭环分析。

[本节仅为总结，不直接分析具体代码文件，因此不附节内来源]