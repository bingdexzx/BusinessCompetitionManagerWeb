# 系统与工具 API

<cite>
**本文档引用的文件**
- [urls.py](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py)
- [views.py（健康检查）](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L8-L40)
- [jobs/views.py](file://BusinessCompetitionManagerWeb/apps/global_/jobs/views.py)
- [jobs/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/jobs/urls.py)
- [messages/views.py](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py)
- [messages/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py)
- [profiles/views.py](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py)
- [profiles/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py)
- [sysconfig/views.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py)
- [sysconfig/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py)
- [sysconfig/models.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/models.py)
- [files/views.py](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py)
- [files/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/files/urls.py)
</cite>

## 目录
1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 简介

本章节定义「系统与工具」子域的所有 REST 接口，统一以 `/api` 为前缀。这些接口由 Django 根路由聚合装配：

- 根路由挂载 `apps.global_.accounts`、`jobs`、`messages`、`profiles`、`sysconfig`、`files` 等应用；
- `GET /api/health` 是全局入口之外的独立视图，用于对外暴露服务与健康探针；
- 所有写操作均带有权限校验（登录态或系统超级管理员），读操作多数需要登录态。

文档覆盖以下功能面：

| 功能面 | 基础路径 | 说明 |
| --- | --- | --- |
| 健康检查 | `/api/health` | 数据库与后台作业状态探针 |
| 后台作业 | `/api/competitions/{cid}/jobs`、`/api/competitions/{cid}/jobs/{pk}` | 提交异步任务、轮询进度 |
| 个人档案 | `/api/me/awards`、`/me/tickets`、`/me/medals`、`/medals/{mid}`、`/medals` | 获奖记录、纪念票、奖牌展示与管理 |
| 站内信 | `/api/messages/*` | 收件箱、发件箱、已读标记、通讯录 |
| 系统设置 | `/api/system/rate-limit*`、`/api/system/network-log` | 限流策略与网络日志开关 |
| 文件服务 | `/api/files/*`、`/api/messages/upload-image` | 上传、白名单读取、地图背景、消息图片 |

## 项目结构

根路由将所有全局域 URL 挂载到 `/api/` 前缀下，形成如下装配关系：

```mermaid
graph TB
    Root["根路由<br/>BusinessCompetitionManagerWeb/urls.py"]
    Root --> Health["GET /api/health"]
    Root --> Accounts["apps.global_.accounts.urls"]
    Root --> Jobs["apps.global_.jobs.urls<br/>competitions/<int:cid>/jobs"]
    Root --> Profiles["apps.global_.profiles.urls<br/>me/... /medals"]
    Root --> Messages["apps.global_.messages.urls<br/>messages/*"]
    Root --> Sysconfig["apps.global_.sysconfig.urls<br/>system/*"]
    Root --> Files["apps.global_.files.urls<br/>files/* /messages/upload-image"]

    subgraph "全局域"
        Accounts
        Jobs
        Profiles
        Messages
        Sysconfig
        Files
    end
```

**图示来源**
- [urls.py:41-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L41-L72)

**本节来源**
- [urls.py:41-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L41-L72)

## 核心组件

### 健康检查 GET /api/health

`health` 视图对两个子系统做探测并返回统一 JSON：

| 字段 | 含义 | 取值 |
| --- | --- | --- |
| `status` | 服务整体状态 | `ok` 或 `error` |
| `service` | 服务名 | 固定为 `gipfel` |
| `checks.database` | 默认数据库连通性 | `ok` / `error` |
| `checks.jobs.pending` | 待处理与运行中的后台作业数量 | 整数；异常时为 `null` |

HTTP 状态码语义：

- 当 `checks.database == 'ok'` 时返回 **200**；
- 否则返回 **503**。

调用示例（仅列出请求方法与路径）：

| HTTP 方法 | URL | 权限 |
| --- | --- | --- |
| GET | `/api/health` | 无需认证（公开探针） |

**本节来源**
- [urls.py:8-40](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L8-L40)

### 后台作业 POST /api/competitions/{cid}/jobs

该端点同时承担「提交任务」与「查询任务列表」两种职责，按 HTTP 方法区分：

| HTTP 方法 | URL | 权限 | 用途 |
| --- | --- | --- | --- |
| POST | `/api/competitions/{cid}/jobs` | 已登录且需具备比赛管理权限 | 提交异步任务，返回 201 |
| GET | `/api/competitions/{cid}/jobs` | 已登录且需具备比赛管理权限 | 返回列表（最多 20 条） |

请求参数：

| 参数 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `kind` | string | 是 | 任务类型，会被 `.strip().upper()` 规范化 |
| `payload` | object | 否 | 任务载荷，非字符串时必须为对象 |

成功时返回序列化后的作业对象（包含 `id`、`kind`、`competitionId`、`status`、`createdAt`、`finishedAt` 等字段）；缺少 `kind` 时返回 `code=400`，载荷非法也返回 400。

### 后台作业 GET /api/competitions/{cid}/jobs/{pk}

| HTTP 方法 | URL | 权限 | 用途 |
| --- | --- | --- | --- |
| GET | `/api/competitions/{cid}/jobs/{pk}` | 已登录且需具备比赛管理权限 | 查询单个作业详情（轮询用） |

响应体即作业序列化对象；不存在时返回 `code=404`。

### BackgroundJob 状态机与幂等性

后台作业由 `BackgroundJob` 模型表达，其生命周期由工作进程（`run_jobs` 命令）推进。典型状态流转如下：

```mermaid
stateDiagram-v2
    [*] --> PENDING : "enqueue()"
    PENDING --> RUNNING : "worker 拾取"
    RUNNING --> COMPLETED : "正常完成"
    RUNNING --> FAILED : "抛出异常"
    FAILED --> PENDING : "重试"
    COMPLETED --> [*]
```

- 健康检查中的 `jobs.pending` 统计的是 `status ∈ {PENDING, RUNNING}` 的作业总数；
- 作业通过 `enqueue(kind, competition_id, user, payload)` 入队，错误时抛出 `JobError`，API 层将其包装为带 `code` 的失败响应；
- 重复 `POST` 相同类型的任务会创建独立的作业记录，前端应通过轮询 `{cid}/{pk}` 获取进度。

**本节来源**
- [jobs/views.py:1-57](file://BusinessCompetitionManagerWeb/apps/global_/jobs/views.py#L1-L57)
- [jobs/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/jobs/urls.py#L1-L8)
- [urls.py:12-25](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L12-L25)

### 个人档案 GET /api/me/awards

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/me/awards` | 已登录 | 返回本人获得的奖项记录数组 |

每个条目包含 `id`、`competitionId`、`competitionName`、`teamName`、`awardName`、`awardKind`、`awardKindLabel`、`rank`、`awardLevel`、`score`、`medalId`、`medalName`、`detail`、`createdAt`。其中 `awardKindLabel` 由 `INDIVIDUAL`→`个人奖`、`COLLECTIVE`→`集体奖` 映射得到；未真正获得奖项（`award_name` 为空）的记录被排除。

**本节来源**
- [profiles/views.py:27-52](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py#L27-L52)
- [profiles/urls.py:5-7](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py#L5-L7)

### 个人档案 GET /api/me/tickets

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/me/tickets` | 已登录 | 返回本人加入比赛的纪念票数组（按 `created_at` 倒序） |

票据优先使用 `ticket_snapshot` 快照数据，缺失时回退拼接当前会员信息；`userName` 取自账号显示名（显示名为空则回退用户名）。字段包括 `competitionId`、`competitionName`、`ticketNo`、`ticketImage`、`identity`、`identityLabel`、`userName`、`joinedAt`。

**本节来源**
- [profiles/views.py:55-105](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py#L55-L105)
- [profiles/urls.py:6-7](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py#L6-L7)

### 个人奖牌列表 GET /api/me/medals

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/me/medals` | 已登录 | 返回全部电子奖牌数组 |

每个条目包含 `id`、`awardLevel`、`displayName`、`displayAsset`、`meta`。

**本节来源**
- [profiles/views.py:108-116](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py#L108-L116)
- [profiles/urls.py:7-8](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py#L7-L8)

### 电子奖牌详情 GET /api/me/medals/{mid}

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/me/medals/{mid}` | 已登录 | 在线展示指定奖牌（不提供下载） |

不存在时返回 404（DRF `get_object_or_404`）。

**本节来源**
- [profiles/views.py:119-125](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py#L119-L125)
- [profiles/urls.py:8-9](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py#L8-L9)

### 可管理的奖牌列表 POST /api/medals

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/medals` | 系统超级管理员 | 新增/更新奖牌，返回 201 |

请求字段：`awardLevel`（主键）、`displayName`、`displayAsset`、`meta`。内部使用 `update_or_create`，因此重复提交等价于幂等更新。

**本节来源**
- [profiles/views.py:128-140](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py#L128-L140)
- [profiles/urls.py:10-11](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py#L10-L11)

### 站内信 — 发送 POST /api/messages/send

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/messages/send` | 已登录 | 始终返回 **403** |

该接口已关闭发送能力，无论角色如何都返回 `code=403`，`message` 提示「消息中心已关闭发送功能，仅支持查看历史消息」。

**本节来源**
- [messages/views.py:82-91](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L82-L91)
- [messages/urls.py:7-7](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L7-L7)

### 站内信 — 我的收件箱 GET /api/messages

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/messages` | 已登录 | 收件箱分页列表 |

查询参数：

| 参数 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `limit` | integer | 50 | 页大小，范围 [1, 200] |
| `offset` | integer | 0 | 偏移量，最小为 0 |
| `unread` | string | 无 | 传 `1` 时只返回未读 |
| `kind` | string | 无 | 按消息种类过滤（大写匹配） |

失败时返回 `code=400`（`分页参数无效`）；成功时返回 `{total, unread, items}`。

**本节来源**
- [messages/views.py:51-80](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L51-L80)
- [messages/urls.py:6-6](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L6-L6)

### 站内信 — 我已发送 GET /api/messages/sent

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/messages/sent` | 已登录 | 返回最近 100 条本人发出的消息 |

每条消息附带 `recipients` 数组（含 `userId`、`username`、`readAt`）。

**本节来源**
- [messages/views.py:84-105](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L84-L105)
- [messages/urls.py:7-7](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L7-L7)

### 站内信 — 全部已读 POST /api/messages/read-all

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/messages/read-all` | 已登录 | 将本人所有未读收件人标记为已读 |

返回 `{ok: true, updated: 计数}`。

**本节来源**
- [messages/views.py:107-116](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L107-L116)
- [messages/urls.py:9-9](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L9-L9)

### 站内信 — 单条已读 POST /api/messages/{pk}/read

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/messages/{pk}/read` | 已登录 | 将指定收件人记录标记为已读 |

`pk` 指 `MessageRecipient.id`；若已经读过则静默返回 `{ok: true}`，保证幂等。

**本节来源**
- [messages/views.py:118-127](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L118-L127)
- [messages/urls.py:10-10](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L10-L10)

### 站内信 — 通讯录 GET /api/messages/address-book

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/messages/address-book` | 已登录 | 返回可选收件人（比赛 + 用户） |

响应体为 `{competitions, users}`：

- `competitions`：每项含 `id`、`name`、`memberCount`。选中的比赛表示「发送给全员」；
- `users`：每项含 `id`、`username`、`displayName`，多选时可精确定位收件人。

筛选与限制语义：

- 超级管理员可见全部比赛（最多 200 条）与全部活跃用户（最多 500 条）；
- 普通用户仅可见自己所属的比赛成员列表，以及同比赛的成员（含自己），并自动去重。

**本节来源**
- [messages/views.py:129-165](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L129-L165)
- [messages/urls.py:8-8](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L8-L8)

### 系统设置 — 限流策略 GET/PUT /api/system/rate-limit

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/system/rate-limit` | 系统超级管理员 | 读取当前配置与限流统计 |
| PUT | `/api/system/rate-limit` | 系统超级管理员 | 整体保存配置（严格校验） |

`GET` 返回 `{config, stats}`：

- `config`：有效配置（缺省回退策略）；
- `stats.throttleRecords`：`RequestThrottle` + `LoginThrottle` 计数记录总数；
- `stats.activeLocks`：`locked_until > now` 的锁定记录数。

`PUT` 的请求体经 `validate_config` 校验，失败返回 `code=400`；成功返回保存结果。

**本节来源**
- [sysconfig/views.py:28-50](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L28-L50)
- [sysconfig/urls.py:5-5](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py#L5-L5)
- [sysconfig/models.py:29-46](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/models.py#L29-L46)

### 系统设置 — 重置清零 POST /api/system/rate-limit/reset

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/system/rate-limit/reset` | 系统超级管理员 | 恢复默认配置（不删除历史记录） |

**本节来源**
- [sysconfig/views.py:52-59](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L52-L59)
- [sysconfig/urls.py:6-6](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py#L6-L6)

### 系统设置 — 记录列表 DELETE /api/system/rate-limit/records

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| DELETE | `/api/system/rate-limit/records` | 系统超级管理员 | 清空全部限流计数记录并失效配置缓存 |

返回 `{ok: true, cleared: 清空的记录数}`。

**本节来源**
- [sysconfig/views.py:61-71](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L61-L71)
- [sysconfig/urls.py:7-7](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py#L7-L7)
- [sysconfig/models.py:67-83](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/models.py#L67-L83)

### 系统设置 — 网络日志开关 GET/PUT /api/system/network-log

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/system/network-log` | 系统超级管理员 | 查询是否开启网络日志采集 |
| PUT | `/api/system/network-log` | 系统超级管理员 | 切换网络日志开关 |

请求体：`networkLogEnabled` 必须为布尔值，非法时报 `code=400`；成功返回更新后的状态。关闭后中间件不再写入 `NetworkLog`，但历史日志仍可查阅。

**本节来源**
- [sysconfig/views.py:73-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L73-L85)
- [sysconfig/urls.py:8-8](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py#L8-L8)
- [sysconfig/models.py:8-27](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/models.py#L8-L27)

### 文件服务 — 通用上传 POST /api/files/upload

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/files/upload` | 已登录 | 多段表单上传，落盘到 `MEDIA_ROOT/uploads/YYYY/MM/` |

请求为 `multipart/form-data`，包含 `file` 字段。约束：

- 扩展名须在 `ALLOWED_UPLOAD_EXTENSIONS` 白名单内（png/jpg/jpeg/gif/webp/pdf/xlsx/csv/zip/txt/md）；
- 大小不超过 `UPLOAD_MAX_BYTES`（默认 100MB）；
- 成功返回 201。

响应体：`url`、`fileName`、`size`、`contentType`、`uploadedAt`。

**本节来源**
- [files/views.py:124-158](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L124-L158)
- [files/urls.py:12-12](file://BusinessCompetitionManagerWeb/apps/global_/files/urls.py#L12-L12)

### 文件服务 — 读取 GET /api/files/view/{path:name}

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/files/view/{path:name}` | 已登录 | 白名单子目录内的文件直出 |

访问控制规则：

- 目标路径解析后必须位于 `MEDIA_ROOT` 下，否则返回 404；
- 相对路径必须以 `uploads/`、`map_backgrounds/`、`messages/` 之一开头，其余一律拒绝（`plugins`、`packages` 等不可读）；
- 返回 `FileResponse`，`as_attachment=false`，Content-Type 由扩展名推断。

注意：`{path:name}` 属于 Django path converter，会贪婪匹配 URL 剩余部分，请避免在路径中包含除斜杠外的特殊字符。

**本节来源**
- [files/views.py:160-181](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L160-L181)
- [files/urls.py:13-13](file://BusinessCompetitionManagerWeb/apps/global_/files/urls.py#L13-L13)

### 文件服务 — 地图背景 PATCH/POST/DELETE /api/competitions/{cid}/files/map-background

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/api/competitions/{cid}/files/map-background` | 已登录且可读比赛 | 返回 `{url, transform, bounds}` |
| POST | `/api/competitions/{cid}/files/map-background` | 已登录且可管理比赛 | 上传背景图文件或提供外链 URL |
| PATCH | `/api/competitions/{cid}/files/map-background` | 已登录且可管理比赛 | 仅更新 `transform` |
| DELETE | `/api/competitions/{cid}/files/map-background` | 已登录且可管理比赛 | 清除背景记录与磁盘文件 |

- `POST` 接收 `file` 或多段 `data`（`url` + 可选 `transform`）；`url` 长度上限 2048；
- `PATCH` 的 `transform` 可为 `{scale, x, y}` 对象或其字符串化形式；
- 成功写入使用 `update_or_create` 保证幂等。

**本节来源**
- [files/views.py:183-263](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L183-L263)
- [files/urls.py:14-14](file://BusinessCompetitionManagerWeb/apps/global_/files/urls.py#L14-L14)

### 文件服务 — 站内信图片 POST /api/messages/upload-image

| HTTP 方法 | URL | 权限 | 说明 |
| --- | --- | --- | --- |
| POST | `/api/messages/upload-image` | 已登录 | 上传图片，落盘到 `messages/YYYY/MM/` |

约束：

- 仅允许 png/jpg/jpeg/gif/webp；
- 大小不超过 `MESSAGE_IMAGE_MAX_BYTES`（默认 5MB）；
- 成功返回 201，响应体为 `{url}`。

**本节来源**
- [files/views.py:265-279](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L265-L279)
- [files/urls.py:15-15](file://BusinessCompetitionManagerWeb/apps/global_/files/urls.py#L15-L15)

## 架构总览

以下为全局 REST 接口的组件协作关系：

```mermaid
graph TB
    Client["前端 / 客户端"]
    UR["根路由<br/>urls.py"]
    H["health 视图"]
    JV["JobsView"]
    MV["MessagesView"]
    PV["ProfilesView"]
    SV["SysconfigView"]
    FV["FilesView"]
    DB["默认库<br/>default"]

    Client --> UR
    UR --> H
    UR --> JV
    UR --> MV
    UR --> PV
    UR --> SV
    UR --> FV

    JV --> DB
    MV --> DB
    PV --> DB
    SV --> DB
    FV --> Media["MEDIA_ROOT 文件系统"]
```

**图示来源**
- [urls.py:8-40](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L8-L40)
- [jobs/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/jobs/urls.py#L1-L8)
- [messages/urls.py:1-12](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L1-L12)
- [profiles/urls.py:1-11](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py#L1-L11)
- [sysconfig/urls.py:1-12](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py#L1-L12)
- [files/urls.py:1-20](file://BusinessCompetitionManagerWeb/apps/global_/files/urls.py#L1-L20)

## 详细组件分析

### 健康检查流程

```mermaid
sequenceDiagram
    participant C as "客户端"
    participant R as "根路由 health"
    participant D as "默认数据库"
    participant J as "BackgroundJob"

    C->>R: GET /api/health
    R->>D: SELECT 1
    D-->>R: ok / error
    R->>J: count(PENDING | RUNNING)
    J-->>R: pending 数量
    alt database 可用
        R-->>C: 200 {"status":"ok","service":"gipfel","checks"}
    else database 不可用
        R-->>C: 503 {"status":"error","service":"gipfel","checks"}
    end
```

**图示来源**
- [urls.py:8-40](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L8-L40)

### 后台作业提交流程

```mermaid
flowchart TD
    Start(["POST /api/competitions/{cid}/jobs"]) --> CheckAuth{"已登录?"}
    CheckAuth -->|否| AuthErr["返回认证错误"]
    CheckAuth -->|是| CheckPerms{"can_manage_competition(cid)"}
    CheckPerms -->|否| PermErr["返回 403"]
    CheckPerms -->|是| ParseKind["解析 kind 并规范化"]
    ParseKind --> ValidKind{"kind 非空?"}
    ValidKind -->|否| KindErr["返回 code=400"]
    ValidKind -->|是| ValidatePayload["校验 payload 为对象"]
    ValidatePayload --> PayloadOK{"payload 合法?"}
    PayloadOK -->|否| PayloadErr["返回 code=400"]
    PayloadOK -->|是| Enqueue["job_services.enqueue()"]
    Enqueue --> JobOK{"是否 JobError? "}
    JobOK -->|是| JobErr["返回 code=400"]
    JobOK -->|否| Serialize["serialize(job)"]
    Serialize --> Return201["返回 201 + 作业对象"]
```

**图示来源**
- [jobs/views.py:15-57](file://BusinessCompetitionManagerWeb/apps/global_/jobs/views.py#L15-L57)

### 站内信收件箱分页流程

```mermaid
flowchart TD
    Start(["GET /api/messages"]) --> Parse["解析 limit / offset / unread / kind"]
    Parse --> Valid{"limit & offset 合法?"}
    Valid -->|否| Bad["返回 400 分页参数无效"]
    Valid -->|是| BuildQS["构建 MessageRecipient 查询集"]
    BuildQS --> FilterUnread{"unread=1 ?"}
    FilterUnread -->|是| Unread["filter(read_at__isnull=True)"]
    FilterUnread -->|否| NoFilter["不过滤"]
    Unread --> FilterKind
    NoFilter --> FilterKind{"kind 存在?"}
    FilterKind -->|是| KindQ["filter(message__kind=kind.upper())"]
    FilterKind -->|否| Count
    KindQ --> Clamp["clamp limit∈[1,200], offset≥0"]
    Clamp --> Total["计算 total"]
    Total --> Slice["order_by(-created_at)[offset:offset+limit]"]
    Slice --> Serial["序列化 items"]
    Serial --> Return["返回 {total, unread, items}"]
```

**图示来源**
- [messages/views.py:51-80](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L51-L80)

### 文件读取安全校验流程

```mermaid
flowchart TD
    Start(["GET /api/files/view/{name}"]) --> Resolve["resolve(MEDIA_ROOT/name)"]
    Resolve --> InRoot{"位于 MEDIA_ROOT 内?"}
    InRoot -->|否| NotFound["返回 404 文件不存在"]
    InRoot -->|是| Allowed{"相对路径以 uploads/ 或 map_backgrounds/ 或 messages/ 开头?"}
    Allowed -->|否| NotFound
    Allowed -->|是| Type["推断 content_type"]
    Type --> Stream["FileResponse 流式返回"]
```

**图示来源**
- [files/views.py:160-181](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L160-L181)

## 依赖关系分析

```mermaid
graph LR
    URLs["根 urls.py"]
    JW["jobs/views.py"]
    MW["messages/views.py"]
    PW["profiles/views.py"]
    SW["sysconfig/views.py"]
    FW["files/views.py"]
    JM["jobs/models.py"]
    MM["messages/models.py"]
    PM["profiles/models.py"]
    SM["sysconfig/models.py"]
    FM["files/models.py"]

    URLs --> JW
    URLs --> MW
    URLs --> PW
    URLs --> SW
    URLs --> FW

    JW --> JM
    JW --> CommonAuth["common/authority.py"]
    MW --> MM
    MM --> Memberships["memberships/models.py"]
    PW --> PM
    SW --> SM
    FW --> FM
```

**图示来源**
- [urls.py:41-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L41-L72)
- [jobs/views.py:1-10](file://BusinessCompetitionManagerWeb/apps/global_/jobs/views.py#L1-L10)
- [messages/views.py:1-30](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L1-L30)
- [profiles/views.py:1-10](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py#L1-L10)
- [sysconfig/views.py:1-20](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L1-L20)
- [files/views.py:1-30](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L1-L30)

**本节来源**
- [urls.py:41-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L41-L72)

## 性能考量

- **健康检查**：每次请求都会连接默认数据库执行 `SELECT 1`，应仅在探针侧低频调用（如秒级轮询），避免成为压力源。
- **后台作业列表**：`GET /api/competitions/{cid}/jobs` 硬限制 20 条，适合前端轮询；作业数增长不影响排序开销（`order_by('-id')[:20]`）。
- **站内信收件箱**：`list` 默认 `limit=50`、上限 200；`total` 与 `unread` 均触发独立计数查询，在高并发收件箱场景下可能产生额外开销，建议在列表页使用增量刷新。
- **通讯录**：超级管理员端可能返回 200 条比赛 + 500 条用户，属全表扫描，应在内部网络侧使用。
- **文件读取**：通过 `FileResponse` 流式返回大文件，内存占用低；目录白名单校验在单次请求中完成，无额外外部依赖。
- **限流统计**：`GET /api/system/rate-limit` 的 `throttleRecords` 与 `activeLocks` 会做两条 `count()` 聚合，数据量大时应谨慎高频调用；`DELETE records` 会失效配置缓存。

## 故障排查指南

### 常见问题与定位要点

| 现象 | 可能原因 | 处理方式 |
| --- | --- | --- |
| 健康检查返回 503 | 默认数据库不可达，或 `BackgroundJob` 表不可读 | 检查数据库连接配置与会话池；确认 jobs 模型存在 |
| 后台作业提交返回 400 | `kind` 为空，或 `payload` 不是对象 | 校验请求体，确保 `kind` 为非空字符串 |
| 后台作业查询返回 404 | `pk` 不存在或不属于该比赛 | 先列队确认 id 是否存在 |
| 站内信发送返回 403 | 发送功能已全局关闭 | 无法启用；仅可使用历史查看与已读接口 |
| 站内信收件箱返回 400 | `limit` / `offset` 非数字或越界 | 按 `limit∈[1,200]`、`offset≥0` 修正 |
| 文件读取返回 404 | 路径穿越、不在白名单子目录、或文件不存在 | 确认路径以 `uploads/` / `map_backgrounds/` / `messages/` 开头 |
| 文件上传返回 400 | 扩展名不在白名单，或超出大小限制 | 核对允许扩展名与文件大小 |
| 限流请求返回 429 | 窗口内请求次数超限（`RequestThrottle.count` 超过阈值） | 关注响应头 `Retry-After`，按建议间隔重试；管理员可通过 `DELETE /api/system/rate-limit/records` 清零计数 |
| 后台作业列表权限不足 | 未携带登录态或不具备比赛管理权限 | 使用具备 `can_manage_competition` 角色的会话 |
| 系统设置被拒绝 | 当前用户不是系统超级管理员 | 使用超管会话访问 |
| 地图背景更新报 `transform` 非法 | `transform` 不是 JSON 对象或 `scale/x/y` 非数字 | 传入形如 `{"scale":1,"x":0,"y":0}` 的对象或等效字符串 |

### 限流策略与 429 语义

`RequestThrottle` 模型按分钟窗口存储计数，键格式为 `api:<userId\|ip>:<role>`；`locked_until` 非空且未到期即表示已被锁定。匿名端按客户端 IP 计数，同一 NAT 出口下的多个标签页共享额度，因此不应将配额设得过低。

`RateLimitConfig` 与 `SystemConfig` 均为全局单例（`pk=1`），通过 `load()` / `save_config()` 读写；配置变更后会通过 `invalidate_config_cache()` 失效缓存，保证后续请求生效。

**本节来源**
- [sysconfig/models.py:48-83](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/models.py#L48-L83)
- [sysconfig/views.py:28-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L28-L85)
- [messages/views.py:51-91](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L51-L91)
- [files/views.py:124-181](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L124-L181)

## 结论

本节完成了「系统与工具」子域的全部全局 REST 接口定义，覆盖健康探针、后台作业、个人档案、站内信、系统设置与文件服务六大功能面。所有接口统一走 `/api` 前缀，通过根路由聚合装配，并由各自的视图类声明权限（`IsAuthenticated` 与 `IsSystemSuperAdmin`）。对于关键边界行为——限流 429、路径穿越防护、发送能力关闭、单例配置与计数模型等——均已在各端点处给出明确契约与排查指引。