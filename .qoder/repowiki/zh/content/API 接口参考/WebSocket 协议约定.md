# WebSocket 协议约定

<cite>
**本文引用的文件**
- [apps/global_/accounts/routing.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/routing.py)
- [apps/global_/accounts/consumers.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py)
- [apps/common/broadcast.py](file://BusinessCompetitionManagerWeb/apps/common/broadcast.py)
- [apps/common/pg_channel_layer.py](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts)
- [BusinessCompetitionManagerWebFrontend/src/composables/useStockSync.ts](file://BusinessCompetitionManagerWebFrontend/src/composables/useStockSync.ts)
- [apps/common/tests_broadcast.py](file://BusinessCompetitionManagerWeb/apps/common/tests_broadcast.py)
- [scripts/ws_smoke.mjs](file://scripts/ws_smoke.mjs)
- [scripts/ws_push_smoke.mjs](file://scripts/ws_push_smoke.mjs)
</cite>

## 目录

1. [接口概述](#接口概述)
2. [连接建立与鉴权](#连接建立与鉴权)
3. [消息格式与事件类型](#消息格式与事件类型)
4. [订阅、作用域与权限控制](#订阅作用域与权限控制)
5. [断线重放与游标续拉](#断线重放与游标续拉)
6. [心跳、保活与重连退避](#心跳保活与重连退避)
7. [与 Channel Layer 及推送延迟的关系](#与-channel-layer-及推送延迟的关系)
8. [性能注意事项](#性能注意事项)
9. [客户端与服务端接入示例](#客户端与服务端接入示例)
10. [故障排查](#故障排查)
11. [结论](#结论)

## 接口概述

`/ws/notifications` 是项目内统一的 WebSocket 实时通知通道。它承载两类数据：

- **个人通知**：由 `user_<id>` 分组推送，包括合同确认提醒、修改审核、补录审核、结算完成等业务提示帧。
- **资源变更广播**：以 `resource:changed` 事件描述资源变化，并由 `comp_<competition_id>` 或系统级 `global` 分组投递。

该通道不是“全量数据同步”通道，而是“变更信号 + seq 游标”通道。服务端只广播轻量事件标识，客户端在收到变更后自行增量刷新对应资源。对高吞吐数据（如股票行情），项目通过独立的 HTTP `/stock/sync` 接口实现带 `serverTime` 游标的增量/快照合并，不依赖本通道做高频逐条状态同步。

```mermaid
flowchart TB
    Client["浏览器<br/>useNotifications"] --> WsUrl["WebSocket URL<br/>?token=<access>"]
    WsUrl --> Consumer["NotificationConsumer<br/>/ws/notifications"]
    Consumer --> GroupUser["user&lt;id&gt; 分组"]
    Consumer --> GroupGlobal["global 分组"]
    Consumer --> GroupComp["comp&lt;c id&gt; 分组"]
    GroupGlobal --> PgLayer["PostgreSQL Channel Layer"]
    GroupComp --> PgLayer
    PgLayer --> PgMsg["gipfel_channel_message"]
    PgMsg --> Drain["单进程 drainer<br/>poll_interval 拉取"]
    Drain --> Consumer
    HttpWorker["HTTP worker"] --> Emitter["emit_resource_changed / _after_commit"]
    Emitter --> PgLayer
```

**图表来源**
- [apps/global_/accounts/routing.py:1-9](file://BusinessCompetitionManagerWeb/apps/global_/accounts/routing.py#L1-L9)
- [apps/global_/accounts/consumers.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L1-L90)
- [apps/common/broadcast.py:1-122](file://BusinessCompetitionManagerWeb/apps/common/broadcast.py#L1-L122)
- [apps/common/pg_channel_layer.py:200-340](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py#L200-L340)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:201-280](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L201-L280)

## 连接建立与鉴权

### 连接参数

客户端通过查询参数携带 JWT access token 建立连接。后端从 ASGI scope 的 `query_string` 中解析 `token`，不接受 URL 片段或请求头方式；若不存在 token，连接直接关闭并返回自定义码 `4401`。

| 位置 | 键名 | 是否必填 | 说明 |
|---|---|---:|---|
| 查询参数 | `token` | 是 | Django REST Framework SimpleJWT access token |
| WebSocket URL | `/ws/notifications` | 是 | 路由仅匹配无尾斜杠形式 |

连接流程要点：

- 握手前应先保证 access token 新鲜；代码会在建链前调用令牌刷新逻辑，否则基于旧 token 握手失败会进入空转重连。
- 握手成功后，消费者默认把连接加入 `user_<id>` 个人通知组与系统级 `global` 资源变更组。
- 比赛频道 `comp_<cid>` 需要显式发送 `subscribe` 帧并通过读权限校验。
- 连接生命周期中会记录 WS 登录与断开网络日志。

```mermaid
sequenceDiagram
    participant Browser as "浏览器"
    participant WS as "/ws/notifications"
    participant Consumer as "NotificationConsumer"
    participant DB as "认证与权限模型"

    Browser->>WS: "连接 ?token=<access>"
    WS->>Consumer: "connect()"
    Consumer->>Consumer: "parse query_string(token)"
    Consumer->>DB: "验证 AccessToken、user_id、token_version"
    DB-->>Consumer: "ActiveUser 或 None"
    alt "未授权"
        Consumer-->>Browser: "close(code=4401)"
    else "已认证"
        Consumer->>Consumer: "group_add user_<id>, global"
        Consumer-->>Browser: "accept"
    end
```

**图表来源**
- [apps/global_/accounts/routing.py:1-9](file://BusinessCompetitionManagerWeb/apps/global_/accounts/routing.py#L1-L9)
- [apps/global_/accounts/consumers.py:20-60](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L20-L60)
- [apps/global_/accounts/consumers.py:180-220](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L180-L220)

### 连接错误行为

- 没有 token 时返回 `4401`，前端应停止自动重连，交由 HTTP 登录流程引导重新取得会话。
- 短生命周期的连接（小于约 1 秒）会被标记为强刷新下次 token，避免反复拿过期 token 连接。
- 连接发生 I/O 错误时，前端会主动关闭并走重试调度器。

**本节来源**
- [apps/global_/accounts/consumers.py:20-90](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L20-L90)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:201-280](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L201-L280)

## 消息格式与事件类型

服务器采用 JSON 文本帧；所有业务帧都包含 `type`，控制帧不参与用户回调与未读数统计。

### 控制帧

| `type` | 方向 | 用途 |
|---|---:|---|
| `ping` | 客户端 → 服务端 | 半开连接探活 |
| `pong` | 服务端 → 客户端 | 响应 ping |
| `resource:subscribed` | 服务端 → 客户端 | 订阅成功 |
| `resource:unsubscribed` | 服务端 → 客户端 | 取消订阅成功 |
| `resource:denied` | 服务端 → 客户端 | 订阅或重放被拒绝 |

### 个人通知帧

个人通知由其它业务写入后发送到 `user_<id>` 分组。字段结构来自服务端发送的 payload：

| 字段 | 类型 | 含义 |
|---|---|---|
| `type` | string | 通常为 `"notification"` |
| `id` | number/string | 通知主键 |
| `kind` | string | 通知类别 |
| `title` | string | 通知标题 |
| `body` | string | 通知正文 |
| `payload` | object | 扩展数据 |
| `createdAt` | string | 时间戳 |
| `competitionId` | number | 所属比赛 |
| `competitionName` | string | 比赛名称 |

客户端将这类帧累积到未读数计数，并交给通用消息处理器。

### 资源变更事件

| 字段 | 类型 | 含义 |
|---|---|---|
| `type` | string | 固定为 `resource:changed` |
| `seq` | number | `BroadcastEvent.seq`，全局单调递增 |
| `resource` | string | 资源名，例如 `contracts`、`schools` |
| `action` | string | 动作值，最大长度在服务端落库时被截断为 16 字符 |
| `competitionId` | number/null | 作用域；系统级资源为 `null` |
| `payload` | object | 变更摘要；为空时转为空对象 |
| `ts` | string | 事件创建时间 |

服务端推送失败时不会抛错，因为断线后可以依靠 `events_since` 用 `lastSeq` 回追遗漏。落库失败的广播也会静默记录日志并返回 `None`。

### 资源变更 action 取值与触发时机

| action | 语义 | 典型触发时机 |
|---|---|---|
| `created` | 新增 | 写接口新建记录成功后广播 |
| `updated` | 修改 | 业务更新完成后广播；事务提交后再落广播流水 |
| `deleted` | 删除 | 物理/逻辑删除成功且缓存已失效后广播 |
| `submitted` | 提交 | 流程提交、草稿转正式、可审计操作生效之后 |
| `confirmed` | 确认 | 审核确认、结算确认等终态动作 |

需要注意的是，当前代码并未维护一份中央枚举；action 由调用点传入，并被限制长度存入 `BroadcastEvent.action`。因此接入方应以服务端实际发出的字面量为准，不要把尚未实现的动作假定为稳定契约。

**本节来源**
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:1-90](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L1-L90)
- [apps/common/broadcast.py:1-122](file://BusinessCompetitionManagerWeb/apps/common/broadcast.py#L1-L122)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:280-340](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L280-L340)
- [apps/common/tests_broadcast.py:20-70](file://BusinessCompetitionManagerWeb/apps/common/tests_broadcast.py#L20-L70)

## 订阅、作用域与权限控制

### 作用域划分

| 作用域 | 分组 | 说明 |
|---|---|---|
| 全局系统级 | `global` | `competition_id` 为空时的广播目标 |
| 比赛级 | `comp_<competition_id>` | 比赛内资源变更 |
| 用户个人 | `user_<id>` | 个人通知 |

当 `competition_id` 为空、为 `0`，或者客户端请求显式声明 `scope=global` 时，视为全局作用域。全局连接默认已经订阅系统级资源流，无需额外鉴权。

### 客户端订阅模式

| 方法 | 行为 |
|---|---|
| `subscribeGlobal()` | 订阅 `global`，并按本地游标发起重放 |
| `subscribeCompetition(cid)` | 订阅指定比赛的资源流 |
| `unsubscribeCompetition(cid)` | 退出比赛频道 |
| `useResourceChanged(handler)` | 注册资源变更批量回调 |
| `useResourceRefresh(resources, loader)` | 根据 resource 名增量触发页面刷新 |

客户端会保留每个作用域的 `lastSeq`，并在每次重连后重新发送 `subscribe` 和 `replay`。

### 权限控制

对比赛级订阅与重放，服务端会执行与 HTTP 读取一致的权限判定：

- 超级管理员；
- 比赛成员；
- 对比赛下可见公司有访问权；
- 否则返回 `resource:denied`。

权限失败时既不会订阅频道，也不会回放事件，防止跨比赛泄漏。

```mermaid
flowchart TD
    Start["receive_json(content)"] --> CheckPing{"type == ping?"}
    CheckPing -->|是| SendPong["发送 pong"]
    CheckPing -->|否| CheckSub{"type == subscribe?"}
    CheckSub -->|是| IsGlobal{"scope=global?"}
    IsGlobal -->|是| ReturnGlobal["返回 resource:subscribed(scope=global)"]
    IsGlobal -->|否| HasCid{"有 competitionId?"}
    HasCid -->|否| End
    HasCid -->|是| CanAccess{"有比赛读权限？"}
    CanAccess -->|否| Denied["发送 resource:denied"]
    CanAccess -->|是| AddGroup["加入 comp&lt;cid&gt;"]
    AddGroup --> SubOk["返回 resource:subscribed(competitionId)"]
    CheckSub -->|否| CheckUnsub{"type == unsubscribe?"}
    CheckUnsub -->|是| Remove["丢弃订阅并返回 unsubscribed"]
    CheckUnsub -->|否| CheckReplay{"type == replay?"}
    CheckReplay -->|是| Replay["events_since(lastSeq) 并回传 events/hasMore"]
    CheckReplay -->|否| End["忽略"]
```

**图表来源**
- [apps/global_/accounts/consumers.py:60-160](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L60-L160)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:140-200](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L140-L200)

**本节来源**
- [apps/global_/accounts/consumers.py:60-160](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L60-L160)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:120-200](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L120-L200)

## 断线重放与游标续拉

### 序列号

`BroadcastEvent.seq` 是唯一的全局自增序号。每个客户端作用域维护自己的 `lastSeq`，键形如 `gipfel:resource-seq:<userKey>:<scope>`，存储在 `localStorage` 中。作用域由事件的 `competitionId` 决定：为空时使用全局字符串作用域，非空时使用数字比赛 ID。

### 重放流程

1. 客户端初次连接后发送 `subscribe`，随后立即发送 `replay{ lastSeq }`。
2. 服务端按作用域查询 `seq > lastSeq` 的事件，最多返回 `REPLAY_LIMIT + 1 = 201` 条。
3. 如果超过 200 条，服务端返回 `hasMore=true`。
4. 客户端使用最后一条事件的 `seq` 继续请求下一轮，直到 `hasMore=false`。
5. 单次连接内的续拉页数上限为 `MAX_REPLAY_PAGES = 20`，每页 200 条，用于防止服务端异常导致无限续拉。
6. 事件经批量缓冲后应用，只有在处理器执行完成后才推进本地 `seq`，从而降低崩溃导致的跳变风险。
7. 心跳定时任务还会在连接正常时每隔约 60 秒用本地 `seq` 重拉一遍，覆盖推送队列溢出或瞬时发送失败。

### 续拉作用域

续拉作用域优先沿用「这次 replay 请求」的作用域。只有作用域无法判断时才退回响应中的 `competitionId`，避免用比赛级游标误发全局重放请求。

```mermaid
stateDiagram-v2
    [*] --> Connected : "握手成功"
    Connected --> Subscribing : "sendSubscribe + replay"
    Subscribing --> Replaying : "收到 resource:replay"
    Replaying --> MoreReplay : "hasMore 且 replayPages < 20"
    MoreReplay --> Replaying : "带 lastSeq 再次 replay"
    Replaying --> Live : "hasMore = false"
    Live --> Reconnecting : "onclose / 长时间无活动"
    Reconnecting --> Replaying : "指数退避后重连并 replay"
```

**图表来源**
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:90-180](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L90-L180)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:280-360](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L280-L360)
- [apps/global_/accounts/consumers.py:100-160](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L100-L160)
- [apps/common/broadcast.py:88-122](file://BusinessCompetitionManagerWeb/apps/common/broadcast.py#L88-L122)

### 游标合并策略

客户端在 `queueResourceEvents` 中按以下规则去重：

- 事件 `seq` 为数字且小于等于当前作用域 `loadSeq` 时，直接丢弃。
- 不同作用域的 `seq` 互相独立，不会互相污染。
- `saveSeq` 只在批次处理完成后，用最大值更新 `localStorage`，即使处理器抛错也不会回退游标。

**本节来源**
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:90-180](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L90-L180)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:320-360](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L320-L360)
- [apps/common/broadcast.py:88-122](file://BusinessCompetitionManagerWeb/apps/common/broadcast.py#L88-L122)

## 心跳、保活与重连退避

### 服务端心跳

服务器对 `type = ping` 的帧直接回复 `pong`，不做复杂鉴权。连接存活期间，消费者还会周期性续期各分组，避免长连接超过 channel layer 的 `group_expiry` 后收不到推送。

### 客户端心跳与半开连接

| 配置 | 默认值 | 行为 |
|---|---:|---|
| `PING_INTERVAL_MS` | 30,000 ms | 每隔 30 秒发送一次 `ping` |
| `STALE_AFTER_MS` | 70,000 ms | 超过 70 秒无任何消息活动则主动关闭并重连 |
| `REPLAY_INTERVAL_MS` | 60,000 ms | 每 60 秒按各作用域最后一次 `seq` 重拉 |

连接成功后会开启心跳循环。任何接收到的消息都会刷新最近活动时间；超过 `STALE_AFTER_MS` 仍无活动，说明 NAT、代理或服务器端状态可能已丢失，此时主动关闭连接，使客户端拿到真实 close 事件并完成 seq 重放。

### 重连退避

首次重试延迟为 1000 ms；每次重试延迟翻倍，最大 30,000 ms。当某次连接存活不足约 1 秒即断开，下一次会强制刷新 access token，再尝试连接。重连期间保持 `started` 标志，避免同一页面重复拉起多个连接。

```mermaid
flowchart TD
    Conn["连接成功"] --> PingStart["启动 30 秒心跳循环"]
    PingStart --> Wait{"收到消息或 pong?"}
    Wait -->|是| Refresh["刷新 lastActivityAt"]
    Refresh --> Wait
    Wait -->|否 超过 70 秒| ForceClose["主动关闭连接"]
    ForceClose --> Backoff["delay = min(d * 2, 30000)"]
    Backoff --> Retry["等待 delay 后重连"]
    Retry --> Conn
    Conn --> KeepAlive["订阅与定期 replay 补漏"]
```

**图表来源**
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:360-440](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L360-L440)
- [apps/global_/accounts/consumers.py:60-90](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L60-L90)

**本节来源**
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:320-440](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L320-L440)
- [apps/global_/accounts/consumers.py:120-170](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L120-L170)

## 与 Channel Layer 及推送延迟的关系

项目使用了 PostgreSQL Channel Layer，而不是 channels 默认的内存通道层。核心原因在于多进程部署下 HTTP worker（waitress）与 WebSocket worker（daphne）不在同一进程；内存层只能在本进程内部投递，跨进程必须借助持久化消息表。

### PostgreSQL Channel Layer 实现要点

- 消息表 `gipfel_channel_message` 保存 group_send 投递内容，索引落在 `(channel_name, id)`。
- 成员表 `gipfel_channel_group` 保存 `group_name -> channel_name` 映射，主键带 `expires_at`。
- 每个 `PostgresChannelLayer` 实例启动一个后台线程作为 drainer，按 `poll_interval` 周期从表中按 `channel_name` 原子取走消息并投递到进程内队列。
- 发送与群组写入走唯一线程执行器，复用线程级数据库连接，避免 `asyncio.to_thread` 每次建连造成连接泄漏。
- 孤儿消息每 60 秒清理一次，按 `expiry`（默认 60 秒）删除过期消息，按 `group_expiry`（默认 86400 秒）清理过期成员。

### poll_interval 与延迟关系

| 场景 | 影响 |
|---|---|
| `poll_interval` 较小 | 推送到进程内队列更快，端到端延迟更接近实时 |
| `poll_interval` 过大 | drainer 休眠时间变长，组播存在明显延迟抖动 |
| 数据库连接慢 | drainer 拉取失败后会记录异常并重试 |
| queue 满 | 最旧消息会被丢弃，防止进程内存增长 |

默认构造中使用较激进的 `poll_interval=0.1`，因此理论延迟主要受制于数据库 IO、消息表写入与单进程 drainer 调度。

### memory/backend 差异

| 特性 | InMemoryChannelLayer | PostgresChannelLayer |
|---|---|---|
| 适用范围 | 单进程单服务 | 多进程、多 worker、分布式节点 |
| 跨进程投递 | 不支持 | 支持，消息写入消息表 |
| 持久化 | 否 | 消息表与成员表可用但主要用于投递 |
| 测试便利性 | 天然可用 | 需配合建表、drainer、executor 管理 |
| 运维成本 | 低 | 需要 PG 表、索引、连接池与超时清理 |

开发调试时可以使用内存后端，但线上若使用 HTTP 与 WS 分离进程架构，必须使用 PostgreSQL Channel Layer。项目中还提供了一个 `pg_channel_layer` 模块，便于明确暴露该后端。

```mermaid
graph LR
    Sender["HTTP worker<br/>emit_resource_changed / _after_commit"] --> Insert["INSERT gipfel_channel_message"]
    Insert --> GroupMap["gipfel_channel_group"]
    GroupMap --> Drainer["bg drainer<br/>poll_interval"]
    Drainer --> Drop["DELETE + RETURNING<br/>channel_name, payload"]
    Drop --> Queue["_ChannelState asyncio queue"]
    Queue --> Receive["WS consumer receive()"]
    Receive --> Broadcast["group_send resource:changed"]
```

**图表来源**
- [apps/common/pg_channel_layer.py:1-80](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py#L1-L80)
- [apps/common/pg_channel_layer.py:200-383](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py#L200-L383)

**本节来源**
- [apps/common/pg_channel_layer.py:1-80](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py#L1-L80)
- [apps/common/pg_channel_layer.py:200-383](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py#L200-L383)

## 性能注意事项

### 资源变更广播

广播写入属于辅助路径：

- 先调用缓存失效逻辑，再写 `BroadcastEvent`；
- 落库失败不会抛出异常，业务仍可继续；
- group_send 失败也不阻塞，留给断线重放兜底；
- broadcast 失败时记录警告或异常日志。

对于写入后立即广播的资源，推荐在后置钩子或事务提交后再调用广播，确保前端看到的是已提交数据。`emit_resource_changed_after_commit` 不再假设比赛库别名一定是当前连接事务所在位置，改为按调用约定的顺序选择候选连接：

- 显式传入 `using` 时，只在对应连接上检测未提交事务；
- 未传 `using` 时，按 `(ctx.get_competition_alias(), 'default')` 顺序查找；
- 找到第一个有 `in_atomic_block` 的连接就注册 `transaction.on_commit`；
- 全部都没有未提交事务时，直接在当前上下文结束前同步调用 `_emit`，与 `django.db.transaction.on_commit` 在无事务环境下的立即执行业务一致。

这一顺序修正针对全局库写路径：某些入口虽通过上下文设置了比赛信息，但实际事务开在 `default` 连接上。此前固定按比赛库别名注册，会立刻触发 on_commit 并早于业务提交广播；现在会优先检查 (比赛库, default) 两个连接上的事务状态，避免出现“已广播但未提交”的信号。

### 高频资源节流与合并

`resource:changed` 不应成为大数据批量同步通道。对于股票等高频率资源，项目在客户端侧采用不同机制：

- 使用 HTTP `/stock/sync`，以 `serverTime` 作为游标。
- 每次响应可能包含多条分页数据，客户端用 Map 按 code、round、order key、holding key、account key 幂等覆盖。
- 合并后用浅引用整体替换数组，不做逐项响应式代理。
- 去抖间隔为 1500 ms，标签页隐藏时扩大至 10,000 ms。
- 同批次 in-flight 任务合并，避免并发 `/stock/sync`。
- 最多一页页续拉到 `MAX_PAGES_PER_SYNC = 50`，防异常死循环。
- 增量同步失败时自动放弃游标并回退为 snapshot，然后最多重试一次。
- 视图切片到约 50 行，减少 DOM 渲染压力。

资源变更通道更适用于 “某个列表项新增/变更/删除/提交/确认” 的通知，而具体数据仍应通过对应的 HTTP API 获取。

### 前端批量处理

`useNotifications` 会把资源变更事件放入 400 ms 的去抖批，按作用域调用注册的 `useResourceChanged` handler。组件应利用这一批量特性，不要对每个事件单独发起昂贵请求。

**本节来源**
- [apps/common/broadcast.py:1-122](file://BusinessCompetitionManagerWeb/apps/common/broadcast.py#L1-L122)
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:90-120](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L90-L120)
- [BusinessCompetitionManagerWebFrontend/src/composables/useStockSync.ts:1-120](file://BusinessCompetitionManagerWebFrontend/src/composables/useStockSync.ts#L1-L120)
- [BusinessCompetitionManagerWebFrontend/src/composables/useStockSync.ts:120-200](file://BusinessCompetitionManagerWebFrontend/src/composables/useStockSync.ts#L120-L200)

## 客户端与服务端接入示例

### 客户端接入步骤

1. 在应用启动阶段调用 `startNotifications()`。
2. 登录后调用 `subscribeGlobal()`，获得系统级资源变更。
3. 进入比赛详情时调用 `subscribeCompetition(cid)`，离开时调用 `unsubscribeCompetition(cid)`。
4. 对只关心某一类资源的视图，使用 `useResourceRefresh(resources, loader)`。
5. 对任意通知监听，使用 `useNotifications(handler)`。
6. 在组件卸载时调用 `stopNotifications()` 或通过 Vue 提供的 `onBeforeUnmount` 清理监听。

```mermaid
flowchart TB
    App["页面加载"] --> Start["startNotifications()"]
    Start --> Auth["确保 access token 可用"]
    Auth --> Connect["new WebSocket(wsUrl(token))"]
    Connect --> Global["subscribeGlobal()"]
    Global --> SubscribeComp["subscribeCompetition(cid)"]
    SubscribeComp --> ResourceHandler["useResourceChanged(batch)"]
    ResourceHandler --> Fetch["按需重拉对应资源"]
    SubscribeComp --> Visibility["visibilitychange 后台标记脏"]
    Visibility --> Focus["回到前台统一刷新"]
```

**图表来源**
- [BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts:380-439](file://BusinessCompetitionManagerWebFrontend/src/composables/useNotifications.ts#L380-L439)

### 服务端广播资源变更

服务端写接口成功时，应调用资源变更广播函数。广播入口至少包含三个要素：

- 作用域：`competition_id` 决定进入 `global` 还是 `comp_<cid>`。
- 资源名：`resource`。
- 动作值：`action`，例如 `created`、`updated`、`deleted`、`submitted`、`confirmed`。

如需确保数据已提交，应改用事务后置广播接口，避免因回滚而产生假信号。

#### emit_resource_changed

适用于不需要严格提交语义、落库本身已有外层事务或由上层保证可见性的路径。返回值是 `BroadcastEvent.seq`，落库失败时返回 `None`。

```python
from apps.common.broadcast import emit_resource_changed

emit_resource_changed(
    competition_id=competition.id,
    resource="contracts",
    action="updated",
    payload={"id": contract.pk},
)
```

#### emit_resource_changed_after_commit

适用于需要在业务事务真正成功后才让前端感知变更的路径，尤其是“先改业务表、再广播”的双写场景。其 now-commit 行为如下：

| 情况 | 行为 |
|---|---|
| 未传 `using`，比赛上下文连接上有未提交事务 | 在该比赛库连接注册 on_commit，提交后才广播 |
| 未传 `using`，比赛连接无事务但 default 有事务 | 在 default 连接注册 on_commit |
| 两个连接都没有未提交事务 | 同步调用 `_emit`，行为等价于 `on_commit` 的空事务语义 |
| 显式传入 `using` | 只在对应连接上检测事务并注册 |
| `competition_id` 为空 | 直接返回，不做广播 |

```python
from apps.common.broadcast import emit_resource_changed_after_commit

emit_resource_changed_after_commit(
    competition_id=competition.id,
    resource="contracts",
    action="updated",
    payload={"id": contract.pk},
)
```

当某个调用点已知当前事务开在非默认连接时，可显式指定 `using`：

```python
emit_resource_changed_after_commit(
    competition_id=None,
    resource="teams",
    action="updated",
    using="team_db",
)
```

**本节来源**
- [apps/common/broadcast.py:20-122](file://BusinessCompetitionManagerWeb/apps/common/broadcast.py#L20-L122)

### 冒烟脚本参考

仓库提供了两个最小化的 Node 脚本用于连通性验证：

- `ws_smoke.mjs`：无 token 时应被拒绝，带 token 应打开连接并立即关闭。
- `ws_push_smoke.mjs`：登录拿到 access token，连接 `/ws/notifications?token=...`，等待站内信推送到达后输出耗时并退出。

这些脚本可直接作为客户端接入验证的参考实现。

**本节来源**
- [scripts/ws_smoke.mjs:1-40](file://scripts/ws_smoke.mjs#L1-L40)
- [scripts/ws_push_smoke.mjs:1-54](file://scripts/ws_push_smoke.mjs#L1-L54)

## 故障排查

| 现象 | 可能原因 | 排查建议 |
|---|---|---|
| 连接被拒 | 缺少 `token` 查询参数 | 使用冒烟脚本确认 `no-token` 是否返回 close 码 |
| 连接频繁 4401 | token 过期或 `token_version` 不一致 | 让前端先刷新 access token，必要时强制刷新下次连接 |
| 收到通知但无比赛数据 | 未订阅比赛频道 | 连接后发送 `subscribe{ competitionId }` |
| 能订阅但无推送 | 无比赛读权限 | 检查成员身份、可见公司与超级管理员权限 |
| 重放不完整 | 超出单页 200 条但未续拉 | 检查 `hasMore` 与 `lastSeq` 续拉逻辑 |
| 历史事件乱串台 | 作用域判断错误 | 确认 `competitionId` 是否为空，区分 `global` 与 `comp_<cid>` |
| 长连接收不到推送 | 分组过期 | 检查 `group_expiry` 与消费者 `_renew_groups` 是否仍在运行 |
| 推送到其他 worker 失败 | 使用内存 channel layer | 生产环境启用 PostgreSQL Channel Layer |
| 推送有明显延迟 | drainer 休眠时间过长 | 调整 `poll_interval`、检查数据库 IO 与锁竞争 |
| 大量事件丢帧 | 本地队列容量已满 | 查看 `capacity` 与消费速度，适当降低推送密度 |
| 股票刷新风暴 | 把高频数据放进 `resource:changed` | 改为 `/stock/sync` 增量合并，并启用去抖与 in-flight 去重 |
| 提交后出现假信号 | 用普通广播而非 _after_commit | 改用 `emit_resource_changed_after_commit` 并在正确连接上注册 on_commit |

`broadcast` 测试覆盖了 seq 单调递增、按比赛过滤、全局流与比赛流隔离、中间件在写入成功后记录广播事件、读请求与失败写入不产生广播等关键约束，可用于回归验证。

**本节来源**
- [apps/common/tests_broadcast.py:1-114](file://BusinessCompetitionManagerWeb/apps/common/tests_broadcast.py#L1-L114)
- [apps/global_/accounts/consumers.py:120-170](file://BusinessCompetitionManagerWeb/apps/global_/accounts/consumers.py#L120-L170)
- [apps/common/pg_channel_layer.py:200-340](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py#L200-L340)

## 结论

`/ws/notifications` 提供的是受认证保护的 WebSocket 通知与资源变更通道，而非替代数据库或全量 API 的数据源。正确用法是：

- 使用 `?token=` 建立连接。
- 使用 `global` 与 `comp_<cid>` 作用域隔离资源流。
- 使用 `seq` 与 `resource:replay` 处理断线重放。
- 使用 `ping/pong` 检测半开连接。
- 用 HTTP API 做实际数据加载，仅在 `resource:changed` 中标识变更范围。
- 在高频场景中优先使用带 `serverTime` 游标的增量同步和前端合并策略。
- 对事务敏感的业务变更，优先使用 `emit_resource_changed_after_commit`，让 on_commit 按实际持有事务的连接注册，无事务时按 Python 语义同步发出。

这样可以在保证最终一致性的前提下，获得接近实时的界面反馈，同时把数据库、Channel Layer 和前端渲染压力控制在可运维范围内。