# Effect 与 ContractContext（合同插件）

<cite>
**本文档引用的文件**
- [api.py](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py)
- [ops.py](file://BusinessCompetitionManagerWeb/plugins_runtime/ops.py)
- [loader.py](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py)
- [values.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py)
- [engine.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py)
- [region_effects.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/region_effects.py)
- [errors.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/errors.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能注意事项](#性能注意事项)
8. [常见问题排查](#常见问题排查)
9. [结论](#结论)
10. [附录：最小可运行合同插件代码示例](#附录最小可运行合同插件代码示例)

## 引言

「合同插件」是这套系统中允许用户自定义合同业务规则的唯一扩展点。它由三部分构成：

- **Effect（落账效果）**：一个不可变的数据对象，描述「某公司或某区域上的某个字段要发生什么变化」。Effect 在落账后会被原样写入审计表，因此既是变更记录、也是回滚依据。
- **ContractContext（合同执行上下文）**：插件读取参与方、公司字段历史、区域信息、基础数据条目的受控接口；插件不直接访问数据库。
- **INPUT_SCHEMA（输入表单描述）**：后端用 JSON Schema 校验 + loader 做字段签名检查，决定前端渲染哪些控件以及是否必填。

Effect 与 ContractContext 都定义在 `plugins_runtime` 包中，合同侧的引擎、算子与取值校验分别在 `apps.competition.contracts` 和 `plugins_runtime.ops/values` 里实现。文档以源码为准，避免自行推断未实现的行为。

## 项目结构

围绕 Effect 与 ContractContext 的代码分布在两个层次：

| 层次 | 职责 | 主要文件 |
| --- | --- | --- |
| 插件运行期 API | 暴露 `Effect`、`ContractContext`、`IndustryContext` 三类受控类型，并注入到插件命名空间 | `plugins_runtime/api.py` |
| 算子与取值语义 | ADD/SUB/SET 的算术、字典、列表语义及补偿逆运算，`Effect.add/sub/set` 工厂方法 | `plugins_runtime/ops.py`、`plugins_runtime/api.py` |
| 插件加载与契约校验 | 检查 `CONTRACT_KEY` / `CONTRACT_NAME` / `PARTY_ROLES` / `INPUT_SCHEMA` / `check` / `apply` | `plugins_runtime/loader.py` |
| 数值字段落账前校验 | NUMBER 字段的写入类型校验 | `apps.competition/contracts/values.py` |
| 合同引擎主流程 | 提交检查、审批、执行、落账、回滚、冻结、补录 | `apps.competition/contracts/engine.py` |
| 区域字段效果 | 按区域名把效果下发到对应公司的区域字段 | `apps.competition/contracts/region_effects.py` |
| 错误类型 | `CheckFailedError`、`ContractError` 等 | `apps.competition/contracts/errors.py` |

```mermaid
graph TB
    subgraph "插件层"
        Plugin["用户合同插件<br/>INPUT_SCHEMA / check / apply"]
    end

    subgraph "插件运行期 API"
        Effect["Effect"]
        Ctx["ContractContext"]
        Ops["ops：ADD/SUB/SET"]
    end

    subgraph "合同引擎"
        Engine["engine 主链"]
        Values["values：数值字段校验"]
        Region["region_effects：区域字段效果"]
    end

    subgraph "持久层"
        Audit["审计记录 / 合同字段效果"]
        DB["比赛库事务"]
    end

    Plugin --> Effect
    Plugin --> Ctx
    Plugin --> Ops
    Effect --> Ops
    Ctx --> Plugin
    Engine --> Plugin
    Engine --> Values
    Engine --> Region
    Engine --> Audit
    Engine --> DB
```

**图表来源**
- [api.py:10-58](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L10-L58)
- [ops.py:1-246](file://BusinessCompetitionManagerWeb/plugins_runtime/ops.py#L1-L246)
- [loader.py:73-140](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L73-L140)
- [values.py:1-42](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L1-L42)
- [engine.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L1-L200)

**章节来源**
- [api.py:1-708](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L1-L708)
- [loader.py:1-155](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L1-L155)

## 核心组件

本节回答 Effect 与 ContractContext 的核心问题。Effect 是不可变的 `dataclass`，构造时只做操作合法性校验；真正的数值合法性（NUMBER 字段）推迟到落账阶段。

### Effect 构造全谱

Effect 的完整构造函数形式为：

```python
Effect(company, field, op, value, region='')
```

另有三个类方法工厂，推荐优先使用：

| 工厂方法 | 等价参数 | 用途 |
| --- | --- | --- |
| `Effect.add(company, field, value, region='')` | `op=ops.ADD` | 加值 |
| `Effect.sub(company, field, value, region='')` | `op=ops.SUB` | 减值 |
| `Effect.set(company, field, value, region='')` | `op=ops.SET` | 覆盖 |

**关键约束 1：op 必须来自合法操作集。** `ops.is_valid(op)` 只接受 `ADD`、`SUB`、`SET`，任一其他值会在 `__post_init__` 抛出 `ValueError`。由于 Effect 是 frozen dataclass，一旦创建无法修改任何字段。

**关键约束 2：value 的类型语义由 ops 与落账阶段共同决定。**

| `op` | 标量 | 字典 | 列表 |
| --- | --- | --- | --- |
| `ADD` | 加法 | 同名键数值相加，新键新增 | 并集去重追加 |
| `SUB` | 减法 | 对传入的键逐项减 | 移除给出的值 |
| `SET` | 直接覆盖 | 按键级覆盖（回滚按顶层键补偿） | 直接覆盖 |

数值计算统一委托给 `ops.apply(before, op, value)`，而 `values.effect_after` 只是这个函数在合同层的包装入口。字典与列表分支在非数字值上退化为标量分支处理。

**关键约束 3：region 为空表示公司字段效果，非空表示区域字段效果。** 这一判断不在 Effect 构造阶段做，而是由引擎落账时根据 `effect.region` 分流：

- `region == ''`：`resolve_effect_company(effect, companies)` 把 role 或公司名映射成公司对象，再落账到该公司公司字段；
- `region != ''`：交给 `apply_region_effect`，此时 `company` 仍用于区域字段的修改条件校验，`field` 是区域字段键。

**区域字段的写法**：`Effect.add(role, 'capacity', 10, region='华东')`。其校验行为是——区域字段的值必须在目标公司允许的区域内，否则落账失败。若区域名拼写错误或区域不存在，区域效果不会静默忽略，而是进入错误分支。

**关键约束 4：company 可以是参与方 role 或公司名。** `resolve_effect_company` 先按 exact match 查找 role，再按 `company.name` 模糊匹配公司；两者都找不到时抛出 `ContractError('效果指向未知公司/角色：...')`。

### 数值字段落账校验

`values.ensure_numeric_effect(field_type, op, value, field_label)` 只在 `field_type.upper() == 'NUMBER'` 时生效：

- `SET None` 视为清空，始终允许；
- `bool`、`dict`、`list`、`tuple`、`set` 直接拒绝，提示「该字段是数值字段，不能写入 ...」；
- 其余值尝试 `Decimal(str(value))`，失败时报「不是数字」；
- 结果不是有限数（含 NaN / Inf）时报「必须是有限数字」。

因此，插件即使通过 `Effect.add(field, 'xxx', float('nan'))` 构造出 Effect，也会在落账阶段报错，而不是被静默写成 0。这是「构造期只校验操作合法性、落账期再校验业务类型」的设计要点。

**章节来源**
- [api.py:10-58](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L10-L58)
- [ops.py:1-246](file://BusinessCompetitionManagerWeb/plugins_runtime/ops.py#L1-L246)
- [values.py:1-42](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L1-L42)

## 架构总览

```mermaid
sequenceDiagram
    participant 申请方 as "变更申请/合同界面"
    participant 引擎 as "engine"
    participant 插件 as "用户插件 check / apply"
    participant 上下文 as "ContractContext"
    participant 校验 as "values.ensure_numeric_effect"
    participant 落账 as "ContractFieldEffect 记录"

    申请方->>引擎: submit(check)
    引擎->>插件: check(ctx)
    插件->>上下文: company_field(...) / input(...) / party(...)
    上下文-->>插件: 当前财年/历史值/参与方信息
    alt 校验通过
        插件-->>引擎: [] 或正常返回
    else 校验失败
        插件-->>引擎: raise CheckFailedError
    end
    引擎->>引擎: run_locked 包裹事务
    引擎-->>申请方: 成功或导入报告中的问题
    申请方->>引擎: execute → apply
    引擎->>插件: apply(ctx)
    插件-->>引擎: 返回 Effect 列表
    引擎->>校验: ensure_numeric_effect(每个 Effect)
    引擎->>落账: 写入 effect 审计记录
```

**图表来源**
- [engine.py:75-88](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L75-L88)
- [engine.py:452-470](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L452-L470)
- [engine.py:531-604](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L531-L604)
- [values.py:21-42](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L21-L42)

## 详细组件分析

### Effect：数据结构与不变性

```mermaid
classDiagram
    class Effect {
        +str company
        +str field
        +str op
        +Any value
        +str region
        +str ADD
        +str SUB
        +str SET
        +__post_init__() void
        +add(company, field, value, region) Effect
        +sub(company, field, value, region) Effect
        +set(company, field, value, region) Effect
    }

    class Opts {
        +ADD
        +SUB
        +SET
        +is_valid(op) bool
        +apply(before, op, value) Any
        +inverse(op) str
    }

    Effect --> Opts : "op 取自 ops.ADD/SUB/SET"
```

**图表来源**
- [api.py:10-58](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L10-L58)
- [ops.py:1-246](file://BusinessCompetitionManagerWeb/plugins_runtime/ops.py#L1-L246)

Effect 的字段含义总结：

| 字段 | 含义 | 必填 | 说明 |
| --- | --- | --- | --- |
| `company` | 参与方 role 或公司名 | 是 | 落账时再解析，不匹配抛 `ContractError` |
| `field` | 公司字段 key 或区域字段 key | 是 | 区域效果时即为区域字段 key |
| `op` | `ADD` / `SUB` / `SET` | 是 | 只接受 ops 集合中的字符串 |
| `value` | 标量、字典或列表 | 是 | 语义由 op 与目标字段类型共同决定 |
| `region` | 区域名或 ID | 否 | 非空才走区域字段路径 |

### ContractContext：公开契约

#### 元信息与合同身份

| 方法 / 属性 | 返回类型 | 含义 |
| --- | --- | --- |
| `party(role)` | `str \| None` | 参与方 role → 公司名，未分配返回 `None`。role 必须是 `PARTY_ROLES` 中的一项 |
| `parties()` | `dict` | `{role: 公司名}` 的只读副本 |
| `fiscal_year()` | `int \| None` | 合同所属财年序号；补录返回目标财年，不是当前开启财年 |
| `is_backfill()` | `bool` | 当前是否为补录合同 |
| `contract()` | `dict` | `{id, name, contract_type, plugin_version, number, round, status, is_backfill, fiscal_year}` 只读副本 |

#### 公司字段读取：`company_field` 的财年回溯语义

`ctx.company_field(role, field, default=0, fiscal_year=None)` 是最容易误用的方法。其行为分两条路径：

**路径 A：没有传 `fiscal_year`（最常见）**

- 如果 `role` 是参与方 role，且当前上下文中已有该参与方的计算/检查基准值，则直接取 `_fields[(role, field)]`，也就是「本合同的执行基准」，不会查数据库；
- 否则按参与方 role / 公司名 / 公司 ID 解析公司信息，从 `info['fields'][field]` 中取值，规则为：
  - 有精确等于 `ctx.fiscal_year()` 的条目 → 用它；
  - 否则取所有财年条目中的最大值（最新财年）；
  - 否则用无财年的实体字段；
  - 都没有 → 返回 `default`。

这条路径用于插件在 check/apply 中理解「当前合同口径下的真实值」。

**路径 B：传入 `fiscal_year`（回看历史）**

- 调用 `_pick_year(self._field_entries(role, field), fiscal_year, default)`；
- 精确匹配财年序号 → 使用；
- 否则取不晚于目标财年中最新的财年 → 使用；
- 再回退到无财年条目；
- 最后返回 `default`。

这条路径的关键语义是：**不会读到未来财年的值**。这也是审计回放、公式重算等场景能够安全地指定一个历史财年而不担心看到尚未产生数据的原因。

**补充辅助方法：**

| 方法 | 含义 |
| --- | --- |
| `company_fields(role, fiscal_year=None)` | 该司全部字段的当前/指定财年值，缺失已定义字段返回 `0` |
| `company_field_history(role, field)` | 升序 `[{fiscalYear, value}]`，实体字段 `fiscalYear` 为 `None` |
| `company_industry(role)` | 产业 key，未设置返回 `None` |
| `company(region)` | 单个公司基础信息字典；查不到返回 `default` |
| `companies()` | 全部公司基础信息列表 |

#### 区域读取与区域字段效果

| 方法 | 返回 |
| --- | --- |
| `company_region(role, default='')` | 主区域名：优先 `Company.region`，其次所在区域字段第一个值 |
| `company_regions(role)` | 公司所属区域名列表 |
| `regions()` | 全场域名列表 |
| `region_field(region, field, default=None)` | 单条区域字段值；无显式值时使用字段定义默认值 |
| `region_fields(region)` | 区域全部字段值（含默认值的只读副本） |
| `region_demand(region, product=None)` | 区域消费者需求合计，区域不存在返回 `0` |

区域查找支持区域名与区域 ID 两种写法，内部归一逻辑会按字符串精确匹配，并在纯数字文本情况下再尝试按 id 匹配。查找失败不会抛异常，而是返回 `default` 或空值——这与 Effect 构造阶段的区域校验不同，需要注意区分。

#### 动态关系与懒加载

| 方法 | 触发时机 | 异常处理 |
| --- | --- | --- |
| `links(table, name, relation_key=None, direction='both')` | 首次访问时调用 `ctx._links_provider(...)` | 抛异常返回空列表，不拖垮 check |
| `related(table, name, relation_key=None, direction='out')` | 同上，仅返回对方记录的 `data` | 同上 |

`links` 使用 `(table, name, relation_key, direction)` 作为缓存键，同一上下文内重复查询不会重复调用提供者。`direction` 只接受 `'both'` / `'out'` / `'in'`，非法值退化为 `'both'`。

`items(table)` / `item(table, name, default)` / `item_names(table)` 是基础数据条目的懒加载入口，内部走 `item_detail_provider`，并以 `table` 为缓存维度。`price(material, region, default)` / `prices(material)` / `price_names()` 基于 `material_prices`，同区域多城市取算术平均。

#### 输入项读取

| 方法 | 说明 |
| --- | --- |
| `input(key, default=None)` | 普通输入原样返回；`REF:<表>` 单选返回富对象 |
| `input_list(key)` | 多选行有序列表，每行带 `id/name/quantity/data` |
| `number(value, default=0.0)` | 静态转换，`bool` 也转浮点数 |
| `input_number(key, default=0.0)` | 安全转浮点数，失败返回 default |
| `input_text(key, default='')` | REF 富对象取 `name`，空串回退 default |
| `input_bool(key, default=False)` | 接受 true/false、1/0、是/否 |

#### 旧名称别名

`region_of` / `region_of_node` / `city_of` / `city_of_node` / `node_region_map` / `node_city_map` / `material_price` / `material_price_map` / `material_names` / `item_details` / `item_detail` 仍是公开的转发方法，但文档标注为已弃用，新插件应使用 `node_region` / `node_city` / `prices` / `items`。

#### 构造参数汇总

```mermaid
flowchart TD
    Start(["ContractContext.__init__"]) --> Parties["保存参与方 parties"]
    Parties --> Fields["保存计算/检查基准 fields"]
    Fields --> Basedata["保存 basedata"]
    Basedata --> NodeRegions["保存节点→区域映射"]
    NodeRegions --> ItemProvider["保留 item_detail_provider 懒加载引用"]
    ItemProvider --> LinksProvider["保留 links_provider 懒加载引用"]
    LinksProvider --> Fiscal["规范化 fiscal_year 整数"]
    Fiscal --> Backfill["保存 is_backfill"]
    Backfill --> FieldYears["深拷贝 _field_years"]
    FieldYears --> CompanyMeta["深拷贝 _company_meta"]
    CompanyMeta --> CompanyProvider["保存 company_provider 懒加载引用"]
    CompanyProvider --> RegionProvider["保存 region_provider 懒加载引用"]
```

**图表来源**
- [api.py:59-112](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L59-L112)

**章节来源**
- [api.py:59-480](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L59-L480)
- [api.py:481-708](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L481-L708)

### `check(ctx)` 与 `apply(ctx)`：调用时机与作用差异

| 维度 | `check(ctx)` | `apply(ctx)` |
| --- | --- | --- |
| 作用 | 断言业务约束 | 声明期望的效果 |
| 是否改数据 | 否 | 本身不改数据，只返回 Effect 列表 |
| 调用位置 | 提交、重新确认、修改内容校验、终止后重试执行等多处 | 审批通过后 `execute` 阶段 |
| 返回值约定 | 不抛异常即通过；抛出 `CheckFailedError` 失败 | 返回 `Effect` 列表 |
| 错误捕获 | 被 `run_locked` 包装的业务路径捕获并生成导入报告问题 | 通常不应抛业务异常 |
| 典型副作用 | 抛出异常（唯一副作用） | 无 I/O 副作用 |

`run_locked` 的处理方式值得特别注意：当 `check` 抛出携带 `check_record` 载荷的 `CheckFailedError` 时，原始业务异常仍被向上抛出；随后在主事务回滚之后，用一个新的事务异步补记检查失败记录。这种设计保证了 append-only 账本不会因为失败留痕失败而丢失记录。

```mermaid
stateDiagram-v2
    [*] --> 草稿
    草稿 --> 提交等待确认 : "submit(check)"
    提交等待确认 --> 编号待确认 : "check 通过"
    提交等待确认 --> 检查失败留痕 : "check 抛 CheckFailedError"
    检查失败留痕 --> 提交等待确认 : "新事务补记 check_record"
    编号待确认 --> 执行中 : "各方 confirm"
    执行中 --> 已落账 : "apply 生成 Effect 并落账"
    执行中 --> 检查失败留痕 : "recheck fail"
    已落账 --> 申请修改 : "状态允许"
    申请修改 --> 修改内容审核 : "提交修改"
    修改内容审核 --> 申请修改 : "check 未通过"
    修改内容审核 --> 已落账 : "审批通过"
```

**图表来源**
- [engine.py:75-88](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L75-L88)
- [engine.py:452-470](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L452-L470)
- [engine.py:1183-1220](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L1183-L1220)
- [engine.py:1370-1409](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L1370-L1409)
- [engine.py:2151-2191](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2151-L2191)

### 回滚快照保证

回滚能力依赖两条相互独立的原则：

1. **Effect 是审计记录，不可变。** Effect 对象最终通过 `ContractFieldEffect` 持久化，`rollback_round` 会读取这些记录重建变更。
2. **数值逆与容器补偿是分开的两套机制。**

| 情况 | 恢复策略 |
| --- | --- |
| `ADD` / `SUB` 数值 | 算术逆：`apply(before, inverse(op), value)` |
| `ADD` / `SUB` 字典 | `_compensate_dict`：原有键反向增减增量，自己新增的键删除 |
| `ADD` / `SUB` 列表 | `_compensate_list`：删掉自己追加的元素，或按原位置插回被移除元素 |
| `SET` 标量 | `_restore_snapshot(before_raw, after_raw)` |
| `SET` 列表 | 同样走快照恢复 |
| `SET` 字典 | `_compensate_dict_set`：按键级退回到本条 SET 的改动范围 |

其中 `_restore_snapshot` 有一个容易忽略的细节：当落账前该字段不存在（引擎用 `0` 表示），而落账后变成容器（字典/列表）时，会把它恢复成同类型的空容器而非原始 `0`。

`inverse_apply(before, op, value, before_raw, after_raw)` 是回滚一条效果的统一入口。容器类型的 `ADD` / `SUB` 一律走 `compensate`；`SET` 对于容器/非标量走补偿逆，其余回退到 `SET`；未知算子也按 `SET` 处理，兼容旧审计数据。

**章节来源**
- [ops.py:1-246](file://BusinessCompetitionManagerWeb/plugins_runtime/ops.py#L1-L246)
- [engine.py:604-650](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L604-L650)

### 完整的最小可运行合同插件代码骨架

以下是一个满足全部 loader 校验的最小骨架；注意其中所有常量与方法名都必须严格存在。

```python
from plugins_runtime import Effect

CONTRACT_KEY = "inventory_check"
CONTRACT_NAME = "库存盘点核对"

PARTY_ROLES = [
    {"role": "buyer", "label": "买方"},
    {"role": "seller", "label": "卖方"},
]

INPUT_SCHEMA = [
    {"key": "target_stock", "type": "NUMBER", "label": "目标库存"},
    {"key": "allow_negative", "type": "BOOL", "label": "允许负库存"},
    {"key": "warehouse_list", "type": "LIST", "label": "仓库清单"},
]


def check(ctx):
    """校验阶段：不得落账，只可通过抛错表达约束。"""
    target = ctx.input_number("target_stock")
    buyer = ctx.party("buyer")
    if not buyer:
        return  # 未分配参与方由其它校验负责

    current = ctx.company_field(buyer, "stock")
    if not ctx.input_bool("allow_negative"):
        if target < 0:
            from plugins_runtime.api import ContractError
            raise ContractError("不允许为负库存，请勾选允许负库存")


def apply(ctx):
    """执行阶段：返回 Effect 列表，引擎负责校验类型与落账。"""
    effects = []
    target = ctx.input_number("target_stock")
    current = ctx.company_field(ctx.party("buyer"), "stock")
    gap = target - current
    if gap > 0:
        effects.append(Effect.add(ctx.party("buyer"), "stock", gap))
    elif gap < 0:
        effects.append(Effect.sub(ctx.party("buyer"), "stock", abs(gap)))
    return effects
```

对应的验证要点是：

| 模块 | 验证内容 |
| --- | --- |
| `validate_contract_plugin(module)` | `CONTRACT_KEY`、`CONTRACT_NAME`、`PARTY_ROLES`、`INPUT_SCHEMA`、`check(ctx)`、`apply(ctx)` 是否存在且类型正确 |
| `PARTY_ROLES` 循环 | 每项必须是 dict 且含 `role`，`label` 非空 |
| `INPUT_SCHEMA` 循环 | 每项必须是 dict 且含 `key`/`type`，`label` 非空 |
| `CONTRACT_KEY` | 必须是合法 Python 标识符 |
| `check` / `apply` 签名 | 必须恰好一个参数，且可调用 |

`loader.py` 中的 `_require(problems, module, 'INPUT_SCHEMA', list)` 会在缺少 `INPUT_SCHEMA` 时直接记录「缺少必备元素 INPUT_SCHEMA」，后续 `INPUT_SCHEMA[i]` 循环才会报告 `key/type/label` 缺失。因此插件加载失败的优先级是：必备元素缺失 > 格式错误 > 签名错误。

关于 label 必填：loader 要求 `PARTY_ROLES[].label` 与 `INPUT_SCHEMA[].label` 均为非空字符串；`CONTRACT_NAME` 若为空字符串也会记录「CONTRACT_NAME 不能为空」。这意味着前端展示中文展示名时，三者缺一不可。

**章节来源**
- [loader.py:73-140](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L73-L140)
- [loader.py:140-155](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L140-L155)

## 依赖关系分析

```mermaid
graph LR
    Api["plugins_runtime/api.py"] --> Ops["plugins_runtime/ops.py"]
    Loader["plugins_runtime/loader.py"] --> Api
    Loader --> Ops
    Values["apps/contracts/values.py"] --> Ops
    Engine["apps/contracts/engine.py"] --> Loader
    Engine --> Values
    Engine --> Api
    Engine --> Region["apps/contracts/region_effects.py"]
    Engine --> Errors["apps/contracts/errors.py"]
    Plugin["用户插件"] --> Api
    Plugin --> Ops
```

**图表来源**
- [api.py:1-58](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L1-L58)
- [loader.py:1-30](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L1-L30)
- [values.py:1-8](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L1-L8)
- [engine.py:20-36](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L20-L36)

依赖边界非常清晰：

- `plugins_runtime.api` 是唯一对插件开放的对象图；它依赖 `plugins_runtime.ops` 提供操作码与算子语义。
- `plugins_runtime.loader` 依赖 `api` 以注入 `Effect` / `ContractContext` / `IndustryContext`，并把它们挂到插件模块命名空间上，使插件可以直接写 `Effect.add(...)`。
- 合同侧 `engine` 同时依赖 `values`（数值落账校验）、`region_effects`（区域效果分发）、`errors`（错误类型）。
- 没有环形依赖：`ops` 只面向自身语义，不被 `api` 以外的插件层反向依赖。

**章节来源**
- [api.py:1-58](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L1-L58)
- [loader.py:20-45](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L20-L45)
- [engine.py:20-36](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L20-L36)

## 性能注意事项

- `ContractContext` 中的 `_company_rows`、`_region_rows`、`_item_detail_cache`、`_links_cache` 都是惰性加载 + 上下文内缓存设计。第一次访问才调用 provider 或数据源，重复访问直接命中内存。这明显针对 `check` 可能被多次调用的场景优化。
- `companies()` 在数据源为空时会退化到 `_company_meta.values()`，这对小数据集是合理的兜底，但对大数据量插件应避免在热点路径里反复调用该方法，改用传入的参与方角色进行限定查询。
- `_pick_current` 会扫描当前财年、最大财年和无财年三条路径；在财年数据极深的场景中，优先利用 `company_fields(role, fiscal_year=X)` 的批量获取路径，避免 N+1 逐字段查询。
- `links` 以 `(table, name, relation_key, direction)` 作为缓存键，合理拆分 `relation_key` 能显著减少无关关系的展开成本。
- `items(table)` 按表缓存，同一插件内多次调用同一表不会产生额外 provider 调用。

## 常见问题排查

### Effect.value 类型错误

**现象**：Effect 构造没报错，但落账时报数值字段非法。  
**定位路径**：查看 `values.ensure_numeric_effect`。只有 `NUMBER` 字段会触发校验；布尔、字典、列表、非数值字符串都会在落账阶段抛出 `ContractError`。  
**排查建议**：在 `check(ctx)` 中先用 `ctx.input_number(...)` / `ctx.input_text(...)` / `ctx.number(...)` 明确意图后再放进 Effect。不要把原始用户输入整段塞进 `value`。

**现象**：`Effect(..., op='INCREASE')` 抛 `ValueError`。  
**定位路径**：`Effect.__post_init__` 调用 `ops.is_valid(self.op)`，合法值只有 `ADD` / `SUB` / `SET`。  
**修复建议**：改用 `Effect.add` / `Effect.sub` / `Effect.set`，或直接使用字符串字面量 `'ADD'`。

### region 拼写错误

**现象**：区域效果静默无效，或下游报「区域不存在」。  
**定位路径**：`region_field` / `region_fields` 的查找失败返回 `default` / `{}`，并不抛异常；但**落账时的区域效果校验**会把无效的 `company` 校验失败暴露出来。  
**排查建议**：先在 `check(ctx)` 中使用 `ctx.regions()` 做白名单过滤，再用 `ctx.node_region(node)` 做输入节点到区域的归一；不要直接把用户录入的区域字符串当作 `region=` 传给 Effect。

### 公司或区域不存在

| 场景 | 抛出位置 | 表现 |
| --- | --- | --- |
| Effect.company 既不是 role 也不是公司名 | `values.resolve_effect_company` | `ContractError('效果指向未知公司/角色：...')` |
| `contract()` 缺失部分字段 | 试跑场景 | 字段可为空，需做空判断 |
| `ctx.party('unknown_role')` | `ContractContext.party` | 返回 `None` |
| `ctx.company(some_name)` | `ContractContext.company` | 返回 `default` 而非抛异常 |
| `ctx.region_field(region, ...)` | `ContractContext.region_field` | 返回 `default` |

因此，**「公司/区域不存在」的错误不一定抛异常**，需要在 `check` 中对 `None` / 空字典做显式检查，并把错误以 `ContractError` 的形式呈现给调用方。

### check 抛出的错误为什么出现在导入报告中

`check` 的异常有两种形态：

1. 普通 `CheckFailedError`：由上层组装为「检查未通过」的问题列表。
2. 携带 `check_record` 载荷的 `CheckFailedError`：`run_locked` 会先完成业务事务回滚，再开一个新事务补记检查记录；补记失败只打日志，不会掩盖原始业务错误。

**排查建议**：如果日志中出现「检查失败留痕补记失败」，优先关注原始业务错误信息，而不是补记异常本身。

### 财年回溯读取不符合预期

**现象**：用 `company_field(role, field)` 读到了未来财年的值，或补录时拿到了错误基准。  
**定位路径**：确认调用点是否漏传了 `fiscal_year`。无参版本用的是“精确财年 → 最新财年 → 无财年”的当前口径；传参版本 `_pick_year` 会主动排除大于目标财年的记录。  
**补充验证**：需要完整时间序列时用 `company_field_history(role, field)`，它返回升序的 `[{'fiscalYear': ..., 'value': ...}, ...]`，可直接用于绘制趋势。

**章节来源**
- [values.py:21-42](file://BusinessCompetitionManagerWeb/apps/competition/contracts/values.py#L21-L42)
- [api.py:113-190](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L113-L190)
- [api.py:201-300](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L201-L300)
- [engine.py:75-88](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L75-L88)

## 结论

Effect 与 ContractContext 构成合同插件的可扩展内核，设计上刻意保持了三条边界：

- **Effect 是数据**：构造期只校验 `op ∈ {ADD, SUB, SET}`；真正的类型校验在落账期完成，因此它是理想的不可变审计记录。
- **ContractContext 是读取视图**：所有外部数据都以 provider + 缓存形式接入，插件无法绕过限制直接读写数据库。
- **INPUT_SCHEMA 是界面契约**：loader 强制 `label`、`key`、`type`、`role` 存在，保证前后端一致。

在实际编写插件时，最常见的陷阱集中在三处：一是把用户原始输入直接当作 Effect.value；二是依赖公司/区域不存在时抛出异常（实际多数情况返回空值）；三是忘记传 `fiscal_year` 导致财年回溯语义与直觉不符。把这三点放在 `check` 中显式处理，可以大幅降低上线后审计与回滚时的定位成本。

## 附录：最小可运行合同插件代码示例

下面给出一个完整的五要素骨架，覆盖文档目标中要求的常量、表单、check 与 apply。

| 要素 | 要求 | 来源依据 |
| --- | --- | --- |
| `CONTRACT_KEY` | 字符串且为合法 Python 标识符 | `validate_contract_plugin` |
| `CONTRACT_NAME` | 非空字符串 | 前端显示中文名要求 |
| `PARTY_ROLES` | `list[dict]`，每项含 `role` 与 `label` | `validate_contract_plugin` |
| `INPUT_SCHEMA` | `list[dict]`，每项含 `key`、`type`、`label` | `validate_contract_plugin` |
| `check(ctx)` | 恰好一个参数，抛错即失败 | `validate_contract_plugin` |
| `apply(ctx)` | 恰好一个参数，返回 Effect 列表 | `engine.apply_effects` 调用约定 |

**合约关键变量**

| 常量 | 类型 | 说明 |
| --- | --- | --- |
| `CONTRACT_KEY` | `str` | 插件唯一标识 |
| `CONTRACT_NAME` | `str` | 合同类型中文显示名 |
| `PARTY_ROLES` | `list` | 参与方角色定义 |
| `INPUT_SCHEMA` | `list` | 合同输入项表单描述 |

**INPUT_SCHEMA 字段类型到前端表单的映射约定**

| 类型 | 含义 | 前端表单建议 |
| --- | --- | --- |
| `NUMBER` | 数值 | 数字输入框；后端落账前经 `ensure_numeric_effect` 再次校验 |
| `TEXT` | 文本 | 文本框 |
| `BOOL` | 布尔 | 复选框或开关；Python 侧 `True/False` |
| `DICT` | 键值集合 | 键值编辑器；Effect.ADD 同名键累加、Effect.SUB 逐键减 |
| `LIST` | 有序列表 | 多选项；Effect.ADD 并集去重追加、Effect.SUB 移除 |
| `DATE` | 日期 | 日期选择器 |
| `REF` | 引用条目 | 单选下拉，`input()` 返回富对象 |

需要注意的是，`loader.validate_industry_plugin` 中的 `INDUSTRY_FIELD_TYPES` 包含 `NUMBER`、`TEXT`、`BOOL`、`BOOLEAN`、`REF`、`DATE`、`DICT`、`LIST`，因此 `BOOLEA`、`NUM` 这类缩写会导致类型校验失败，而 `BOOLEAN` 虽然可用于产业字段，合同插件字段仍以 `BOOL` 为主流写法。

**标签必填要求**

`loader.validate_contract_plugin` 对 `PARTY_ROLES[i].label` 与 `INPUT_SCHEMA[i].label` 做非空字符串检查，错误消息形式为：

- `PARTY_ROLES[{i}]（{role}）缺少 label（中文角色名）`
- `INPUT_SCHEMA[{i}]（{key}）缺少 label（中文显示名）`

这意味着即使 `key` 唯一且 `type` 正确，只要 `label` 为空字符串或空格，插件也无法通过校验。

**如何在变更申请中验证**

```mermaid
flowchart TD
    Load["load_plugin(path)"] --> Guard["ast_guard.scan 安全扫描"]
    Guard --> Inject["注入 Effect / ContractContext / IndustryContext"]
    Inject --> Validate["validate_contract_plugin(module)"]
    Validate --> KeyOk{"CONTRACT_KEY 合法？"}
    KeyOk -->|否| Fail["problems 非空 → 拒收"]
    KeyOk -->|是| RolesOk{"PARTY_ROLES 合法？"}
    RolesOk -->|否| Fail
    RolesOk -->|是| SchemaOk{"INPUT_SCHEMA 合法？"}
    SchemaOk -->|否| Fail
    SchemaOk -->|是| SignOk{"check/apply 签名合法？"}
    SignOk -->|否| Fail
    SignOk -->|是| Ok["module 可用"]
    Fail --> Report["导入报告列出 problems"]
```

**图表来源**
- [loader.py:45-140](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L45-L140)

完整的插件校验链路顺序如下：AST 安全扫描 → AST 语法 → `import` 执行 → 命名空间注入 → 必需模块成员校验 → `CONTRACT_NAME` 非空 → `PARTY_ROLES` 逐条校验 → `INPUT_SCHEMA` 逐条校验 → `check` / `apply` 签名校验 → `CONTRACT_KEY` 标识符校验。任意一项失败都会让 `load_plugin` 返回 `None` 与非空的 `problems` 列表，从而在导入界面集中呈现。

**章节来源**
- [loader.py:45-140](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L45-L140)
- [loader.py:140-155](file://BusinessCompetitionManagerWeb/plugins_runtime/loader.py#L140-L155)