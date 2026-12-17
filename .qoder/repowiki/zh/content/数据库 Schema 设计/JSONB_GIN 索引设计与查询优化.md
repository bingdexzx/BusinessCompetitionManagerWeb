# JSONB/GIN 索引设计与查询优化

<cite>
**本文档引用的文件**
- [contracts/models.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py)
- [0004_contract_idx_contract_parties_gin.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0004_contract_idx_contract_parties_gin.py)
- [fieldlogs/models.py](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py)
- [logs/models.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py)
- [0003_partition_network_logs.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0003_partition_network_logs.py)
- [0005_drop_redundant_networklog_indexes.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0005_drop_redundant_networklog_indexes.py)
- [0006_networklog_path_trgm_idx.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0006_networklog_path_trgm_idx.py)
- [basedata/models.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py)
- [basedata/dataschema_storage.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py)
- [companies/models.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py)
- [0015_mapnode_idx_map_nodes_region.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0015_mapnode_idx_map_nodes_region.py)
- [0005_company_idx_companies_region.py](file://BusinessCompetitionManagerWeb/apps/competition/companies/migrations/0005_company_idx_companies_region.py)
- [0015_drop_redundant_fieldeffect_contract_idx.py](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0015_drop_redundant_fieldeffect_contract_idx.py)
- [0006_remove_fieldlog_fieldlogs_f_contrac_db3052_idx.py](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/migrations/0006_remove_fieldlog_fieldlogs_f_contrac_db3052_idx.py)
- [0007_drop_redundant_company_idx.py](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/migrations/0007_drop_redundant_company_idx.py)
- [0003_drop_redundant_fk_indexes.py](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/migrations/0003_drop_redundant_fk_indexes.py)
- [0008_drop_redundant_company_idx.py](file://BusinessCompetitionManagerWeb/apps/competition/industries/migrations/0008_drop_redundant_company_idx.py)
- [0003_drop_redundant_company_idx.py](file://BusinessCompetitionManagerWeb/apps/competition/ledger/migrations/0003_drop_redundant_company_idx.py)
- [0005_drop_redundant_fk_indexes.py](file://BusinessCompetitionManagerWeb/apps/competition/stock/migrations/0005_drop_redundant_fk_indexes.py)
- [tests_network_log.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/tests_network_log.py)
- [basedata/views.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py)
- [settings/base.py](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖关系分析](#依赖关系分析)
7. [性能考量与本轮索引清理](#性能考量与本轮索引清理)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录](#附录)

## 引言

本项目使用 PostgreSQL，通过 Django ORM 在业务模型上大量存储结构化扩展数据，并把可索引的动态字段落盘到物理列。设计 JSONB 与 GIN 索引时，需要回答三个问题：

- 哪些字段是「真正需要按内容检索」的完整 JSONB 对象？
- 哪些字段虽然语义上是 JSON，但已被改写为物理列、可以走常规 B-tree 索引？
- 动态字段键来自运行时 Schema，如何既保证可扩展性，又避免全表扫描？

本文以 `contracts.parties` 的 GIN 索引为主线，系统梳理 `FieldLog.before_raw/after_raw`、合同 `inputs` 与 `device_snapshot`、公司 `industry_key` 动态字段、基于数据 Schema 的 dynamic storage、按月分区的网络日志 `device_snapshot`，以及 `map_nodes.region` 区域匹配索引等大 JSONB 列的索引策略与查询定位方法。本轮更新还补充了七项冗余索引删除与 `networklog.path` pg_trgm 表达式的结论。

## 项目结构

JSONB 与索引相关代码主要分布在以下应用模块中：

| 模块 | 角色 | JSONB 重点字段 |
|---|---|---|
| `apps.competition.contracts` | 合同模型与状态机 | `parties`、`inputs`、`proposed_inputs`、`proposed_parties`、`device_snapshot` |
| `apps.competition.fieldlogs` | 字段变更审计日志 | `before_raw`、`after_raw`、`device_snapshot` |
| `apps.global_.logs` | 全局网络日志 | `device_snapshot`（按月分区） |
| `apps.competition.basedata` | 动态类型元数据 | `default_value`、`options`、`attrs_schema`、`attrs`、`schema` |
| `apps.competition.companies` | 公司实体 | 无 JSONB；产业类型由 `industry_key` 引用动态 Schema |

```mermaid
graph TB
    Contracts["合同模型<br/>Parties / Inputs"] --> GinIdx["GIN 索引<br/>idx_contract_parties_gin"]
    Contracts --> State["状态与编号"]
    FieldLogs["字段日志<br/>变更前/后值"] --> ContractFk["外键 → 合同"]
    Logs["网络日志<br/>设备快照"] --> Partitions["按月 RANGE 分区"]
    BasedataMeta["动态类型元数据<br/>dm_types / dm_fields / dm_records"] --> Storage["按类型分表 + 一字段一列"]
    Companies["公司<br/>industry_key"] --> BasedataMeta
    MapNode["地图节点<br/>region 匹配"] --> RegionIdx["idx_map_nodes_region"]
```

**图表来源**
- [contracts/models.py:30-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L30-L90)
- [fieldlogs/models.py:30-75](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L30-L75)
- [logs/models.py:40-115](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L40-L115)
- [basedata/models.py:200-380](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L380)
- [companies/models.py:30-41](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py#L30-L41)
- [0015_mapnode_idx_map_nodes_region.py:1-17](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0015_mapnode_idx_map_nodes_region.py#L1-L17)

本节仅做目录级说明，未对具体源码逻辑进行分析。

## 核心组件

### 1. 合同参与方 JSONB 与 GIN 索引

`Contract` 模型的 `parties` 字段是本次文档的核心：它记录合同各参与方的角色、公司 ID、确认顺序和时间。由于一份比赛内合同可达数千条，可见性过滤必须在数据库层完成，而不是把 2000+ 条合同拉到 Python 后再过滤。因此模型 Meta 上定义了 `GinIndex`，操作符类采用 `jsonb_path_ops`。

其等价 SQL 索引定义可在迁移文件中找到，迁移名称表明这是一个单独创建 GIN 索引的迁移。

### 2. 字段日志中的变更前后 JSONB

`FieldLog` 使用两个 JSONB 字段记录值变更前后的原始值，并配合 `before_raw` / `after_raw` 组成不可变审计流水。该表声明只增不删，并通过 `company`、`contract`、`operator_id`、`occurred_at` 建立复合索引用于列表与时间倒序查询。

### 3. 动态字段的两种存储方式

系统中存在两条并行线索：

- **已迁移完成的动态类型**：`DataModelRecord.data` 只是从物理表读取的兼容属性，真实数据不再存 JSONB。
- **仍保留 JSONB 的动态字段定义与关系属性**：如 `default_value`、`options`、`attrs`、`attr_schema`、`schema`。

这一拆分直接影响索引策略：历史 JSONB 适合 GIN，物理列适合普通 B-tree 索引。

### 4. 网络日志的大 JSONB 列与月度分区

`NetworkLog.device_snapshot` 是每条 API 请求的内联设备快照。为控制增长，迁移把单表改为 `PARTITION BY RANGE (occurred_at)`，并按实际月份补齐未来 3 个月及 DEFAULT 兜底分区。大 JSONB 列本身不参与分区，但分区把热点压进当前月份，使 `occurred_at` 范围查询可以快速跳过无关历史分区。

**章节来源**
- [contracts/models.py:30-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L30-L90)
- [0004_contract_idx_contract_parties_gin.py:1-30](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0004_contract_idx_contract_parties_gin.py#L1-L30)
- [fieldlogs/models.py:30-75](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L30-L75)
- [basedata/models.py:200-380](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L380)
- [logs/models.py:40-115](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L40-L115)
- [0003_partition_network_logs.py:1-60](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0003_partition_network_logs.py#L1-L60)

## 架构总览

下图展示 JSONB 与 GIN 索引在整个数据访问路径中的位置：ORM 层生成 JSONB containment 或路径表达式，PostgreSQL 引擎通过 GIN 或分区进行初步裁剪，再交给业务层做结果聚合。`pg_trgm` 路径 trigram 索引随后承担 `path__icontains` 这类模糊搜索的职责。

```mermaid
flowchart TD
    Client["前端 / 内部调用者"] --> Api["Django REST API"]
    Api --> Query["Django ORM 查询构建器"]
    Query --> JsonbContainment["JSONB containment:<br/>parties @> [...]"]
    Query --> JsonbPath["JSONB 路径表达式:<br/>->>'company'"]
    Query --> PartitionScan["occurred_at 范围查询"]
    Query --> PathLike["path__icontains<br/>LIKE '%x%'"]
    PartitionScan --> RangePartitions["RANGE 月度分区"]
    JsonbContainment --> GinIdx["GIN idx_contract_parties_gin<br/>opclass jsonb_path_ops"]
    JsonbPath --> PathOps["pg_catalog.jsonb_path_ops"]
    PathLike --> TrgmIdx["gin path_trgm_idx<br/>upper(path::text) gin_trgm_ops"]
    RangePartitions --> TimeIndex["(user, device, competition) × occurred_at 索引"]
    GinIdx --> Rows["候选行"]
    PathOps --> Rows
    TrgmIdx --> Rows
    TimeIndex --> Rows
    Rows --> Serializer["序列化与分页返回"]
```

**图表来源**
- [contracts/models.py:30-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L30-L90)
- [0004_contract_idx_contract_parties_gin.py:10-20](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0004_contract_idx_contract_parties_gin.py#L10-L20)
- [logs/models.py:40-115](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L40-L115)
- [0006_networklog_path_trgm_idx.py:1-30](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0006_networklog_path_trgm_idx.py#L1-L30)

## 详细组件分析

### 合同参与方：`parties` 与 GIN 索引的实际利用方式

#### 字段设计与索引约束

| 项目 | 内容 |
|---|---|
| 字段名 | `parties` |
| 数据类型 | `JSONField`，默认空列表 |
| 数据结构 | 数组形式，元素含 `role`、`companyId`、`confirmOrder`、`confirmAt` 等键 |
| 索引 | `idx_contract_parties_gin`，`opclasses=['jsonb_path_ops']` |
| 典型用途 | 按公司 ID 做可见性过滤 |
| 数据来源 | 迁移 `0004_contract_idx_contract_parties_gin` 明确追加该索引 |
| 运行依赖 | `django.contrib.postgres` 已注册，注释说明其服务于 `contracts.parties` 的 JSONB GIN 索引 |

#### 索引为什么能加速 `parties->>'company'` 类查询

`jsonb_path_ops` 是面向 JSONB containment 与路径比较的专用操作符类。它的核心特点是：

1. 把 JSONB 值拆成若干「键-标量值」项；
2. 对 `@>`、`?` 以及不含复杂嵌套的路径比较保持高效；
3. 不保存完整 JSON 树的层级结构，从而降低索引体积和维护成本。

这意味着当查询写为「参与方数组包含某个公司信息」的 containment 形式时，PostgreSQL 可以先用 GIN 缩小候选行，而不是对每条合同的 `parties` 做全量解析。若查询进一步写成 `parties->>'company' = ...` 的形式，则依赖 `jsonb_path_ops` 的路径能力进行条件匹配。

需要注意：GIN 只保证「能用索引快速找到可能符合条件的行」，不等于 `WHERE` 里的每个子表达式都能全部被索引吸收。如果 `WHERE` 中还加了无法被 GIN 表达的函数、正则或 `ISNULL` 等条件，执行计划仍会退化为 GIN Scan + Index Cond + Bitmap Heap Scan 的组合。

#### 推荐写法对照

| 查询目标 | 建议 SQL 形态 | ORM 注意 |
|---|---|---|
| 判断某公司在参与方数组中 | `SELECT ... WHERE parties @> '[{"companyId": N}]'::jsonb` | 优先用 containment 构造数组包裹的目标值 |
| 按参与方里某一字符串键筛选 | 用 `->>'key'` 写出路径表达式，让 `jsonb_path_ops` 参与匹配 | 避免在键上做无索引函数 |
| 多公司联合筛选 | `parties @> array[...]` 转 JSON 数组 | ORM 侧不要拼接字符串 JSON，使用参数化的 JSON 构造 |
| 合同总数 + 最新修改时间 | `UPDATE ... SET updated_at = NOW() WHERE id = ...` | 已有 `updated_at` 和 `(status, updated_at)` 索引 |

#### 查询执行流程示意

```mermaid
flowchart TD
    Start["按公司可见性筛合同"] --> Containment["JSONB containment<br/>parties @> [{\"companyId\": N}]"]
    Containment --> GinScan["GIN 扫描<br/>idx_contract_parties_gin"]
    GinScan --> Candidate["候选主键"]
    Candidate --> Heap["堆访问取整行"]
    Heap --> Filter["剩余 WHERE 条件"]
    Filter --> Sort["按 updated_at 排序"]
    Sort --> Limit["分页 LIMIT"]
```

**图表来源**
- [contracts/models.py:34-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L34-L90)
- [0004_contract_idx_contract_parties_gin.py:10-20](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0004_contract_idx_contract_parties_gin.py#L10-L20)
- [settings/base.py:100-110](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L100-L110)

**章节来源**
- [contracts/models.py:34-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L34-L90)
- [0004_contract_idx_contract_parties_gin.py:1-30](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0004_contract_idx_contract_parties_gin.py#L1-L30)
- [settings/base.py:100-110](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L100-L110)

### 字段日志：`before_raw` / `after_raw` / `device_snapshot`

`FieldLog` 的审计字段设计体现了「JSONB 适合存变更体，但不盲目加索引」的原则：

| JSONB 字段 | 作用 | 是否建 GIN | 推荐替代 |
|---|---|---|---|
| `before_raw` | 变更前值 | 否 | 仅按 `company`、`contract`、`occurred_at` 复合索引查询 |
| `after_raw` | 变更后值 | 否 | 同上 |
| `device_snapshot` | 变更时的设备信息 | 否 | 作为附加上下文返回，不做检索维度 |

该表的关键性能设计有三点：

1. 强制 `save()` 与 `delete()` 阻止更新与删除，使日志成为只 append 流；
2. 对 `(company, field_key, occurred_at)` 建复合索引，满足公司视角的时间线查询；
3. 通过外键与 `trace_id` 把「合同字段效果」和「字段日志」双向互链。

**章节来源**
- [fieldlogs/models.py:10-76](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L10-L76)

### 动态字段与 `CompanyInfo` 风格动态列

#### 历史 JSONB 现状

`DataModelRecord.data` 被实现为从物理表加载字段的兼容属性，代码注释明确指出其不再保存 JSONB 数据列。真正的动态字段存储在：

- `DataModelType`：一个动态类型对应一张物理表；
- `DataModelField`：一个字段对应一条记录，包含 `key`、`column_name`、`field_type`、`unit`、`required` 等；
- 每种字段的存储类型映射集中在 `dataschema_storage.FIELDSQL_TYPES`，其中 `LIST` 与 `JSON` 映射为 `jsonb`。

因此，真正会以 JSONB 物理列落盘的动态字段只有：

- `LIST` 类型字段；
- `JSON` 类型字段。

#### 动态键带来的性能隐患

`DataModelField.key` 是字段键名，而 `company.industry_key` 决定该公司使用的是哪一套动态 Schema。若业务层直接根据 `industry_key` 推导出字段键名，再通过 JSONB containment 或 `->>` 动态拼接 SQL，会出现三类隐患：

1. **键名不稳定**：字段键来自业务 Schema，发布新字段或重命名字段时会改变查询语义；
2. **键名不能进入标识符白名单**：`dataschema_storage` 使用正则 `_safe_candidate` 校验列名，防止非法标识符注入，因此非规范字段键会被降级为 `field_<id>`；
3. **GIN 无法有效支持「列名动态拼接」的场景**：GIN 只能索引已知 JSON 路径，不能在运行时随机决定路径且同时获得良好选择性。

推荐做法是让 `dataschema_storage.ensure_field_column` 为每个字段分配稳定的物理列，并把 JSONB 仅用于仍需要的 `LIST` / `JSON` 类型；普通 `TEXT`、`NUMBER`、`BOOLEAN`、`DATE` 等都走物理列上的普通索引。

#### 动态字段读写流程

```mermaid
flowchart TD
    Request["写入动态字段"] --> TypeLookup["按 DataModelType 查类型"]
    TypeLookup --> EnsureColumn["ensure_field_column<br/>确保物理列存在"]
    EnsureColumn --> ColumnExists{"列是否存在"}
    ColumnExists -->|"否"| AddColumn["ALTER TABLE ADD COLUMN"]
    ColumnExists -->|"是"| WriteValue
    AddColumn --> WriteValue["写入对应物理列"]
    ReadRequest["读取 record.data"] --> AttachCache["attach_record_data"]
    AttachCache --> GroupByType["按 type_id 分组批量读取"]
    GroupByType --> PhysicalRows["从类型物理表拉回行"]
    PhysicalRows --> RecordDict["拼装为 dict"]
```

**图表来源**
- [basedata/models.py:200-380](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L380)
- [basedata/dataschema_storage.py:160-215](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L160-L215)
- [basedata/dataschema_storage.py:296-340](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L296-L340)
- [basedata/dataschema_storage.py:341-492](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L341-L492)

**章节来源**
- [basedata/models.py:200-412](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L412)
- [basedata/dataschema_storage.py:1-160](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L1-L160)
- [basedata/dataschema_storage.py:160-340](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L160-L340)
- [basedata/views.py:3-6](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L3-L6)
- [companies/models.py:1-38](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py#L1-L38)

### 网络日志：大 JSONB 列、按月分区与 `path` 的 pg_trgm 索引

`NetworkLog` 是唯一把「高频写入 + 大对象 + 时间范围查询 + 长期保留」组合在一起的表，其设计方案值得作为新增 JSONB 日志表的样板。本轮更新补充了两项变化：删除从未命中或被覆盖的冗余索引，以及为 `path` 增加 pg_trgm GIN 表达式索引。

#### 模型结构要点

| 字段 | 类型 | 索引或特殊处理 |
|---|---|---|
| `trace_id` | varchar(64) | 已有 `db_index=True`；`varchar_pattern_ops` LIKE 索引已于本轮删除，改由精确查找复用 |
| `device_snapshot` | JSONField | 大 JSONB 对象，不单独建 GIN |
| `method` | varchar(8) | 无额外索引 |
| `path` | varchar(500) | 由 `logs_networ_path_trgm_idx` 提供 pg_trgm GIN 表达式索引 |
| `query` | text | 脱敏存储，不检索 |
| `status` | integer | 无额外索引 |
| `duration_ms` | integer | 无额外索引 |
| `ip` | inet | 无额外索引 |
| `payload_digest` | text | 只存摘要，不用 JSONB |
| `response_digest` | text | 同左 |
| `occurred_at` | timestamptz | 分区键 + `logs_networ_occurred_idx` |
| `device_id` | bigint | `(device_id, occurred_at)`，独立 `device_id` 索引于本轮删除 |
| `user_id` | bigint | `(user_id, occurred_at)`，独立 `user_id` 索引于本轮删除 |
| `competition_id` | bigint | `(competition_id, occurred_at)` |

#### 分区策略

分区迁移的核心规则包括：

- 主键改为主键加分区键 `(id, occurred_at)`；
- 老表改名 `logs_networklog_legacy` 后重建父表；
- 按历史出现的月份为旧数据建立分区；
- 自动为当年及未来 3 个月建立分区；
- 增加 `DEFAULT` 分区兜底；
- 重新同步 `setval` 以恢复 identity 序列；
- 反向迁移只做合并回单表。

这种设计的收益是：只要上层 `WHERE occurred_at BETWEEN ...` 的条件足够精确，PostgreSQL 可以直接剪掉无关月份分区，即使 `device_snapshot` 仍然很大。

#### 冗余索引清理

本轮迁移删除了以下不再被使用或被复合索引最左前缀覆盖的网络日志索引：

| 被删除索引 | 原因 | 保留服务方 |
|---|---|---|
| `logs_networklog_trace_id_..._like` | 代码只有 `trace_id=` 精确查询，无前缀 `LIKE` | `(trace_id, ...) ` 或父表主键 |
| `logs_networklog_user_id_...` | 被 `(user_id, occurred_at)` 复合索引的最左前缀覆盖，零次扫描命中 | `logs_networ_occurred_idx` 与用户时间侧索引 |
| `logs_networklog_device_id_...` | 被 `(device_id, occurred_at)` 复合索引的最左前缀覆盖，零次扫描命中 | `(device_id, occurred_at)` 索引 |

这些 `DROP INDEX IF EXISTS` 语句作用在分区父表上，子分区索引随之自动删除；`REVERSE_SQL` 通过 `CREATE INDEX IF NOT EXISTS` 在现有分区上重建，便于回滚。

#### `path` 的 pg_trgm 表达式索引

Django 的 `path__icontains` 会生成形如 `UPPER(path::text) LIKE UPPER('%x%')` 的模式。普通的 B-tree 无法服务前导 `%` 的 `LIKE`，会导致按 `path` 模糊搜索退化为分区全扫描。因此迁移：

1. 通过 `CREATE EXTENSION IF NOT EXISTS pg_trgm;` 启用 trusted 扩展；
2. 在分区父表创建 `gin (upper(path::text) gin_trgm_ops)` 表达式索引 `logs_networ_path_trgm_idx`；
3. 因作用对象是父表，PG 会自动为该索引的所有现有分区及后续新建分区生效。

正向 SQL 显式指定 `IF NOT EXISTS`，幂等地完成安装；反向只删除索引而不删除扩展，因为 `pg_trgm` 也可能被其他查询复用。

#### 大 JSONB 列的取舍

`device_snapshot` 虽未加 GIN 索引，但具有以下特征，使不加索引仍是合理选择：

1. 写入是 append-only，没有 UPDATE/DELETE；
2. 常用检索维度是 `user_id`、`device_id`、`competition_id`、`trace_id`、`occurred_at`，这些都已建模为普通列和复合索引；
3. 快照主要用于按 trace 还原一次请求的设备环境，选择性低，GIN 维护成本高；
4. 若确实要按快照字段检索，应先考虑把热点键抽取为普通列，例如 `os`、`browser`、`method`、`path`。

#### 开关行为

测试覆盖了默认开启、关闭后跳过写入、再次开启后继续写入的行为，可用于验证上线后日志是否仍在产生。

**章节来源**
- [logs/models.py:40-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L40-L123)
- [0003_partition_network_logs.py:1-192](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0003_partition_network_logs.py#L1-L192)
- [0005_drop_redundant_networklog_indexes.py:1-35](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0005_drop_redundant_networklog_indexes.py#L1-L35)
- [0006_networklog_path_trgm_idx.py:1-30](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0006_networklog_path_trgm_idx.py#L1-L30)
- [tests_network_log.py:1-113](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/tests_network_log.py#L1-L113)

### 地图节点区域匹配索引

除 JSONB 相关场景外，本次优化还为 `MapNode.region` 创建了专用索引，用于支撑“按 location 匹配节点名”的区域总览场景。

| 项目 | 内容 |
|---|---|
| 字段 | `region`（FK 到 `regions.Region`） |
| 索引 | `idx_map_nodes_region` |
| 迁移 | `0015_mapnode_idx_map_nodes_region` |
| 上游依赖 | `0014_mapsettings_layers_meta_mapsettings_region_names` |

该索引与 `companies.region` 上的 `idx_companies_region` 属于同一类模式：当查询以 region 为筛选维度时，从原先的全表扫描变为索引扫描。需要注意的是，`MapNode.region` 与 `Company.region` 都通过 FK 间接关联区域表，前者侧重地理空间/地图节点集合的归属过滤，后者侧重公司维度的总览与重算；两者共享同一 `regions` 表，但查询主体不同。

**章节来源**
- [0015_mapnode_idx_map_nodes_region.py:1-17](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0015_mapnode_idx_map_nodes_region.py#L1-L17)
- [companies/models.py:26-41](file://BusinessCompetitionManagerWeb/apps/competition/companies/models.py#L26-L41)
- [0005_company_idx_companies_region.py:1-18](file://BusinessCompetitionManagerWeb/apps/competition/companies/migrations/0005_company_idx_companies_region.py#L1-L18)

### 其他 JSONB 字段清单

| 模型 | 字段 | 用途 | 索引建议 |
|---|---|---|---|
| `Contract` | `parties` | 参与方数组与可见性 | 已建 GIN `idx_contract_parties_gin`，`jsonb_path_ops` |
| `Contract` | `inputs` | 合同输入内容 | 一般不检索时不加索引；若按 key 读，优先考虑契约化 |
| `ContractModRequest` | `proposed_inputs` | 拟修改输入 | 审阅查询优先按 `submitted_at`、`contract` 过滤 |
| `ContractModRequest` | `proposed_parties` | 拟修改参与方 | 同左；如需按公司可见性，应新增 GIN |
| `ContractConfirmation` | `device_snapshot` | 确认时设备快照 | 通常只跟随主键或关联读取 |
| `ContractFieldEffect` | `value_raw` / `before_raw` / `after_raw` | 落账效果原始值 | 审计列，可按 `(contract, round_no)` 有序读取 |
| `FieldLog` | `before_raw` / `after_raw` | 值变更前后可见 | 依赖 `(company, field_key, occurred_at)` |
| `FieldLog` | `device_snapshot` | 变更记录时的设备信息 | 只追加，不做检索维度 |
| `NetworkLogUser` | `last_login_at` 所在复合索引 | 最近登录时间 | 复合索引 `(user, last_login_at)` 已包含用户维度 |
| `BroadcastEvent` | `payload` | 轻量事件负载 | 按 `(competition_id, seq)` 重放 |
| `FiscalFieldSnapshot` | `snapshot`、`value` | 财务报表快照与值 | 按 `(company, field_key)`、`(region, field_key)`、`unfrozen_at` 索引辅助 |
| `CompanyFieldValue` | `value` | 产业字段值 | 已按 `(company, field_key)` 及独立 `field_key` 索引 |
| `DataModelField` | `default_value`、`timer_value`、`meta` | 初始值/定时器/扩展元数据 | 低频元数据，无需 JSONB 索引 |
| `IndustryKeySet` | `industry_keys` | 产业 Key 集合 | 低频枚举型元数据，无需 GIN |
| `StockStock` / `StockFundsAccount` / `StockHolding` | 各自 JSONB 扩展 | 行情、资金账户、持仓扩展 | 均按 `updated_at`、`(owner_type, user_id)`、`(stock, round, status)` 等普通复合索引组织 |

本节仅汇总字段用途；是否需要新建索引需结合具体查询模式判断。

## 依赖关系分析

```mermaid
graph LR
    BaseSettings["settings.base.py<br/>django.contrib.postgres"] --> ContractsApp["apps.competition.contracts.models"]
    ContractsApp --> GinMigration["migrations/0004_contract_idx_contract_parties_gin"]
    FieldsApp["apps.competition.fieldlogs.models"] --> ContractsApp
    LogsApp["apps.global_.logs.models"] --> LogPartition["migrations/0003_partition_network_logs"]
    LogsApp --> RedundantDrop["0005_drop_redundant_networklog_indexes"]
    RedundantDrop --> TrgmIdx["0006_networklog_path_trgm_idx"]
    BasedataModels["apps.competition.basedata.models"] --> Storage["dataschema_storage.py"]
    Companies["apps.competition.companies.models"] --> BasedataModels
    Storage --> FieldKey["DataModelField.key<br/>→ column_name"]
    Regions["regions 子应用"] --> CompanyRegion["idx_companies_region"]
    Regions --> MapNodeRegion["idx_map_nodes_region"]
```

**图表来源**
- [settings/base.py:100-110](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L100-L110)
- [contracts/models.py:34-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L34-L90)
- [0004_contract_idx_contract_parties_gin.py:10-20](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0004_contract_idx_contract_parties_gin.py#L10-L20)
- [0005_drop_redundant_networklog_indexes.py:10-33](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0005_drop_redundant_networklog_indexes.py#L10-L33)
- [0006_networklog_path_trgm_idx.py:14-28](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0006_networklog_path_trgm_idx.py#L14-L28)
- [0015_mapnode_idx_map_nodes_region.py:6-15](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0015_mapnode_idx_map_nodes_region.py#L6-L15)

### 耦合与风险

| 依赖方向 | 风险 | 缓解方式 |
|---|---|---|
| `contracts` 依赖 `django.contrib.postgres.GinIndex` | 未安装扩展或后端配置变化会导致迁移失败 | 保持 `base.py` 中 postgres contrib 依赖，并用迁移脚本统一创建索引 |
| 动态类型依赖 `DataModelField.column_name` | 字段键不合法时会降级为 `field_<id>`，查询稳定性下降 | 使用 `dataschema_storage._safe_candidate` 规则，并记录迁移日志 |
| 网络日志分区依赖 `occurred_at` | 不带时间范围查询会退化全表分区扫描 | 所有日志查询必须带上 `occurred_at` 边界 |
| `FieldLog` 禁止更新删除 | 审计完整性要求严格 | 修复错误应追加新日志，而非原地覆盖 |
| `pg_trgm` 表达式索引依赖扩展 | PG13+ 才内置，低版本需手动安装 | 迁移中已使用 `CREATE EXTENSION IF NOT EXISTS pg_trgm` |
| 父表索引随分区继承 | 误删父表索引不会自动影响子分区行为 | 通过迁移脚本显式作用在父表上，`REVERSE_SQL` 重建 |

**章节来源**
- [settings/base.py:100-110](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L100-L110)
- [contracts/models.py:34-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L34-L90)
- [logs/models.py:40-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L40-L123)
- [0006_networklog_path_trgm_idx.py:1-30](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0006_networklog_path_trgm_idx.py#L1-L30)
- [fieldlogs/models.py:30-76](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L30-L76)
- [basedata/dataschema_storage.py:80-160](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L80-L160)

## 性能考量与本轮索引清理

### GIN 索引的适用边界

GIN 适合以下 JSONB 查询：

- 数组 containment：`parties @> [...]`；
- 键存在性判断：`? 'companyId'`；
- 简单路径比较：`->>'key' = ...`；
- 顶层或浅层键查找。

不适合的情况包括：

- 任意深度的深嵌套模糊搜索；
- 在 JSON 值上使用函数、正则或 `LIKE`；
- 高更新频率加上极小选择性；
- 每行 JSON 极大、但只需读固定几个键。

对最后一种情况，更好的做法是把热点键提升为普通列。本项目中 `NetworkLog` 把 `method`、`path`、`status`、`duration_ms` 都做成普通列，正是这种思路。

### 分区对大 JSONB 列的价值

对于 append-only 的大 JSONB 日志表，分区的价值不在 JSONB 本身，而在时间列。只要查询带有有意义的 `occurred_at` 范围，PostgreSQL 就能避免扫描旧月分区。

### 动态字段的索引选择

| 字段语义 | 推荐存储 | 推荐索引 |
|---|---|---|
| 稳定键、频繁按值筛选 | 物理列 | 单列索引或复合索引 |
| LIST / JSON | 物理列 jsonb | 仅在列上有查询热点时才加 GIN |
| 纯元数据 | 物理列 jsonb | 不加索引 |
| 审计快照 | 物理列 jsonb | 不加索引 |
| 大型 JSON 但只有少数键可检索 | 提取热点键为普通列 | 普通 B-tree |

### 内存与批量化

动态记录的 `attach_record_data` 已按 `type_id` 分组批量读取，避免逐条 N+1 查询。新增批量 JSONB 读取接口时应沿用同一模式。

### 本轮七项冗余索引清理的结论

本轮工作属于 `806e9cd` 性能专题的一部分，集中清理了多个表中被复合索引最左前缀覆盖、或未实际命中的单列 FK 索引。其共同结论是：

- 这些索引没有带来实际 `SELECT` 扫描收益，却每次都参与 INSERT/UPDATE/DELETE 的写放大；
- 删除后可以减少索引页写入、`VACUUM` 遍历代价与 WAL 压力，尤其对 append-only 的高吞吐表（如 `NetworkLog`、`FieldLog`）更为明显；
- 保留的复合索引已经能服务对应的 FK 等值查询，因此不存在读取退化。

| 表 | 被删除的单列索引 | 覆盖它的复合索引或唯一约束 |
|---|---|---|
| `companies` | —（本轮实际补充的是 `idx_companies_region`） | 新增索引支撑按区域筛选公司 |
| `fieldlogs.fieldlog` | `fieldlogs_f_contrac_db3052_idx` | 模型 `Meta.indexes` 已声明 `(company, field_key, occurred_at)` |
| `fieldlogs.company_id` | `fieldlogs_fieldlog_company_id_53d19a05` | 同上 |
| `fiscal.fieldvalue` | `company_id_53be650d`、`region_id_576fc5cc` | `(company, field_key)`、`(region, field_key)` 及 `unfrozen_at` |
| `industries.companyfieldvalue` | `company_id_a67a896e` | `(company_id, field_key)` 与 `uniq_company_field_year` |
| `ledger.ledgerentry` | `contractfreeze.company_id_893cb2c2` | `(company, field_key, unfrozen_at)` |
| `stock.stkposition` | `stock_candles_stock_id_c1dd630e`、`stock_orders_stock_id_aa2d98c9`、`stock_holdings_funds_account_id_20840180` | `uniq_stock_candle_stock_round`、`idx_stock_orders_srs(stock_id, round, status)`、`uniq_stock_holding_account_stock` |
| `stocks.stockaccount` | 同上 `stock_holdings.funds_account_id` | `uniq_stock_holding_account_stock(funds_account_id, stock_id)` |
| `global_.logs.networklog` | `trace_id ... _like`、`user_id_66f8a848`、`device_id_da408db4` | 按 `occurred_at` 分区 + `(user_id, occurred_at)` / `(device_id, occurred_at)` / `(competition_id, occurred_at)` |

本轮还做了两项「增量索引补齐」：

1. `basedata.map_nodes.region` 上新增 `idx_map_nodes_region`，支撑区域总览按 location 匹配节点名的场景；
2. `global_.logs.networklog.path` 上新增 `logs_networ_path_trgm_idx`（gin，`upper(path::text) gin_trgm_ops`），由 `path__icontains` 触发，避免前导 `% LIKE` 回退到分区全扫描。

整体而言，清理减少了单表写放大与 `VACUUM` 压力，补齐了区域总览与 path 模糊搜索两类热点查询所需的索引。

**章节来源**
- [0005_drop_redundant_networklog_indexes.py:1-35](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0005_drop_redundant_networklog_indexes.py#L1-L35)
- [0006_networklog_path_trgm_idx.py:1-30](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0006_networklog_path_trgm_idx.py#L1-L30)
- [0015_drop_redundant_fieldeffect_contract_idx.py:1-24](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0015_drop_redundant_fieldeffect_contract_idx.py#L1-L24)
- [0006_remove_fieldlog_fieldlogs_f_contrac_db3052_idx.py:1-17](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/migrations/0006_remove_fieldlog_fieldlogs_f_contrac_db3052_idx.py#L1-L17)
- [0007_drop_redundant_company_idx.py:1-20](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/migrations/0007_drop_redundant_company_idx.py#L1-L20)
- [0003_drop_redundant_fk_indexes.py:1-25](file://BusinessCompetitionManagerWeb/apps/competition/fiscal/migrations/0003_drop_redundant_fk_indexes.py#L1-L25)
- [0008_drop_redundant_company_idx.py:1-23](file://BusinessCompetitionManagerWeb/apps/competition/industries/migrations/0008_drop_redundant_company_idx.py#L1-L23)
- [0003_drop_redundant_company_idx.py:1-20](file://BusinessCompetitionManagerWeb/apps/competition/ledger/migrations/0003_drop_redundant_company_idx.py#L1-L20)
- [0005_drop_redundant_fk_indexes.py:1-31](file://BusinessCompetitionManagerWeb/apps/competition/stock/migrations/0005_drop_redundant_fk_indexes.py#L1-L31)
- [0015_mapnode_idx_map_nodes_region.py:1-17](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0015_mapnode_idx_map_nodes_region.py#L1-L17)

## 故障排查指南

### 慢查询定位步骤

1. **确定是哪个 JSONB 查询**：查看 `NetworkLog.query`、视图或业务服务的 ORM 栈，找到实际执行的 `Contract`、`FieldLog`、`DataModelRecord` 查询。
2. **确认 `occurred_at` 是否参与过滤**：对 `NetworkLog`，缺少时间范围会导致分区无法裁剪。
3. **检查 `EXPLAIN ANALYZE` 中的关键阶段**：
   - GIN Scan 是否出现；
   - Bitmap Heap Scan 是否因为候选过多而退化为全表；
   - Seq Scan 是否出现在预期应走分区的位置；
   - 排序是否落在 `logs_networ_occurred_idx` 上；
   - `path__icontains` 是否走了 `gin path_trgm_idx`，还是退化为 Seq Scan。
4. **检查 `idx_contract_parties_gin` 是否可用**：确认 `jsonb_path_ops` 能匹配所用操作符，避免使用无法被该操作符类表达的条件。
5. **检查动态字段是否走了物理列**：若某处仍在用 `dm_records.data` JSONB，确认是否应改用 `DataModelField` 对应的物理列。
6. **核对迁移**：新加的 JSONB 字段若无对应迁移，ORM 不会自动创建索引。
7. **核对冗余索引清理是否回滚**：若怀疑某些单列 FK 索引消失导致意外退化，可通过 `REVERSE_SQL` 恢复后对比执行计划。

### 常见问题与原因

| 现象 | 可能原因 | 处理方向 |
|---|---|---|
| `parties` 查询走 Seq Scan | 查询不是 containment 或路径比较；索引缺失；`jsonb_path_ops` 不适用该操作符 | 重写为 `@>` 或 `->>'key'` 形式；检查迁移是否执行 |
| 日志翻页变慢 | 缺少 `-occurred_at` 索引，或带 time range 却仍全表扫描 | 使用 `(user, occurred_at)`、`(device, occurred_at)`、`(competition_id, occurred_at)` 索引 |
| 动态字段查询不稳定 | 字段键不是合法标识符，被降级为 `field_<id>` | 检查 `DataModelField.key` 与 `column_name` |
| 新增字段后查询变慢 | 新增了未加索引的 JSONB 大字段并在 `WHERE` 中使用 | 抽取热点键为普通列，或按字段生命周期添加 GIN |
| 历史日志空间暴涨 | 未设置清理任务或未按月份分区 | 复用 `0003_partition_network_logs` 的设计并按月归档 |
| 审计日志误删 | 直接执行了 DELETE | `FieldLog` 与 `ContractFieldEffect` 会在 `delete()` 抛异常保护 |
| `path` 模糊搜索很慢 | 未创建 pg_trgm 表达式索引，或 PG 未启用 `pg_trgm` | 执行 `0006_networklog_path_trgm_idx`，确认 `upper(path::text)` 走 GIN |
| 某 FK 查询比预期慢 | 单列 FK 索引曾被删除 | 确认该查询是否可被保留的复合索引最左前缀服务，必要时通过 `REVERSE_SQL` 恢复 |

**章节来源**
- [contracts/models.py:34-90](file://BusinessCompetitionManagerWeb/apps/competition/contracts/models.py#L34-L90)
- [0004_contract_idx_contract_parties_gin.py:10-20](file://BusinessCompetitionManagerWeb/apps/competition/contracts/migrations/0004_contract_idx_contract_parties_gin.py#L10-L20)
- [logs/models.py:70-115](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L70-L115)
- [0003_partition_network_logs.py:60-160](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0003_partition_network_logs.py#L60-L160)
- [0005_drop_redundant_networklog_indexes.py:10-33](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0005_drop_redundant_networklog_indexes.py#L10-L33)
- [0006_networklog_path_trgm_idx.py:14-28](file://BusinessCompetitionManagerWeb/apps/global_/logs/migrations/0006_networklog_path_trgm_idx.py#L14-L28)
- [fieldlogs/models.py:40-76](file://BusinessCompetitionManagerWeb/apps/competition/fieldlogs/models.py#L40-L76)

## 结论

本项目对 JSONB 的使用总体遵循三条经验：

1. **真正需要全文式、containment、键存在性查询的 JSONB 才建 GIN**。当前最典型的是 `contracts.parties`，其 GIN 索引通过迁移统一维护。
2. **可契约化的动态字段优先落到物理列**。`DataModelRecord.data` 已从 JSONB 迁移为按类型分表、按字段分列的存储方式，只有 `LIST` / `JSON` 类型保留 jsonb 物理列。
3. **高频日志以大 JSONB + 分区 + 普通侧边索引为主**。`NetworkLog` 用 `occurred_at` 分区裁剪数据域，再用 `user_id`、`device_id`、`competition_id`、`trace_id` 复合索引支撑常见查询；`path` 的模糊搜索通过 pg_trgm GIN 表达式索引补充。

本轮索引清理进一步收敛了结论：**没有被查询实际命中的单列 FK 索引应当删除**，由最左前缀已存在的复合索引负责 FK 等值查询。这样既能减少单表写放大与 `VACUUM` 压力，也不会引入额外的 SELECT 扫描开销。相应地，新增索引时应遵循「先补齐缺失的能力，再评估是否真的需要 GIN」的顺序——本轮即为 `idx_map_nodes_region` 补齐区域匹配能力、`logs_networ_path_trgm_idx` 补齐 `path__icontains` 能力。

新增 JSONB 字段时，建议按「先描述查询语义，再决定列类型，最后加索引」的顺序推进，避免为无法命中索引的运行时动态键创建维护昂贵的 GIN。

[本节为总结性内容，不直接分析具体源码行]

## 附录

### Django ORM 与 SQL 对照建议

| 场景 | 推荐 SQL 概念 | ORM 建议 |
|---|---|---|
| 按公司筛选参与合同 | `parties @> '[{"companyId": N}]'` | 使用 Django JSONField 的 containment 查询，不要把整个 `parties` 拖回 Python |
| 按参与方键取值 | `parties->>'role' = 'buyer'` | ORM 中使用 JSONPath 风格查询，避免手写字符串 JSON |
| 按时间倒序翻网络日志 | `ORDER BY occurred_at DESC` | 依赖 `logs_networ_occurred_idx`，始终带上分页 |
| 按用户查当天日志 | `WHERE user_id = ? AND occurred_at >= ?` | 走 `(user_id, occurred_at)` 索引 |
| 按设备查设备范围日志 | `WHERE device_id = ? AND occurred_at BETWEEN ? AND ?` | 走 `(device_id, occurred_at)` 索引 |
| 按比赛查广播事件 | `WHERE competition_id = ? ORDER BY seq` | 走 `(competition_id, seq)` 索引 |
| 按公司查字段变更 | `WHERE company_id = ? AND field_key = ?` | 走 `(company, field_key, occurred_at)` 索引 |
| 按 path 模糊搜索日志 | `WHERE UPPER(path::text) LIKE UPPER('%x%')` | ORM 使用 `path__icontains`，由 `logs_networ_path_trgm_idx` 走 GIN |
| 按 region 筛选公司 | `WHERE region_id = ?` | 走 `idx_companies_region` |
| 按 region 筛选地图节点 | `WHERE region_id = ?` | 走 `idx_map_nodes_region` |

### 新增 JSONB 字段索引补齐清单

1. 判断查询是否必须是 JSONB：若能改为物理列，优先改列。
2. 若确为 JSONB，判断操作符：`@>`、`?`、`->'key'`、`->>'key'`。
3. 判断操作符类：简单路径与 containment 可用 `jsonb_path_ops`。
4. 判断更新频率：写入高频时用 GIN 成本很高，应考虑物化冗余列。
5. 编写 migration：像 `0004_contract_idx_contract_parties_gin` 一样，用 `GinIndex(fields=[...], name=..., opclasses=['jsonb_path_ops'])`。
6. 加入 `EXPLAIN ANALYZE` 用例，确认不走 Seq Scan。
7. 对于按运行期 Schema 推导的字段键，先确认 `DataModelField.column_name` 是否稳定。
8. 对于日志类字段，先确认是否能用 `occurred_at` 分区裁剪，再加索引。
9. 对 `LIST` / `JSON` 类型动态字段，只有在确有检索需求时才加 GIN。
10. 对审计日志，保留 append-only 语义，不允许就地覆盖。
11. 新增字段前先检查是否有复合索引已覆盖其左前缀；若无收益则删除单列冗余 FK 索引。
12. 对字符串模糊搜索，优先考虑 `pg_trgm` GIN 表达式索引，而不是对整个 JSONB 加 GIN。

本节内容为实践清单；具体迁移模板请参考仓库中已有的 `0004_contract_idx_contract_parties_gin.py`、`0003_partition_network_logs.py`、`0005_drop_redundant_networklog_indexes.py` 与 `0006_networklog_path_trgm_idx.py`。