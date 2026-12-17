# PgBouncer 连接池接入

<cite>
**本文档引用的文件**
- [pgbouncer.ini](file://deploy/pgbouncer/pgbouncer.ini)
- [docker-compose.yml](file://deploy/pgbouncer/docker-compose.yml)
- [userlist.txt.example](file://deploy/pgbouncer/userlist.txt.example)
- [README.md（PgBouncer）](file://deploy/pgbouncer/README.md)
- [databases.py](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py)
- [base.py](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py)
- [middleware.py](file://BusinessCompetitionManagerWeb/apps/common/middleware.py)
- [开发与运维.md](file://docs/开发与运维.md)
</cite>

## 目录

1. [介绍](#介绍)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [关键组件详解](#关键组件详解)
6. [依赖关系分析](#依赖关系分析)
7. [性能与容量规划](#性能与容量规划)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：参数对照表](#附录参数对照表)

## 介绍

本项目是面向多业务场景的比赛管理系统，HTTP 接口由 waitress 提供，WebSocket 与 ASGI 路由由 Daphne 处理。系统采用「全局库 + 每场比赛独立库」的数据库拓扑：

- 全局库承载账号、学校、比赛元数据、身份设备、网络日志等公共数据；
- `comp_<id>` 形式的比赛库在创建或导入比赛包时动态建立，承载合同、账本、库存、区域等业务数据。

在高并发场景下，Daphne/workers 的多进程模型会为每个请求线程建立数据库连接，PostgreSQL 的 `max_connections` 会比连接池配置更早被耗尽。PgBouncer 作为 PostgreSQL 客户端连接代理，把 **客户端连接数** 和 **服务端连接数** 解耦，使应用能够以可控数量向 PG 发起请求，避免连接暴涨打满后端。

本接入了文档围绕以下目标展开：解释 PgBouncer 在本系统中的角色、说明 `pgbouncer.ini` 的关键参数、给出 Docker 编排与用户清单持久化方式、明确 Django/Channels 侧应如何指向 PgBouncer、给出连接数计算模型与 `DB_MAX_CONCURRENT_REQUESTS` 的配合建议，并覆盖认证失败、连接池耗尽、长事务泄漏以及事务模式下自动回滚等常见问题。

**小节来源**
- [README.md（PgBouncer）:1-12](file://deploy/pgbouncer/README.md#L1-L12)
- [databases.py:1-11](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L1-L11)
- [base.py:340-346](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L340-L346)

## 项目结构

部署相关的 PgBouncer 内容集中在 `deploy/pgbouncer`，主要包括配置文件、Docker Compose 编排模板和用户清单示例：

| 路径 | 作用 |
| --- | --- |
| `deploy/pgbouncer/pgbouncer.ini` | 本地/宿主机安装时的 PgBouncer 主配置，定义监听地址、端口、`pool_mode = transaction` 以及客户端与服务器连接上限 |
| `deploy/pgbouncer/docker-compose.yml` | 基于 `edoburu/pgbouncer` 镜像启动容器，通过环境变量设置数据库连接、`pool_mode`、`MAX_CLIENT_CONN`、`DEFAULT_POOL_SIZE`、`MIN_POOL_SIZE`、`RESERVE_POOL_SIZE`、超时与认证类型，并将 `userlist.txt` 挂载为只读文件 |
| `deploy/pgbouncer/userlist.txt.example` | 用户清单格式示例，说明应从 PostgreSQL 的 `pg_authid` 中取出 SCRAM-SHA-256 哈希写入第二列；如需明文调试则需把 `auth_type` 改为 `plain` |
| `deploy/pgbouncer/README.md` | 部署步骤、应用侧切换方法、参数建议表、验证命令与注意事项 |
| `docs/开发与运维.md` | 开发环境、压测命令、Debian 安装脚本与常用运维命令，其中说明默认安装会启用 127.0.0.1:6432 的 PgBouncer |

```mermaid
graph TB
    subgraph "应用进程"
        Django["Django / Channels<br/>waitress 与 daphne"]
    end

    subgraph "部署层"
        Pgbouncer["PgBouncer<br/>0.0.0.0:6432"]
        UserList["userlist.txt"]
    end

    subgraph "数据层"
        Postgres["PostgreSQL<br/>host.docker.internal:5432<br/>或 127.0.0.1:5432"]
    end

    Django --> Pgbouncer
    Pgbouncer --> UserList
    Pgbouncer --> Postgres
```

**图表来源**
- [docker-compose.yml:1-24](file://deploy/pgbouncer/docker-compose.yml#L1-L24)
- [pgbouncer.ini:1-35](file://deploy/pgbouncer/pgbouncer.ini#L1-L35)

**小节来源**
- [pgbouncer.ini:1-35](file://deploy/pgbouncer/pgbouncer.ini#L1-L35)
- [docker-compose.yml:1-24](file://deploy/pgbouncer/docker-compose.yml#L1-L24)
- [userlist.txt.example:1-8](file://deploy/pgbouncer/userlist.txt.example#L1-L8)
- [README.md（PgBouncer）:1-71](file://deploy/pgbouncer/README.md#L1-L71)
- [开发与运维.md:113-127](file://docs/开发与运维.md#L113-L127)

## 核心组件

### PgBouncer 在本系统中的角色

本项目同时运行 HTTP 工作进程和 ASGI 的 WebSocket 消费端。每个线程都可能持有「全局库 + 当前比赛库」两条连接；并发线程增加后，PostgreSQL 连接数会被直接消耗，而不是 PgBouncer 的连接池耗尽。因此 PgBouncer 的定位是：

1. 暴露统一端口，让 Django 和 Channels 通过相同连接串访问不同比赛库；
2. 用事务级连接池把客户端请求排队、复用，降低 PostgreSQL 的会话开销；
3. 配合 `query_wait_timeout` 快速返回池等待超时的失败结果，防止长时间排队造成雪崩；
4. 不改变已有迁移、路由、`COMPETITION_DB_PREFIX` 命名以及 `register_competition_db` 注册逻辑，仅调整连接目标。

```mermaid
flowchart LR
    App["Django / Channels<br/>多进程多线程"] --> Proxy["PgBouncer<br/>事务级池化"]
    Proxy --> Pool["服务端连接池<br/>default_pool_size=30"]
    Pool --> Db["PostgreSQL<br/>max_connections≈100"]
```

**图表来源**
- [README.md（PgBouncer）:6-12](file://deploy/pgbouncer/README.md#L6-L12)
- [pgbouncer.ini:12-27](file://deploy/pgbouncer/pgbouncer.ini#L12-L27)

### pgbouncer.ini 关键参数说明

`deploy/pgbouncer/pgbouncer.ini` 是事务级池化的基础配置，主要字段含义如下：

| 参数 | 推荐值或来源 | 说明 |
| --- | --- | --- |
| `[databases] *` | `host=127.0.0.1 port=5432` | 通配规则会把所有别名路由到同一台 PostgreSQL；全局库与 `comp_<id>` 均可共用这条规则 |
| `listen_addr` | `0.0.0.0` | 监听全部网络接口 |
| `listen_port` | `6432` | 应用侧连接 PgBouncer 的标准端口 |
| `auth_type` | `scram-sha-256` | 认证协议应与 PostgreSQL 保持一致 |
| `auth_file` | `/etc/pgbouncer/userlist.txt` | 用户清单文件来源 |
| `pool_mode` | `transaction` | 事务级池化：每次事务结束后归还连接；session 模式会长时间占用连接，不应使用 |
| `max_client_conn` | `600` | 允许的最大客户端连接数，可粗略对应峰值在线用户加上冗余 |
| `default_pool_size` | `30` | 每数据库的服务端连接池大小，决定 PG 实际占用的最大会话数 |
| `min_pool_size` | `5` | 空闲时保持的最小连接数，避免冷启动频繁建连接 |
| `reserve_pool_size` | `10` | 预留池容量，用于高优先级任务 |
| `reserve_pool_timeout` | `3` | 从预留池获取连接的等待时间 |
| `server_idle_timeout` | `60` | 服务端连接空闲回收时间 |
| `query_wait_timeout` | `15` | 等待队列超时，池满时快速失败，避免请求长期挂起 |
| `ignore_startup_parameters` | `extra_float_digits` | 忽略 psycopg2 启动参数，避免该参数破坏 PG 兼容性 |
| `application_name_add_host` | `1` | 记录客户端主机信息，便于排查连接来源 |
| `log_connections`、`log_disconnections` | `0` | 默认关闭连接日志以减少开销 |
| `stats_period` | `60` | 统计周期秒数 |

**小节来源**
- [pgbouncer.ini:1-35](file://deploy/pgbouncer/pgbouncer.ini#L1-L35)

### docker-compose.yml 与 userlist.txt 持久化

`deploy/pgbouncer/docker-compose.yml` 使用官方维护的 `edoburu/pgbouncer:latest` 镜像，并通过一系列环境变量控制实例行为：

| 环境变量 | 作用 |
| --- | --- |
| `DB_HOST` | Docker Desktop 场景可用 `host.docker.internal`，Linux 宿主可替换为宿主机 IP 或 Docker 网桥地址 |
| `DB_PORT` | 默认 PostgreSQL 端口 `5432` |
| `DB_USER`、`DB_PASSWORD` | 连接 PG 的管理账号；`DB_PASSWORD` 未设置时启动会报错 |
| `POOL_MODE` | 设为 `transaction` |
| `MAX_CLIENT_CONN`、`DEFAULT_POOL_SIZE`、`MIN_POOL_SIZE`、`RESERVE_POOL_SIZE` | 分别对应 `pgbouncer.ini` 中的客户端上限与服务端池大小 |
| `RESERVE_POOL_TIMEOUT`、`SERVER_IDLE_TIMEOUT`、`QUERY_WAIT_TIMEOUT` | 预留池与等待超时策略 |
| `AUTH_TYPE` | 认证类型设为 `scram-sha-256` |
| `IGNORE_STARTUP_PARAMETERS` | 忽略 `extra_float_digits` |
| `ports` | 将容器内 `6432` 暴露到宿主机，方便本地调试 |

用户清单文件通过 `volumes` 挂载到容器的 `/etc/pgbouncer/userlist.txt`，并以只读方式挂载，保证运行时无法意外修改用户密码或哈希。真实部署前应从 `deploy/pgbouncer/userlist.txt.example` 复制并替换占位哈希。

```mermaid
sequenceDiagram
    participant 运维 as "运维人员"
    participant Docker as "Docker Compose"
    participant Container as "PgBouncer 容器"
    participant ListFile as "userlist.txt"
    participant PG as "PostgreSQL"
    participant App as "Django / Channels"

    运维->>Docker: docker compose up -d
    Docker->>Container: 注入 DB_HOST、DB_PORT、DB_USER、DB_PASSWORD 等环境变量
    Docker->>ListFile: 将 userlist.txt 挂载到 /etc/pgbouncer/userlist.txt
    Container->>Container: 解析 pgbouncer.ini、读取 userlist.txt
    App->>Container: 连接 0.0.0.0:6432
    Container->>PG: 按 default_pool_size 复用后端连接
    Container-->>App: 返回查询结果或池等待超时错误
```

**图表来源**
- [docker-compose.yml:1-24](file://deploy/pgbouncer/docker-compose.yml#L1-L24)
- [userlist.txt.example:1-8](file://deploy/pgbouncer/userlist.txt.example#L1-L8)

**小节来源**
- [docker-compose.yml:1-24](file://deploy/pgbouncer/docker-compose.yml#L1-L24)
- [userlist.txt.example:1-8](file://deploy/pgbouncer/userlist.txt.example#L1-L8)
- [README.md（PgBouncer）:19-40](file://deploy/pgbouncer/README.md#L19-L40)

### Django/Channels 连接串与连接池限制

#### 连接指向 PgBouncer

Django 的全局数据库配置从环境变量读取 `DATABASES_NAME`、`DATABASES_USER`、`DATABASES_PASSWORD`、`DATABASES_HOST`、`DATABASES_PORT`。因此应用侧只需要把 `DATABASES_HOST` 改为 PgBouncer 服务地址，并把 `DATABASES_PORT` 改为 `6432`，即可把「全局库 + 所有 `comp_<id>` 比赛库」的请求转向连接池。

#### `CONN_MAX_AGE`

`databases.py` 默认读取 `DATABASES_CONN_MAX_AGE`，缺省值为 60 秒。注释明确指出：Django 每条线程维护一条连接，`CONN_MAX_AGE > 0` 会让连接随线程数滞留，因此 PostgreSQL `max_connections` 需要至少等于两倍线程数加上余量。即使使用 PgBouncer 的事务级池化，也应当保留连接复用能力，否则每次请求重新握手会带来明显延迟。

#### `DISABLE_SERVER_SIDE_CURSORS`

事务级连接池下，psycopg2 的命名游标在事务结束后的行为不稳定，跨事务继续使用会失效。因此进入 `DATABASES['default']['OPTIONS']` 之前必须显式设置 `DISABLE_SERVER_SIDE_CURSORS`，环境变量名是 `DATABASES_DISABLE_SERVER_SIDE_CURSORS`，默认值解析为 `false`；只有在 PgBouncer 场景下才应设置为 `true`。项目中已通过 `competition_db_config` 克隆全局库配置，因此比赛库连接同步生效。

#### 健康检查与连接超时

配置已开启 `CONN_HEALTH_CHECKS = True`，可在取出连接前先探测，避免复用已被服务端断开的死连接。`connect_timeout`、`keepalives`、`keepalives_idle`、`keepalives_interval`、`keepalives_count` 也在 `OPTIONS` 中声明，帮助及时发现 NAT 或防火墙静默断开导致的空闲连接异常。

```mermaid
flowchart TD
    Start(["应用发起数据库请求"]) --> Env["读取 DATABASES_HOST / PORT"]
    Env --> HostCheck{"是否指向 6432？"}
    HostCheck -->|否| Direct["直连 PostgreSQL"]
    HostCheck -->|是| Bouncer["请求走 PgBouncer"]
    Bouncer --> PoolGet["尝试从事务级池中获取服务端连接"]
    PoolGet --> Ok{"连接可用？"}
    Ok -->|是| Query["执行 SQL"]
    Ok -->|否| Wait["排队等待"]
    Wait --> Timeout{"超过 query_wait_timeout？"}
    Timeout -->|是| Fail["返回池等待超时"]
    Timeout -->|否| GetWait["获取连接并重试"]
    Health["连接健康检查"] --> Query
    Query --> Return["返回结果并归还连接"]
```

**图表来源**
- [databases.py:12-44](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L12-L44)

**小节来源**
- [databases.py:12-44](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L12-L44)
- [README.md（PgBouncer）:31-56](file://deploy/pgbouncer/README.md#L31-L56)

## 架构总览

下图展示应用、PgBouncer 与 PostgreSQL 之间的调用关系，以及与连接池参数的对应位置：

```mermaid
graph TB
    subgraph "应用层"
        WSGI["Waitress<br/>HTTP"]
        ASGI["Daphne<br/>ASGI / WebSocket"]
    end

    subgraph "中间件"
        Backpressure["DatabaseBackpressureMiddleware<br/>DB_MAX_CONCURRENT_REQUESTS_PER_WORKER"]
    end

    subgraph "数据库适配层"
        Settings["settings.DATABASES"]
        Global["全局库"]
        Router["CompetitionDatabaseRouter"]
        Comp["comp_<id> 比赛库"]
    end

    subgraph "连接代理层"
        PGB["PgBouncer<br/>0.0.0.0:6432<br/>pool_mode=transaction"]
    end

    subgraph "PostgreSQL"
        PGMax["max_connections≈100"]
    end

    WSGI --> Backpressure
    ASGI --> Backpressure
    Backpressure --> Settings
    Settings --> Global
    Settings --> Router
    Router --> Comp
    Global --> PGB
    Comp --> PGB
    PGB --> PGMax
```

**图表来源**
- [middleware.py:34-88](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L34-L88)
- [base.py:340-346](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L340-L346)
- [databases.py:45-75](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L45-L75)
- [pgbouncer.ini:12-33](file://deploy/pgbouncer/pgbouncer.ini#L12-L33)

## 关键组件详解

### 连接数计算模型与 DB_MAX_CONCURRENT_REQUESTS 的匹配建议

应用侧对 PostgreSQL 的实际影响可以拆解为三层：

1. 进程内部：`WEB_CONCURRENCY` 控制 worker 数量；
2. 每个 worker 内部：中间件按 `DB_MAX_CONCURRENT_REQUESTS_PER_WORKER` 做信号量限流；
3. PgBouncer 对外：`default_pool_size` 决定 PostgreSQL 实际持有的后端连接上限。

`settings/base.py` 中的关键计算方式是：

- `WEB_CONCURRENCY` 默认 1；
- `DB_MAX_CONCURRENT_REQUESTS` 默认 32；
- `DB_MAX_CONCURRENT_REQUESTS_PER_WORKER` 为全局预算除以 worker 数，并且至少为 1；
- `DB_BACKPRESSURE_TIMEOUT` 决定排队最长等待时间，默认 10 秒；
- 超出排队上限的请求会在 `/api/*` 路径下返回 HTTP 503，并带上 `Retry-After` 头，引导前端退避重试。

`apps/common/middleware.py` 中的 `DatabaseBackpressureMiddleware` 实现了上述逻辑：只对 `/api/` 开头且非 `/api/health` 的请求限速；无法在 `DB_BACKPRESSURE_TIMEOUT` 内获得信号量时立即返回 503；请求响应结束时释放信号量，并使用防御性捕获避免重复释放报错。

```mermaid
flowchart TD
    Request["进入 /api 请求"] --> PathCheck{"路径以 /api 开头？"}
    PathCheck -->|否| NoLimit["放行"]
    PathCheck -->|是| Acquire["尝试获取 DB_MAX_CONCURRENT_REQUESTS_PER_WORKER 信号量"]
    Acquire --> Success{"在超时内获取成功？"}
    Success -->|否| Return503["返回 503 与 Retry-After"]
    Success -->|是| Process["执行业务逻辑"]
    Process --> Release["释放信号量"]
    Release --> Response["返回响应"]
```

**图表来源**
- [middleware.py:34-88](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L34-L88)
- [base.py:340-346](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L340-L346)

容量规划建议如下：

| 关注点 | 建议 |
| --- | --- |
| `max_client_conn` | 可参考峰值在线用户加冗余，PgBouncer README 示例使用 600 |
| `default_pool_size` | 事务级池化下通常取 25–30；有 PgBouncer 后 PostgreSQL `max_connections` 可显著降低 |
| `DB_MAX_CONCURRENT_REQUESTS` | 所有 worker 合计的全局并发预算；示例 `.env.example` 中为 64，默认值是 32 |
| 单实例测试规模 | 8 worker × 8 线程的场景下，有 PgBouncer 时服务端只需约 30–50 个数据库连接 |
| 压测观察指标 | 错误数为 0；P95 不劣化；服务端活动连接稳定在 `default_pool_size` 附近 |

**小节来源**
- [base.py:340-346](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L340-L346)
- [middleware.py:34-88](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L34-L88)
- [README.md（PgBouncer）:42-70](file://deploy/pgbouncer/README.md#L42-L70)
- [开发与运维.md:113-141](file://docs/开发与运维.md#L113-L141)

### 事务级池化带来的功能限制

PgBouncer 的 `pool_mode = transaction` 不是完全透明的数据库通道。事务结束后，PgBouncer 会把服务端连接归还给池，下一个事务可能复用另一条后端连接，因此以下行为不再成立：

- 不能在应用侧写 `SET` 或 `SET SESSION` 后假定它们在所有后续语句中始终有效；
- 会话级 advisory lock 不能跨事务复用；
- 跨事务临时表在连接更换后会失效；
- psycopg2 命名游标如果跨越事务边界，在下一事务可能找不到原命名游标。

项目现有实践对此已有一定兼容设计：

- 合同落账使用 `select_for_update`，属于单次事务内的行级锁定，事务级池化仍可正常工作；
- `DISABLE_SERVER_SIDE_CURSORS` 在 Psycopg2 层面避免使用命名游标特性；
- WebSocket 频道层默认走 PostgreSQL 表的轮询实现，不需要依赖 `LISTEN/NOTIFY` 长连接；若未来引入长连接通知，则需要单独使用 session 池或直接连接。

```mermaid
flowchart TD
    TxStart["事务开始"] --> UseConn["申请 PgBouncer 后端连接"]
    UseConn --> RunSql["执行事务 SQL"]
    RunSql --> CommitOrRollback["提交或回滚"]
    CommitOrRollback --> ReturnConn["连接归还给连接池"]
    ReturnConn --> NextTx["下一事务可能获得其他后端连接"]
    NextTx --> Warn{"存在跨事务状态？"}
    Warn -->|存在| Risk["注意 SET、advisory lock、临时表、命名游标失效风险"]
    Warn -->|不存在| Safe["事务级池化安全使用"]
```

**图表来源**
- [pgbouncer.ini:12-22](file://deploy/pgbouncer/pgbouncer.ini#L12-L22)
- [databases.py:24-32](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L24-L32)
- [README.md（PgBouncer）:58-71](file://deploy/pgbouncer/README.md#L58-L71)

**小节来源**
- [pgbouncer.ini:12-27](file://deploy/pgbouncer/pgbouncer.ini#L12-L27)
- [databases.py:12-44](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L12-L44)
- [README.md（PgBouncer）:58-71](file://deploy/pgbouncer/README.md#L58-L71)

## 依赖关系分析

### 配置与代码的依赖链

```mermaid
graph LR
    Env[".env 环境变量"] --> BaseSettings["settings.base<br/>WEB_CONCURRENCY<br/>DB_MAX_CONCURRENT_REQUESTS"]
    Env --> DbSettings["settings.databases<br/>DATABASES_*"]
    Env --> DeployPg["deploy/pgbouncer<br/>docker-compose.yml 与 pgbouncer.ini"]
    BaseSettings --> Middleware["DatabaseBackpressureMiddleware"]
    DbSettings --> GlobalDb["全局库连接串"]
    DbSettings --> CompDb["comp_&lt;id&gt; 比赛库连接串"]
    GlobalDb --> Pgbouncer["PgBouncer :6432"]
    CompDb --> Pgbouncer
    Pgbouncer --> Postgres["PostgreSQL :5432"]
```

**图表来源**
- [base.py:340-346](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L340-L346)
- [databases.py:12-75](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L12-L75)
- [middleware.py:34-88](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L34-L88)
- [docker-compose.yml:1-24](file://deploy/pgbouncer/docker-compose.yml#L1-L24)
- [pgbouncer.ini:1-35](file://deploy/pgbouncer/pgbouncer.ini#L1-L35)

### 组件耦合评估

- **Django 与 PgBouncer 之间只有连接串耦合**：只要 `DATABASES_HOST` 和 `DATABASES_PORT` 指向 PgBouncer，其余业务代码无需改动。
- **worker 数、信号量与 PgBouncer 池相互约束**：`DB_MAX_CONCURRENT_REQUESTS` 是应用侧第一道限流；`default_pool_size` 是数据库侧第二道限流。两者都过松会导致 PostgreSQL 连接飙升。
- **`readme`、`.ini`、`docker-compose.yml`、`userlist.txt.example` 共同描述同一份部署方案**，变更任一文件都应同步检查其他文件。
- **数据库路由只依赖库名前缀**，`*` 通配规则保证了新旧全局库都能正常转发到同一 PG 实例。

**小节来源**
- [databases.py:45-75](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L45-L75)
- [README.md（PgBouncer）:31-56](file://deploy/pgbouncer/README.md#L31-L56)

## 性能与容量规划

### 连接池调优要点

1. **先稳后端，再放大连接**。生产环境应先根据 `default_pool_size` 调整 PostgreSQL `max_connections`，使连接压力集中在 PgBouncer 一侧，而不是数据库直接被打满。
2. **`query_wait_timeout` 必须小于业务超时**。默认 15 秒，可以在高负载情况下先拒绝慢请求，避免整站请求积压。
3. **`server_idle_timeout` 用于回收空闲连接**。60 秒适合短期空闲较多的场景，可配合 keepalive 判断链路是否存活。
4. **`min_pool_size` 保持最小连接**，能减少冷库冷请求的第一次建连接耗时。
5. **不要使用 session 模式**。项目明确要求 `pool_mode = transaction`，因为 session 模式会让一个客户端连接长期绑定一条服务端连接，失去池化意义。

### 与应用侧并发预算的配合

| 层次 | 配置项 | 职责 |
| --- | --- | --- |
| 应用并发预算 | `DB_MAX_CONCURRENT_REQUESTS` | 所有 worker 合计的数据库并发上限 |
| 进程内信号量 | `DB_MAX_CONCURRENT_REQUESTS_PER_WORKER` | 单个 worker 的信号量上限，按 worker 均分 |
| 排队超时 | `DB_BACKPRESSURE_TIMEOUT` | 超过预算时返回 503，并带 `Retry-After` |
| 连接复用 | `DATABASES_CONN_MAX_AGE` | 连接复用周期，默认 60 秒 |
| 服务端游标开关 | `DATABASES_DISABLE_SERVER_SIDE_CURSORS` | 事务池化应设为 `true` |
| PgBouncer 客户端上限 | `max_client_conn` | 最多接受的客户端 TCP 连接数 |
| PgBouncer 服务端池 | `default_pool_size` | PostgreSQL 实际使用的最大连接数 |
| 后端连接空闲回收 | `server_idle_timeout` | 无活动连接后回收的时间窗口 |
| 池等待超时 | `query_wait_timeout` | 请求在 PgBouncer 侧排队失败前的超时 |

**小节来源**
- [base.py:340-346](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L340-L346)
- [databases.py:20-32](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L20-L32)
- [pgbouncer.ini:16-33](file://deploy/pgbouncer/pgbouncer.ini#L16-L33)
- [README.md（PgBouncer）:42-56](file://deploy/pgbouncer/README.md#L42-L56)

## 故障排查指南

### 认证失败

典型表现是连接 PgBouncer 6432 时提示认证失败。常见原因有三类：

| 原因 | 现象 | 处理方法 |
| --- | --- | --- |
| `userlist.txt` 中是明文但 `auth_type = scram-sha-256` | 首次连接即认证失败 | 将 `userlist.txt` 第二列改为 PostgreSQL 中查出的 SCRAM-SHA-256 哈希 |
| 直接用明文调试但未改认证方式 | 认证协议与实际哈希类型不一致 | 把 `pgbouncer.ini` 和 `docker-compose.yml` 中的认证类型统一改为 `plain` 后再测试 |
| `DB_USER`、`DB_PASSWORD` 或 `auth_file` 路径不一致 | PgBouncer 无法找到用户清单或连接到 PG 失败 | 核对环境变量、`auth_file` 路径以及容器卷挂载 |

`userlist.txt.example` 提供了推荐的写法：从 `pg_authid` 查询 `rolpassword`，拼成 `"用户名" "SCRAM-SHA-256$..."` 格式；`pgbouncer.ini` 指定 `auth_file = /etc/pgbouncer/userlist.txt`，而 `docker-compose.yml` 通过只读卷把 `./userlist.txt` 映射到该路径。这意味着生产环境应以只读挂载防止运行时被误改。

```mermaid
flowchart TD
    AuthFail["连接 PgBouncer 失败"] --> CheckUserList{"检查 userlist.txt 第二列"}
    CheckUserList -->|明文| CheckAuth{"auth_type 是否为 plain？"}
    CheckAuth -->|是| UsePlain["使用明文认证进行测试"]
    CheckAuth -->|否| ChangeAuth["将 auth_type 改为 plain"]
    CheckUserList -->|SCRAM 哈希| CheckHash{"哈希是否来自 pg_authid？"}
    CheckHash -->|否| ReplaceHash["重新导出 SCRAM 哈希"]
    CheckHash -->|是| CheckPath["检查 auth_file 路径与卷挂载"]
    PathOk["路径正确且哈希匹配"] --> Done["认证恢复"]
```

**图表来源**
- [userlist.txt.example:1-8](file://deploy/pgbouncer/userlist.txt.example#L1-L8)
- [pgbouncer.ini:10-13](file://deploy/pgbouncer/pgbouncer.ini#L10-L13)
- [docker-compose.yml:1-24](file://deploy/pgbouncer/docker-compose.yml#L1-L24)

### 连接池耗尽导致 503

当应用并发超过 `DB_MAX_CONCURRENT_REQUESTS`，请求首先由 `DatabaseBackpressureMiddleware` 拦截，返回带有 `Retry-After` 的 503。若 PgBouncer 池也饱和，还可能拿到数据库侧的池等待错误或后端连接不足错误。此时应依次检查：

| 检查点 | 方向 |
| --- | --- |
| 应用信号量 | `DB_MAX_CONCURRENT_REQUESTS` 是否过小，或 worker 增多但没有按比例提高全局预算 |
| 背压超时 | `DB_BACKPRESSURE_TIMEOUT` 是否在大量排队时太短 |
| PgBouncer 池等待 | `query_wait_timeout` 是否过短导致请求还没轮到数据库就失败 |
| PgBouncer 客户端上限 | `max_client_conn` 是否低于并发连接数 |
| PgBouncer 服务端池 | `default_pool_size` 是否无法满足后台任务和 Web 混合负载 |
| PostgreSQL 连接上限 | 有 PgBouncer 后应将 `max_connections` 调整到接近 `default_pool_size × 数据库数量 + 余量` |

**小节来源**
- [middleware.py:52-88](file://BusinessCompetitionManagerWeb/apps/common/middleware.py#L52-L88)
- [base.py:340-346](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L340-L346)
- [pgbouncer.ini:16-27](file://deploy/pgbouncer/pgbouncer.ini#L16-L27)
- [README.md（PgBouncer）:42-70](file://deploy/pgbouncer/README.md#L42-L70)

### 长事务导致池泄漏

在事务级池化下，服务端连接只有在事务结束（提交或回滚）后才归还给连接池。如果某个请求长时间持有事务而未完成，该连接就会一直占用 `default_pool_size` 中的一个名额，表现为“连接池看似被缓慢耗尽”。排查建议包括：

1. 查看 PostgreSQL 活动会话，寻找持续时间长的事务；
2. 检查是否存在跨事务长时间持有的资源，例如外部调用、批量导入、大事务写入；
3. 将长事务拆分为小事务并提交；
4. 确认没有应用把连接挂在 WebSocket 生命周期之外；
5. 结合 `server_idle_timeout` 观察空闲连接是否能在无活动后被回收；
6. 必要时通过 PgBouncer stats 观察活跃连接是否持续接近 `default_pool_size`。

需要注意的是，应用侧的 `DB_MAX_CONCURRENT_REQUESTS` 和 `DB_BACKPRESSURE_TIMEOUT` 主要保护的是**并发请求入口**，并不能阻止单个长事务独占后端连接；后者必须通过代码拆分事务来治理。

### 事务模式下自动回滚警告

事务级池化本身不会自动回滚业务提交；但如果事务内执行了某些只能在特定事务上下文中生效的操作，或者底层连接在事务外被错误复用，可能观察到类似自动回滚或未提交的现象。相关注意点：

- 不要在事务后假设会话级变量、临时表、命名游标仍然有效；
- 关闭服务端游标后，依赖 Django 自行管理的普通游标更安全；
- 对于需要使用 `SET`、`SESSION` 变量的场景，应在每个事务开始前显式重新设置；
- 若后续引入 `LISTEN/NOTIFY` 等需要长会话保持的特性，应避免与事务池混用，改用 session 池或直连。

**小节来源**
- [pgbouncer.ini:12-33](file://deploy/pgbouncer/pgbouncer.ini#L12-L33)
- [databases.py:24-32](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L24-L32)
- [README.md（PgBouncer）:58-71](file://deploy/pgbouncer/README.md#L58-L71)

## 结论

PgBouncer 在本系统中承担客户端连接代理与事务级连接池的职责，目的是让 Django/Channels 的高并发线程模型不会因为 PostgreSQL 每连接开销过高而被压垮。接入的核心动作只有两项：把 `DATABASES_HOST` 与 `DATABASES_PORT` 指向 PgBouncer，并在事务级池化条件下禁用服务端游标。

真正决定系统稳定性的是一组相互约束的参数：应用侧的 `DB_MAX_CONCURRENT_REQUESTS` 和背压超时控制进入数据库的请求速率；PgBouncer 的 `max_client_conn`、`default_pool_size`、`query_wait_timeout`、`server_idle_timeout` 控制连接排队和后端连接生命周期；PostgreSQL 的 `max_connections` 在有 PgBouncer 后可以显著下调。三者应当协同调整，而不能只放大单一侧的上限。

最后，接入事务级池化必须接受其语义限制：禁止跨事务的会话状态、临时表和命名游标，谨慎使用 `SET`/`SET SESSION`。本项目已有的连接复用、健康检查、数据库路由与频道层实现基本兼容事务池；如果未来引入长连接通知机制，则应为其单独选择 session 池或直连。

## 附录：参数对照表

| 类别 | 参数 | 当前文件 | 含义 |
| --- | --- | --- | --- |
| PgBouncer | `listen_addr`、`listen_port` | `pgbouncer.ini` | 监听地址与 6432 端口 |
| PgBouncer | `auth_type`、`auth_file` | `pgbouncer.ini` | SCRAM 认证与用户清单路径 |
| PgBouncer | `pool_mode` | `pgbouncer.ini`、`docker-compose.yml` | 必须为 `transaction` |
| PgBouncer | `max_client_conn` | `pgbouncer.ini`、`docker-compose.yml` | 客户端连接上限 |
| PgBouncer | `default_pool_size` | `pgbouncer.ini`、`docker-compose.yml` | 每数据库服务端连接池 |
| PgBouncer | `min_pool_size` | `pgbouncer.ini`、`docker-compose.yml` | 空闲最小连接 |
| PgBouncer | `reserve_pool_size`、`reserve_pool_timeout` | `pgbouncer.ini`、`docker-compose.yml` | 预留池及超时 |
| PgBouncer | `server_idle_timeout`、`query_wait_timeout` | `pgbouncer.ini`、`docker-compose.yml` | 空闲回收与池等待超时 |
| PgBouncer | `ignore_startup_parameters` | `pgbouncer.ini`、`docker-compose.yml` | 忽略 `extra_float_digits` |
| 用户清单 | 用户名 + SCRAM 哈希 | `userlist.txt.example` | 认证凭据来源 |
| Django | `DATABASES_HOST`、`DATABASES_PORT` | `databases.py` | 切换至 PgBouncer 的入口 |
| Django | `DATABASES_CONN_MAX_AGE` | `databases.py` | 连接复用周期 |
| Django | `DATABASES_DISABLE_SERVER_SIDE_CURSORS` | `databases.py` | 事务池化应设为 `true` |
| 应用 | `DB_MAX_CONCURRENT_REQUESTS` | `base.py` | 所有 worker 的全局并发预算 |
| 应用 | `DB_MAX_CONCURRENT_REQUESTS_PER_WORKER` | `base.py` | 单 worker 信号量额度 |
| 应用 | `DB_BACKPRESSURE_TIMEOUT` | `base.py` | 超过预算时的排队超时 |

**小节来源**
- [pgbouncer.ini:1-35](file://deploy/pgbouncer/pgbouncer.ini#L1-L35)
- [docker-compose.yml:1-24](file://deploy/pgbouncer/docker-compose.yml#L1-L24)
- [userlist.txt.example:1-8](file://deploy/pgbouncer/userlist.txt.example#L1-L8)
- [databases.py:12-44](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L12-L44)
- [base.py:340-346](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L340-L346)