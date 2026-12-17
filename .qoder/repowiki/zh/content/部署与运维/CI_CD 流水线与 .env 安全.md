# CI/CD 流水线与 .env 安全

<cite>
**本文档引用的文件**   
- [.github/workflows/ci.yml](file://.github/workflows/ci.yml)
- [pyproject.toml](file://pyproject.toml)
- [BusinessCompetitionManagerWebFrontend/package.json](file://BusinessCompetitionManagerWebFrontend/package.json)
- [BusinessCompetitionManagerWebFrontend/vitest.config.ts](file://BusinessCompetitionManagerWebFrontend/vitest.config.ts)
- [BusinessCompetitionManagerWebFrontend/playwright.config.ts](file://BusinessCompetitionManagerWebFrontend/playwright.config.ts)
- [BusinessCompetitionManagerWebFrontend/vite.config.ts](file://BusinessCompetitionManagerWebFrontend/vite.config.ts)
- [BusinessCompetitionManagerWebFrontend/.gitignore](file://BusinessCompetitionManagerWebFrontend/.gitignore)
- [.gitignore](file://.gitignore)
- [BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py)
- [scripts/smoke_full.py](file://scripts/smoke_full.py)
- [BusinessCompetitionManagerWebFrontend/src/version.ts](file://BusinessCompetitionManagerWebFrontend/src/version.ts)
- [deploy/debian/install.sh](file://deploy/debian/install.sh)
- [docs/开发与运维.md](file://docs/开发与运维.md)
</cite>

## 目录

1. [介绍](#介绍)
2. [仓库结构与流水线概览](#仓库结构与流水线概览)
3. [CI 阶段职责分解](#ci-阶段职责分解)
4. [矩阵策略与环境准备](#矩阵策略与环境准备)
5. [制品发布约定与版本号管理](#制品发布约定与版本号管理)
6. [`.env` 安全要求与 Secrets 注入方式](#.env-安全要求与-secrets-注入方式)
7. [失败定位与排障指南](#失败定位与排障指南)
8. [分支保护与发布门禁建议](#分支保护与发布门禁建议)
9. [结论](#结论)

---

### 介绍

本仓库是“商业竞赛管理系统”的前后端一体化工程：后端使用 Django + Channels + PostgreSQL，前端使用 Vue 3 + Vite + TypeScript；项目通过 GitHub Actions 实现代码检查、单元测试、构建产物生成以及端到端冒烟校验。本文面向维护者，说明现有 `.github/workflows/ci.yml` 中各阶段职责、环境准备方式、制品产出位置、`.env` 安全边界，并给出失败排查和发布门禁建议。文档同时指出目前尚未在仓库中的完善点，例如缺少 `lint-test-build.yml` 独立文件名、尚未启用 E2E Playwright 套件、未定义 DEB/Docker 打包 Job。

### 仓库结构与流水线概览

当前流水线只声明了一个入口工作流文件，而不是任务目标中提到的 `lint-test-build.yml`：

```mermaid
flowchart TD
    Start["GitHub 触发<br/>push / pull_request / workflow_dispatch"] --> Concurrency["并发组控制<br/>相同分支取消重复运行"]
    Concurrency --> BackendJob["后端 Job：<br/>Python 3.12 + PostgreSQL 16"]
    Concurrency --> FrontendJob["前端 Job：<br/>Node 24 + npm 缓存"]
    BackendJob --> BackendCheck["Django check<br/>migrations --check --dry-run"]
    BackendJob --> BackendTest["manage.py test --noinput"]
    FrontendJob --> NodeInstall["npm ci --no-audit --no-fund"]
    FrontendJob --> TypeCheck["vue-tsc 类型检查"]
    FrontendJob --> Oxlint["oxlint 语法风格检查"]
    FrontendJob --> ESLint["ESLint 检查"]
    FrontendJob --> Vitest["vitest 单测"]
    FrontendJob --> ViteBuild["vite build 生成 dist"]
    TypeCheck --> LintOxlint
    LintOxlint --> LintESLint
    LintESLint --> UnitTest
    UnitTest --> Build
```

**图表来源**  
- [.github/workflows/ci.yml:1-102](file://.github/workflows/ci.yml#L1-L102)
- [BusinessCompetitionManagerWebFrontend/package.json:1-62](file://BusinessCompetitionManagerWebFrontend/package.json#L1-L62)

**本节来源**  
- [.github/workflows/ci.yml:1-102](file://.github/workflows/ci.yml#L1-L102)

### CI 阶段职责分解

#### 后端阶段

后端 Job 负责以下职责：

| 职责 | 执行内容 | 说明 |
| --- | --- | --- |
| 检出代码 | `actions/checkout@v7` | 拉取当前分支提交 |
| Python 环境 | `setup-python` Python 3.12 | 与 `pyproject.toml` 的 `requires-python >= 3.12` 一致 |
| 包管理与依赖锁定 | `astral-sh/setup-uv` + `uv sync --locked` | 基于 `pyproject.toml` 与 `uv.lock` 安装依赖 |
| 静态检查 | `manage.py check` 与 `makemigrations --check --dry-run` | 防止忘记写迁移或未格式化迁移定义 |
| 测试 | `manage.py test --noinput` | 加载 `apps` 下的 Django TestCase、APITestCase 等 |
| 数据库服务 | 启动 PostgreSQL 16 Service | 健康检查命令为 `pg_isready`，连接用户、密码、库名由环境变量注入 |
| Channel Layer | 设置 `CHANNEL_LAYER_BACKEND=postgres` | 让 Channels 走 PostgreSQL 通道层 |
| 输出稳定 | `PYTHONUNBUFFERED=1` | 避免 CI 日志缓冲导致诊断延迟 |

后端 Job 没有执行 linter（如 Ruff、Pyright），也没有单独拆分 Django migrate、pytest 或 E2E 子阶段；目前 Django 测试以 `manage.py test` 统一收集。

**本节来源**  
- [.github/workflows/ci.yml:26-75](file://.github/workflows/ci.yml#L26-L75)
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

#### 前端阶段

前端 Job 位于 `BusinessCompetitionManagerWebFrontend` 工作目录，职责如下：

| 职责 | 脚本命令 | 对应作用 |
| --- | --- | --- |
| 依赖安装 | `npm ci --no-audit --no-fund` | 使用 `package-lock.json` 精确恢复依赖，跳过审计与赞助提示 |
| 类型检查 | `npm run type-check` | 调用 `vue-tsc --build` |
| Lint | `npx oxlint .` | 仓库配置的 Oxlint |
| Lint | `npx eslint .` | ESLint + Vue + TypeScript 插件 |
| 单测 | `npm run test:unit -- --run` | 调用 `vitest` |
| 构建 | `npm run build-only` | 调用 `vite build`，输出到 `dist` |

前端还声明了 `test:e2e` 与 `preview` 脚本，但当前 CI 未调用它们。

**本节来源**  
- [.github/workflows/ci.yml:77-102](file://.github/workflows/ci.yml#L77-L102)
- [BusinessCompetitionManagerWebFrontend/package.json:1-62](file://BusinessCompetitionManagerWebFrontend/package.json#L1-L62)

#### 阶段关系图

```mermaid
flowchart LR
    A["Git 推送"] --> B["Backend Job"]
    A --> C["Frontend Job"]
    B --> D["PostgreSQL Service"]
    B --> E["uv sync"]
    B --> F["Django check"]
    B --> G["Django migrations --check"]
    B --> H["Django tests"]
    C --> I["npm ci"]
    C --> J["vue-tsc"]
    C --> K["oxlint"]
    C --> L["eslint"]
    C --> M["vitest"]
    C --> N["vite build"]
```

**图表来源**  
- [.github/workflows/ci.yml:1-102](file://.github/workflows/ci.yml#L1-L102)

### 矩阵策略与环境准备

#### Python 版本矩阵

当前 CI 硬编码使用 Python 3.12：

```mermaid
flowchart TD
    A["setup-python python-version"] --> B["固定值 3.12"]
    B --> C["uv sync --locked"]
    C --> D["Django check"]
    C --> E["Django test"]
```

**图表来源**  
- [.github/workflows/ci.yml:39-51](file://.github/workflows/ci.yml#L39-L51)
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)

推荐矩阵应至少覆盖后端声明的 `>= 3.12` 及最近可用版本，并将 `uv.lock` 更新流程纳入发布门禁，避免“本地正常、CI 锁定失败”的问题。

#### Node 版本矩阵

前端 Job 使用 Node 24，并在 `package.json` 中声明允许引擎版本为 `^22.18.0 || >=24.12.0`。这意味着当前 CI 使用的 Node 24 需要满足最低兼容补丁版本；而 Node 22 在当前 CI 路径中并未实际使用。矩阵扩展时应把 `engines.node` 与实际安装的 Node 版本保持一致记录。

**本节来源**  
- [.github/workflows/ci.yml:80-90](file://.github/workflows/ci.yml#L80-L90)
- [BusinessCompetitionManagerWebFrontend/package.json:56-62](file://BusinessCompetitionManagerWebFrontend/package.json#L56-L62)

#### Django 适配集建议

当前 `pyproject.toml` 只声明 `django>=6.1.2`。由于后端大量使用新 API（如 `--lock`、channels 4.x、Daphne、DRF 新版），建议在后续矩阵 Job 中显式增加 `DJANGO_VERSION` 变量，分别校验 Django 最小支持版本与最新稳定版，避免依赖区间过宽带来的回归风险。

#### PostgreSQL 环境准备

CI 通过 Actions Service 拉起 PostgreSQL 16：

| 配置项 | 值 |
| --- | --- |
| 镜像 | `postgres:16` |
| 用户 | `POSTGRES_USER=postgres` |
| 密码 | `POSTGRES_PASSWORD=postgres` |
| 库名 | `POSTGRES_DB=business_competition_manager` |
| 端口映射 | `5432:5432` |
| 健康检查 | `pg_isready -U postgres -d business_competition_manager` |
| 健康检查间隔 | `5s` |
| 健康检查超时 | `5s` |
| 健康检查重试 | `10` |

该 health command 能等待 PostgreSQL 接受 TCP 连接，但不会自动运行 Django migrate。若未来在 CI 中加入 fixtures 或 seed 数据注入步骤，应在 `uv sync` 之后、`manage.py test` 之前追加 `migrate` 与初始化命令。

**本节来源**  
- [.github/workflows/ci.yml:31-38](file://.github/workflows/ci.yml#L31-L38)

#### fixtures/seed 数据注入建议

项目中存在多处业务测试数据和冒烟数据构造逻辑，但未在当前 CI 中看到统一的 fixtures 注入 Job。合理的 CI 顺序应为：

1. `uv sync --locked`
2. 执行数据库迁移
3. 注入全局 fixture
4. 按需建立比赛示例库
5. 注入合同、产业、结算、消息等 seed 数据
6. 运行 `manage.py test --noinput`

```mermaid
flowchart TD
    A["PostgreSQL Health OK"] --> B["install uv dependencies"]
    B --> C["Django migrate"]
    C --> D{"是否需要种子数据"}
    D -->|是| E["运行 fixture/seed 命令"]
    D -->|否| F["直接运行测试"]
    E --> F
    F --> G["manage.py test --noinput"]
```

[本节不引用具体源码行，仅根据现有工作流与环境语义给出流程建议]

### 制品发布约定与版本号管理

#### 前端构建产物

前端 `vite build` 默认输出到 `BusinessCompetitionManagerWebFrontend/dist`。部署文档明确生产构建产物由 nginx 托管，因此 `dist` 是唯一对外发布的静态资源根目录。CI 目前只运行构建命令，未将产物上传为 job artifact；正式发布前应增加制品归档和签名/摘要检查。

**本节来源**  
- [BusinessCompetitionManagerWebFrontend/vite.config.ts:1-43](file://BusinessCompetitionManagerWebFrontend/vite.config.ts#L1-L43)
- [docs/开发与运维.md:24-42](file://docs/开发与运维.md#L24-L42)

#### 后端打包产物

当前仓库没有 Dockerfile、DEB 包结构或二进制分发 Job。`deploy/debian/install.sh` 只是 `deploy/debian/deploy.py` 的薄封装入口，负责 Debian 服务器上一键安装系统依赖、Nginx、PgBouncer、应用运行环境与证书；它并非 CI 构建产物。发布前建议补充：

- Docker Image 构建 Job，使用多阶段构建，最终产物仅包含运行时依赖和 `dist`。
- DEB 包 Job，复用 `deploy/debian` 中已有的安装包脚本思路，将 `dist` 放入站点目录。
- 对关键产物添加 `sha256sum` 与变更摘要。

```mermaid
flowchart LR
    A["Git Tag"] --> B["Docker Build"]
    A --> C["DEB Package"]
    A --> D["Upload Artifacts"]
    A --> E["Signature & Digest"]
    B --> F["Image Registry"]
    C --> G["Debian Repository"]
    D --> H["Release Notes"]
```

[本节属于发布架构建议，未直接映射某个现成构建 Job，故无图表来源]

#### 版本号管理

前端 `src/version.ts` 导出 `APP_VERSION = '1.0.0'`。注释明确要求前端构建版本需与后端 `settings.APP_VERSION` 一致，否则版本守卫会阻断访问；后端接口 `/api/version` 会下发该版本信息。

当前 CI 中没有读取或校验该常量的步骤，建议在发布 Job 中将前端常量与后端配置统一从 Git tag、CHANGELOG 或上游 release metadata 生成，避免前后端版本漂移。

**本节来源**  
- [BusinessCompetitionManagerWebFrontend/src/version.ts:1-2](file://BusinessCompetitionManagerWebFrontend/src/version.ts#L1-L2)

### `.env` 安全要求与 Secrets 注入方式

#### 严禁提交密钥

根级 `.gitignore` 已经阻止以下文件进入版本库：

| 过滤项 | 含义 |
| --- | --- |
| `.venv` | Python 虚拟环境 |
| `.env` | 本机环境配置文件 |
| `__pycache__/`、`*.pyc` | Python 字节码 |
| `dist/` | Python 通用构建产物 |
| `media/` | 用户上传内容与比赛包落盘 |
| `/logs/`、`*.log` | 日志 |
| `pnpm-lock.yaml` | pnpm 临时产物 |
| `.vscode/`、`.ruff_cache/` | IDE 与工具缓存 |

此外，`BusinessCompetitionManagerWebFrontend/.gitignore` 排除 `node_modules`、`dist`、`coverage`、`playwright-report`、`test-results`、`*.tsbuildinfo`、`.eslintcache` 等构建与报告目录。

**本节来源**  
- [.gitignore:1-38](file://.gitignore#L1-L38)
- [BusinessCompetitionManagerManagerWebFrontend/.gitignore:1-42](file://BusinessCompetitionManagerWebFrontend/.gitignore#L1-L42)

注意：前端 `.gitignore` 未显式列出 `.env`。如果前端依赖前端局部 `.env`（Vite 通过 `loadEnv` 按 mode 读取），建议在 `BusinessCompetitionManagerWebFrontend/.gitignore` 中补充 `.env`、`.env.production`、`.env.local`。

#### 后端 `dotenv_path` 与 Secret 注入方式

`pyproject.toml` 声明依赖 `python-dotenv>=1.1.2`（当前约束 `>=1.2.4`），说明后端可通过 `dotenv_path` 加载本地或 CI 提供的 `.env`。当前 CI 后端 Job 的环境变量通过 YAML `env:` 块注入，例如 `SECRET_KEY`、`DEBUG`、`DATABASES_*`、`CHANNEL_LAYER_BACKEND`。

推荐的 CI Secret 映射约定如下：

| 环境变量 | 来源 | 说明 |
| --- | --- | --- |
| `SECRET_KEY` | GitHub Secrets | 禁止写入仓库或明文日志 |
| `DATABASES_NAME` | GitHub Secrets | 数据库名 |
| `DATABASES_USER` | GitHub Secrets | 数据库用户 |
| `DATABASES_PASSWORD` | GitHub Secrets | 数据库密码 |
| `DATABASES_HOST` | GitHub Secrets | 通常为 `127.0.0.1` 或服务名称 |
| `DATABASES_PORT` | GitHub Secrets | 默认 PostgreSQL 5432 |
| `CHANNEL_LAYER_BACKEND` | GitHub Secrets | 多进程/多 Worker 必须使用 `postgres` |
| `SMOKE_PASSWORD` | GitHub Secrets | 冒烟脚本可读取该密码创建管理员或测试账号 |

当应用改用 `python-dotenv` 时，应避免把整个 `.env` 作为 artifact 传播；优先使用单个 key/value secrets，并在注入后立即删除中间文本文件或 base64 解码产物。

**本节来源**  
- [pyproject.toml:1-29](file://pyproject.toml#L1-L29)
- [.github/workflows/ci.yml:39-51](file://.github/workflows/ci.yml#L39-L51)
- [docs/开发与运维.md:43-66](file://docs/开发与运维.md#L43-L66)

#### `.env` 最佳实践清单

- 不要将 `.env` 加入提交历史；即使误提交也应立即轮换所有 Secret。
- 不要通过 `-e` 参数或 shell 拼接方式暴露完整 `.env` 到 job logs。
- 对 `SECRET_KEY`、数据库密码、JWT 密钥、第三方令牌分别管理，不要共用一个 master secret。
- 不要在错误堆栈中打印完整连接字符串。
- 对 Docker、DEB 安装脚本中的默认值，不应携带真实环境凭据。
- 本地开发可使用 `DATABASES_NAME` 专用测试库，避免污染生产库。
- 使用分支隔离的 CI 环境：`pull_request` Job 不得拥有生产写入权限。

### 失败定位与排障指南

#### 测试输出定位

当 `manage.py test --noinput` 或 `vitest` 失败时，应首先从 CI job log 中确认：

1. 失败 Test Suite 全名。
2. 失败的函数名与断言行号。
3. 是否来自 `apps/*/tests*.py` 下的 TestCase 或 pytest 用例。
4. 如果是前端 `vitest`，确认失败模块是否被 `exclude: ['e2e/**']` 正确排除。

`vitest.config.ts` 通过合并 Vite baseConfig 指定 `environment: 'jsdom'`，并把根目录指向 frontend 项目根，这是前端断言 DOM 与路由类组件的必要前提。

**本节来源**  
- [BusinessCompetitionManagerWebFrontend/vitest.config.ts:1-24](file://BusinessCompetitionManagerWebFrontend/vitest.config.ts#L1-L24)

#### 数据库连接失败

最常见原因是环境变量拼写错误或 Service 未 ready。定位顺序如下：

1. 检查 `DATABASES_NAME`、`DATABASES_USER`、`DATABASES_PASSWORD`、`DATABASES_HOST`、`DATABASES_PORT` 是否与 PostgreSQL service env 一致。
2. 查看 job log 中 `pg_isready` 状态。
3. 若出现连接池耗尽，需降低 worker/线程数或检查是否遗漏数据库事务与频道层连接关闭。
4. 对于 Django ORM 层报错，注意迁移阶段是否在测试前执行。

**本节来源**  
- [.github/workflows/ci.yml:31-38](file://.github/workflows/ci.yml#L31-L38)
- [.github/workflows/ci.yml:39-51](file://.github/workflows/ci.yml#L39-L51)

#### Channel Layer 初始化失败

项目使用自定义 PostgreSQL Channel Layer，用于跨进程广播与实时事件。初始化失败通常表现为：

- Channels 后端未被识别为 `postgres`。
- 连接字符串缺少认证信息。
- 表 `gipfel_channel_message` 或 `gipfel_channel_group` 无法创建。
- 多 worker 场景下 drainer 线程与后台执行器死锁或连接泄漏。

排查重点包括：

| 症状 | 可能原因 | 处理方向 |
| --- | --- | --- |
| `CHANNEL_LAYER_BACKEND` 无效 | 环境变量未传入或被覆盖 | 在 CI env 中显式设置 `postgres` |
| 连接超时 | `connect_timeout` 过大或 PostgreSQL 未就绪 | 缩短超时并确认健康检查通过 |
| 表冲突 | 并发建表 | 内部已有幂等建表与一次重试逻辑 |
| 连接泄漏 | 每线程新建 psycopg2 连接 | 当前实现按线程复用连接；测试收尾需调用 layer shutdown |
| 广播失效 | DRainer 未启动 | 检查 worker 与 daphne/channels consumer 是否同实例运行 |

Channel Layer 内部维护 `_OPEN_LAYERS`，并通过 `_shutdown` 依次关闭 drainer、后台执行器和全部 psycopg2 连接。测试或长耗时 job 结束时必须显式关闭，否则会占用连接，影响 `DROP DATABASE` 等操作。

**本节来源**  
- [BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py:1-200](file://BusinessCompetitionManagerWeb/apps/common/pg_channel_layer.py#L1-L200)

#### 静态资源 404

若部署后前端返回 HTML 但 JS/CSS/图标 404，应检查：

1. 是否将 nginx 站点根指向 `dist` 而非源码根。
2. `vite.build` 输出的 asset path 是否与部署 URL 一致。
3. 前端版本守卫是否因前后端 `APP_VERSION` 不一致而阻断渲染。
4. 代理配置只在开发期生效，`vite.config.ts` 的 `/api` 和 `/ws` 代理不会出现在生产 `dist` 中。

```mermaid
flowchart TD
    A["浏览器请求前端页面"] --> B{"nginx 命中 dist/index.html?"}
    B -->|否| C["返回 404 或目录列表"]
    B -->|是| D["加载编译后静态资源"]
    D --> E{"资源路径匹配 vite 哈希命名?"}
    E -->|否| F["静态 404"]
    E -->|是| G["检查后端 /api/version 与 src/version.ts"]
    G --> H{"前后端版本一致?"}
    H -->|否| I["版本守卫阻断加载"]
    H -->|是| J["界面正常"]
```

[该流程图描述的是部署常见路径，不强制对应单一源文件；无图表来源]

**本节来源**  
- [BusinessCompetitionManagerWebFrontend/vite.config.ts:1-43](file://BusinessCompetitionManagerWebFrontend/vite.config.ts#L1-L43)
- [BusinessCompetitionManagerWebFrontend/src/version.ts:1-2](file://BusinessCompetitionManagerWebFrontend/src/version.ts#L1-L2)

#### Playwright 相关失败

`playwright.config.ts` 定义了 chromium、firefox、webkit 三个 project，但在当前 CI 中只运行 vitest。Playwright 会在 CI 中以 headless 模式执行，`baseURL` 指向 `http://localhost:4173`，并通过 `webServer.command = 'npm run preview'` 启动已构建预览服务。

失败定位清单：

| 问题 | 定位要点 |
| --- | --- |
| 无法连接 4173 | 确认 `vite build` 先于 Playwright 成功 |
| 截图/traces 缺失 | `trace: 'on-first-retry'` 仅在 retry 时报错时可追踪 |
| 并行不稳定 | CI 已通过 `workers: 1` 禁用并行 |
| browser 安装失败 | 首次需要在容器内执行 playwright install |
| 测试挂起 | 调整 `actionTimeout`、`timeout` 与 `retries`，并查看 HTML report |

**本节来源**  
- [BusinessCompetitionManagerWebFrontend/playwright.config.ts:1-110](file://BusinessCompetitionManagerWebFrontend/playwright.config.ts#L1-L110)

### 分支保护与发布门禁建议

当前工作流对 `master`、`main` 分支的 push、所有 pull request 和手动触发都会运行。建议在 GitHub Branch Protection 中添加以下规则：

| 规则 | 建议用途 |
| --- | --- |
| Require status checks to pass before merging | 强制 `backend`、`frontend` 阶段通过 |
| Require branches to be up to date | 禁止旧合并结果继续合并 |
| Require PR reviews | 代码评审门槛 |
| Disallow force pushes | 保证提交历史可追溯 |
| Include administrative overrides | 仅在审批后才可绕过门禁 |
| Restrict who can push to direct pushes | 限制直推范围 |

建议新增的发布门禁：

1. **前置条件**：`uv lock` 同步、`pre-commit`、`type-check`、`lint`、`test:unit`。
2. **E2E 门禁**：新增 CI Job，先 `vite build`，再 `npm run test:e2e`，并将 Playwright report、traces、截图保留为 artifact。
3. **制品签名**：Docker Image 打签名，DEB 包生成 checksum。
4. **版本一致性**：校验 `src/version.ts` 与后端发布版本号一致。
5. **标签发布**：只对 tag 触发 Release Job，PR 仅构建 preview。
6. **回滚能力**：保留上一个稳定 tag 的镜像与 DEB，便于快速回退。
7. **Secret 最小化**：`pull_request` 分支不可访问生产 database、image registry、npm token、部署凭据。

```mermaid
stateDiagram-v2
    [*] --> 开发
    开发 --> 拉取请求 : "提交代码"
    拉取请求 --> 待合并 : "CI 与评审通过"
    待合并 --> 预发构建 : "合并到受保护分支"
    预发构建 --> 待发布 : "E2E 冒烟通过"
    待发布 --> 正式发行 : "Tag 与人工审批"
    正式发行 --> [*] : "制品归档与发布"
    待发布 --> 开发 : "冒烟失败"
    预发构建 --> 开发 : "静态资源或构建失败"
    拉取请求 --> 开发 : "Lint/Type/Test 失败"
```

[状态图为概念性发布门禁流程；无图表来源]

**本节来源**  
- [.github/workflows/ci.yml:1-25](file://.github/workflows/ci.yml#L1-L25)
- [BusinessCompetitionManagerWebFrontend/playwright.config.ts:1-110](file://BusinessCompetitionManagerWebFrontend/playwright.config.ts#L1-L110)

### 结论

当前 GitHub Actions 已完成“后端基础检查与测试 + 前端类型检查、lint、单测与 Vite 构建”的核心 CI 路径，覆盖了多数日常质量门禁。尚未在仓库中体现的部分包括：

- 任务目标文件中提到的 `lint-test-build.yml`，实际入口为 `.github/workflows/ci.yml`。
- 独立的 pytest Job（当前使用 Django test runner）。
- 未启用的 Playwright E2E Job。
- 未定义的 Docker/DEB 打包 Job。
- 未对 `src/version.ts` 执行版本一致性校验。
- 缺少统一的 fixtures/seed 注入步骤。
- 前端 `.gitignore` 未显式排除 `.env`。

推荐下一步优先级为：先补齐 E2E Playwright CI，再将 Docker/DEB 制品化；随后引入数据库种子数据初始化、版本常量校验、分支保护与发布门禁；最后扩展 Python/Node/Django 矩阵，使 CI 成为真正的发布闸门。安全方面，应始终遵循“零密钥入仓、零完整 env 入日志、按作用域最小分配 Secret”的原则。