# 比赛库 Schema（comp_<id>）

<cite>
**本文档引用的文件**
- [BusinessCompetitionManagerWeb/apps/competition/companies/models.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py)
- [BusinessCompetitionManagerWeb/apps/competition/ledger/models.py](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py)
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py)
- [BusinessCompetitionManagerWeb/apps/competition/audit/models.py](file://BusinessCompetitionManagerWeb/apps/competition/audit/models.py)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0014_contractmodrequest_content_review_note_and_more.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0014_contractmodrequest_content_review_note_and_more.py)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0013_remove_other_party_approvals.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0013_remove_other_party_approvals.py)
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/migrations/0005_fieldlog_fiscal_year.py](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/migrations/0005_fieldlog_fiscal_year.py)
- [BusinessCompetitionManagerWeb/apps/competition/ledger/migrations/0002_freeze_scope.py](file://BusinessCompetitionManagerWeb/apps/competition/ledger/migrations/0002_freeze_scope.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构与子应用分组](#项目结构与子应用分组)
3. [核心数据模型与表关系总览](#核心数据模型与表关系总览)
4. [各表字段说明](#各表字段说明)
5. [关键关系分析](#关键关系分析)
6. [合同引擎数据写入路径](#合同引擎数据写入路径)
7. [常用查询模式与性能注意事项](#常用查询模式与性能注意事项)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 引言

本项目是一个多租户竞赛管理系统，每个赛事拥有独立的数据库实例（比赛库），其名称通常为 `comp_<id>`。本文档聚焦比赛库内部用于承载“公司 — 合同 — 落账 — 字段变更历史”的主干数据层：

- **companies**：参赛主体及其基本信息；
- **contracts**：合同主表、参与方确认链、修改申请、字段效果审计和编号序列；
- **ledger**：合同修改期间的资源冻结标记；
- **fieldlogs**：只增不删的字段值与结构变更日志；
- **audit**：比赛内通用审计日志。

这些模型通过 Django ORM 映射到 PostgreSQL 中的真实表。理解该 schema 的关键在于把握三件事：**合同的 JSONB 参与方数组把公司与合同解耦为多对多关系**、**`contract_field_effects` 是落账结果的不可变审计表**、**`field_logs` 是按时间序追加的历史记录**。

[本节不需要具体源码引用]

## 项目结构与子应用分组

比赛库相关模型位于 `apps/competition/{子应用}` 下的 `models.py`。迁移文件按子应用各自维护，表明业务边界清晰、演化方向独立。

```mermaid
graph TB
    subgraph "Company 子应用"
        CompanyModel["Company<br/>公司"]
        IndustryKey["industry_key<br/>产业类型键"]
    end

    subgraph "Contracts 子应用"
        ContractModel["Contract<br/>合同"]
        ConfirmationModel["ContractConfirmation<br/>逐方确认"]
        ModRequestModel["ContractModRequest<br/>修改申请"]
        EffectModel["ContractFieldEffect<br/>字段效果"]
        SeqModel["NumberSequence<br/>编号序列"]
        CheckModel["ContractCheck<br/>检查记录"]
    end

    subgraph "Ledger 子应用"
        FreezeModel["ContractFreeze<br/>合同冻结"]
    end

    subgraph "FieldLogs 子应用"
        LogModel["FieldLog<br/>字段日志"]
    end

    subgraph "Audit 子应用"
        AuditModel["AuditLog<br/>比赛审计日志"]
    end

    subgraph "外部模型"
        RegionModel["Region<br/>区域"]
        FiscalYearModel["FiscalYear<br/>财年"]
        IndustryFieldModel["IndustryField<br/>产业字段定义"]
    end

    ContractModel --> EffectModel
    ContractModel --> ConfirmationModel
    ContractModel --> ModRequestModel
    ContractModel --> FreezeModel
    ContractModel --> LogModel
    EffectModel --> CompanyModel
    FreezeModel --> CompanyModel
    LogModel --> CompanyModel
    LogModel --> ContractModel
    ConfirmationModel --> CompanyModel
    ContractModel --> FiscalYearModel
    LogModel --> FiscalYearModel
    LogModel --> IndustryFieldModel
    EffectModel --> RegionModel
    LogModel --> RegionModel
```

**图表来源**
- [BusinessCompetitionManagerWeb/apps/competition/companies/models.py:11-37](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py#L11-L37)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:22-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L22-L190)
- [BusinessCompetitionManagerWeb/apps/competition/ledger/models.py:12-24](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py#L12-L24)
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py:18-73](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L18-L73)
- [BusinessCompetitionManagerWeb/apps/competition/audit/models.py:7-17](file://BusinessCompetitionManagerWeb/apps/competition/audit/models.py#L7-L17)

### 子应用职责速查

| 子应用 | 主要模型 | 生命周期语义 | 关键约束 |
|---|---|---|---|
| companies | `Company` | 队伍创建后生成，可在退出/归档前一直保留 | `team_id` 同一比赛内唯一；状态为参赛中、退赛或归档 |
| contracts | `Contract`、`ContractConfirmation`、`ContractModRequest`、`ContractFieldEffect`、`NumberSequence`、`ContractCheck` | 从草稿经多方确认、执行、落账进入可审计状态 | `unified_number` 唯一；`deleted_at` 软删除 |
| ledger | `ContractFreeze` | 仅修改流程期间存在未解除行，其他时候不应阻塞正常落账 | `is_active` 由 `unfrozen_at` 决定 |
| fieldlogs | `FieldLog` | 始终追加，永不更新或删除 | 更新/删除时直接抛异常 |
| audit | `AuditLog` | 记录比赛内通用动作 | 无外键，便于按全局 ID 关联跨库上下文 |

**本节来源**
- [BusinessCompetitionManagerWeb/apps/competition/companies/models.py:1-38](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py#L1-L38)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:1-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L1-L190)
- [BusinessCompetitionManagerWeb/apps/competition/ledger/models.py:1-26](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py#L1-L26)
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py:1-76](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L1-L76)
- [BusinessCompetitionManagerWeb/apps/competition/audit/models.py:1-19](file://BusinessCompetitionManagerWeb/apps/competition/audit/models.py#L1-L19)

## 核心数据模型与表关系总览

下图给出 ER 级建模视角，展示实体之间真正的关联方向。注意 `Contract.parties` 是一个 JSONB 数组，因此 `contract ↔ company` 的多对多依赖应用层解析，而不是传统中间表。

```mermaid
erDiagram
    COMPANY {
        integer id PK
        varchar name
        varchar industry_key
        bigint team_id
        char status
        timestamp created_at
    }

    CONTRACT {
        integer id PK
        varchar contract_type_key
        varchar plugin_version
        varchar name
        varchar status
        smallint pending_party_index
        jsonb parties
        jsonb inputs
        varchar unified_number
        datetime numbered_at
        datetime executed_at
        datetime posted_at
        int round_no
        boolean is_backfill
        varchar import_fingerprint
        bigint created_by
        timestamp created_at
        timestamp updated_at
        timestamp deleted_at
        timestamp cancelled_at
        varchar cancel_reason
        timestamp overdue_notified_at
    }

    CONFIRMATION {
        integer id PK
        int contract_id FK
        varchar party_role
        int company_id
        bigint confirmed_by
        varchar confirmed_by_username
        datetime confirmed_at
        jsonb device_snapshot
        ip ip
        varchar trace_id
    }

    MOD_REQUEST {
        integer id PK
        int contract_id FK
        bigint requested_by
        varchar requested_by_username
        text reason
        varchar status
        bigint reviewed_by
        datetime reviewed_at
        varchar review_note
        jsonb proposed_inputs
        jsonb proposed_parties
        datetime submitted_at
        bigint submitted_by
        varchar submitted_by_username
        bigint content_reviewed_by
        varchar content_reviewed_by_username
        datetime content_reviewed_at
        varchar content_review_note
        timestamp created_at
        timestamp updated_at
    }

    EFFECT {
        integer id PK
        int contract_id FK
        int company_id
        int region_id
        varchar field_key
        varchar op
        jsonb value_raw
        jsonb before_raw
        jsonb after_raw
        int round_no
        timestamp created_at
    }

    FREEZE {
        integer id PK
        int contract_id FK
        int company_id
        varchar field_key
        timestamp frozen_at
        timestamp unfrozen_at
        varchar reason
    }

    FIELD_LOG {
        integer id PK
        int company_id
        int region_id
        int fiscal_year_id
        varchar data_table
        varchar field_key
        varchar event
        varchar op
        jsonb before_raw
        jsonb after_raw
        varchar source
        int contract_id
        int round_no
        bigint operator_id
        varchar operator_username
        jsonb device_snapshot
        ip ip
        varchar trace_id
        timestamp occurred_at
    }

    AUDIT {
        integer id PK
        varchar action
        bigint actor_id
        varchar actor_username
        varchar target
        jsonb payload
        varchar trace_id
        timestamp occurred_at
    }

    CONTRACT ||--o{ CONFIRMATION : "contains"
    CONTRACT ||--o{ MOD_REQUEST : "has"
    CONTRACT ||--o{ EFFECT : "produces"
    CONTRACT ||--o{ FREEZE : "freezes"
    CONTRACT ||--o{ FIELD_LOG : "drives"
    COMPANY ||--o{ CONFIRMATION : "party of"
    COMPANY ||--o{ EFFECT : "target of"
    COMPANY ||--o{ FREEZE : "subject of"
    COMPANY ||--o{ FIELD_LOG : "target of"
```

**图表来源**
- [BusinessCompetitionManagerWeb/apps/competition/companies/models.py:11-37](file://BusinessComputationManagerWeb/apps/competition/companies/models.py#L11-L37)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:22-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L22-L190)
- [BusinessCompetitionManagerWeb/apps/competition/ledger/models.py:12-24](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py#L12-L24)
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py:18-73](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L18-L73)
- [BusinessCompetitionManagerWeb/apps/competition/audit/models.py:7-17](file://BusinessCompetitionManagerWeb/apps/competition/audit/models.py#L7-L17)

## 各表字段说明

### companies.company

这张表代表一支队伍在某个赛事中拥有的参赛公司。它不保存完整的公司信息，而是与全局库的 `team_id` 建立弱关联；真正的详细信息通常由行业插件动态字段表扩展。

| 字段 | 类型 | 是否主键 | 是否外键 | 含义 | 备注 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 自增主键 | 同比赛内唯一 |
| `name` | 字符 | 否 | 否 | 公司名称 | 最大长度 120 |
| `industry_key` | 字符 | 否 | 否 | 产业类型键 | 来自产业插件，作为 `companies.industry_key` 键 |
| `team_id` | 长整型 | 否 | 否 | 全局库队伍 ID | 跨库引用，不建外键 |
| `region_id` | 整数 | 否 | 是 | 所在区域 | 引用外部区域模型，允许为空 |
| `status` | 字符 | 否 | 否 | 公司状态 | `ACTIVE`、`WITHDRAWN`、`ARCHIVED` |
| `created_at` | 时间戳 | 否 | 否 | 创建时间 | 自动填充 |

**状态枚举**

| 取值 | 含义 |
|---|---|
| `ACTIVE` | 参赛中 |
| `WITHDRAWN` | 退赛 |
| `ARCHIVED` | 归档 |

**软删除标记**：当前 `Company` 未使用 `deleted_at`；退役/归档通过 `status = WITHDRAWN` / `ARCHIVED` 表达。真正表示“被删除”的是外层比赛的归档流程。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/companies/models.py:11-37](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py#L11-L37)

### contracts.contract

这是比赛库中最核心的事务表之一。它的 `status` 字段实际承担合同主状态机，而业务上常被简称为“四态”的核心区间则是从草稿到最终落账这条主线：`DRAFT → PENDING_PARTY → EXECUTED → POSTED`。其余状态如 `PENDING_EXEC`、`EXEC_FAILED`、`CANCELLED`、补录审核以及 `MOD_*` 系列状态构成扩展分支。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB 字段 | 关键说明 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 否 | 主键 |
| `contract_type_key` | 字符 | 否 | 否 | 否 | 触发哪个合同插件 |
| `plugin_version` | 字符 | 否 | 否 | 否 | 锁定执行时的插件版本 |
| `name` | 字符 | 否 | 否 | 否 | 合同名称 |
| `status` | 字符 | 否 | 否 | 否 | 合同状态枚举 |
| `pending_party_index` | 小整型 | 否 | 否 | 否 | 待参与方序号 |
| `parties` | JSONB | 否 | 否 | 是 | 参与方数组 |
| `inputs` | JSONB | 否 | 否 | 是 | 合同输入 |
| `unified_number` | 字符 | 否 | 否 | 否 | 统一编号，空串表示尚未编号 |
| `numbered_at` | 时间戳 | 否 | 否 | 否 | 编号时间 |
| `executed_at` | 时间戳 | 否 | 否 | 否 | 执行时间 |
| `posted_at` | 时间戳 | 否 | 否 | 否 | 落账时间 |
| `round_no` | 整型 | 否 | 否 | 否 | 落账轮次，修改成功后递增 |
| `is_backfill` | 布尔 | 否 | 否 | 否 | 是否为补录合同 |
| `import_fingerprint` | 字符 | 否 | 否 | 否 | 重导入去指纹索引 |
| `fiscal_year_id` | 整数 | 否 | 是 | 否 | 所属财年 |
| `created_by` | 长整型 | 否 | 否 | 否 | 全局库用户 ID |
| `created_at` | 时间戳 | 否 | 否 | 否 | 自动填充 |
| `updated_at` | 时间戳 | 否 | 否 | 否 | 自动更新 |
| `deleted_at` | 时间戳 | 否 | 否 | 否 | **软删除标记** |
| `cancelled_at` | 时间戳 | 否 | 否 | 否 | 终止时间 |
| `cancelled_by_username` | 字符 | 否 | 否 | 否 | 终止人 |
| `cancel_reason` | 字符 | 否 | 否 | 否 | 终止原因 |
| `overdue_notified_at` | 时间戳 | 否 | 否 | 否 | 超时催办时间 |

**状态枚举（完整）**

| 取值 | 含义 |
|---|---|
| `BACKFILL_REVIEW` | 补录审核中 |
| `DRAFT` | 草稿 |
| `PENDING_PARTY` | 待参与方确认 |
| `PENDING_EXEC` | 待执行 |
| `EXECUTED` | 已执行 |
| `POSTED` | 已落账 |
| `MOD_APPLYING` | 修改申请中 |
| `MOD_EDITING` | 修改中 |
| `MOD_REVIEWING` | 修改内容待审核 |
| `EXEC_FAILED` | 执行失败 |
| `CANCELLED` | 已取消 |

**JSONB 字段要点**

- `parties`：数组元素形如含角色、`companyId`、`confirmOrder` 和 `confirmAt` 的对象。参与方与公司并非显式外键，而是通过 `companyId` 引用同一比赛库中的 `companies.company.id`。
- `inputs`：合同类型的业务输入，按插件 `inputSchema` 校验后持久化。

**软删除**：`deleted_at` 非空即视为逻辑删除。查询需要过滤掉该行。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:22-96](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L22-L96)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0014_contractmodrequest_content_review_note_and_more.py:58-64](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0014_contractmodrequest_content_review_note_and_more.py#L58-L64)

### contracts.contract_confirmation

逐方确认链，回答“谁在什么时候确认了以哪家公司参与方的身份同意这份合同”。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB | 说明 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 否 | 主键 |
| `contract_id` | 整数 | 否 | 是 | 否 | 引用合同 |
| `party_role` | 字符 | 否 | 否 | 否 | 参与方角色 |
| `company_id` | 整数 | 否 | 是 | 否 | 确认涉及的公司 |
| `confirmed_by` | 长整型 | 否 | 否 | 否 | 全局用户 ID |
| `confirmed_by_username` | 字符 | 否 | 否 | 否 | 确认人用户名 |
| `confirmed_at` | 时间戳 | 否 | 否 | 否 | 确认时间 |
| `device_snapshot` | JSONB | 否 | 否 | 是 | 设备快照 |
| `ip` | IP 地址 | 否 | 否 | 否 | 客户端 IP |
| `trace_id` | 字符 | 否 | 否 | 否 | 请求关联 ID |

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:98-116](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L98-L116)

### contracts.contract_mod_request

修改流程的状态机实体，包含两次审核：一是申请审核，二是修改内容审核。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB | 说明 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 否 | 主键 |
| `contract_id` | 整数 | 否 | 是 | 否 | 归属合同 |
| `requested_by` | 长整型 | 否 | 否 | 否 | 申请人 |
| `requested_by_username` | 字符 | 否 | 否 | 否 | 申请人用户名 |
| `reason` | 文本 | 否 | 否 | 否 | 必填申请理由 |
| `status` | 字符 | 否 | 否 | 否 | 修改申请状态 |
| `reviewed_by` | 长整型 | 否 | 否 | 否 | 申请审核人 |
| `reviewed_at` | 时间戳 | 否 | 否 | 否 | 申请审核时间 |
| `review_note` | 文本 | 否 | 否 | 否 | 审核意见 |
| `proposed_inputs` | JSONB | 否 | 否 | 是 | 拟修改输入 |
| `proposed_parties` | JSONB | 否 | 否 | 是 | 拟修改参与方 |
| `submitted_at` | 时间戳 | 否 | 否 | 否 | 提交时间 |
| `submitted_by` | 长整型 | 否 | 否 | 否 | 提交人 |
| `submitted_by_username` | 字符 | 否 | 否 | 否 | 提交人用户名 |
| `content_reviewed_by` | 长整型 | 否 | 否 | 否 | 内容审核人 |
| `content_reviewed_by_username` | 字符 | 否 | 否 | 否 | 内容审核人用户名 |
| `content_reviewed_at` | 时间戳 | 否 | 否 | 否 | 内容审核时间 |
| `content_review_note` | 文本 | 否 | 否 | 否 | 内容审核意见 |
| `created_at` | 时间戳 | 否 | 否 | 否 | 自动填充 |
| `updated_at` | 时间戳 | 否 | 否 | 否 | 自动更新 |

**修改申请状态**

| 取值 | 含义 |
|---|---|
| `APPLYING` | 申请中 |
| `EDITING` | 修改中 |
| `SUBMITTED` | 修改内容待审核 |
| `APPROVED` | 已完成 |
| `REJECTED` | 已驳回 |

历史上曾存在其他参与方审批字段，现已移除。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:118-168](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L118-L168)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0013_remove_other_party_approvals.py:1-15](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0013_remove_other_party_approvals.py#L1-L15)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0014_contractmodrequest_content_review_note_and_more.py:10-56](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0014_contractmodrequest_content_review_note_and_more.py#L10-L56)

### contracts.contract_field_effect

这是合同引擎落账后产生的**不可变审计表**。一条记录对应一次效果算子：对某公司的某个字段进行 ADD、SUB 或 SET 操作。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB | 说明 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 否 | 主键 |
| `contract_id` | 整数 | 否 | 是 | 否 | 产生影响的合同 |
| `company_id` | 整数 | 否 | 是 | 否 | 目标公司 |
| `region_id` | 整数 | 否 | 是 | 否 | 区域字段效果时才有值 |
| `field_key` | 字符 | 否 | 否 | 否 | 字段键 |
| `op` | 字符 | 否 | 否 | 否 | 操作 |
| `value_raw` | JSONB | 否 | 否 | 是 | 效果值 |
| `before_raw` | JSONB | 否 | 否 | 是 | 变更前值 |
| `after_raw` | JSONB | 否 | 否 | 是 | 变更后值 |
| `round_no` | 整型 | 否 | 否 | 否 | 落账轮次 |
| `created_at` | 时间戳 | 否 | 否 | 否 | 自动填充 |

**操作枚举**

| 取值 | 含义 |
|---|---|
| `ADD` | 累加 |
| `SUB` | 扣减 |
| `SET` | 覆盖 |

**不可变性**：ORM 在更新已有主键对象时抛出 `ValueError`，删除时也抛出异常。因此回滚不是 UPDATE/DELETE，而是逆序重新计算并写出新记录。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:170-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L170-L190)

### contracts.number_sequence

统一编号流水表，保证同一比赛同一财年的编号片段不会冲突。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB | 说明 |
|---|---|---|---|---|---|
| `key` | 字符 | 是 | 否 | 否 | 前缀-比赛代码-财年 |
| `last_value` | 整型 | 否 | 否 | 否 | 当前流水号 |

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:192-199](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L192-L199)

### contracts.contract_check

检查点留痕，四个检查点分别是提交草稿检查、落账前再次检查、修改后新检查和补录基准检查。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB | 说明 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 否 | 主键 |
| `contract_id` | 整数 | 否 | 是 | 否 | 所属合同 |
| `checkpoint` | 字符 | 否 | 否 | 否 | 检查点 |
| `basis` | JSONB | 否 | 否 | 是 | 检查基准 |
| `problems` | 文本 | 否 | 否 | 否 | 检查问题 |
| `created_at` | 时间戳 | 否 | 否 | 否 | 自动填充 |

**检查点枚举**

| 取值 | 含义 |
|---|---|
| `SUBMIT` | 提交草稿检查 |
| `RECHECK` | 落账前再次检查 |
| `MODIFY` | 修改后新检查 |
| `BACKFILL` | 补录基准检查 |

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:201-218](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L201-L218)

### ledger.contract_freeze

冻结表用于保护“正在被另一个合同修改”的资源不被并发写坏。当前语义规定**只在合同修改流程期间冻结，且默认冻结整个公司的全部资源**。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB | 说明 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 否 | 主键 |
| `contract_id` | 整数 | 否 | 是 | 否 | 产生冻结的合同 |
| `company_id` | 整数 | 否 | 是 | 否 | 被冻结公司 |
| `field_key` | 字符 | 否 | 否 | 否 | 字段键 |
| `frozen_at` | 时间戳 | 否 | 否 | 否 | 冻结时间 |
| `unfrozen_at` | 时间戳 | 否 | 否 | 否 | 解冻时间 |
| `reason` | 字符 | 否 | 否 | 否 | 冻结原因 |

活跃性判断由 `is_active` 属性完成：`unfrozen_at` 为 NULL 表示仍在冻结。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/ledger/models.py:12-24](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py#L12-L24)
- [BusinessCompetitionManagerWeb/apps/competition/ledger/migrations/0002_freeze_scope.py:1-58](file://BusinessCompetitionManagerWeb/apps/competition/ledger/migrations/0002_freeze_scope.py#L1-L58)

### fieldlogs.field_log

字段日志是业务历史数据的重要组成部分。它同时记录两类事件：**值变更**和**结构变更**。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB | 说明 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 否 | 主键 |
| `company_id` | 整数 | 否 | 是 | 否 | 目标公司 |
| `region_id` | 整数 | 否 | 是 | 否 | 区域字段事件 |
| `fiscal_year_id` | 整数 | 否 | 是 | 否 | 财年 |
| `data_table` | 字符 | 否 | 否 | 否 | `ENTITY` 或 `FINANCE` |
| `field_key` | 字符 | 否 | 否 | 否 | 字段键 |
| `event` | 字符 | 否 | 否 | 否 | 事件类型 |
| `op` | 字符 | 否 | 否 | 否 | 操作 |
| `before_raw` | JSONB | 否 | 否 | 是 | 变更前值 |
| `after_raw` | JSONB | 否 | 否 | 是 | 变更后值 |
| `source` | 字符 | 否 | 否 | 否 | 来源动作 |
| `contract_id` | 整数 | 否 | 是 | 否 | 关联合同 |
| `round_no` | 整型 | 否 | 否 | 否 | 轮次 |
| `operator_id` | 长整型 | 否 | 否 | 否 | 操作者 |
| `operator_username` | 字符 | 否 | 否 | 否 | 操作者用户名 |
| `device_snapshot` | JSONB | 否 | 否 | 是 | 设备信息 |
| `ip` | IP 地址 | 否 | 否 | 否 | 客户端 IP |
| `trace_id` | 字符 | 否 | 否 | 否 | 请求关联 ID |
| `occurred_at` | 时间戳 | 否 | 否 | 否 | 发生时间 |

**事件类型**

| 取值 | 含义 |
|---|---|
| `VALUE_CHANGE` | 值变更 |
| `SCHEMA_CHANGE` | 结构变更 |

**来源动作**

| 取值 | 含义 |
|---|---|
| `CONTRACT_POST` | 合同落账 |
| `CONTRACT_ROLLBACK` | 合同回滚 |
| `CONTRACT_REPOST` | 合同重落账 |
| `BACKFILL_SYNC` | 补录同步 |
| `FY_TIMER` | 财年定时器 |
| `CALC` | 公式重算 |
| `STOCK` | 股票结算 |
| `MANUAL` | 手工修改 |
| `SCHEMA_MIGRATE` | 结构迁移 |

**不变性**：与字段效果一样，更新或删除都会触发异常，保证追加型数据结构。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py:18-73](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L18-L73)
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/migrations/0005_fieldlog_fiscal_year.py:1-20](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/migrations/0005_fieldlog_fiscal_year.py#L1-L20)

### audit.audit_log

比赛内通用审计表，没有硬外键，便于跨越比赛库连接做统一查看。

| 字段 | 类型 | 是否主键 | 是否外键 | JSONB | 说明 |
|---|---|---|---|---|---|
| `id` | 整数 | 是 | 否 | 否 | 主键 |
| `action` | 字符 | 否 | 否 | 否 | 动作 |
| `actor_id` | 长整型 | 否 | 否 | 否 | 全局库用户 ID |
| `actor_username` | 字符 | 否 | 否 | 否 | 用户名 |
| `target` | 字符 | 否 | 否 | 否 | 目标对象 |
| `payload` | JSONB | 否 | 否 | 是 | 详情 |
| `trace_id` | 字符 | 否 | 否 | 否 | 请求关联 ID |
| `occurred_at` | 时间戳 | 否 | 否 | 否 | 发生时间 |

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/audit/models.py:7-17](file://BusinessCompetitionManagerWeb/apps/competition/audit/models.py#L7-L17)

## 关键关系分析

### contract 与 company 的多对多 party 关系

合同本身只保存一份参与方数组，每行描述一个角色、一个公司和确认顺序。真正的一对多是公司侧通过 `field_logs`、`field_effects`、`freezes` 与合同间接关联。

```mermaid
classDiagram
    class Company {
        +int id
        +string name
        +string industry_key
        +long team_id
        +char status
        +timestamp created_at
    }

    class Contract {
        +int id
        +string contract_type_key
        +string plugin_version
        +string name
        +char status
        +int pending_party_index
        +jsonb parties
        +jsonb inputs
        +string unified_number
        +int round_no
        +timestamp created_at
        +timestamp updated_at
        +timestamp deleted_at
    }

    class ContractFieldEffect {
        +int id
        +int contract_id
        +int company_id
        +int region_id
        +string field_key
        +string op
        +jsonb value_raw
        +jsonb before_raw
        +jsonb after_raw
        +int round_no
        +timestamp created_at
    }

    class FieldLog {
        +int id
        +int company_id
        +int region_id
        +int fiscal_year_id
        +string field_key
        +char event
        +char source
        +jsonb before_raw
        +jsonb after_raw
        +int contract_id
        +int round_no
        +timestamp occurred_at
    }

    Contract "1" o-- "many" ContractFieldEffect : "produces"
    Company "1" o-- "many" ContractFieldEffect : "target of"
    Company "1" o-- "many" FieldLog : "target of"
    Contract "1" o-- "many" FieldLog : "drives"
```

**图表来源**
- [BusinessCompetitionManagerWeb/apps/competition/companies/models.py:11-37](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py#L11-L37)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:22-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L22-L190)
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py:18-73](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L18-L73)

读取参与方对应的公司时，引擎会先从 `contract.parties` 收集所有 `companyId`，再批量查询公司并重建原始顺序。这个设计让合同能独立演进，不再为新增参与方角色修改表结构。

### contract 与 ledger 的落账与冻结关系

落账并不直接在 ledger 表中写数值，而是在落账过程中向 `contract_field_effects` 写入审计记录。`contract_freeze` 的作用是**保护期标识**：修改流程开始后才创建活跃冻结，完成后由 `unfrozen_contract` 设置 `unfrozen_at`。

```mermaid
sequenceDiagram
    participant Caller as "调用方"
    participant Engine as "ContractEngine"
    participant Effects as "ContractFieldEffect"
    participant Logs as "FieldLog"
    participant Freezes as "ContractFreeze"

    Caller->>Engine: apply_effects(contract, effects, source)
    Engine->>Effects: create(before_raw, after_raw, round_no)
    Engine->>Logs: write_field_log(before_raw, after_raw, round_no)
    Note over Engine,Freezes: 落账阶段不解冻也不写冻结
    Caller->>Engine: freeze_contract(contract)
    Engine->>Freezes: get_or_create(field_key="*", unfrozen_at=NULL)
    Caller->>Engine: _execute_after_modify(contract)
    Engine->>Effects: rollback_round(target_round)
    Engine->>Logs: append 回滚日志
    Engine->>Effects: create 新一轮效果
    Engine->>Logs: append 重落账日志
    Engine->>Freezes: unfreeze_contract(reason="修改完成")
```

**图表来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:546-622](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L546-L622)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:818-845](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L818-L845)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:2180-2206](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2180-L2206)

### field_log 如何追踪公司字段变更历史

一条字段日志记录一个时间点上的变更结果：`before_raw` 是落账前的值，`after_raw` 是结果值，`source` 指明是合同落账、回滚、重落账、补录同步、定时器、公式重算、股票结算还是手工修改。通过 `(company_id, field_key)` 加上 `occurred_at` 排序，可以还原某公司某一字段的全部演变过程；加上 `trace_id`，又能横向串联到审计日志、检查记录和确认记录。

字段日志对两个维度做了特殊处理：

1. 区域字段事件把 `company_id` 置空并把 `region_id` 指向区域；
2. 结构变更可能不涉及具体公司，因此 `company_id` 允许为空。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py:18-73](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L18-L73)

## 合同引擎数据写入路径

合同数据不会绕过引擎直接改写字段值。所有影响字段的合法路径最终都经过 `apply_effects`。

```mermaid
flowchart TD
    Start(["发起合同流程"]) --> CreateDraft["创建 DRAFT 合同"]
    CreateDraft --> SubmitCheck["校验并提交检查记录"]
    SubmitCheck --> PartyConfirm{"各方确认完成?"}
    PartyConfirm -->|"未完成"| HoldParty["停留在待参与方确认"]
    PartyConfirm -->|"已完成"| GenerateNumber["生成统一编号"]
    GenerateNumber --> Execute["执行业务插件"]
    Execute --> Recheck{"落账前检查通过?"}
    Recheck -->|"失败"| ExecFail["状态置 EXEC_FAILED"]
    Recheck -->|"通过"| Apply["apply_effects 写入 effect 和 field log"]
    Apply --> Posted["状态置 POSTED"]
    Posted --> ModifyFlow{"是否需要修改?"}
    ModifyFlow -->|"否"| Done(["结束"])
    ModifyFlow -->|"是"| Freezing["冻结参与方公司全部资源"]
    Freezing --> Review["超级管理员审核"]
    Review --> Reject["驳回，恢复 MOD_EDITING"]
    Review --> Approve["审核通过，round_no + 1"]
    Approve --> RollbackOld["rollback_round 逆序回放旧轮次"]
    RollbackOld --> Repost["重新执行并重落账"]
    Repost --> Thaw["解冻并通知参与方"]
    Thaw --> Done
```

**图表来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:546-622](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L546-L622)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:625-712](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L625-L712)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:818-845](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L818-L845)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:2130-2206](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L2130-L2206)

### 写盘时序

1. **读当前值或补录基准值**：补录模式下使用所补录财年的快照作为 `before_raw` 的计算起点，而非当前值。
2. **计算 after_raw**：依据 `ADD`、`SUB`、`SET` 三种算子的语义组合多个效果。
3. **落盘字段值**：通过 `_write_value` 写入目标财年行或实体行；财年定时器下的一些实体字段只写入审计不回写当前值。
4. **写入不可变效果**：`ContractFieldEffect.objects.create` 在同一事务内追加。
5. **写入字段日志**：`write_field_log` 追加 `VALUE_CHANGE` 或相关源的动作记录。
6. **广播变更**：对公司视图或区域视图发送资源变更信号。

### 回滚机制

`rollback_round` 不删除历史效果。它按 `created_at` 和主键降序取出目标轮次的效果，再按照 `plugins_runtime.ops` 中定义的逆语义重放。容器字段走补偿逆，字典字段按 key 补偿；只有这样才保持审计表严格不变，同时又能在数学上抵消上一轮的影响。

修改流程中先 `rollback_round` 再重执行，最后重新落账并把 `round_no` 保持在更高值，从而形成一轮接一轮的可审计轨迹。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:546-712](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L546-L712)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:625-712](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L625-L712)

## 常用查询模式与性能注意事项

### 按 company_id 与 fiscal_period 聚合

最典型的财务或经营报表查询需要从两条路径取得“基础值 + 累计效应”：

1. 从公司领域数据表取当期或最新财年值；
2. 通过 `contract_field_effects` 中 `round_no` 等于公司当前轮次的有效效果，按 `(company_id, field_key)` 聚合 `op` 和 `value_raw`；
3. 必要时再按 `field_logs` 中的 `VALUE_CHANGE` 合并历史，并用 `occurred_at` 限制统计区间。

由于 `before_raw` 与 `after_raw` 都采用 JSONB 存储，简单求和不能直接得到净额，需要先按 `op` 分支解析：`ADD` 与 `SUB` 应算术叠加，`SET` 应覆盖或以最后一次生效为准。

### 性能注意事项

| 场景 | 现有优化 | 注意事项 |
|---|---|---|
| 合同可见性过滤 | `parties` 列的 `GinIndex(jsonb_path_ops)` | 使用 `@>` 包含条件；避免对数组元素函数包装后过滤 |
| 增量同步与列表排序 | `updated_at` 单列索引 | `status + updated_at` 联合索引适合常见分页 |
| 按公司查看字段变更 | `field_logs` 上 `(company, field_key, occurred_at)` | 按 `trace_id` 跳转时配合单独索引 |
| 合同回滚 | `(contract, round_no)` 索引 | 轮次数量随修改增多线性增长 |
| 冻结守卫 | `(company, field_key, unfrozen_at)` | 长期不释放冻结会拖慢守卫查询 |
| 合同软删除 | 应用层查询需判空 `deleted_at` | 目前无全局唯一物理索引，大批量过滤时应增加必要联合索引 |
| 字段日志只追加 | 无 UPDATE/DELETE | 历史膨胀后应考虑归档策略与定期索引重建 |

合同状态的 `IDX` 组合索引覆盖了常见筛选，但 `deleted_at` 属于软删除标记，查询语句必须显式过滤。另外，`company_id`、`fiscal_year_id`、`contract_id` 均可为空，组合查询时需结合 `IS NOT NULL` 过滤以保证索引选择性。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:76-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L76-L90)
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py:62-73](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L62-L73)
- [BusinessCompetitionManagerWeb/apps/competition/ledger/models.py:20-24](file://BusinessCompetitionManagerWeb/apps/competition/ledger/models.py#L20-L24)

## 故障排查指南

### 尝试更新或删除字段日志

如果程序报出“字段日志只增不删”，说明代码试图修改已有 `FieldLog`。这类错误通常来自批量脚本或测试未按设计用新增记录表达“撤销”。正确做法是通过新的回滚记录、`CONTRACT_ROLLBACK` 或 `CONTRACT_REPOST` 源记录来表达变化，而不是改写历史行。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py:68-73](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L68-L73)

### 尝试更新字段效果

`ContractFieldEffect.save()` 对已存在主键对象直接拒绝写入。若发现落账效果与实际值不一致，应检查是否有代码绕过了引擎直接更新字段；合规修复方式是走 `rollback_round` 重新生成效果。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/models.py:181-190](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L181-L190)

### 合同无法落账或提示资源冻结

当公司存在活跃冻结行时，手工修改或其他合同落账会被守卫拦截。应优先确认：

1. 是否存在 `unfrozen_at IS NULL` 的冻结记录；
2. 冻结原因是修改中还是超时未处理；
3. 定时任务是否已释放超时冻结；
4. 当前修改合同与受冻结合同是否为同一份——同一合同的修改重落账允许自身冻结。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:818-867](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L818-L867)

### 合同软删除为何仍报错

软删除只允许从特定可删除状态出发，并在同一事务内完成回滚、撤回补录同步、解冻和设置 `deleted_at`。如果当前 `status` 不在允许的集合里，必须先回到可删除状态，例如先终止合同。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:1761-1784](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L1761-L1784)

### 修改后旧落账没有回滚

检查目标轮次是否有效果记录，并确认 `rollback_round` 传入的 `round_no` 确实是当前轮次。首轮落账的 `round_no` 是 0，比较时必须区分“首轮”和“第 0 轮”的含义。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:625-712](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L625-L712)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:1787-1795](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L1787-L1795)

### 审计日志缺失

审计日志、检查记录与字段日志的设计都允许失败不掩盖主业务错误。检查失败时记录是异步重试补偿写入；若仍缺失，应优先查看 `audit_logs` 与 `contracts_contract_check` 中的失败原因，而非只看字段值是否正确。

**节来源**
- [BusinessCompetitionManagerWeb/apps/competition/audit/models.py:7-17](file://BusinessCompetitionManagerWeb/apps/competition/audit/models.py#L7-L17)
- [BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py:69-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/engine.py#L69-L90)

## 结论

比赛库 `comp_<id>` 的数据层围绕“只读历史、可回滚、可重放”这一核心原则设计。`Company` 提供参赛主体，`Contract` 通过 `parties` JSONB 实现灵活的多对多关系，`ContractFieldEffect` 提供落账后的不可变数学证据，`FieldLog` 提供面向用户的完整变更历史，`ContractFreeze` 保护并发修改期的公司资源，`AuditLog` 则提供跨模型的通用审计入口。

阅读这套 schema 时建议按以下顺序：

1. 先看 `contracts.contract.status` 确定合同所处的生命周期阶段；
2. 再看 `round_no` 确定属于哪一轮落账；
3. 用 `contract_field_effects` 验证金额与字段值的精确来源；
4. 用 `field_logs` 解释人类可读的历史变化；
5. 用 `contract_freeze` 判断当前公司是否正被另一份合同的修改流程锁住。

这套设计的代价是历史表会持续增长，因此在生产环境中应当关注字段日志的归档策略、`parties` GIN 索引的选择性，以及软删除查询中的必需过滤条件。

[本节不需要具体源码引用]