# 数据库 Schema 设计

<cite>
**本文档引用的文件**
- [accounts/models.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py)
- [schools/models.py](file://BusinessCompetitionManagerWeb/apps/global_/schools/models.py)
- [competitions/models.py](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py)
- [jobs/models.py](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py)
- [logs/models.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py)
- [memberships/models.py](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py)
- [packages/models.py](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py)
- [teams/models.py](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py)
- [databases.py](file://BusinessCompetitionManagerWeb/apps/settings/databases.py)
- [provisioning.py](file://BusinessCompetitionManagerWeb/apps/competition/provisioning.py)
- [archive_competition.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/archive_competition.py)
- [run_maintenance.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/run_maintenance.py)
- [prune_zero_holdings.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/prune_zero_holdings.py)
- [contract_ledger_audit.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/audit_contract_ledger.py)
- [dataschema_config.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_config.py)
- [contracts/models.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py)
- [contracts/services.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/services.py)
- [ledger/models.py](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py)
- [companies/models.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py)
- [fiscal/models.py](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/models.py)
- [industry/models.py](file://BusinessCompetitionManagerWeb/apps/competition/industries/models.py)
- [basedata/models.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py)
- [data_transfer.py](file://BusinessCompetitionManagerWeb/apps/global_/packages/data_transfer.py)
- [sysconfig/models.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/models.py)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录](#附录)

## 引言

本项目采用 **多租户 + 多数据库** 的 PostgreSQL 数据层设计：一个“全局库”（global）承载跨比赛共享的系统级数据，每个比赛独立一个“比赛库”。全局库中的 `Competitions` 表通过 `db_name` 字段指向比赛库名，但**不建立数据库外键**；各业务实体之间也尽量使用应用层约束（UniqueConstraint、状态机校验）而非物理外键。这种设计的主要原因是：全局库与比赛库位于不同的数据库实例（或不同 schema），且比赛的创建/销毁是动态的，数据库层的 DDL 无法表达这种运行时边界。

本文档从数据库视角系统梳理以下主题：

1. 全局库 ER 关系图与主外键关系；
2. 比赛库 ER 关系图（按子应用分组），并解释 global_↔competition 仅通过 ID 关联的原因；
3. JSONB / GIN 索引设计与查询优化实践；
4. 命名规范与字段类型约定（时间戳、JSONB、软删除标记）；
5. 数据生命周期、留存策略与归档/清理路径（`archive_competition`、网络日志分区维护）；
6. 数据迁移与版本管理流程（migrations 组织与迁移冲突规避）。

本文所有技术断言均来自代码模型定义与迁移文件注释，未引入外部推测信息。

## 项目结构

数据相关的 Python 模块按 Django App 粒度横向切分，全局数据位于 `apps/global_/`，每个比赛功能域位于 `apps/competition/<subapp>/`：

```mermaid
graph TB
    subgraph "PostgreSQL 全局库（default）"
        accounts["accounts.User<br/>登录账户"]
        schools["schools.School<br/>学校"]
        competitions["competitions.Competition<br/>比赛元数据"]
        memberships["memberships.CompetitionMembership<br/>比赛内身份"]
        teams["teams.Team / TeamMember<br/>队伍"]
        jobs["jobs.BackgroundJob<br/>后台任务"]
        logs["logs.NetworkLog<br/>网络日志"]
        packages["packages.Package<br/>比赛包"]
        sysconfig["sysconfig.SysConfig<br/>系统配置"]
    end

    subgraph "PostgreSQL 比赛库（按 db_name 隔离）"
        companies["companies.Company<br/>公司"]
        contracts["contracts.Contract<br/>合同"]
        ledger["ledger.LedgerEntry<br/>流水"]
        fieldlogs["fieldlogs.FieldLog<br/>现场日志"]
        audit["audit.AuditEntry<br/>审计日志"]
        basedata["basedata.*<br/>产业基础数据"]
        fiscal["fiscal.FiscalSnapshot<br/>财年快照"]
        industries["industries.*<br/>产业建模"]
    end

    competitions -->|"db_name 引用"| competitions
    members["users | devices | broadcast<br/>logs + sysconfig"] -->|跨库整数 ID| companies
```

**图表来源**
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)
- [companies/models.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py)

**本节来源**
- [databases.py](file://BusinessCompetitionManagerWeb/apps/settings/databases.py)
- [provisioning.py](file://BusinessCompetitionManagerWeb/apps/competition/provisioning.py)

## 核心组件

全局库承担三类职责：**身份与会话**（accounts）、**多租户路由与凭据**（competitions / schools / memberships / teams）、**系统可观测性与编排**（jobs / logs / packages / sysconfig）。

### 全局库核心实体一览

| 实体 | 所在 App | 主要用途 | 关键字段 |
| --- | --- | --- | --- |
| `User` | accounts | 系统账户，一账号一学校 | `username`(唯一)、`email`(唯一, nullable)、`school`、`token_version` |
| `LoginThrottle` | accounts | 登录失败限流 | `key`(唯一)、`fail_count`、`locked_until` |
| `UpdateLog` | accounts | 发布更新公告，用户按游标只弹一次 | `version`(唯一)、`published_at` |
| `School` | schools | 学校主数据 | `name`(唯一)、`region` |
| `Competition` | competitions | 比赛元数据与生命周期状态 | `code`(唯一)、`status`、`db_name`(唯一, nullable)、`rules_frozen`、`archived_at` |
| `CompetitionStatusEvent` | competitions | 状态变更审计 | `competition`、`from_status`、`to_status`、`action` |
| `CompetitionMembership` | memberships | 账号在某个比赛的身份 | `user`+`competition`(唯一)、`identity`、`ticket_no`(竞争态自增) |
| `Team` | teams | 队伍及其志愿产业 | `competition`+`name`(唯一)、`company_id`(跨库 bigint) |
| `TeamMember` | teams | 队伍成员 | `team`+`user`(唯一) |
| `TeamJoinCode` | teams | 组队邀请码 | `code`(唯一)、`max_uses`、`expires_at` |
| `BackgroundJob` | jobs | 轻量队列（不依赖 Redis/Celery） | `kind`、`competition_id`、`status`、`progress` |
| `Device` | logs | 登录设备登记 | `user`+`device_key`(唯一约束) |
| `NetworkLog` | logs | 全量网络日志，只增 | `trace_id`、`occurred_at`、`method`、`path` |
| `BroadcastEvent` | logs | 资源变更广播流水，按 seq 重放 | `seq`(BigAuto PK)、`resource`、`payload` |
| `Package` | packages | 比赛包导入记录 | `competition`、`sha256`、`import_report`(JSONB) |
| `PackagePlugin` | packages | 比赛 ↔ 插件版本关联 | `package`+`plugin`(唯一) |
| `PackageChangeRequest` | packages | 规则变更申请与审批 | `competition`+`status`、`package` |

**本节来源**
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)
- [schools/models.py:1-17](file://BusinessCompetitionManagerWeb/apps/global_/schools/models.py#L1-L17)
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)
- [memberships/models.py:1-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L1-L80)
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)
- [jobs/models.py:1-53](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L1-L53)
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)
- [packages/models.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L1-L90)

## 架构总览

下图展示全局库到比赛库的整体数据流向：请求经全局库鉴权后，按 `competition_id` 切换到对应比赛库执行写操作；同时在全局库写入网络日志与广播事件，供前端订阅。

```mermaid
sequenceDiagram
    participant FE as "前端"
    participant API as "Django API（全局库）"
    participant Auth as "accounts.User / CompetitionMembership"
    participant Comp as "competitions.Competition"
    participant CDB as "比赛库连接（按 competition_id 切换）"
    participant Log as "logs.NetworkLog / BroadcastEvent"

    FE->>API: "发起受保护请求（含 Authorization）"
    API->>Auth: "解析 JWT，校验 token_version"
    API->>Comp: "根据 competition_id 查比赛元数据"
    alt 规则冻结中且非审批接口
        API-->>FE: "423 Service Unavailable"
    else 正常
        API->>CDB: "切换到目标比赛库，执行业务 SQL"
        CDB-->>API: "业务结果"
        API->>Log: "写入 NetworkLog + BroadcastEvent"
        API-->>FE: "HTTP 200 + 数据"
    end
```

**图表来源**
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)

### 全局库 ER 关系图

```mermaid
erDiagram
    USER ||--o{ DEVICES : "拥有多个设备"
    USER ||--o{ MEMBERSHIPS : "拥有多个比赛身份"
    USER ||--o{ TEAM_MEMBERS : "作为队员"
    USER ||--o{ BACKGROUND_JOBS : "创建者"
    SCHOOL ||--o{ USER : "所属"
    SCHOOL ||--o{ COMPETITIONS : "主办"
    COMPETITION ||--o{ MEMBERSHIPS : "包含"
    COMPETITION ||--o{ TEAMS : "包含"
    COMPETITION ||--o{ PACKAGES : "上传过"
    COMPETITION ||--o{ PACKAGE_CHANGE_REQUESTS : "发起变更申请"
    COMPETITION ||--o{ STATUS_EVENTS : "状态变更事件"
    PACKAGE ||--o{ PACKAGE_PLUGINS : "包含插件版本"
    PACKAGE ||--o{ PACKAGE_CHANGE_REQUESTS : "导入结果"
    PLUGINS_REGISTRY ||--o{ PACKAGE_PLUGINS : "被引用"
    BACKGROUND_JOB }|--|| COMPETITION : "按 id 关联（bigint）"
    NETWORK_LOG }|-|| USER : "外键（可空）"
    NETWORK_LOG }|--|| DEVICE : "外键（可空）"
    NETWORK_LOG ||--o{ BROADCAST_EVENT : "同一比赛上下文"
    TEAM ||--o{ TEAM_MEMBERS : "包含"
    TEAM ||--|| COMPANY_REF : "引用比赛库 company_id"
```

**图表来源**
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)
- [schools/models.py:1-17](file://BusinessCompetitionManagerWeb/apps/global_/schools/models.py#L1-L17)
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)
- [memberships/models.py:1-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L1-L80)
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)
- [jobs/models.py:1-53](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L1-L53)
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)
- [packages/models.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L1-L90)

### 比赛库 ER 关系图（按子应用分组）

比赛库是动态创建的，结构由数据模式（基于 data/schema）与迁移共同驱动。关键分组如下：

```mermaid
graph TB
    subgraph "companies 子应用"
        company["Company<br/>公司主数据"]
        stock["StockHolding<br/>库存持有"]
    end

    subgraph "contracts 子应用"
        contract["Contract<br/>合同"]
        party["ContractParty<br/>合同方"]
        snapshot["ContractSnapshot<br/>快照"]
        review["ReviewRecord<br/>修改审批"]
        dryrun["DryRunResult<br/>干跑结果"]
    end

    subgraph "ledger 子应用"
        entry["LedgerEntry<br/>流水行"]
    end

    subgraph "industries 子应用"
        industry["Industry<br/>产业"]
        formula["FormulaNode / FormulaGraph<br/>公式图"]
    end

    subgraph "basedata 子应用"
        basemodel["BaseModel<br/>动态模型基类"]
        dataschema["DataSchema<br/>数据模式"]
    end

    subgraph "fiscal 子应用"
        snapshot["FiscalSnapshot<br/>财年快照"]
    end

    subgraph "fieldlogs 子应用"
        fl["FieldLog<br/>现场日志"]
    end

    subgraph "audit 子应用"
        ae["AuditEntry<br/>审计日志"]
    end

    companies .-> contracts : "company_id FK"
    contracts .-> ledger : "触发写入流水"
    contracts .-> snapshot : "提交时生成快照"
    contracts .-> review : "修改审批链"
    contracts .-> parties : "多方关联"
    industries .-> contracts : "作为合同类型参考"
    basedata .-> contracts : "输入项取值来源"
    fiscal .-> company : "按公司快照"
```

**图表来源**
- [companies/models.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py)
- [contracts/models.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py)
- [contracts/services.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/services.py)
- [ledger/models.py](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py)
- [industries/models.py](file://BusinessCompetitionManagerWeb/apps/competition/industries/models.py)
- [basedata/models.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py)
- [dataschema_config.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_config.py)
- [fiscal/models.py](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/models.py)
- [fieldlogs/models.py](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py)
- [audit/models.py](file://BusinessCompetitionManagerWeb/apps/competition/audit/models.py)

### global_ ↔ competition 为何仅通过 ID 关联

全局库的 `Team.company_id`、`BackgroundJob.competition_id` 等均使用 `BigIntegerField` 存储比赛 ID，而**不声明 `models.ForeignKey`**。原因有三点，可从源码注释直接得到：

1. **跨库不可用外键**：`Team` 位于全局库，而真正的 `Company` 位于**每个比赛独立的数据库**。数据库外键是 DDL 层的强制约束，无法指向一个尚未存在（或可能不存在）的远端数据库表。
2. **动态建库**：比赛库由 `provision_competition_db` 命令在运行时按需创建（名称存储在 `Competition.db_name`），DDL 静态化难以处理这种运行时枚举。
3. **应用层校验更安全**：ID 引用语义清晰，且可通过事务 + `using(alias)` 的显式连接在服务端做一致性检查（例如 `CaptureTicket` 中对 `competition` 行加锁取票号），避免数据库层面的硬耦合导致建库/删库失败。

因此，“ID 关联”是本项目的**有意设计**，而非疏忽。

**本节来源**
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)
- [jobs/models.py:1-53](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L1-L53)
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)
- [provisioning.py](file://BusinessCompetitionManagerWeb/apps/competition/provisioning.py)

## 详细组件分析

### 组件一：账户与会话体系（accounts）

`User` 继承 Django `AbstractUser`，仅扩展显示名、头像、邮箱与学校归属，**不带 role 字段**——角色（管理员/参赛代表）统一存放在 `CompetitionMembership.identity` 中，实现“一套用户名密码，多比赛多身份”。`LoginThrottle` 以 `key = 用户名|客户端IP` 为键，实现按窗口失败的锁定，`locked_until` 控制冷却期；其 `updated_at` 使用 `auto_now` 维持最近失败时间。`token_version` 字段配合 `bump_token_version()` 方法，用于改密/权限变更后使已签发 JWT 失效，实现服务端主动顶号。`UpdateLog` 配合 `User.update_log_seen_id` 游标，保证公告对每个用户只弹一次。

```mermaid
classDiagram
    class AbstractUser {
        +string username
        +string email
        +DateTimeField date_joined
    }
    class User {
        +string display_name
        +string avatar
        +int token_version
        +int update_log_seen_id
        +bump_token_version()
    }
    class LoginThrottle {
        +string key
        +int fail_count
        +DateTimeField window_start
        +DateTimeField locked_until
        +DateTimeField updated_at
    }
    class UpdateLog {
        +string version
        +string title
        +text content
        +DateTimeField published_at
    }
    AbstractUser <|-- User : "继承"
    User --> School : "所属（外键）"
    User --> UpdateLog : "update_log_seen_id 引用（游标）"
    AbstractUser --> LoginThrottle : "key 前缀关联"
```

**图表来源**
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)
- [schools/models.py:1-17](file://BusinessCompetitionManagerWeb/apps/global_/schools/models.py#L1-L17)

**本节来源**
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)

### 组件二：比赛生命周期与状态机（competitions）

`Competition` 定义了完整的生命周期状态机：`CREATED → PACKAGE_IMPORTED → ENROLLING → RUNNING → SETTLING → CLOSED`，转移规则收敛在 `TRANSITIONS` 字典中。`can_transition_to(target)` 返回布尔，`transition_to(target)` 非法转移时抛 `ValueError`，从而把“状态迁移合法性”收拢到模型方法里，保证任何入口都遵循同一套规则。

另有两个字段值得关注：

- `rules_frozen` / `rules_frozen_at`：规则变更审批通过后进入“冻结窗口”，期间除审批接口外的写请求返回 423；
- `archived_at` / `archived_dump`：归档标记与转储路径。

`CompetitionStatusEvent` 是一张纯审计表，保存每次状态变更（前进一步、回退、取消）的 `from_status` / `to_status` / `action` / `note` / `actor_id` / `actor_username`，并在 `(competition, created_at)` 上建索引以支持按比赛回溯历史。

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> PACKAGE_IMPORTED : "导入比赛包"
    PACKAGE_IMPORTED --> ENROLLING : "开放报名"
    ENROLLING --> RUNNING : "正式开始"
    RUNNING --> SETTLING : "开始结算"
    SETTLING --> CLOSED : "结束"
    package_imported --> packaged : "重复导入"
```

**图表来源**
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)

**本节来源**
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)

### 组件三：比赛身份与纪念票（memberships）

`CompetitionMembership` 是“账号 × 比赛”的多对多桥接表，`identity` 限定为 `ADMIN` / `PLAYER` 两种。关键特性：

- `managed_companies` 字段（JSONB）记录管理员所辖公司清单，便于界面下拉选择；
- `ticket_no` 在同一个比赛中严格自增（`uniq_membership_competition_ticket_no` 约束），并在 `save()` 中通过 `transaction.atomic(using=alias)` + `select_for_update()` 锁住比赛行后取 `Max(ticket_no)+1`，防止并发插入导致票号重复；
- `ticket_snapshot` 在加入比赛时定格（左侧票面），后续比赛改名/换票图不影响已发出的票；
- `is_active` 提供逻辑启用开关。

```mermaid
flowchart TD
    Start(["提交新身份"]) --> CheckNo["ticket_no 是否为空?"]
    CheckNo -->|否| SaveNormal["正常保存"]
    CheckNo -->|是| BeginTx["开启同库事务"]
    BeginTx --> Lock["SELECT FOR UPDATE WHERE pk=competition_id"]
    Lock --> MaxNo["聚合取 Max(ticket_no)"]
    MaxNo --> Assign["ticket_no = current + 1"]
    Assign --> Commit["提交事务"]
    Commit --> SaveFinal["调用 super().save()"]
    SaveFinal --> End(["完成"])
    SaveNormal --> End
```

**图表来源**
- [memberships/models.py:1-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L1-L80)

**本节来源**
- [memberships/models.py:1-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L1-L80)

### 组件四：队伍、组队码与跨库公司引用（teams）

`Team` 的 `company_id` 是 `BigIntegerField(null=True, blank=True)`，指向比赛库 `companies` 表的行。文档注释明确指出“跨库整数 ID，不建外键”。此外还有三个 JSONB 字段：`industry_choice`（想要的产业）、`industry_adjust_accepted`（接受调剂的产业）以及一个文本字段 `industry_final`（管理员最终定夺）。

`TeamJoinCode` 支持一次性或限次邀请码，`max_uses` / `used_count` 与 `expires_at` 共同决定有效性，`is_valid` 属性封装了过期与超次判断。

```mermaid
classDiagram
    class Team {
        +BigIntegerField competition
        +string name
        +BigIntegerField company_id
        +json industry_choice
        +json industry_adjust_accepted
        +string industry_final
    }
    class TeamMember {
        +BigIntegerField team
        +BigIntegerField user
        +string role
        +datetime joined_at
    }
    class TeamJoinCode {
        +string code
        +datetime expires_at
        +int max_uses
        +int used_count
        +boolean is_valid
    }
    Team "1" --> "*" TeamMember : "包含"
    Team "1" --> "*" TeamJoinCode : "生成"
```

**图表来源**
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)

**本节来源**
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)

### 组件五：轻量队列与后台任务（jobs）

`BackgroundJob` 是一个**不落 Redis/Celery、直接落全局库**的轻量队列，用途是把“结算执行”“财年开启/结束（含定时器执行）”这类重活从请求线程挪到后台，接口只负责入队、前端轮询进度。其状态集合 `PENDING / RUNNING / SUCCESS / FAILED`，配合 `progress`（0–100）与 `message`（当前步骤）共同呈现进度。

为了高效拉取待执行任务，模型在 `(status, id)` 与 `(competition_id, kind)` 上分别建索引，`is_active` 属性将 `PENDING` / `RUNNING` 归为一组以便批量筛选。

```mermaid
flowchart TD
    Submit(["业务请求"]) --> Enqueue["INSERT BackgroundJob(status=PENDING)"]
    Enqueue --> Poll["调度器轮询 SELECT ... WHERE status='PENDING' ORDER BY id LIMIT N"]
    Poll --> Update["UPDATE status=RUNNING, started_at, progress"]
    Update --> Execute["执行业务逻辑"]
    Execute --> Success{"执行成功?"}
    Success -->|是| MarkOk["UPDATE status=SUCCESS, finished_at, result"]
    Success -->|否| MarkFail["UPDATE status=FAILED, finished_at, error"]
    MarkOk --> End(["结束"])
    MarkFail --> End
```

**图表来源**
- [jobs/models.py:1-53](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L1-L53)

**本节来源**
- [jobs/models.py:1-53](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L1-L53)

### 组件六：网络日志、设备与广播（logs）

`Device` 在登录时登记/更新，`user`+`device_key` 有 `UniqueConstraint`，并维护 `first_login_at` / `last_login_at`。

`NetworkLog` 是本次设计的重点高吞吐表：

- **只增不删**：`save()` 中若 `pk is not None` 则抛 `ValueError("网络日志只增不删")`，写入路径无 UPDATE/DELETE 接口；
- **内联设备快照**：当 `device_snapshot` 为空但携带 `device` 外键时，自动将 ua/os/browser/screen/ip 序列化进 JSONB 字段，使得设备后续变化不影响历史可追溯性；
- **高性能索引**：`(user, occurred_at)`、`(device, occurred_at)`、`(competition_id, occurred_at)` 与 `-occurred_at` 索引，支撑按时间倒序翻页（默认排序列）与按用户/设备/比赛维度的时序查询。

`BroadcastEvent` 使用 `BigAutoField('seq')` 作为单调递增主键，`competition_id` + `seq` 联合索引用于客户端按 `lastSeq` 增量补发；`delete()` 也被重写为抛异常，仅允许管理命令走 `hard_delete()`，QuerySet 级别的 `delete()` 同样被禁止，确保广播流永远单调递增。

```mermaid
flowchart TD
    Request(["API 请求进入"]) --> Log["写入 NetworkLog（只增）"]
    Log --> Snapshot{"device_snapshot 为空?"}
    Snapshot -->|是| Copy["拷贝 device.ua/os/browser/screen/ip"]
    Snapshot -->|否| Skip["跳过"]
    Copy --> Done["完成"]
    Skip --> Done
    Done --> Broadcast["追加 BroadcastEvent(seq 自增)"]
    Broadcast --> Push["WebSocket 推送 resource:changed"]
```

**图表来源**
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)

**本节来源**
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)

### 组件七：比赛包与规则变更（packages）

`Package` 记录比赛包的上传、SHA-256 与导入报告（JSONB）。`PackagePlugin` 是“比赛 ↔ 插件版本”的映射，`(package, plugin)` 有唯一约束。

`PackageChangeRequest` 描述进行中比赛的**规则变更流程**：`PENDING → APPROVED → IMPORTED`（或 `REJECTED` / `FAILED`）。字段区分 `requested_by`（申请人）与 `reviewed_by`（审批人），并分别保存 `requested_by_username` / `reviewed_by_username` 的旁路值（避免外键随人员删除而丢失可读名）。该表在 `(competition, status)` 上建有索引，方便按比赛快速查看当前进行中的变更。

```mermaid
flowchart TD
    Upload(["上传新比赛包"]) --> Pending["CREATE PackageChangeRequest(PENDING)"]
    Pending --> Review["审核：批准/拒绝"]
    Review --> Approved["状态=APPROVED（进入冻结窗口）"]
    Review --> Rejected["状态=REJECTED"]
    Approved --> Import["在冻结窗口内导入（PACKAGE_CHANGE_IMPORT）"]
    Import --> Imported["状态=IMPORTED，关联 Package.import_report"]
    Import --> Failed["状态=FAILED"]
```

**图表来源**
- [packages/models.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L1-L90)

**本节来源**
- [packages/models.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L1-L90)

### 组件八：比赛库核心（contracts / ledger / companies / fiscal）

`contracts/models.py` 与 `contracts/services.py` 实现了合同的创建、多方参与（parties，其中 `parties` 为 JSONB 数组字段）、修改审批（review）、干跑（dryrun）与提交后的快照（snapshot）生成。`ledger/models.py` 是流水表，由合同提交等事件触发写入。`companies/models.py` 是每个比赛库内的公司主体。`fiscal/models.py` 的 `FiscalSnapshot` 按公司在每个财年初/末做一次一致性快照，供“财年开启/结束”后台任务使用。`basedata/models.py` 提供动态模型的基类与数据模式（`DataSchema`），`dataschema_config.py` 集中管理可用模式配置。

```mermaid
sequenceDiagram
    participant Player as "参赛代表"
    participant ContractSvc as "contracts.services"
    participant ContractDB as "比赛库 contracts"
    participant LedgerDB as "比赛库 ledger"

    Player->>ContractSvc: "创建/修改合同"
    ContractSvc->>ContractDB: "校验 parties(JSONB)、formula、数值"
    ContractSvc->>ContractDB: "持久化 Contract + ReviewRecord"
    Note over ContractDB: "修改类操作进入审批流"
    ContractSvc-->>Player: "返回编号与审批状态"
    ContractSvc->>LedgerDB: "提交后批量写入 LedgerEntry"
```

**图表来源**
- [contracts/models.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py)
- [contracts/services.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/services.py)
- [ledger/models.py](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py)
- [companies/models.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py)
- [fiscal/models.py](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/models.py)

**本节来源**
- [contracts/models.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py)
- [contracts/services.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/services.py)
- [ledger/models.py](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py)
- [companies/models.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py)
- [fiscal/models.py](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/models.py)

## 依赖关系分析

全局库各 App 之间的数据依赖主要集中在“用户 — 比赛 — 身份 — 队伍”这条主线，以及“日志/广播 ← 所有 API”的反向注入。

```mermaid
graph LR
    accounts["accounts"] --> memberships["memberships"]
    accounts --> teams["teams"]
    accounts --> jobs["jobs"]
    accounts --> logs["logs"]
    schools["schools"] --> competitions["competitions"]
    schools --> accounts
    competitions --> memberships
    competitions --> teams
    competitions --> packages["packages"]
    competitions --> jobs
    competitions --> competitions_status["comp status events"]
    teams -->|"跨库 company_id"| companies["companies (比赛库)"]
    all_api["全部 API"] --> logs
    all_api --> packages
    all_api --> jobs
```

**图表来源**
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)
- [packages/models.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L1-L90)

### 依赖分析与潜在循环

经审阅，**没有发现循环依赖**：`accounts` 不反向引用其他 App；`competitions` 是叶子节点（只被 `accounts`/`schools` 间接引用，不引用它们）；`logs`、`jobs`、`packages` 都是消费方，不被上游业务依赖。这种单向依赖结构有助于单 App 独立迁移与测试。

值得注意的是，`packages/data_transfer.py` 承担了**打包/解包阶段的跨库数据搬运**能力，使比赛包的导出与重新导入能够绕过在线运行期的 DDL 限制。

**本节来源**
- [data_transfer.py](file://BusinessCompetitionManagerWeb/apps/global_/packages/data_transfer.py)

## 性能考量

### JSONB 与 GIN 索引

项目中广泛使用 JSONB 字段存储结构灵活的数据，典型如：

| 表 | 字段 | 用途 |
| --- | --- | --- |
| `packages.Package` | `import_report` | 导入诊断详情 |
| `packages.PackageChangeRequest` | `import_report` | 变更导入报告 |
| `competitions.Competition` | `dashboard_layout`、`permissions` | 仪表盘布局 / 角色权限矩阵 |
| `memberships.CompetitionMembership` | `managed_companies`、`ticket_snapshot` | 管理员管辖范围 / 票面快照 |
| `teams.Team` | `industry_choice`、`industry_adjust_accepted` | 队伍产业志愿 |
| `jobs.BackgroundJob` | `payload`、`result` | 任务参数与结果摘要 |
| `logs.NetworkLog` | `device_snapshot` | 内联设备快照 |
| `logs.BroadcastEvent` | `payload` | 轻量事件负载 |

对于需要按 JSONB 元素查询的场景（例如“查找某场比赛下所有 parties 中包含指定公司的合同”），应在对应字段上创建 **GIN 索引**。`contracts.parties` 即属于此类，建议为其创建 `gin_index` 以加速 `[contains]` / `@>` 类过滤，避免对全表行进行逐条反序列化扫描。

### 索引设计清单

下表汇总了源码中显式声明的索引，可作为部署后核对的依据：

| 表 | 索引字段 | 名称 | 用途 |
| --- | --- | --- | --- |
| `comps.status_events` | `(competition, created_at)` | `comp_status_evt_idx` | 按比赛回溯状态历史 |
| `jobs.backgroundjob` | `(status, id)` | `idx_job_status_id` | 批量拉取待执行任务 |
| `jobs.backgroundjob` | `(competition_id, kind)` | `idx_job_comp_kind` | 按比赛维度统计任务 |
| `packages.packagechangerequest` | `(competition, status)` | `pkgchg_comp_status_idx` | 按比赛查看变更状态 |
| `logs.networklog` | `(user, occurred_at)` | 默认 | 按用户检索日志 |
| `logs.networklog` | `(device, occurred_at)` | 默认 | 按设备检索日志 |
| `logs.networklog` | `(competition_id, occurred_at)` | 默认 | 按比赛检索日志 |
| `logs.networklog` | `(-occurred_at)` | `logs_networ_occurred_idx` | 默认分页排序 |
| `logs.broadcastevent` | `(competition_id, seq)` | 默认 | 客户端增量补发 |

### 时间范围分区与维护

`NetworkLog` 是高频写入表，`occurred_at` 上的 `-occired_at` 索引是分页的关键。考虑到其“保留期清理由 prune_network_logs 命令负责”（见注释），实际生产建议结合 PostgreSQL 的**表分区（按 `occurred_at`）** 或定期归档，否则长期增长会拖慢按时间倒序翻页的性能。类似地，`BroadcastEvent.seq` 单调递增且只增，也需要周期性的 `hard_delete()` 裁剪。

**本节来源**
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)
- [jobs/models.py:1-53](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L1-L53)
- [packages/models.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L1-L90)
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)

## 故障排查指南

### 常见写入错误

| 现象 | 触发位置 | 成因与处理 |
| --- | --- | --- |
| `ValueError: 网络日志只增不删（禁止更新）` | `logs.NetworkLog.save()` | 试图 UPDATE 已有日志；应改为新增一条记录 |
| `ValueError: 广播事件只增不删（禁止删除）` | `logs.BroadcastEvent.delete()` | 业务代码调用了 `delete()`；应改用 `hard_delete()` |
| `ValueError: 广播事件只增不删（禁止批量删除）` | `logs.BroadcastEventQuerySet.delete()` | QuerySet 批量删除被守卫拦截 |
| `ValueError: 不允许从 X 转移到 Y` | `competitions.Competition.transition_to()` | 状态转移不在 `TRANSITIONS` 允许的集合内 |
| `ValueError: 未知状态：X` | `competitions.Competition.transition_to()` | 传入了非法状态字符串 |

### 运维命令速查

| 命令 | 作用 |
| --- | --- |
| `archive_competition` | 归档已完成比赛（落盘 dump + 置 `archived_at`/`archived_dump`） |
| `prune_zero_holdings` | 清理零持仓记录，压缩 `stock` 相关数据 |
| `run_maintenance` | 例行维护入口 |
| `audit_contract_ledger` | 对合同流水做一致性审计 |
| `sync_mine_materials` | 同步矿产品材料 |
| `renode_map` | 重建地图 node |
| `assign_map_regions` / `assign_map_cities` | 为地图分配省/市 |
| `check_overdue_reviews` | 检查逾期未审审批 |
| `provision_competition_db` | 按 `db_name` 准备比赛库（含建表/初始数据） |

**本节来源**
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)
- [competitions/models.py:1-99](file://BusinessCompetitionManagerWeb/apps/global_/competitions/models.py#L1-L99)
- [archive_competition.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/archive_competition.py)
- [run_maintenance.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/run_maintenance.py)
- [prune_zero_holdings.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/prune_zero_holdings.py)
- [contract_ledger_audit.py](file://BusinessCompetitionManagerWeb/apps/competition/management/commands/audit_contract_ledger.py)

## 结论

本项目的数据库 Schema 呈现出高度一致的设计取向：**全局库与比赛库分离、全局层用“ID 引用 + 应用层约束”替代跨库外键、历史敏感数据采用只增不可变设计**。这一取向带来了若干明确收益：

- 比赛的动态启停与迁移不受 DDL 外键束缚；
- 网络日志、广播事件、登录限流等可审计/可回放数据天然满足“可追溯”；
- 状态迁移与票号自增集中在模型方法内，减少分布式的竞态条件。

代价是需要靠运维脚本（`archive_competition`、`prune_zero_holdings`、`run_maintenance` 等）与索引规划来维持长期规模下的性能。建议在现有基础上补充：`NetworkLog` 的按时间范围分区、`contracts.parties` 的 GIN 索引落地、以及 `BroadcastEvent` 的滚动归档策略。

[本节为总结性内容，不直接分析具体文件]

## 附录

### 命名规范与字段类型约定

| 约定类别 | 规则 | 示例 |
| --- | --- | --- |
| 主键 | 隐式 `AutoField` / 大整数自增，字段名 `id` | `Team.id` |
| 时间戳 | `created_at`（`auto_now_add=True`）、`updated_at`（`auto_now=True`） | `User`、`Team`、`Competition` |
| 审计时间 | 语义化的 `*_at`（`window_start`、`locked_until`、`started_at`、`finished_at`、`exposes_at`） | `LoginThrottle.window_start`、`BackgroundJob.started_at` |
| JSONB 字段 | `models.JSONField(..., default=dict/blank=True)` | `Competition.dashboard_layout`、`Team.industry_choice` |
| 软删除/有效标记 | `is_active` 布尔位 | `CompetitionMembership.is_active` |
| 外键可空语义 | 对“可被删除且保留历史”的引用用 `on_delete=models.SET_NULL` | `Competition.created_by`、`NetworkLog.user`、`NetworkLog.device` |
| 旁路用户名 | 重要关联行额外保留 `*_username` 字符串字段 | `BackgroundJob.created_by_username`、`PackageChangeRequest.requested_by_username` |
| 跨库引用 | 使用 `BigIntegerField` 存 ID，不建 `ForeignKey` | `Team.company_id`、`BackgroundJob.competition_id` |
| 唯一性 | 优先用 `unique=True` 或 `UniqueConstraint(fields=[...])` | `School.name`、`User.email`、`Team.name`(按比赛) |
| 文本枚举 | 使用 `TextChoices` 定义状态集 | `Competition.Status`、`BackgroundJob.Kind`、`CompetitionMembership.Identity` |
| 索引 | 在频繁查询列上声明 `indexes=[Index(fields=[...])]` | `NetworkLog`、`BackgroundJob` |

**本节来源**
- [accounts/models.py:1-83](file://BusinessCompetitionManagerWeb/apps/global_/accounts/models.py#L1-L83)
- [jobs/models.py:1-53](file://BusinessCompetitionManagerWeb/apps/global_/jobs/models.py#L1-L53)
- [logs/models.py:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)
- [packages/models.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/models.py#L1-L90)

### 数据生命周期与留存策略

| 实体 | 生命周期 | 留存/清理方式 |
| --- | --- | --- |
| `NetworkLog` | 全量保留，按时间归档 | `prune_network_logs` 清理命令 + （建议）按 `occurred_at` 分区 |
| `BroadcastEvent` | 单调递增，供离线重放 | `hard_delete()` + 增量补发机制 |
| `Competition` | 经 `CLOSED` 后归档 | `archive_competition` 命令置 `archived_at`/`archived_dump` |
| `CompetitionMembership.ticket_no` | 比赛内自增，永不重用 | 建库时重置，`uniq_membership_competition_ticket_no` 保护 |
| `LoginThrottle` | 登录成功后清零，`locked_until` 自然过期 | `locked_until < NOW()` 自动释放 |
| `TeamJoinCode` | 过期或用完失效 | `expires_at` / `used_count >= max_uses` |
| `PackageChangeRequest` | 审批完成后归档 | `finished_at` 标记完成 |

### 数据迁移与版本管理流程

- **Migrations 粒度**：每个 App 下独立维护 `migrations/` 目录，迁移按变更顺序编号（Django 框架保证），`apps.py` 中的 `default_auto_field` 决定了新增字段的类型（默认 `AutoField`）。
- **迁移冲突规避要点**：
  1. **不要在迁移中硬编码业务常量**：迁移应当描述“数据结构期望态”，把状态机与常量定义放在模型中（如 `Competition.Status`、`BackgroundJob.Kind`），使模型与迁移保持一致。
  2. **避免在 `ALTER TABLE` 中做全表数据回填**：涉及全表改写的操作放到单独的 `RunSQL` 或独立脚本（如 `scripts/migrate_competition_dbs.py`），并在 CI 中验证。
  3. **JSONB 字段新增分支字段要谨慎**：由于 `import_report`、`payload`、`dashboard_layout` 等字段承载业务约定的 JSON 结构，新增键值需在迁移之外由应用层做兼容写入（先双写、再读老键、最后下线老键）。
  4. **跨库 DDL 不通过 migrations 完成**：比赛库的构建由 `provision_competition_db` 命令驱动，迁移不应假设目标库一定存在。
- **CI 校验**：`.github/workflows/ci.yml` 负责在合入前运行迁移与测试，防止破坏性变更进入主干。

**本节来源**
- [databases.py](file://BusinessCompetitionManagerWeb/apps/settings/databases.py)
- [provisioning.py](file://BusinessCompetitionManagerWeb/apps/competition/provisioning.py)
- [contracts/services.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/services.py)
- [dataschema_config.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_config.py)