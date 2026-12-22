# API 客户端封装与错误契约

<cite>
**本文引用的文件**
- [client.ts](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts)
- [index.ts](file://BusinessCompetitionManagerWebFrontend/src/api/index.ts)
- [types.ts](file://BusinessCompetitionManagerWebFrontend/src/api/types.ts)
- [main.ts](file://BusinessCompetitionManagerWebFrontend/src/main.ts)
- [auth.ts](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts)
- [dashboardApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/dashboardApi.ts)
- [mapApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts)
- [dataModelApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/dataModelApi.ts)
- [settingsApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/settingsApi.ts)
- [filesApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/filesApi.ts)
- [userAdminApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/userAdminApi.ts)
- [useCatalog.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts)
- [useNotifications.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts)
- [useAuthedImage.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useAuthedImage.ts)
- [ContractsView.vue](file://BusinessCompetitionManagerWebFrontend/src/views/ContractsView.vue)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能与并发特性](#性能与并发特性)
8. [常见问题排查](#常见问题排查)
9. [结论](#结论)

## 引言

本文面向前端调用方与维护者，说明业务竞争管理平台前端中 REST HTTP 客户端的职责、错误契约、认证流程与会话生命周期。该客户端位于 `src/api` 目录，以单例形式的类与方法承担统一请求构造、token 注入、刷新重试、设备上下文上报和中文错误提示等职责；业务 API 方法按模块拆分后从 `src/api/index.ts` 汇总导出。与之协作的是同层 composable：`useCatalog` 提供产业/字段/合同类型目录的本地缓存与失败重试，`useNotifications` 负责 WebSocket 实时通知与资源变更重放，`useAuthedImage` 负责受保护图片文件的 Bearer 拉取与竞态安全。

设计目标是让界面侧只关心"调用哪个接口、传什么参数"，而把权限、网络边界情况、token 生命周期和错误显示交给客户端统一管理。这样既能减少重复逻辑，也能避免多个页面因为各自实现 token 过期判断而出现行为不一致。

## 项目结构

`src/api` 采用"基础设施 + 业务域"分层组织：

- `client.ts`：HTTP 基础能力、错误类型、请求头、查询参数处理、trace id、token 检测、刷新去重、未授权钩子。
- `types.ts`：后端数据结构 TypeScript 声明。
- `index.ts`：登录、注册、用户信息等全局公共 API，也是所有领域 API 的统一入口。
- `dashboardApi.ts`、`mapApi.ts`、`dataModelApi.ts`、`settingsApi.ts`、`filesApi.ts`、`userAdminApi.ts`：按业务域切分的具体 API。
- 同级 `src/composables`：`useCatalog.ts`（目录缓存）、`useNotifications.ts`（WS 通知与重放）、`useAuthedImage.ts`（受保护文件预览）。

```mermaid
graph TB
    subgraph "API 基础层"
        Client["client.ts<br/>http / request / ApiError"]
        Types["types.ts<br/>DTO 类型声明"]
    end

    subgraph "业务 API 层"
        Index["index.ts<br/>账号/仪表盘/更新日志/消息/配额等"]
        Dashboard["dashboardApi.ts"]
        Map["mapApi.ts"]
        DataModel["dataModelApi.ts"]
        Settings["settingsApi.ts"]
        Files["filesApi.ts"]
        UserAdmin["userAdminApi.ts"]
    end

    subgraph "应用上下文与组合式函数"
        Main["main.ts<br/>未授权处理器"]
        Auth["stores/auth.ts<br/>会话恢复与去重"]
        Catalog["composables/useCatalog.ts<br/>目录缓存 + 失败重试"]
        Notify["composables/useNotifications.ts<br/>WS 重放 + 心跳"]
        Img["composables/useAuthedImage.ts<br/>Bearer 图片预览"]
        ContractView["views/ContractsView.vue<br/>resource:changed 整页重拉"]
    end

    Main --> Client
    Auth --> Client
    Index --> Client
    Dashboard --> Client
    Map --> Client
    DataModel --> Client
    Settings --> Client
    Files --> Client
    UserAdmin --> Client
    Catalog --> Index
    Catalog --> Notify
    Notify --> Client
    Img --> Client
    ContractView --> Index
    Index --> Types
    Dashboard --> Types
    Map --> Types
    DataModel --> Types
    Settings --> Types
    Files --> Types
    UserAdmin --> Types
```

图表来源
- [client.ts:1-200](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L1-L200)
- [index.ts:1-30](file://BusinessCompetitionManagerWebFrontend/src/api/index.ts#L1-L30)
- [types.ts:1-30](file://BusinessCompetitionManagerWebFrontend/src/api/types.ts#L1-L30)
- [main.ts:1-63](file://BusinessCompetitionManagerWebFrontend/src/main.ts#L1-L63)
- [auth.ts:1-40](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts#L1-L40)
- [useCatalog.ts:1-20](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts#L1-L20)
- [useNotifications.ts:1-30](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L1-L30)
- [useAuthedImage.ts:1-10](file://BusinessCompetitionManagerWebFrontend/src/composables/useAuthedImage.ts#L1-L10)

本节无直接源码引用。

## 核心组件

### ApiError 错误对象

`ApiError` 继承标准 `Error`，并对外暴露四个字段：

| 字段 | 含义 | 取值来源 |
|---|---|---|
| `message` | 最终展示给用户或上层捕获的中文描述 | 优先使用后端 `ApiErrorBody.message`；若无有效 message，则回退到基于 HTTP 状态码的中文提示；若响应体为短中文文本则直接使用 |
| `code` | 业务错误码 | 来自 `ApiErrorBody.code`；若不存在则回退到 HTTP `status` |
| `status` | HTTP 状态码 | 始终取自原始响应 |
| `details` | 后端附加上下文 | 来自 `ApiErrorBody.details`；若不存在则返回原始响应体，方便开发者检查原始内容 |

这种设计的价值是：上层只需判断 `error instanceof ApiError`，再分别读取 `status`、`code`、`message`；开发调试时可借助 `details` 查看原始 JSON、HTML 错误页或服务器返回的非结构化信息。

### toApiError 错误格式化

`toApiError(res, body)` 负责把浏览器原始 `Response` 转换为对用户友好的 `ApiError`：

1. 先按 `res.status` 查中文状态文案表，例如 400、401、403、404、405、408、409、413、422、429 以及常见 5xx。
2. 如果响应体是对象且具备 `ApiErrorBody` 结构，则优先使用其后端中文 `message`、`code`、`details`。
3. 如果响应体是非空字符串，并且长度不超过 200、包含中文字符，则认为这是可直接展示的中文提示信息，直接作为 `message`。
4. 其余情况下，一律退回"请求失败（HTTP 状态码）"这类通用文案。

这个机制对跨域代理错误页、HTML 中间页、服务端 HTML 报错页很有帮助，避免把这些技术性内容原样抛给业务调用方。

### 默认请求头约定

`requestOnce` 在每次请求前构造以下请求头：

| 请求头 | 值来源 | 说明 |
|---|---|---|
| `Accept` | `'application/json'` | 告诉后端期望 JSON 响应 |
| `X-Device-Screen` | `window.screen.width` × `window.screen.height` | 用于区分桌面与移动端行为；SSR 环境下为空串 |
| `X-Trace-Id` | `makeTraceId()` | 每个请求唯一的端到端标识 |
| `Authorization` | 仅当 `skipAuth` 为假且存在访问令牌时携带 `Bearer <token>` | 公开接口或显式跳过鉴权时不带 |
| `Content-Type` | 非 `FormData` 的请求体默认设为 `application/json` | `FormData` 由浏览器自动设置 multipart boundary |
| `X-Competition-Id` | 优先 `RequestOptions.competitionId`，否则取全局选中比赛 | 传入 `null` 或删除存储中的全局 ID 时不携带 |

`query` 参数会经过 `buildQuery`：只有非 `undefined`、非 `null`、非空字符串的值才会进入 URL，从而天然支持可选分页、搜索等参数场景。

### Trace ID 生成

`makeTraceId()` 遵循"现代环境优先、降级兜底"的策略：

1. 浏览器或 Node 提供了 `crypto.randomUUID()` 时使用它。
2. 否则拼接 `trace-时间戳-随机十六进制后缀`。

这个字段会被加入 `X-Trace-Id` 请求头，便于运维通过网关与后端日志链路追踪同一用户的一次操作。若 trace id 没有出现在日志中，应首先确认请求是否真的走通了 `requestOnce`，其次检查 `crypto` 可用性和代理层是否透传了自定义请求头。

### 401 自动刷新与原地重试

401 分支是当前客户端最关键的自动化流程：

```mermaid
flowchart TD
    Start(["收到 HTTP 响应"]) --> StatusCheck{"状态码是否为 401?"}
    StatusCheck -->|否| Normal["解析响应体并按 ok 分支处理"]
    StatusCheck -->|是| OptionalCheck{"同时满足 optionalAuth / 非 skipAuth / 未重试?"}
    OptionalCheck -->|是| AnonymousRetry["用 skipAuth=true 匿名重试一次"]
    OptionalCheck -->|否| SessionCheck{"当前是否持有 access 或 refresh 令牌?"}
    SessionCheck -->|否| ThrowUnknown["抛出已格式化的 ApiError"]
    SessionCheck -->|是| RefreshCall["进入 refreshAccessToken()"]
    RefreshCall --> RefreshOk{"成功获取新 access?"}
    RetryBranch["刷新成功<br/>带上原请求参数再次调用"]
    RetryBranch --> Success["返回二次请求结果"]
    RefreshOk -->|否| NotifyOne["标记 unauthorizedNotified<br/>清空令牌<br/>触发一次未授权处理器"]
    NotifyOne --> ThrowExpired["抛出 401 ApiError"]
    AnonymousRetry --> ReturnAnonymous["返回匿名请求结果"]
```

关键规则如下：

- `refreshAccessToken()` 内部维护 `refreshPromise`，并发请求共享同一次刷新 Promise，避免多次并发刷新令牌；Promise 完成后在 `finally` 中置回 `null`，允许可见的下一次刷新再次建立。
- 刷新成功后会调用 `setTokens(data.access, data.refresh)` 写回本地存储，并在写入后允许下一次会话重新弹出未授权提示。
- 刷新后会对原请求调用 `requestOnce` 重试一次；若仍然 401，才认为会话真正失效。
- `optionalAuth` 用于"有 token 就附带、token 失效也继续"的公开接口，降级为匿名请求一次，不抛错、不落库登出。
- `skipRefresh` 关闭自动刷新，适合明确不希望被静默重试的场景。
- `skipAuth` 表示调用方自行决定是否带 token，适用于登录、注册、刷新、版本接口等。
- 从未登录页面收到 401 时不会误报"登录已过期"，而是正常抛出格式化错误交给路由守卫处理。

### Token 过期检测与 WS 握手前置

`accessTokenExp(token)` 解码 JWT payload 第二段 base64，读取 `exp` 秒级时间戳。若 token 不可解析，则按"不透明 token 视为未过期"处理，避免因格式未知导致误判。

`tokenExpired(token, skewSeconds = 0)` 将当前时间与 `exp` 比较，并额外加上 `skewSeconds` 秒偏移。这一偏移是为了避免"刚好在握手、数据拉取、提交之间过期"的临界竞争。

`ensureFreshAccessToken(opts)` 是 WebSocket 握手前的准备函数：

- 若有未过期令牌且未强制刷新，直接返回现有令牌。
- `skewSeconds` 默认 30 秒，使即将过期的令牌也被视作需要刷新。
- 没有刷新令牌时，已过期令牌返回空串，调用方据此停止重连。
- 刷新失败但令牌尚未过期，仍返回旧令牌；只有真正过期才返回空串。

### 未授权钩子与一次性提示

`setUnauthorizedHandler(handler)` 把未授权回调交由外部应用注册，避免客户端模块与应用主入口相互循环依赖。`main.ts` 在应用启动阶段注册处理器：

1. 清除当前 Pinia 认证会话。
2. 若此前已处于激活会话、且不是冷启动引导期，弹出一次中文警告。
3. 导航至登录页，并把跳转前的路径作为 `redirect` 查询参数保留。
4. 当前已经在登录页时不再跳转。

`unauthorizedNotified` 保证同一次会话内不会因为多个并发请求的 401 而反复弹窗或重复跳转。

### useCatalog 失败重试与目录缓存

`useCatalog(cidSource)` 为同一比赛创建一份"产业 / 字段 / 合同类型"目录，并用 `cid` 作为 `Map` 键缓存；多页面共用同一组 `Ref`，避免重复拉取。它对外暴露 `industries`、`fields`、`contractTypes`、`loading`、`ready`、`load`、`reload` 以及一系列 label 映射与选项推导辅助函数。

其健壮性体现在"失败不清空旧值"策略：

```mermaid
flowchart TD
    Load(["load() 被调用"]) --> CheckCid{"cid 为空?"}
    CheckCid -->|是| EndEmpty["直接返回"]
    CheckCid -->|否| PendingCheck{"pending 是否已有请求?"}
    PendingCheck -->|是| ReturnPending["复用同一个 pending 任务"]
    PendingCheck -->|否| SetLoading["loading = true"]
    SetLoading --> Parallel["Promise.all 并行拉取<br/>getIndustries / getIndustryFields / getContractTypes"]
    Parallel --> OkAssign["赋值 industries/fields/contractTypes<br/>ok = true<br/>ready = true"]
    Parallel --> ErrSet["catch 中只置 ok = false<br/>不清空旧数据"]
    OkAssign --> DoneLoad["loading = false<br/>pending = null"]
    ErrSet --> DoneLoad
    Parallel --> Subscribe["useResourceRefresh(['packages','basedata'])<br/>资源变更触发 reload"]
    Subscribe --> WatchCid["watch cid 变化时 entry().load()"]
    WatchCid --> RecheckOk{"current.ok 为假?"}
    RecheckOk -->|是| ForceReload["立即 re-load"]
    RecheckOk -->|否| UseCache["直接使用缓存 ref"]
    ForceReload --> UseCache
```

图表来源
- [useCatalog.ts:40-135](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts#L40-L135)

要点：

- `load()` 用局部 `pending` 变量防抖，确保同一场比赛只发起一组三并发请求。
- 异常分支中 `ok` 被置为 `false`，但旧的 `industries`/`fields`/`contractTypes` 保持原值，因此界面至少能显示上次成功的数据。
- 首次挂载时若 `current.ok === false` 会立刻补拉；随后 `watch(cid)` 在切换比赛时重新 load；`useResourceRefresh(['packages', 'basedata'])` 在包导入或基础数据变更后重新加载目录。
- label 映射均做空值回退：未知 key 直接返回 key 自身，绝不输出空白。

### useNotifications 心跳续拉作用域修正

`useNotifications` 管理 `/ws/notifications` 连接、订阅、逐条回执、`resource:changed` 事件分发与断线重放。其中"重放游标"的实现经历了关键修正：

- `scopeOf(ev)` 以 `ev.competitionId` 为 scope，无比赛上下文时归入 `GLOBAL_SCOPE = 'global'`。
- `seqKey(scope)` 形如 `gipfel:resource-seq:{userKey}:{scope}`，以"用户桶 + 作用域"为单位持久化 `lastSeq`。
- `queueResourceEvents` 按 `scopeOf(ev)` 推进游标，只在严格更大时才覆盖 `loadSeq(scope)`，因此回退序列不会降低已消费进度。
- `sendSubscribe` / `sendSubscribeGlobal` 在发完 subscribe 后立即带 `lastSeq` 发送 replay 请求。
- `requestReplay` 会把本次调用者所在的 scope 写入 `lastReplayScope`；后续"续拉"（hasMore 分页续拉）按它选择竞争编号还是全局 scope，避免因为某次响应缺少 `competitionId` 而误拿全局游标覆盖业务范围游标。
- 模块维护一个 `replayPages` 计数器与 `MAX_REPLAY_PAGES = 20` 上限，防止服务端异常时无限翻页。
- `pingTimer` 半开连接心跳与 `REPLAY_INTERVAL_MS = 60_000` 定时 seq 重放，覆盖推送队列溢出与瞬时发送失败。

```mermaid
sequenceDiagram
    participant Client as "WebSocket 客户端"
    participant Server as "/ws/notifications"
    participant Storage as "localStorage (lastSeq)"
    participant Handler as "resourceHandlers"

    Client->>Server: "subscribe({ competitionId })"
    Client->>Server: "replay({ competitionId, lastSeq })"
    Server-->>Client: "{ type: 'resource:subscribed', seq }"
    Storage->>Storage: "saveSeq(cid, max(seq, loadSeq))"
    Client->>Server: "resource:changed([events])"
    Client->>Client: "queueResourceEvents → batch flush"
    Handler->>Client: "批量事件回调"
    Client->>Storage: "flush 后再 saveSeq（崩溃不回退）"
    Note over Server,Client: "60s 周期 + ping/pong 探活，断线后按 lastReplayScope 续拉"
```

图表来源
- [useNotifications.ts:80-135](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L80-L135)
- [useNotifications.ts:260-330](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L260-L330)

### useAuthedImage 竞态修复

`useAuthedImage(source)` 专为 `/api/files/view/...` 这类受保护图片设计：`<img>` 无法携带 Authorization 头，因此改用 `fetch` + Bearer 拉取并转成 `object URL`。

```mermaid
flowchart TD
    WatchSource(["source 变化"]) --> HasUrl{"url 非空?"}
    HasUrl -->|否| EpochInc["epoch += 1<br/>release() 并清空 src"]
    HasUrl -->|是| Fetch["fetch(url, Bearer header)"]
    Fetch --> Is401{"res.status === 401<br/>且未重试过?"}
    Is401 -->|是| EnsureToken["await ensureFreshAccessToken()<br/>current !== epoch ? 丢弃"]
    Is401 -->|否| ResOk{"res.ok 且 current === epoch?"}
    EnsureToken --> RetryFetch["load(url, retried=true)"]
    ResOk -->|否| Discard["丢弃旧响应"]
    ResOk -->|是| CreateBlob["URL.createObjectURL(blob)"]
    CreateBlob --> DupCheck{"current !== epoch?"}
    DupCheck -->|是| Revoke["revvokeObjectURL 并丢弃"]
    DupCheck -->|否| Assign["objectUrl = nextUrl<br/>src = objectUrl"]
    Revoke --> Unmount["onBeforeUnmount epoch++ 并 release"]
    Discard --> Unmount
    Assign --> Unmount
    WatchSource --> Unmount
```

关键防护：

- 每次 `fetch` 前先执行 `const current = ++epoch; release(); src.value = ''`，任何比 `current` 新的异步响应到来时都不再覆盖 UI。
- `onBeforeUnmount` 与 source 变为空时都执行 `epoch += 1` 与 `release()`，避免卸载后异步写入导致内存泄漏。
- 401 时调用 `ensureFreshAccessToken()` 刷新令牌并重试一次，但仍用 `current !== epoch` 二次确认响应归属。
- `blob` 转换后再次检查 epoch，防止"快速切换封面图"时上一个 blob 泄漏。

### ContractsView 改为 resource:changed 整页重拉

`ContractsView.vue` 已从过去的增量同步（依赖 `syncContracts` 之类的全局增量合并）迁移为在 `resource:changed` 时触发整页重拉。其 `REFRESH_RESOURCES` 列表中包含 `contracts`，当后端发出 `resource:changed` 时直接整体替换 `contracts` 数据并重置分页状态，语义简单、不会出现增量合并遗漏。

```mermaid
flowchart LR
    ResourceChange["后端 resource:changed('contracts')"] --> Scope["useResourceRefresh(REFRESH_RESOURCES, callback)"]
    Scope --> Refresh["callback()：整体替换 contracts 列表<br/>重置 loading / loaded / page / keyword 等"]
    Refresh --> Render["Vue 响应式更新渲染整张表格"]
```

图表来源
- [ContractsView.vue:15-16](file://BusinessCompetitionManagerWebFrontend/src/views/ContractsView.vue#L15-L16)
- [ContractsView.vue:118-155](file://BusinessCompetitionManagerWebFrontend/src/views/ContractsView.vue#L118-L155)

这说明 `api/index.ts` 中与"增量同步 / 全局同步标志"相关的那一部分历史导出已经不再被视图依赖，业务侧现在完全由 `useNotifications` 的 `useResourceRefresh` + 整页替换驱动列表更新。

## 架构总览

下图展示了一次典型受保护请求的完整调用链，以及错误、重放与目录缓存三条横向支撑通路。

```mermaid
sequenceDiagram
    participant UI as "业务视图"
    participant DomainApi as "domainApi 封装"
    participant Http as "client.http"
    participant Client as "client.requestOnce"
    participant Server as "/api 资源接口"
    participant AuthServer as "/api/auth/refresh"
    participant Hook as "未授权处理器"
    participant Store as "stores/auth"
    participant WS as "useNotifications"
    participant Catalog as "useCatalog"

    UI->>DomainApi: "调用 domainApi 方法"
    DomainApi->>Http: "GET/PATCH/POST ..."
    Http->>Client: "request(path, options)"
    Client->>Client: "构建默认请求头<br/>插入 Authorization / X-Device-Screen / X-Trace-Id / X-Competition-Id"
    Client->>Server: "发起真实 HTTP 请求"
    alt "401 且可刷新"
        Server-->>Client: "401 响应"
        Client->>Client: "判断 optionalAuth / skipRefresh / hadSession"
        Client->>AuthServer: "POST /api/auth/refresh"
        AuthServer-->>Client: "{ access, refresh }"
        Client->>Client: "setTokens 写回本地"
        Client->>Server: "携带新 access 重试原请求"
        Server-->>Client: "成功响应"
        Client-->>UI: "解析并返回业务数据"
    else "401 且会话真正失效"
        Server-->>Client: "401 响应"
        Client->>Hook: "执行 setUnauthorizedHandler"
        Hook->>Store: "清空 session 并跳转到登录页"
        Client-->>UI: "抛出 ApiError(401)"
    end
    Note over WS,Catalog: "Ws resource:changed 与 packages/basedata 变更<br/>由 useResourceRefresh / useCatalog 触发重拉或重载目录"
```

图表来源
- [client.ts:100-200](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L100-L200)
- [client.ts:201-301](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L201-L301)
- [main.ts:34-49](file://BusinessCompetitionManagerWebFrontend/src/main.ts#L34-L49)
- [auth.ts:1-153](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts#L1-L153)
- [useCatalog.ts:100-135](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts#L100-L135)
- [useNotifications.ts:260-330](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L260-L330)

## 详细组件分析

### ApiError 与错误契约

```mermaid
classDiagram
    class Error {
        +name string
        +message string
    }

    class ApiError {
        +code number
        +status number
        +details unknown
        +constructor(message, code, status, details)
    }

    class ApiErrorBody {
        +code number
        +message string
        +details unknown
    }

    class Response {
        +status number
        +ok boolean
        +text()
        +json()
    }

    Error <|-- ApiError : "继承"
    ApiError ..> ApiErrorBody : "优先填充 message/code/details"
    ApiError ..> Response : "从 status 提取默认中文提示"
```

图表来源
- [client.ts:1-45](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L1-L45)
- [types.ts:12-17](file://BusinessCompetitionManagerWebFrontend/src/api/types.ts#L12-L17)

`ApiErrorBody` 定义在后端契约对应的类型文件中：`code` 是业务错误码，`message` 是前端可读的中文说明，`details` 可用于诊断问题。前端 `toApiError` 保证了即使后端只返回部分字段或缺失 `message`，也不会把后端内部细节泄露给用户。

`details` 同时是**结构化业务载荷的通道**（2026-12-22 起）：后端在合同检查未通过时返回 `details.kind='contractCheck'`（含 `checkpointLabel` 与插件原文 `problems` 列表）。`utils/errors.ts` 的 `contractCheckFailure(err)` 按 `kind` 判别并提取该载荷，`ContractDetailView.runAction` 命中后弹出完整问题清单对话框，未命中则维持 `errorMessage()` 的单行 toast，两类提示互不影响。

本节源码依据
- [types.ts:12-17](file://BusinessCompetitionManagerWebFrontend/src/api/types.ts#L12-L17)
- [client.ts:100-145](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L100-L145)

### 请求构造与自动过滤

`buildQuery` 的行为可以理解为"安全参数清理器"：

```mermaid
flowchart TD
    QStart(["进入 buildQuery"]) --> HasQuery{"query 是否为空?"}
    HasQuery -->|是| Empty["返回空字符串"]
    HasQuery -->|否| Iterate["遍历键值对"]
    Iterate --> FilterCheck{"值是否为 undefined/null/''?"}
    FilterCheck -->|是| Skip["跳过该参数"]
    FilterCheck -->|否| Append["URLSearchParams.append"]
    Skip --> Iterate
    Append --> Done["toString 拼接 ? 前缀"]
    Empty --> End(["结束"])
    Done --> End
```

图表来源
- [client.ts:80-95](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L80-L95)

这一逻辑特别适合列表分页、搜索关键字和可选项。调用方只需传 `{ q, page, pageSize }`，不需要手动判断空值。

### 401 刷新与可选鉴权流程图

```mermaid
flowchart TD
    Req(["业务请求进入 requestOnce"]) --> Header["组装默认请求头"]
    Header --> Fetch["发起 fetch"]
    Fetch --> Check401{"status === 401?"}
    Check401 -->|否| Parse["按 res.ok 分支处理"]
    Check401 -->|是| OptCheck{"has optionalAuth && !skipAuth && !retried"}
    OptCheck -->|是| Fallback["用 skipAuth=true 重试一次"]
    OptCheck -->|否| SessionCheck{"hadSession 为真?"}
    SessionCheck -->|否| Raise["抛出 ApiError"]
    SessionCheck -->|是| DoRefresh["await refreshAccessToken"]
    DoRefresh --> FreshOk{"刷新成功?"}
    FreshOk -->|是| Replay["使用原 options 重放请求"]
    FreshOk -->|否| OneNotify["unauthorizedNotified 置位"]
    OneNotify --> Clear["clearTokens"]
    Clear --> CallHook["调用 setUnauthorizedHandler"]
    CallHook --> Raise
    Replay --> FinalRaise{"二次仍为 401?"}
    FinalRaise -->|否| ReturnOk["返回业务结果"]
    FinalRaise -->|是| OneNotify
    Fallback --> ReturnOk
    Parse --> ReturnOk
```

图表来源
- [client.ts:145-200](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L145-L200)
- [client.ts:201-290](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L201-L290)

### 各模块 API 封装

#### 账号与用户信息

`index.ts` 导出的账号相关接口包括登录、注册、刷新、获取当前用户、修改个人资料、改密、更新日志查询等。登录、注册、刷新和版本号接口统一开启 `skipAuth` 与 `skipRefresh`，因为此时会话本身尚未建立，不应被刷新流程干扰。

`stores/auth.ts` 把 `login`、`register`、`fetchMe` 包装进 Pinia store，并通过 `applySession` 同时更新 `accessToken`、`refreshToken`、`user`，然后持久化到 `localStorage`。

#### 仪表盘

`dashboardApi.ts` 封装仪表盘布局接口。`DashboardLayout` 描述了通用区与产业分区的数据驱动布局方式，包括数字指标、仪表、表格和文本组件及其绑定目标。这属于只读配置型数据，主要通过 `http.get` 获取。

#### 地图与基础数据

`mapApi.ts` 使用泛型工厂 `tableApi` 生成统一的单表 CRUD 方法，对应四类地图基础数据表。它还提供 QGIS 导入、地图背景上传、变换和层几何按需加载接口。上传时通过 `FormData` 传递二进制文件，客户端会自动省略 `Content-Type`，由浏览器生成正确 boundary。

`filesApi.ts` 管理通用文件上传、站内信图片、地图背景 URL、transform 保存及删除。它同样使用 `request` 配合 `method: 'PUT'` 等方式表达超出常规 `get/post/patch/delete` 的 HTTP 语义。

#### 数据建模

`dataModelApi.ts` 定义动态建模领域的类型与字段规范，包括类型、字段、关系、记录、分页结构、导入报告和配置格式常量。类型体系较完整，便于表单校验与编辑器渲染。

#### 系统设置

`settingsApi.ts` 集中限流策略与网络日志开关的设置接口。它同时使用 `http.get` 和原始 `request`，表明 `http` 对象适合简单方法，复杂 PUT/PATCH body 可直接下沉到 `request`。

#### 用户管理

`userAdminApi.ts` 提供管理员视角的账号增删改查、密码重置和分页查询。密码重置会使已签发 JWT 全部失效，因此调用方应在成功后刷新会话。

各模块 API 的汇总方式保持一致：模块内导入 `http` 或 `request`，定义响应 DTO，再导出具名函数；`index.ts` 从 `./client` 取得能力，再从自身聚合导出供上层业务组件或 Pinia store 使用。

本节源码依据
- [index.ts:1-120](file://BusinessCompetitionManagerWebFrontend/src/api/index.ts#L1-L120)
- [dashboardApi.ts:1-33](file://BusinessCompetitionManagerWebFrontend/src/api/dashboardApi.ts#L1-L33)
- [mapApi.ts:1-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L1-L152)
- [dataModelApi.ts:1-60](file://BusinessCompetitionManagerWebFrontend/src/api/dataModelApi.ts#L1-L60)
- [settingsApi.ts:1-101](file://BusinessCompetitionManagerWebFrontend/src/api/settingsApi.ts#L1-L101)
- [filesApi.ts:1-94](file://BusinessCompetitionManagerWebFrontend/src/api/filesApi.ts#L1-L94)
- [userAdminApi.ts:1-103](file://BusinessCompetitionManagerWebFrontend/src/api/userAdminApi.ts#L1-L103)
- [auth.ts:1-153](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts#L1-L153)

## 依赖关系分析

```mermaid
graph LR
    Main["main.ts"] --> Client["client.ts"]
    Main --> AuthStore["stores/auth.ts"]
    AuthStore --> Client
    AuthStore --> Index["api/index.ts"]
    Index --> Client
    Index --> Types["api/types.ts"]
    Dashboard["api/dashboardApi.ts"] --> Client
    Map["api/mapApi.ts"] --> Client
    DataModel["api/dataModelApi.ts"] --> Client
    Settings["api/settingsApi.ts"] --> Client
    Files["api/filesApi.ts"] --> Client
    UserAdmin["api/userAdminApi.ts"] --> Client
    Catalog["composables/useCatalog.ts"] --> Index
    Catalog --> Notify["composables/useNotifications.ts"]
    Notify --> Client
    AuthedImage["composables/useAuthedImage.ts"] --> Client
    ContractView["views/ContractsView.vue"] --> Index
    ContractView --> Notify
```

图表来源
- [main.ts:1-63](file://BusinessCompetitionManagerWebFrontend/src/main.ts#L1-L63)
- [auth.ts:1-40](file://BusinessCompetitionManagerWebFrontend/src/stores/auth.ts#L1-L40)
- [index.ts:1-15](file://BusinessCompetitionManagerWebFrontend/src/api/index.ts#L1-L15)
- [client.ts:1-15](file://BusinessCompetitionManagerWebFrontend/src/api/client.ts#L1-L15)
- [useCatalog.ts:1-20](file://BusinessCompetitionManagerWebFrontend/src/composables/useCatalog.ts#L1-L20)
- [useNotifications.ts:1-20](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L1-L20)
- [useAuthedImage.ts:1-8](file://BusinessCompetitionManagerWebFrontend/src/composables/useAuthedImage.ts#L1-L8)
- [ContractsView.vue:1-16](file://BusinessCompetitionManagerWebFrontend/src/views/ContractsView.vue#L1-L16)

耦合特征如下：

- 业务 API 模块只依赖 `client.ts` 中的 `http` 与 `request`，不感知 401、trace id、竞赛 ID 和屏幕尺寸，保持高内聚。
- `main.ts` 通过 `setUnauthorizedHandler` 反向注入，形成单向"基础层不直接依赖上层应用，上层注册策略"的结构，避免模块循环。
- `stores/auth.ts` 同时消费 `client.ts` 提供的 token getter/setter、过期检测和 `index.ts` 的业务接口，起到"身份状态中心"的作用。
- 类型集中在 `types.ts`，各领域 API 可选择单独 import 或使用 `index.ts` 的全局类型集合。
- `useCatalog` 依赖 `useNotifications` 的资源变更广播来主动失效目录缓存，但不依赖具体的业务 API 刷新流程。
- `useAuthedImage` 仅在图片预览场景直接调用底层 `fetch` 并补充 `Authorization`，不通过 `client.request`，避免对普通资源产生额外的认证分支。
- `ContractsView` 现在完全通过 `useResourceRefresh` 接收 `resource:changed` 事件并整页替换数据，不再引入专门的增量同步导出。

## 性能与并发特性

| 关注点 | 实现方式 | 效果 |
|---|---|---|
| 并发刷新去重 | 用 `refreshPromise` 包裹刷新 Promise | 多接口同时 401 时只发一次刷新请求 |
| 会话补齐去重 | `auth.store` 中的 `sessionPromise` | 冷启动 `init()` 与路由守卫 `ensureSession()` 只拉一次 `/me` |
| 令牌预偏移 | `ensureFreshAccessToken` 默认 `skewSeconds = 30`，`tokenExpired` 可叠加 `skewSeconds` | 降低握手和数据同步时因临界过期造成的失败率 |
| 查询参数裁剪 | `buildQuery` 过滤空值 | 避免脏参数污染后端缓存与统计 |
| 二进制上传 | `FormData` 不走 JSON 序列化 | 减少内存占用和边界大小写问题 |
| 单次未授权提示 | `unauthorizedNotified` | 避免大量 401 造成多次重复提示 |
| 目录缓存并发 | `useCatalog.load()` 的 `pending` 变量 | 同一比赛多组件同时请求只跑一组三并发 |
| 目录失败回退 | `ok` 标志不清空旧值 | 失败时界面仍可展示上次成功的数据 |
| 重放分页上限 | `MAX_REPLAY_PAGES = 20` | 防服务端异常时无限续拉 |
| 图片预览竞态 | `epoch` 自增标记 | 快速切换封面图不会让旧响应覆盖新图 |
| 重放作用域隔离 | `lastReplayScope` + `scopeOf(ev)` | 续拉不意外覆盖 global 游标 |

建议在使用 `tokenExpired` 的敏感场景中适当传入正数 `skewSeconds`，尤其在 WebSocket 握手、定时推送、批量数据对齐等耗时动作前。刷新失败的分支要显式返回空串或向上抛错，否则调用方可能继续使用过期令牌继续工作。

## 常见问题排查

### 刷新后 access 仍为空

检查 `refreshAccessToken()` 分支是否因以下原因提前返回 `false`：

1. 本地没有刷新令牌。
2. `/api/auth/refresh` 返回非 2xx。
3. 响应体缺少 `access` 字段。
4. `res.json()` 抛出异常。

另外注意：若 `response.body` 解析异常或协议层错误，刷新过程会通过外层 `catch` 返回 `false`，此时不会覆盖原有 token，调用方应按"刷新失败"分支处理。

### 非 JSON 响应丢失详情

`parseBody` 对空响应返回 `null`，JSON 解析失败时返回原始字符串而非 throw。这意味着：

- 如果是 HTML 中间页或健康检查页，上层看到的 `details` 可能是整段 HTML。
- `toApiError` 只对长度不超过 200 且含中文的字符串做友好转换，超长或非中文字符串仍会使用基于 HTTP 状态的默认文案。
- 排查网关代理错误页、静态 SPA fallback 或后端模板错误时，应打印 `error.details`。

### 网络异常被忽略

`refreshAccessToken` 和 `requestOnce` 的错误分支目前主要控制"是否继续重试"和"是否视为会话失效"。调用层如果完全静吞 promise rejection，就会感觉错误"消失"了。推荐做法是：

- 对主动点击触发的写操作，包裹 try/catch 并转成用户可见提示。
- 对后台拉取数据的异步任务，结合应用全局异常处理机制输出中文提示。
- 对登录、刷新、退出等关键流程，把错误直接冒泡给上层 store。

### trace id 没有出现在后端日志

请逐项核对：

1. `makeTraceId()` 是否能拿到 `crypto.randomUUID()`；否则会落回 `trace-时间戳-随机串` 形式。
2. 请求是否经过 `requestOnce`；直接调用底层 `fetch` 不会携带自定义头。
3. 代理层、CDN、网关或负载均衡器是否过滤或丢弃了 `X-Trace-Id`、`X-Device-Screen`、`X-Competition-Id`。
4. 浏览器隐私模式或服务端 CORS 白名单是否拦截了自定义请求头。
5. 是否正确将 `${API_BASE}${path}` 传入，而不是在外部再拼接一次 baseURL。

### 401 不断弹窗

`unauthorizedNotified` 是每进程布尔标志，刷新后会通过 `setTokens` 重新置为可通知状态。如果出现"会话已销毁但仍弹出"的情况，通常是应用层在其他地方又调用了 `setTokens`，或者页面在刷新过程中保留了残留令牌导致 `hadSession` 为真。定位时应打印 `main.ts` 中未授权处理器里的 `wasBooting` 和 `hadSession`。

### `optionalAuth` 接口仍然抛错

`optionalAuth` 只有在同时满足以下条件时才触发匿名降级：

- `res.status === 401`
- `options.optionalAuth` 为真
- `!options.skipAuth`
- 本次尚未重试过

如果调用方显式加了 `skipAuth: true`，`optionalAuth` 不会生效；如果需要"公开但优先带 token"的语义，应避免传入 `skipAuth`，只传 `optionalAuth`。

### WS 握手拿到 1006

WebSocket 握手前若令牌过期且刷新失败，`ensureFreshAccessToken` 会返回空串。浏览器通常拿不到明确的 401，而是表现为连接失败。因此 WS 客户端必须根据返回值决定不重连，并向前置界面提示需要重新登录，而不能无限重试。

### useCatalog 目录一直显示加载中

排查顺序：

1. 检查 `cid` 是否正常计算——`useCatalog` 会以 `String(cidSource() || '')` 作为缓存键，空串会直接命中空条目并跳过请求。
2. 看控制台是否有 `getIndustries/getIndustryFields/getContractTypes` 三并发中的任意一失败；失败只置 `ok = false`，`loading` 会在 `finally` 中复位，所以界面上按钮可能看起来像"没反应"，实际是等待下一次 `packages`/`basedata` 变更或下次重新挂载时重试。
3. 切换一下比赛再切回来，`watch(cid)` 会触发 `entry().load()`。
4. 若确实想立刻重试，调用 `catalog.reload()`。

### 图片预览不更新或出现上一张图片残影

`useAuthedImage` 依靠 `epoch` 阻止旧响应覆盖新结果。如果发现图片长时间停留在上一张图：

1. 检查 `source` 是否真的变了——watch 只会对新引用触发。
2. 确认 `ensureFreshAccessToken()` 是否被 401 分支触发但未返回新的 token（返回空串时会按 `fetch` 的 401 分支再次 `load(url, true)` 尝试，但这次不再刷新）。
3. 若组件在刷新期间被销毁，`onBeforeUnmount` 会把 `epoch` 加一并释放 `object URL`，因此不应再通过外部赋值覆盖 `src`。

### 重放事件丢失或重复

- 游标按 `scopeOf(ev)` 分别维护，`GLOBAL_SCOPE`（即 `global`）与具体 `competitionId` 不会互相覆盖。
- 如果发现"重复事件"，通常是 `seq` 相同但被投递到了不同的 scope；应核对事件体是否含 `competitionId`。
- 连续续拉最多 `MAX_REPLAY_PAGES` 页；如果某个作用域游标长期不变，可能是该范围内没有新增资源事件，属于预期行为。

### 列表没有收到增量更新

以 `ContractsView` 为例，现在不再依赖专用的增量同步导出，而是监听 `REFRESH_RESOURCES`（含 `contracts`）中的 `resource:changed`，回调内做一次整页重拉。若列表未按预期刷新，应确认：

1. 后端是否对该资源发出了 `resource:changed`。
2. `useResourceRefresh` 是否在视图中注册。
3. 整页重拉是否被 `page` / `keyword` / `loaded` 状态抑制，必要时先重置这些状态再重拉。

## 结论

该 API 客户端把跨模块复用的网络治理逻辑收敛在 `client.ts` 中，通过 `ApiError`、`toApiError`、`makeTraceId`、`tokenExpired`、`ensureFreshAccessToken`、`refreshAccessToken` 和 `setUnauthorizedHandler` 构成一个完整的 REST 客户端契约。业务域 API 按照账号、仪表盘、数据模型、地图、文件、设置和用户管理等维度解耦，并由 `index.ts` 统一对外暴露。

在错误与并发层面，`useCatalog` 用 `ok` 标志实现了"失败不清空旧值 + 重新挂载/切页自动重试 + 资源变更重载目录"的组合；`useNotifications` 用"用户桶 + 作用域"的 seq 游标、`lastReplayScope` 续拉隔离和最大 20 页的重放上限保证重放有序且不失控；`useAuthedImage` 用 `epoch` 自增标记消除了图片快速切换时的竞态。`ContractsView` 也从增量同步迁移到 `resource:changed` 触发整页重拉，进一步简化了列表刷新语义。

使用这套封装时，建议遵循以下原则：

- 写操作始终 catch 错误，不要静默吞掉 promise rejection。
- 需要前端可读提示时，检查 `ApiError.message`；需要判断网络层级时用 `status`；需要业务分发时用 `code`；需要技术排查时用 `details`。
- 公开查询接口使用 `optionalAuth`，不要用 `skipAuth` 剥夺 token 带来的个人配额优势。
- 登录、注册、刷新和版本接口使用 `skipAuth` 与 `skipRefresh`。
- 需要在短时间内完成多个操作的场景下，优先考虑 `tokenExpired` 的 `skewSeconds` 参数，减少临界竞争。
- 排查问题时优先打开 `X-Trace-Id`、`X-Device-Screen`、`X-Competition-Id` 三个头部，并观察后端日志是否能串联整个前端操作。
- 对目录类读放大于写的资源，利用 `useCatalog` 的本地缓存与 `ok` 回退；对实时性要求高的列表，依赖 `useResourceRefresh` 的事件驱动整页重拉而非手工增量合并。
- 对图片资源使用 `useAuthedImage` 以获得幂等的 Bearer 拉取与卸载释放；不要绕过它直接往 `<img>` 写入 `/api/files/view/...`。