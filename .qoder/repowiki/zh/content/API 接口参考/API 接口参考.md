# API 接口参考

<cite>
**本文档引用的文件**
- [urls.py](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py)
- [throttle.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/throttle.py)
- [errors.py](file://BusinessCompetitionManagerWeb/apps/common/errors.py)
- [middleware.py](file://BusinessCompetitionManagerWeb/apps/common/middleware.py)
- [routing.py](file://BusinessCompetitionManagerWeb/apps/competition/routing.py)
- [accounts/views.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py)
- [accounts/serializers.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/serializers.py)
- [useradmin/views.py](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py)
- [useradmin/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/urls.py)
- [sysconfig/views.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py)
- [sysconfig/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py)
- [messages/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py)
- [schools/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/schools/urls.py)
- [jobs/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/jobs/urls.py)
- [packages/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/packages/urls.py)
- [consumers.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py)
- [stock/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py)
- [fiscal/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/urls.py)
- [contracts/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py)
- [basedata/urls.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py)
</cite>

## 目录
1. [介绍](#介绍)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细接口说明](#详细接口说明)
6. [依赖分析](#依赖分析)
7. [性能注意事项](#性能注意事项)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 介绍
本参考文档汇总 BusinessCompetitionManagerWeb 后端的 RESTful API 与 WebSocket 通知协议，覆盖认证与鉴权、全局域（account / useradmin / schools / competitions / jobs / memberships / logs / packages / teams / invites / profiles / messages / sysconfig / files）、比赛域（companies / contracts / fiscal / fieldlogs / audit / settlement / basedata / stock / regions / tools），以及统一错误响应格式、限流头与 trace id 传播方式。所有接口均挂载在 `api` 前缀下；比赛相关路径形如 `/api/competitions/{cid}/...`，其中 `{cid}` 为数字型比赛主键。

## 项目结构
路由由根路由集中组装，各业务模块的 urls 以 `path('api/', include(...))` 方式注册。

```mermaid
graph TB
    A["根路由<br/>urls.py"] --> B["全局域 accounts"]
    A --> C["全局域 useradmin"]
    A --> D["全局域 schools"]
    A --> E["全局域 competitions"]
    A --> F["全局域 jobs"]
    A --> G["全局域 memberships"]
    A --> H["全局域 logs"]
    A --> I["全局域 packages"]
    A --> J["全局域 teams"]
    A --> K["全局域 invites"]
    A --> L["全局域 profiles"]
    A --> M["全局域 messages"]
    A --> N["全局域 sysconfig"]
    A --> O["全局域 files"]
    A --> P["比赛域 companies"]
    A --> Q["比赛域 industries"]
    A --> R["比赛域 contracts"]
    A --> S["比赛域 fiscal"]
    A --> T["比赛域 fieldlogs"]
    A --> U["比赛域 audit"]
    A --> V["比赛域 settlement"]
    A --> W["比赛域 basedata"]
    A --> X["比赛域 stock"]
    A --> Y["比赛域 regions"]
    A --> Z["比赛域 tools"]
```

**图表来源**
- [urls.py:1-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L1-L72)

**本节来源**
- [urls.py:1-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L1-L72)

## 核心组件
- 统一错误处理器：将 DRF 异常翻译为 `{code, message, details}`，message 中文面向用户，details 保留原始信息。
- 网络日志中间件：注入 trace id（优先使用请求头 `X-Trace-Id`），记录 IP、设备、方法、状态码与耗时。
- 数据库背压中间件：限制每 worker 并发请求数，超限返回 503 + `Retry-After`。
- 比赛上下文中间件：从 URL 或 `X-Competition-Id` 解析比赛 id 并切换多库路由。
- 登录失败限流：按用户名 | IP 维度记录失败次数，达到阈值锁定窗口期间返回 429。

**本节来源**
- [errors.py:1-84](file://BusinessCompetitionManagerWeb/apps/common/errors.py#L1-L84)
- [middleware.py:1-200](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L1-L200)
- [throttle.py:1-84](file://BusinessCompetitionManagerWeb/apps/global_/accounts/throttle.py#L1-L84)

## 架构总览
以下序列图展示一次登录后获取个人资料、刷新令牌、WebSocket 连接及订阅资源变更的典型流程。

```mermaid
sequenceDiagram
    participant Client as "客户端"
    participant Auth as "LoginView"
    participant Refresh as "GipfelTokenRefreshView"
    participant WS as "NotificationConsumer"
    participant DB as "默认数据库"
    participant CompDB as "comp_{cid} 数据库"

    Client->>Auth: POST /api/auth/login {username,password}
    Auth->>DB: 校验用户、check_password
    DB-->>Auth: 用户对象
    Auth-->>Client: {access, refresh, user}

    Client->>Refresh: POST /api/auth/refresh {refresh}
    Refresh->>DB: 校验 tokenVersion(tv)
    DB-->>Refresh: token_version
    Refresh-->>Client: {access}

    Client->>WS: WS /ws/notifications?token=<access>
    WS->>WS: connect -> group_add(user_<id>, global)
    WS-->>Client: accept(101)

    Client->>WS: send {type:"subscribe", competitionId:<cid>}
    WS->>CompDB: _can_access_competition(cid)
    CompDB-->>WS: 授权结果
    WS-->>Client: {type:"resource:subscribed", competitionId:<cid>}

    Note over Client,CompDB: 后续 resource:changed 事件通过 channel_layer 推送
```

**图表来源**
- [accounts/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L1-L200)
- [accounts/serializers.py:1-127](file://BusinessCompetitionManagerWeb/apps/global_/accounts/serializers.py#L1-L127)
- [consumers.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L1-L200)
- [middleware.py:1-200](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L1-L200)

## 详细接口说明

### 1. 认证与鉴权接口（/api/auth/*）

| 方法 | 路径 | 权限 | 用途 |
| --- | --- | --- | --- |
| POST | /api/auth/register | AllowAny | 注册用户 |
| POST | /api/auth/login | AllowAny | 登录并登记设备 |
| POST | /api/auth/refresh | AllowAny | 刷新 access 令牌 |
| POST | /api/auth/change-password | IsAuthenticated | 修改密码（旧密校验） |
| GET | /api/auth/me | IsAuthenticated | 当前用户信息 |
| PATCH | /api/auth/me | IsAuthenticated | 更新 displayName/avatar/email/schoolId |
| GET | /api/auth/version | AllowAny | 服务端版本下发 |

- **Header 要求**：除登录/注册/刷新外的受保护接口需携带 `Authorization: Bearer <access>`；上传类接口需要 `Content-Type` 配合视图要求；WebSocket 连接用 query string 传入 `token=<access>`。
- **登录响应**：包含 `access`、`refresh`、`user` 三个字段；成功后调用设备登记并在 JWT payload 写入 `tv`、`username`、`is_superuser`。
- **失败限流**：同一用户名 | IP 在窗口内失败达上限返回 429，响应头含 `Retry-After`（秒）。

```bash
curl -X POST https://yourhost/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"alice","password":"Pa$$w0rd"}'
```

- **login 响应 Schema**

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| access | string | JWT 访问令牌 |
| refresh | string | JWT 刷新令牌 |
| user | object | 用户对象（见下方 UserSerializer 字段） |

- **UserSerializer 字段**：`id`、`username`、`email`、`displayName`、`avatar`、`school`、`schoolName`、`isActive`、`isSuperuser`、`dateJoined`、`memberships[]`（含 `id`、`competitionName`、`competitionStatus`、`identity`、`identityLabel`、`managedCompanies`）。

```bash
curl -X GET https://yourhost/api/auth/me \
  -H 'Authorization: Bearer <access>'
```

**本节来源**
- [accounts/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L1-L200)
- [accounts/serializers.py:1-127](file://BusinessCompetitionManagerWeb/apps/global_/accounts/serializers.py#L1-L127)
- [accounts/urls.py:1-16](file://BusinessCompetitionManagerWeb/apps/global_/accounts/urls.py#L1-L16)
- [throttle.py:1-84](file://BusinessCompetitionManagerWeb/apps/global_/accounts/throttle.py#L1-L84)

### 2. 全局域 API 清单

| 模块 | URL 前缀 | 方法与主要用途 |
| --- | --- | --- |
| accounts | /api | 账号注册/登录/刷新/改密、个人信息、版本、更新日志 |
| useradmin | /api/users | 用户列表、新建、详情、修改、删除、重置密码（仅系统超管） |
| schools | /api/schools | 学校增删改查 |
| competitions | /api | 比赛管理 |
| jobs | /api/competitions/{cid}/jobs | 后台任务列表与详情 |
| memberships | /api | 成员身份管理 |
| logs | /api | 日志查询 |
| packages | /api/competitions/{cid}… | 比赛包上传/发布/审批、合同类型、行业枚举 |
| teams | /api | 队伍管理 |
| invites | /api | 邀请管理 |
| profiles | /api | 资料管理 |
| messages | /api/messages | 站内信收件箱/已发送/发信/通讯录/全部已读 |
| sysconfig | /api/system | 流量限制配置、网络日志开关 |
| files | /api | 通用文件上传服务 |

示例 —— 用户管理分页查询（`page`、`pageSize`、`q`）：

```bash
curl -G "https://yourhost/api/users?page=1&pageSize=20&q=alice" \
  -H 'Authorization: Bearer <access>'
```

- **分页响应 Schema**：`items[]`、`total`、`page`、`pageSize`。`page` 最小值 1，`pageSize` 范围 1~100，超出会取边界值。

```bash
curl -X GET "https://yourhost/api/messages" \
  -H 'Authorization: Bearer <access>'
```

```bash
curl -X PUT "https://yourhost/api/system/rate-limit" \
  -H 'Authorization: Bearer <access>' \
  -H 'Content-Type: application/json' \
  -d '{}'
```

**本节来源**
- [useradmin/urls.py:1-20](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/urls.py#L1-L20)
- [useradmin/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L1-L200)
- [messages/urls.py:1-12](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L1-L12)
- [sysconfig/urls.py:1-12](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py#L1-L12)
- [sysconfig/views.py:1-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L1-L85)
- [jobs/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/jobs/urls.py#L1-L8)
- [packages/urls.py:1-16](file://BusinessCompetitionManagerWeb/apps/global_/packages/urls.py#L1-L16)
- [schools/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/schools/urls.py#L1-L8)

### 3. 比赛域 API 清单

所有比赛域接口遵循 `/api/competitions/{cid}/...`，其中 `{cid}` 为数字，由根路由分派到对应 app。常见子域如下：

| 子域 | URL 前缀 | 方法与主要用途 |
| --- | --- | --- |
| contracts | /api/competitions/{cid}/contracts | 合同 CRUD、提交/确认/拒绝/终止/重试执行/撤销修改/影响面/账本 |
| fiscal | /api/competitions/{cid}/fiscal-years | 财年列表、开启、关闭、备份、字段快照 |
| basedata | /api/competitions/{cid}/basedata | 地图设置/导入、动态建模（类型/字段/记录/关系/导入导出）、兼容表只读 |
| stock | /api/competitions/{cid}/stock | 行情、交易、账户、订单、轮次预支、市场、同步 |
| fieldlogs | /api/competitions/{cid}/fieldlogs | 现场日志 |
| audit | /api/competitions/{cid}/audit | 审计 |
| settlement | /api/competitions/{cid}/settlement | 结算 |
| companies | /api/competitions/{cid}/companies | 公司管理 |
| regions | /api/competitions/{cid}/regions | 区域与消费者需求、区域总览 |
| tools | /api/competitions/{cid}/tools | 工具箱（计时器） |

- **路径匹配顺序**：静态子路径（如 `map-settings`、`map-layer`、`map-import`）必须声明在通用 `<str:table>` 之前，避免被误当作表名匹配。
- **路由约束**：{cid} 必须是纯 ASCII 数字且不超过 BigAutoField 位数；不存在或已归档时直接返回 404 / 410（归档状态仅在 URL 显式指向该比赛的接口拦截）。

```bash
curl -X GET "https://yourhost/api/competitions/1/fiscal-years" \
  -H 'Authorization: Bearer <access>'
```

```bash
curl -X GET "https://yourhost/api/competitions/1/stock/stocks" \
  -H 'Authorization: Bearer <access>'
```

```bash
curl -X GET "https://yourhost/api/competitions/1/basedata/map-settings" \
  -H 'Authorization: Bearer <access>'
```

**本节来源**
- [urls.py:1-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L1-L72)
- [contracts/urls.py:1-27](file://BusinessCompetitionManagerWeb/apps/competition/contracts/urls.py#L1-L27)
- [fiscal/urls.py:1-13](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/urls.py#L1-L13)
- [basedata/urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)
- [stock/urls.py:1-28](file://BusinessCompetitionManagerWeb/apps/competition/stock/urls.py#L1-L28)
- [middleware.py:1-200](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L1-L200)
- [routing.py:1-67](file://BusinessCompetitionManagerWeb/apps/competition/routing.py#L1-L67)

### 4. WebSocket 协议约定（/ws/notifications）

- **连接建立**：使用 `ws(s)://{host}/ws/notifications?token=<access>`，服务端对 access token 做 JWT + tokenVersion 校验；未通过则关闭（code 4401）。
- **分组订阅**：
  - 连接成功后自动加入 `user_<id>` 个人组与 `global` 全局组。
  - 客户端发消息 `{type:"subscribe", competitionId:<cid>}` 加入 `comp_<cid>`；`scope="global"` 或直接省略 competitionId 表示订阅全局。
  - 解绑：`{type:"unsubscribe", competitionId:<cid>}`。
- **心跳与重放**：
  - `{type:"ping"}` → `{type:"pong"}`。
  - `{type:"replay", lastSeq,< competitionId>}` 可拉取近期事件，响应带 `hasMore` 标志。
- **推送事件类型**：
  - `resource:subscribed` / `resource:unsubscribed`：订阅结果。
  - `resource:denied`：无读取权限时返回。
  - `resource:replay`：回放事件，带 `events[]`、`hasMore`、`scope`、`competitionId`。
  - `resource:changed`：资源变更推送，含 `seq`、`resource`、`action`、`competitionId`、`payload`、`ts`。
  - 用户通知：`messages.services._push` 使用同 type 的 JSON 原样转发。
- **断线处理**：断开时会退出所属分组、写网络日志（method=WS）、取消续期任务；长连接超过 channel layer 分组过期时间后会静默收不到推送，服务端定期（≤ 分组过期时长的一半，上限 6h）重新 `group_add` 续期。

```bash
# 使用 wscat 示例（非 curl）
wscat -c "wss://yourhost/ws/notifications?token=<access>"
{"type":"subscribe","competitionId":1}
{"type":"ping"}
```

**本节来源**
- [consumers.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L1-L200)

### 5. 统一错误码与 ApiError 规范、速率限制头、trace id

- **统一错误响应体**：所有 API 错误响应统一为
  - `code`：HTTP 状态码（int）
  - `message`：中文可读消息（面向最终用户）
  - `details`：原始细节（对象、字符串或空串）
- **常见状态码语义**

| code | HTTP | 含义 |
| --- | --- | --- |
| 400 | 400 | 请求参数有误 |
| 401 | 401 | 请先登录 / 登录已过期 |
| 403 | 403 | 没有权限执行此操作 |
| 404 | 404 | 请求的内容不存在 |
| 405 | 405 | 不支持的请求方法 |
| 409 | 409 | 操作冲突，请刷新后重试 |
| 413 | 413 | 上传内容过大 |
| 415 | 415 | 不支持的内容类型 |
| 429 | 429 | 请求过于频繁，请稍后再试 |
| 423 | 423 | 规则冻结中，写入已暂停 |
| 500 | 500 | 服务器内部错误，请稍后重试 |
| 503 | 503 | 服务器繁忙，请稍后重试（伴 `Retry-After`） |
| 410 | 410 | 比赛已归档，只保留转储备份 |

- **速率限制头**：登录失败锁定与数据库背压场景会返回 `Retry-After`（秒）。
- **trace id 传播**：`NetworkLogMiddleware` 优先读取请求头 `X-Trace-Id`（正则 `^[A-Za-z0-9._:-]{1,64}$` 校验），不合法则自动生成 UUID hex；并通过 context 暴露给日志与广播链路。

```bash
curl -i -X GET "https://yourhost/api/health" \
  -H 'X-Trace-Id: abc-def-001'
```

**本节来源**
- [errors.py:1-84](file://BusinessCompetitionManagerWeb/apps/common/errors.py#L1-L84)
- [middleware.py:1-200](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L1-L200)
- [throttle.py:1-84](file://BusinessCompetitionManagerWeb/apps/global_/accounts/throttle.py#L1-L84)

### 6. 通用查询参数与版本兼容注意事项

- **分页**：`page`（int，>=1）、`pageSize`（int，1~100）；列表响应带 `items`、`total`、`page`、`pageSize`。
- **排序**：默认按创建时间降序（部分列表明确 `order_by('-date_joined','-id')`）；如需自定义请在具体模块内扩展。
- **过滤**：搜索关键字通常使用 `q` 参数进行模糊匹配（用户名/显示名/邮箱等）；邮件唯一性忽略大小写。
- **布尔清洗**：布尔字段非法时将返回 400；空字符串被视为 None。
- **版本兼容**：
  - 服务端可通过 `/api/auth/version` 返回 `APP_VERSION`，前端轮询比对，不一致时可硬封锁。
  - JWT payload 携带 `tv`（`tokenVersion`）；改密或停用后旧 refresh 无法再换取新 access。
  - 某些路径（如 `basedata/<str:table>`）是向后兼容的只读接口，供工具箱与历史合同下拉继续使用。

```bash
curl -X GET "https://yourhost/api/auth/version"
```

**本节来源**
- [useradmin/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L1-L200)
- [accounts/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L1-L200)
- [basedata/urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)

## 依赖分析
路由层级与模型库路由形成双层依赖：根路由负责 URL 前缀分发；`CompetitionDatabaseRouter` 基于 app_label 与比赛上下文决定读写哪个数据库。

```mermaid
graph LR
    R["urls.py 根路由"] --> A["accounts.urls"]
    R --> B["useradmin.urls"]
    R --> C["companies.urls"]
    R --> D["contracts.urls"]
    R --> E["stock.urls"]

    F["CompetitionDatabaseRouter"] --> G["default 库（全局域应用）"]
    F --> H["comp_{cid} 库（比赛域应用）"]
```

**图表来源**
- [urls.py:1-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L1-L72)
- [routing.py:1-67](file://BusinessCompetitionManagerWeb/apps/competition/routing.py#L1-L67)

**本节来源**
- [routing.py:1-67](file://BusinessCompetitionManagerWeb/apps/competition/routing.py#L1-L67)
- [urls.py:1-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L1-L72)

## 性能注意事项
- 数据库背压：每 worker 有最大并发请求限制，超时返回 503 + `Retry-After`，避免打爆 PostgreSQL 连接数。
- WebSocket 分组续期：为避免 channel layer 分组过期，消费端定时 `group_add` 自身所在分组，周期不超过分组过期时长的一半。
- 限流统计：`system/rate-limit` 提供当前配置与活跃锁/记录数，支持整体重置与清空记录。

[无需源码引用，本节为通用指导]

## 故障排查指南
- **401 / AuthenticationFailed**：确认 `Authorization: Bearer <access>` 是否有效；若改密后仍使用旧 refresh，将被 `tokenVersion` 检查拒绝。
- **429 Too Many Requests**：登录失败过多导致锁定，查看响应头 `Retry-Admin`（秒）；可通过 `/api/system/rate-limit/reset` 恢复默认配置，或删除限流记录。
- **503 Server Busy**：数据库背压触发；适当降低并发或调大 `DB_MAX_CONCURRENT_REQUESTS_PER_WORKER`。
- **WebSocket 收不到推送**：检查是否在订阅后保持长连；超过通道层分组过期时间的长连接需在服务端周期性续期。
- **比赛 410 / 404**：比赛不存在、已归档或 {cid} 无效（非纯数字/过长）。

**本节来源**
- [errors.py:1-84](file://BusinessCompetitionManagerWeb/apps/common/errors.py#L1-L84)
- [middleware.py:1-200](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L1-L200)
- [sysconfig/views.py:1-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L1-L85)
- [consumers.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L1-L200)

## 结论
本项目的 API 采用清晰的前缀分层与统一错误体设计，认证/鉴权、限流、trace id 传播、多库路由等横切能力集中在中间件与通用模块中。对接方应始终遵循 `{code,message,details}` 规范，正确传递 trace id，关注版本号差异，并针对分页、排序与过滤参数做好兼容性处理。