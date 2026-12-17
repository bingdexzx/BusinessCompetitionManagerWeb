# Debian 一键部署与升级

<cite>
**本文引用的文件**
- [install.sh](file://deploy/debian/install.sh)
- [deploy.py](file://deploy/debian/deploy.py)
- [开发运维.md](file://docs/开发与运维.md)
- [bcm.conf](file://deploy/nginx/bcm.conf)
- [.env.example](file://.env.example)
- [pyproject.toml](file://pyproject.toml)
- [package.json](file://BusinessCompetitionManagerWebFrontend/package.json)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细安装流程分析](#详细安装流程分析)
6. [源码升级与回滚](#源码升级与回滚)
7. [1Panel 场景部署要点](#1panel-场景部署要点)
8. [生产环境变量逐项说明](#生产环境变量逐项说明)
9. [依赖关系分析](#依赖关系分析)
10. [性能与容量建议](#性能与容量建议)
11. [故障排查指南](#故障排查指南)
12. [结论](#结论)

## 简介

本文面向在 Debian Linux 上部署和生产维护“商赛辅助办赛系统”的运维人员，覆盖从零开始的一键安装、已存在环境的源码升级、1Panel 面板集成、生产环境参数清单，以及部署失败后的定位方法。

系统由以下关键部分组成：

| 层次 | 职责 | 默认入口 |
| --- | --- | --- |
| Web 静态资源 | 前端构建产物 `dist`，包含 HTML、CSS、JS 与缓存命名资源 | `nginx /`、`/assets/` |
| HTTP API | Django + DRF REST 接口，走 waitress | `127.0.0.1:8000` |
| WebSocket | Channels 实时推送，走 daphne | `127.0.0.1:8001` |
| 数据库 | PostgreSQL；可选 PgBouncer 连接池 | 本地 `5432` 或外部主机 |
| 进程管理 | Debian 使用 systemd 托管服务 `bcm` | `systemctl start bcm` |
| 反向代理 | 系统 nginx 或 1Panel 提供的 nginx | 端口 `80` / `443` |

脚本设计目标是“能自动判断的就自动判断，只问真正需要人决定的”，并以幂等方式保证重复执行安全。

**章节来源**
- [install.sh:1-9](file://deploy/debian/install.sh#L1-L9)
- [开发运维.md:1-20](file://docs/开发与运维.md#L1-L20)

## 项目结构

部署相关代码位于 `deploy/debian`，其中真正的安装与升级逻辑集中在 Python 脚本里，`install.sh` 仅负责以 `root` 身份调用它。Nginx 站点模板位于 `deploy/nginx`，供 systemd 模式导出或由 1Panel 手动导入。

```mermaid
graph TB
    Install["install.sh<br/>Debian 安装入口"] --> Deploy["deploy.py<br/>安装/升级/体检/状态"]
    Deploy --> EnvFile[".env<br/>应用配置"]
    Deploy --> NginxConf["deploy/nginx/bcm.conf<br/>站点反向代理模板"]
    EnvFile --> App["Django 应用"]
    App --> Http["waitress 8000"]
    App --> Ws["daphne 8001"]
    Http --> Pgb["PostgreSQL 直连"]
    Ws --> Pgb
    NginxConf --> Http
    NginxConf --> Ws
```

**图示来源**
- [install.sh:1-9](file://deploy/debian/install.sh#L1-L9)
- [deploy.py:201-260](file://deploy/debian/deploy.py#L201-L260)
- [bcm.conf:1-30](file://deploy/nginx/bcm.conf#L1-L30)

### 安装入口职责

`install.sh` 设置严格错误模式，记录脚本自身所在目录后，立即将全部参数交给同目录下的 `deploy.py`。也就是说：

- 所有真实安装分支在 Python 层实现；
- bash 层只承担权限与环境准备职责；
- 通过脚本参数透传域名、是否自动同意、数据库地址等信息。

因此实际操作的起点是：

```text
sudo bash deploy/debian/install.sh
sudo bash deploy/debian/install.sh --domain bcm.example.com --yes
```

**章节来源**
- [install.sh:1-9](file://deploy/debian/install.sh#L1-L9)

## 核心组件

### 事实探测组件

`deploy.py` 使用一个结构化数据类收集机器现状：

| 字段 | 含义 | 探测方式 |
| --- | --- | --- |
| `debian` | 是否为 Debian 族 | 读取 `/etc/os-release` |
| `root` | 是否以 root 运行 | 用户 ID |
| `onepanel` | 是否存在 1Panel 环境 | 检测 `/opt/1panel` 与 `1pctl` |
| `openresty` | OpenResty 是否可用 | 查找 `openresty` 及 `/usr/local/openresty` |
| `system_nginx` | 系统 nginx 是否可用 | 查找 `nginx` 二进制 |
| `postgres_port` | 本机 5432 是否监听 | TCP 连接探测 |
| `certbot` | Let’s Encrypt 工具是否存在 | 查找 `certbot` |
| `node` | Node.js 是否可用 | 查找 `node` |
| `uv` | uv 包管理器路径 | 查找 `uv` |
| `python` | Python3 解释器路径 | 查找 `python3` |
| `disk_free_gb` | 源码目录可用空间 | `shutil.disk_usage` |
| `memory_gb` | 物理内存 | 解析 `/proc/meminfo` |
| `cpu_count` | CPU 核数 | Python 运行时提供 |
| `local_ip` | 本机公网或主网卡 IP | 路由表、`hostname -I`、`gethostbyname` |

这些事实决定后续步骤：是否需要安装数据库、是否需要关闭已有 OpenResty、是否启用 HTTPS 证书、磁盘和内存是否满足最小要求。

```mermaid
flowchart TD
    Start["启动 detect()"] --> ReadOs["读取 /etc/os-release"]
    ReadOs --> UserCheck["检查操作系统与 root 用户"]
    UserCheck --> PanelCheck{"存在 1Panel？"}
    PanelCheck -->|是| OnePanel["标记 onepanel = true"]
    PanelCheck -->|否| NginxCheck["检查系统 nginx"]
    OnePanel --> ServiceCheck["探测 PostgreSQL、Node.js、uv、certbot"]
    NginxCheck --> ServiceCheck
    ServiceCheck --> Capacity["计算磁盘、内存、CPU、本机 IP"]
    Capacity --> Return["返回 Facts 数据类"]
```

**图示来源**
- [deploy.py:201-260](file://deploy/debian/deploy.py#L201-L260)

### 配置合并组件

配置分为两部分：

1. **命令行参数**：用于安装模式、升级模式、显式覆盖 worker、线程、端口等；
2. **已有 `.env`**：只在升级模式或文件已存在时读取。

升级模式下会优先沿用 `.env` 中的数据库名、用户、密码、主机、端口、`SECRET_KEY`，从而避免重启后登录失效或切换数据库。若未提供新管理员密码且处于非交互模式，脚本会生成随机管理员密码并输出到控制台，以便记录。

**章节来源**
- [deploy.py:261-440](file://deploy/debian/deploy.py#L261-L440)

### 容量推导组件

`_set_capacity` 根据 worker 数、线程数、CPU 与内存计算以下能力边界：

| 目标 | 计算原则 |
| --- | --- |
| `db_max_requests` | 至少等于总线程数 |
| `db_max_connections` | 约 `worker × thread × 2 + 20`，限制在 50 到 500 |
| `shared_buffers` | 约为内存的 25%，限制 128 到 8192 MB |
| `effective_cache_mb` | 约为内存的 60% |
| `maintenance_mem_mb` | 约为内存的 5% |
| `work_mem_mb` | 随线程数增长而收缩，防止单会话内存膨胀 |
| `wal_buffers_mb` | 约为 `shared_buffers` 的 1/32 |
| PgBouncer 客户端上限 | `total_threads × 2 + 50`，限制 100 到 2000 |
| PgBouncer 池大小 | 总线程的一半，限制 10 到 100 |
| PgBouncer 保留池 | 池大小的四分之一以上 |

超过 96 个并发线程时，脚本会把线程数下调到 4 以上，并按 `96 ÷ workers` 推算线程数量，避免过度抢占。

```mermaid
flowchart TD
    Entry["apply_hardware_profile()"] --> CpuMem["读取 CPU 与内存"]
    CpuMem --> DecideWorker["按显式参数或机器规模确定 workers"]
    DecideWorker --> DecideThread["确定 threads"]
    DecideThread --> Clamp["限制最大 96 并发线程"]
    Clamp --> DeriveDb["推导 db_max_requests、max_connections"]
    DeriveDb --> DerivePg["推导 PostgreSQL 内存参数"]
    DerivePg --> DerivePool["推导 PgBouncer 客户端与池"]
    DerivePool --> WriteCfg["写回 Config 对象"]
```

**图示来源**
- [deploy.py:261-360](file://deploy/debian/deploy.py#L261-L360)

### 前置检查组件

`preflight()` 在安装前强制确认以下条件：

| 检查项 | 不满足时的行为 |
| --- | --- |
| Linux 平台 | 在非 Linux 上直接退出 |
| Debian 系统 | 不匹配 `/etc/os-release` 即终止 |
| root 权限 | 没有 root 权限则提示用 `sudo` 执行 |
| 磁盘可用空间 | 少于 2 GB 时终止 |
| 内存小于 1.5 GB | 给出警告但仍继续 |
| 内存较小 | 建议至少 2 GB |

**章节来源**
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)

## 架构总览

从客户端到服务的完整链路如下：

```mermaid
sequenceDiagram
    participant Client as "浏览器或客户端"
    participant Nginx as "Nginx 站点"
    participant Api as "waitress 后端 8000"
    participant Ws as "daphne WebSocket 8001"
    participant Pgb as "PgBouncer"
    participant Db as "PostgreSQL"

    Client->>Nginx: GET /api/... 或访问前端资源
    Nginx->>Api: 转发 /api 请求
    Api->>Pgb: 获取数据库连接
    Pgb->>Db: 转交持久化查询
    Db-->>Pgb: 结果集
    Pgb-->>Api: 数据集
    Api-->>Nginx: JSON 响应
    Nginx-->>Client: API 响应

    Client->>Nginx: ws:// 或 wss:// /ws/...
    Nginx->>Ws: 携带 Upgrade 与 Connection 头
    Ws->>Pgb: 拉取广播事件
    Pgb->>Db: 查询通道层数据
    Db-->>Pgb: 频道事件
    Pgb-->>Ws: 实时消息
    Ws-->>Nginx: WebSocket 帧
    Nginx-->>Client: 实时推送
```

**图示来源**
- [bcm.conf:1-30](file://deploy/nginx/bcm.conf#L1-L30)
- [bcm.conf:60-120](file://deploy/nginx/bcm.conf#L60-L120)
- [deploy.py:201-240](file://deploy/debian/deploy.py#L201-L240)

## 详细安装流程分析

### 安装前提

执行 `install.sh` 之前，应确认：

| 条件 | 说明 |
| --- | --- |
| 操作系统 | Debian 系列；脚本校验 `/etc/os-release` |
| 权限 | 必须为 root，或能 `sudo` 执行 |
| Python | 系统自带 `python3`，脚本直接调用该路径 |
| uv | 推荐存在；不存在时会尝试安装 |
| Node.js | 需要支持 `engines` 要求的版本 |
| 网络 | 需要下载系统依赖、Python 依赖、前端资源；HTTPS 模式还需访问 Let’s Encrypt |
| 端口 | 默认占用 80、443、8000、8001、5432、6432（PgBouncer） |
| 磁盘 | 至少 2 GB 可用空间 |
| 内存 | 少于 1.5 GB 时显示警告，建议至少 2 GB |

Node.js 版本约束由前端工程声明：

- 接受 `^22.18.0` 或 `>=24.12.0`；
- 当前开发文档仍列出 `22.18+` 与 `24.12+` 两个可接受区间；
- 构建类型检查与优化可能消耗较高内存，脚本对类型检查保留了更低最小内存阈值常量，但页面级构建仍以 `node` 行为为准。

Python 层面要求 `>=3.12`，并通过 uv 同步依赖。`pyproject.toml` 声明的依赖包括 Django、Channels、daphne、waitress、psycopg2-binary、csp/cors 等相关库，其中数据库驱动使用 psycopg2-binary，因此部署机器可能需要编译工具链。

**章节来源**
- [install.sh:1-9](file://deploy/debian/install.sh#L1-L9)
- [deploy.py:201-260](file://deploy/debian/deploy.py#L201-L260)
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)
- [.env.example:1-30](file://.env.example#L1-L30)
- [package.json:50-62](file://BusinessCompetitionManagerWebFrontend/package.json#L50-L62)
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

### 安装目录结构与用户隔离策略

| 路径 | 用途 | 权限主体 |
| --- | --- | --- |
| `/opt/bcm` | 应用根目录，由脚本创建 | root 创建、部署后用专用用户运行服务 |
| `.env` | 应用配置文件 | 服务运行用户可读，避免泄露到仓库 |
| `apps`、`plugins_runtime`、`manage.py` | Django 业务与应用边界 | 运行用户有读取权限 |
| `frontend/dist` | Nginx 只读前端产物 | nginx 与运行用户均不得被写入破坏 |
| `systemd service` | 服务注册 | root 管理生命周期 |
| `secret_key`、`DATABASES_PASSWORD` | 凭据 | 应被限制为仅运维和后端服务可见 |

服务进程名称为 `bcm`，用户名也是 `bcm`。这样做的收益是：

1. 普通登录账号无法直接控制 systemd 服务；
2. `chmod` 和 chown 可以单独锁定 `/opt/bcm`；
3. 多个项目并存时，文件系统与日志路径不会互相覆盖；
4. `journalctl`、`ps`、审计日志容易按进程和用户筛选。

**章节来源**
- [deploy.py:30-40](file://deploy/debian/deploy.py#L30-L40)
- [deploy.py:360-440](file://deploy/debian/deploy.py#L360-L440)

### 安装与迁移流程

安装流程并非只是复制代码，而是依次完成：

1. **事实探测**：识别 Debian、root、1Panel、OpenResty、系统 nginx、PostgreSQL、Node.js、uv、磁盘与内存。
2. **前置校验**：拒绝在不符合最低要求的机器上继续。
3. **`.env` 读取与合并**：升级复用旧配置，全新安装生成新密钥和数据库连接。
4. **数据库模式选择**：
   - `local`：本机安装 PostgreSQL，必要时调整 `ALTER SYSTEM` 参数；
   - `existing`：接入已有数据库；
   - `auto`：检测到 5432 端口监听时优先复用。
5. **PgBouncer**：默认启动本地 PGbouncer 作为应用连接池。
6. **数据库迁移**：先跑全局库迁移，再处理每场比赛独立库。
7. **前端构建**：若开启则执行类型检查和构建。
8. **缓存整理**：序列化与冷启动缓存。
9. **Nginx 站点配置导出**：写入系统 nginx 配置或仅提供 1Panel 所需片段。
10. **TLS**：域名模式下自动申请 Let’s Encrypt 证书，纯 IP 模式不使用 HTTPS。
11. **防火墙**：可选择放行 SSH、HTTP、HTTPS。
12. **systemd 服务注册与启停**：把后端 API、WebSocket、任务消费进程纳入 `bcm` 服务统一管理。
13. **管理员账号**：首次创建超级管理员，并在必要时重置。

```mermaid
flowchart TD
    Pre["前置检查"] --> Mode{"mode 是否为 upgrade"}
    Mode -->|否| Gather["交互式或 --yes 收集配置"]
    Mode -->|是| ReadEnv["读取已有 .env 并合并配置"]
    Gather --> DBMode["决定 local/existing/auto 数据库模式"]
    ReadEnv --> Capacity["按 worker 与线程推导连接参数"]
    DBMode --> Capacity
    Capacity --> MigrateDb["迁移全局库与比赛库"]
    MigrateDb --> Build["构建前端静态资源"]
    Build --> Cache["生成缓存与元数据"]
    Cache --> Nginx["导出或清理 Nginx 站点配置"]
    Nginx --> Service["注册并重启 systemd bcm 服务"]
    Service --> Admin["初始化或重置管理员账号"]
    Admin --> Finish["输出健康检查地址"]
```

**图示来源**
- [deploy.py:520-580](file://deploy/debian/deploy.py#L520-L580)
- [deploy.py:300-440](file://deploy/debian/deploy.py#L300-L440)

### 数据库迁移注意事项

全局库是账号、学校、比赛元数据、队伍、设备、插件注册表、上传索引与系统配置等基础数据；每场比赛还有独立的 `comp_<id>` 数据库。这意味着：

- 全局迁移失败时不应继续上线；
- 迁移完成后仍需确保比赛库也已完成更新；
- 已有比赛库的迁移应由脚本或专门的跨库迁移命令统一执行；
- 数据库事务、连接超时和 `DB_MAX_CONCURRENT_REQUESTS` 会影响长耗时迁移。

文档中还给出常用命令参考：

| 操作 | 命令 |
| --- | --- |
| 全局库迁移 | `manage.py migrate` |
| 已有比赛库迁移 | `python scripts/migrate_competition_dbs.py` |
| 新建比赛库 | `manage.py provision_competition_db` |
| 归档比赛库 | `manage.py archive_competition --cid <id> --yes` |

**章节来源**
- [开发运维.md:60-90](file://docs/开发与运维.md#L60-L90)
- [开发运维.md:120-140](file://docs/开发与运维.md#L120-L140)

### 服务注册与启停

脚本把服务统一命名为 `bcm`，包含 HTTP API、WebSocket、后台任务。常见 systemd 命令如下：

| 操作 | 命令 |
| --- | --- |
| 查看运行状态 | `systemctl status bcm` |
| 启动服务 | `systemctl start bcm` |
| 停止服务 | `systemctl stop bcm` |
| 重启服务 | `systemctl restart bcm` |
| 开机自启 | `systemctl enable bcm` |
| 查看最近日志 | `journalctl -u bcm -f` |
| 查看某段时间日志 | `journalctl -u bcm --since '1 hour ago'` |

生产建议：

- 升级后再 `restart`，使新版本 Python 包与配置生效；
- 观察 `health` 端点确认数据库与健康指标正常；
- 不要频繁 kill -9 进程，改用 systemd 命令，否则会丢失进程退出码和日志。

**章节来源**
- [deploy.py:30-40](file://deploy/debian/deploy.py#L30-L40)
- [开发运维.md:120-160](file://docs/开发与运维.md#L120-L160)

## 源码升级与回滚

### 升级前的必要备份

生产升级前至少准备：

1. **`.env` 备份**：包含 `SECRET_KEY`、数据库主机、用户、密码、`ALLOWED_HOSTS`；
2. **数据库逻辑备份**：建议使用 `manage.py export_data`，或在应用层配合 `pg_dump`；
3. **媒体文件和比赛包**：如有自定义存储，需额外保留；
4. **旧版源码压缩包**：便于快速切回。

升级模式会尝试从现有 `.env` 恢复数据库信息和 `SECRET_KEY`；若找不到 `.env`，则明确提示缺少该文件，避免误用新密钥导致所有令牌失效。

**章节来源**
- [deploy.py:360-420](file://deploy/debian/deploy.py#L360-L420)

### 同步代码流程与残留文件清理策略

部署进入 `sync_code()` 阶段后，会用 `rsync -a --delete` 把源码目录内容同步到服务器上的 `$APP_DIR`（默认 `/opt/bcm`）。这一阶段有三个关键点：

1. **递归复制而不改变时间戳语义以外的属性**：`-a` 保证目录结构、符号链接、属主/属组、修改时间与权限尽量保持一致。
2. **自动删除服务器上多出的文件**：`--delete` 会让 rsync 以“源码目录为权威源”的方式进行增量同步——一旦目标目录下出现源码仓库中已经不存在的文件或目录，就会被删除。这是本次升级中最影响生产行为的变更。
3. **排除了构建产物与运行时数据**：通过 `--exclude` 逐个跳过不需要覆盖的文件或目录，详见下表。

#### rsync 排除目录清单

| 排除模式 | 作用范围 | 为什么不能删 |
| --- | --- | --- |
| `.git`、`.gitignore` | 源码根 | 部署脚本本身不是 Git 工作树的一部分 |
| `.venv` | 源码根虚拟环境 | 服务端有自己的 `.bootstrap` 与 uv venv，不应覆盖本地调试环境 |
| `node_modules` | 源码根 | 前端依赖由 CI 构建，服务端不安装 Node 运行时 |
| `__pycache__`、`.ruff_cache` | Python 缓存 | 属于构建期产物，重建更安全 |
| `BusinessCompetitionManagerWebFrontend/dist` | 前端构建产物 | 由部署阶段的类型检查与构建重新生成 |
| `BusinessCompetitionManagerWebFrontend/node_modules` | 前端依赖 | 同上 |
| `BusinessCompetitionManagerWeb/media/uploads` | 用户上传文件 | 运行态数据，由挂载或外部存储接管 |
| `BusinessCompetitionManagerWeb/media/packages` | 上传的比赛包 | 比赛业务资产 |
| `BusinessCompetitionManagerWeb/media/map_backgrounds` | 地图背景图 | 运维自行替换的运行资产 |
| `BusinessCompetitionManagerWeb/media/messages` | 站内消息文件 | 运行态数据 |
| `BusinessCompetitionManagerWeb/media/plugins` | 插件运行包 | 运行态插件，卸载与热更新由业务控制 |
| `BusinessCompetitionManagerWeb/media/.tmp` | 中间临时目录 | 迁移/批量写入期间暂存数据 |
| `/logs` | 应用日志 | 由 journald 或上层采集 |
| `/reports` | 导出报表 | 人工产出 |
| `/backup` | 手工备份 | 运维快照目录 |
| `/.env` | 应用配置 | 已在同步后由配置合并阶段决定是否覆写 |
| `/.bootstrap` | 脚本创建的 venv 与引导产物 | uv、pip 与后续依赖由独立流程管理 |

> 风险提醒：`rsync --delete` 的目标是以**源码仓库**为唯一真相源，任何不在仓库中的文件或目录都可能在下次同步时被清掉。因此凡是“部署后追加但又不想放进仓库”的数据，都必须加入排除列表；新增项要评估是否属于运行态文件。例如 `BusinessCompetitionManagerWeb/media/plugins` 就是这类文件，否则插件运行包会在每次升级后消失，WebSocket 通道层和后续加载逻辑都会找不到对应内容。

#### 同步完整性校验

同步完成后，脚本会检查 `BusinessCompetitionManagerWeb/manage.py` 与 `BusinessCompetitionManagerWeb/apps/global_/logs/__init__.py` 是否存在；只要有一个缺失就会中止升级，报错信息会列出具体缺少的文件。这条守卫避免“只覆盖了部分目录”、“rsync 中途失败”或“相对路径偏移”导致的半成功升级。

```mermaid
flowchart TD
    Start["部署到 $APP_DIR"] --> CheckSame{"安装目录=源码目录?"}
    CheckSame -->|是| Skip["跳过 rsync，直接使用源码"]
    CheckSame -->|否| Rsync["rsync -a --delete 带排除清单"]
    Rsync --> Missing{"必需文件都存在?"}
    Missing -->|否| Abort["die() 报告缺失文件并中止"]
    Missing -->|是| Ok["UI.ok：代码已同步"]
    Ok --> KeepRuntime["保留 .env、media、bootstrap 等排除目录"]
```

**图示来源**
- [deploy.py:695-740](file://deploy/debian/deploy.py#L695-L740)

### 滚动更新建议

推荐流程为：

```mermaid
flowchart TD
    BackupEnv["备份 .env 与数据库"] --> StopNew["保持旧版本仍在线"]
    StopNew --> PullOld["暂停新代码接收流量"]
    PullOld --> SyncCode["rsync 同步代码（含 --delete 清理）"]
    SyncCode --> Migrate["先执行数据库迁移"]
    Migrate --> VerifySchema["验证全局库与比赛库 schema"]
    VerifySchema --> Build["构建前端与缓存"]
    Build --> Rollout["逐步重启 bcm 服务"]
    Rollout --> Health["轮询 /api/health"]
    Health --> Ready{"健康检查通过？"}
    Ready -->|是| RestoreTraffic["恢复完整流量"]
    Ready -->|否| Rollback["切换到备份源码或回滚迁移"]
```

关键点在于：**数据库迁移必须先于新老版本混合运行**。如果新旧版本共享同一 schema，迁移顺序必须向下兼容；如果不兼容，则必须在无写业务窗口内执行，或使用双写过渡方案。

由于同步阶段会清理目标目录中的残留文件，建议在升级前先做一次全量备份，尤其注意：

- 已卸载的应用目录、旧迁移文件会被一并移除；
- 若曾手动放入过除 `.env`、`media`、`logs`、`reports`、`backup` 之外的其他运行文件，应提前确认其是否仍在源码或排除清单中；
- `/.bootstrap` 是部署内部使用的 Python 虚拟环境与引导产物，升级时也会被重新创建，无需手工保留。

### 回滚策略

| 风险 | 回滚措施 |
| --- | --- |
| 前端构建失败 | 保留上一个成功发布的 `frontend/dist`，重新部署旧版本 |
| Python 依赖冲突 | 回到上次 `uv lock` 与源码快照 |
| 管理员无法登录 | 使用已有 `SECRET_KEY` 和数据库，再重置管理员密码 |
| 数据库迁移后报错 | 恢复数据库备份并恢复到旧 schema |
| TLS 证书异常 | 回退到明文 HTTP，修复证书后再切回 HTTPS |
| Nginx 配置损坏 | 先用系统默认配置恢复 80 端口，再编辑站点文件 |
| rsync --delete 清掉了手工放置的文件 | 从 `/backup` 恢复，并把需要保留的路径加入 `RSYNC_EXCLUDES` |

回滚时应优先恢复**数据库和 `.env`**，其次恢复前端 `dist`，最后才替换 Python 源代码，因为后端代码通常更晚参与发布。

**章节来源**
- [deploy.py:360-420](file://deploy/debian/deploy.py#L360-L420)
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)
- [deploy.py:695-740](file://deploy/debian/deploy.py#L695-L740)

## 1Panel 场景部署要点

当服务器已由 1Panel 提供 PostgreSQL 和 Nginx 时，应避免重复安装，让面板接管网络面和数据库面。

### 模式差异

| 部署模式 | 安装行为 | 适用场景 |
| --- | --- | --- |
| `--nginx-mode system` | 写入系统 nginx 配置；80 被占用时可能停掉 OpenResty | 单机独占、希望脚本管理 nginx |
| `--nginx-mode manual` | 只导出站点配置或跳过自动化 nginx 管理 | 1Panel 手工导入站点 |
| `--db-mode existing` | 不安装 PostgreSQL，仅连接已有库 | 1Panel 已创建数据库 |
| `--no-pgbouncer` | 跳过自动启动 PgBouncer | 已在面板中管理数据库连接池 |

### 端口暴露规则

1Panel 中需要开放的典型端口：

| 端口 | 用途 | 说明 |
| --- | --- | --- |
| `80` | HTTP | 站点入口 |
| `443` | HTTPS | 建议通过面板签发证书 |
| `8000` | Django API | 仅 `127.0.0.1` 暴露给 nginx |
| `8001` | WebSocket | 仅 `127.0.0.1` 暴露给 nginx |
| `5432` | PostgreSQL | 一般不建议对外暴露 |
| `6432` | PgBouncer | 仅在自建连接池时使用 |

Nginx 配置中的 upstream 指向 `127.0.0.1:8000` 与 `127.0.0.1:8001`，这是反向代理模式的标配，避免把 Python 进程直接放在外网。

**章节来源**
- [bcm.conf:1-20](file://deploy/nginx/bcm.conf#L1-L20)
- [bcm.conf:31-58](file://deploy/nginx/bcm.conf#L31-L58)

### 反向代理与 HTTPS

Nginx 的配置要点包括：

1. **静态资源**：`root` 指向 `frontend/dist`；
2. **SPA 回退**：`try_files` 最终落到 `index.html`；
3. **API 代理**：`proxy_pass http://bcm_http`，并透传 `Host`、`X-Real-IP`、`X-Forwarded-For`、`X-Forwarded-Proto`；
4. **WebSocket 升级**：使用 `map` 和 `$http_upgrade`，同时设置 `Upgrade`、`Connection`、长连接超时；
5. **上传限流**：`client_max_body_size` 应与 `.env` 的 `UPLOAD_MAX_BYTES`、`PACKAGE_MAX_BYTES` 对齐；
6. **安全响应头**：禁止 MIME 嗅探、禁止 iframe 点击劫持、限制引用策略；
7. **HTTPS 段**：启用前需先通过 certbot 或 1Panel 签发证书。

**章节来源**
- [bcm.conf:1-125](file://deploy/nginx/bcm.conf#L1-L125)

### Gunicorn、Supervisor、Daphne 集成差异

本项目默认使用：

- **waitress** 承载 HTTP API；
- **daphne** 承载 WebSocket；
- **systemd** 作为进程管理。

若替换为 1Panel 或其他环境常见组合，需要注意：

| 组件 | 作用 | 迁移注意 |
| --- | --- | --- |
| Gunicorn | 替代 waitress 托管 HTTP | 需传入正确 ASGI/WSGI 入口与 worker 数；不原生提供 Daphne WebSocket |
| Supervisor | 替代 systemd 管理进程 | 日志采集从 journald 改为 Supervisor ownlog 或 stdout/stderr |
| Uvicorn/Gunicorn + Daphne | 多进程 ASGI 方案 | 通道层必须仍能通信；生产推荐使用 `channels_redis` 或与 django channels postgres 一致的连接域 |
| Daphne | 原 WebSocket 网关 | 保留时仍需 nginx 发 `Upgrade` 头 |

如果使用 1Panel 的应用管理功能，建议：

- 把 8000 和 8001 都加入健康检查；
- 通过面板挂载日志路径；
- 不在面板再次安装与脚本同一路径的 Python 虚拟环境，造成包隔离不一致；
- 在面板只管理端口、SSL、反向代理，不重复修改 systemd 配置。

### 日志采集路径

| 日志来源 | 常见路径或采集入口 |
| --- | --- |
| systemd | `journalctl -u bcm` |
| Nginx 错误日志 | `/var/log/nginx/bcm.error.log` 或发行版默认日志目录 |
| Nginx 访问日志 | 由上层 `nginx.conf` 的 log_format 控制；WebSocket 访问日志已关闭，避免 token 入库 |
| Python 应用 | 由 Django LOGGING 与异步日志配置输出到 journald 或日志文件 |
| PostgreSQL | 由 PostgreSQL 主配置和 1Panel 数据库实例日志收集 |
| PgBouncer | 面板或独立进程的 stderr/log 文件 |

若日志分散在 journald、nginx、Django、PostgreSQL 四套位置，建议：

1. 先把 `bcm` 日志集中到 journald；
2. 再用 1Panel 日志收集聚合；
3. 对慢请求、认证失败、数据库连接失败三类问题单独建立告警。

**章节来源**
- [bcm.conf:20-125](file://deploy/nginx/bcm.conf#L20-L125)
- [开发运维.md:1-20](file://docs/开发与运维.md#L1-L20)
- [.env.example:240-278](file://.env.example#L240-L278)

## 生产环境变量逐项说明

以下说明基于示例环境配置与部署脚本读取逻辑。值一律写在 `.env` 中，字符串建议加单引号。

### 应用基础

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `APP_VERSION` | `1.0.0` | 仅展示、健康检查和更新日志比对，不参与业务逻辑 |
| `DEBUG` | `false` | 生产必须为 `false`，否则会放宽 `ALLOWED_HOSTS`、返回堆栈并可能自动服务静态文件 |
| `SECRET_KEY` | 由 `gen_token(48)` 生成 | ≥32 字符随机串；为空、过短或以不安全前缀开头时服务启动失败；轮换会使已登录用户失效 |

### 数据库连接

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `DATABASES_NAME` | `business_competition_manager` | 全局库名；比赛库名由内部规则自动生成 |
| `DATABASES_USER` | `postgres` | 生产应使用受限账号而非超级用户 |
| `DATABASES_PASSWORD` | 空 | 含特殊字符必须加引号 |
| `DATABASES_HOST` | `localhost` | 使用 PgBouncer 时指向其监听地址 |
| `DATABASES_PORT` | `5432` | PgBouncer 一般为 `6432` |
| `DATABASES_CONN_MAX_AGE` | `60` | >0 开启长连接复用；过低会导致频繁建连，过高需注意 PostgreSQL 会话资源 |
| `DATABASES_CONNECT_TIMEOUT` | `5` | 降低慢数据库导致的请求堆积 |
| `DATABASES_DISABLE_SERVER_SIDE_CURSORS` | `false` | 使用 PgBouncer transaction pooling 时应设为 `true` |

### 域名与安全响应头

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | 生产必须填入域名或 IP；调试下允许 `*` 会带来安全风险 |
| `CORS_ALLOWED_ORIGINS` | 开发端口来源 | 必须带协议与端口，不能写 `*` |
| `CSRF_TRUSTED_ORIGINS` | 空 | 仅 HTTPS 独立域名部署需要 |
| `X_FRAME_OPTIONS` | `DENY` | 防点击劫持 |
| `SECURE_REFERRER_POLICY` | `same-origin` | 建议保持同源 |
| `SECURE_SSL_REDIRECT` | `false` | 仅 HTTPS 稳定后再启用 |
| `SECURE_HSTS_SECONDS` | `0` | 初期用小值，逐步增大后再关闭 |
| `SECURE_HSTS_PRELOAD` | `false` | 全站 HTTPS 稳定后再提交预加载列表 |
| `TRUST_X_FORWARDED_FOR` | `false` | 仅在自有反向代理环境下开启，否则可能被伪造绕过限流 |
| `TRUST_X_FORWARDED_PROTO` | `false` | Nginx 终止 TLS 时才开 |
| `SESSION_COOKIE_SECURE` | 非 DEBUG 时 `true` | HTTPS 部署保持开启 |
| `CSRF_COOKIE_SECURE` | 非 DEBUG 时 `true` | HTTPS 部署保持开启 |

### 进程与数据库并发

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `WEB_CONCURRENCY` | `4` | waitfork 模型 worker 数；部署脚本会以命令行覆盖 |
| `PG_MAX_CONNECTIONS` | `100` | 直连数据库时按总线程预算调整 |
| `PG_SHARED_BUFFERS_MB` | `256` | 建议约为内存的 25% |
| `PG_EFFECTIVE_CACHE_MB` | `1024` | 建议约为内存的 60% |
| `PG_WORK_MEM_MB` | `8` | 复杂查询时谨慎调大 |
| `DB_MAX_CONCURRENT_REQUESTS` | `64` | 超出后排队，防止打满连接 |
| `DB_BACKPRESSURE_TIMEOUT` | `10` | 超时会返回 503 和重试时机，避免雪崩 |

### 通道层与缓存

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `CHANNEL_LAYER_BACKEND` | `postgres` | 零新增中间件，适合默认部署；Redis 环境需填 `redis` 及 `REDIS_URL` |
| `CHANNEL_POLL_INTERVAL` | `0.1` | 推送延迟不超过该秒数 |
| `CACHE_DEFAULT_TIMEOUT` | `300` | 单个缓存未指定 TTL 时使用 |
| `CACHE_TTL_CONTRACT_TYPES` | `600` | 类型 schema 缓存较重 |
| `CACHE_TTL_COMPANY_LIST` | `15` | 公司变更时失效 |
| `CACHE_TTL_BASEDATA` | `20` | 基础数据写操作后失效 |
| `CACHE_TTL_INDUSTRY_FIELDS` | `60` | 导入比赛包后失效 |

### 登录限流、日志与网络日志

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `LOGIN_FAIL_LIMIT` | `10` | 单位时间内失败次数上限 |
| `LOGIN_FAIL_WINDOW_SECONDS` | `300` | 失败计数窗口 |
| `LOGIN_LOCK_SECONDS` | `900` | 触发后锁定时长 |
| `LOG_DIGEST_MAX_LENGTH` | `2000` | 日志体积与性能平衡点 |
| `NETWORK_LOG_ASYNC` | `1` | 默认异步批量；队列满时同步兜底 |

安全总结：

- 生产必须关闭 `DEBUG`；
- `SECRET_KEY` 不能硬编码进镜像或仓库；
- `ALLOWED_HOSTS` 必须显式填写；
- 非自有反向代理环境下不要信任 `X-Forwarded-For`；
- CSRF 和 Cookie Secure 应在 HTTPS 环境开启；
- HSTS 应先小后大，避免用户被强制锁死在 HTTPS。

**章节来源**
- [.env.example:1-278](file://.env.example#L1-L278)
- [deploy.py:400-470](file://deploy/debian/deploy.py#L400-L470)
- [deploy.py:470-550](file://deploy/debian/deploy.py#L470-L550)

## 依赖关系分析

### 运行时依赖

Python 依赖由 uv 和 `pyproject.toml` 共同决定，主要包括：

- Django、DRF、SimpleJWT；
- Channels 与 daphne；
- waitress；
- psycopg2-binary；
- python-dotenv；
- openpyxl、pyshp、pyyaml。

前端依赖由 `BusinessCompetitionManagerWebFrontend/package.json` 声明，包括 Vue、Vite、element-plus、ECharts、Pinia、Vue Router、Konva、TypeScript、oxlint、ESLint 与 Playwright 测试工具。

```mermaid
graph LR
    PyProject["pyproject.toml"] --> Django["Django / DRF / JWT"]
    PyProject --> Channels["Channels / Daphne"]
    PyProject --> Waitress["waitress"]
    PyProject --> Psycopg["psycopg2-binary"]
    PyProject --> Dotenv["python-dotenv"]
    FrontPkg["Frontend package.json"] --> Vue["Vue / Vite / Element Plus"]
    FrontPkg --> Tools["TypeScript / ESLint / Oxlint / Vitest"]
    EnvFile[".env"] --> Django
    Deploy["deploy.py"] --> PyProject
    Deploy --> FrontPkg
```

**图示来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)
- [package.json:1-62](file://BusinessCompetitionManagerWebFrontend/package.json#L1-L62)
- [deploy.py:30-40](file://deploy/debian/deploy.py#L30-L40)

### 部署脚本内部依赖

```mermaid
classDiagram
    class 事实探测 {
        +debian bool
        +root bool
        +onepanel bool
        +postgres_port bool
        +node bool
        +uv str
        +python str
        +disk_free_gb float
        +memory_gb float
        +cpu_count int
        +local_ip str
    }
    class 配置对象 {
        +mode str
        +db_mode str
        +workers int
        +threads int
        +db_max_connections int
        +secret_key str
        +nginx_mode str
        +tls bool
    }
    class 容量推导 {
        +_set_capacity(config, workers, threads) void
        +apply_hardware_profile(config, args) void
    }
    class 前置检查 {
        +preflight(config) void
    }
    class 配置收集 {
        +collect(args, facts, env_path) Config
        +read_env(path) dict
        +gen_token(length) string
    }
    配置收集 --> 事实探测 : "读取系统与路径信息"
    容量推导 --> 配置对象 : "写入并发与内存参数"
    前置检查 --> 事实探测 : "使用检测结果"
    配置收集 --> 容量推导 : "根据机器推导默认参数"
```

**图示来源**
- [deploy.py:201-440](file://deploy/debian/deploy.py#L201-L440)
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)

## 性能与容量建议

### 连接预算

数据库连接压力主要来自三处：

1. Django worker 请求路径；
2. WebSocket 长连接；
3. 后台任务和迁移。

脚本的经验算法是：

- 全局并发请求上限至少大于 `workers ×<docs>
# Debian 一键部署与升级

<cite>
**本文引用的文件**
- [install.sh](file://deploy/debian/install.sh)
- [deploy.py](file://deploy/debian/deploy.py)
- [开发运维.md](file://docs/开发与运维.md)
- [bcm.conf](file://deploy/nginx/bcm.conf)
- [.env.example](file://.env.example)
- [pyproject.toml](file://pyproject.toml)
- [package.json](file://BusinessCompetitionManagerWebFrontend/package.json)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细安装流程分析](#详细安装流程分析)
6. [源码升级与回滚](#源码升级与回滚)
7. [1Panel 场景部署要点](#1panel-场景部署要点)
8. [生产环境变量逐项说明](#生产环境变量逐项说明)
9. [依赖关系分析](#依赖关系分析)
10. [性能与容量建议](#性能与容量建议)
11. [故障排查指南](#故障排查指南)
12. [结论](#结论)

## 简介

本文面向在 Debian Linux 上部署和生产维护“商赛辅助办赛系统”的运维人员，覆盖从零开始的一键安装、已存在环境的源码升级、1Panel 面板集成、生产环境参数清单，以及部署失败后的定位方法。

系统由以下关键部分组成：

| 层次 | 职责 | 默认入口 |
| --- | --- | --- |
| Web 静态资源 | 前端构建产物 `dist`，包含 HTML、CSS、JS 与缓存命名资源 | `nginx /`、`/assets/` |
| HTTP API | Django + DRF REST 接口，走 waitress | `127.0.0.1:8000` |
| WebSocket | Channels 实时推送，走 daphne | `127.0.0.1:8001` |
| 数据库 | PostgreSQL；可选 PgBouncer 连接池 | 本地 `5432` 或外部主机 |
| 进程管理 | Debian 使用 systemd 托管服务 `bcm` | `systemctl start bcm` |
| 反向代理 | 系统 nginx 或 1Panel 提供的 nginx | 端口 `80` / `443` |

脚本设计目标是“能自动判断的就自动判断，只问真正需要人决定的”，并以幂等方式保证重复执行安全。

**章节来源**
- [install.sh:1-9](file://deploy/debian/install.sh#L1-L9)
- [开发运维.md:1-20](file://docs/开发与运维.md#L1-L20)

## 项目结构

部署相关代码位于 `deploy/debian`，其中真正的安装与升级逻辑集中在 Python 脚本里，`install.sh` 仅负责以 `root` 身份调用它。Nginx 站点模板位于 `deploy/nginx`，供 systemd 模式导出或由 1Panel 手动导入。

```mermaid
graph TB
    Install["install.sh<br/>Debian 安装入口"] --> Deploy["deploy.py<br/>安装/升级/体检/状态"]
    Deploy --> EnvFile[".env<br/>应用配置"]
    Deploy --> NginxConf["deploy/nginx/bcm.conf<br/>站点反向代理模板"]
    EnvFile --> App["Django 应用"]
    App --> Http["waitress 8000"]
    App --> Ws["daphne 8001"]
    Http --> Pgb["PostgreSQL 直连"]
    Ws --> Pgb
    NginxConf --> Http
    NginxConf --> Ws
```

**图示来源**
- [install.sh:1-9](file://deploy/debian/install.sh#L1-L9)
- [deploy.py:201-260](file://deploy/debian/deploy.py#L201-L260)
- [bcm.conf:1-30](file://deploy/nginx/bcm.conf#L1-L30)

### 安装入口职责

`install.sh` 设置严格错误模式，记录脚本自身所在目录后，立即将全部参数交给同目录下的 `deploy.py`。也就是说：

- 所有真实安装分支在 Python 层实现；
- bash 层只承担权限与环境准备职责；
- 通过脚本参数透传域名、是否自动同意、数据库地址等信息。

因此实际操作的起点是：

```text
sudo bash deploy/debian/install.sh
sudo bash deploy/debian/install.sh --domain bcm.example.com --yes
```

**章节来源**
- [install.sh:1-9](file://deploy/debian/install.sh#L1-L9)

## 核心组件

### 事实探测组件

`deploy.py` 使用一个结构化数据类收集机器现状：

| 字段 | 含义 | 探测方式 |
| --- | --- | --- |
| `debian` | 是否为 Debian 族 | 读取 `/etc/os-release` |
| `root` | 是否以 root 运行 | 用户 ID |
| `onepanel` | 是否存在 1Panel 环境 | 检测 `/opt/1panel` 与 `1pctl` |
| `openresty` | OpenResty 是否可用 | 查找 `openresty` 及 `/usr/local/openresty` |
| `system_nginx` | 系统 nginx 是否可用 | 查找 `nginx` 二进制 |
| `postgres_port` | 本机 5432 是否监听 | TCP 连接探测 |
| `certbot` | Let’s Encrypt 工具是否存在 | 查找 `certbot` |
| `node` | Node.js 是否可用 | 查找 `node` |
| `uv` | uv 包管理器路径 | 查找 `uv` |
| `python` | Python3 解释器路径 | 查找 `python3` |
| `disk_free_gb` | 源码目录可用空间 | `shutil.disk_usage` |
| `memory_gb` | 物理内存 | 解析 `/proc/meminfo` |
| `cpu_count` | CPU 核数 | Python 运行时提供 |
| `local_ip` | 本机公网或主网卡 IP | 路由表、`hostname -I`、`gethostbyname` |

这些事实决定后续步骤：是否需要安装数据库、是否需要关闭已有 OpenResty、是否启用 HTTPS 证书、磁盘和内存是否满足最小要求。

```mermaid
flowchart TD
    Start["启动 detect()"] --> ReadOs["读取 /etc/os-release"]
    ReadOs --> UserCheck["检查操作系统与 root 用户"]
    UserCheck --> PanelCheck{"存在 1Panel？"}
    PanelCheck -->|是| OnePanel["标记 onepanel = true"]
    PanelCheck -->|否| NginxCheck["检查系统 nginx"]
    OnePanel --> ServiceCheck["探测 PostgreSQL、Node.js、uv、certbot"]
    NginxCheck --> ServiceCheck
    ServiceCheck --> Capacity["计算磁盘、内存、CPU、本机 IP"]
    Capacity --> Return["返回 Facts 数据类"]
```

**图示来源**
- [deploy.py:201-260](file://deploy/debian/deploy.py#L201-L260)

### 配置合并组件

配置分为两部分：

1. **命令行参数**：用于安装模式、升级模式、显式覆盖 worker、线程、端口等；
2. **已有 `.env`**：只在升级模式或文件已存在时读取。

升级模式下会优先沿用 `.env` 中的数据库名、用户、密码、主机、端口、`SECRET_KEY`，从而避免重启后登录失效或切换数据库。若未提供新管理员密码且处于非交互模式，脚本会生成随机管理员密码并输出到控制台，以便记录。

**章节来源**
- [deploy.py:261-440](file://deploy/debian/deploy.py#L261-L440)

### 容量推导组件

`_set_capacity` 根据 worker 数、线程数、CPU 与内存计算以下能力边界：

| 目标 | 计算原则 |
| --- | --- |
| `db_max_requests` | 至少等于总线程数 |
| `db_max_connections` | 约 `worker × thread × 2 + 20`，限制在 50 到 500 |
| `shared_buffers` | 约为内存的 25%，限制 128 到 8192 MB |
| `effective_cache_mb` | 约为内存的 60% |
| `maintenance_mem_mb` | 约为内存的 5% |
| `work_mem_mb` | 随线程数增长而收缩，防止单会话内存膨胀 |
| `wal_buffers_mb` | 约为 `shared_buffers` 的 1/32 |
| PgBouncer 客户端上限 | `total_threads × 2 + 50`，限制 100 到 2000 |
| PgBouncer 池大小 | 总线程的一半，限制 10 到 100 |
| PgBouncer 保留池 | 池大小的四分之一以上 |

超过 96 个并发线程时，脚本会把线程数下调到 4 以上，并按 `96 ÷ workers` 推算线程数量，避免过度抢占。

```mermaid
flowchart TD
    Entry["apply_hardware_profile()"] --> CpuMem["读取 CPU 与内存"]
    CpuMem --> DecideWorker["按显式参数或机器规模确定 workers"]
    DecideWorker --> DecideThread["确定 threads"]
    DecideThread --> Clamp["限制最大 96 并发线程"]
    Clamp --> DeriveDb["推导 db_max_requests、max_connections"]
    DeriveDb --> DerivePg["推导 PostgreSQL 内存参数"]
    DerivePg --> DerivePool["推导 PgBouncer 客户端与池"]
    DerivePool --> WriteCfg["写回 Config 对象"]
```

**图示来源**
- [deploy.py:261-360](file://deploy/debian/deploy.py#L261-L360)

### 前置检查组件

`preflight()` 在安装前强制确认以下条件：

| 检查项 | 不满足时的行为 |
| --- | --- |
| Linux 平台 | 在非 Linux 上直接退出 |
| Debian 系统 | 不匹配 `/etc/os-release` 即终止 |
| root 权限 | 没有 root 权限则提示用 `sudo` 执行 |
| 磁盘可用空间 | 少于 2 GB 时终止 |
| 内存小于 1.5 GB | 给出警告但仍继续 |
| 内存较小 | 建议至少 2 GB |

**章节来源**
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)

## 架构总览

从客户端到服务的完整链路如下：

```mermaid
sequenceDiagram
    participant Client as "浏览器或客户端"
    participant Nginx as "Nginx 站点"
    participant Api as "waitress 后端 8000"
    participant Ws as "daphne WebSocket 8001"
    participant Pgb as "PgBouncer"
    participant Db as "PostgreSQL"

    Client->>Nginx: GET /api/... 或访问前端资源
    Nginx->>Api: 转发 /api 请求
    Api->>Pgb: 获取数据库连接
    Pgb->>Db: 转交持久化查询
    Db-->>Pgb: 结果集
    Pgb-->>Api: 数据集
    Api-->>Nginx: JSON 响应
    Nginx-->>Client: API 响应

    Client->>Nginx: ws:// 或 wss:// /ws/...
    Nginx->>Ws: 携带 Upgrade 与 Connection 头
    Ws->>Pgb: 拉取广播事件
    Pgb->>Db: 查询通道层数据
    Db-->>Pgb: 频道事件
    Pgb-->>Ws: 实时消息
    Ws-->>Nginx: WebSocket 帧
    Nginx-->>Client: 实时推送
```

**图示来源**
- [bcm.conf:1-30](file://deploy/nginx/bcm.conf#L1-L30)
- [bcm.conf:60-120](file://deploy/nginx/bcm.conf#L60-L120)
- [deploy.py:201-240](file://deploy/debian/deploy.py#L201-L240)

## 详细安装流程分析

### 安装前提

执行 `install.sh` 之前，应确认：

| 条件 | 说明 |
| --- | --- |
| 操作系统 | Debian 系列；脚本校验 `/etc/os-release` |
| 权限 | 必须为 root，或能 `sudo` 执行 |
| Python | 系统自带 `python3`，脚本直接调用该路径 |
| uv | 推荐存在；不存在时会尝试安装 |
| Node.js | 需要支持 `engines` 要求的版本 |
| 网络 | 需要下载系统依赖、Python 依赖、前端资源；HTTPS 模式还需访问 Let’s Encrypt |
| 端口 | 默认占用 80、443、8000、8001、5432、6432（PgBouncer） |
| 磁盘 | 至少 2 GB 可用空间 |
| 内存 | 少于 1.5 GB 时显示警告，建议至少 2 GB |

Node.js 版本约束由前端工程声明：

- 接受 `^22.18.0` 或 `>=24.12.0`；
- 当前开发文档仍列出 `22.18+` 与 `24.12+` 两个可接受区间；
- 构建类型检查与优化可能消耗较高内存，脚本对类型检查保留了更低最小内存阈值常量，但页面级构建仍以 `node` 行为为准。

Python 层面要求 `>=3.12`，并通过 uv 同步依赖。`pyproject.toml` 声明的依赖包括 Django、Channels、daphne、waitress、psycopg2-binary、csp/cors 等相关库，其中数据库驱动使用 psycopg2-binary，因此部署机器可能需要编译工具链。

**章节来源**
- [install.sh:1-9](file://deploy/debian/install.sh#L1-L9)
- [deploy.py:201-260](file://deploy/debian/deploy.py#L201-L260)
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)
- [.env.example:1-30](file://.env.example#L1-L30)
- [package.json:50-62](file://BusinessCompetitionManagerWebFrontend/package.json#L50-L62)
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

### 安装目录结构与用户隔离策略

| 路径 | 用途 | 权限主体 |
| --- | --- | --- |
| `/opt/bcm` | 应用根目录，由脚本创建 | root 创建、部署后用专用用户运行服务 |
| `.env` | 应用配置文件 | 服务运行用户可读，避免泄露到仓库 |
| `apps`、`plugins_runtime`、`manage.py` | Django 业务与应用边界 | 运行用户有读取权限 |
| `frontend/dist` | Nginx 只读前端产物 | nginx 与运行用户均不得被写入破坏 |
| `systemd service` | 服务注册 | root 管理生命周期 |
| `secret_key`、`DATABASES_PASSWORD` | 凭据 | 应被限制为仅运维和后端服务可见 |

服务进程名称为 `bcm`，用户名也是 `bcm`。这样做的收益是：

1. 普通登录账号无法直接控制 systemd 服务；
2. `chmod` 和 chown 可以单独锁定 `/opt/bcm`；
3. 多个项目并存时，文件系统与日志路径不会互相覆盖；
4. `journalctl`、`ps`、审计日志容易按进程和用户筛选。

**章节来源**
- [deploy.py:30-40](file://deploy/debian/deploy.py#L30-L40)
- [deploy.py:360-440](file://deploy/debian/deploy.py#L360-L440)

### 安装与迁移流程

安装流程并非只是复制代码，而是依次完成：

1. **事实探测**：识别 Debian、root、1Panel、OpenResty、系统 nginx、PostgreSQL、Node.js、uv、磁盘与内存。
2. **前置校验**：拒绝在不符合最低要求的机器上继续。
3. **`.env` 读取与合并**：升级复用旧配置，全新安装生成新密钥和数据库连接。
4. **数据库模式选择**：
   - `local`：本机安装 PostgreSQL，必要时调整 `ALTER SYSTEM` 参数；
   - `existing`：接入已有数据库；
   - `auto`：检测到 5432 端口监听时优先复用。
5. **PgBouncer**：默认启动本地 PGbouncer 作为应用连接池。
6. **数据库迁移**：先跑全局库迁移，再处理每场比赛独立库。
7. **前端构建**：若开启则执行类型检查和构建。
8. **缓存整理**：序列化与冷启动缓存。
9. **Nginx 站点配置导出**：写入系统 nginx 配置或仅提供 1Panel 所需片段。
10. **TLS**：域名模式下自动申请 Let’s Encrypt 证书，纯 IP 模式不使用 HTTPS。
11. **防火墙**：可选择放行 SSH、HTTP、HTTPS。
12. **systemd 服务注册与启停**：把后端 API、WebSocket、任务消费进程纳入 `bcm` 服务统一管理。
13. **管理员账号**：首次创建超级管理员，并在必要时重置。

```mermaid
flowchart TD
    Pre["前置检查"] --> Mode{"mode 是否为 upgrade"}
    Mode -->|否| Gather["交互式或 --yes 收集配置"]
    Mode -->|是| ReadEnv["读取已有 .env 并合并配置"]
    Gather --> DBMode["决定 local/existing/auto 数据库模式"]
    ReadEnv --> Capacity["按 worker 与线程推导连接参数"]
    DBMode --> Capacity
    Capacity --> MigrateDb["迁移全局库与比赛库"]
    MigrateDb --> Build["构建前端静态资源"]
    Build --> Cache["生成缓存与元数据"]
    Cache --> Nginx["导出或清理 Nginx 站点配置"]
    Nginx --> Service["注册并重启 systemd bcm 服务"]
    Service --> Admin["初始化或重置管理员账号"]
    Admin --> Finish["输出健康检查地址"]
```

**图示来源**
- [deploy.py:520-580](file://deploy/debian/deploy.py#L520-L580)
- [deploy.py:300-440](file://deploy/debian/deploy.py#L300-L440)

### 数据库迁移注意事项

全局库是账号、学校、比赛元数据、队伍、设备、插件注册表、上传索引与系统配置等基础数据；每场比赛还有独立的 `comp_<id>` 数据库。这意味着：

- 全局迁移失败时不应继续上线；
- 迁移完成后仍需确保比赛库也已完成更新；
- 已有比赛库的迁移应由脚本或专门的跨库迁移命令统一执行；
- 数据库事务、连接超时和 `DB_MAX_CONCURRENT_REQUESTS` 会影响长耗时迁移。

文档中还给出常用命令参考：

| 操作 | 命令 |
| --- | --- |
| 全局库迁移 | `manage.py migrate` |
| 已有比赛库迁移 | `python scripts/migrate_competition_dbs.py` |
| 新建比赛库 | `manage.py provision_competition_db` |
| 归档比赛库 | `manage.py archive_competition --cid <id> --yes` |

**章节来源**
- [开发运维.md:60-90](file://docs/开发与运维.md#L60-L90)
- [开发运维.md:120-140](file://docs/开发与运维.md#L120-L140)

### 服务注册与启停

脚本把服务统一命名为 `bcm`，包含 HTTP API、WebSocket、后台任务。常见 systemd 命令如下：

| 操作 | 命令 |
| --- | --- |
| 查看运行状态 | `systemctl status bcm` |
| 启动服务 | `systemctl start bcm` |
| 停止服务 | `systemctl stop bcm` |
| 重启服务 | `systemctl restart bcm` |
| 开机自启 | `systemctl enable bcm` |
| 查看最近日志 | `journalctl -u bcm -f` |
| 查看某段时间日志 | `journalctl -u bcm --since '1 hour ago'` |

生产建议：

- 升级后再 `restart`，使新版本 Python 包与配置生效；
- 观察 `health` 端点确认数据库与健康指标正常；
- 不要频繁 kill -9 进程，改用 systemd 命令，否则会丢失进程退出码和日志。

**章节来源**
- [deploy.py:30-40](file://deploy/debian/deploy.py#L30-L40)
- [开发运维.md:120-160](file://docs/开发与运维.md#L120-L160)

## 源码升级与回滚

### 升级前的必要备份

生产升级前至少准备：

1. **`.env` 备份**：包含 `SECRET_KEY`、数据库主机、用户、密码、`ALLOWED_HOSTS`；
2. **数据库逻辑备份**：建议使用 `manage.py export_data`，或在应用层配合 `pg_dump`；
3. **媒体文件和比赛包**：如有自定义存储，需额外保留；
4. **旧版源码压缩包**：便于快速切回。

升级模式会尝试从现有 `.env` 恢复数据库信息和 `SECRET_KEY`；若找不到 `.env`，则明确提示缺少该文件，避免误用新密钥导致所有令牌失效。

**章节来源**
- [deploy.py:360-420](file://deploy/debian/deploy.py#L360-L420)

### 同步代码流程与残留文件清理策略

部署进入 `sync_code()` 阶段后，会用 `rsync -a --delete` 把源码目录内容同步到服务器上的 `$APP_DIR`（默认 `/opt/bcm`）。这一阶段有三个关键点：

1. **递归复制而不改变时间戳语义以外的属性**：`-a` 保证目录结构、符号链接、属主/属组、修改时间与权限尽量保持一致。
2. **自动删除服务器上多出的文件**：`--delete` 会让 rsync 以“源码目录为权威源”的方式进行增量同步——一旦目标目录下出现源码仓库中已经不存在的文件或目录，就会被删除。这是本次升级中最影响生产行为的变更。
3. **排除了构建产物与运行时数据**：通过 `RSYNC_EXCLUDES` 列表逐个加入 `--exclude`，详见下表。

#### rsync 排除目录清单

| 排除模式 | 作用范围 | 为什么不能删 |
| --- | --- | --- |
| `.git`、`.gitignore` | 源码根 | 部署脚本本身不是 Git 工作树的一部分 |
| `.venv` | 源码根虚拟环境 | 服务端有自己的 `.bootstrap` 与 uv venv，不应覆盖本地调试环境 |
| `node_modules` | 源码根 | 前端依赖由 CI 构建，服务端不安装 Node 运行时 |
| `__pycache__`、`.ruff_cache` | Python 缓存 | 属于构建期产物，重建更安全 |
| `BusinessCompetitionManagerWebFrontend/dist` | 前端构建产物 | 由部署阶段的类型检查与构建重新生成 |
| `BusinessCompetitionManagerWebFrontend/node_modules` | 前端依赖 | 同上 |
| `BusinessCompetitionManagerWeb/media/uploads` | 用户上传文件 | 运行态数据，由挂载或外部存储接管 |
| `BusinessCompetitionManagerWeb/media/packages` | 上传的比赛包 | 比赛业务资产 |
| `BusinessCompetitionManagerWeb/media/map_backgrounds` | 地图背景图 | 运维自行替换的运行资产 |
| `BusinessCompetitionManagerWeb/media/messages` | 站内消息文件 | 运行态数据 |
| `BusinessCompetitionManagerWeb/media/plugins` | 插件运行包 | 运行态插件，卸载与热更新由业务控制 |
| `BusinessCompetitionManagerWeb/media/.tmp` | 中间临时目录 | 迁移/批量写入期间暂存数据 |
| `/logs` | 应用日志 | 由 journald 或上层采集 |
| `/reports` | 导出报表 | 人工产出 |
| `/backup` | 手工备份 | 运维快照目录 |
| `/.env` | 应用配置 | 已在同步后由配置合并阶段决定是否覆写 |
| `/.bootstrap` | 脚本创建的 venv 与引导产物 | uv、pip 与后续依赖由独立流程管理 |

> 风险提醒：`rsync --delete` 的目标是以**源码仓库**为唯一真相源，任何不在源码仓库中、也不在排除清单内的文件和目录都可能在下次同步时被清掉。新增运行时数据时应把对应路径加入 `RSYNC_EXCLUDES`。例如 `BusinessCompetitionManagerWeb/media/plugins`、`BusinessCompetitionManagerWeb/media/.tmp` 与顶层 `/backup`、`/.bootstrap` 正是为此目的增加，否则它们在升级过程中会被当作“多余文件”删除；`.bootstrap` 还会被 `install_python()` 重新创建，所以即使未排除也会被覆盖重写。

#### 同步完整性校验

同步完成后，脚本会检查 `BusinessCompetitionManagerWeb/manage.py` 与 `BusinessCompetitionManagerWeb/apps/global_/logs/__init__.py` 是否存在；只要有一个缺失就会中止升级，报错信息会列出具体缺少的文件。这条守卫避免“只覆盖了部分目录”、“rsync 中途失败”或“相对路径偏移”导致的半成功升级。

```mermaid
flowchart TD
    Start["部署到 $APP_DIR"] --> CheckSame{"安装目录=源码目录?"}
    CheckSame -->|是| Skip["跳过 rsync，直接使用源码"]
    CheckSame -->|否| Rsync["rsync -a --delete 带排除清单"]
    Rsync --> Missing{"必需文件都存在?"}
    Missing -->|否| Abort["die() 报告缺失文件并中止"]
    Missing -->|是| Ok["UI.ok：代码已同步"]
    Ok --> KeepRuntime["保留 .env、media、bootstrap 等排除目录"]
```

**图示来源**
- [deploy.py:695-740](file://deploy/debian/deploy.py#L695-L740)

### 滚动更新建议

推荐流程为：

```mermaid
flowchart TD
    BackupEnv["备份 .env 与数据库"] --> StopNew["保持旧版本仍在线"]
    StopNew --> PullOld["暂停新代码接收流量"]
    PullOld --> SyncCode["rsync 同步代码（含 --delete 清理）"]
    SyncCode --> Migrate["先执行数据库迁移"]
    Migrate --> VerifySchema["验证全局库与比赛库 schema"]
    VerifySchema --> Build["构建前端与缓存"]
    Build --> Rollout["逐步重启 bcm 服务"]
    Rollout --> Health["轮询 /api/health"]
    Health --> Ready{"健康检查通过？"}
    Ready -->|是| RestoreTraffic["恢复完整流量"]
    Ready -->|否| Rollback["切换到备份源码或回滚迁移"]
```

关键点在于：**数据库迁移必须先于新老版本混合运行**。如果新旧版本共享同一 schema，迁移顺序必须向下兼容；如果不兼容，则必须在无写业务窗口内执行，或使用双写过渡方案。

由于同步阶段会清理目标目录中的残留文件，建议在升级前先做一次全量备份，尤其注意：

- 已卸载的应用目录、旧迁移文件会被一并移除；
- 若曾手动放入过除 `.env`、`media`、`logs`、`reports`、`backup` 之外的其他运行文件，应提前确认其是否仍在源码或排除清单中；
- `/.bootstrap` 是部署内部使用的 Python 虚拟环境与引导产物，升级时也会被重新创建，无需手工保留。

### 回滚策略

| 风险 | 回滚措施 |
| --- | --- |
| 前端构建失败 | 保留上一个成功发布的 `frontend/dist`，重新部署旧版本 |
| Python 依赖冲突 | 回到上次 `uv lock` 与源码快照 |
| 管理员无法登录 | 使用已有 `SECRET_KEY` 和数据库，再重置管理员密码 |
| 数据库迁移后报错 | 恢复数据库备份并恢复到旧 schema |
| TLS 证书异常 | 回退到明文 HTTP，修复证书后再切回 HTTPS |
| Nginx 配置损坏 | 先用系统默认配置恢复 80 端口，再编辑站点文件 |
| rsync --delete 清掉了手工放置的文件 | 从 `/backup` 恢复，并把需要保留的路径加入 `RSYNC_EXCLUDES` |

回滚时应优先恢复**数据库和 `.env`**，其次恢复前端 `dist`，最后才替换 Python 源代码，因为后端代码通常更晚参与发布。

**章节来源**
- [deploy.py:360-420](file://deploy/debian/deploy.py#L360-L420)
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)
- [deploy.py:695-740](file://deploy/debian/deploy.py#L695-L740)

## 1Panel 场景部署要点

当服务器已由 1Panel 提供 PostgreSQL 和 Nginx 时，应避免重复安装，让面板接管网络面和数据库面。

### 模式差异

| 部署模式 | 安装行为 | 适用场景 |
| --- | --- | --- |
| `--nginx-mode system` | 写入系统 nginx 配置；80 被占用时可能停掉 OpenResty | 单机独占、希望脚本管理 nginx |
| `--nginx-mode manual` | 只导出站点配置或跳过自动化 nginx 管理 | 1Panel 手工导入站点 |
| `--db-mode existing` | 不安装 PostgreSQL，仅连接已有库 | 1Panel 已创建数据库 |
| `--no-pgbouncer` | 跳过自动启动 PgBouncer | 已在面板中管理数据库连接池 |

### 端口暴露规则

1Panel 中需要开放的典型端口：

| 端口 | 用途 | 说明 |
| --- | --- | --- |
| `80` | HTTP | 站点入口 |
| `443` | HTTPS | 建议通过面板签发证书 |
| `8000` | Django API | 仅 `127.0.0.1` 暴露给 nginx |
| `8001` | WebSocket | 仅 `127.0.0.1` 暴露给 nginx |
| `5432` | PostgreSQL | 一般不建议对外暴露 |
| `6432` | PgBouncer | 仅在自建连接池时使用 |

Nginx 配置中的 upstream 指向 `127.0.0.1:8000` 与 `127.0.0.1:8001`，这是反向代理模式的标配，避免把 Python 进程直接放在外网。

**章节来源**
- [bcm.conf:1-20](file://deploy/nginx/bcm.conf#L1-L20)
- [bcm.conf:31-58](file://deploy/nginx/bcm.conf#L31-L58)

### 反向代理与 HTTPS

Nginx 的配置要点包括：

1. **静态资源**：`root` 指向 `frontend/dist`；
2. **SPA 回退**：`try_files` 最终落到 `index.html`；
3. **API 代理**：`proxy_pass http://bcm_http`，并透传 `Host`、`X-Real-IP`、`X-Forwarded-For`、`X-Forwarded-Proto`；
4. **WebSocket 升级**：使用 `map` 和 `$http_upgrade`，同时设置 `Upgrade`、`Connection`、长连接超时；
5. **上传限流**：`client_max_body_size` 应与 `.env` 的 `UPLOAD_MAX_BYTES`、`PACKAGE_MAX_BYTES` 对齐；
6. **安全响应头**：禁止 MIME 嗅探、禁止 iframe 点击劫持、限制引用策略；
7. **HTTPS 段**：启用前需先通过 certbot 或 1Panel 签发证书。

**章节来源**
- [bcm.conf:1-125](file://deploy/nginx/bcm.conf#L1-L125)

### Gunicorn、Supervisor、Daphne 集成差异

本项目默认使用：

- **waitress** 承载 HTTP API；
- **daphne** 承载 WebSocket；
- **systemd** 作为进程管理。

若替换为 1Panel 或其他环境常见组合，需要注意：

| 组件 | 作用 | 迁移注意 |
| --- | --- | --- |
| Gunicorn | 替代 waitress 托管 HTTP | 需传入正确 ASGI/WSGI 入口与 worker 数；不原生提供 Daphne WebSocket |
| Supervisor | 替代 systemd 管理进程 | 日志采集从 journald 改为 Supervisor ownlog 或 stdout/stderr |
| Uvicorn/Gunicorn + Daphne | 多进程 ASGI 方案 | 通道层必须仍能通信；生产推荐使用 `channels_redis` 或与 django channels postgres 一致的连接域 |
| Daphne | 原 WebSocket 网关 | 保留时仍需 nginx 发 `Upgrade` 头 |

如果使用 1Panel 的应用管理功能，建议：

- 把 8000 和 8001 都加入健康检查；
- 通过面板挂载日志路径；
- 不在面板再次安装与脚本同一路径的 Python 虚拟环境，造成包隔离不一致；
- 在面板只管理端口、SSL、反向代理，不重复修改 systemd 配置。

### 日志采集路径

| 日志来源 | 常见路径或采集入口 |
| --- | --- |
| systemd | `journalctl -u bcm` |
| Nginx 错误日志 | `/var/log/nginx/bcm.error.log` 或发行版默认日志目录 |
| Nginx 访问日志 | 由上层 `nginx.conf` 的 log_format 控制；WebSocket 访问日志已关闭，避免 token 入库 |
| Python 应用 | 由 Django LOGGING 与异步日志配置输出到 journald 或日志文件 |
| PostgreSQL | 由 PostgreSQL 主配置和 1Panel 数据库实例日志收集 |
| PgBouncer | 面板或独立进程的 stderr/log 文件 |

若日志分散在 journald、nginx、Django、PostgreSQL 四套位置，建议：

1. 先把 `bcm` 日志集中到 journald；
2. 再用 1Panel 日志收集聚合；
3. 对慢请求、认证失败、数据库连接失败三类问题单独建立告警。

**章节来源**
- [bcm.conf:20-125](file://deploy/nginx/bcm.conf#L20-L125)
- [开发运维.md:1-20](file://docs/开发与运维.md#L1-L20)
- [.env.example:240-278](file://.env.example#L240-L278)

## 生产环境变量逐项说明

以下说明基于示例环境配置与部署脚本读取逻辑。值一律写在 `.env` 中，字符串建议加单引号。

### 应用基础

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `APP_VERSION` | `1.0.0` | 仅展示、健康检查和更新日志比对，不参与业务逻辑 |
| `DEBUG` | `false` | 生产必须为 `false`，否则会放宽 `ALLOWED_HOSTS`、返回堆栈并可能自动服务静态文件 |
| `SECRET_KEY` | 由 `gen_token(48)` 生成 | ≥32 字符随机串；为空、过短或以不安全前缀开头时服务启动失败；轮换会使已登录用户失效 |

### 数据库连接

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `DATABASES_NAME` | `business_competition_manager` | 全局库名；比赛库名由内部规则自动生成 |
| `DATABASES_USER` | `postgres` | 生产应使用受限账号而非超级用户 |
| `DATABASES_PASSWORD` | 空 | 含特殊字符必须加引号 |
| `DATABASES_HOST` | `localhost` | 使用 PgBouncer 时指向其监听地址 |
| `DATABASES_PORT` | `5432` | PgBouncer 一般为 `6432` |
| `DATABASES_CONN_MAX_AGE` | `60` | >0 开启长连接复用；过低会导致频繁建连，过高需注意 PostgreSQL 会话资源 |
| `DATABASES_CONNECT_TIMEOUT` | `5` | 降低慢数据库导致的请求堆积 |
| `DATABASES_DISABLE_SERVER_SIDE_CURSORS` | `false` | 使用 PgBouncer transaction pooling 时应设为 `true` |

### 域名与安全响应头

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | 生产必须填入域名或 IP；调试下允许 `*` 会带来安全风险 |
| `CORS_ALLOWED_ORIGINS` | 开发端口来源 | 必须带协议与端口，不能写 `*` |
| `CSRF_TRUSTED_ORIGINS` | 空 | 仅 HTTPS 独立域名部署需要 |
| `X_FRAME_OPTIONS` | `DENY` | 防点击劫持 |
| `SECURE_REFERRER_POLICY` | `same-origin` | 建议保持同源 |
| `SECURE_SSL_REDIRECT` | `false` | 仅 HTTPS 稳定后再启用 |
| `SECURE_HSTS_SECONDS` | `0` | 初期用小值，逐步增大后再关闭 |
| `SECURE_HSTS_PRELOAD` | `false` | 全站 HTTPS 稳定后再提交预加载列表 |
| `TRUST_X_FORWARDED_FOR` | `false` | 仅在自有反向代理环境下开启，否则可能被伪造绕过限流 |
| `TRUST_X_FORWARDED_PROTO` | `false` | Nginx 终止 TLS 时才开 |
| `SESSION_COOKIE_SECURE` | 非 DEBUG 时 `true` | HTTPS 部署保持开启 |
| `CSRF_COOKIE_SECURE` | 非 DEBUG 时 `true` | HTTPS 部署保持开启 |

### 进程与数据库并发

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `WEB_CONCURRENCY` | `4` | waitfork 模型 worker 数；部署脚本会以命令行覆盖 |
| `PG_MAX_CONNECTIONS` | `100` | 直连数据库时按总线程预算调整 |
| `PG_SHARED_BUFFERS_MB` | `256` | 建议约为内存的 25% |
| `PG_EFFECTIVE_CACHE_MB` | `1024` | 建议约为内存的 60% |
| `PG_WORK_MEM_MB` | `8` | 复杂查询时谨慎调大 |
| `DB_MAX_CONCURRENT_REQUESTS` | `64` | 超出后排队，防止打满连接 |
| `DB_BACKPRESSURE_TIMEOUT` | `10` | 超时会返回 503 和重试时机，避免雪崩 |

### 通道层与缓存

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `CHANNEL_LAYER_BACKEND` | `postgres` | 零新增中间件，适合默认部署；Redis 环境需填 `redis` 及 `REDIS_URL` |
| `CHANNEL_POLL_INTERVAL` | `0.1` | 推送延迟不超过该秒数 |
| `CACHE_DEFAULT_TIMEOUT` | `300` | 单个缓存未指定 TTL 时使用 |
| `CACHE_TTL_CONTRACT_TYPES` | `600` | 类型 schema 缓存较重 |
| `CACHE_TTL_COMPANY_LIST` | `15` | 公司变更时失效 |
| `CACHE_TTL_BASEDATA` | `20` | 基础数据写操作后失效 |
| `CACHE_TTL_INDUSTRY_FIELDS` | `60` | 导入比赛包后失效 |

### 登录限流、日志与网络日志

| 变量 | 默认值 | 说明与安全提示 |
| --- | --- | --- |
| `LOGIN_FAIL_LIMIT` | `10` | 单位时间内失败次数上限 |
| `LOGIN_FAIL_WINDOW_SECONDS` | `300` | 失败计数窗口 |
| `LOGIN_LOCK_SECONDS` | `900` | 触发后锁定时长 |
| `LOG_DIGEST_MAX_LENGTH` | `2000` | 日志体积与性能平衡点 |
| `NETWORK_LOG_ASYNC` | `1` | 默认异步批量；队列满时同步兜底 |

安全总结：

- 生产必须关闭 `DEBUG`；
- `SECRET_KEY` 不能硬编码进镜像或仓库；
- `ALLOWED_HOSTS` 必须显式填写；
- 非自有反向代理环境下不要信任 `X-Forwarded-For`；
- CSRF 和 Cookie Secure 应在 HTTPS 环境开启；
- HSTS 应先小后大，避免用户被强制锁死在 HTTPS。

**章节来源**
- [.env.example:1-278](file://.env.example#L1-L278)
- [deploy.py:400-470](file://deploy/debian/deploy.py#L400-L470)
- [deploy.py:470-550](file://deploy/debian/deploy.py#L470-L550)

## 依赖关系分析

### 运行时依赖

Python 依赖由 uv 和 `pyproject.toml` 共同决定，主要包括：

- Django、DRF、SimpleJWT；
- Channels 与 daphne；
- waitress；
- psycopg2-binary；
- python-dotenv；
- openpyxl、pyshp、pyyaml。

前端依赖由 `BusinessCompetitionManagerWebFrontend/package.json` 声明，包括 Vue、Vite、element-plus、ECharts、Pinia、Vue Router、Konva、TypeScript、oxlint、ESLint 与 Playwright 测试工具。

```mermaid
graph LR
    PyProject["pyproject.toml"] --> Django["Django / DRF / JWT"]
    PyProject --> Channels["Channels / Daphne"]
    PyProject --> Waitress["waitress"]
    PyProject --> Psycopg["psycopg2-binary"]
    PyProject --> Dotenv["python-dotenv"]
    FrontPkg["Frontend package.json"] --> Vue["Vue / Vite / Element Plus"]
    FrontPkg --> Tools["TypeScript / ESLint / Oxlint / Vitest"]
    EnvFile[".env"] --> Django
    Deploy["deploy.py"] --> PyProject
    Deploy --> FrontPkg
```

**图示来源**
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)
- [package.json:1-62](file://BusinessCompetitionManagerWebFrontend/package.json#L1-L62)
- [deploy.py:30-40](file://deploy/debian/deploy.py#L30-L40)

### 部署脚本内部依赖

```mermaid
classDiagram
    class 事实探测 {
        +debian bool
        +root bool
        +onepanel bool
        +postgres_port bool
        +node bool
        +uv str
        +python str
        +disk_free_gb float
        +memory_gb float
        +cpu_count int
        +local_ip str
    }
    class 配置对象 {
        +mode str
        +db_mode str
        +workers int
        +threads int
        +db_max_connections int
        +secret_key str
        +nginx_mode str
        +tls bool
    }
    class 容量推导 {
        +_set_capacity(config, workers, threads) void
        +apply_hardware_profile(config, args) void
    }
    class 前置检查 {
        +preflight(config) void
    }
    class 配置收集 {
        +collect(args, facts, env_path) Config
        +read_env(path) dict
        +gen_token(length) string
    }
    配置收集 --> 事实探测 : "读取系统与路径信息"
    容量推导 --> 配置对象 : "写入并发与内存参数"
    前置检查 --> 事实探测 : "使用检测结果"
    配置收集 --> 容量推导 : "根据机器推导默认参数"
```

**图示来源**
- [deploy.py:201-440](file://deploy/debian/deploy.py#L201-L440)
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)

## 性能与容量建议

### 连接预算

数据库连接压力主要来自三处：

1. Django worker 请求路径；
2. WebSocket 长连接；
3. 后台任务和迁移。

脚本的经验算法是：

- 全局并发请求上限至少大于 `workers × threads × 2`；
- `max_connections` 约为总线程数两倍再加余量；
- PgBouncer 客户端数覆盖总线程；
- PgBouncer 服务端池小于客户端数，减少空闲连接浪费。

### I/O 与缓存

| 项目 | 建议 |
| --- | --- |
| 静态资源 | `/assets/` 启用不可变缓存 |
| 合同类型定义 | 利用 `CACHE_TTL_CONTRACT_TYPES`，导入包后由业务失效 |
| 公司列表 | 利用较短 TTL，写入后立即失效 |
| 基础数据下拉 | 写入时失效 |
| 产业字段 | 导入后失效 |
| 网络日志 | 分区保留 + 异步批量写入 |
| 广播事件 | 使用定期任务按时间长度和条数回收 |

### 大内存节点

如果 Node 类型检查因 OOM 换页导致超时，可以在部署时考虑：

- 提高机器内存；
- 先单独构建前端到 CI；
- 在 `deploy.py` 类型检查最小内存阈值与构建阶段之间留出足够缓冲；
- 对低内存机器关闭非必要的前端类型检查。

[本节为通用指导，不直接分析具体代码行]

## 故障排查指南

### 先确认服务状态

```text
systemctl status bcm
journalctl -u bcm -f --no-pager
```

常见问题第一反应应是“进程是否在运行”，而不是直接进入数据库或 Nginx 配置。

### 健康检查

```text
curl http://127.0.0.1:8000/api/health
curl http://域名/api/health
```

健康检查会验证数据库连接和后台任务积压情况，异常时返回 503。若该接口返回 503：

| 现象 | 可能原因 | 排查方向 |
| --- | --- | --- |
| 直接返回连接失败 | `DATABASES_*` 配置错误或数据库未启动 | 核对 `.env`、PgBouncer 端口、PostgreSQL 监听 |
| 健康检查通过但 503 | 后台任务积压 | `manage.py run_jobs --watch` 并查看积压任务 |
| 前端能加载但 API 报 502/504 | Nginx 与上游 8000/8001 不通 | 检查 systemd、进程存活与端口绑定 |
| WebSocket 连接失败 | Upgrade 头未转发 | 检查 nginx location `/ws/` |

### 查看 systemd 日志

```text
journalctl -u bcm -n 200
journalctl -u bcm --since today
journalctl -u bcm -e
```

若日志中出现：

- `ModuleNotFoundError`，通常是 uv 依赖不同步或未重建；
- `DatabaseError`，应查看数据库主机、端口、密码、`DATABASES_CONN_MAX_AGE`、`DB_MAX_CONCURRENT_REQUESTS`；
- `SECRET_KEY` 相关错误，应恢复原有 `SECRET_KEY`；
- 进程反复退出，先看退出码，再结合 `--dry-run` 复现。

### 查看 Nginx 日志

Nginx 错误日志路径由 `bcm.conf` 定义，通常为 `/var/log/nginx/bcm.error.log`；访问日志由外层 `nginx.conf` 决定，WebSocket 路径关闭访问日志以避免把 token 写入日志。

排查重点：

- 502：上游 8000/8001 不可达；
- 504：后端请求过长或上游超时；
- 400：缺少 `Upgrade`；
- SPA 刷新 404：`try_files` 未回落到 `index.html`；
- CORS 报错：`ALLOWED_HOSTS` 与前端 origin 不一致；
- CSRF 报错：HTTPS 部署未设置 `CSRF_TRUSTED_ORIGINS`。

### 权限与 SELinux

常见表现与对策：

| 症状 | 可能原因 | 处理方法 |
| --- | --- | --- |
| Nginx 502 | 8000/8001 未被监听 | 先检查 systemd `bcm` 服务状态 |
| 前端无法加载 | `frontend/dist` 属主或权限不正确 | 恢复只读，勿被普通用户覆盖 |
| `.env` 被他人读取 | 文件权限过宽 | 仅允许 root 与服务运行用户读取 |
| 应用无法写临时目录 | `/opt/bcm` 子目录属主错误 | 检查 systemd 运行用户与实际目录 owner |
| SELinux 阻止 nginx 或 Python | SELinux enforce 拦截 | 查看 audit log，按应用标签放行，不建议直接关闭 SELinux |
| 无法创建证书 | certbot 写入 `/etc/letsencrypt` 失败 | 确认 certbot 可用、域名解析可访问、80 不被其他进程占用 |
| 1Panel 中无法绑定 80/443 | 面板用户或端口冲突 | 使用面板分配端口或让面板管理 systemd |
| 登录后查不到旧插件 | 上版本 `media/plugins` 被 `--delete` 清除 | 从 `/backup` 恢复并加入 `RSYNC_EXCLUDES` |

部署脚本本身会在非 Debian、非 root、磁盘不足、内存过低时中止，因此多数安装失败会有明确的命令行提示。

**章节来源**
- [deploy.py:520-550](file://deploy/debian/deploy.py#L520-L550)
- [bcm.conf:1-125](file://deploy/nginx/bcm.conf#L1-L125)
- [.env.example:60-160](file://.env.example#L60-L160)

## 结论

这套 Debian 部署体系的核心思路是：**脚本接管机器事实检测，人类只确认必要的业务决策**。

对运维而言，最值得牢记的操作原则是：

1. 始终用 root 执行安装；
2. 升级前先备份 `.env` 和数据库；
3. 先迁移数据库，再滚动重启服务；
4. 生产环境固定 `SECRET_KEY`、显式填写 `ALLOWED_HOSTS`、关闭 `DEBUG`；
5. 把 8000、8001 留在内网，由 80/443 的反向代理暴露；
6. 日志分层收集：systemd、Nginx、Django、PostgreSQL 各看一类问题；
7. 遇到问题先看 `systemctl status` 和 `journalctl`，再看 `.env`，最后才改配置；
8. 每次升级前都要做全量备份，因为 `rsync --delete` 会同步清理掉源码仓库中没有的目标文件。

对于 1Panel 场景，最稳妥的做法是让脚本做“配置生成和 Python 依赖管理”，把网络端口、SSL 证书、Nginx 站点和日志采集交给面板，避免两套工具重复安装同一组件。