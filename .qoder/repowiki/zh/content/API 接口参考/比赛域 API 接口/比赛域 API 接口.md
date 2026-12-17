# 比赛域 API 接口

<cite>
**本文引用的文件**
- [routing.py](file://BusinessCompetitionManagerWeb/apps/competition/routing.py)
- [provisioning.py](file://BusinessCompetitionManagerWeb/apps/competition/provisioning.py)
- [competitions/views.py](file://BusinessCompetitionManagerWeb/apps/global_/competitions/views.py)
- [competitions/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/competitions/urls.py)
- [companies/views.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/views.py)
- [companies/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/urls.py)
- [industries/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/industries/urls.py)
- [contracts/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py)
- [fiscal/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/urls.py)
- [fieldlogs/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/urls.py)
- [audit/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/audit/urls.py)
- [settlement/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/settlement/urls.py)
- [basedata/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py)
- [stock/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py)
- [regions/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/regions/urls.py)
- [tools/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/tools/urls.py)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构与比赛上下文](#项目结构与比赛上下文)
3. [核心组件与路由组织](#核心组件与路由组织)
4. [架构总览](#架构总览)
5. [各业务端点详解](#各业务端点详解)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 简介

本档以「按比赛隔离」的视角，梳理后端 REST API 中所有通过 `/api/competitions/{cid}/...` 暴露的比赛域能力。所有路径在 Django 根路由中以 `path("api/", include(...))` 方式由根路由统一挂载，请求必须携带 `{cid}`；比赛上下文也可通过 `X-Competition-Id` 请求头指定，用于同库读、迁移判断以及业务层权限过滤。

比赛数据采用**按比赛分库**策略：比赛域应用模型仅写入别名以 `comp_` 开头的数据库，而账户、队伍、全局用户管理等全局域应用留在默认库。这一约定由多库路由器在执行期维护，因此任何比赛域模型访问都必须处于已解析的比赛上下文中。

文档按领域分组说明每个端点的 HTTP 方法、URL 模板、关键请求体字段、典型响应结构、错误码与权限。

## 项目结构与比赛上下文

### 多库路由规则

| 规则 | 含义 |
|---|---|
| 读写 | 若模型所属应用属于比赛域应用集合，则按线程局部比赛别名路由；未设置上下文时报运行时错误。 |
| 迁移 | 比赛域应用只允许迁移到 `comp_` 前缀库；全局域应用只允许迁移到 `default`。 |
| 关联 | 外键只允许同一库内的对象之间建立；跨库对象仅存储整数主键。 |

```mermaid
flowchart TD
    Req["REST 请求<br/>/api/competitions/<cid>/..."] --> Resolve["解析 X-Competition-Id 与 URL cid"]
    Resolve --> Router{"app_label 是否<br/>属于比赛域?"}
    Router -- "是" --> Alias["取当前比赛别名<br/>comp_<id>"]
    Router -- "否" --> Global["使用 default 库"]
    Alias --> Read["db_for_read / db_for_write"]
    Global --> Read
    Read --> Model["执行 ORM 查询或写入"]
```

**图表来源**
- [routing.py:1-75](file://BusinessCompetitionManagerWeb/apps/competition/routing.py#L1-L75)

**本节来源**
- [routing.py:1-75](file://BusinessCompetitionManagerWeb/apps/competition/routing.py#L1-L75)

### 建库与种子数据

比赛库创建时先检测库是否存在，不存在则直接 `CREATE DATABASE`，随后在同一别名上执行迁移，最后注入默认动态数据模型定义。该流程对并发建库（双击或多 Worker）做了幂等处理；存量库再次进入也只会补缺默认类型和字段，不会覆盖后续修改。

**本节来源**
- [provisioning.py:1-108](file://BusinessCompetitionManagerWeb/apps/competition/provisioning.py#L1-L108)

## 核心组件与路由组织

所有比赛域模块提供独立的 `urls.py`，并在根 `urls.py` 中以 `path('api/', include(...))` 统一引入，最终形成统一的命名空间。

```mermaid
graph TB
    Root["Django 根路由<br/>/api/"] --> CompMeta["比赛元数据与生命周期<br/>/api/competitions/<cid>/..."]
    Root --> Companies["公司与产业字段<br/>/api/competitions/<cid>/companies/..."]
    Root --> Industries["产业字段定义<br/>/api/competitions/<cid>/industry-fields/..."]
    Root --> Contracts["合同全生命周期<br/>/api/competitions/<cid>/contracts/..."]
    Root --> Fiscal["财年管理<br/>/api/competitions/<cid>/fiscal-years/..."]
    Root --> Logs["字段变更日志<br/>/api/competitions/<cid>/logs/fields/..."]
    Root --> Audit["审计日志<br/>/api/competitions/<cid>/audit-logs"]
    Root --> Settlement["结算与奖项<br/>/api/competitions/<cid>/settlement/..."]
    Root --> Basedata["基础数据与数据建模<br/>/api/competitions/<cid>/basedata/..."]
    Root --> Stock["股票系统<br/>/api/competitions/<cid>/stock/..."]
    Root --> Regions["区域、消费方需求<br/>/api/competitions/<cid>/regions/..."]
    Root --> Tools["计时器工具<br/>/api/competitions/<cid>/timers/..."]
```

**图表来源**
- [companies/urls.py:1-13](file://BusinessCompetitionManagerWeb/apps/competition/companies/urls.py#L1-L13)
- [contracts/urls.py:1-27](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py#L1-L27)
- [fiscal/urls.py:1-13](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/urls.py#L1-L13)
- [fieldlogs/urls.py:1-9](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/urls.py#L1-L9)
- [audit/urls.py:1-7](file://BusinessCompetitionManagerWeb/apps/competition/audit/urls.py#L1-L7)
- [settlement/urls.py:1-19](file://BusinessCompetitionManagerWeb/apps/competition/settlement/urls.py#L1-L19)
- [basedata/urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)
- [stock/urls.py:1-28](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py#L1-L28)
- [regions/urls.py:1-26](file://BusinessCompetitionManagerWeb/apps/competition/regions/urls.py#L1-L26)
- [tools/urls.py:1-10](file://BusinessCompetitionManagerWeb/apps/competition/tools/urls.py#L1-L10)

**本节来源**
- [competitions/urls.py:1-17](file://BusinessCompetitionManagerWeb/apps/global_/competitions/urls.py#L1-L17)
- [companies/urls.py:1-13](file://BusinessCompetitionManagerWeb/apps/competition/companies/urls.py#L1-L13)
- [contracts/urls.py:1-27](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py#L1-L27)

## 架构总览

比赛域 API 的执行链可归纳为五个阶段：上下文解析、权限校验、模型访问、业务服务调用、标准化响应。其中上下文解析决定数据库别名；权限层区分超级管理员、比赛主席、角色成员与公司可见范围；业务服务负责状态机、冻结、合同引擎、结算试算、同步增量与删除影响分析；响应统一采用包含业务状态码的结构。

```mermaid
sequenceDiagram
    participant Client as "客户端"
    participant Router as "Django 路由"
    participant View as "视图类"
    participant Auth as "权限与可见性检查"
    participant Service as "领域服务"
    participant DB as "比赛库 / 默认库"

    Client->>Router: "GET /api/competitions/<cid>/..."
    Router->>View: "解析 cid 并分发"
    View->>Auth: "校验比赛上下文与可见性"
    Auth-->>View: "授权通过或返回 403"
    View->>Service: "调用领域服务"
    Service->>DB: "读写分库表"
    DB-->>Service: "ORM 结果"
    Service-->>View: "标准化业务结果"
    View-->>Client: "{ code, message, details }"
```

**图表来源**
- [competitions/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/competitions/views.py#L1-L200)
- [companies/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/companies/views.py#L1-L200)

## 各业务端点详解

### competitions —— 比赛元数据、生命周期、回滚、取消、事件与仪表盘布局

#### 列表与创建

- **HTTP 方法与路径**：`GET /api/competitions`、`POST /api/competitions`
- **权限**：`IsAuthenticated`；创建需超级管理员。
- **GET 行为**：系统超级管理员查看所有比赛，普通用户仅查看拥有活跃身份的比赛；已结束比赛排在末尾，最多返回 200 条，并附带简短缓存。
- **POST 关键字段**：`name`、`hostSchoolIds` 或兼容的 `hostSchoolId`、`code`、`coverImage`、`ticketImage`、`location`、`staffingInfo`。
- **成功响应**：201，含比赛元数据；失败返回 400 或 403。

| 字段 | 含义 | 必填 | 约束 |
|---|---|---:|---|
| `name` | 比赛名称 | 是 | 不能为空 |
| `hostSchoolIds` | 办赛学校 ID 数组 | 是 | 至少一个有效 ID |
| `hostSchoolId` | 旧版单值兼容 | — | 仅当 `hostSchoolIds` 缺失时使用 |
| `code` | 比赛代码 | 否 | 存在性校验，冲突返回 400 |
| `coverImage` | 封面图标识 | 否 | 可为空字符串 |
| `ticketImage` | 票券图标识 | 否 | 可为空字符串 |
| `location` | 地点 | 否 | 可为空字符串 |
| `staffingInfo` | 人员安排说明 | 否 | 可为空字符串 |

#### 详情、元信息更新、生命周期转移、回滚、取消、状态事件与仪表盘布局

| 端点 | 方法 | 权限 | 作用 |
|---|---:|---|---|
| `/api/competitions/{cid}` | GET | 认证用户且对比赛有可见身份 | 读取比赛基本信息 |
| `/api/competitions/{cid}/meta` | PATCH | 系统超级管理员或比赛超级管理员 | 完善比赛信息与办赛学校 |
| `/api/competitions/{cid}/transition` | POST | 系统超级管理员或比赛超级管理员 | 完善比赛信息加激活码后开赛、结束、结算、关闭 |
| `/api/competitions/{cid}/rollback` | POST | 超级管理员 | 受控回退到更早状态并保留审计记录 |
| `/api/competitions/{cid}/cancel` | POST | 对应比赛超级管理员 | 撤销已开启比赛的运行资格 |
| `/api/competitions/{cid}/status-events` | GET | 对应比赛成员 | 获取比赛状态变更事件 |
| `/api/competitions/{cid}/dashboard` | GET | 对应比赛成员 | 读取比赛包中的仪表盘布局 |
| `/api/competitions/{cid}/permissions` | GET | 对应比赛成员 | 读取当前用户在比赛中的权限信息 |

`meta` 的 `code` 最长 32 字符，`patch` 支持覆盖 `coverImage`、`ticketImage`、`location`、`staffingInfo`；学校更新同时接受 `hostSchoolIds` 与兼容字段。

生命周期转移失败时抛出非预期状态变化会被转换为 400；其余常见错误包括 404（找不到比赛）、403（无可见身份）。

**本节来源**
- [competitions/urls.py:1-17](file://BusinessCompetitionManagerWeb/apps/global_/competitions/urls.py#L1-L17)
- [competitions/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/competitions/views.py#L1-L200)

#### curl 示例

```bash
curl -H "Authorization: Bearer <token>" https://host/api/competitions \
  -H "X-Competition-Id: <cid>"

curl -H "Authorization: Bearer <token>" \
     -H "Content-Type: application/json" \
     https://host/api/competitions \
  --data '{"name":"新赛事","hostSchoolIds":[1],"code":"BCM2026"}'

curl -H "Authorization: Bearer <token>" \
     -H "Content-Type: application/json" \
     https://host/api/competitions/1/meta \
  --data '{"code":"NEW_CODE","location":"线上"}'

curl -H "Authorization: Bearer <token>" \
     -H "Content-Type: application/json" \
     https://host/api/competitions/1/transition \
  --data '{"target":"OPEN","note":"启动首轮"}'
```

### companies —— 公司信息、数据表、字段访问与手工修改

#### 公司列表

- **HTTP 方法与路径**：`GET /api/competitions/{cid}/companies`
- **查询参数**：
  - `assigned=1`：仅返回已分配给队伍的公司。
  - `all=1`：超级管理员或比赛主席可读全部公司；其他角色仍按自身可见范围返回，避免前端因 403 无法判断真实数据量。
- **权限**：`IsAuthenticated`，可见范围由所属公司集合决定。
- **响应结构**：每个元素包含 `id`、`name`、`industryKey`、`teamId`、`teamName`、`regionId`、`status`、`createdAt`。
- **缓存**：公司列表按 `cid`、是否仅已分配、可见范围三元组缓存，失效广播来自公司及团队相关写操作。

#### 公司数据表

- **HTTP 方法与路径**：`GET /api/competitions/{cid}/companies/{pk}/tables/{table}`
- **table 取值**：`entity` 表示实体信息表，`finance` 表示财务报表。
- **响应字段**：
  - `company`：公司基础信息。
  - `table`：表名。
  - `fields`：包含 `key`、`name`、`type`、`industryKey`、`isCalculated`、`formula`、`group`、`min`、`max`、`values`、`versions` 的字段数组。
- **权限**：仅可查看本人公司；读取不受管理员限制。

#### 公司行业字段与手工字段修改

- **HTTP 方法与路径**：
  - `GET /api/competitions/{cid}/companies/{pk}/industry-fields`
  - `PATCH /api/competitions/{cid}/companies/{pk}/fields`
- **关键字段**：`fieldKey`、`value`、`fiscalYearId`。
- **字段类型强制转换**：数字、布尔、日期、文本、字典与列表均会进行格式校验。数值型不允许 `NaN` 与无穷数，同时应用 `min`、`max` 边界。
- **权限**：仅超级管理员可手工修改公司字段；且需对被修改公司拥有行动权限。被规则冻结的字段将拒绝修改。
- **错误处理**：非法类型返回 400，越权返回 403。

```mermaid
flowchart TD
    Start(["PATCH 公司字段"]) --> CheckAdmin["校验超级管理员与公司对行动权限"]
    CheckAdmin --> Valid{"合法?"}
    Valid -- "否" --> Deny["返回 403"]
    Valid -- "是" --> LoadField["加载字段定义"]
    LoadField --> Coerce["按字段类型强转与校验"]
    Coerce --> Range{"数值在 min/max 内?"}
    Range -- "否" --> FieldError["返回 400"]
    Range -- "是" --> Save["保存值与版本并落日志"]
    Save --> Done(["返回更新后的值"])
```

**图表来源**
- [companies/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/companies/views.py#L1-L200)

**本节来源**
- [companies/urls.py:1-13](file://BusinessCompetitionManagerWeb/apps/competition/companies/urls.py#L1-L13)
- [companies/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/companies/views.py#L1-L200)

#### curl 示例

```bash
curl -H "Authorization: Bearer <token>" \
  https://host/api/competitions/1/companies?assigned=1

curl -H "Authorization: Bearer <token>" \
  https://host/api/competitions/1/companies/42/tables/entity

curl -H "Authorization: Bearer <token>" \
     -H "Content-Type: application/json" \
  https://host/api/competitions/1/companies/42/fields \
  --data '{"fieldKey":"revenue","value":1000,"fiscalYearId":1}'
```

### industries —— 产业字段元数据

| 端点 | 方法 | 说明 |
|---|---:|---|
| `/api/competitions/{cid}/industry-fields` | GET | 列出产业字段 |
| `/api/competitions/{cid}/industry-fields/reorder` | POST | 调整字段顺序 |
| `/api/competitions/{cid}/industry-fields/{key}` | GET | 按字段键读取字段及其分组配置 |

这些字段构成公司财务表与实体表的数据模型基础，并通过 Company 表格视图映射为 `dataTable` 归属与 `isCalculated`、`formula`、`min`、`max` 等渲染所需元数据。

**本节来源**
- [industries/urls.py:1-13](file://BusinessCompetitionManagerWeb/apps/competition/industries/urls.py#L1-L13)

### contracts —— 合同全生命周期、Effect 明细、账本与修改审批

#### 主要端点

| 端点 | 方法 | 语义 |
|---|---:|---|
| `/api/competitions/{cid}/contracts` | GET、POST | 列举合同并创建草稿 |
| `/api/competitions/{cid}/contracts/plugins/{key}/dry-run` | POST | 执行插件 dry-run，不写生产状态 |
| `/api/competitions/{cid}/contracts/{pk}` | GET | 读取合同详情 |
| `/api/competitions/{cid}/contracts/{pk}/submit` | POST | 提交待审合同 |
| `/api/competitions/{cid}/contracts/{pk}/confirm` | POST | 确认执行 |
| `/api/competitions/{cid}/contracts/{pk}/reject` | POST | 拒绝并退回 |
| `/api/competitions/{cid}/contracts/{pk}/terminate` | POST | 终止合同 |
| `/api/competitions/{cid}/contracts/{pk}/retry-execute` | POST | 重试执行 |
| `/api/competitions/{cid}/contracts/{pk}/effects` | GET | 查询 Effect 明细 |
| `/api/competitions/{cid}/contracts/{pk}/ledger` | GET | 查询账本变更 |
| `/api/competitions/{cid}/contracts/{pk}/request-modify` | POST | 发起修改申请 |
| `/api/competitions/{cid}/contracts/{pk}/modify/review` | POST | 审核修改申请 |
| `/api/competitions/{cid}/contracts/{pk}/modify/submit` | POST | 重新提交修改后的合同 |
| `/api/competitions/{cid}/contracts/{pk}/backfill/review` | POST | 回填审核 |

```mermaid
stateDiagram-v2
    [*] --> Draft : "创建合同"
    Draft --> PendingReview : "提交"
    PendingReview --> Executed : "确认"
    PendingReview --> Rejected : "拒绝"
    Executed --> Terminated : "终止"
    Executed --> Retry : "重试执行"
    Retry --> Executed : "执行成功"
    Executed --> ModifyRequested : "发起修改"
    ModifyRequested --> PendingReview : "修改提交"
    Rejected --> Draft : "驳回或编辑后再次提交"
```

**图表来源**
- [contracts/urls.py:1-27](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py#L1-L27)

dry-run 与正式执行共享插件 SDK 输入校验与 Effect 生成逻辑，但 dry-run 不改变合同最终状态，适合调试表单、计算结果与 Effect 摘要。

**本节来源**
- [contracts/urls.py:1-27](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py#L1-L27)

### fiscal-years —— 财年、开启、关闭、备份与字段快照

| 端点 | 方法 | 作用 |
|---|---:|---|
| `/api/competitions/{cid}/fiscal-years` | GET | 获取财年列表 |
| `/api/competitions/{cid}/fiscal-years/open` | POST | 开启财年 |
| `/api/competitions/{cid}/fiscal-years/close` | POST | 关闭财年 |
| `/api/competitions/{cid}/fiscal-years/{fy_id}/backups` | GET | 列出财年备份 |
| `/api/competitions/{cid}/fiscal-years/{fy_id}/field-snapshots` | GET | 列出字段快照 |

开启财年意味着该周期的公司字段进入受控采集；关闭后新增字段更新与合同执行应遵守冻结规则。备份用于周期恢复，字段快照用于回溯某时刻的值与版本。

**本节来源**
- [fiscal/urls.py:1-13](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/urls.py#L1-L13)

### logs/fields —— 字段值变更日志、公司选项与导出

| 端点 | 方法 | 用途 |
|---|---:|---|
| `/api/competitions/{cid}/logs/fields` | GET | 分页查询字段值变更日志 |
| `/api/competitions/{cid}/logs/fields/companies` | GET | 获取日志筛选使用的公司选项 |
| `/api/competitions/{cid}/logs/fields/export` | GET/POST | 导出日志为文件 |

字段日志用于追踪合约执行、手工修改、公式重算等引起的字段值变化，是公司报表与审计链路的重要辅助数据。

**本节来源**
- [fieldlogs/urls.py:1-9](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/urls.py#L1-L9)

### audit-logs —— 审计日志

- **HTTP 方法与路径**：`GET /api/competitions/{cid}/audit-logs`
- **用途**：聚合比赛域的关键操作审计条目，例如状态转移、回退、合同审批、字段人工修改等。
- **扩展点**：可通过审计服务注册新的审计事件，使其与现有列表查询保持一致。

**本节来源**
- [audit/urls.py:1-7](file://BusinessCompetitionManagerWeb/apps/competition/audit/urls.py#L1-L7)

### settlement —— 评分准则、奖项、候选批次与试算

| 端点 | 方法 | 作用 |
|---|---:|---|
| `/api/competitions/{cid}/settlement/config` | GET/POST | 读取与创建评分准则 |
| `/api/competitions/{cid}/settlement/config/{kind}/{pk}` | DELETE | 删除评分准则 |
| `/api/competitions/{cid}/settlement/candidates` | GET | 列出候选批次 |
| `/api/competitions/{cid}/settlement/run` | POST | 正式结算 |
| `/api/competitions/{cid}/settlement/preview` | GET | 试算预览 |
| `/api/competitions/{cid}/settlement/export` | GET/POST | 导出数据 |
| `/api/competitions/{cid}/settlement/result` | GET | 读取结算结果 |
| `/api/competitions/{cid}/awards` | GET | 名次（只读） |
| `/api/competitions/{cid}/awards/grants` | GET/POST | 人工发放奖项 |
| `/api/competitions/{cid}/awards/grants/{pk}` | GET | 单项发放结果详情 |

预览与正式结算共用评分与排名逻辑；预览不会产生不可回滚的最终结果，便于评审前核对。

**本节来源**
- [settlement/urls.py:1-19](file://BusinessCompetitionManagerWeb/apps/competition/settlement/urls.py#L1-L19)

### basedata —— 10 类基础数据 CRUD、删除影响分析与数据建模

#### 通用表格行接口

| 端点 | 方法 | 说明 |
|---|---:|---|
| `/api/competitions/{cid}/basedata/{table}` | GET、POST | 列表与新增记录 |
| `/api/competitions/{cid}/basedata/{table}/{pk}` | GET、PUT、DELETE | 获取、更新、删除记录 |
| `/api/competitions/{cid}/basedata/{table}/{pk}/impact` | GET | 删除影响分析 |

`table` 既包括历史 10 类基础数据，也包括由动态类型生成的兼容表。删除时需优先调用 `impact` 查看被下游引用情况。

#### 数据建模接口

| 端点 | 方法 | 作用 |
|---|---:|---|
| `/api/competitions/{cid}/data-model/types` | GET、POST | 数据类型目录 |
| `/api/competitions/{cid}/data-model/types/{pk}` | GET、PUT、DELETE | 单条类型 |
| `/api/competitions/{cid}/data-model/types/{pk}/publish` | POST | 发布类型 |
| `/api/competitions/{cid}/data-model/types/{pk}/fields` | GET、POST | 类型字段 |
| `/api/competitions/{cid}/data-model/types/{pk}/records` | GET | 记录列表 |
| `/api/competitions/{cid}/data-model/types/{pk}/import` | POST | 批量导入记录 |
| `/api/competitions/{cid}/data-model/fields/{pk}` | GET、PUT | 单字段定义 |
| `/api/competitions/{cid}/data-model/records/{pk}` | GET、PUT、DELETE | 记录详情 |
| `/api/competitions/{cid}/data-model/records/{pk}/links` | GET | 记录关联 |
| `/api/competitions/{cid}/data-model/relations` | GET、POST | 关系类型目录 |
| `/api/competitions/{cid}/data-model/relations/{pk}` | GET、PUT、DELETE | 关系类型详情 |
| `/api/competitions/{cid}/data-model/relations/{pk}/links` | GET | 关系关联 |
| `/api/competitions/{cid}/data-model/links/{pk}` | GET、PUT | 关联详情 |
| `/api/competitions/{cid}/data-model/config/export` | GET | 导出数据建模配置 |
| `/api/competitions/{cid}/data-model/config/import` | POST | 导入数据建模配置 |

此外还提供地图配置、地图图层几何与地图导入端点，路径优先级高于通用 `{table}`，防止 `map-settings` 等静态路径被当作表名匹配。

```mermaid
erDiagram
  TYPE {
    int id PK
    string name
    boolean published
    timestamp created_at
  }
  FIELD {
    int id PK
    int type_id FK
    string field_key
    string field_type
  }
  RECORD {
    int id PK
    int type_id FK
    jsonb values
  }
  RELATION_TYPE {
    int id PK
    string name
  }
  LINK {
    int id PK
    int relation_id FK
    int from_record_id FK
    int to_record_id FK
  }

  TYPE ||--o{ FIELD : "包含"
  TYPE ||--o{ RECORD : "承载"
  RELATION_TYPE ||--o{ LINK : "声明"
  RECORD ||--o{ LINK : "起点"
  RECORD ||--o{ LINK : "终点"
```

**图表来源**
- [basedata/urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)

**本节来源**
- [basedata/urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)

### stock —— 行情、K 线、委托、资金账户、订单、轮次推进与市场同步

| 端点 | 方法 | 说明 |
|---|---:|---|
| `/api/competitions/{cid}/stock/stocks` | GET | 股票列表 |
| `/api/competitions/{cid}/stock/stocks/{code}` | GET | 单只股票详情 |
| `/api/competitions/{cid}/stock/stocks/{code}/candles` | GET | K 线序列 |
| `/api/competitions/{cid}/stock/book` | GET | 盘口 |
| `/api/competitions/{cid}/stock/accounts` | GET、POST | 资金账户列表与新增 |
| `/api/competitions/{cid}/stock/accounts/{pk}` | GET、PUT、DELETE | 账户详情、更新、删除 |
| `/api/competitions/{cid}/stock/pe-field-options` | GET | 行业 PE 多选候选 |
| `/api/competitions/{cid}/stock/orders` | GET、POST | 委托下单 |
| `/api/competitions/{cid}/stock/orders/{pk}` | GET、PUT、DELETE | 委托详情、更新、删除 |
| `/api/competitions/{cid}/stock/round/advance` | POST | 推进交易轮次 |
| `/api/competitions/{cid}/stock/market` | GET | 市场状态与配置 |
| `/api/competitions/{cid}/stock/sync` | GET | 增量同步 |

`stock/stocks/{code}/candles` 必须在 `stock/stocks/{code}` 之前声明，否则 `{code}` 段可能被误匹配为 K 线子路径。

**本节来源**
- [stock/urls.py:1-28](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py#L1-L28)

### regions —— 区域总览、按名称查询、区域字段与消费者需求

| 端点 | 方法 | 说明 |
|---|---:|---|
| `/api/competitions/{cid}/regions` | GET | 区域列表 |
| `/api/competitions/{cid}/regions/map-overview` | GET | 地图概览聚合 |
| `/api/competitions/{cid}/regions/by-name/{name}/overview-cards` | GET | 按名称读取概览卡片 |
| `/api/competitions/{cid}/regions/{pk}` | GET | 区域详情 |
| `/api/competitions/{cid}/regions/{pk}/overview-cards` | GET | 区域概览卡片 |
| `/api/competitions/{cid}/region-fields` | GET | 区域字段定义 |
| `/api/competitions/{cid}/regions/by-name/{name}/field-values` | GET | 读取区域字段的值 |
| `/api/competitions/{cid}/regions/by-name/{name}/field-values/{key}` | GET | 读取单个字段值 |
| `/api/competitions/{cid}/consumer-demands` | GET | 消费方需求列表 |
| `/api/competitions/{cid}/consumer-demands/{pk}` | GET | 消费方需求详情 |

需要注意静态或参数化子路径必须先于 `regions/{pk}`，以免 `by-name` 被当作整型 ID 或 `{pk}` 提前消耗。区域字段的值可按区域读取，并由超级管理员执行手工修改。

**本节来源**
- [regions/urls.py:1-26](file://BusinessCompetitionManagerWeb/apps/competition/regions/urls.py#L1-L26)

### timers —— 计时器

| 端点 | 方法 | 说明 |
|---|---:|---|
| `/api/competitions/{cid}/timers` | GET、POST | 列举计时器并新建 |
| `/api/competitions/{cid}/timers/{pk}` | GET、PUT、DELETE | 读取、更新、删除计时器 |

计时器作为工具箱组件供管理层控制赛程节奏；其生命周期与普通比赛域资源一样受比赛上下文与权限保护。

**本节来源**
- [tools/urls.py:1-10](file://BusinessCompetitionManagerWeb/apps/competition/tools/urls.py#L1-L10)

## 依赖关系分析

比赛域的所有业务视图依赖四个层次的抽象：

1. **上下文与库路由**：通过 `get_competition_alias` 解析线程局部比赛别名，并把 ORM 读写定位到对应的 `comp_` 数据库。
2. **权限层**：区分认证用户、超级管理员、比赛主席、成员身份、公司可见性与公司对行动权限。
3. **模型层**：公司、产业字段、合同、财年、日志、区域、结算、基础数据与股票模型。
4. **服务层**：竞赛状态转移、合同引擎、插件 dry-run、结算评分、增量同步与导入导出。

```mermaid
graph LR
    Ctx["比赛上下文"] --> Router["多库路由器"]
    Router --> Models["比赛域 ORM 模型"]
    View["REST 视图"] --> Auth["权限与可见性"]
    View --> Services["领域服务"]
    Services --> Models
    Models --> DB["默认库与 comp_* 库"]
```

**图表来源**
- [routing.py:1-75](file://BusinessCompetitionManagerWeb/apps/competition/routing.py#L1-L75)
- [companies/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/companies/views.py#L1-L200)

**本节来源**
- [routing.py:1-75](file://BusinessCompetitionManagerWeb/apps/competition/routing.py#L1-L75)
- [companies/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/companies/views.py#L1-L200)

## 性能考量

- **列表缓存**：公司列表按可见范围缓存，减少频繁聚合查询。
- **路由顺序**：股票 K 线、区域按名称、基于数据的地图配置等静态或特殊子路径必须置于通配 `/{pk}` 与 `/{table}` 之前，避免多余解析与误匹配。
- **只读优先**：大部分查询走只读分支，写入集中在合同提交、结算、账号与订单管理等明确写入端点。
- **增量化同步**：股票同步提供独立 `/sync` 协议端点，把高频行情读取从普通详情接口解耦。
- **建库幂等**：`create_competition_database` 重复调用不会重复建库，异常情况下仍可补迁与补齐默认数据模型。

## 故障排查指南

| 现象 | 可能原因 | 建议处理方式 |
|---|---|---|
| 访问比赛域模型抛运行时错误 | 请求未处于比赛上下文 | 确保 URL 含 `{cid}` 或携带 `X-Competition-Id` |
| 公司字段修改返回 403 | 不是超级管理员或对该公司无行动权限 | 先检查用户身份、比赛主席身份与公司管辖关系 |
| 字段值提交返回 400 | 类型、边界、JSON 结构不符合字段定义 | 对照 `type`、`min`、`max`、`field_key` 调整请求体 |
| 公司表格返回 403 | 无权查看该公司 | 检查公司是否属于本人队伍或是否在可见范围内 |
| 合同提交后状态未达预期 | dry-run 与正式执行混淆，或插件输入校验失败 | 先用插件 dry-run 校验，再调用提交/确认 |
| 统计查询缓慢 | 列表缺少索引或可见范围过宽 | 缩小 `assigned`、`company` 范围，使用后端提供的过滤参数 |
| 423 规则冻结 | 合同、财年或字段受冻结规则保护 | 查看冻结策略，等待规则开放后再提交 |

**本节来源**
- [companies/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/companies/views.py#L1-L200)
- [contracts/urls.py:1-27](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py#L1-L27)
- [stock/urls.py:1-28](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py#L1-L28)

## 结论

比赛域 API 以统一的 `/api/competitions/{cid}/...` 前缀对外暴露 11 个领域的接口，底层由多库路由器、权限层、ORM 模型与服务层共同协作。文档中列出的每个端点均可按以下顺序理解：先确定路径模板，再确认请求体字段与权限要求，接着对照响应结构解析业务结果，最后在遇到 400、403、404、423 等状态时结合冻结、可见范围与字段定义做定向排查。