# API 契约

> 所有接口挂 `/api` 前缀；REST + JWT（`Authorization: Bearer <access>`）。
> 比赛域接口统一为 `/api/competitions/{cid}/...`，由多库路由解析到对应比赛库。
> 请求头约定：`X-Competition-Id`（缺省时按 URL 解析）、`X-Trace-Id`、`X-Device-Screen`。
> 错误响应统一：`{ code, message, details }`；成功响应均为 camelCase JSON。
>
> 本文以代码为准。本次按 `12e1c31` 核对合同、比赛包、原料、财年和股票自动推进，并补充 2027-01-02 的直接导入与快照校正说明。下方按月排列的变更记录仅供追溯，接入请查看对应业务章节。

## 2026-11 接口变更

| 变更 | 说明 |
| --- | --- |
| **移除** `GET /competitions/{cid}/contracts/export` | 合同 xlsx 导出功能已删除（连同前端按钮/API） |
| 合同列表分页 | `?page&pageSize&status&q`，默认 50/页、上限 200（可用 `.env` 的 `CONTRACT_PAGE_SIZE*` 调整） |
| 合同增量同步 | `?updatedAfter=<ISO>&limit=`，默认 500、上限 1000 |
| 后台任务 | `GET /competitions/{cid}/jobs` 查询任务，`GET .../jobs/{id}` 查询进度。通用 POST 不接受比赛包导入，请使用 `POST .../package`。 |
| 工具箱计时器 | `GET/POST /competitions/{cid}/timers`、`PATCH/DELETE /competitions/{cid}/timers/{id}`（按用户隔离） |
| 基础数据下拉 | `GET /competitions/{cid}/basedata/{table}?nodeType=城市点位` 等，支持按节点类型过滤 |
| WebSocket | `ws://.../ws/notifications?token=<access>`；token 只用于握手，不写入访问日志 |

## 2026-12 接口变更

> 本轮按代码逐条核对（2026-12-15 基线 HEAD 8bc70e4；2026-12-17 按 HEAD 806e9cd 增补下文各行）。`补录` = 代码已存在但 2026-11 文档漏记；`修正` = 原文档与代码不符；`新增` = 2026-11-25 之后新增。不重复 2026-11 变更。

| 变更 | 说明 |
| --- | --- |
| **修正** 比赛级超管身份取消 | 比赛内身份只剩 `ADMIN`（管理员）/ `PLAYER`（参赛代表）；原「比赛超级管理员」身份已由迁移 `0003_restore_admin_identity` 并入管理员，`IsSystemOrCompetitionSuperAdmin` 现等价于 `is_superuser`，`can_manage_competition()` 仅系统超管通过（`memberships/models.py` L11-13、`common/permissions.py` L31-38、`common/authority.py` L103-107） |
| **修正** 合同写权限 | 创建/提交/重试执行/申请修改/提交修改仅系统超管或管理员；确认/拒绝/终止由所辖参与方的管理员执行；参赛代表不再能操作任何合同写动作（`contracts/views.py`） |
| **修正** 参赛代表只读 | 合同创建/提交/确认/拒绝/终止、申请/提交修改只允许系统超管或管理员；能力矩阵禁止给 `PLAYER` 写 `act.*`（`capabilities.py`、`permissions_view.py`） |
| **修正** 公司字段值仅超管 | 手工修改公司字段值固定仅系统超管（`companies/views.py`）；`act.companies` 现在只表示「操作公司（合同参与方 / 股票账户）」 |
| **移除** `POST /competitions/{cid}/contracts/{id}/modify/other-party` | 无对应路由/视图，`other_party_approvals` 字段已删除（迁移 `0013_remove_other_party_approvals`） |
| **修正** 合同删除 | 仅超级管理员可软删除未落账且处于允许状态的合同，已落账合同只能终止并保留历史。 |
| **修正** 合同可见性 | 仅系统超管全量；其他角色按可见公司（管理员=所辖∪本队，参赛代表=本队，另含本人创建的合同）过滤（`contracts/views.py` L38-57） |
| **文档补充（非新增）** 健康检查 | `GET /api/health` 早已存在，本文此前漏记：公开，豁免数据库背压但仍受 API 限流并记网络日志（`urls.py` L8-14、`common/middleware.py` L55） |
| **补录** 更新日志 | `GET/POST /update-logs`、`GET /update-logs/latest`、`POST /update-logs/{id}/read`（`accounts/urls.py` L13-15） |
| **补录** 角色权限矩阵 | `GET/PUT /competitions/{cid}/permissions`（`competitions/urls.py` L12-13） |
| **补录** 合同操作 | `PATCH /contracts/{id}`、`POST .../reject`、`.../terminate`、`.../retry-execute`、`POST /contracts/plugins/{key}/dry-run`（`contracts/urls.py` L7-16） |
| **补录** 区域字段（公式 2026-11-27 新增；财年定时器 2026-12 新增；按财年存储 2026-12） | `GET /competitions/{cid}/region-fields`、`GET/PATCH /regions/by-name/{name}/field-values[/{key}]`，支持公式、内置键 `consumerDemand` 与财年定时器；值按区域×财年存储，接口默认当前/最新财年（`regions/urls.py` L18-23） |
| **补录** 产业字段治理 | `PATCH /industry-fields/{key}`（分组/顺序/启停）、`POST /industry-fields/reorder`（`industries/urls.py` L9-12） |
| **补录** 公司区域 | `PATCH /companies/{id}/region`（`companies/urls.py` L12） |
| **补录** 字段日志 | `GET /competitions/{cid}/logs/fields/companies`；字段日志查看改由 `view.fieldlogs` 能力控制（默认仅系统超管）（`fieldlogs/views.py` L24-56） |
| **补录** 结算试算 / 导出 | `POST /settlement/preview`、`GET /settlement/export`（xlsx）（`settlement/urls.py` L11-12） |
| **补录** 地图配置 / QGIS 导入 | `GET /basedata/map-settings`、`POST /basedata/map-import`（`.zip` / `.qgz`）（`basedata/urls.py` L9-10） |
| **新增** 检查失败结构化响应（2026-12-22） | 合同五个检查触发接口（submit / confirm / retry-execute / modify/submit / backfill/review）在插件检查未通过时，400 响应的 `details` 附带结构化检查结果：`{kind:'contractCheck', checkpoint, checkpointLabel, passed:false, count, problems:[原文列表], contractId}`；`message` 保持原一行文案不变（`contracts/views.py` `_check_failure_details`） |
| **补录** 股票模块 | `/competitions/{cid}/stock/*`（11 条路由：行情/交易/资金账户/同步），见 §12（`stock/urls.py`） |
| **更名（2026-12-17）** 学校 → 商社 | 原「学校」概念全栈更名为「商社」：模型 `School`→`Firm`（应用 `firms`）、`User.school`→`User.firm`、`Competition.host_schools`→`Competition.host_firms`；接口 `/schools`→`/firms`、`schoolId`→`firmId`、`school`/`schoolName`→`firm`/`firmName`、`hostSchoolIds`/`hostSchoolNames`/`hostSchoolId`/`hostSchoolName`→`hostFirmIds`/`hostFirmNames`/`hostFirmId`/`hostFirmName`；原学校数据不迁移（商社记录与主办商社关系清空重建） |
| **补录** 商社详情 / 我的纪念票 | `GET/PATCH/DELETE /firms/{id}`、`GET /me/tickets`（`firms/urls.py` L7、`profiles/urls.py` L7） |
| **新增（2026-12-01）** 字段类型 | 产业字段新增 `DICT` / `LIST`；合同效果 `ADD/SUB` 支持字典/列表容器语义（提交 `7b54745`、`1d84299`） |
| **新增（2026-12-16）** 导入冻结逃生口 | `POST /competitions/{cid}/package-requests/force-unfreeze`（仅系统超管；`{reason?}` → `{ok, unfrozen, failedJobs}`；未冻结返回 409）：解除 `rules_frozen`，将卡住的 PENDING/RUNNING 导入任务标 FAILED，并广播 `packages`（`packages/urls.py`、`global_/jobs/services.py`） |
| **补充（2026-12-16）** 无财年合同落账 | 非补录且未绑定 `fiscalYearId` 的合同，落账时若存在进行中财年自动挂到该 OPEN 财年（效果、字段日志、公式重算一并跟随）；无进行中财年维持原行为（`contracts/engine.py`） |
| **补充（2026-12-16）** 回滚冻结守卫 | 其他合同修改冻结期间，回滚本合同涉及被冻结公司字段返回 400；本合同自身修改重落账不受影响（`contracts/engine.py`） |
| **修正（2026-12-16）** 区域内公司口径 | `Company.region` 外键 ∪ `location` 字段值（支持多值分隔）命中该区域任一地图节点名；区域总览、需求重算、`consumerDemand` 公式同口径；`consumerDemand` 为公司各归属区域需求合计（`regions/services.py`、`industries/services.py`） |
| **补充（2026-12-16）** 区域改名同步与校验 | `PATCH /regions/{id}` 改名同步 `MapNode.region` 与公司 `location` 值（写 FieldLog）；区域字段值按类型校验（NUMBER 有限值 / BOOL / DATE，非法 400）；批量 `regions/field-values` 的 `names` 上限 200（`regions/views.py`） |
| 比赛包上传边界 | 仅系统超管可直接导入未结束比赛，后台任务执行前复查权限和比赛状态。 |
| **补充（2026-12-16）** 股票/文件/消息 | 撤单在轮次推进中返回 409；`bindFieldId` 同一公司同一字段仅允许一个 COMPANY 账户绑定；地图背景读取要求本比赛成员或超管（`can_read_competition`）；消息图片仅校验单张 ≤5MB（无张数上限） |

## 1. 账号 / 认证

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/auth/register` | 注册 `{username, password, email, displayName, firmId?}`——`displayName` 为**真实姓名，必填**（≤100，全站展示用）；密码 8–128 位并通过 Django 密码强度校验（常见密码/纯数字/与账号相似会被拒） |
| POST | `/auth/login` | 登录 `{username, password}` → `{access, refresh, user}` |
| POST | `/auth/refresh` | 刷新 `{refresh}` → `{access}`（校验 tokenVersion；改密/停用后旧 refresh 失效） |
| GET | `/me` | 个人信息（含 memberships：各比赛身份） |
| PATCH | `/me` | 更新 `{displayName?, avatar?, email?, firmId?}` → 用户信息（含 memberships） |
| GET | `/me/devices` | 本人登录设备列表 |
| GET/POST | `/update-logs` | 更新日志列表（最近 100 条）/ 发布 `{version, title, content}`（仅系统超管；版本号唯一） |
| GET | `/update-logs/latest` | 当前账号是否需要看更新：`{log, shouldShow}`（按已读游标；无日志时 `log=null`） |
| POST | `/update-logs/{id}/read` | 关闭更新弹窗后推进已读游标 `{seen}`（只前进不后退） |

## 2. 商社 / 比赛 / 成员

| 方法 | 路径 | 说明 |
|------|------|------|
| GET/POST | `/firms` | 商社列表（GET 公开，`?q=`，最多 200 条）/ 创建 `{name, region?}`（系统超管） |
| GET/PATCH/DELETE | `/firms/{id}` | 商社详情（公开）/ 改名、改地区 / 删除（写=系统超管；删除后账号的商社置空） |
| GET/POST | `/competitions` | 比赛列表（系统超管全量；其他用户仅本人有身份的比赛）/ 创建 `{name, code?, coverImage?, ticketImage?, hostFirmIds[]（必填，兼容 hostFirmId）, location?, staffingInfo?}`（系统超管） |
| GET | `/competitions/{cid}` | 比赛详情（含 code/status；非成员 403） |
| PATCH | `/competitions/{cid}/meta` | 完善比赛信息 `{name?, code?, coverImage?, ticketImage?, hostFirmIds?, location?, staffingInfo?}`（系统超管） |
| POST | `/competitions/{cid}/transition` | 生命周期 `{target}`：CREATED→PACKAGE_IMPORTED→ENROLLING→RUNNING→SETTLING→CLOSED（系统超管） |
| POST | `/competitions/{cid}/rollback` | 受控回退到更早状态 `{target, note?}`（系统超管；写 `CompetitionStatusEvent` 审计） |
| POST | `/competitions/{cid}/cancel` | 取消比赛 `{note?}`：状态置 CLOSED，审计 action=CANCEL（系统超管） |
| GET | `/competitions/{cid}/status-events` | 状态变更审计（系统超管，最近 100 条） |
| GET/PUT | `/competitions/{cid}/permissions` | 角色权限矩阵：GET 返回 `{roles, capabilities, matrix, defaults}`（登录用户）；PUT `{matrix}` 整体保存（系统超管） |
| GET/POST | `/competitions/{cid}/members` | 成员列表（仅 `isActive=true`）/ 指派 `{username, identity, managedCompanies?}`（系统超管；identity ∈ ADMIN/PLAYER） |
| PATCH | `/competitions/{cid}/members/{mid}` | 调整 `{identity?, managedCompanies?, isActive?}`（系统超管） |

## 3. 组队 / 激活码（M2）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET/POST | `/competitions/{cid}/teams` | 队伍列表（含 `companyId`/`companyName`，未分配为空串）/ 队长建队 `{name, industryChoice[], industryAdjustAccepted[]}`；**必须先进入本比赛**（见下） |
| GET | `/competitions/{cid}/teams/{tid}` | 队伍详情（成员、产业志愿） |
| POST | `/competitions/{cid}/teams/{tid}/join-codes` | 生成组队码 `{maxUses?}`（队长） |
| POST | `/competitions/{cid}/teams/join` | 凭组队码加入 `{code}`；同样**必须先进入本比赛** |
| PATCH | `/competitions/{cid}/teams/{tid}/industry` | **手动调整队伍产业** `{industryFinal, industryChoice?, industryAdjustAccepted?}`（系统超管）；同步创建/更新公司并回填产业初始值 |
| POST | `/competitions/{cid}/teams/{tid}/company` | **分配/修改队伍公司** `{industryKey, companyName}`（系统超管）→ 建/改公司（一队一公司）并按产业回填初始字段值；产业须已导入；分配后公司由**所辖管理员**管理，参赛代表只读 |
| GET | `/competitions/{cid}/industries` | 本比赛**已导入**的产业插件 `[{key, name, version}]`（分配公司选产业用；比赛成员可见） |
| GET | `/competitions/{cid}/industry-fields` | 本比赛产业字段元数据（默认仅启用字段，`?includeInactive=1` 含停用）：`[{id, key, name, fieldType, dataTable, industryKey, pluginKey, industryKeys, formula, isCalculated, timerEnabled, timerTrigger, timerOp, timerValue, timerValueField, group, order, active}]`（比赛成员可见；同名键按产业各自返回一行） |
| PATCH | `/competitions/{cid}/industry-fields/{key}` | 字段治理 `{group?, order?, active?, industryKey?}`（系统超管；写 `SCHEMA_CHANGE` 字段日志；同名键在多个产业存在时必须带 `industryKey`） |
| POST | `/competitions/{cid}/industry-fields/reorder` | 按 `{keys: [...]}` 或 `{items: [{industryKey,key}]}` 顺序重排字段（系统超管）→ `{ok, count}`；同名键需用 `items` |
| GET/POST | `/competitions/{cid}/invites` | 激活码列表 / 生成 `{identity?, maxUses?, validDays?, note?}`（超管） |
| POST | `/invites/redeem` | 凭激活码加入比赛 `{code}` → 获得比赛内身份 |

> **公司权限口径（2026-12 调整）**：`user_company_ids`（可查看：队长 + 队员）与
> `user_operable_company_ids`（可操作范围：队长、所辖管理员/超管）分离，且叠加能力开关——
> 参赛代表没有 `act.companies`，公司字段与合同只读；但**队长可以操作本队公司的股票账户**
> （§12，不依赖该能力）；
> **公司字段值手工修改仅系统超管**；合同写操作只允许管理员（所辖公司）或系统超管；
> 参赛代表可查看本公司合同/行情/公司表格，但不能修改字段、不能创建/提交/确认/拒绝/终止合同，
> 也不能申请或提交修改。
> **兼任**：管理员同时当队长/队员时，本队公司与所辖公司**取并集**（查看并集；
> 操作＝所辖公司 ∪ 本人任队长的队伍公司），避免"既当裁判又参赛"的人看不到自己公司。
>
> **组队准入（2026-10）**：**队伍归属比赛**——没进入比赛就不能建队/进队。建队与
> 凭组队码进队都要求调用者已有**有效**成员身份（激活码兑换或管理员添加），否则 403：
> 未加入 →「请先加入本比赛（激活码 / 管理员添加）后再组队」；身份被停用 →
> 「你的参赛身份已被停用，请联系管理员」。**不会**因为组队而自动补成员身份。

## 4. 比赛包 / 合同类型 / 插件（M1）

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/competitions/{cid}/package` | 仅系统超管。multipart `file` 直接导入，成功返回 201 和导入报告，失败返回 422；表单 `async=1` 先保存文件并返回 202 和 `{job}`，由后台任务复查权限、比赛结束状态和导入冻结状态。同步导入在比赛已结束或正在导入时返回 409 / 423。不导入基础数据、公司数据或合同实例。 |
| POST | `/competitions/{cid}/package-requests/force-unfreeze` | 强制解冻（人工止血）：解除规则冻结，将卡住的 PENDING/RUNNING 导入任务标为 FAILED 并广播 `packages`；`{reason?}` → `{ok, unfrozen, failedJobs}`，未处于冻结返回 409（系统超管） |
| GET | `/competitions/{cid}/packages` | 导入历史（最近 20 条，含报告；系统超管） |
| GET | `/competitions/{cid}/contract-types` | 合同类型 schema `[{key, name, version, numberPrefix, partyRoles, inputSchema}]`（比赛成员可见） |
| GET | `/plugins` | 插件注册表（系统超管，`?kind=CONTRACT\|INDUSTRY`、`?competitionId=` 只看该比赛导入的插件） |

## 5. 合同（M3/M4，状态机见 `apps/competition/contracts/models.py`）

完整流转见[合同状态机](合同状态机.md)。

- 普通合同从 `DRAFT` 开始，补录合同先经 `BACKFILL_REVIEW`。提交检查通过后进入 `PENDING_PARTY`，末方确认后自动执行。成功进入 `POSTED`，失败进入 `EXEC_FAILED`。
- `EXEC_FAILED` 可按 `availableActions` 选择 `retry` 或 `returnToDraft`。重试沿用原签署。退回草稿保留编号和历史记录，重新提交后须全员重签。两项请求均须携带最新的 `actionVersion`。
- 修改依次经过 `MOD_APPLYING → MOD_EDITING → MOD_REVIEWING → MOD_SIGNING`。末方签署与重落账成功后新版进入 `POSTED`。失败则保留原账并停留在 `MOD_SIGNING`。
- 所辖管理员申请终止已落账合同时进入 `TERM_REVIEW`，驳回或撤销回到 `POSTED`，批准进入 `CANCELLED`。超管可预览影响、填写原因后直接终止，进行中的修改申请同时取消。申请超时只提醒。

> **账本口径**：`ledger` 模块只存合同冻结（`ContractFreeze`）；真正的“账”是
> `ContractFieldEffect` 不可变效果链——按 `round_no` 重放当前轮次效果得到 `replayValue`，
> 与真实字段值比对出 drift。它不是复式会计账本，系统不保证「资产=负债+权益」；
> 回滚不再简单逆写快照：每条落账记录保存落账时字段定义快照；字段写入另按 `FieldChange`
> 变更链保存操作语义（人工/合同/股票/定时器/补录同步/公式重算），回滚旧 SET 时从落账前值
> 重放后续变更，保留后续修改；每轮按 `ContractRollback` 记录幂等，禁止重复回滚。

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/competitions/{cid}/contracts` | 合同列表（**服务端分页 + 薄字段**）：`?page&pageSize&status&q`（`q` 匹配名称/统一编号）→ `{items, total, page, pageSize}`；**增量同步**：`?updatedAfter=<ISO>&limit=` → `{items, serverTime, hasMore, mode:'delta'}`（翻页时同时回传上次 `serverTime` 作为 updatedAfter 和 `afterId`，删除和权限变化后重新加载全量列表）。可见性：系统超管全量；其余按 `user_company_ids` 过滤（管理员=所辖∪本队∪本人创建的合同、参赛代表=本队），JSONB containment + GIN 索引 |
| POST | `/competitions/{cid}/contracts` | 创建草稿 `{contractTypeKey, pluginVersion?, name?, parties[{role, companyId}], inputs{}, isBackfill?, fiscalYearId?}`（仅系统超管/管理员）。创建前运行一次插件检查，通过后保存草稿并记录 `CREATE` 检查；未通过返回 400，`details` 附结构化问题清单，不创建合同 |
| GET | `/competitions/{cid}/contracts/{id}` | 详情 **含 timeline**（确认时间线：谁/何时/设备/IP）、**checks**（创建/提交/落账前/修改后/补录基准检查点落库：`roundStatus: ACTIVE/HISTORY`，修改后按轮次回放当时的检查内容）与 `pendingModification`（进行中的修改申请/待审核的最终 `proposedInputs`/`proposedParties`）。timeline/checks 按 `audit_company_ids` 下发：**参赛代表不下发**；管理员只下发所辖公司相关的字段节点/依据；系统超管全量 |
| PATCH | `.../contracts/{id}` | 草稿编辑 `{name?, parties?, inputs?}`（拒绝确认退回草稿后重新提交；仅超管/管理员，非系统超管须为所辖参与方管理员） |
| DELETE | `.../contracts/{id}` | 仅未落账的草稿、待确认、待执行或执行失败合同允许软删除。已落账或曾有落账记录的合同禁止删除，包括旧客户端携带 rollback 参数的请求。 |
| POST | `.../contracts/{id}/submit` | T2 提交（运行 check，保证创建即能执行；仅超管/管理员且须为参与方可操作者）。检查未通过 → 400，`details` 附结构化问题清单（见下方「检查失败结构化响应」） |
| POST | `.../contracts/{id}/confirm` | 初签或新版重签，逐方确认（所辖该参与方的管理员）；末方确认后**自动编号 + 自动执行 + 落账**（T4/T5）。落账前再次检查未通过 → 400 + `details` 问题清单（`checkpointLabel=落账前再次检查`） |
| POST | `.../contracts/{id}/reject` | `{actionVersion, reason?}`。只有当前待签方能拒签，超管代办也使用当前角色。初签清空当前确认并退回草稿，新版拒签取消修改并保留原合同。 |
| GET | `.../contracts/{id}/terminate` | 已落账、终止待审或超管处理修改中合同时预览回滚。返回 `{actionVersion, impactVersion, partial, negativeImpact, changes}`。普通管理员仅见所辖范围。预览不写账。 |
| POST | `.../contracts/{id}/terminate` | `{actionVersion, reason, impactVersion?, confirmNegative?}`。原因 1 至 200 字。已落账须传预览版本，所辖管理员申请后进入 `TERM_REVIEW`。修改期间仅超管能直接终止，同时取消修改。 |
| POST | `.../contracts/{id}/terminate/review` | 超管提交 `{actionVersion, action, note?, impactVersion?, confirmNegative?}`。批准须传预览版本，驳回恢复 `POSTED`。超管批准或直接终止时，若产生或扩大负余额，还须传 `confirmNegative: true`。 |
| POST | `.../contracts/{id}/withdraw` | 发起人或超管提交 `{actionVersion}` 撤销修改或终止申请，解除冻结，保留原合同。 |
| POST | `.../contracts/{id}/return-to-draft` | 传入 `{actionVersion}`。执行失败且从未落账时，超管或所辖参与方管理员可退回草稿，保留编号和签署历史，重新提交后全员按顺序重签。普通合同不得跨已关闭财年退回。 |
| POST | `.../contracts/{id}/retry-execute` | 执行失败后重试（仅超管/管理员且须为参与方可操作者）。再次检查未通过 → 400 + `details` 问题清单 |
| GET | `.../contracts/{id}/effects` | 不可变落账审计（before/after/roundNo + `roundStatus: ACTIVE/ROLLED_BACK`）+ **重演值** `replayBefore/replayAfter`（按当前内容重算，上游修改后自动同步；与当时值不一致=上游被改过）。可见范围同 timeline：选手 ❌、管理员仅所辖公司、超管全量 |
| GET | `.../contracts/{id}/ledger` | **资金账本链（查账）**：该合同触及的 (公司,字段) 全链 `{initialValue → nodes[当时值+重演值+检查依据重演] → currentValue}`，有完整流水时按实际值行及写入顺序重演，撤销记录不重复作为 SET 生效；软删/已取消合同及区域字段效果不进入公司字段链，补录同步字段日志列入非合同变更。可见范围同 timeline：选手 ❌、管理员仅所辖公司、超管全量；页面随 contracts/companies/fiscal-years/stock/consumer-demands 资源事件重拉 |
| POST | `.../contracts/{id}/request-modify` | T6 申请修改 `{reason}`（仅超管/管理员且须为参与方可操作者） |
| POST | `.../contracts/{id}/modify/review` | 超级管理员审核 `{action: approve\|reject, note?}`：`MOD_APPLYING` 审修改申请；`MOD_REVIEWING` 审最终修改内容，通过后进入 MOD_SIGNING，新版各方按顺序重签，末方签署后原子替换原落账 |
| POST | `.../contracts/{id}/modify/submit` | 申请方提交最终修改内容 `{inputs?, parties?}`：先校验并暂存，进入 `MOD_REVIEWING` 等待超管审核（不立即回滚/落账；仅超管/管理员且须为参与方）。新检查未通过 → 400 + `details` 问题清单（`checkpointLabel=修改后新检查`） |
| POST | `.../contracts/{id}/backfill/review` | 补录合同超管审核 `{action: approve\|reject, note?}`。基准检查未通过 → 400 + `details` 问题清单 |
| POST | `/competitions/{cid}/contracts/plugins/{key}/dry-run` | 合同插件试跑 `{pluginVersion?, inputs?, companyIds?}` → check/apply 结果（不写库；仅系统超管） |

合同详情中的 `availableActions` 按当前用户、合同状态及财年计算，列表摘要不包含该字段。前端仅展示返回的操作，写入接口仍独立校验权限。处于 `EXEC_FAILED` 时，有审计权限的用户可通过 `executionFailure` 查看最近一次失败时间和原因。历史记录缺失时该值为 `null`。重试成功后时间线仍保留失败和重试事件。退回时记录 `CONTRACT_RETURN_DRAFT`。末方确认收到 400 后应重新获取详情，若为 `EXEC_FAILED` 则签署和编号已保存，不能再次确认。

编辑、提交、确认、拒签、重试、退回修改、申请修改、提交修改、终止、撤销、删除与审批均须回传本次核对的合同详情中的 `actionVersion`，版本过期返回 409。删除使用查询参数，其余操作使用请求正文。已落账合同发起终止或批准终止还需携带本次试算的 `impactVersion`，影响有变化时返回 409。补录草稿的名称、参与方或输入发生变化后必须重新审批。审批只接受 `approve` 或 `reject`。超级管理员可查看 `versions` 内的历次生效内容。普通管理员创建、提交合同至少需要一方属于自己的辖区。

> **检查失败结构化响应**：插件 `check()` 未通过时，上述会执行合同检查的写入接口（含创建合同）统一返回
> `{code:400, message:'…检查未通过：问题一；问题二', details:{…}}`，`details` 结构：
> `{kind:'contractCheck', checkpoint:'CREATE'|'SUBMIT'|'RECHECK'|'MODIFY'|'BACKFILL', checkpointLabel:'创建合同检查'|'提交草稿检查'|'落账前再次检查'|'修改后新检查'|'补录基准检查', passed:false, count, problems:['问题一','问题二'], contractId}`。
> 创建检查失败时不保存合同，`contractId` 为 `null`；其余检查失败为对应合同 ID。
> `message` 维持原一行拼接文案（兼容既有断言），`problems` 为插件原文列表——前端据此弹完整问题清单，
> 其余为普通 `ContractError` 时 `details` 为 `null`。前端消费：`utils/errors.ts` `contractCheckFailure()`。


> **合同写权限（代码口径，2026-12 核对）**：创建 = 系统超管/管理员；提交/重试/申请修改/提交修改 =
> 系统超管/管理员且须为参与方可操作者；确认/拒绝/终止 = 所辖参与方的管理员（系统超管天然可操作）；
> 参赛代表一律只读。审核修改申请、最终修改内容/补录 = 系统超管；删除 = 系统超管。
> 参赛代表只能查看合同正文（timeline/checks/效果/账本不下发）。

## 6. 公司 / 产业字段（实体信息表 / 财务报表）

### 6.1 基础数据管理（地图四表 + 动态数据兼容读取）

固定基础模型已移除：原料/零件/产品/燃料/仓库/载具/科技树/基建/生产线改为「数据建模」中的动态类型，
读写走 `/data-model` 接口；数据管理页只保留地图四表。旧 `/basedata/{table}` 对上述 9 个类型仍提供
**只读 GET**，由动态类型记录组装成旧字段形状，供工具箱与合同下拉继续使用（写请求返回 410）。地图
`map_node_types / path_types / map_nodes / map_edges` 仍使用 basedata 原通用 CRUD。

动态类型采用**分栏物理存储**：每个类型一张物理表（类型 API 返回 `tableName`，默认类型沿用
`materials / products / ...` 等旧表名），每个字段一列（字段 API 返回 `columnName`）；系统列
`id / code / name / created_at / updated_at`。`dm_records` 只作全局记录身份索引，不再保存字段值 JSON。
新增字段、删除字段、字段类型变更会对应执行物理列 DDL；有数据的字段不允许改类型或删除。

通用契约（动态类型字段为 camelCase，来自数据建模里字段键的驼峰转换）：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/competitions/{cid}/basedata/map-settings` | 地图设置 `{mode, bounds, source, importedAt, layers}`（QGIS 导入后 `mode=GEO`）；`layers` 只给元信息 `{name, kind, role, color, visible, nodeTypeId?, pathTypeId?, featureCount, features:[]}`，**不含面几何**（省份平面图等可能几 MB，见下一条）；`features` 恒为空数组，用于兼容尚未更新的前端版本，`regions` 不再下发 |
| GET | `/competitions/{cid}/basedata/map-layer?name=<图层名>` | 单个面图层几何 `{name, kind, role, color, features:[{name, region?, rings, color?}]}`；前端在图例勾开图层时才拉，服务端按图层缓存到重新导入地图为止 |
| POST | `/competitions/{cid}/basedata/map-import` | 导入 QGIS 工程（multipart `file`：`.zip` / `.qgz`；`replace=true` 先清空地图节点/边）→ 导入报告（仅系统超管）。工程内可见的 PNG/JPEG/WebP/GIF 背景图层会自动转存为比赛地图背景；GeoTIFF/在线底图需用「导入背景」单独上传 |
| GET | `/competitions/{cid}/basedata/{table}?page&pageSize&q` | 列表 `{items, total, page, pageSize}`；地图表按表过滤，动态兼容表按名称/编码过滤 |
| POST | `/api/competitions/{cid}/basedata/{table}` | 仅地图表新增（超管）；动态兼容表返回 410 |
| GET | `/api/competitions/{cid}/basedata/{table}/{id}` | 行（含 `relations`）；动态兼容表只读 |
| PATCH | `.../basedata/{table}/{id}` | 仅地图表编辑（超管）；动态兼容表返回 410 |
| DELETE | `.../basedata/{table}/{id}` | 仅地图表删除（超管）；动态兼容表返回 410 |
| GET | `.../basedata/{table}/{id}/impact` | 仅地图表的删除影响 `{removable, refs:[{kind,label,count}]}` |

动态兼容 `table` ∈ `fuels / warehouses / vehicles / materials / products / parts / infrastructures /
tech_nodes / production_lines`；地图 `table` ∈ `map_node_types / path_types / map_nodes / map_edges`。

- 动态兼容行字段 camelCase 对应数据建模字段（`pricePerLiter`、`fuelConsumptionPerKm`、
  `maxMaterialCargo`/`maxPartCargo`/`maxProductCargo`、`carbonEmissionCoefficient`、
  `nodePrices`（JSON 字符串）、`activationPrice`、`laborCount`、`maxPerYear`、
  `employmentRateBonus`…），通用列 `id/name/createdAt/updatedAt`；金额 Decimal(60,4)。
- **关联内嵌**（读）：动态兼容行带 `relations` 对象（`products → {parts:[{id,partId,partName,ratio}],
  techRequirements:[{id,techNodeId,techNodeName}]}`；`parts → {materials:[{id,materialId,
  materialName,ratio}], techRequirements:[...]}`；`tech_nodes → {prerequisites:[{id,
  prerequisiteId,prerequisiteName}]}`；`vehicles` 含 `fuelId`；`map_nodes → {edgesCount}`）。
  写入动态数据请使用 `/data-model` 接口；带关系属性的动态记录由建模/动态数据页面维护。
- **impact**：地图表删除影响检查。`refs` 统计引用/级联行数；`removable=false` 表示存在
  **外部引用**（如 map_node 被 map_edges 引用）→ 前端提示并拒绝删除；自身级联子配置计入
  `refs`（展示「将级联删除」）但不阻塞。
- 权限：查看=本比赛成员；写入=系统超管（`can_manage_competition`）；错误响应 `{code,message,details}`（中文）。

**数据建模配置导出/导入（仅系统超管）**：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/competitions/{cid}/data-model/config/export` | 导出 `{format:'bcm-data-model-config', version:1, exportedAt, types, relations}`；只含类型/字段/关系定义，不含记录、物理表名、列名和版本历史 |
| POST | `/competitions/{cid}/data-model/config/import` | 导入同结构 JSON：上传 `.json` 文件（multipart `file`）或直接提交 JSON 请求体。按类型键/字段键/关系键合并，缺失项新建、已有项更新；文件之外的类型、字段、关系和记录不变。已有数据的字段改类型、或已有关联数据的关系改端点/基数时返回 409 并整体回滚；返回 `{ok,typesCreated,typesUpdated,fieldsCreated,fieldsUpdated,relationsCreated,relationsUpdated}` |

导入在一个事务内执行；新类型默认未发布，导入后可在数据建模页「校验并发布」。

**数据文件导出/导入（记录 + 关系链接，仅系统超管）**：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/competitions/{cid}/data-model/data/export` | 导出 `{format:'bcm-data-model-data', version:1, exportedAt, types, relations, skippedNonRecordLinks}`；`types[].records` 为 `{code,name,data}`（data 为字段值，不含内部 ID/物理表名/列名）；`relations[]` 为 `{relation, from:{typeKey,code,name}, to:{...}, attrs}`；两端不是动态记录的链接（如地图节点）不导出，数量计入 `skippedNonRecordLinks` |
| POST | `/competitions/{cid}/data-model/data/import` | 导入同结构 JSON（上传 `.json` 文件或直接提交 JSON 请求体），要求模型配置已先行导入。合并导入、幂等：记录按「类型键 + 编码（其次名称）」匹配，已存在跳过、缺失新建（无编码时自动生成）；关系按「关系键 + 两端记录」建立，已存在跳过。单条失败跳过并计入 `errors`（上限 100 条），不回滚已成功项。文件格式/版本错误返回 400。单次上限 20000 条记录、20000 条关系。返回 `{ok,typesTotal,typesMissing,recordsTotal,recordsCreated,recordsSkipped,linksTotal,linksCreated,linksSkipped,linksMissing,errors[]}` |

典型迁移顺序：目标比赛先导入数据建模配置（类型/字段/关系定义），再导入数据文件（记录与关系）。数据文件不携带模型定义，`typesMissing` 列出缺失类型。

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/competitions/{cid}/companies` | 公司列表（按可见性过滤；`?assigned=1` 仅已分配公司，`?all=1` 管理员/超管可取全部公司） |
| GET | `.../companies/{id}/tables/{entity\|finance}` | 实体信息表 / 财务报表（字段 `values/versions` 按 fiscalYearId 展开） |
| GET | `.../companies/tables/{entity\|finance}` | **批量**数据表：一次返回当前用户可见的全部公司的该表（`{table, items:[{company, table, fields}]}`，形状同单公司接口；可见范围同公司列表；仪表盘聚合用，避免 N×2 请求） |
| PATCH | `.../companies/{id}/fields` | 手工修改 `{fieldKey, value, fiscalYearId?, expectedVersion?}`（冻结/公式字段拒绝，source=MANUAL；**仅系统超管**；实体字段禁止传财年且不回写历史快照、财务字段缺省落到当前进行中财年，财务字段修改同步刷新该财年 CLOSE 快照/财年末备份）→ `{fieldKey, value, version}` |
| PATCH | `.../companies/{id}/region` | 指派/清除所属区域 `{regionId}`（空=清除；仅系统超管） |

产业字段归属：字段按 `(industry_key, field_key)` 隔离，不同产业的同名键各自保存定义、公式、定时器和默认值，互不覆盖；公司表、公司产业字段下拉、股票绑定、合同落账、公式重算、财年定时器和快照都按公司所属产业取定义。`industryKeys` 为兼容字段，隔离后仅含当前字段所属产业；`migrate_competition_dbs.py` 会自动执行存量共享字段拆分，并同步重映射资金账户、股票 PE 绑定和区域总览卡片中的字段 ID。

导入数据含 `sites.materials` 关系且原料启用 `node_prices` 时，返回的 `pricesFilled` 表示按当前地图补入的价格数量。关系已存在而跳过时仍可补齐空价。见[原料报价与地图](比赛包格式规范.md#原料报价与地图)。

## 7. 财年 / 补录（M4）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/competitions/{cid}/fiscal-years` | 财年列表（含备份数，系统超管另获每年未删除的待签普通合同数 `pendingContractCount`） |
| POST | `.../fiscal-years/open` | 开启财年（执行产业字段/区域字段的 FY_START 定时器并生成 OPEN 字段快照；超管） |
| POST | `.../fiscal-years/close` | 结束财年（先执行 FY_END 定时器，再自动备份各公司字段数据表并生成 CLOSE 字段快照；超管） |
| GET | `.../fiscal-years/{id}/backups` | 备份快照（实体信息表+财务报表） |
| GET | `.../fiscal-years/{id}/field-snapshots?stage=OPEN\|CLOSE` | 财年字段快照查询（公司实体/财务字段 + 区域字段；仅系统超级管理员） |

关账前重新获取列表，向超管展示当前开放财年的 `pendingContractCount`。待签普通合同不阻止关账。关账后 `fiscalYearClosed=true`，页面显示“签署已过期”，存储状态仍为 `PENDING_PARTY`。存在未释放的合同资源冻结时，开关财年会被阻止。

财年字段快照存入 `fiscal_field_snapshots`：每次财年开始/结束，公司全部实体/财务字段和区域全部字段各记一行，可按财年、阶段（OPEN/CLOSE）、公司/区域、字段键读取。补录合同执行、修改或终止后，会按目标财年重算受影响的公式字段，并刷新所补录财年 CLOSE 快照中被补录效果及其重算公式影响的字段。存在开放财年且相关快照齐全时，按期末变化校正其 OPEN 快照，跳过定时器重置项，保留本年独立变化；普通合同不得跨关闭财年落账、修改或回滚；快照管理页通过 `fiscal-snapshots` 资源事件自动重拉。

补录合同：创建时 `isBackfill: true, fiscalYearId` → `BACKFILL_REVIEW` → 超管审核 → 草稿 → 提交 → 顺序签署 → 落账。
补录使用目标财年末的备份与仍生效的补录效果作为历史基准。公司财务字段跳过定时器与公式字段。存在开放财年时，对数值字段只同步历史前后值的差额，保留本年独立交易，并重算相应公式。非数值定值操作与当前数据冲突时拒绝覆盖。无开放财年时沿用无财年行。原有同步记录仍指向原值行，不自动迁移。

每次同步通过 `ContractBackfillSync` 和 `FieldChange` 保存值行、财年、效果和前后值。修改和终止前复核原同步记录。公司同步目标财年已经关闭、记录缺失或不符时，停止回滚并提示核对。区域效果仍在目标年落账，有开放财年时按区域同步规则处理。

旧合同缺少主流水时，普通效果可按原始前后值和时间顺序在内存中试算，历史衔接或当前值不符时禁止自动回滚。旧补录缺失必要流水时须人工核对。只读命令 `python manage.py audit_contract_balances --competition-id <编号>` 同时列出主流水缺失项和已记录流水的余额差异。缺失项本身不代表实际错账，定时器实体字段仅改变历史额度的补录不计为缺失。

**无财年合同**：创建时未指定 `fiscalYearId` 且非补录的合同，落账时若存在进行中财年会自动挂到该 OPEN 财年（效果、字段日志、公式重算一并跟随），不再写入已关闭财年行；从未开过财年时保留建档口径，已关账但未开新财年时阻止落账。**回滚冻结与并发守卫**：其他合同修改冻结期间，回滚本合同涉及被冻结公司字段/区域字段会被拒绝（400）；区域字段写入前锁区域行及值行（缺失时建占位行）；本合同自身的修改重落账不受影响。

## 8. 结算 / 获奖 / 奖牌（M5；2026-10 需求变更）

> **权限口径（需求方确认）：结算与获奖（配置/结果/榜单/发放）仅系统超管可见**。
> 参赛代表与管理员的**获奖记录与电子奖牌在个人档案**（`/me/awards`、`/me/medals`）查看。
>
> **结算只算分**：产出各公司得分与名次，**不再按名次自动评奖**。
> **奖项人工设定 + 人工发放**：超管先建「奖项定义」（个人奖 / 集体奖，奖牌等级可选），
> 再对**具体人**（个人奖）或**具体公司**（集体奖 = 该公司对应队伍全员）发放；
> 发放结果写入个人档案，可撤销。

| 方法 | 路径 | 说明 |
|------|------|------|
| GET/POST | `/competitions/{cid}/settlement/config` | 评分准则 + 奖项定义；GET 返回 `{criteria, awards}`；POST `{kind:'criterion', name, fieldKey, aggregation, direction, weight}` 或 `{kind:'award', name, awardKind:'INDIVIDUAL'\|'COLLECTIVE', description?, medalLevel?}` |
| DELETE | `.../settlement/config/{criterion\|award}/{id}` | 删除准则 / 奖项定义（删奖项定义会**连带撤销**其已发放记录，返回 `revokedRecords`） |
| POST | `.../settlement/run` | 开始结算（系统超管，同步执行）→ `{runId, status}`，只算得分与名次 |
| POST | `.../settlement/preview` | 结算试算（不落库）：`{criteria, entries}`（系统超管） |
| GET | `.../settlement/export` | 导出最近一次成功结算报告（xlsx：名次/公司/总分/各准则得分；系统超管） |
| GET | `.../settlement/result` | 最近结算结果 `{run: {id, createdAt, criteria}, entries: companyId/companyName/rank/score/detail}` |
| GET | `.../settlement/candidates?q=` | 个人奖候选人（本比赛全部成员，含所属公司） |
| GET | `.../awards` | 本比赛结算名次（companyId/companyName/rank/score） |
| GET | `.../awards/grants` | 已发放奖项记录（奖项/类型/发放对象/受益人数/备注/发放人/时间） |
| POST | `.../awards/grants` | 发放：个人奖 `{awardId, userId, note?}`；集体奖 `{awardId, companyId, note?}` → `{id, recipientCount, recipients[]}` |
| DELETE | `.../awards/grants/{id}` | 撤销发放（回收个人档案对应记录）→ `{ok, removed}` |
| GET | `/me/awards` | 个人档案：获奖记录（`id/competitionId/competitionName/teamName/awardName/awardKind/awardKindLabel/rank/awardLevel/score/medalId/medalName/createdAt`） |
| GET | `/me/tickets` | 个人档案：我的纪念票（`competitionId/competitionName/ticketNo/ticketImage/identity/identityLabel/userName/joinedAt`） |
| GET | `/me/medals`、`/me/medals/{id}` | 电子奖牌（**仅在线展示**，D12） |

| POST | `/medals` | 奖牌资产管理（系统超管；按 `awardLevel` upsert：`{awardLevel, displayName?, displayAsset?, meta?}`） |

奖项发放记录在比赛库以 `AwardGrant` 为权威，`recipientIds` 保存发放时受益人去向；全局库 `AwardRecord` 是可重建的档案投影。`python manage.py reconcile_awards [--competition-id N] [--dry-run]` 会补齐缺失档案并清理无主/多出档案，`run_maintenance` 已默认纳入该对账。

## 9. 站内信 / 日志 / 审计（M6）

**站内信（系统级，独立于比赛）**：

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/messages` | 收件箱（站内信/公告/系统通知统一收件箱；`?unread=1&kind=&limit&offset`，返回 total/unread/items） |
| GET | `/messages/sent` | 我发送的（含收件人阅读状态） |
| POST | `/messages/send` | **已关闭发送**（2026-11）：管理员与参赛选手均返回 403；仅保留历史查看 |
| POST | `/messages/{pk}/read` | 标记已读（`pk` 为收件人记录 id；仅本人记录） |
| POST | `/messages/read-all` | 全部已读 |
| GET | `/messages/address-book` | 收件人多选框数据：比赛（选中=全员）+ 个人 |

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/logs/network` | 网络日志（仅系统超管；`?userId&competitionId&deviceId&traceId&status&method&path&from&to&hasUa&excludeUa&limit&offset`，`hasUa=1` 仅带 UA 的请求、`excludeUa=xxx` 排除 UA 含该子串的请求（供压测日志画像排除压测流量）；limit 默认 50/上限 200，返回 `{total, items}`；总数缓存 10s） |
| POST | `/logs/network/export` | 导出网络日志（仅系统超管；`{ids?}`，缺省最近 1000 条，返回 JSON） |
| GET | `/logs/devices` | 设备管理（仅系统超管；`?userId`，最多 200 条） |
| GET | `/competitions/{cid}/logs/fields` | 字段日志（由 `view.fieldlogs` 能力控制，默认仅系统超管；`?companyId&fieldKey&contractId&operatorId&source&event&traceId&from&to&limit&offset` → `{total, items}`） |
| GET | `.../logs/fields/companies` | 字段日志的「公司」筛选项（只列本比赛有字段日志的公司；权限同上） |
| POST | `.../logs/fields/export` | 导出字段日志 `{ids?, format:'xlsx'}`（默认 JSON；权限同上） |
| GET | `/competitions/{cid}/audit-logs` | 比赛内审计（系统超管；`?actorId&actor&action&target&from&to&limit`，返回数组，limit≤200） |

**实时同步（WebSocket）**：

- 端点 `ws://.../ws/notifications?token=<access>`；连接即入 `user_<id>` 与 `global` 分组，
  `{"type":"subscribe","competitionId":<cid>}` 后入 `comp_<cid>`（需比赛成员 / 可操作公司 / 系统超管）。
- 写接口成功后服务端广播 `resource:changed`（`seq` 单调递增，只带 resource/action/payload 信号，
  页面收到后按资源重拉）；断线后客户端按作用域发
  `{"type":"replay","competitionId":<cid>,"lastSeq":<本地游标>}` 或
  `{"type":"replay","scope":"global","lastSeq":<本地游标>}`。
- `resource:replay` 每次最多 200 条，响应带 `hasMore`；客户端应带本批最后一条 `seq` 继续请求，
  直到 `hasMore=false`（上限 200 条/页，避免一次推全量）。
- 连接正常时客户端每 60 秒按本地游标重放一次补漏；所有数据页均已接入资源刷新（编辑中的保存瞬间除外），
  覆盖队列溢出或瞬时推送失败导致丢失的 `resource:changed`。
- 权限相关事件：`permissions`（角色权限矩阵保存）与 `members`（比赛成员身份 / 所辖公司调整）会触发
  客户端重拉 `/me` 与权限矩阵；全局流 `users`（账号禁用 / 超管调整）会触发 `/me` 重拉。
  菜单与按钮随事件实时更新，接口权限始终以服务端每次请求的判定为准。

## 10. 权限矩阵（摘要）

| 动作 | 系统超管 | 管理员 | 参赛代表 |
|------|:---:|:---:|:---:|
| 创建比赛 / 导入比赛包 / 生命周期转移 / 完善比赛信息 | ✅ | ❌ | ❌ |
| 角色权限矩阵保存 | ✅ | ❌ | ❌ |
| 开关财年 / 调整队伍产业 / 指派成员 | ✅ | ❌ | ❌ |
| 创建合同 | ✅ | ✅ | ❌ |
| 提交合同 | ✅ | ✅（须为参与方可操作者） | ❌ |
| 确认或拒签 | ✅（代当前方） | ✅（仅当前方） | ❌ |
| 执行失败后重试或退回 | ✅ | ✅（所辖参与方） | ❌ |
| 终止已落账合同 | ✅（预览后直接终止） | 仅可申请，修改期间先结束修改 | ❌ |
| 审核修改申请、最终修改内容 / 审核补录 | ✅ | ❌ | ❌ |
| 结算配置 / 运行 / 试算 / 导出 / 获奖 | ✅ | ❌ | ❌ |
| 个人档案获奖 / 电子奖牌 / 纪念票 | ✅ | ✅ | ✅（本人） |
| 查看字段日志（默认） | ✅ | ❌ | ❌ |
| 合同审计（时间线/检查/效果与账本/资金账本链） | ✅ 全量 | ✅（**仅所辖公司**） | ❌ |
| 审计日志 | ✅ | ❌ | ❌ |
| 查看网络日志 / 设备 / 导出 | ✅ | ❌ | ❌ |
| 改公司字段值 | ✅ | ❌ | ❌ |

> **身份与能力开关（2026-12）**：比赛内身份只有 `ADMIN` / `PLAYER`；`GET/PUT /competitions/{cid}/permissions`
> 维护能力矩阵（`view.companies`、`view.contracts`、`view.fieldlogs`、`act.companies`、`act.contracts`、
> `act.contracts_modify`），默认值见 `common/capabilities.py`。参赛代表默认且**只能**拥有查看能力
> （`view.companies`、`view.contracts`；`view.fieldlogs` 可按比赛开启），`act.*` 写入会被拒绝；
> 管理员可配置查看类与操作类能力。`act.companies` 表示「操作公司（合同参与方 / 所辖公司股票账户）」；
> 队长操作本队公司股票账户是单独的业务规则，不要求该能力。**手工修改公司字段值不在矩阵内，
> 固定仅系统超管**。

## 11. 补充接口（账号安全 / 区域与需求 / 合同删除 / 平台能力）

> 覆盖账号安全、区域与消费者需求、合同删除保留与平台基础能力。

**账号与安全**
| 方法 | 路径 | 说明 | 权限 |
|------|------|------|------|
| POST | `/api/auth/change-password` | 改密（`{oldPassword,newPassword}`，新密码通过强度校验），成功后顶号（tokenVersion+1） | 登录用户 |
| GET/POST | `/api/users` | 账号列表（?page&pageSize&q）/ 新建 | 系统超管 |
| GET/PATCH/DELETE | `/api/users/{id}` | 详情 / 修改 / 删除（禁删自己与最后一个超管） | 系统超管 |
| POST | `/api/users/{id}/password` | 重置密码（顶号） | 系统超管 |
| GET | `/api/version` | 版本下发（前端轮询比对，不一致硬封锁） | 公开 |
| — | 登录限流 | 同 用户名\|IP 5 分钟失败 10 次锁 15 分钟（可配），429 + Retry-After | — |

**区域 / 消费者需求（比赛域，comp_<id> 库）**

> **区域总览口径**：区域主要**在地图管理里创建**
> （地图节点的 `region` 字段）；后端同时保留区域实体 CRUD（下表，写操作仅系统超管）。
> - 区域列表 = `MapNode.region`（去重，按节点创建顺序）∪ 已有 Region 实体；
> - 区域内公司 = `Company.region` 外键 ∪「**所在地**」（`field_key=location`）字段值命中该区域任一地图节点名
>   （location 支持多值：逗号/顿号/分号/斜杠/竖线分隔或 JSON 数组）；该字段由产业插件字段迁移时自动补建
>   （`_ensure_location_field`），值需人工填写；区域总览、需求重算、`consumerDemand` 公式与合同写资格同一口径；
>   公司可同时归属多个区域，`consumerDemand` 取各归属区域的需求合计；
> - 区域改名会同步更新 `MapNode.region` 与公司 `location` 值（写字段日志）并广播刷新；
> - 区域名保存卡片时若无 Region 行会自动补建（以便挂卡片配置）。

| 方法 | 路径 | 说明 | 权限 |
|------|------|------|------|
| **GET** | `/api/competitions/{cid}/regions/map-overview` | **区域总览数据源**：`[{id, region, companies:[{id,name,industryKey}], cards:[{id,displayName,companyId,industryFieldId,zone,value,valid,fieldType}]}]`（卡片由服务端算好当前值；`valid=false` 表示公司/字段已失效）。存在省份面数据时，从地图节点自动收集的区域只保留省份面名称（城市等文本不展示），显式新建的 Region 不受影响 | 读=成员 |
| **PUT** | `/api/competitions/{cid}/regions/by-name/{区域名}/overview-cards` | **按区域名**保存卡片 `{cards:[{id,displayName,companyId,industryFieldId,zone}]}` → `{success:true}`（无 Region 行则补建；区域名需 URL 编码） | 写=系统超管 |
| GET | `/api/competitions/{cid}/companies/{pk}/industry-fields` | 该公司所属产业的字段（无产业归属的历史字段兼容兜底）`[{id,key,name,fieldType}]`（数据框「产业字段」下拉） | 可查看该公司 |
| GET/POST | `/api/competitions/{cid}/regions` | 区域列表（`?q=` 按名过滤，含 demandCount）/ 新建 `{name, description?}`（名称唯一） | 读=成员；写=系统超管 |
| GET/PATCH/DELETE | `/api/competitions/{cid}/regions/{id}` | 区域详情 / 改名、改描述（改名同步 `MapNode.region` 与公司 `location` 值并写 FieldLog）/ 删除（区域下仍有地图节点时拒绝删除） | 读=成员；写=系统超管 |
| GET/PUT/PATCH | `/api/competitions/{cid}/regions/{id}/overview-cards` | 按区域 id 读取/整表替换卡片（PUT 返回规范化后的卡片数组；与 by-name 语义等价、by-name 返回 `{success:true}`，保留兼容） | 读=成员；写=系统超管 |
| GET | `/api/competitions/{cid}/region-fields` | 区域字段定义（比赛包 `region-fields.json` 导入）：`[{id,key,name,fieldType,defaultValue,formula,visible,timerEnabled,timerTrigger,timerOp,timerValue,timerValueField}]`（含 `visible=false` 的隐藏字段） | 读=成员 |
| GET | `/api/competitions/{cid}/regions/by-name/{区域名}/field-values` | 某区域**展示中**的区域字段值（`visible=false` 不返回；值按区域×财年存储，默认当前进行中财年、否则最新财年；无值回落默认值） | 读=成员 |
| GET | `/api/competitions/{cid}/regions/field-values?names=<JSON字符串数组>` | **批量**区域字段值：一次返回多个区域的可见字段值 `{values: {区域名: [...]}}`（语义同 by-name：未匹配区域返回默认值、`visible=false` 不返回；`names` 最多 200 个；区域总览去 N+1） | 读=成员 |
| PATCH | `/api/competitions/{cid}/regions/by-name/{区域名}/field-values/{key}` | 手工改区域字段值 `{value, fiscalYearId?}` → `{key,value,version}`（缺省当前财年；按字段类型校验：NUMBER 必须是有限数值 / BOOL / DATE=YYYY-MM-DD，非法 400；公式字段拒绝；写 REGION 字段日志） | 写=系统超管 |
| GET/POST | `/api/competitions/{cid}/consumer-demands` | 需求列表（?regionId，含 `regionName`）/ 新建（**`region` 区域名** 或 `regionId`、productId、productName?、quantity、note） | 读=成员；写=系统超管 |
| GET/PATCH/DELETE | `/api/competitions/{cid}/consumer-demands/{id}` | 需求详情 / 修改 / 删除（变更触发所在区域公司字段重算，公式可用 `consumerDemand` 特殊键） | 读=成员；写=系统超管 |

**合同删除**
| 方法 | 路径 | 说明 | 权限 |
|------|------|------|------|
| DELETE | `/api/competitions/{cid}/contracts/{id}` | 仅未落账的草稿、待确认、待执行或执行失败合同允许软删除。已落账或曾有落账记录的合同禁止删除，包括旧客户端携带 rollback 参数的请求。 | 系统超管 |

**系统管理**
| 方法 | 路径 | 说明 | 权限 |
|------|------|------|------|
| GET/PUT | `/api/system/rate-limit` | 流量限制配置查询/保存（登录限流三参数 + API 每分钟四类角色限额 `superuser/admin/player/anonymous` + 开关；PUT 整体校验） | 系统超管 |
| POST | `/api/system/rate-limit/reset` | 恢复默认配置 | 系统超管 |
| DELETE | `/api/system/rate-limit/records` | 清空限流记录（RequestThrottle + LoginThrottle） | 系统超管 |
| GET/PUT | `/api/system/network-log` | 网络日志记录开关 `{networkLogEnabled}`；关闭后中间件不再写 `NetworkLog`（历史日志保留可查），保存后最多 5 秒在各 worker 生效 | 系统超管 |
| GET | `/api/health` | 健康检查 `{status, service, checks:{database, jobs:{pending}}}`（公开；数据库不可用时 503；豁免数据库背压，但仍受 API 限流并记网络日志） | 公开 |
| POST | `/api/files/upload` | 通用文件上传（≤100MB，扩展名白名单） | 登录用户 |
| GET | `/api/files/view/<path>` | 读取已上传文件（拒绝路径穿越） | 登录用户 |
| GET/POST/PATCH/DELETE | `/api/competitions/{cid}/files/map-background` | 地图背景服务端持久化（multipart 文件或 url + transform；QGIS 栅格导入时额外记录 `bounds`，用于精确铺放） | 读=本比赛成员；写=系统超管 |
| POST | `/api/messages/upload-image` | 消息图片（单张 ≤5MB，无张数上限） | 登录用户 |

**仪表盘 / 实时广播**
| 方法 | 路径 | 说明 | 权限 |
|------|------|------|------|
| GET | `/api/competitions/{cid}/dashboard` | 仪表盘布局（比赛包 `dashboard.json`，组件绑定产业字段值） | 本比赛成员 |
| WS | `/ws/notifications?token=<access>` | 请求帧：`ping`（回 `pong`）、`subscribe` / `unsubscribe` / `replay`（`{competitionId}` 或 `{scope:'global'}`）；事件：`resource:changed` / `resource:replay` / `resource:subscribed` / `resource:unsubscribed` / `resource:denied`、`stock-updated` 及个人通知帧（写接口成功即广播，seq 单调可重放） | 登录用户（订阅须本比赛成员或可见公司） |

## 12. 股票 / 模拟交易（比赛域）

> 路径前缀 `/api/competitions/{cid}/stock`。读 = 本比赛成员（行情/持仓/委托/账户按可见范围过滤）；
> 下单/撤单 = 所辖该公司的管理员（公司资金账户）、本队队长（本队公司资金账户，不要求
> `act.companies`），或本人 `USER` 账户（其他参赛代表用个人账户）；行情与账户维护 = 系统超管。

| 方法 | 路径 | 说明 |
|------|------|------|
| GET/POST | `/stock/stocks` | 股票列表（`?page&pageSize` → `{items,total,page,pageSize}`，薄字段含 `changePct`）/ 新增（系统超管）`{code, name, totalShares?, initNetProfit?, initPrice?, currentPrice?, peFieldRefs?:[{companyId,fieldId}], carbonFieldRef?, happinessFieldRef?, industryAvgCarbonRefs?}`；行业 PE = `peFieldRefs` 所列「公司 × 产业字段」当前值的平均，未选字段（或均无有效值）时每轮随机 0-20，碳排/幸福度绑定区域总览数据框 |
| GET/PATCH/DELETE | `/stock/stocks/{code}` | 详情（指标全字段）/ 维护（系统超管）/ 删除（有委托或持仓时拒绝） |
| GET | `/stock/pe-field-options` | 行业 PE 多选候选：所有「公司 × 数值型产业字段」当前值 `{items:[{companyId,companyName,fieldId,fieldKey,fieldName,value}]}`（系统超管） |
| GET | `/stock/stocks/{code}/candles` | K 线：`?fromRound&limit`（默认 200/上限 2000）→ `{items, hasMore, nextFromRound}`，keyset 升序 |
| GET | `/stock/book` | 我的持仓 + 资金账户 `{accounts, holdings}`（本人/本队/所辖公司） |
| GET/POST | `/stock/accounts` | 资金账户列表 / 新增（系统超管）：`{name, ownerType:'USER'\|'COMPANY', userId?, companyId?, cashBalance?, bindFieldId?}`；`cashBalance` 仅 USER 账户有效（COMPANY 不手工填金额，忽略该字段），`bindFieldId` 仅 COMPANY 账户有效（USER 忽略并清空），且必须是该归属公司所属产业的**普通数值字段**（按 `plugin_key` 匹配；未分配产业、非 NUMBER、公式/计算字段均拒绝）；同一公司同一字段只允许一个 COMPANY 账户绑定 |
| PATCH/DELETE | `/stock/accounts/{id}` | 账户维护 / 删除（系统超管；有委托或持仓拒绝） |
| GET/POST | `/stock/orders` | 我的委托（`?status&page&pageSize`）/ 下单 `{code, side:'BUY'\|'SELL', price, quantity, fundsAccountId?}`（价格限当前价 ±10%，校验现金/持仓） |
| DELETE | `/stock/orders/{id}` | 撤单（仅 `PENDING`，本人/所辖公司/本队队长；轮次推进进行中返回 409） |
| GET | `/stock/round/auto` | 超管查询 `{enabled, intervalSeconds, nextAt, serverTime, lastError}`。 |
| POST | `/stock/round/auto` | 超管开启 `{enabled: true, intervalSeconds: 60}` 或停止 `{enabled: false}`。比赛进行中且有股票时可开启，间隔为 10 至 86400 的整数秒。调整间隔前先停止，否则返回 409。 |
| POST | `/stock/round/advance` | 推进轮次（系统超管）：`{stockIds?, marketMaker?, stockConfig?, expectedRound?}` → 撮合 + 定价 + K 线 + 做市商；跨进程咨询锁互斥，`expectedRound` 不匹配返回 409 |
| GET | `/stock/market` | 市场概览 `{round, stockCount, updatedAt}` |
| GET | `/stock/sync` | 同步协议：`?since&limit`（`since` 空=snapshot，否则 delta；limit 默认 500/上限 2000）→ `{mode, serverTime, cursor, round, hasMore, stocks, candles, orders, holdings, accounts}`；续拉游标用上次响应 `cursor`（v2 复合游标，按各集合 `(updated_at, id)` keyset 推进；旧版 ISO `serverTime` 仍兼容），orders/holdings/accounts 只含我的 |
