# 全局库 Schema（gipfel_global）

<cite>
**本文引用的文件**
- [accounts/models.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py)
- [accounts/0001_squashed_0006_user_firm.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/migrations/0001_squashed_0006_user_firm.py)
- [accounts/0002_user_firm.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/migrations/0002_user_firm.py)
- [jobs/models.py](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py)
- [logs/models.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py)
- [memberships/models.py](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py)
- [packages/models.py](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py)
- [teams/models.py](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py)
- [profiles/models.py](file://BusinessCompetitionManagerWeb/apps/global_/profiles/models.py)
- [redaction.py](file://BusinessCompetitionManagerWeb/apps/common/redaction.py)
- [databases.py](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py)
</cite>

## 目录

1. [设计目标与范围](#设计目标与范围)
2. [全局数据库与比赛数据库关系](#全局数据库与比赛数据库关系)
3. [ER 总览](#er-总览)
4. [跨表关联语义与 ID 引用约定](#跨表关联语义与-id-引用约定)
5. [核心模型字段说明](#核心模型字段说明)
6. [索引设计与典型查询场景](#索引设计与典型查询场景)
7. [JSONB 与脱敏日志字段](#jsonb-与脱敏日志字段)
8. [迁移与删除风险点](#迁移与删除风险点)
9. [常见问题排查](#常见问题排查)

### 设计目标与范围

全局库 `gipfel_global` 用于存放跨比赛、跨租户的共享数据，主要包括用户身份、商社、后台任务、网络日志、比赛成员身份、上传包和队伍等元数据。比赛业务数据则分散存放在每个比赛的独立数据库中；全局库通常只保存指向对应比赛库记录的整数 ID。

这一设计带来两个直接结果：

- **性能边界清晰。** 高写频的网络日志、广播事件与队列作业集中在全局库，避免污染每场比赛的业务库。
- **引用语义是逻辑约束。** 全局库中的 `competition_id` 一般没有数据库级外键，因此需要应用层或运维流程来维护一致性，而不能依赖数据库自动级联删除。

[无具体源码分析，本节为概念性概述]

### 全局数据库与比赛数据库关系

全局数据库使用默认连接；每个比赛数据库以统一前缀命名，并由路由按 `competition_id` 动态分发。

```mermaid
flowchart LR
    App["后端请求"] --> Global["全局库 gipfel_global"]
    App --> Router["比赛数据库路由器"]
    Router --> Competitions["比赛库列表"]
    Competitions --> DB1["比赛库 1"]
    Competitions --> DBN["比赛库 N"]
    Global --> User["User<br/>Firm<br/>Job<br/>NetworkLog<br/>Membership<br/>Package<br/>Team"]
    DB1 --> Biz["公司业务数据<br/>Companies / Contracts / Regions ..."]
    User -- "引用 global user id" --> Biz
    Biz -- "通过 membership 暴露" --> Global
```

**图表来源**
- [databases.py:40-80](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L40-L80)
- [memberships/models.py:11-20](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L11-L20)
- [jobs/models.py:28-33](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L28-L33)

| 维度 | 全局库 | 单场比赛库 |
|---|---|---|
| 主要职责 | 账号、权限身份、队列、日志、队伍、比赛包 | 公司、合同、区域、账本、结算等业务实体 |
| 用户主键 | `User.id` | 不重复保存完整用户表，通过全局 ID 引用 |
| 比赛标识 | 整型 `competition_id` 或 `Competitions.id` 外键 | 本地自增主键 |
| 数据隔离 | 按连接区分 | 按物理数据库区分 |

**章节来源**
- [databases.py:40-80](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/databases.py#L40-L80)

### ER 总览

全局库涉及以下核心实体：用户、商社、设备、网络日志、后台任务、比赛成员身份、获奖记录、电子奖牌、队伍、比赛包、包插件与包变更申请。其中“比赛”在本项目中指 `competitions.Competition` 记录，但当前全局库建模文件未包含该模型定义，因此图中只显示全局库内已有表之间的关系。

```mermaid
erDiagram
    Firm ||--o{ User : "拥有用户"
    User ||--o{ Device : "登记设备"
    User ||--o{ NetworkLog : "产生日志"
    User ||--o{ Membership : "取得比赛身份"
    User ||--o{ Team : "担任队长"
    User ||--o{ AwardRecord : "获得奖项"
    MedalAsset ||--o{ AwardRecord : "作为电子奖牌"
    Competition ||--o{ Membership : "拥有参赛身份"
    Competition ||--o{ Job : "接收异步任务"
    Competition ||--o{ Package : "接收导入包"
    Competition ||--o{ Team : "拥有队伍"
    Competition ||--o{ PackageChangeRequest : "发起规则变更"
    Firm ||--o{ Competition : "主办"
    Package ||--o{ PackagePlugin : "暴露插件"
    Package ||--o{ PackageChangeRequest : "变更记录导入结果"
    Team ||--o{ TeamMember : "包含队员"
    Team ||--o{ TeamJoinCode : "发布组队码"
    Device ||--o{ NetworkLog : "提供设备快照"
```

**图表来源**
- [accounts/models.py:11-36](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L11-L36)
- [logs/models.py:15-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L15-L123)
- [jobs/models.py:13-52](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L13-L52)
- [memberships/models.py:11-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L11-L80)
- [profiles/models.py:15-62](file://BusinessCompetitionManagerWeb/apps/global_/profiles/models.py#L15-L62)
- [packages/models.py:7-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L7-90)
- [teams/models.py:14-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L14-86)

#### 各表的业务角色

| 模型 | 业务角色 | 是否软删除 | 关键时间戳 |
|---|---|---|---|
| `User` | 系统账号，归属某个商社 | 否 | `date_joined` |
| `Profile` | 个人档案在项目中由获奖相关模型体现 | 信息同步后保留 | `AwardRecord.created_at` |
| `Ticket` | 纪念票以 `CompetitionMembership.ticket_no` 与快照形式体现 | 否 | `Membership.created_at` |
| `BackgroundJob` | 后台任务队列 | 否 | `created_at / started_at / finished_at` |
| `Device` | 登录设备登记 | 随用户级联删除 | `first_login_at / last_login_at` |
| `NetworkLog` | API 与 WebSocket 调用日志 | 只增 | `occurred_at` |
| `BroadcastEvent` | 资源变更广播流水 | 只增 | `created_at` |
| `CompetitionMembership` | 用户在某场比赛的身份 | 用 `is_active` | `created_at` |
| `Package` | 比赛包上传与导入结果 | 否 | `created_at` |
| `PackageChangeRequest` | 比赛中规则变更申请 | 否 | `created_at / reviewed_at / finished_at` |
| `Team` | 队伍及其产业信息 | 否 | `created_at / updated_at` |
| `TeamMember` | 队伍成员 | 随队伍级联删除 | `joined_at` |
| `TeamJoinCode` | 组队邀请码 | 过期或使用耗尽后失效 | `created_at / expires_at` |

[无具体源码逐行分析需求，此处为表职责摘要]

### 跨表关联语义与 ID 引用约定

#### 1. 用户到商社的关联

`User.firm` 指向 `firms.Firm`，并设置 `on_delete=SET_NULL`。这意味着删除商社不会级联删除用户，但会把用户的商社关联置空。该设计更适合“用户可脱离商社继续存在，同时保留历史记录”的场景。

注意历史命名变化：旧的 `school_id` 列与 `schools.School` 表已在更名桥接迁移中移除，现有结构不再包含学校表，而是通过 `firm_id` 关联商社。

#### 2. 用户到比赛的成员身份

`CompetitionMembership.competition` 指向 `competitions.Competition`，级联删除。当比赛被删除时，其所有成员身份会被数据库级联移除；而反过来，若用户被删除，`user` 方向也是 `CASCADE`。唯一性约束保证同一个用户在同一个比赛中只能存在一条成员记录。

#### 3. 队伍的公司引用

`Team.company_id` 是一个普通 `BigIntegerField`，**不是外键**。它指向比赛库中 `companies` 表的主键。由于跨库无法建立数据库外键，完整性完全由导入流程和应用逻辑保证。管理员调整产业时也围绕这个整型 ID 操作。

#### 4. 比赛包的规则变更关联

`PackageChangeRequest.package` 指向已导入成功的 `Package`，并使用 `on_delete=SET_NULL`。规则变更失败时可保持为空，导入成功后再回填，从而把“申请记录”与“实际导入产物”解耦。

#### 5. 获奖记录与比赛库发放记录

`AwardRecord.grant_id` 指向比赛库的奖项发放记录 ID，而 `award_name / award_kind / score / award_level` 是同步到全局的个人视图快照。这样即使比赛库后续重构或重新计算，仍可在个人档案中展示历史获奖内容。

#### 6. 比赛主办商社关联

`Competition.host_firms` 是一个 `ManyToMany`，落盘于中间表 `competitions_competition_host_firms`，包含主键 `id`、`competition_id` 与 `firm_id` 三列，并对 `(competition_id, firm_id)` 施加唯一约束，此外还带有 `competition_id` 与 `firm_id` 两张辅助索引。该关联同样使用 `DEFERRABLE INITIALLY DEFERRED` 的数据库外键，允许事务级别延迟检查。

#### 为什么这些是逻辑引用而非外键

- 部分字段跨越不同数据库，PostgreSQL 同一实例上的普通多 schema 可以引用，而全局库与比赛库是不同的数据库名；Django 又通过路由器分发连接，因此数据库级外键不具备工程适用性。
- 这类引用属于**跨租户引用**：一个全局用户可能属于多个比赛，而同一比赛在不同时间点也可能被重建或迁移。
- 项目选择显式应用层约束和运维流程，而不是隐式数据库约束，以便删除比赛时可以统一清理。

**章节来源**
- [accounts/models.py:18-29](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L18-L29)
- [memberships/models.py:17-30](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L17-L30)
- [teams/models.py:25-45](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L25-L45)
- [packages/models.py:52-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L52-L90)
- [profiles/models.py:44-62](file://BusinessCompetitionManagerWeb/apps/global_/profiles/models.py#L44-L62)

### 核心模型字段说明

#### accounts 子应用

| 字段 | 类型 | 说明 |
|---|---|---|
| `User.id` | 自增主键 | Django ORM 默认主键 |
| `User.username` | 字符串 | 登录名，ORM 继承字段，逻辑上唯一 |
| `User.email` | 邮箱，可空且唯一 | 注册邮箱，可作为可选登录依据 |
| `User.display_name` | 字符串 | 前端显示名称 |
| `User.avatar` | 文本 | 头像 URL |
| `User.firm` | 外键到 `Firm` | 用户归属商社，删除置空，可为空 |
| `User.token_version` | 正整数 | JWT 使失效版本号 |
| `User.update_log_seen_id` | 正整数 | 更新日志浏览游标 |
| `LoginThrottle.key` | 字符串，唯一 | 用户名加客户端 IP 组成的限流键 |
| `LoginThrottle.fail_count` | 正整数 | 窗口内失败次数 |
| `LoginThrottle.locked_until` | 时间，可空 | 锁定截止时间 |
| `UpdateLog.version` | 字符串，唯一 | 版本标识 |
| `UpdateLog.title` | 字符串 | 标题 |
| `UpdateLog.content` | 文本 | 更新内容 |
| `UpdateLog.published_at` | 时间 | 发布时间 |
| `UpdateLog.created_by_username` | 字符串，可空 | 发布人用户名快照 |

`TokenVersion` 通过 `bump_token_version()` 递增并使已签发 Token 失效；这解释了为何它是重要业务字段而非普通计数器。

#### jobs 子应用

| 字段 | 类型 | 说明 |
|---|---|---|
| `BackgroundJob.id` | 自增主键 | 任务编号 |
| `BackgroundJob.kind` | 枚举字符串 | 结算、财年开启/结束、包导入等 |
| `BackgroundJob.competition_id` | 大整数 | 所属比赛 ID |
| `BackgroundJob.status` | 枚举字符串 | `PENDING / RUNNING / SUCCESS / FAILED` |
| `BackgroundJob.progress` | 小正整数 | `0`–`100` |
| `BackgroundJob.message` | 字符串 | 当前步骤 |
| `BackgroundJob.payload` | JSON | 入队参数 |
| `BackgroundJob.result` | JSON | 结果摘要 |
| `BackgroundJob.error` | 文本 | 错误信息 |
| `BackgroundJob.created_by` | 大整数，可空 | 创建者全局用户 ID |
| `BackgroundJob.created_by_username` | 字符串，可空 | 创建人用户名快照 |
| `BackgroundJob.created_at` | 时间 | 入队时间 |
| `BackgroundJob.started_at` | 时间，可空 | 开始执行时间 |
| `BackgroundJob.finished_at` | 时间，可空 | 结束时间 |

`is_active` 属性把 `PENDING` 和 `RUNNING` 视为未完成状态，适合消费器判断是否需要重试。

#### logs 子应用

| 字段 | 类型 | 说明 |
|---|---|---|
| `Device.id` | 自增主键 | 设备记录 |
| `Device.user` | 外键到 `User` | 登录用户，级联删除 |
| `Device.device_key` | 字符串 | 设备指纹 |
| `Device.ua / os / browser / screen` | 字符串 | 终端信息快照 |
| `Device.ip` | IP 地址 | 最近 IP |
| `NetworkLog.trace_id` | 字符串 | 请求链路 ID，有索引 |
| `NetworkLog.user` | 外键到 `User` | 请求用户，删除置空 |
| `NetworkLog.competition_id` | 大整数，可空 | 请求关联比赛 |
| `NetworkLog.method / path / status` | 字符、路径、状态码 | HTTP/WSS 基础信息 |
| `NetworkLog.duration_ms` | 整数，可空 | 毫秒耗时 |
| `NetworkLog.payload_digest / response_digest` | 文本 | 脱敏摘要，不是原始正文 |
| `NetworkLog.occurred_at` | 时间 | 发生时间 |

`NetworkLog.save()` 在 `pk` 不为空时抛出异常，这是“只增不删”的代码保障。同时如果写入时缺少 `device_snapshot` 但有 `device`，会内联保存 `ua、os、browser、screen、ip` 五个字段，防止设备表变化破坏历史追溯。

`BroadcastEvent` 同样禁止普通删除，要求通过硬删除接口清理。

#### memberships 子应用

| 字段 | 类型 | 说明 |
|---|---|---|
| `CompetitionMembership.user` | 外键到 `User` | 账号持有者 |
| `CompetitionMembership.competition` | 外键到 `Competitions.Competition` | 所属比赛 |
| `CompetitionMembership.identity` | 枚举字符串 | 管理员或参赛代表 |
| `CompetitionMembership.managed_companies` | JSON | 管理员所管公司 |
| `CompetitionMembership.is_active` | 布尔值 | 软删除标记 |
| `CompetitionMembership.ticket_no` | 正整数 | 比赛内自增纪念券号 |
| `CompetitionMembership.ticket_snapshot` | JSON | 纪念票左侧票面快照 |
| `CompetitionMembership.created_at` | 时间 | 加入时间 |

会员号生成使用 `select_for_update()` 加锁竞争同一比赛的最大票号，因此并发安全落在数据库行锁上。`ticket_snapshot.capture_ticket()` 会再次保存一次 `ticket_snapshot` 字段，注意该方法在现有模型 `save()` 重写路径中没有条件跳过，可能导致额外写一次。

#### packages 子应用

| 字段 | 类型 | 说明 |
|---|---|---|
| `Package.id` | 自增主键 | 包记录 |
| `Package.competition` | 外键到 `Competitions.Competition` | 所属比赛 |
| `Package.file_name / file_path` | 字符串 | 文件名与存储路径 |
| `Package.sha256` | 字符串，索引 | 文件校验值 |
| `Package.status` | 枚举字符串 | 成功或失败 |
| `Package.import_report` | JSON | 导入报告 |
| `PackageChangeRequest.status` | 枚举字符串 | `PENDING / APPROVED / IMPORTED / REJECTED / FAILED` |
| `PackageChangeRequest.requested_by / reviewed_by` | 大整数，可空 | 申请人、审批人全局用户 ID |
| `PackageChangeRequest.reason / review_note` | 文本 | 理由与审批意见 |
| `PackageChangeRequest.finished_at` | 时间，可空 | 完成时间 |

`Package.plugin` 不在 `Package` 本身，而是通过 `PackagePlugin` 表做一对多映射，并用唯一约束防止同一插件重复注册。

#### teams 子应用

| 字段 | 类型 | 说明 |
|---|---|---|
| `Team.id` | 自增主键 | 队伍编号 |
| `Team.competition` | 外键到 `Competitions.Competition` | 所属比赛 |
| `Team.name` | 字符串 | 队名，同比赛唯一 |
| `Team.captain` | 外键到 `User` | 队长 |
| `Team.industry_choice` | JSON | 候选产业集合 |
| `Team.industry_adjust_accepted` | JSON | 可接受调剂产业 |
| `Team.industry_final` | 字符串 | 管理员最终定稿产业 |
| `Team.company_id` | 大整数，可空 | 比赛库公司主键，非外键 |
| `Team.created_at / updated_at` | 时间 | 创建与更新时间 |
| `TeamMember.team` | 外键到 `Team` | 队伍成员 |
| `TeamMember.user` | 外键到 `User` | 成员 |
| `TeamJoinCode.code` | 字符串，唯一 | 一次性或限次码 |
| `TeamJoinCode.max_uses / used_count` | 正整数 | 最大次数与已用次数 |
| `TeamJoinCode.expires_at` | 时间，可空 | 过期时间 |

`TeamJoinCode.is_valid` 先检查使用次数上限，再检查过期时间；这是一个只读属性，不应在读取时被当作持久状态修改。

#### profiles 子应用与 Ticket

文档中提到"profile、ticket"，在当前全局库代码中更准确地说：

- “个人档案”的主要表现是 `MedalAsset` 与 `AwardRecord`。
- “Ticket”并未出现独立的 `Ticket` 表，而是体现在 `CompetitionMembership.ticket_no` 与 `ticket_snapshot` 中。

| 字段 | 类型 | 说明 |
|---|---|---|
| `MedalAsset.award_level` | 字符串，唯一 | 获奖等级 |
| `MedalAsset.display_asset` | 文本 | SVG、URL 或样式描述 |
| `MedalAsset.meta` | JSON | 奖牌元数据 |
| `AwardRecord.user` | 外键到 `User` | 获得者 |
| `AwardRecord.competition_id` | 大整数 | 全局库比赛 ID |
| `AwardRecord.grant_id` | 大整数，可空 | 比赛库奖项发放记录 |
| `AwardRecord.rank / score / award_level` | 数值、浮点、字符串 | 历史获奖快照 |
| `AwardRecord.detail` | JSON | 财务报表摘要等详情 |

`AwardRecord` 有一个复合唯一约束 `(user, competition_id, grant_id)`，允许同一人在一场比赛中拿到多类奖项，但同一发放记录不能重复插入。

**章节来源**
- [accounts/models.py:11-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L11-L83)
- [jobs/models.py:13-52](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L13-L52)
- [logs/models.py:15-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L15-L123)
- [memberships/models.py:11-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L11-L80)
- [packages/models.py:7-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L7-90)
- [teams/models.py:14-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L14-86)
- [profiles/models.py:15-62](file://BusinessCompetitionManagerWeb/apps/global_/profiles/models.py#L15-L62)

### 索引设计与典型查询场景

#### NetworkLog 的访问模式

`NetworkLog` 没有按月份建子表的分区字段，但具备足够覆盖常见分析的索引：

| 索引 | 字段组合 | 主要用途 |
|---|---|---|
| `network_logs_user_occurred_at` | `user + occurred_at` | 查看某个用户的请求历史 |
| `network_logs_device_occurred_at` | `device + occurred_at` | 按设备定位请求 |
| `network_logs_competition_occurred_at` | `competition_id + occurred_at` | 按比赛统计接口延迟与失败率 |
| `logs_networ_occurred_idx` | `-occurred_at` | 全局最新日志翻页 |

典型查询包括：

1. 最近一页日志按 `occurred_at` 倒序分页。
2. 指定用户在某比赛上的接口耗时分布。
3. 某条请求通过 `trace_id` 定位链路的起点。
4. 清理命令按 `occurred_at` 扫描并删除超期日志。

需要注意，当前代码注释提到“日期范围分片查询”，但模型本身并未声明按月分区表。若未来改为 `date_trunc('month', occurred_at)` 范围筛选或真正按月分区，应补充对应的分区键或月度索引，否则全表排序和范围扫描会成为瓶颈。

#### BackgroundJob 的调度查询

| 索引 | 字段组合 | 主要用途 |
|---|---|---|
| `idx_job_status_id` | `status + id` | 取待执行或运行中的任务 |
| `idx_job_comp_kind` | `competition_id + kind` | 列出某比赛中的某类任务 |

典型场景是后台进程反复取出 `PENDING` 或 `RUNNING` 任务，并把状态推进到 `SUCCESS` 或 `FAILED`。

#### 其他常用索引

| 模型 | 索引或唯一约束 | 查询假设 |
|---|---|---|
| `Device` | `(user, last_login_at)` | 查某用户最近登录设备 |
| `Device` | `(user, device_key)` 唯一约束 | 防重复登记相同设备 |
| `Package` | `sha256` | 判断是否已上传过同名文件 |
| `NetworkLog` | `trace_id` 单列索引 | 按请求追踪号查找 |
| `PackageChangeRequest` | `(competition, status)` | 管理面板按比赛过滤待审批项 |
| `AwardRecord` | `(user, competition_id)` | 获取某人某比赛获奖概览 |
| `AwardRecord` | `(user, competition_id, grant_id)` 唯一约束 | 防止重复同步同一发放 |
| `Team` | `(competition, name)` 唯一约束 | 队伍命名冲突校验 |
| `TeamJoinCode` | `code` 唯一约束 | 组队码去重 |
| `User.firm` | `accounts_user_firm_id_idx` | 按商社查用户 |
| `Competition.host_firms` | `competitions_competition_host_firms_competition_id_idx` | 按比赛查主办商社 |
| `Competition.host_firms` | `competitions_competition_host_firms_firm_id_idx` | 反向按商社查比赛 |

**章节来源**
- [logs/models.py:64-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L64-L123)
- [jobs/models.py:39-52](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L39-L52)
- [packages/models.py:7-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L7-90)
- [profiles/models.py:52-62](file://BusinessCompetitionManagerWeb/apps/global_/profiles/models.py#L52-L62)

### JSONB 与脱敏日志字段

#### 哪些字段是 JSON

| 模型 | JSON 字段 | 含义 |
|---|---|---|
| `MedalAsset` | `meta` | 奖牌扩展元数据 |
| `AwardRecord` | `detail` | 财务摘要等详情 |
| `BackgroundJob` | `payload / result` | 任务参数与结果 |
| `NetworkLog` | `device_snapshot` | 写入时内联的设备信息快照 |
| `BroadcastEvent` | `payload` | 轻量事件负载 |
| `CompetitionMembership` | `managed_companies / ticket_snapshot` | 管理员管辖公司与纪念票静态面 |
| `Package` | `import_report` | 导入报告 |
| `PackageChangeRequest` | `import_report` | 变更导入报告 |
| `Team` | `industry_choice / industry_adjust_accepted` | 产业偏好 |

这些字段都允许为空，并提供合理默认值。例如 `device_snapshot` 默认空字典，`payload` 与 `result` 默认 `{}`，使旧数据与快速写入路径都能走通。

#### 日志为什么不存原始报文

`NetworkLog.payload_digest` 和 `response_digest` 使用的是脱敏摘要，而不是完整请求体。真正的脱敏逻辑集中在 `redaction.py` 中：

- 敏感键按配置和白名单匹配。
- 密码、令牌、密钥与授权头不会被原样写入日志。
- 列表最多保留五十项，防止极端数组导致 JSON 膨胀。
- 嵌套超过六级时停止递归并返回占位字符串。
- 不可解析的二进制或文本只会保存长度信息。

```mermaid
flowchart TD
    Request["请求正文"] --> TryJSON{"能解析成 JSON？"}
    TryJSON -->|是| Redact["递归脱敏敏感键"]
    TryJSON -->|否| TextSummary["记录长度占位"]
    Redact --> Serialize["序列化为脱敏文本"]
    Serialize --> Digest["截断到最大摘要长度"]
    TextSummary --> Digest
    Digest --> Store["写入 payload_digest 或 response_digest"]
```

**图表来源**
- [redaction.py:1-59](file://BusinessCompetitionManagerWeb/apps/common/redaction.py#L1-L59)

由于 `NetworkLog` 的 `query` 字段也已标注为“脱敏查询串”，实际入库前应确保上层中间件不再把密码、令牌等原文放入 URL 参数，或者由日志缓冲写入阶段统一调用脱敏摘要函数。

**章节来源**
- [redaction.py:1-59](file://BusinessCompetitionManagerWeb/apps/common/redaction.py#L1-L59)
- [logs/models.py:64-111](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L64-L111)

### 迁移与删除风险点

#### 1. `competition_id` 是逻辑引用

`Jobs.competition_id`、`Logs.NetworkLog.competition_id`、`Teams.company_id`、`Profiles.AwardRecord.competition_id` 等都没有数据库级外键保护。删除比赛或公司时，数据库不会自动清理这些残留行。

#### 2. 学校→商社命名的桥接迁移设计

本次更新引入了两条幂等桥接迁移，用于修正历史“学校 → 商社”命名带来的存量兼容问题。理解这两条迁移的关系非常关键：

- `accounts/0001_squashed_0006_user_firm.py` 是 squash 后的初始迁移，它的 `replaces` **仅包含真正发布过的迁移**（`0001_initial`、`0002_alter_user_email`、`0003_loginthrottle`、`0004_user_avatar`、`0005_user_update_log_seen_id_updatelog`），**不包含** `school_id` 相关列的创建语句；同理 `competitions/0001_squashed_0009_competition_host_firms.py` 的 `replaces` 只包含 `0001_initial` 至 `0008_competitionstatusevent`，`host_schools` 的创建已从其 creates 中移除。
- `accounts/0002_user_firm.py` 与 `competitions/0002_host_firms.py` 才是真正的换算步骤，使用 `SeparateDatabaseAndState` 把**模型状态**收敛到当前字段名，同时用 `RunSQL`（`reverse_sql=noop`）**对真实数据库**执行基于 `information_schema.columns` 与 `to_regclass()` 的幂等判断。

这三类库的兼容性约定如下：

| 库的类型 | 行为 |
|---|---|
| 旧结构库（含 `school_id` / `host_schools`） | 删除旧列与旧表；补建 `firm_id` 列、`accounts_user_firm_id_fk_firms_firm_id` 外键与 `accounts_user_firm_id_idx` 索引；创建 `competitions_competition_host_firms` 并附两张索引 |
| 全新库（从未有过旧结构） | 直接补建 `firm_id` 及外键/索引，以及 `host_firms` 中间表；`DROP` 分支因列不存在而被跳过 |
| 更名提交后已建出新表的库 | 外键与索引已存在，`NOT EXISTS` 分支直接跳过，整体幂等 |

`0002_user_firm` 的状态操作新增 `User.firm`（`ForeignKey('firms.Firm')`，`null=True, blank=True, on_delete=SET_NULL`，`related_name='users'`），并在 `0002_host_firms` 中新增 `Competition.host_firms`（`ManyToMany('firms.firm')`，`blank=True, related_name='hosted_competitions'`）。

#### 3. 比赛被删除时的清理范围

根据模型外键行为，需要区分“数据库级联”与“逻辑残留”两类：

| 对象 | 是否存在数据库级联删除 | 清理方式 |
|---|---|---|
| `CompetitionMembership` | 是，`competition` 方向 `CASCADE` | 删除比赛会自动清成员 |
| `Package` | 是，`competition` 方向 `CASCADE` | 删除比赛会自动清导入记录 |
| `PackageChangeRequest` | 是，`competition` 方向 `CASCADE` | 删除比赛会自动清变更申请 |
| `Team` | 是，`competition` 方向 `CASCADE` | 删除比赛会自动清队伍 |
| `BackgroundJob.competition_id` | **否** | 必须按比赛 ID 显式清理 |
| `NetworkLog.competition_id` | **否** | 应按 `occurred_at` 与比赛 ID 清理 |
| `Team.company_id` | **否** | 需清理比赛库公司，但全局队伍仍可通过 `competition` 定位 |
| `BroadcastEvent.competition_id` | **否** | 广播表是全局流水，应按业务规则归档 |

也就是说，“删除比赛”至少需要处理：

1. 后台任务中仍为 `PENDING` 或 `RUNNING` 的记录。
2. 尚未落盘的历史网络日志中指向该比赛的条目。
3. 已结束但仍存在于全局库的广播事件，除非它们是跨比赛的观测数据。
4. 队伍与公司 ID 的对应关系，确认业务侧已经关闭或迁移。

#### 4. 用户删除的副作用

- `Membership.user` 是 `CASCADE`，删除用户会清除其所有比赛身份。
- `Device.user` 是 `CASCADE`，设备历史随之消失。
- `NetworkLog.user` 是 `SET_NULL`，日志会保留但失去明确用户归属。
- `TeamMember.user` 是 `CASCADE`，但该关系依赖于所在队伍是否仍存在。
- `Team.captain` 是 `CASCADE`，队伍若被删除则队长引用无效；若仅删除用户，则需要确认是否有队伍变成无队长状态。

#### 5. 迁移风险清单

| 风险 | 影响 | 缓解措施 |
|---|---|---|
| 删除比赛未清理 `BackgroundJob.competition_id` | 任务列表或审计报表出现孤儿记录 | 增加迁移脚本，按 `competition_id` 删除或归档 |
| 删除公司未清理 `Team.company_id` | 队伍仍指向不存在公司 | 迁移前先校验 `company_id` 是否存在于目标比赛库 |
| 包变更申请成功但未回填 `package_id` | 申请记录无法链接到导入产物 | 变更流程完成后补写，并保持 `SET_NULL` 语义 |
| 日志表持续增长 | 索引虽好，但全表体积影响备份与恢复 | 定期清理历史 `occurred_at`，必要时按月分区 |
| `BroadcastEvent` 禁止普通删除 | 误用 `delete()` 会抛异常 | 使用硬删除接口或专用清理命令 |
| `ticket_no` 并发生成 | 理论上由数据库行锁保护，但测试环境可能出现竞态 | 压测后验证 `uniq_membership_competition_ticket_no` |
| 用户 email 允许为空 | 唯一约束不阻止重复空值 | 登录流程应优先走 username，并对 null 邮箱做分支处理 |
| `0002` 迁移对旧库重复执行 | 列/表/索引不存在时不应报错 | 迁移已通过 `IF EXISTS` 与 `to_regclass()` 幂等化，直接重跑是安全的 |
| squash 迁移改名导致已建库重跑 | 文件名中的 `0006` / `0009` 后缀是刻意的 | 不要重命名文件，`replaces` 只列真正发布的迁移 |
| 桥接迁移回滚 | `reverse_sql=noop` 不撤销 DDL | 回滚仅恢复 Django state；DDL 保留，需手工对齐模型状态 |

**章节来源**
- [jobs/models.py:28-52](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L28-L52)
- [logs/models.py:64-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L64-L123)
- [teams/models.py:25-45](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L25-L45)
- [memberships/models.py:30-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L30-L80)
- [packages/models.py:9-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L9-L90)
- [accounts/0001_squashed_0006_user_firm.py:1-92](file://BusinessCompetitionManagerWeb/apps/global_/accounts/migrations/0001_squashed_0006_user_firm.py#L1-L92)
- [accounts/0002_user_firm.py:1-67](file://BusinessCompetitionManagerWeb/apps/global_/accounts/migrations/0002_user_firm.py#L1-L67)
- [competitions/migrations/0001_squashed_0009_competition_host_firms.py:1-78](file://BusinessCompetitionManagerWeb/apps/global_/competitions/migrations/0001_squashed_0009_competition_host_firms.py#L1-L78)
- [competitions/migrations/0002_host_firms.py:1-57](file://BusinessCompetitionManagerWeb/apps/global_/competitions/migrations/0002_host_firms.py#L1-L57)

### 常见问题排查

#### 无法新增重复的会员票号

`CompetitionMembership` 对 `(competition, ticket_no)` 施加了唯一约束。如果手动插入或回滚失败后重试，可能出现该键已被占用的情况。恢复顺序应为：检查同比赛最大值、释放被卡住的任务、清理孤儿会员记录后再重试。

#### 日志写入失败但用户仍在

`NetworkLog` 在已有 `pk` 时禁止保存，写入异常通常是幂等检查失败。排查时要确认上游是否在重试路径中构造了已有主键的对象。

#### 后台任务停留在 RUNNING

`started_at` 会在任务开始时填写，而 `finished_at` 仅在正常结束时填写。如果进程崩溃，可以通过 `status` 与 `started_at` 判断任务是否死掉，再由 `run_jobs` 或运维脚本回收。

#### 更新日志重复弹出

`User.update_log_seen_id` 是只弹一次的游标。若看到同一条更新日志反复出现，应检查是否有写入流程没有正确更新该游标。

#### 队伍产业状态不一致

`industry_choice` 与 `industry_adjust_accepted` 是 JSON 列表，而 `industry_final` 是由管理员决定的最终状态。若前端以 JSON 字段为准而非 `industry_final`，会出现显示与实际不符的问题。应以管理员调整的 `industry_final` 作为最终业务字段。

#### 组队码仍可领取但提示不可用

`is_valid` 是只读属性，不会消耗次数。领取码的操作应由队列或视图逻辑更新 `used_count`；如果并发领取发生在事务外部，应改用带唯一性或行锁的提交路径。

#### 比赛包 SHA 重复

`Package.sha256` 是唯一哈希。上传同名同内容文件时，如果旧文件已被删除或路径变化，导入报告可能指向不同 `file_path`，审计时需以 `sha256` 为准。

**章节来源**
- [memberships/models.py:38-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L38-L80)
- [logs/models.py:95-111](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L95-L111)
- [jobs/models.py:13-52](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L13-L52)
- [teams/models.py:14-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L14-L86)
- [packages/models.py:7-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L7-90)

## 结论

`gipfel_global` 的核心特征是：**全局用户与共享元数据集中管理，比赛业务数据分散隔离**。全局库中大量采用“整型 ID 引用 + 应用层唯一约束”的方式表达跨数据库关系，而不是强依赖数据库外键。这样做提升了扩展能力，但也要求运维与迁移脚本主动清理三类对象：

1. 没有数据库外键的 `competition_id` 引用，尤其是 `BackgroundJob` 与 `NetworkLog`。
2. 比赛库公司 ID 与全局 `Team.company_id`。
3. 只增型高写表，如网络日志、广播事件。

在此基础上，索引设计主要服务于日志倒序翻页、按用户/设备/比赛的时间范围查询，以及任务调度的状态筛选。只要查询语句能够命中这些索引，日常运营与排障的性能是可预期的。

针对“学校 → 商社”的历史命名变更，squash 迁移负责描述更名前的稳定结构，`0002` 系列迁移再通过 `SeparateDatabaseAndState` + `RunSQL.noop` 按列/表是否存在的判断完成幂等转换，同时让 Django state 与真实表结构一致。这种拆分意味着：文件名中的 `0006` / `0009` 后缀是必要的，`replaces` 绝不能包含已废弃的 `school_id` / `host_schools` 键；对任何一类库重跑都是安全的，但回滚不会撤销 DDL，需要在业务侧人工对齐模型状态。