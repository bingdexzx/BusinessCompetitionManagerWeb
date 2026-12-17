# 数据管理与比赛包 API

<cite>
**本文引用的文件 **
- [urls.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/urls.py)
- [views.py（日志视图）](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py)
- [models.py（日志模型）](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py)
- [network_log_buffer.py](file://BusinessCompetitionManagerWeb/apps/common/network_log_buffer.py)
- [urls.py（系统设置路由）](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py)
- [views.py（系统设置视图）](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py)
- [urls.py（包管理路由）](file://BusinessCompetitionManagerWeb/apps/global_/packages/urls.py)
- [views.py（包管理视图）](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py)
- [models.py（插件注册表模型）](file://BusinessCompetitionManagerWeb/apps/global_/plugins/models.py)
- [permissions.py](file://BusinessCompetitionManagerWeb/apps/common/permissions.py)
</cite>

## 目录

1. [范围与通用约定](#范围与通用约定)
2. [网络日志接口](#网络日志接口)
3. [设备指纹列表接口](#设备指纹列表接口)
4. [比赛包上传与变更审批接口](#比赛包上传与变更审批接口)
5. [已发布版本与枚举清单接口](#已发布版本与枚举清单接口)
6. [插件注册表接口](#插件注册表接口)
7. [错误码与错误响应格式](#错误码与错误响应格式)
8. [权限矩阵](#权限矩阵)
9. [排查建议](#排查建议)

---

## 范围与通用约定

本文档统一描述全局域 REST 接口，URL 均以 `/api` 为前缀。实际请求路径需要拼接全局前缀：

| 说明 | 值 |
|---|---|
| 全局前缀 | `/api` |
| 文档中的 URL 模式 | 去掉 `/api` 后，与后端 `apps/global_/` 下各模块的 `urlpatterns` 拼接 |
| 默认认证方式 | REST Framework 会话或 Token 认证；除另有标注外，超级管理员接口需要已认证用户 |
| 返回结构 | JSON 正文；成功列表端点通常返回数组或 `{ items, total }`；错误端点统一使用 `{ code, message, details }` |
| 日期参数 | 时间过滤参数以字符串形式传入，由查询层按数据库字段类型解析 |
| 分页参数 | 不同端点的分页键名不同：日志列表使用 `limit / offset`，导出接口不使用标准分页 |
| 超时特性 | 直接上传和导入是同步阻塞调用；可选异步模式下返回后台任务标识 |

前端可通过全局 API 客户端发起请求；部分端点由 Django 根路由挂载到 `/api`，因此最终访问形态形如：

```
GET /api/logs/network?pageFrom=&pageTo=&page=1&pageSize=20
GET /api/competitions/{cid}/package
POST /api/competitions/{cid}/package-requests/{pk}/approve
```

### 日志写入与开关关系

网络日志由中间件收集、异步队列缓冲、批量落盘，并在系统设置中通过 `sysconfig.network-log` 开关控制：

```mermaid
flowchart TD
    Request["业务请求"] --> Middleware["网络日志中间件"]
    Middleware --> Enabled{"sysconfig<br/>networkLogEnabled"}
    Enabled -->|关闭| Skip["不写入日志"]
    Enabled -->|开启| Buffer["入队 network_log_buffer"]
    Buffer --> Batch["每批最多 100 条<br/>或 200 毫秒"]
    Batch --> BulkCreate["bulk_create 批量写入"]
    BulkCreate --> NetworkLogTable["全局库 NetworkLog"]
    Skip --> Response["正常返回结果"]
    NetworkLogTable --> Response
```

**图表来源 **
- [network_log_buffer.py:15-142](file://BusinessCompetitionManagerWeb/apps/common/network_log_buffer.py#L15-L142)
- [views.py（日志视图）:15-22](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L15-L22)
- [views.py（系统设置视图）:60-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L60-L85)

**本节来源**
- [urls.py（日志路由）:1-9](file://BusinessCompetitionManagerWeb/apps/global_/logs/urls.py#L1-L9)
- [network_log_buffer.py:1-40](file://BusinessCompetitionManagerWeb/apps/common/network_log_buffer.py#L1-L40)

---

## 网络日志接口

### GET /api/logs/network

列出当前系统范围内的网络日志条目。日志在数据库层面禁止更新与删除；只保留历史可查能力。

#### 路径与权限

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/logs/network` |
| HTTP 方法 | GET |
| 权限 | 仅系统超级管理员 |
| 是否依赖开关 | 读取端点不检查开关；开关影响的是历史新写入，关闭后不再新增记录 |

#### 查询参数

| 参数 | 类型 | 是否必填 | 语义 |
|---|---|---|---|
| `userId` | 整数或字符串 | 否 | 按用户 ID 精确过滤 |
| `competitionId` | 整数或字符串 | 否 | 按比赛 ID 过滤 |
| `deviceId` | 整数或字符串 | 否 | 按设备 ID 过滤 |
| `traceId` | 字符串 | 否 | 按请求关联 ID 过滤 |
| `status` | 整数 | 否 | HTTP 状态码等数值标志 |
| `method` | 字符串 | 否 | HTTP 方法，比较前会转换为大写 |
| `path` | 字符串 | 否 | 路径模糊匹配 |
| `from` | 时间字符串 | 否 | 开始时间，取大于等于该时间 |
| `to` | 时间字符串 | 否 | 结束时间，取小于等于该时间 |
| `page` | 整数 | 否 | 页码；未传入时不会直接用作偏移量 |
| `pageSize` | 整数 | 否 | 每页大小；未传入时不会直接用作偏移量 |
| `limit` | 整数 | 否 | 最大返回行数，默认 50，最大 200 |
| `offset` | 整数 | 否 | 跳过记录数，默认 0 |

#### 返回值

| 字段 | 类型 | 含义 |
|---|---|---|
| `items` | 数组 | 日志条目列表 |
| `total` | 整数 | 符合条件总行数，带短期缓存 |

单条日志的主要字段如下：

| 字段 | 类型 | 含义 |
|---|---|---|
| `id` | 整数 | 主键 |
| `traceId` | 字符串 | 请求链路追踪 ID |
| `occurredAt` | ISO 时间串 | 发生时间 |
| `method` | 字符串 | HTTP 方法 |
| `path` | 字符串 | 请求路径 |
| `query` | 字符串 | 查询串；入库时为脱敏内容 |
| `status` | 整数 | 响应状态 |
| `durationMs` | 整数或空 | 耗时，单位毫秒 |
| `ip` | 字符串 | 请求 IP |
| `userId` | 整数或空 | 关联用户 ID |
| `username` | 字符串或空 | 用户名 |
| `competitionId` | 整数或空 | 所属比赛 ID |
| `deviceSnapshot` | 对象 | 设备指纹快照 |
| `payloadDigest` | 字符串 | 请求载荷脱敏摘要 |
| `responseDigest` | 字符串 | 响应载荷脱敏摘要 |

设备快照包含操作系统、浏览器、屏幕信息、User-Agent 及最近 IP。敏感字段如请求负载、响应内容和完整 User-Agent 以哈希摘要形式保存；只有脱敏后的摘要暴露给查询结果。

#### 性能特征

| 关注点 | 说明 |
|---|---|
| 总数缓存 | 相同筛选条件的 `count` 结果在 10 秒内复用 |
| 行选择 | 按发生时间与主键倒序分页 |
| 最大页面限制 | `limit` 被限制在 200 以内 |
| 索引 | 按用户、设备、比赛和时间建立查询索引 |

```mermaid
sequenceDiagram
    participant Admin as "管理员客户端"
    participant View as "NetworkLogListView"
    participant QS as "网络日志查询集"
    participant Cache as "短期计数缓存"
    participant DB as "网络日志表"

    Admin->>View: "GET /api/logs/network?<filter>"
    View->>QS: "应用查询条件"
    QS->>Cache: "查找筛选键对应总数"
    Cache-->>QS: "命中或未命中"
    alt "未命中"
        QS->>DB: "COUNT(*)"
        DB-->>QS: "total"
        QS->>Cache: "写入 10 秒缓存"
    end
    View->>DB: "ORDER BY occurred_at DESC 取 limit 行"
    DB-->>View: "日志行集合"
    View-->>Admin: "{ items, total }"
```

**图表来源 **
- [views.py（日志视图）:22-100](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L22-L100)
- [models.py（日志模型）:60-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L60-L123)

**本节来源**
- [urls.py（日志路由）:1-9](file://BusinessCompetitionManagerWeb/apps/global_/logs/urls.py#L1-L9)
- [views.py（日志视图）:22-100](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L22-L100)
- [models.py（日志模型）:1-123](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L1-L123)

---

### POST /api/logs/network/export

导出网络日志。文档目标中提到的“批量下载”在本实现中以 JSON 导出接口呈现；导出本身也计入网络审计。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/logs/network/export` |
| HTTP 方法 | POST |
| 权限 | 仅系统超级管理员 |
| 内容类型 | `application/json` |
| 导出格式 | 当前返回结构化 JSON；`csv/xlsx` 形式应视为上层包装或后续扩展点 |

#### 请求体

| 字段 | 类型 | 含义 |
|---|---|---|
| `ids` | 整数数组 | 可选；指定日志主键列表，最多取前 1000 个 |
| 其他字段 | — | 若为空数组或未传，则取最近 1000 条记录 |

#### 响应字段

| 字段 | 类型 | 含义 |
|---|---|---|
| `items` | 数组 | 最多 1000 条导出记录 |
| 元素字段 | — | 包含 `id`、`traceId`、`occurredAt`、`method`、`path`、`status`、`durationMs`、`ip`、`username`、`competitionId`、`deviceSnapshot` |

#### 处理流程

```mermaid
flowchart TD
    Start["接收 POST"] --> HasIds{"是否提供 ids"}
    HasIds -->|是| FilterByPks["主键前 1000 条"]
    HasIds -->|否| TopRecent["取最近 1000 条"]
    FilterByPks --> Serialize["序列化并脱敏"]
    TopRecent --> Serialize
    Serialize --> ReturnJson["返回 { items }"]
```

**图表来源 **
- [views.py（日志视图）:102-146](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L102-L146)

**本节来源**
- [views.py（日志视图）:102-146](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L102-L146)

---

### 系统设置：sysconfig.network-log

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/system/network-log` |
| HTTP 方法 | GET / PUT |
| 权限 | 仅系统超级管理员 |
| 作用 | 决定 `NetworkLogMiddleware` 是否继续写入新日志 |

| 场景 | 行为 |
|---|---|
| GET | 返回 `networkLogEnabled` |
| PUT `networkLogEnabled` 非布尔 | 返回 400 |
| PUT 设置为 false | 后续新日志不再写入旧库 |
| GET 关闭期间 | 仍可查询历史日志 |

**本节来源**
- [urls.py（系统设置路由）:1-12](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py#L1-L12)
- [views.py（系统设置视图）:60-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L60-L85)

---

## 设备指纹列表接口

### GET /api/logs/devices

返回设备指纹与最后登录时间的列表。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/logs/devices` |
| HTTP 方法 | GET |
| 权限 | 仅系统超级管理员 |
| 默认排序 | 按 `lastLoginAt` 倒序 |
| 返回上限 | 200 条 |

#### 查询参数

| 参数 | 类型 | 是否必填 | 语义 |
|---|---|---|---|
| `userId` | 整数或字符串 | 否 | 限定某用户的设备 |

#### 响应数组元素

| 字段 | 类型 | 含义 |
|---|---|---|
| `id` | 整数 | 设备主键 |
| `userId` | 整数 | 所属用户 ID |
| `username` | 字符串 | 用户名 |
| `os` | 字符串 | 操作系统 |
| `browser` | 字符串 | 浏览器 |
| `screen` | 字符串 | 屏幕尺寸标识 |
| `ip` | 字符串 | 最近 IP |
| `ua` | 字符串 | User-Agent |
| `firstLoginAt` | ISO 时间串 | 首次登录 |
| `lastLoginAt` | ISO 时间串 | 最后活跃时间 |

设备实体通过 `user + device_key` 保持唯一性；当用户或设备被删除时，网络日志通过 `SET NULL` 保留历史可追溯性。

**本节来源**
- [urls.py（日志路由）:1-9](file://BusinessCompetitionManagerWeb/apps/global_/logs/urls.py#L1-L9)
- [views.py（日志视图）:102-135](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L102-L135)
- [models.py（日志模型）:15-58](file://BusinessCompetitionManagerWeb/apps/global_/logs/models.py#L15-L58)

---

## 比赛包上传与变更审批接口

### POST /api/competitions/<int:cid>/package

上传比赛包后进行解析、建库、导入，并返回导入报告。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/competitions/{cid}/package` |
| HTTP 方法 | POST |
| 权限 | 仅系统超级管理员 |
| 内容类型 | `multipart/form-data` |
| 文件字段名 | `file` |

#### 表单参数

| 字段 | 类型 | 是否必填 | 含义 |
|---|---|---|---|
| `file` | 二进制文件 | 是 | 压缩包文件 |
| `reason` | 字符串 | 否 | 变更原因，用于待审清单展示 |
| `async` | 字符串 | 否 | 值为 `1`、`true`、`yes` 时启用异步导入 |

#### 文件格式校验

| 输入 | 返回 |
|---|---|
| 未上传文件 | 400：缺少上传文件 |
| 文件扩展名不是 `.zip` | 400：比赛包必须是 `.zip` 压缩包 |

#### 竞赛生命周期策略

| 比赛状态 | 处理方式 |
|---|---|
| 已结束 | 409：不允许重新导入 |
| 报名中、进行中、结算中且规则未冻结 | 将包暂存并提交变更申请；返回 202 接受 |
| 报名中、进行中、结算中但规则正冻结 | 423：规则变更正在执行 |
| 非上述特殊状态 | 同步导入或直接入队异步任务 |
| 异步 `async` 生效 | 返回任务序列化的 `job` 对象 |

#### 同步上传返回

| 字段 | 类型 | 含义 |
|---|---|---|
| `id` | 整数 | 包主键 |
| `fileName` | 字符串 | 文件名 |
| `sha256` | 字符串 | 文件摘要 |
| `status` | 字符串 | 导入状态 |
| `report` | 对象或空 | 导入报告摘要 |
| `createdBy` | 整数或空 | 上传人 |
| `createdByUsername` | 字符串 | 上传人用户名 |
| `createdAt` | ISO 时间串 | 创建时间 |

#### 变更申请返回

| 字段 | 类型 | 含义 |
|---|---|---|
| `request` | 对象 | 变更申请详情 |
| `message` | 字符串 | 已进入审批流程的提示 |

变更申请主要包含申请编号、比赛 ID、文件名、摘要、申请人、审核人和审核意见，以及导入报告和多个时间戳。

```mermaid
sequenceDiagram
    participant Admin as "管理员"
    participant Upload as "PackageUploadView"
    participant Store as "存储"
    participant Change as "变更申请"
    participant Importer as "导入器"
    participant Job as "后台任务"

    Admin->>Upload: "POST package (zip)"
    Upload->>Upload: "校验 file 和 .zip 后缀"
    alt "比赛已结束"
        Upload-->>Admin: "409"
    else "比赛活跃且规则冻结"
        Upload-->>Admin: "423"
    else "提交变更申请"
        Upload->>Store: "暂存 zip"
        Upload->>Change: "插入 PENDING 申请"
        Change-->>Upload: "申请记录"
        Upload-->>Admin: "202 含 request"
    else "同步导入"
        Upload->>Importer: "import_package"
        alt "导入失败"
            Importer-->>Upload: "ImportFailure"
            Upload-->>Admin: "422 含 report"
        else "导入成功"
            Importer-->>Upload: "Package"
            Upload-->>Admin: "201 含导入报告"
        end
    else "异步导入"
        Upload->>Store: "暂存 zip"
        Upload->>Job: "enqueue PACKAGE_IMPORT"
        Job-->>Upload: "job"
        Upload-->>Admin: "202 含 job"
    end
```

**图表来源 **
- [views.py（包管理视图）:77-168](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L77-L168)

**本节来源**
- [urls.py（包管理路由）:1-16](file://BusinessCompetitionManagerWeb/apps/global_/packages/urls.py#L1-L16)
- [views.py（包管理视图）:77-168](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L77-L168)

---

### GET /api/competitions/<int:cid>/package-requests

获取等待审批的规则变更清单。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/competitions/{cid}/package-requests` |
| HTTP 方法 | GET |
| 权限 | 仅系统超级管理员 |
| 返回上限 | 50 条 |

每条申请均包含：

| 字段 | 含义 |
|---|---|
| `id` | 申请主键 |
| `competitionId` | 所属比赛 |
| `fileName` | 包文件名 |
| `sha256` | 包摘要 |
| `status` | 待审、已批准、已拒绝 |
| `requestedBy` / `requestedByUsername` | 申请人 |
| `reviewedBy` / `reviewedByUsername` | 审核人 |
| `reason` | 申请人填写的原因 |
| `reviewNote` | 审核意见 |
| `packageId` | 关联包 ID |
| `report` | 导入报告 |
| `createdAt` / `reviewedAt` / `finishedAt` | 时间戳 |

**本节来源**
- [views.py（包管理视图）:245-257](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L245-L257)

---

### POST /api/competitions/<int:cid>/package-requests/<int:pk>/approve

批准规则变更：标记申请通过，锁定规则窗口，并将变更导入加入任务队列。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/competitions/{cid}/package-requests/{pk}/approve` |
| HTTP 方法 | POST |
| 权限 | 仅系统超级管理员 |
| 请求体字段 | `note`：审核备注 |

| 条件 | 返回 |
|---|---|
| 申请不存在 | 404 |
| 申请不是 PENDING | 409：已处理，不能重复审批 |
| 比赛正在执行规则导入 | 409：已有规则变更正在导入 |
| 审批成功 | 202：返回更新后的申请和导入任务 |

审批成功后：

1. 比赛进入规则冻结状态；
2. 申请状态变为已批准；
3. 写入审核人与审核备注；
4. 入队 `PACKAGE_CHANGE_IMPORT` 任务；
5. 返回申请信息和任务标识。

**本节来源**
- [views.py（包管理视图）:260-300](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L260-L300)

---

### POST /api/competitions/<int:cid>/package-requests/<int:pk>/reject

拒绝规则变更：标记申请被拒并删除暂存包。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/competitions/{cid}/package-requests/{pk}/reject` |
| HTTP 方法 | POST |
| 权限 | 仅系统超级管理员 |
| 请求体字段 | `note`：拒绝理由 |

| 条件 | 返回 |
|---|---|
| 申请不存在 | 404 |
| 申请不是 PENDING | 409：已处理，不能重复审批 |
| 拒绝成功 | 200：返回更新后的申请 |

删除暂存包的操作即使抛出异常也不会回退审批结果，从而避免审核状态不一致。

**本节来源**
- [views.py（包管理视图）:303-334](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L303-L334)

---

## 已发布版本与枚举清单接口

### GET /api/competitions/<int:cid>/packages

列出该比赛最近的包导入历史及报告摘要。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/competitions/{cid}/packages` |
| HTTP 方法 | GET |
| 权限 | 仅系统超级管理员 |
| 返回上限 | 20 条 |

返回结构与上传成功响应类似，每个元素都包含包 ID、文件名、摘要、状态、导入报告、创建者信息及创建时间。

**本节来源**
- [views.py（包管理视图）:170-180](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L170-L180)

---

### GET /api/competitions/<int:cid>/contract-types

返回本比赛中可用的合同类型及 schema。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/competitions/{cid}/contract-types` |
| HTTP 方法 | GET |
| 权限 | 已认证用户；需为系统超级管理员或该比赛成员 |

若请求用户对目标比赛无可见权限，返回 403。该端点供前端准备合同录入所需的字段结构。

**本节来源**
- [views.py（包管理视图）:182-196](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L182-L196)

---

### GET /api/competitions/<int:cid>/industries

返回本比赛已导入的产业插件清单，作为公司初始化时的产业下拉选项。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/competitions/{cid}/industries` |
| HTTP 方法 | GET |
| 权限 | 已认证用户；需为系统超级管理员或该比赛成员 |
| 返回结构 | 去重后的产业插件数组，按名称排序 |

数组元素包括：

| 字段 | 类型 | 含义 |
|---|---|---|
| `key` | 字符串 | 插件键 |
| `name` | 字符串 | 名称，优先使用注册名称，否则回退到 key |
| `version` | 字符串 | 版本号 |

注意：该接口只显示已导入的产业插件。乱填未注册产业会导致公司初始字段缺失。

**本节来源**
- [views.py（包管理视图）:198-243](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L198-L243)

---

## 插件注册表接口

### GET /api/plugins

返回 Python 插件注册表。插件以不可变版本形式登记，`kind + key + version + sha256` 构成唯一约束。

| 项目 | 值 |
|---|---|
| URL 模式 | `/api/plugins` |
| HTTP 方法 | GET |
| 权限 | 仅系统超级管理员 |
| 返回上限 | 200 条 |

#### 查询参数

| 参数 | 类型 | 是否必填 | 语义 |
|---|---|---|---|
| `competitionId` | 整数 | 否 | 只显示与该比赛存在关联的插件 |
| `cid` | 整数 | 否 | 与 `competitionId` 同义 |
| `kind` | 字符串 | 否 | 按插件类型过滤，传入后会转为大写比较 |

#### 返回元素

| 字段 | 类型 | 含义 |
|---|---|---|
| `id` | 整数 | 主键 |
| `kind` | 字符串 | 插件种类 |
| `key` | 字符串 | 插件键 |
| `name` | 字符串 | 插件名称 |
| `version` | 字符串 | 版本号 |
| `sha256` | 字符串 | 内容摘要 |
| `fileName` | 字符串 | 文件名 |
| `numberPrefix` | 字符串 | 合同类别前缀 |
| `uploadedBy` | 整数或空 | 上传者 |
| `uploadedByUsername` | 字符串 | 上传者用户名 |
| `auditTrail` | 数组或空 | 审计轨迹 |
| `createdAt` | ISO 时间串 | 注册时间 |

插件注册表使用短期缓存，键为 `plugins:registry:{competition_id}:{kind}`，默认缓存 15 秒。

```mermaid
classDiagram
    class PluginRegistry {
        +string kind
        +string key
        +string name
        +string version
        +string sha256
        +string fileName
        +string numberPrefix
        +BigInteger uploadedBy
        +string auditTrail
        +datetime createdAt
        +__str__()
    }
    class Kind {
        <<enum>>
        CONTRACT
        INDUSTRY
    }
    PluginRegistry --> Kind : "kind 取值"
```

**图表来源 **
- [models.py（插件注册表模型）:1-39](file://BusinessCompetitionManagerWeb/apps/global_/plugins/models.py#L1-L39)

**本节来源**
- [views.py（包管理视图）:205-243](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L205-L243)
- [models.py（插件注册表模型）:1-39](file://BusinessCompetitionManagerWeb/apps/global_/plugins/models.py#L1-L39)

---

## 错误码与错误响应格式

所有明确失败分支统一使用以下结构：

| 字段 | 类型 | 含义 |
|---|---|---|
| `code` | 整数 | HTTP 状态码或业务错误码 |
| `message` | 字符串 | 人类可读的错误信息 |
| `details` | 字符串 | 可扩展的详细错误内容 |

| HTTP 状态码 | 触发位置 | 典型原因 |
|---|---|---|
| 400 | 日志查询、设置赋值、包上传 | 查询参数非法、`networkLogEnabled` 非布尔、缺少文件或后缀不符合 |
| 403 | 包枚举类接口 | 用户既非超管也无比赛成员资格 |
| 404 | 审批/拒绝接口 | 变更申请不存在 |
| 409 | 包上传、审批 | 比赛已结束、重复审批、已有规则变更在执行 |
| 422 | 包上传 | 导入失败，`details` 携带导入报告 |
| 423 | 包上传 | 比赛正进行规则变更 |
| 202 | 提交申请、异步导入、审批成功 | 请求已被接受并由后台处理 |

### 格式校验失败

- 未传 `file` 字段或文件名为空时返回 400。
- 文件名不以 `.zip` 结尾时返回 400。
- `networkLogEnabled` 不是布尔值时返回 400。
- `limit` / `offset` 非整数时返回 400。

### 签名不匹配

包注册表对每个版本使用 SHA-256 建立唯一约束。若同一 `kind + key + version` 的文件摘要发生变化，导入流程无法形成稳定版本映射；此时导入阶段会通过 422 或导入报告向调用方反馈异常，前端应提示“包签名与预期不符”并拒绝覆盖已有版本。

### 异步导入失败

异步上传不立即返回导入结果。调用方应轮询 `/api/competitions/{cid}/packages` 或使用后端任务服务中的任务状态，再根据包的 `report` 查看具体失败原因。

---

## 权限矩阵

| 接口 | 最低权限 |
|---|---|
| `GET /api/logs/network` | 系统超级管理员 |
| `POST /api/logs/network/export` | 系统超级管理员 |
| `GET /api/logs/devices` | 系统超级管理员 |
| `GET /api/system/network-log` | 系统超级管理员 |
| `PUT /api/system/network-log` | 系统超级管理员 |
| `POST /api/competitions/{cid}/package` | 系统超级管理员 |
| `GET /api/competitions/{cid}/package-requests` | 系统超级管理员 |
| `POST /api/competitions/{cid}/package-requests/{pk}/approve` | 系统超级管理员 |
| `POST /api/competitions/{cid}/package-requests/{pk}/reject` | 系统超级管理员 |
| `GET /api/competitions/{cid}/packages` | 系统超级管理员 |
| `GET /api/competitions/{cid}/contract-types` | 系统超级管理员 或 比赛成员 |
| `GET /api/competitions/{cid}/industries` | 系统超级管理员 或 比赛成员 |
| `GET /api/plugins` | 系统超级管理员 |

当前 `IsSystemOrCompetitionSuperAdmin` 的实际实现等价于要求已认证的系统超级管理员；因此涉及上传、待审清单和审批的接口，虽然继承该类，但仍只能由系统超级管理员访问。

**本节来源**
- [permissions.py:1-38](file://BusinessCompetitionManagerWeb/apps/common/permissions.py#L1-L38)
- [views.py（日志视图）:22-146](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L22-L146)
- [views.py（包管理视图）:77-334](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L77-L334)

---

## 排查建议

### 日志为空或新日志不出现

1. 先确认系统设置中 `networkLogEnabled` 是否为 true。
2. 若刚关闭开关，则历史数据仍在；关闭后新建的日志不会写入。
3. 队列长期积压时可能出现队列满、同步兜底写入和丢弃告警。
4. 高并发场景应结合 `networkLogEnabled` 开关和 `limit` 最大值调整前端分页粒度。

### 包上传返回 409 或 423

- 409 表示比赛已结束，不能再次导入规则。
- 423 表示规则变更正在进行，应等待冻结窗口释放后再重试。
- 如果是进行中的比赛，普通上传会改为提交变更申请；应转去查看 `/package-requests` 清单。

### 包导入返回 422

422 的 `details` 携带导入报告。常见原因包括包结构异常、插件冲突、导入数据校验失败等。建议：

1. 先调用包上传的失败响应中的 `details` 查看原始报告。
2. 若是变更申请流程，检查申请 `report`。
3. 若包内容符合包格式规范但导入仍失败，应核对 `input-schema.schema.json` 与实际包内 input schema 的一致性。

### 包内 schema 不符合 input-schema.schema.json

若插件或包内声明的输入 schema 不符合 `input-schema.schema.json`：

- 导入器会在导入阶段失败；
- 错误集中在 `details` 或 `report` 中；
- 前端提示应重点指出“包内 schema 定义与规范不一致”，而非笼统报导入失败；
- 恢复前应先用 `tools/package-studio` 或 SDK 中的校验逻辑本地验证 manifest 与 schema。

### 审批报错

- 404：变更申请不存在，请刷新待审清单后重试。
- 409：申请已被处理，或比赛已有规则变更正在导入。
- 202：审批成功且任务已入队，可在任务完成后观察包的最终状态。
- 拒绝后仍看到申请：可能因存储删除失败，但申请状态已正确置为被拒绝。

### 插件列表异常

- `kind` 比较区分大小写；传入小写后会被转为大写。
- `competitionId` 非法整型时会返回 400。
- 若只想看与某比赛关联的插件，务必显式传入该比赛 ID，否则返回全局注册表的全部记录。
- 短时间内的并发查询可能命中 15 秒缓存。

**本节来源**
- [views.py（日志视图）:22-146](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L22-L146)
- [views.py（系统设置视图）:60-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L60-L85)
- [views.py（包管理视图）:77-334](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L77-L334)
- [views.py（包管理视图）:205-243](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L205-L243)