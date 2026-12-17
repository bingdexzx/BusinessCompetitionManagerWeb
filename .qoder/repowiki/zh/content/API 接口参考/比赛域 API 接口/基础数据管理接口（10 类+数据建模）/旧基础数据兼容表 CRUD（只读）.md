# 旧基础数据兼容表 CRUD（只读）

<cite>
**本文档引用的文件**
- [dynamic_compat.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py)
- [urls.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py)
- [views.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py)
- [models.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py)
- [dataschema_storage.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py)
- [authority.py](file://BusinessCompetitionManagerWeb/apps/common/authority.py)
- [base.py](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py)
</cite>

## 目录

1. [引言](#引言)
2. [项目结构映射](#项目结构映射)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [接口规格](#接口规格)
6. [请求与响应 Schema](#请求与响应-schema)
7. [权限与安全](#权限与安全)
8. [序列化和关联组装](#序列化和关联组装)
9. [性能优化点](#性能优化点)
10. [使用示例](#使用示例)
11. [排错指南](#排错指南)
12. [扩展与维护](#扩展与维护)
13. [结论](#结论)

## 引言

`businesscompeitormanagerweb` 的“基础数据”不再依赖硬编码的数据库表，而是通过 `DataModelType` / `DataModelRecord` / `DataModelObject` / `DataModelRelation` 等动态类型、字段、记录、对象和关系来维护。

不过，历史遗留的前端工具页、合同工作台输入下拉、区域需求产品下拉仍通过 `/basedata/{table}` 这类路径消费基础数据。为避免破坏既有调用方，`dynamic_compat.py` 提供了一层**只读兼容层**：它用运行时定义的动态数据类型重新组装旧接口形状，并把所有写操作统一拒绝到 410，引导客户端转向真正的动态数据接口。

这个模块的关键特征是：

- 支持的“旧固定表名”由常量 `COMPAT_TABLES` 集中声明，不再写死在路由注册逻辑里。
- 这些字符串现在是“目录键”，必须能在 `dm_types` 中找到对应 `DataModelType`。
- GET 列表和详情统一走 `serialize_record`。
- 响应中的业务字段来自 `DataModelRecord.data`，按 `type_obj.fields` 逐个取出并转为 camelCase。
- 除 `createdAt` / `updatedAt` 之外，还会额外组装 `relations` 嵌套对象，以及 `vehicles` 的 `fuelId` 兼容字段。

本模块不修改任何业务数据；真正的写入入口是 `data-model` 相关接口。

## 项目结构映射

下图展示与本实现直接相关的代码组织方式。

```mermaid
graph TB
    Urls["路由装配<br/>urls.py"] --> CompatList["DynamicCompatListView<br/>动态兼容列表视图"]
    Urls --> CompatDetail["DynamicCompatDetailView<br/>动态兼容详情视图"]
    Urls --> Views["静态地图表视图<br/>views.py"]
    ViewViews["数据模型视图<br/>dataschema_views.py"] --> DataModelApi["dataModelApi.ts"]
    CompatList --> Authority["can_read_competition<br/>authority.py"]
    CompatDetail --> Authority
    CompatList --> TypeQuery["_type(table)<br/>DataModelType 查询"]
    CompatList --> Records["DataModelRecord<br/>记录查询"]
    Records --> Storage["attach_record_data<br/>dataschema_storage.py"]
    CompatList --> Serialize["serialize_record<br/>按 type_obj.fields 展开 data"]
    Serialize --> ApiName["api_name<br/>下划线转驼峰"]
    Serialize --> RelationItems["_relation_items<br/>NESTED_RELATIONS 展开"]
    SerializerObjects["_objects_for<br/>批量读取 DataModelObject"]
    RelationItems --> SerializerObjects
```

**图示来源**
- [urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)
- [dynamic_compat.py:1-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L1-L192)
- [dataschema_storage.py:320-380](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L320-L380)
- [authority.py:71-87](file://BusinessCompetitionManagerWeb/apps/common/authority.py#L71-L87)

路由装配阶段会循环 `compat.COMPAT_TABLES`，把每个旧表名分别注册为「列表」和「详情」两个 URL。已知的旧表仍然保留通用 `<str:table>` 路由，但只有 `map_node_types`、`path_types`、`map_nodes`、`map_edges` 被 `TABLES` 支持；其余旧表名将落在静态 `BasedataTableView` / `BasedataRowView` 中，而 `dynamic_compat` 模式优先用于兼容 GET。

**章节来源**
- [urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)
- [views.py:1-100](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L1-L100)
- [dynamic_compat.py:20-38](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L20-L38)

## 核心组件

| 名称 | 类型 | 职责 |
|---|---|---|
| `COMPAT_TABLES` | 元组 | 声明兼容的旧基础数据表目录键 |
| `COMPAT_SET` | 集合 | 以 O(1) 判断请求表是否受兼容层支持 |
| `NESTED_RELATIONS` | 字典 | 描述哪些类型的响应需要内嵌关联项 |
| `api_name` | 函数 | 把数据库字段键从下划线形式转为 camelCase |
| `_error` | 函数 | 构造 `{code, message, details}` 错误体 |
| `_type` | 函数 | 通过表名 key 查 `DataModelType` |
| `_objects_for` | 函数 | 批量读取目标行的 `DataModelObject` |
| `_relation_items` | 函数 | 从关系表和名称表拼接嵌套项 |
| `serialize_record` | 函数 | 把一条 `DataModelRecord` 序列化为旧接口行 |
| `DynamicCompatListView` | 视图类 | 处理列表 GET、POST，完成分页、搜索、排序、序列化 |
| `DynamicCompatDetailView` | 视图类 | 处理详情 GET、PATCH、DELETE |

`COMPAT_TABLES` 当前包含九个键：燃料、仓库、车辆、原料、产品、零件、基础设施、技术节点、产线。它们是兼容层对外可见的“表名”，同时也是 `DataModelType.key` 的取值。

**章节来源**
- [dynamic_compat.py:20-38](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L20-L38)
- [dynamic_compat.py:40-60](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L40-L60)
- [dynamic_compat.py:117-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L117-L192)

## 架构总览

```mermaid
sequenceDiagram
    participant Client as "调用方"
    participant Router as "URL 路由器"
    participant ListView as "DynamicCompatListView"
    participant DetailView as "DynamicCompatDetailView"
    participant Auth as "is_authenticated + can_read_competition"
    participant TypeDb as "DataModelType"
    participant RecordDb as "DataModelRecord"
    participant Storage as "attach_record_data"
    participant ObjDb as "DataModelObject"
    participant RelDb as "DataModelRelation"

    Client->>Router: "GET competitions/{cid}/basedata/{table}"
    Router->>ListView: "解析 table 参数"
    ListView->>Auth: "校验用户与比赛"
    Auth-->>ListView: "授权结果"
    ListView->>TypeDb: "_type(table)"
    TypeDb-->>ListView: "DataModelType 或未找到"
    ListView->>RecordDb: "过滤并分页"
    RecordDb-->>ListView: "原始行"
    ListView->>Storage: "attach_record_data(rows)"
    Storage->>RecordDb: "缓存 record._dm_data_cache"
    ListView->>ObjDb: "_objects_for(rows)"
    ListView->>ListView: "serialize_record 逐条展开"
    ListView->>RelDb: "_relation_items 读 NESTED_RELATIONS"
    RelDb-->>ListView: "嵌套 items"
    ListView-->>Client: "{items, total, page, pageSize}"

    Client->>Router: "POST /basedata/{table} 或 PATCH /.../{pk}"
    Router->>ListView: "进入方法"
    ListView->>ListView: "_error(..., 410)"
    ListView-->>Client: "{code: 410, message, details}"
```

**图示来源**
- [dynamic_compat.py:117-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L117-L192)
- [urls.py:10-22](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L10-L22)
- [dataschema_storage.py:320-380](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L320-L380)

## 接口规格

### 通用前缀

| 说明 | 值 |
|---|---|
| 基路径 | `competitions/{cid}/basedata` |
| 认证方式 | JWT / Session，要求已登录 |
| 权限范围 | 已认证用户且属于指定比赛成员 |
| 错误体 | `{code, message, details}` |
| 返回码 | 200 成功、400 入参或行为非法、403 非比赛成员、404 未知表或未初始化/未找到记录、410 禁止写入 |

### 兼容性矩阵

| 路径 | 方法 | 语义 |
|---|---|---|
| `competitions/{cid}/basedata/{table}` | GET | 列表、搜索、分页 |
| `competitions/{cid}/basedata/{table}/{pk}` | GET | 单条详情 |
| `competitions/{cid}/basedata/{table}` | POST | 统一 410 拒绝，引导使用动态数据接口 |
| `competitions/{cid}/basedata/{table}/{pk}` | PATCH | 统一 410 拒绝 |
| `competitions/{cid}/basedata/{table}/{pk}` | DELETE | 统一 410 拒绝 |

### 列表查询参数

| 参数 | 位置 | 类型 | 默认值 | 规则 |
|---|---|---|---|---|
| `q` | 查询串 | 字符串 | 空串 | 对 `name` 和 `code` 做大小写无关模糊匹配 |
| `page` | 查询串 | 正整数 | `1` | 小于 1 时取 1；类型转换失败返回 400 |
| `pageSize` | 查询串 | 正整数 | `settings.BASEDATA_PAGE_SIZE` | 下限 1，上限 `BASEDATA_PAGE_SIZE_MAX`；类型转换失败返回 400 |

`BASEDATA_PAGE_SIZE` 和 `BASEDATA_PAGE_SIZE_MAX` 分别来自环境配置，默认通常是 200 和 500。若传入非数字，整型转换异常会被捕获，返回统一的无效分页参数错误。

### 排序

列表按照 `-updated_at` 优先、`-id` 次优排序。这样最近更新的项靠前，相同更新时间时使用主键倒序保持稳定顺序。

### 响应结构

| 字段 | 含义 |
|---|---|
| `items` | 记录数组，每项由 `serialize_record` 生成 |
| `total` | 过滤后的记录总数 |
| `page` | 实际使用的页码 |
| `pageSize` | 实际使用的每页条数 |

### 失败判定

1. 用户未认证或不是该比赛成员 → `403`，消息为“仅比赛成员可操作”。
2. 表名不在 `COMPAT_SET` → `404`，消息为“未知数据表”，`details` 带回原表名。
3. 没有 `DataModelType` 记录 → `404`，消息为“动态数据类型未初始化”，`details` 带回表名。
4. 详情页找不到记录 → `404`，消息为“记录不存在”。
5. 分页参数无法转换为整数 → `400`，消息为“分页参数无效”。
6. 所有 POST/PATCH/DELETE → `410 Gone`，提示旧固定数据接口改为只读。

**章节来源**
- [dynamic_compat.py:117-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L117-L192)
- [base.py:306-307](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L306-L307)

## 请求与响应 Schema

### GET `competitions/{cid}/basedata/{table}`

**请求示例**

```text
GET competitions/1/basedata/products?page=1&pageSize=50&q=发动机
```

**响应示例**

```json
{
  "items": [
    {
      "id": 1,
      "name": "示例产品",
      "createdAt": "2026-01-01T00:00:00+08:00",
      "updatedAt": "2026-01-02T00:00:00+08:00",
      "productName": "示例产品",
      "unit": "台",
      "spec": null,
      "relations": {
        "parts": [],
        "techRequirements": []
      }
    }
  ],
  "total": 1,
  "page": 1,
  "pageSize": 50
}
```

### GET `competitions/{cid}/basedata/{table}/{pk}`

**请求示例**

```text
GET competitions/1/basedata/products/1
```

**响应示例**

```json
{
  "id": 1,
  "name": "示例产品",
  "createdAt": "2026-01-01T00:00:00+08:00",
  "updatedAt": "2026-01-02T00:00:00+08:00",
  "productName": "示例产品",
  "unit": "台",
  "spec": null,
  "relations": {
    "parts": [
      {
        "id": 1,
        "partId": 10,
        "partName": "示例零件",
        "ratio": "0.5000"
      }
    ],
    "techRequirements": [
      {
        "id": 2,
        "techNodeId": 3,
        "techNodeName": "示例技术节点"
      }
    ]
  }
}
```

注意：列表与详情共享同一套 `serialize_record` 流程，因此两者字段形状一致。

### POST 拒绝示例

**请求示例**

```text
POST competitions/1/basedata/products HTTP/1.1
Content-Type: application/json
```

**响应示例**

```json
{
  "code": 410,
  "message": "旧固定数据接口已改为只读，请使用动态数据接口维护数据",
  "details": ""
}
```

**章节来源**
- [dynamic_compat.py:117-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L117-L192)

## 权限与安全

读权限组合如下：

1. Django REST Framework 的 `IsAuthenticated` 要求用户已认证。
2. `can_read_competition(user, cid)` 要求用户是系统超级管理员，或是指定比赛的正式成员。

`can_read_competition` 的行为要点：

| 条件 | 结果 |
|---|---|
| 用户为空或已注销 | 拒绝 |
| 没有比赛上下文 | 拒绝 |
| 用户是超级管理员 | 放行 |
| 用户是本比赛成员 | 放行 |
| 否则 | 拒绝 |

失败返回 403，不包含具体团队成员信息。

写操作不执行 `can_manage_competition` 等业务检查，而是直接进入 `_error(..., 410)`。这意味着客户端不能通过这个接口做任何新增、更新或删除；即使持有合法 token，写尝试也只会得到明确的 410。

正确的写入口是 `data-model` 下的类型、字段、记录及关系接口，例如 `competitions/{cid}/data-model/records/{pk}`、`competitions/{cid}/data-model/types/{pk}/publish` 等。

```mermaid
flowchart TD
    Request["收到基于据兼容请求"] --> Authz["IsAuthenticated"]
    Authz -->|否| NoAuth["401 / 前端会话过期"]
    Authz -->|是| Member{"is_superuser<br/>或<br/>can_read_competition"}
    Member -->|否| Forbidden["403<br/>仅比赛成员可操作"]
    Member -->|是| TableOk{"table ∈ COMPAT_SET"}
    TableOk -->|否| NotFoundTable["404<br/>未知数据表"]
    TableOk -->|是| TypeOk{"存在<br/>DataModelType"}
    TypeOk -->|否| NotFoundType["404<br/>动态数据类型未初始化"]
    TypeOk -->|是| IsWrite{"是否写请求"}
    IsWrite -->|否| Read["正常查询<br/>分页 + 搜索 + 序列化"]
    IsWrite -->|是| Gone["410 Gone<br/>请改用动态数据接口"]
```

**图示来源**
- [dynamic_compat.py:117-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L117-L192)
- [authority.py:71-87](file://BusinessCompetitionManagerWeb/apps/common/authority.py#L71-L87)

**章节来源**
- [dynamic_compat.py:40-46](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L40-L46)
- [authority.py:71-87](file://BusinessCompetitionManagerWeb/apps/common/authority.py#L71-L87)

## 序列化和关联组装

### serialize_record 的输出规则

| 输出键 | 来源 |
|---|---|
| `id` | 记录的主键 |
| `name` | 记录的显示名 |
| `createdAt` | `created_at.isoformat()` |
| `updatedAt` | `updated_at.isoformat()` |
| 业务列 | `type_obj.fields.all()` 中处于启用状态的字段，从 `record.data` 取出 |
| `fuelId` | 仅 `vehicles`：从 `vehicles.fuel` 关联第一项取出 `fuelId` |
| `relations` | `NESTED_RELATIONS` 中与类型键匹配的条目，每个子键是一个数组 |

业务列的名字由 `api_name` 决定：下划线会被转换成大写字母开头，形成 camelCase；若字段键不含下划线则保持不变。

```mermaid
flowchart TD
    Start["serialize_record(record, type_obj)"] --> Base["放入 id / name / createdAt / updatedAt"]
    Base --> Fields["遍历 type_obj.fields"]
    Fields --> Active{"is_active ?"}
    Active -->|否| NextField["跳过"]
    Active -->|是| FieldKey["使用 api_name(field.key)"]
    FieldKey --> LoadValue["从 record.data[field.key] 取值"]
    LoadValue --> NextField
    NextField --> HasMore{"还有字段？"}
    HasMore -->|是| Fields
    HasMore -->|否| IsVehicles{"类型键 == vehicles ?"}
    IsVehicles -->|是| FuelRel["_relation_items('vehicles.fuel')"]
    FuelRel --> SetFuelId["设置 fuelId"]
    IsVehicles -->|否| Relations
    SetFuelId --> Relations["展开 NESTED_RELATIONS"]
    Relations --> End["返回完整行"]
```

**图示来源**
- [dynamic_compat.py:60-115](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L60-L115)

### api_name 转换规则

`api_name` 会把下划线分隔字符串拆解成片段：

- 无下划节的单个词保持原样。
- 多个片段后，首段保留原小写，后续每个片段取首字母大写再拼接剩余内容。

这意味着 `fuel_type` 变成 `fuelType`，`productCode` 保持原样，而 `tech_requirement_node_id` 会变成 `techRequirementNodeId`。

### NESTED_RELATIONS 映射

`NESTED_RELATIONS` 定义如下映射：

| 源类型键 | 子键 | 关系键 | 目标类型键 | ID 字段 | 名称字段 | 额外属性 |
|---|---|---|---|---|---|---|
| `products` | `parts` | `products.parts` | `parts` | `partId` | `partName` | `ratio` |
| `products` | `techRequirements` | `products.techRequirements` | `tech_nodes` | `techNodeId` | `techNodeName` | 无 |
| `parts` | `materials` | `parts.materials` | `materials` | `materialId` | `materialName` | `ratio` |
| `parts` | `techRequirements` | `parts.techRequirements` | `tech_nodes` | `techNodeId` | `techNodeName` | 无 |
| `tech_nodes` | `prerequisites` | `tech_nodes.prerequisites` | `tech_nodes` | `prerequisiteId` | `prerequisiteName` | 无 |

`_relation_items` 每次读取时按 `(record.pk, relation_key)` 缓存结果，因此同一记录的多字段关系可以复用关系查询结果。对于 `products.parts` 和 `parts.materials`，还会把关系的 `attrs` 中的 `ratio` 一并输出。

### objects 与 _objects_for

列表和详情都会调用 `_objects_for`，根据记录的 pk 集一次性查出 `kind == RECORD` 的目标对象。这比逐条查询更省连接。

```mermaid
classDiagram
    class DataModelType {
        +int id
        +string key
        +string name
        +boolean is_active
        +fields()
    }

    class DataModelRecord {
        +int pk
        +string name
        +datetime created_at
        +datetime updated_at
        +dict data
        +type_id
    }

    class DataModelObject {
        +int ref_id
        +string kind
    }

    class DataModelRelation {
        +int pk
        +object to_object
        +dict attrs
        +relation_type
    }

    class DynamicCompatListView {
        +get(cid, table)
        +post(cid, table)
    }

    class DynamicCompatDetailView {
        +get(cid, table, pk)
        +patch(cid, table, pk)
        +delete(cid, table, pk)
    }

    class SerializerModule {
        +serialize_record()
        +api_name()
        +_objects_for()
        +_relation_items()
    }

    DynamicCompatListView --> DataModelRecord : "查询列表"
    DynamicCompatDetailView --> DataModelRecord : "查询单条"
    DynamicCompatListView --> DataModelType : "按 key 查找"
    SerializerModule --> DataModelType : "读取 fields"
    SerializerModule --> DataModelObject : "批量读取对象"
    SerializerModule --> DataModelRelation : "批量读取关系"
    DynamicCompatListView --> SerializerModule : "组装响应"
```

**图示来源**
- [dynamic_compat.py:60-115](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L60-L115)
- [models.py:300-412](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L300-L412)

**章节来源**
- [dynamic_compat.py:40-115](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L40-L115)

## 性能优化点

### attach_record_data 避免逐条 N+1

`attach_record_data` 会把记录按 `type_id` 分组，然后对每个类型生成一条 `WHERE id IN (...)` 查询，把物理列的值写入 `record._dm_data_cache`。这避免了为每条记录单独查询其自定义字段。

它的优化要点包括：

- 已经带缓存的记录直接跳过。
- 先按 `type_id` 分组，减少重复的 `DataModelType` 查询。
- 只选择有 `column_name` 的实际存储列。
- 使用显式连接和占位符完成一次入库加载。
- 将列名映射回 `field.key`，供 `serialize_record` 直接从 `data` 或缓存字段读取。

### _objects_for 批量获取对象

`_objects_for` 把记录的主键汇总成集合，再用一次 `ref_id__in` 查询获得所有目标对象。这样 `serialize_record` 拿到的是哈希表，`objects.get(record.pk)` 是 O(1) 查找。

### link_cache 避免关系 N+1

`_relation_items` 以 `(record.pk, relation_key)` 为键缓存关系条目。即使同一条记录多次求同一个关联，也不会重复查询 `DataModelRelation` 和目标名称表。

### 分页限制

分页长度受到 `BASEDATA_PAGE_SIZE` 与 `BASEDATA_PAGE_SIZE_MAX` 双重保护。超大请求会被切到允许的最大值，防止响应体和数据库扫描规模失控。

### 排序与索引

列表按 `-updated_at, -id` 排序。动态数据建模的主表通常带有 `updated_at` 索引，使 offset 分页具备稳定且相对可控的成本。

**章节来源**
- [dataschema_storage.py:320-380](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dataschema_storage.py#L320-L380)
- [dynamic_compat.py:48-115](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L48-L115)
- [dynamic_compat.py:140-168](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L140-L168)
- [base.py:306-307](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/settings/base.py#L306-L307)

## 使用示例

### 正常列表

```text
GET competitions/1/basedata/fuels?pageSize=20&page=1
```

期望返回 200，包含 `items`、`total`、`page`、`pageSize`。

### 搜索

```text
GET competitions/1/basedata/materials?q=铝
```

`q` 会对 `name` 和 `code` 同时做模糊匹配，因此既能搜名称也能搜编号。

### 详情

```text
GET competitions/1/basedata/warehouses/7
```

期望返回 200，以及包含 `relations` 的对象。

### POST 被拒绝

```text
POST competitions/1/basedata/products HTTP/1.1
Authorization: Bearer <token>
Content-Type: application/json
```

```json
{
  "code": 410,
  "message": "旧固定数据接口已改为只读，请使用动态数据接口维护数据",
  "details": ""
}
```

同样适用于 PATCH 和 DELETE。

### 前端调用建议

前端应继续使用 `dataModelApi.ts` 提供的类型与记录接口进行新增、更新、删除和发布；旧接口仅用于读取现有基础数据，尤其是需要兼容 `parts.ratio`、`products.techRequirements`、`tech_nodes.prerequisites` 等传统树状结构时。

**章节来源**
- [dynamic_compat.py:117-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L117-L192)

## 排错指南

| 现象 | 可能原因 | 排查方向 |
|---|---|---|
| 403 “仅比赛成员可操作” | 用户未认证，或不属于比赛 | 检查 Token 与 `can_read_competition` 返回 |
| 404 “未知数据表” | 请求的表名不在 `COMPAT_SET` | 核对 `COMPAT_TABLES` 是否包含该键 |
| 404 “动态数据类型未初始化” | `dm_types` 中没有对应 `key` | 检查数据建模配置是否已导入并发布 |
| 404 “记录不存在” | 详情 pk 对应类型为正确但记录缺失 | 确认 pk 是否正确、是否被删除 |
| 400 “分页参数无效” | `page` / `pageSize` 无法转成整数 | 检查客户端发送的是数字还是字符串 |
| 410 拒绝写入 | 预期行为 | 改用 `data-model` 接口写入 |
| 返回列表缺少字段 | 动态字段的 `field.key` 与前端不一致 | 检查 `DataModelField.column_name`、`isActive` 与 `api_name` 输出 |
| `relations` 为空 | 未建立关系或目标对象不是 RECORD | 检查关系表和 `DataModelObject.kind` |
| `vehicles` 缺少 `fuelId` | 没有 `vehicles.fuel` 关系 | 在关系管理界面添加并保存 |

### 常见误判

- 不要把 `COMPAT_TABLES` 里的字符串当成真实物理表名。它们只是 `DataModelType.key` 的标签。
- 不要认为 404 一定是数据库不存在；也可能是表名不在兼容表中，或尚未初始化。
- 不要以为 410 代表权限问题。这是兼容性层故意返回的状态，表示“请改接口”。

**章节来源**
- [dynamic_compat.py:117-192](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L117-L192)

## 扩展与维护

### 新增一个旧表的兼容读取

若要支持新的传统表，至少需要同步两处：

1. 把新表的目录键加入 `COMPAT_TABLES`。
2. 如果该类型还需要内嵌关联对象，还要把子键加入 `NESTED_RELATIONS`。

`urls.py` 会在应用启动时重新循环 `COMPAT_TABLES`，因此无需修改路由注册即可自动获得列表和详情两条路由。

### NESTED_RELATIONS 字段顺序

关系项的结构遵循五元组约定：

1. 关系键，例如 `products.parts`。
2. 目标类型 key。
3. 目标 ID 字段名。
4. 目标名称字段名。
5. 要透传的额外属性元组，例如 `('ratio',)`。

若新增的关系希望输出比率或其他业务属性，只需在第 5 项增加字段名，同时确保关系属性的 schema 中包含该字段。

### 新增特殊兼容字段

当前唯一的特殊处理是 `vehicles`。当 `type_obj.key == 'vehicles'` 时，`serialize_record` 会从 `vehicles.fuel` 关系中取出第一项的 `fuelId`，并在 `null` 时返回空值。

未来新增类似兼容字段应继续放在 `serialize_record` 的类型分支中，而不是全局展开逻辑里。

### 注意事项

- 仅向 `COMPAT_TABLES` 添加键不会自动创建 `DataModelType`；仍需通过数据建模配置导入或系统内置类型完成初始化。
- 若新增字段被标记为不活跃，`serialize_record` 会跳过它，不会产生该列。
- 若字段未绑定物理列或 `DataModelType.table_name` 未配置，`attach_record_data` 会使用空缓存，此时该字段在响应中表现为 `None`。
- 关系查询使用了 `select_related('to_object', 'relation_type')`，可减少关联访问时的额外查询，但大规模列表仍应控制 `pageSize`。

```mermaid
flowchart LR
    AddTable["把新表键加入 COMPAT_TABLES"] --> AutoRoute["urls.py 自动注册列表与详情路由"]
    AddRelation["把新表键加入 NESTED_RELATIONS"] --> NestedOutput["serialize_record 输出 relations"]
    SpecialField["为新类型编写兼容字段分支"] --> VehiclesOnly["当前仅有 vehicles.fuelId"]
```

**图示来源**
- [urls.py:10-22](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L10-L22)
- [dynamic_compat.py:20-38](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L20-L38)
- [dynamic_compat.py:40-115](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L40-L115)

**章节来源**
- [dynamic_compat.py:20-38](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L20-L38)
- [dynamic_compat.py:40-115](file://BusinessCompetitionManagerWeb/apps/competition/basedata/dynamic_compat.py#L40-L115)
- [urls.py:1-59](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L1-L59)

## 结论

`dynamic_compat.py` 是“旧基础数据只读兼容层”的核心：它用 `COMPAT_TABLES` 声明兼容范围，用 `NESTED_RELATIONS` 声明嵌套关联，并通过 `serialize_record` 把动态类型数据还原成历史接口能理解的响应格式。

它的边界十分清晰：

- 读：支持列表、搜索、分页、关联展开和 `vehicles.fuelId` 兼容字段。
- 写：全部返回 410，强制调用方改用 `data-model` 动态数据接口。
- 安全：继承 `IsAuthenticated` 与 `can_read_competition`，按比赛隔离。
- 性能：围绕 `attach_record_data`、`_objects_for` 和 `link_cache` 做了批量与缓存优化。

维护成本集中在三个常量级配置：表名列表、关系映射列表，以及必要时新增的特殊字段分支。只要这三个地方同步，就能在不引入新控制器的前提下扩展兼容读取能力。