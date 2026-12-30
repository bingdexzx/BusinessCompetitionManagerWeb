# Gipfel 商业竞争管理系统

[![CI](https://github.com/bingdexzx/BusinessCompetitionManagerWeb/actions/workflows/ci.yml/badge.svg)](https://github.com/bingdexzx/BusinessCompetitionManagerWeb/actions/workflows/ci.yml)

面向商赛（商业模拟比赛）的办赛平台，覆盖比赛筹备、报名组队、公司经营、合同往来、财年推进到
结算颁奖的完整流程，并提供区域与地图、股票市场、数据管理、消息中心与工具箱等配套能力。

## 技术栈

- **后端**：Python 3.12、Django 6（DRF、SimpleJWT、多库路由）、PostgreSQL；
- **前端**：Vue 3（Vite、Pinia、Element Plus）+ TypeScript，地图画布基于 Konva；
- **实时**：HTTP 由 waitress 多进程/多线程承载，WebSocket 由 daphne 承载，
  跨进程推送使用 PostgreSQL 通道层；
- **部署**：Debian 一键部署脚本（nginx + PostgreSQL，默认安装 PgBouncer，`--no-pgbouncer` 可关闭），Web 端为 nginx 托管的静态站点。

## 系统概览

- **角色与权限**：系统超级管理员、管理员、参赛代表。页面与接口的权限判断统一收敛在
  `apps/common/authority.py`；管理员按所辖公司、所在队伍与本人创建的合同过滤可见数据。
- **比赛生命周期**：已创建 → 已导入比赛包 → 报名中 → 进行中 → 结算中 → 已结束；
  每一跳都通过状态机推进并记录状态变更审计。比赛可归档：先对整库做转储（保留 dump 文件），
  再移除比赛库；归档后比赛 API 返回 410（不可再访问）。
- **实时同步**：写接口成功后广播 `resource:changed` 信号（推送只当信号，页面按资源重新拉取）；
  断线重连按 `seq` 重放，增量拉取支持 `hasMore` 续拉。实现见 `apps/common/broadcast.py` 与
  `apps/global_/accounts/consumers.py`。
- **插件模型**：比赛包内的合同插件与产业插件在服务进程内执行（受信代码，不是安全沙箱），
  导入前做 AST 静态扫描；插件拿到的 `ctx` 只读，修改数据必须返回 `Effect`。
- **审计与留存**：合同效果是不可变审计（账本可重演），字段日志只增；网络日志按月分区、
  按策略留存，敏感字段统一脱敏。

## 功能模块

### 比赛与身份

- **比赛**：创建与配置、生命周期状态推进、封面与票据、主办商社、比赛归档；
  报名/进行/结算期间重新导入比赛包先进入规则变更审批，批准后进入冻结窗口，
  除审批接口外的比赛写请求返回 423，导入完成自动解冻。
- **账号与商社**：账号、商社、用户管理、注册与登录（JWT）、设备与登录记录、登录失败限流。
- **成员与身份**：比赛成员及身份（管理员 / 参赛代表）、激活码、队伍与队长、公司分配。
- **个人档案**：个人资料、参赛记录、纪念票。

### 公司与产业

- **公司**：公司列表与详情、所属区域、管理范围与可见性。
- **产业字段**：实体信息表与财务报表两类数据表；字段类型支持数值、文本、布尔、引用、日期、
  字典、列表；公式字段支持依赖排序与循环依赖检测；字段值按财年或实体维度存储，变更写入字段日志。
- **产业类型**：由比赛包内的产业插件声明字段与默认值，导入时按插件版本迁移。

### 合同管理

- **合同类型**：比赛包内的合同插件以 `check(ctx)` / `apply(ctx)` 描述前置校验与字段效果；
  输入项支持文本、数值、布尔，以及数据模型单选（REF）与带数量的多选（LIST）等类型，参与方支持可选成员。
- **流程**：草稿 → 待确认 → 待执行 → 已落账；支持修改（回滚上一轮落账 → 重新检查 → 重新落账）、
  终止和未落账合同软删除。末方签署后执行失败会保留签署记录及统一编号，可在详情页重试执行。
- **历史保护**：已落账合同禁止删除。终止时回滚当前生效轮次并保留合同和审计记录。普通合同所属财年关闭后禁止直接落账、修改或回滚，未完成的合同需在当前财年重新创建或走补录审批。
- **落账与审计**：效果算子 ADD / SUB / SET 覆盖数值与字典、列表等容器值；每次落账生成不可变的
  效果审计与字段日志，账本可按合同编号重演任意字段的变更链。
- **代办与重签**：普通管理员可发起至少一方归自己管理的合同。修改输入或更换公司后，超级管理员审核通过，新版各方顺序重签。签齐前原合同继续生效，拒签或撤销保留原账。超级管理员可在「生效版本」核对历次正文和签署人。
- **终止**：已落账合同由所辖管理员申请、超级管理员审核，超级管理员也可填写原因直接终止。申请人或超级管理员可撤销进行中的申请。
- **资源冻结**：修改、终止申请按当前生效轮次涉及的公司字段冻结。缺少明细、涉及区域或新版新增未知范围的公司时保守冻结该公司。超时仅提醒，等待管理员处理，绝不自动解冻。`run_jobs --watch` 每 5 分钟扫描一次，提醒阈值由 `CONTRACT_OVERDUE_HOURS` 设置，默认 24 小时。
- **升级**：各比赛库应用 `contracts.0018_contract_versions_and_reviews`，同步更新前后端并重启后台任务。迁移只补存有落账时间的合同当前可核实版本，升级前已被覆盖的旧正文无法恢复。
- **并发落账**：执行前按固定顺序锁定参与公司、字段及所属区域，再读取最新值运行插件检查。修改重落账同时锁定原参与方和新参与方。现金、库存和产能等具体限制由各合同插件的 `check` 定义。
- **签署与审核**：确认、拒签、修改审核和补录审核请求必须传入用户核对合同时取得的 `actionVersion`。合同详情和操作响应提供此值。版本缺失或过期时返回 HTTP 409，客户端应重新加载并请操作者核对，禁止自动替换版本重试。升级时请同步更新前后端并刷新已打开的合同页面。

### 财年与结算

- **财年**：财年推进、财年备份（公司字段快照）、财年字段快照（财年开始/结束时按字段记录公司实体/财务字段与区域字段，系统超级管理员可在快照管理页查询，补录执行/修改/回滚时按目标财年重算公式字段并刷新所补录财年的结束快照）、财年定时器（产业字段与区域字段在财年开始/结束时设置或增减固定值，也可引用本公司/本区域其他字段的值）。
- **结算**：评分准则、奖项定义、获奖候选、结算批次、试算、结果导出与奖项发放。
  试算和正式结算只计算启用且权重大于 0 的准则。没有有效准则或活跃公司时无法结算。
  按已有财年记录聚合，没有财年记录时读取实体值。指标缺失或数值无效会提示公司与字段，
  确认实际为零时请填入数字 0。同名准则按编号区分，历史记录中无法恢复的分项不重复计分展示。

### 股票市场

- 股票与行情、K 线、买卖盘、资金账户、委托与持仓、轮次推进与增量同步。
- 管理端提供股票维护、资金账户、订单与行情管理。
- 比赛进行中，超级管理员可在「股票行情」点击「自动推进」，设置 10 至 86400 秒的整数间隔（默认 60 秒）。首次推进等待一个间隔，此后每轮撮合完成后重新计时。关闭页面仍会继续，离开进行中状态后自动停止。调整间隔或手动推进前，请先点击「停止自动推进」。
- 自动推进计划保存在全局库。升级时需应用 `competitions.0003_stock_advance_schedule` 迁移并重启服务。默认由 `scripts/run_servers.py` 启动的 `python manage.py run_jobs --watch` 执行，默认每 3 秒检查一次。后台任务繁忙时可能延迟，恢复后不会连续补推错过的轮次。

### 区域与地图

- **区域**：区域字段、区域总览、消费者需求。
- **地图**：QGIS 工程导入（点 → 节点、线 → 边、面 → 区域/装饰图层、栅格背景），
  地图设置、节点类型与路径类型、图例、导航与背景图管理。
- **地图数据服务**：节点与边分页查询、面图层几何按需加载、背景图持久化与地理范围铺放。

### 基础数据与数据管理

- **基础数据**：原料、零件、产品、燃料、仓库、载具、基建、生产线、科技树，以及原料配比、
  零件配比、科技前置等关系数据。
- **数据管理**：各基础数据表的增删改查、删除影响分析、分页与筛选；地图管理（导入、背景、图例、节点编辑）。

### 消息与通知

- 消息中心与系统通知（财年、结算、规则变更、合同状态），消息图片上传。

### 审计与日志

- 审计日志（操作留痕）、字段日志（值变更 / 结构变更）、网络日志（按月分区、按策略留存）、
  慢请求报表、更新日志。

### 工具箱

- 原料价格查询、零件原料配比、产品零件配比、地图导航、比赛计时器。

### 系统管理

- 系统配置、插件与比赛包注册及版本管理、后台任务（结算 / 财年 / 导入）、
  文件上传与访问、整站数据导出与导入。

## 架构设计

### 多库与数据隔离

- **全局库**：账号、商社、比赛元数据、身份、队伍、激活码、设备、网络日志、插件注册表、
  比赛包、个人档案、后台任务、系统配置、上传文件索引；
- **比赛库**：每场比赛一个独立库 `comp_<id>`，创建比赛或导入比赛包时自动建库并执行全套比赛域迁移；
- 比赛域模型读写必须处于比赛上下文（URL `/api/competitions/{cid}/...` 或 `X-Competition-Id` 头），
  由 `CompetitionDatabaseRouter` 路由；跨库引用只存整数 ID。

### 请求链路

- 中间件按“数据库背压 → gzip → 安全响应头 → 会话 → CORS → Common → CSRF → 鉴权（含 JWT 解析）→
  messages / X-Frame-Options → 比赛上下文 → 规则冻结 → 限流 → 网络日志 → 错误渲染”的顺序处理请求；
- 比赛上下文由 `CompetitionContextMiddleware` 解析并注册比赛库连接；
- 权限判断统一走 `apps/common/authority.py`，比赛域读写按成员资格与公司归属收敛。

### 实时同步

- 写操作成功后在事务内广播资源变更信号，客户端按资源重新拉取，避免推送携带大对象；
- WebSocket 消费端用 `seq` 记录事件序号，断线重连按序号重放；增量接口用 `serverTime` 游标与
  `hasMore` 续拉，截断时回拨游标防止漏行，重复投递按主键幂等合并。

### 缓存

- 进程内命名空间缓存 + 版本号失效：读多写少的目录型数据（基础数据、合同类型、产业字段、
  公司列表等）按命名空间缓存，写操作只递增版本号，过期键自然失效；缓存不可用时回退直读数据库。

### 插件运行时

- 比赛包内的 Python 插件在服务进程内加载执行；导入前做 AST 静态扫描（禁止危险导入与文件访问），
  运行期通过受控 `ctx` 只读访问数据，字段修改以 `Effect` 列表返回，由引擎统一落账与审计。

## 目录结构

```
BusinessCompetitionManagerWeb/            # 后端
  manage.py
  BusinessCompetitionManagerWeb/
    settings/base.py                      # 全局配置（全部由 .env 提供，含安全响应头/并发/缓存）
    settings/databases.py                 # 数据库拓扑 + 比赛库动态注册
    urls.py asgi.py wsgi.py
  apps/
    common/                               # 比赛上下文、脱敏、中间件、权限、缓存、广播
    global_/                              # 全局域（全局库）
      accounts/ useradmin/ firms/ competitions/ memberships/ teams/ invites/
      logs/ plugins/ packages/ profiles/ messages/ jobs/ sysconfig/ files/
    competition/                          # 比赛域（每场一个 comp_<id> 库）
      routing.py provisioning.py
      companies/ industries/ contracts/ fiscal/ ledger/ fieldlogs/
      settlement/ messages/ audit/ stock/ regions/ basedata/ tools/
  plugins_runtime/                        # 插件运行时（AST 护栏 / 受控 ctx API / Effect）
  media/                                  # 上传文件（比赛包、插件文件留存）
BusinessCompetitionManagerWebFrontend/    # 前端（Vue 3 + Vite）
  src/views/  src/components/  src/api/  src/composables/
deploy/
  debian/                                 # Debian 一键部署（含 1Panel 场景）
  nginx/                                  # nginx 反向代理配置与说明
  pgbouncer/                              # PgBouncer（并发 >50 时可选）
tools/loadtest/                           # 独立压测工具（单文件 .bat）
tools/package-tools/                      # 比赛包工程工具（init / check / build）
tools/package-studio/                     # 图形化比赛包制作工具（Python/Tkinter）
tools/plugin-sdk/                         # 插件开发 SDK
scripts/                                  # 冒烟 / 压测 / 维护脚本
skills/                                   # 内部方法论文档（压测驱动的性能诊断与数据库/后端/前端优化）
docs/                                     # 规范与设计文档（见文末索引）
```

## 文档索引

| 文档 | 内容 |
| --- | --- |
| [docs/开发与运维.md](docs/开发与运维.md) | 本地开发、配置、测试与压测、部署、常用命令与约定 |
| [docs/API契约.md](docs/API契约.md) | 接口清单、鉴权、多库、实时同步与错误约定 |
| [docs/比赛包格式规范.md](docs/比赛包格式规范.md) | 比赛包/插件格式、输入项、`ctx` 方法、Effect、公式与循环检测 |
| [docs/数据迁移.md](docs/数据迁移.md) | 整站数据导出 / 导入：全局库、比赛库与 media 的全量备份与恢复 |
| [docs/UI设计规范.md](docs/UI设计规范.md) | 版式、动效、按钮排布、提示分级、确认框、文案细则 |
| [docs/多核并发与吞吐优化.md](docs/多核并发与吞吐优化.md) | prefork 多进程模型、通道层、吞吐与容量 |
| [docs/安全修复部署.md](docs/安全修复部署.md) | 安全修复的上线步骤：迁移、真实 IP、端口收敛、HTTPS 与验证清单 |
| [BusinessCompetitionManagerWebFrontend/README.md](BusinessCompetitionManagerWebFrontend/README.md) | 前端开发：脚本、开发代理、目录结构与设计文档索引 |
| [BusinessCompetitionManagerWebFrontend/DESIGN.md](BusinessCompetitionManagerWebFrontend/DESIGN.md) | 前端设计契约：令牌、组件矩阵、响应式与已知偏差 |
| [tools/loadtest/README.md](tools/loadtest/README.md) | 独立压测工具（单文件 .bat + 图形界面）：行为流、阶段曲线、自动阶梯、日志画像、四种模式与报告解读 |
| [tools/plugin-sdk/README.md](tools/plugin-sdk/README.md) | 插件开发 SDK：ctx 补全、常量构造函数、插件源码静态校验 |
| [tools/package-tools/README.md](tools/package-tools/README.md) | 比赛包工程：创建脚手架 / 校验 / 打包 |
| [tools/package-studio/README.md](tools/package-studio/README.md) | 图形化比赛包工坊（Python/Tkinter）：manifest/插件/表格/仪表盘/区域字段编辑 + 校验打包 |
