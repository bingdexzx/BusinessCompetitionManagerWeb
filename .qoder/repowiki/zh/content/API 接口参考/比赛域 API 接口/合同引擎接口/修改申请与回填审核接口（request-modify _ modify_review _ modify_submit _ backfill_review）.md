# 修改申请与回填审核接口（request-modify / modify/review / modify/submit / backfill/review）

<cite>
**本文档引用的文件**
- [views.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py)
- [engine.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py)
- [models.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py)
- [presenters.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py)
- [dryrun.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/dryrun.py)
- [api.py](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py)
</cite>

## 目录
1. [接口总览](#接口总览)
2. [通用鉴权与返回值约定](#通用鉴权与返回值约定)
3. [POST /contracts/{pk}/request-modify：提出修改申请](#post-contractspkrequest-modify提出修改申请)
4. [POST /contracts/{pk}/modify/review：审核修改申请或内容](#post-contractspkmodifysubmit：提交最终修改内容)
5. [POST /contracts/{pk}/modify/submit：提交最终修改内容](#post-contractspkbackfillreview：补录合同超级管理员审核)
6. [POST /contracts/{pk}/backfill/review：补录合同的超级管理员审核](#post-contractspkbackfillreview：补录合同超级管理员审核)
7. [POST /contracts/plugins/{key}/dry-run：插件试跑](#post-contractspruginkdry-run插件试跑)
8. [修改环状态机 T6–T9](#修改环状态机-t6t9)
9. [ContractModRequest 关键字段语义与时机](#contractmodrequest-关键字段语义与时机)
10. [dry-run 与实际执行的差异](#dry-run-与实际执行的差异)
11. [超时判定 overdue 与催办流程](#超时判定-overdue-与催办流程)
12. [常见错误与排查建议](#常见错误与排查建议)

## 接口总览

合同引擎的「修改」和「补录审核」相关写操作集中在 `ContractWriteView`，它强制所有调用者满足 `IsAuthenticated` 与 `IsContractOperator`。`IsContractOperator` 要求当前用户已认证，且必须是系统超级管理员（`is_superuser`）或该比赛管理员；普通参赛选手只能查看、确认或按参与方角色执行受限操作，不能发起修改、不能进行任何审核。

| 方法 | 端点 | 业务目标 | 主要权限判断 |
| --- | --- | --- | --- |
| `POST` | `/contracts/{cid}/{pk}/request-modify` | 以参改身份为已落账合同提出修改申请 | 需 `act.contracts_modify`；参改可操作该公司 |
| `POST` | `/contracts/{cid}/{pk}/modify/review` | 超级管理员审核修改申请，或通过/驳回修改内容 | 仅超级管理员；按合同当前阶段区分 `request`/`content` |
| `POST` | `/contracts/{cid}/{pk}/modify/submit` | 申请方提交最终修改输入和参与方 | 需 `act.contracts_modify`；参改可操作该公司 |
| `POST` | `/contracts/{cid}/{pk}/backfill/review` | 超级管理员通过或驳回补录合同 | 仅超级管理员 |
| `POST` | `/contracts/plugins/{key}/dry-run` | 用真实公司字段预跑插件效果 | 仅超级管理员可试跑 |

除 `dry-run` 外，全部接口均位于比赛路由下，URL 中同时携带 `cid`（比赛标识）和 `{pk}`（合同主键）。请求体统一由视图读取 JSON 关键字段，再交给 `engine.py` 处理业务逻辑；响应通常返回序列化后的合同数据，失败时返回 `code` + `message` 的统一结构。

```mermaid
flowchart TB
    Client["客户端"] --> Rm["request-modify<br/>提申请"]
    Rm --> StageA["MOD_APPLYING"]
    StageA --> RevReq["modify/review 审核申请"]
    RevReq --> Edit["MOD_EDITING"]
    Edit --> Submit["modify/submit<br/>提交最终内容"]
    Submit --> ReviewContent["MOD_REVIEWING"]
    ReviewContent --> RevCont["modify/review 审核内容"]
    RevCont --> Exec{"是否通过?"}
    Exec -->|"是"| Roll["回滚旧落账并重执行"]
    Exec -->|"否"| Edit
    Backfill["新建 is_backfill 合同"] --> Br["BACKFILL_REVIEW"]
    Br --> BRev["backfill/review 审核"]
    BRev --> Draft["DRAFT"]
    BRev --> Posted["落账后 POSTED"]
```

**图表来源**
- [views.py:20-31](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L20-L31)
- [views.py:489-549](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L489-L549)
- [engine.py:2012-2220](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2012-L2220)

**章节来源**
- [views.py:144-156](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L144-L156)
- [views.py:489-549](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L489-L549)

## 通用鉴权与返回值约定

### IsContractOperator 权限边界

`IsContractOperator` 在 `has_permission` 中依次检查三个条件：用户对象存在、已通过认证、并且是 `superuser` 或当前比赛管理员。非管理人员进入任意写操作都会得到 `403`。注意该权限类只决定“能否碰这些写接口”；各端点内部还会再校验能力码、公司作用域和参改身份，因此 403 还可能来自更细粒度的守卫。

### 能力码与超管拦截

三个修改类接口各自额外获取能力：

- `ContractRequestModifyView`：`act.contracts_modify`。
- `ContractBackfillReviewView`：不依赖 `_require_capability`，直接校验 `can_manage_competition(request.user, cid)`。
- `ContractModifyReviewView`：同样直接校验 `can_manage_competition`。

若能力缺失，`_require_capability` 返回 403 并附带“当前角色没有该权限，请联系超级管理员”的消息；`can_manage_competition` 不通过则返回“仅超级管理员可操作”。这意味着 `modify/review` 与 `backfill/review` 不是走“具备修改能力”的路径，而是直接要求超级管理员身份。

### 统一成功结构

成功响应通常是 REST Framework 的 `Response(_contract_data(...), status=...)`，即按 `presenters._contract_data` 组装的合同详情对象，其中包含 `status`、`statusLabel`、`unifiedNumber`、`roundNo`、`parties`、`inputs`，以及当存在进行中的修改流程时挂载的 `pendingModification`。失败响应由 `_error` 构造，格式为：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `code` | 整数 | HTTP 码或业务码 |
| `message` | 字符串 | 面向前端的中文描述 |
| `details` | 字符串 | 扩展信息，当前实现始终为空 |

成功创建修改申请时返回 `HTTP/1.1 201 CREATED`，其余提交与审核后返回 `HTTP/1.1 200 OK`。

**章节来源**
- [views.py:122-142](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L122-L142)
- [views.py:24-36](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L24-L36)
- [presenters.py:73-106](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py#L73-L106)

## POST /contracts/{pk}/request-modify：提出修改申请

### URL 与方法

- 路径：`/contracts/{cid}/{pk}/request-modify`
- 方法：`POST`
- 请求体：`{ "reason": "需要填写的中文理由" }`

### 认证与权限

1. `IsAuthenticated` + `IsContractOperator`：必须登录，且为超管或比赛管理员。
2. `act.contracts_modify`：请求中必须具有该能力，否则返回 403。
3. 合同可见性：`get_object_or_404(Contract, pk=pk)` 加载目标合同。
4. 参改身份：必须至少属于合同某个参与方的「可操作公司」，否则返回“只有参与方可以申请修改”，403。

需要注意的是，虽然修改申请最终用于改变落账结果，但它的入口并不要求“该合同当前处于可修改状态”——状态守卫发生在后续引擎层。因此先拿到 403，还是进入引擎抛出 `ContractError`，取决于调用顺序；实际运维中最常见的 403 来自第 1、2、4 步。

### 核心逻辑

视图把 `reason` 透传给 `engine.request_modify(contract, user=request.user, reason=reason)`，然后记录审计动作 `CONTRACT_MOD_APPLY`，并把完整合同详情返回给前端。

引擎端 `request_modify` 会创建一条 `ContractModRequest` 记录，把申请人与理由落库，再把关联合同状态置为 `MOD_APPLYING`，最后向超级管理员广播“修改申请中”通知。审计日志载荷中包含申请单 ID 与理由。

### curl 示例

```bash
curl -X POST \
  'https://example.com/contracts/1/98765/request-modify' \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  --data-binary '{ "reason": "原料采购价格发生变化，需要同步调整产能" }'
```

### 典型成功响应要点

成功响应是一个含 `status = MOD_APPLYING` 的合同详情对象。若详情页渲染进行中修改流程，`pendingModification` 中将包含：

- `id`：`ContractModRequest.id`
- `status`：`APPLYING`
- `reason`
- `requestedByUsername`
- `createdAt`
- `reviewedBy`、`reviewedAt`、`reviewNote`：此时均为空
- `proposedInputs`、`proposedParties`：尚未提交，为空
- `submittedAt`、`submittedByUsername`：尚未提交，为空
- `contentReviewedBy`、`contentReviewedByUsername`、`contentReviewedAt`、`contentReviewNote`：尚未审核，为空

**章节来源**
- [views.py:489-508](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L489-L508)
- [engine.py:2012-2048](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2012-L2048)
- [models.py:150-214](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L150-L214)
- [presenters.py:128-162](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py#L128-L162)

## POST /contracts/{pk}/modify/review：审核修改申请或内容

### URL 与方法

- 路径：`/contracts/{cid}/{pk}/modify/review`
- 方法：`POST`
- 请求体关键字段：`{ "action": "approve" | "reject", "note": "审核意见" }`

### 认证与权限

该端点**不**使用 `_require_capability`，而是直接校验 `can_manage_competition(request.user, cid)`。只有具备竞赛管理权限的用户才能调用；返回“仅超级管理员可操作”，HTTP 403。因此即使调用了 `IsContractOperator` 基类，也仍会被这一显式守卫拦截。

### 申请审核与内容审核两种模式

视图根据合同当前状态动态选择阶段标签：

- 如果合同状态为 `MOD_REVIEWING`，说明是待审的最终修改内容，`stage = content`。
- 其他情况（主要是 `MOD_APPLYING`），`stage = request`。

随后调用 `engine.review_modify(contract, user=request.user, approve=approve, note=...)`。`action` 只要不是严格等于 `"reject"` 的小写形式就被视为批准。

#### 修改申请阶段（MOD_APPLYING → MOD_EDITING）

`review_modify` 在收到非 `MOD_REVIEWING` 的请求时做两件事：检查当前合同状态是否为 `MOD_APPLYING`，不符合就抛业务错误；符合后把合同状态改为 `MOD_EDITING`，代表申请已过、进入修改编辑期。

#### 修改内容阶段（MOD_REVIEWING → 执行或退回）

当合同状态已经是 `MOD_REVIEWING`，说明申请方已通过 `modify/submit` 提交了最终修改输入与参与方，进入内容审核期。此时：

- **驳回**：把申请单状态改为 `EDITING`，并写审核意见，让申请方可继续编辑后再次提交；合同回到 `MOD_EDITING`。
- **批准**：进入真正的执行分支——回滚原轮次的旧落账、重新运行检查与执行插件、应用新效果、递增 `round_no`，完成闭环。

#### 审核意见落盘位置

- 修改申请阶段的审核意见写入申请单的 `review_note`，对应 `view.note`。
- 修改内容阶段的审核意见写入 `content_review_note`，对应同一个端点传入的 `note`，但引擎内部通过 `content_reviewed_by/at` 与 `content_review_note` 分支处理。

```mermaid
sequenceDiagram
    participant Admin as "超级管理员"
    participant View as "ContractModifyReviewView"
    participant Engine as "review_modify"
    participant Request as "ContractModRequest"
    participant Contract as "Contract"

    Admin->>View: POST action + note
    View->>View: can_manage_competition()
    View->>Engine: review_modify(approve, note)
    alt 审批修改申请
        Engine->>Contract: 检查 status == MOD_APPLYING
        Engine->>Request: reviewed_by / reviewed_at / review_note
        Engine->>Contract: status -> MOD_EDITING
    else 审批修改内容
        Engine->>Request: content_reviewed_by / at / content_review_note
        Engine->>Contract: status == MOD_REVIEWING
        Engine->>Engine: rollback_round + recheck + execute
    end
    View-->>Admin: 带 pendingModification 的合同详情
```

**图表来源**
- [views.py:510-527](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L510-L527)
- [engine.py:2054-2157](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2054-L2157)
- [models.py:150-214](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L150-L214)

### curl 示例

```bash
curl -X POST \
  'https://example.com/contracts/1/98765/modify/review' \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  --data-binary '{ "action": "approve", "note": "价格变动已核实，同意调整投入量" }'
```

驳回示例：

```bash
curl -X POST \
  'https://example.com/contracts/1/98765/modify/review' \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  --data-binary '{ "action": "reject", "note": "未说明新增产能对应的新增采购合同" }'
```

**章节来源**
- [views.py:510-527](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L510-L527)
- [engine.py:2054-2157](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2054-L2157)

## POST /contracts/{pk}/modify/submit：提交最终修改内容

### URL 与方法

- 路径：`/contracts/{cid}/{pk}/modify/submit`
- 方法：`POST`
- 请求体关键字段：`{ "inputs": {...}, "parties": [...] }`

这两个字段都不是绝对必填——它们是可选的更新块。视图直接从请求体取值后透传至引擎；若未提供则不会改写申请单上的对应字段。

### 认证与权限

1. `IsAuthenticated` + `IsContractOperator`。
2. `act.contracts_modify` 能力，缺省即 403。
3. 参改身份：`_is_party_actor` 要求调用者对合同任一参与方公司具有可操作权限，否则返回“只有参与方（所辖管理员）可以提交修改”。

### 核心逻辑

`engine.submit_changes(contract, user, inputs, parties)` 的核心约束是：只有在 `MOD_EDITING` 状态下才接受最终内容提交，否则会抛出业务异常。进入分支后：

- 若传入了 `inputs`，写入 `proposed_inputs`。
- 若传入了 `parties`，写入 `proposed_parties`。
- 记录 `submitted_at` 与提交人的 `submitted_by`、`submitted_by_username`。
- 把申请单状态改为 `SUBMITTED`。
- 把合同状态改为 `MOD_REVIEWING`，表示“最终修改内容等待超级管理员审核”。

最后记录审计动作 `CONTRACT_MOD_SUBMIT`，载荷包含 `roundNo` 与 `stage = content`。

> **检查失败响应（2026-12-22 起）**：对暂存的新输入/参与方重跑插件 `check()` 未通过时，接口返回 `400`，`details` 附 `{kind:'contractCheck', checkpoint:'MODIFY', checkpointLabel:'修改后新检查', passed:false, count, problems:[…], contractId}`；`message` 保持原一行文案。注意 `_validate_inputs` 的输入项/参与方校验失败仍是普通 `ContractError`（message 前缀「修改内容校验失败」），`details` 为 `null`。

### curl 示例

```bash
curl -X POST \
  'https://example.com/contracts/1/98765/modify/submit' \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  --data-binary '{
    "inputs": { "purchaseAmount": 1200 },
    "parties": [
      { "role": "buyer", "companyId": 42 }
    ]
  }'
```

### 成功后 `pendingModification` 的关键值

| 字段 | 提交后取值 |
| --- | --- |
| `status` | `SUBMITTED` |
| `submitedAt` / `submittedByUsername` | 本次提交时间与用户名 |
| `proposedInputs` | 本次提交的 `inputs` |
| `proposedParties` | 本次提交的 `parties` |
| `contentReviewedBy` 等 | 仍未审核，为空 |

**章节来源**
- [views.py:529-542](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L529-L542)
- [engine.py:2159-2220](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2159-L2220)
- [presenters.py:128-162](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py#L128-L162)

## POST /contracts/{pk}/backfill/review：补录合同的超级管理员审核

### URL 与方法

- 路径：`/contracts/{cid}/{pk}/backfill/review`
- 方法：`POST`
- 请求体关键字段：`{ "action": "approve" | "reject", "note": "审核意见" }`

### 认证与权限

- 继承 `ContractWriteView`，需要 `IsAuthenticated` + `IsContractOperator`。
- 另外显式校验 `can_manage_competition`，非管理者直接返回“仅超级管理员可操作”，403。

这里不需要额外的 `act.contracts_modify` 能力码，因为它属于独立的补录审核通道。

### 与常规修改的区别

补录合同与普通合同在以下方面不同：

| 维度 | 常规合同 | 补录合同 |
| --- | --- | --- |
| 初始状态 | `DRAFT` | `BACKFILL_REVIEW` |
| 创建入口 | `create_contract(..., is_backfill=False)` | `create_contract(..., is_backfill=True)` |
| 首次审核 | 无此端点，正常合同走参与方确认链 | `backfill/review` 由超管审批 |
| 基准数据 | 当前合同财年数据 | 所补录财年末快照 |
| 定时器字段 | 正常回写 | 落账时只写审计不回写当前值 |
| 执行后同步 | 不涉及 | 非定时器公式字段同步到当前财年 |
| 超时统计 | 不纳入 | 纳入 `OVERDUE_STATUSES`，可触发催办 |

`review_backfill` 会把 `action.lower() != 'reject'` 映射为 `approve`，然后调用 `engine.review_backfill(contract, user=request.user, approve=approve, note=...)`。通过后合同进入 DRAFT，由参与方确认后再落到 `POSTED`；驳回后则回退为 `DRAFT`，由发起方重新填写并提交。

审核通过进入执行链后若补录基准检查未通过（`checkpoint=BACKFILL`），同样返回 `400` 且 `details` 附 `kind:'contractCheck'` 结构化问题清单（2026-12-22 起，详见合同生命周期接口页「检查失败留痕链路」）。

### curl 示例

```bash
curl -X POST \
  'https://example.com/contracts/1/98765/backfill/review' \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  --data-binary '{ "action": "approve", "note": "补齐 FY03 产能入库记录" }'
```

**章节来源**
- [views.py:544-549](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L544-L549)
- [models.py:44-98](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L44-L98)
- [engine.py:2012-2040](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2012-L2040)

## POST /contracts/plugins/{key}/dry-run：插件试跑

### URL 与方法

- 路径：`/contracts/plugins/{key}/dry-run`
- 方法：`POST`
- 请求体关键字段：`input` 通常由上层包装进 `inputs`；此外支持 `pluginVersion`、`companyIds`。

### 认证与权限

`permission_classes` 是 `[IsAuthenticated]`，也就是说任何人都可以访问这个端点的前提只是登录成功；真正的权限落在 `post` 内部的 `can_manage_competition(request.user, cid)`，不是超级管理员将返回 403。这一点与其余四个端点不同：它们默认要求 superuser 或比赛管理员。

### dry-run 的作用

`dry_run_contract_plugin` 用本比赛的真实公司信息、产业字段值、基础数据条目的值来构造插件上下文，并分别执行 `module.check` 与 `module.apply`。其目的是让比赛包作者与运营人员在启用某合同类型之前，判断：

- `check` 会不会误报；
- `apply` 会产生哪些效果；
- 引用型输入是否能解析到有效条目；
- 区域价、节点、城市、企业等数据来源是否可用。

### dry-run 的实际行为清单

| 项目 | dry-run | 实际执行 confirm / execute |
| --- | --- | --- |
| 读取公司、行业字段 | 是 | 是 |
| 解析引用条目 | 是 | 是 |
| 执行 `module.check` | 是 | 是 |
| 执行 `module.apply` | 是 | 是 |
| 收集效果列表 | 是 | 是 |
| 写入公司字段值 | 否 | 是 |
| 写 `ContractFieldEffect` 审计 | 否 | 是 |
| 写 `FieldLog` 字段变更日志 | 否 | 是 |
| 更新统一编号 | 否 | 是 |
| 更新执行时间、落账时间 | 否 | 是 |
| 递增 `round_no` | 否 | 是 |
| 触发超管通知与广播 | 否 | 是 |
| 异常表现 | 转成可读 `ContractError`，不抛 500 | 抛入事务与调用栈，可被重试逻辑捕获 |

### 参数传递细节

视图接收的是标准 JSON Body：

- `inputs`：类型为字典时透传，其他类型被当作 `None`。
- `companyIds`：类型为列表时逐元素转为 int，否则整体为 `None`。
- `pluginVersion`：空串时也允许，供插件版本控制场景使用。

dry-run 内部对引用与列表输入采用兜底策略：有调用方提供的就用，否则按字段类型生成样例，例如 `NUMBER` 取最小值或 `1`，`BOOL` 取真，`LIST` / `REF` 尝试取系统中第一条实体记录。若无法取得参考条目则静默返回空集合，不会中断整次试跑。

### curl 示例

```bash
curl -X POST \
  'https://example.com/plugins/contracts/contract_purchase/dry-run' \
  -H 'Authorization: Bearer <token>' \
  -H 'Content-Type: application/json' \
  --data-binary '{
    "inputs": {
      "productCode": "M-100",
      "quantity": 120
    },
    "companyIds": [42, 43],
    "pluginVersion": "2.1"
  }'
```

**章节来源**
- [views.py:470-488](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L470-L488)
- [dryrun.py:1-60](file://BusinessCompetitionManagerWeb/apps/competition/contracts/dryrun.py#L1-L60)
- [dryrun.py:113-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/dryrun.py#L113-L190)
- [api.py:1-130](file://BusinessCompetitionManagerWeb/plugins_runtime/api.py#L1-L130)

## 修改环状态机 T6–T9

### 状态与流转

| 阶段编号 | 合同状态 | 修改申请状态 | 关键动作 | 下一步可能 |
| --- | --- | --- | --- | --- |
| T6 | — | `APPLYING` | 提出修改申请，冻结参与方资源 | `MOD_EDITING` |
| T7 | `MOD_APPLYING` | `APPLYING` | 超管审核申请 | `MOD_EDITING`（通过）或保留（驳回前序阶段不进入内容审核） |
| T7 | `MOD_EDITING` | `EDITING` | 申请方编辑并修改输入、参与方 | `MOD_REVIEWING` |
| T8 | `MOD_REVIEWING` | `SUBMITTED` | 申请方提交最终内容 | `MOD_REVIEWING` |
| T9 | `MOD_REVIEWING` | `SUBMITTED` | 超管审核最终内容 | 批准→回滚旧落账并重执行；驳回→`EDITING` |

主链仍然是 `DRAFT → PENDING_PARTY → PENDING_EXEC → EXECUTED → POSTED`，修改环只在 `POSTED` 之后挂接：`POSTED → MOD_APPLYING → MOD_EDITING → MOD_REVIEWING → 新轮次 POSTED`。

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> PENDING_PARTY
    PENDING_PARTY --> PENDING_EXEC
    PENDING_EXEC --> EXECUTED
    EXECUTED --> POSTED
    POSTED --> MOD_APPLYING : "request-modify"
    MOD_APPLYING --> MOD_EDITING : "modify/review 批准申请"
    MOD_EDITING --> MOD_REVIEWING : "modify/submit 提交最终内容"
    MOD_REVIEWING --> EDITING : "modify/review 驳回内容"
    MOD_REVIEWING --> POSTED : "modify/review 批准并执行"
    POSTED --> BACKFILL_REVIEW : "创建 is_backfill 合同"
    BACKFILL_REVIEW --> DRAFT : "backfill/review 通过"
    BACKFILL_REVIEW --> DRAFT : "backfill/review 驳回"
```

**图表来源**
- [models.py:20-43](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L20-L43)
- [models.py:150-214](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L150-L214)
- [engine.py:2012-2220](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2012-L2220)

### 回滚与重执行的闭环

批准修改内容后，引擎并不是简单覆盖字段，而是：

1. 用 `rollback_round` 逆序重放上一轮的效果，恢复数值、容器与区域字段。
2. 按新轮次重新计算并写出新的 `ContractFieldEffect`。
3. 增加 `round_no`。
4. 更新统一编号、落账时间及轮次元信息。
5. 对涉及的公式字段重新重算。
6. 对补录合同刷新目标财年末快照。
7. 广播公司数据更新。

这样，无论历史上有过多少次修改与执行，每一轮都保留独立不可变审计行，便于界面按轮次回放检查依据与字段变化。

```mermaid
flowchart LR
    Approved["批准 MOD_REVIEWING"] --> Roll["rollback_round<br/>逆序重放效果"]
    Roll --> Recalc["重新执行插件效果"]
    Recalc --> NewRound["round_no + 1"]
    NewRound --> Effects["写新轮次 FieldEffect"]
    Effects --> Notify["重算公式<br/>广播公司刷新"]
    Notify --> Done["新轮次生效"]
```

**图表来源**
- [engine.py:600-680](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L600-L680)
- [engine.py:2097-2157](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2097-L2157)

**章节来源**
- [engine.py:600-680](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L600-L680)
- [engine.py:2012-2220](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2012-L2220)

## ContractModRequest 关键字段语义与时机

`ContractModRequest` 是修改流的信息载体。它把一次“想怎么改”与“谁在什么时候改”与“审核人是谁”解耦到一行记录里。

| 字段 | 类型 | 写入时机 | 业务含义 |
| --- | --- | --- | --- |
| `reason` | `TextField` | `request_modify` | 修改申请理由，必填；前端应要求填写 |
| `status` | `CharField` | 每个状态跳转 | `APPLYING` → `EDITING` → `SUBMITTED` → `APPROVED` / `REJECTED` |
| `requested_by` / `requested_by_username` | `BigIntegerField` / 字符串 | `request_modify` | 提出修改申请的参改账号与其显示名 |
| `reviewed_by` / `reviewed_at` / `review_note` | 审核三件套 | `review_modify` 申请阶段 | 第一次超管审核申请的结果与备注 |
| `proposed_inputs` | `JSONField` | `submit_changes` | 申请方认为应该落地的新输入 |
| `proposed_parties` | `JSONField` | `submit_changes` | 申请方认为应该使用的最终参与方 |
| `submitted_at` / `submitted_by` / `submitted_by_username` | 时间+账户 | `submit_changes` | 谁提交了最终修改内容 |
| `content_reviewed_by` / `content_reviewed_by_username` / `content_reviewed_at` / `content_review_note` | 内容审核四件套 | `review_modify` 内容阶段 | 最终修改内容的审批痕迹 |

### proposed_inputs 与 proposed_parties

这两个字段不立即生效，只是候选值。只有 `submit_changes` 能写入它们，而且前提是合同当前状态为 `MOD_EDITING`。它们的作用是：让超级管理员在执行前能看到“这次真正要改什么”，从而拒绝不合规或遗漏的配合项（比如改了采购量但没有同步参与方或下游合同）。

### submitted_by / submitted_at

这是二次确认标记：`MOD_EDITING` 下的第一次 `submit_changes` 会写入；此后再次提交同一份内容也会重写 `proposed_inputs`、`proposed_parties`、`submitted_at` 与提交人信息，形成“最新提案”的时间戳，方便后台筛选最近一次修改。

### content_reviewed_by / content_reviewed_at / content_review_note

这三个字段只由内容阶段使用。申请阶段使用的是另一组审核字段，因此“审核申请”和“审核最终修改内容”不会互相覆盖。界面展示 `pendingModification.contentReviewNote` 时，前者为空。

```mermaid
classDiagram
    class Contract {
        +status
        +round_no
        +is_backfill
        +posted_at
    }
    class ContractModRequest {
        +requested_by
        +requested_by_username
        +reason
        +status
        +reviewed_by
        +reviewed_at
        +review_note
        +proposed_inputs
        +proposed_parties
        +submitted_by
        +submitted_at
        +content_reviewed_by
        +content_reviewed_at
        +content_review_note
    }
    class ContractFieldEffect {
        +op
        +value_raw
        +before_raw
        +after_raw
        +round_no
    }
    Contract "1" --> "many" ContractModRequest : "修改流程"
    Contract "1" --> "many" ContractFieldEffect : "每轮效果"
```

**图表来源**
- [models.py:20-214](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L20-L214)

**章节来源**
- [models.py:150-214](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L150-L214)
- [presenters.py:128-162](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py#L128-L162)
- [engine.py:2012-2220](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2012-L2220)

## dry-run 与实际执行的差异

dry-run 的价值在于「安全预览」。它复用引擎与插件的数据源，但刻意绕过落库路径。理解这条分叉可以避免把测试数据污染到生产比赛库。

| 环节 | dry-run | confirm / submit / execute |
| --- | --- | --- |
| 上下文构造 | `build_context` 的等价过程 | 同 |
| check 输出 | 转换为文本问题列表 | 转换失败则抛 `CheckFailedError` |
| apply 输出 | 返回 effect 列表 | 交给 `apply_effects` 处理 |
| 字段赋值 | 不调用 `_write_value` | 写入 `CompanyFieldValue` |
| 效果审计 | 不调用 `ContractFieldEffect.objects.create` | 写入不可变效果表 |
| 字段日志 | 不调用 `write_field_log` | 写入 `FieldLog` |
| 计时器字段 | 不适用 | 可能仅写审计不回写当前值 |
| 区域字段 | 不调 `apply_region_effect` | 校验后落区并留日志 |
| 事务 | 无比赛库事务包裹 | `comp_atomic()` 包裹 |
| 广播与消息 | 不发 | 发通知与资源变更广播 |

dry-run 还做了防御性设计：插件异常统一经 `_call_plugin` 转换成 `ContractError`，而不是把 Python 堆栈作为 500 抛给前端。这使它在自动化检查脚本中也更稳定。

对比之下，`confirm` 与 `execute` 走的都是 `run_locked` + `comp_atomic()` 路径，保证检查失败记录、字段写入与审计行要么全成功、要么全回滚。

**章节来源**
- [dryrun.py:113-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/dryrun.py#L113-L190)
- [engine.py:330-365](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L330-L365)
- [engine.py:573-605](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L573-L605)

## 超时判定 overdue 与催办流程

### presenters 中的 overdue 标记

`overdue` 是一个派生布尔字段，不在数据库直接存储，而是在 `presenters._contract_data` 中计算。判定条件是：

1. `contract.status` 属于 `MOD_APPLYING`、`MOD_REVIEWING` 或 `BACKFILL_REVIEW`；
2. `updated_at` 不为空；
3. `timezone.now()` 与 `updated_at` 的时间差超过 `settings.CONTRACT_OVERDUE_HOURS` 小时。

这意味着：只要状态落入三类待处理单据，并以 `updated_at` 衡量“上次真正产生状态变化”的时间，后端就能直接判断是否需要前端标红或提示“久未处理”。

### 服务端过期与自动解冻

引擎侧还有两个互补机制：

- `is_overdue(contract, now)`：只查状态是否在 `OVERDUE_STATUSES` 内，以及 `updated_at <= now - timedelta(hours=settings.CONTRACT_OVERDUE_HOURS)`。它比 `presenter` 更接近底层判断，可用于定时任务。
- `expire_stale_freezes()`：按 `settings.CONTRACT_FREEZE_TIMEOUT_HOURS` 把长期无人处理的冻结标记为 `unfrozen_at`，避免全公司资源因一个卡住的合同一直冻结。
- `notify_overdue(contract, now)`：给比赛超级管理员和申请人发送两类消息，但**只设置 `overdue_notified_at`，不动 `updated_at`**。源码注释明确解释了原因——如果更新时间被催办逻辑改写，超时判定和排序都会被带偏。

### 催办通知的双向语义

| 收件人 | 通知类型 | 标题主体 | 作用 |
| --- | --- | --- | --- |
| 超管 | `CONTRACT_OVERDUE` | “合同 X 的 Y 已超过 N 小时未处理” | 催促管理员审核 |
| 申请人 | `CONTRACT_OVERDUE_WAIT` | “合同 X 的 Y 仍在审核中” | 告知排队未动，避免重复打扰 |

**章节来源**
- [presenters.py:73-106](file://BusinessCompetitionManagerWeb/apps/competition/contracts/presenters.py#L73-L106)
- [engine.py:700-760](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L700-L760)
- [engine.py:770-830](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L770-L830)

## 常见错误与排查建议

### 必填理由缺失

`request-modify` 的请求体会调用 `request.data.get('reason') or ''`，并把空串传给 `engine.request_modify`。若上游校验缺失，引擎层通常会在后续状态或审计字段处暴露不一致，而不会立刻返回友好错误。排查建议：

1. 先在 API 层确认 `reason` 是否存在于请求体中。
2. 若已为空串，检查 `_validate_inputs` 以外的前置校验；必要时代码路径上为 `reason not in (None, '')` 直接返回 `_error('缺少修改理由', 400)`。
3. 由于 `reason` 是 `TextField`，数据库不会拒绝空值，所以空理由只能通过审计日志反查原因。

### 修改链中断：当前不在 APPLYING / EDITING / SUBMITTED

修改环要求每个操作出现在正确状态：

- `modify/review` 处理申请时要求 `MOD_APPLYING`。
- `submit/modify` 要求 `MOD_EDITING`。
- `submit/modify` 内容阶段处理要求 `MOD_REVIEWING`。
- 常规合同执行还会受 `_assert_no_active_modification` 阻止：参与方公司有其他合同冻结时，该合同不能落地。

如果前端反复失败，优先看 `pendingModification.status` 与 `contract.status`。常见情况是：

- 申请已被驳回，但前端仍显示“提交最终内容”按钮；
- 第二次修改未重新申请，直接跳过了 `request-modify`；
- 审核通过后已经重新落账，又拿旧 `pk` 重复执行修改。

### 审核人非超级管理员（403）

`modify/review` 和 `backfill/review` 都调用 `can_manage_competition(request.user, cid)`。若当前用户只是普通管理员但不是竞赛管理员，会返回 403。排查步骤：

1. 确认调用方 token 对应的用户在当前 `cid` 的 `CompetitionMembership` 中为 `ADMIN` 且活跃。
2. 确认路由前缀确实带了正确的 `cid`。
3. 若只是需要“能调用”，不要误以为有了 `act.contracts_modify` 就够了——这两个接口不走 `_require_capability`。

### 参改权限 403

- `request-modify` 与 `modify/submit` 使用 `_is_party_actor`：只有对合同某公司具可操作权的人才行。
- `modify/submit` 明确返回“只有参与方（所辖管理员）可以提交修改”。
- 如果是参赛代表账号，会被 `IsContractOperator` 直接拦住。

### 修改期间字段被拒改

`assert_field_writable` 会检查 `ContractFreeze`：只要存在未解冻且涉及该字段或全公司的冻结记录，就抛出合同正在修改的错误。此时不应重试落账，而应先回到修改审批或等冻结到期。

### dry-run 返回空结果

若 dry-run 只返回空 effects，可能原因是：

- 插件 `apply` 返回了空列表而非 `None`；
- 引用类型条目不存在，`_selection_table` 与 `_resolve_selection_item` 返回空；
- 公司为空，dry-run 只能取按 ID 过滤结果的前若干条。

可在 dry-run 的返回值中查看 `problems` 和 `warnings` 两个字段，它们是 plugin 侧问题的可读汇总。

**章节来源**
- [views.py:489-549](file://BusinessCompetitionManagerWeb/apps/competition/contracts/views.py#L489-L549)
- [engine.py:820-880](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L820-L880)
- [engine.py:2012-2220](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2012-L2220)
- [dryrun.py:60-113](file://BusinessCompetitionManagerWeb/apps/competition/contracts/dryrun.py#L60-L113)