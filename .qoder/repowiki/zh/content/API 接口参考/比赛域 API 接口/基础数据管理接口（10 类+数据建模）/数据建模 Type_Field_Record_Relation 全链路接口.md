# 数据建模 Type/Field/Record/Relation 全链路接口

<cite>
**本文档引用的文件**
- [dataschema_views.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py)
- [dynamic_compat.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py)
- [dataschema_seed.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_seed.py)
- [default_schema.json](file://BusinessCompetitionManagerWeb/apps/competition/basedata/default_schema.json)
- [models.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py)
- [urls.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py)
- [dataModelApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/dataModelApi.ts)
</cite>

## 目录
1. [文档目标与适用范围](#文档目标与适用范围)
2. [端点总览](#端点总览)
3. [鉴权门控与错误映射](#鉴权门控与错误映射)
4. [数据类型端点](#数据类型端点)
5. [字段端点](#字段端点)
6. [记录端点](#记录端点)
7. [关系端点](#关系端点)
8. [配置导入导出](#配置导入导出)
9. [初始种子与端到端流程](#初始种子与端到端流程)
10. [旧兼容层迁移说明](#旧兼容层迁移说明)
11. [版本、冲突与安全注意事项](#版本冲突与安全注意事项)

### 文档目标与适用范围

本 API 属于动态数据建模能力，用于在单个比赛数据库内定义“类型 → 字段 → 记录 → 关系”，并支持结构发布、导入导出以及 CSV/XLSX 批量导入。它只面向目录类业务数据，不直接修改公司、合同、财年等核心模型；写操作全部走 `can_manage_competition` 超级管理员判定，读取则允许同比赛成员参与。

后端实现位于 `dataschema_views.py`，数据模型定义在 `models.py`，前端契约由 `dataModelApi.ts` 的 TypeScript 类型描述。旧工具页和合同下拉仍然通过 `dynamic_compat.py` 的只读兼容层访问历史基础表名称；新增编辑器应逐步迁移到本 API。

路由统一挂载为 `competitions/<int:cid>/data-model/...`，其中 `cid` 决定当前比赛的独立数据库上下文。

**本节不涉及具体源行分析。**

### 端点总览

下表汇总动态数据建模相关端点及权限策略：

| 方法 | 路径 | 权限 | 主要用途 |
|---|---|---:|---|
| GET | `competitions/<cid>/data-model/types?activeOnly=...` | 本比赛成员 | 列出类型，可选仅返回启用类型 |
| POST | `competitions/<cid>/data-model/types` | 超级管理员 | 创建类型及其字段数组 |
| GET | `competitions/<cid>/data-model/types/<pk>` | 本比赛成员 | 获取类型详情、字段与关联关系 |
| PATCH | `competitions/<cid>/data-model/types/<pk>` | 超级管理员 | 更新类型元信息 |
| DELETE | `competitions/<cid>/data-model/types/<pk>` | 超级管理员 | 删除类型 |
| POST | `competitions/<cid>/data-model/types/<pk>/publish` | 超级管理员 | 将类型结构写入版本号并发布 |
| GET | `competitions/<cid>/data-model/types/<pk>/fields` | 本比赛成员 | 列出该类型的全部字段 |
| POST | `competitions/<cid>/data-model/types/<pk>/fields` | 超级管理员 | 为类型追加字段 |
| PATCH | `competitions/<cid>/data-model/fields/<pk>` | 超级管理员 | 修改已有字段 |
| DELETE | `competitions/<cid>/data-model/fields/<pk>` | 超级管理员 | 删除字段 |
| GET | `competitions/<cid>/data-model/records/<pk>` | 本比赛成员 | 获取单条记录及其链接摘要 |
| POST | `competitions/<cid>/data-model/types/<pk>/records` | 超级管理员 | 向指定类型创建记录 |
| PATCH | `competitions/<cid>/data-model/records/<pk>` | 超级管理员 | 更新记录属性与字段数据 |
| DELETE | `competitions/<cid>/data-model/records/<pk>` | 超级管理员 | 删除记录 |
| PATCH | `competitions/<cid>/data-model/records/<pk>/links` | 超级管理员 | 为记录创建链接；请求按 `relationTypeId` 选择关系 |
| GET | `competitions/<cid>/data-model/relations?typeKey=...` | 本比赛成员 | 列出所有或某类型参与的关系定义 |
| POST | `competitions/<cid>/data-model/relations` | 超级管理员 | 创建关系定义 |
| GET | `competitions/<cid>/data-model/relations/<pk>` | 本比赛成员 | 查看关系定义 |
| PATCH | `competitions/<cid>/data-model/relations/<pk>` | 超级管理员 | 更新关系定义 |
| DELETE | `competitions/<cid>/data-model/relations/<pk>` | 超级管理员 | 删除关系定义 |
| GET | `competitions/<cid>/data-model/relations/<pk>/links` | 本比赛成员 | 查看关系的全部链接 |
| POST | `competitions/<cid>/data-model/relations/<pk>/links` | 超级管理员 | 根据两端 ID 创建关系实例 |
| DELETE | `competitions/<cid>/data-model/links/<pk>` | 超级管理员 | 删除关系实例 |
| GET | `competitions/<cid>/data-model/config/export` | 超级管理员 | 导出类型、字段与关系定义 |
| POST | `competitions/<cid>/data-model/config/import` | 超级管理员 | 合并导入配置文件并处理冲突 |
| POST | `competitions/<cid>/data-model/types/<pk>/import` | 超级管理员 | 上传 CSV/XLSX 导入记录或自动补建字段 |

**本节引用**
- [urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)

### 鉴权门控与错误映射

控制器使用两个本地门控函数：

- `_member(request, cid)`：基于同比赛可读权限，允许查询类型、字段、记录、关系。
- `_manager(request, cid)`：基于比赛管理权限，允许增删改、发布、导入。

未通过检查时返回 403 错误对象；参数校验失败、未知资源或类型缺失会分别返回 400 与 404。`svc.DataSchemaError` 与 `svc.DataSchemaConflict` 在 `_conflict_or_bad` 中被统一映射为 400 或 409：

| 异常或情况 | HTTP 状态 | 响应体关键字段 |
|---|---:|---|
| `DataSchemaError` | 400 | `code`、`message`、`details` |
| `DataSchemaConflict` | 409 | `code`、`message`、`details` |
| 权限不足 | 403 | `code`、`message`、`details` |
| 资源不存在 | 404 | `code`、`message`、`details` |
| 分页或筛选参数异常 | 400 | `code`、`message`、`details` |
| 旧只读接口执行写入 | 410 | `code`、`message`、`details` |

请求体经过 `isinstance(request.data, dict)` 判断后再交给服务层；非字典负载会被转为空字典，避免下游验证产生难以定位的错误。

**本节引用**
- [dataschema_views.py:26-60](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L26-L60)
- [dataschema_views.py:100-120](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L100-L120)

### 数据类型端点

#### GET `competitions/<cid>/data-model/types`

返回列表形响应：

| 键 | 类型 | 含义 |
|---|---|---|
| `items` | 对象数组 | 每个对象包含 `id`、`key`、`name`、`description`、`icon`、`source`、`schemaVersion`、`publishedAt`、`isActive`、`fieldCount`、`recordCount`、时间戳 |
| `total` | 整数 | 当前过滤结果数量 |

查询参数 `activeOnly` 取值为 `1`、`true`、`yes`（忽略大小写）时，仅返回 `is_active` 为真的类型。默认按 `id` 排序。

#### POST `competitions/<cid>/data-model/types`

请求体支持以下字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---:|---:|---|
| `key` | 字符串 | 推荐 | 类型唯一键；重复会触发冲突 |
| `display_name` / `name` | 字符串 | 视服务实现而定 | 用户可见名称 |
| `is_active` | 布尔 | 否 | 控制是否纳入 `activeOnly` 过滤 |
| `fields` | 对象数组 | 否 | 一次性声明字段，等价后续逐字段添加 |

成功返回 201 与带字段信息的类型对象；类型创建成功后服务侧会同步其物理存储结构与记录身份索引。

#### GET `competitions/<cid>/data-model/types/<pk>`

除类型自身信息外，还会返回字段数组及“以该类型为来源或目标”的关系定义；关系列表中的类型名称来自全局 `type_name_map()`。

#### PATCH `competitions/<cid>/data-model/types/<pk>`

可更新类型的显示属性与启用状态；更新后再次序列化完整详情。

#### DELETE `competitions/<cid>/data-model/types/<pk>`

若类型仍有记录或外部依赖，服务层抛出 `DataSchemaConflict`，控制器将其转为 409；成功时返回 `{"ok": true}`。

#### POST `competitions/<cid>/data-model/types/<pk>/publish`

这是结构发布入口：

1. 校验类型存在且调用方是超级管理员。
2. 调用 `svc.publish_type(type_obj, user=request.user)` 保存 `DataModelSchemaVersion` 结构快照，并写入发布人信息。
3. 重新从数据库刷新 `schema_version` 与 `published_at`。
4. 返回发布结论与版本号。

返回体：

| 键 | 类型 | 含义 |
|---|---:|---|
| `ok` | 布尔 | 始终为真 |
| `schemaVersion` | 整数 | 发布后该类型的新结构版本 |
| `versionId` | 整数 | `DataModelSchemaVersion` 主键 |
| `publishedAt` | 字符串时间 | 最新发布时间 |

```mermaid
flowchart TD
    Start["POST /types/{pk}/publish"] --> CheckUser["检查超级管理员"]
    CheckUser --> UserOk{"权限通过？"}
    UserOk -->|否| Error403["返回 403"]
    UserOk -->|是| FindType["按主键查找类型"]
    FindType --> TypeOk{"类型存在？"}
    TypeOk -->|否| Error404["返回 404"]
    TypeOk -->|是| PublishSvc["调用 svc.publish_type(user)"]
    PublishSvc --> PublishErr{"抛出 DataSchemaError？"}
    PublishErr -->|是| ConflictOrBad["_conflict_or_bad 转为 400 或 409"]
    PublishErr -->|否| RefreshDB["刷新 schema_version 与 published_at"]
    RefreshDB --> ReturnVersion["返回 ok、schemaVersion、versionId、publishedAt"]
```

**图表数据来源**
- [dataschema_views.py:121-151](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L121-L151)

**本节引用**
- [dataschema_views.py:61-151](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L61-L151)
- [models.py:201-237](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L201-L237)
- [models.py:393-412](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L393-L412)
- [dataModelApi.ts:86-108](file://BusinessCompetitionManagerWebFrontend/src/api/dataModelApi.ts#L86-L108)

### 字段端点

#### GET `competitions/<cid>/data-model/types/<pk>/fields`

按类型主键查出字段集合，并按 `sort_order`、`id` 排序。响应为字段对象数组。

#### POST `competitions/<cid>/data-model/types/<pk>/fields`

请求体建议包含：

| 字段 | 类型 | 必填 | 说明 |
|---|---:|---:|---|
| `key` | 字符串 | 是 | 字段键，同类型内必须唯一 |
| `name` | 字符串 | 否 | 展示名 |
| `type` / `fieldType` | 字符串 | 否 | 如 `TEXT`、`NUMBER`、`INTEGER`、`BOOLEAN`、`DATE`、`DATETIME`、`ENUM`、`LIST`、`JSON` |
| `required` | 布尔 | 否 | 是否必填 |
| `is_active` | 布尔 | 否 | 是否为活动字段 |
| `default_value` | JSON | 否 | 默认值 |
| `unit` | 字符串 | 否 | 单位 |
| `options` | 字符串数组 | 否 | 枚举选项 |
| `description` | 字符串 | 否 | 字段说明 |
| `sortOrder` | 整数 | 否 | 字段顺序 |
| `unique` | 布尔 | 否 | 是否要求同类型内唯一 |

#### PATCH `competitions/<cid>/data-model/fields/<pk>`

对已有字段做局部更新；更新失败可能返回 400 或 409。

#### DELETE `competitions/<cid>/data-model/fields/<pk>`

删除字段。若字段仍被数据引用、影响物理列安全或服务端逻辑拒绝，则按异常类型映射为 400 或 409。

字段对象至少包含：

| 键 | 类型 | 含义 |
|---|---:|---|
| `id` | 整数 | 字段主键 |
| `typeId` | 整数 | 所属类型 |
| `key` | 字符串 | 字段键 |
| `columnName` | 字符串 | 物理存储列名 |
| `name` | 字符串 | 字段展示名 |
| `fieldType` | 字符串 | 字段类型 |
| `fieldTypeLabel` | 字符串 | 本地化标签 |
| `unit` | 字符串 | 单位 |
| `required` | 布尔 | 必填标志 |
| `unique` | 布尔 | 唯一标志 |
| `defaultValue` | JSON | 默认值 |
| `options` | 字符串数组 | 枚举选项 |
| `description` | 字符串 | 说明 |
| `sortOrder` | 整数 | 排序 |
| `isActive` | 布尔 | 是否参与活动序列化 |
| `createdAt` | 字符串时间 | 创建时间 |
| `updatedAt` | 字符串时间 | 更新时间 |

`is_active` 同时影响兼容层输出：只有活动字段才会进入旧接口的数据投影。

```mermaid
flowchart TD
    PostField["POST /types/{pk}/fields"] --> Manager{"超级管理员？"}
    Manager -->|否| Return403["返回 403"]
    Manager -->|是| LoadType["加载类型"]
    LoadType --> HasType{"类型存在？"}
    HasType -->|否| Return404["返回 404"]
    HasType -->|是| CreateField["调用服务创建字段"]
    CreateField --> FieldErr{"抛出异常？"}
    FieldErr -->|DataSchemaConflict| Return409["返回 409"]
    FieldErr -->|其他异常| Return400["返回 400"]
    FieldErr -->|正常| ReturnField["返回 201 与字段对象"]
```

**图表数据来源**
- [dataschema_views.py:152-200](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L152-L200)

**本节引用**
- [dataschema_views.py:152-232](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L152-L232)
- [models.py:225-266](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L225-L266)

### 记录端点

#### GET `competitions/<cid>/data-model/types/<pk>/records`

按类型主键查询记录，而非跨类型用主键查任何记录，从而避免越权。响应格式：

| 键 | 类型 | 含义 |
|---|---:|---|
| `items` | 记录数组 | 每条记录含 `id`、`typeId`、`typeKey`、`code`、`name`、`data`、版本号与时间戳 |
| `total` | 整数 | 总数 |
| `page` | 整数 | 当前页 |
| `pageSize` | 整数 | 每页数量 |

请求参数：

| 参数 | 说明 |
|---|---|
| `q` | 模糊搜索 `name` 或 `code` |
| `page` | 第几页，最小为 1 |
| `pageSize` | 每页条目数，受系统上限约束 |
| `filter.<fieldKey>=value` | 按该字段已定义列的值精确过滤；非法字段类型会被跳过 |

过滤阶段先将候选 ID 聚齐，再回表取记录；随后调用 `attach_record_data` 把每条记录的物理列回填进 `record.data`，并把 outgoing 链接汇总成 `links` 摘要数组。

#### POST `competitions/<cid>/data-model/types/<pk>/records`

创建记录。典型字段如下：

| 字段 | 类型 | 含义 |
|---|---:|---|
| `id` | 整数 | 服务端分配；传入通常被忽略 |
| `name` | 字符串 | 记录名称 |
| `code` | 字符串 | 同类型内可要求唯一 |
| `data` | 对象 | 字段键到值的映射 |
| `schemaVersion` | 整数 | 写入版本标记 |

返回 201 与序列化后的记录。

#### GET、PATCH、DELETE `competitions/<cid>/data-model/records/<pk>`

这三个端点按记录主键操作，但内部先通过 `select_related('type')` 加载，再交由 `DataServiceError` 所在的服务层完成类型隔离和有效性校验。GET 返回单条记录；PATCH 更新 `name`、`code`、`data`；DELETE 返回 `{"ok": true}`。

#### PATCH `competitions/<cid>/data-model/records/<pk>/links`

当前实现接受 `relationTypeId`、`fromRecordId`、`toRecordId`、`attrs`：

| 字段 | 类型 | 必填 | 说明 |
|---|---:|---:|---|
| `relationTypeId` | 整数 | 是 | 要创建哪种关系 |
| `fromRecordId` | 整数 | 否 | 来源记录；缺省使用 URL 中 `pk` |
| `toRecordId` | 整数 | 是 | 目标记录 |
| `attrs` | 对象 | 否 | 关系属性，如 `ratio` |

两端都必须存在；整型解析失败会返回 400。成功返回 201 和关系序列化结果。

需要特别注意：虽然 URL 形式是 `/records/{pk}/links`，本次实现实际以请求体中的 `relationTypeId` 选择关系类型，再用 `fromRecordId` 与 `toRecordId` 定位对象。前端不应假设“同一类型的两条记录自动形成一对关系”，必须显式提供关系类型。

```mermaid
sequenceDiagram
    participant FE as "前端"
    participant Views as "记录与链接视图"
    participant Service as "数据模型服务"
    participant Store as "物理存储与缓存"
    FE->>Views: "GET /types/{pk}/records"
    Views->>Service: "按 type_id 过滤"
    Views->>Store: "按 filter 条件过滤候选主键"
    Store-->>Views: "符合条件的记录主键"
    Views->>Store: "attach_record_data(rows)"
    Store-->>Views: "将字段列填充至 record.data"
    Views->>Service: "outgoing_links_for_records(rows)"
    Service-->>Views: "按记录汇总链接摘要"
    Views-->>FE: "{ items, total, page, pageSize }"
```

**图表数据来源**
- [dataschema_views.py:233-296](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L233-L296)

**本节引用**
- [dataschema_views.py:233-352](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L233-L352)
- [models.py:267-297](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L267-L297)
- [dataModelApi.ts:110-150](file://BusinessCompetitionManagerWebFrontend/src/api/dataModelApi.ts#L110-L150)

### 关系端点

关系分为两层面：关系定义与关系实例。

#### 关系定义端点

- `GET /data-model/relations`：支持 `typeKey` 参数，返回以该类型作为来源或目标的 RelationType。
- `POST /data-model/relations`：创建关系定义。
- `GET/PATCH/DELETE /data-model/relations/<pk>`：查询、更新或删除定义。

定义字段建议包含：

| 字段 | 类型 | 说明 |
|---|---:|---|
| `key` | 字符串 | 关系唯一键 |
| `name` | 字符串 | 展示名 |
| `fromTypeKey` | 字符串 | 来源类型键 |
| `toTypeKey` | 字符串 | 目标类型键 |
| `cardinality` | 字符串 | 一对一、一对多、多对一、多对多 |
| `attrsSchema` | 字段规格数组 | 关系实例的属性定义 |
| `description` | 字符串 | 说明 |
| `isActive` | 布尔 | 是否启用 |

#### 关系实例端点

- `GET /data-model/relations/<pk>/links`：列出某关系定义下的全部链接。
- `POST /data-model/relations/<pk>/links`：根据 `fromRecordId`、`toRecordId` 创建链接，可选 `attrs`。
- `DELETE /data-model/links/<pk>`：按关系实例主键删除链接。

关系序列化对象至少包含：

| 键 | 类型 | 含义 |
|---|---:|---|
| `id` | 整数 | 关系实例主键 |
| `relationTypeId` | 整数 | 所属关系定义 |
| `relationKey` | 字符串 | 关系键 |
| `relationName` | 字符串 | 关系名 |
| `fromTypeKey` | 字符串 | 来源类型 |
| `toTypeKey` | 字符串 | 目标类型 |
| `cardinality` | 字符串 | 基数 |
| `fromRecord` | 对象 | 来源记录摘要 |
| `toRecord` | 对象 | 目标记录摘要 |
| `attrs` | 对象 | 关系属性 |
| `relationType` | 对象 | 完整关系定义 |
| `createdAt` | 字符串时间 | 创建时间 |

```mermaid
erDiagram
  DATA_MODEL_TYPE {
    int id PK
    string key UK
    string name
    string table_name
    boolean is_active
    int schema_version
    timestamp published_at
  }
  DATA_MODEL_FIELD {
    int id PK
    int type_id FK
    string key
    string column_name
    string field_type
    json default_value
    json options
    boolean is_active
  }
  DATA_MODEL_RECORD {
    int id PK
    int type_id FK
    string code UK
    string name
    int schema_version
    bigint created_by
  }
  DATA_MODEL_OBJECT {
    int id PK
    string kind
    bigint ref_id
  }
  DATA_MODEL_RELATION_TYPE {
    int id PK
    string key UK
    string from_type_key
    string to_type_key
    string cardinality
    json attrs_schema
  }
  DATA_MODEL_RELATION {
    int id PK
    int relation_type_id FK
    int from_object_id FK
    int to_object_id FK
    json attrs
  }
  DATA_MODEL_SCHEMA_VERSION {
    int id PK
    int type_id FK
    int version UK
    json schema
    bigint published_by
  }
  DATA_MODEL_TYPE ||--o{ DATA_MODEL_FIELD : "拥有字段"
  DATA_MODEL_TYPE ||--o{ DATA_MODEL_RECORD : "拥有记录"
  DATA_MODEL_TYPE ||--o{ DATA_MODEL_SCHEMA_VERSION : "发布版本快照"
  DATA_MODEL_RELATION_TYPE ||--o{ DATA_MODEL_RELATION : "定义关系实例"
  DATA_MODEL_OBJECT ||--o{ DATA_MODEL_RELATION : "作为来源或目标"
  DATA_MODEL_RECORD ||--|| DATA_MODEL_OBJECT : "记录身份引用"
```

**图表数据来源**
- [models.py:267-412](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L267-L412)

**本节引用**
- [dataschema_views.py:353-490](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L353-L490)
- [models.py:320-391](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L320-L391)
- [dataModelApi.ts:46-150](file://BusinessCompetitionManagerWebFrontend/src/api/dataModelApi.ts#L46-L150)

### 配置导入导出

#### GET `competitions/<cid>/data-model/config/export`

超级管理员可导出类型、字段与关系定义。返回值不含具体记录数据，便于备份、共享或部署到新比赛。

#### POST `competitions/<cid>/data-model/config/import`

支持两种输入：

| 方式 | 规则 |
|---|---|
| 上传文件 | `file` 字段必须是 `.json`，文件大小受 `UPLOAD_MAX_BYTES` 限制 |
| JSON 请求体 | `Content-Type` 中包含 `application/json` |

无效 JSON、编码错误或文件过大都会直接返回 400。成功时返回导入报告，包括新建/重复类型的统计以及警告。

#### POST `competitions/<cid>/data-model/types/<pk>/import`

批量导入某类型的记录。可选传递 `createFields=true/false`：

| 表单/查询键 | 生效值 | 行为 |
|---|---|---|
| `createFields` | `1`、`true`、`yes`、`on` | 发现新列时自动创建字段 |
| `file` | `.csv` 或 `.xlsx` | 数据源 |

成功返回导入报告，包含总行数、导入数、跳过数、自动创建字段、已知/未知列与错误明细。

**本节引用**
- [dataschema_views.py:491-540](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L491-L540)

### 初始种子与端到端流程

#### 初始种子加载路径

`dataschema_seed.py` 从同文件的 `default_schema.json` 加载种子：

```python
SCHEMA_FILE = Path(__file__).with_name('default_schema.json')
```

因此种子文件必须位于 `apps/competition/basedata/default_schema.json`，且模块路径不变。

`seed_default_schema(user=None, publish=True)` 的行为：

1. 按 `key` 幂等创建 `DataModelType`；已有类型不覆盖，仅加入现有计数。
2. 按 `(type, key)` 唯一约束添加字段；已存在字段跳过。
3. 调用 `storage.ensure_type_storage(type_obj)`，为该类型补齐物理列。
4. 按 `fromTypeKey`、`toTypeKey` 插入关系定义；缺少类型时记入 `warnings`。
5. 如果 `publish` 为真，对新增或变更的类型逐个调用 `publish_type(type_obj, user=user)`。
6. 整个落库过程包裹在 `transaction.atomic(using=get_competition_alias())` 中，保证在同一比赛连接上原子提交。

`default_schema.json` 当前以 `LEGACY` 来源预置了标准基础类型，如燃料、仓库、载具、原料等；这些类型的字段通过 `fieldType`、`defaultValue`、`required`、`options`、`sortOrder` 描述，而不是硬编码 Django 模型列。

#### 记录如何回填 data JSONB

`DataModelRecord.data` 不再直接读写 JSONB 列，而是通过惰性调用 `attach_record_data([self])`，由 `dataschema_storage` 把对应类型的物理列读取进 `record._dm_data_cache`。`refresh_from_db` 会在刷新后清空该缓存，确保下次访问读到最新版本。

#### 典型端到端 curl 序列

以下序列假设已通过会话认证并取得 `cid`、`token`。实际项目应按前端 SDK 的方式构造请求头。

1. **创建类型**

```bash
curl -X POST "$BASE_URL/competitions/$CID/data-model/types" \
  -H 'Authorization: Bearer $TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{
    "key": "example_item",
    "name": "示例物品",
    "is_active": true,
    "fields": [
      {"key": "sku", "name": "货号", "fieldType": "TEXT", "required": true},
      {"key": "price", "name": "单价", "fieldType": "NUMBER", "required": false, "default_value": 0}
    ]
  }'
```

2. **查看类型详情**

```bash
curl "$BASE_URL/competitions/$CID/data-model/types/1" \
  -H 'Authorization: Bearer $TOKEN'
```

3. **继续追加字段**

```bash
curl -X POST "$BASE_URL/competitions/$CID/data-model/types/1/fields" \
  -H 'Authorization: Bearer $TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{"key":"stock","name":"库存","fieldType":"INTEGER","default_value":0}'
```

4. **创建记录**

```bash
curl -X POST "$BASE_URL/competitions/$CID/data-model/types/1/records" \
  -H 'Authorization: Bearer $TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{"code":"SKU-A","name":"物品A","data":{"sku":"SKU-A","price":12}}'
```

5. **创建另一条记录**

```bash
curl -X POST "$BASE_URL/competitions/$CID/data-model/types/1/records" \
  -H 'Authorization: Bearer $TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{"code":"SKU-B","name":"物品B","data":{"sku":"SKU-B","price":20}}'
```

6. **创建关系定义**

```bash
curl -X POST "$BASE_URL/competitions/$CID/data-model/relations" \
  -H 'Authorization: Bearer $TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{
    "key":"has_stock",
    "name":"库存绑定",
    "fromTypeKey":"example_item",
    "toTypeKey":"example_item",
    "cardinality":"many_to_many",
    "attrsSchema":[{"key":"ratio","name":"比例","fieldType":"NUMBER"}]
  }'
```

7. **建立关系实例**

```bash
curl -X POST "$BASE_URL/competitions/$CID/data-model/records/1/links" \
  -H 'Authorization: Bearer $TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{
    "relationTypeId":1,
    "fromRecordId":1,
    "toRecordId":2,
    "attrs":{"ratio":2}
  }'
```

8. **按类型分页查询记录**

```bash
curl "$BASE_URL/competitions/$CID/data-model/types/1/records?page=1&pageSize=20&q=SKU-A" \
  -H 'Authorization: Bearer $TOKEN'
```

9. **发布结构版本**

```bash
curl -X POST "$BASE_URL/competitions/$CID/data-model/types/1/publish" \
  -H 'Authorization: Bearer $TOKEN'
```

返回的 `schemaVersion` 与 `versionId` 可用来追踪结构快照。

10. **导出并导入配置**

```bash
curl -o config.json "$BASE_URL/competitions/$CID/data-model/config/export" \
  -H 'Authorization: Bearer $TOKEN'

curl -X POST "$BASE_URL/competitions/$CID/data-model/config/import" \
  -F 'file=@config.json' \
  -H 'Authorization: Bearer $TOKEN'
```

**本节引用**
- [dataschema_seed.py:1-106](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_seed.py#L1-L106)
- [default_schema.json:1-25](file://BusinessCompetitionManagerWeb/apps/competition/basedata/default_schema.json#L1-L25)
- [models.py:267-297](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L267-L297)

### 旧兼容层迁移说明

`dynamic_compat.py` 是只读兼容层。它对 `COMPAT_TABLES` 中的固定表名暴露只读接口，并通过当前活动的动态类型数据重新组装响应。它的主要职责是：

| 旧行为 | 新建议 |
|---|---|
| 读取 `fuels`、`warehouses`、`vehicles`、`materials`、`products`、`parts` 等 | 继续使用 `competitions/<cid>/basedata/<table>` |
| 下拉结果嵌套 `products.parts`、`products.techRequirements` 等关系 | 由 `NESTED_RELATIONS` 映射到动态关系 |
| `vehicles.fuel` 映射为旧前端需要的 `fuelId` | 兼容层在 `serialize_record` 中补齐 |
| `patch` 或 `delete` 旧表 | 返回 410，并要求调用方改用动态数据建模接口 |
| 旧列表 `post` | 返回 410 |

兼容性关键实现：

1. `COMPAT_TABLES` 白名单防止任意表名被访问。
2. `_objects_for(records)` 从 `DataModelObject` 拉出真实对象，从而兼容将来扩展为非记录对象。
3. `serialize_record` 只对 `is_active` 为真的字段输出数据，并通过 `_relation_items` 懒缓存链接结果。
4. 旧列表分页使用 `updated_at` 倒序加 `id` 回退；`page`、`pageSize` 会落入 BASEDATA 系统配置。
5. 记录 `code` 和 `name` 支持 `q` 模糊搜索。

这意味着：**合同工作台、工具箱、区域需求下拉等存量 UI 无需重写即可继续工作；新的数据建模编辑器、批量导入、关系编辑、版本发布等操作应使用 `/data-model/*` 系列端点。**

```mermaid
flowchart LR
  OldTool["工具箱或合同下拉"] --> Compat["DynamicCompatListView"]
  Compat --> CheckTable{"是否在 COMPAT_TABLES？"}
  CheckTable -->|否| NotFound["返回 404"]
  CheckTable -->|是| LoadType["按 key 加载动态类型"]
  LoadType --> BuildResponse["活动字段 + relations 组装响应"]
  BuildResponse --> AttachData["storage.attach_record_data"]
  AttachData --> Reply["返回分页结果"]
  OldTool -- "POST/PATCH/DELETE" --> CompatWrite["返回 410"]
```

**图表数据来源**
- [dynamic_compat.py:1-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L1-L192)

**本节引用**
- [dynamic_compat.py:1-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L1-L192)
- [dataschema_views.py:1-20](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L1-L20)

### 版本、冲突与安全注意事项

| 事项 | 行为 |
|---|---|
| 发布版本 | `publish` 返回 `schemaVersion`、`versionId`、`publishedAt`；底层持久化于 `DataModelSchemaVersion` |
| 冲突语义 | 唯一键冲突、字段冲突、删除依赖等返回 `DataSchemaConflict`，由控制器转为 409 |
| 普通验证失败 | 转 400 |
| 跨类型越权 | 记录查询按 `type=type_obj` 过滤；记录详情按主键查时会先选 `type` 并在服务层进一步校验 |
| 类型过滤 | `activeOnly` 只在类型列表上生效 |
| 字段过滤 | `filter.<fieldKey>` 仅匹配该类型下已定义字段；类型或数值转换异常会被静默跳过 |
| 最大页大小 | 记录与兼容列表均受系统 `BASEDATA_PAGE_SIZE` 与上限限制 |
| 文件上传 | 配置导入限 `application/json` 或 `.json` 文件；数据导入仅限 `.csv`/`.xlsx` |
| 事务保护 | 初始种子写入按比赛别名开启事务，防止半套类型残留 |
| `DataModelRecord.data` | 不再存 JSONB；每次访问会从物理表回填 |
| 关系两端 | 关系实例通过 `DataModelObject` 解耦；未来可接入地图节点等内置对象 |

迁移优先级建议：

1. 读取历史数据保持不变，由 `dynamic_compat.py` 负责旧字段命名和嵌套关系。
2. 新增类型、字段、记录、关系一律使用 `/data-model/*`。
3. 对结构的变更通过 PATCH，最后调用 `publish` 生成 `versionId`。
4. 通过 `/config/export` 与 `/config/import` 在环境间同步结构。
5. 记录级导入使用 `/types/{pk}/import`，并根据 `createFields` 控制是否自动补字段。
6. 删除类型、字段、关系前需确认无记录或无外部依赖，否则收到 409 再调整依赖。

**本节引用**
- [dataschema_views.py:61-540](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_views.py#L61-L540)
- [models.py:267-412](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L267-L412)
- [dynamic_compat.py:1-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L1-L192)
- [dataModelApi.ts:1-344](file://BusinessCompetitionManagerWebFrontend/src/api/dataModelApi.ts#L1-L344)