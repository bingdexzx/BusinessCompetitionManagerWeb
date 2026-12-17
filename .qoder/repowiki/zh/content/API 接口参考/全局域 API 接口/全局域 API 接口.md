# 全局域 API 接口

<cite>
**本文档引用的文件**
- [urls.py](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py)
- [useradmin/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/urls.py)
- [useradmin/views.py](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py)
- [useradmin/serializers.py](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/serializers.py)
- [schools/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/schools/urls.py)
- [schools/views.py](file://BusinessCompetitionManagerWeb/apps/global_/schools/views.py)
- [jobs/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/jobs/urls.py)
- [jobs/views.py](file://BusinessCompetitionManagerWeb/apps/global_/jobs/views.py)
- [memberships/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/memberships/urls.py)
- [memberships/views.py](file://BusinessCompetitionManagerWeb/apps/global_/memberships/views.py)
- [logs/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/urls.py)
- [logs/views.py](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py)
- [packages/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/packages/urls.py)
- [packages/views.py](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py)
- [teams/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/teams/urls.py)
- [teams/views.py](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py)
- [invites/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/invites/urls.py)
- [invites/views.py](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py)
- [profiles/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py)
- [profiles/views.py](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py)
- [messages/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py)
- [messages/views.py](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py)
- [sysconfig/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py)
- [sysconfig/views.py](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py)
- [files/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/files/urls.py)
- [files/views.py](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py)
- [accounts/views.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py)
- [common/permissions.py](file://BusinessCompetitionManagerWeb/apps/common/permissions.py)
- [common/errors.py](file://BusinessCompetitionManagerWeb/apps/common/errors.py)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [各模块接口说明](#各模块接口说明)
6. [依赖关系分析](#依赖关系分析)
7. [性能考虑](#性能考虑)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 简介

本仓库是一个基于 Django 与 DRF 的多库商业竞赛管理系统。系统顶层由「全局域」提供用户、学校、后台作业、成员身份、日志、比赛包、队伍、邀请码、个人档案、站内信、系统配置与文件服务等基础能力，业务域则通过 `/api/competitions/{cid}/` 等路径挂载到具体比赛库。

本文覆盖的 REST 接口统一以 `/api` 为前缀，其中：

- `GET /api/health` 是健康检查入口；
- 其余接口按模块分为 `users`、`schools`、`jobs`、`memberships`、`logs`、`packages`、`teams`、`invites`、`profiles`、`messages`、`system` 以及通用 `files`；
- 错误响应采用统一的 `{ code, message, details }` 结构，且面向用户的提示统一使用中文。

## 项目结构

全局域的路由全部在根路由中以 `path('api/', include(...))` 方式挂载，因此除健康检查外的全部接口都具备 `/api` 前缀。

```mermaid
graph TB
    Root["根路由<br/>BusinessCompetitionManagerWeb/urls.py"]
    Health["健康检查<br/>GET /api/health"]
    Global["全局域路由组<br/>apps.global_*"]
    Accounts["账号认证<br/>global_/accounts"]
    UserAdmin["用户管理<br/>global_/useradmin"]
    Schools["学校主数据<br/>global_/schools"]
    Jobs["后台作业<br/>global_/jobs"]
    Memberships["成员身份<br/>global_/memberships"]
    Logs["网络日志<br/>global_/logs"]
    Packages["比赛包<br/>global_/packages"]
    Teams["队伍<br/>global_/teams"]
    Invites["邀请码<br/>global_/invites"]
    Profiles["个人档案<br/>global_/profiles"]
    Messages["站内信<br/>global_/messages"]
    SysConfig["系统设置<br/>global_/sysconfig"]
    Files["文件服务<br/>global_/files"]

    Root --> Health
    Root --> Global
    Global --> Accounts
    Global --> UserAdmin
    Global --> Schools
    Global --> Jobs
    Global --> Memberships
    Global --> Logs
    Global --> Packages
    Global --> Teams
    Global --> Invites
    Global --> Profiles
    Global --> Messages
    Global --> SysConfig
    Global --> Files
```

**图表来源**
- [urls.py:10-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L10-L72)

**小节来源**
- [urls.py:10-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L10-L72)

## 核心组件

### 统一错误格式

DRF 异常会被 `gipfel_exception_handler` 改写为统一结构，字段含义如下：

| 字段 | 类型 | 含义 |
|---|---|---|
| `code` | 整数 | HTTP 状态码或业务状态码 |
| `message` | 字符串 | 面向最终用户的中文提示信息 |
| `details` | 字符串或对象 | 原始详情，用于运维排查 |

该处理会优先匹配 DRF 异常类型，再把校验错误的嵌套结构摊平为最多 200 个字符的消息串。

**小节来源**
- [common/errors.py:1-84](file://BusinessCompetitionManagerWeb/apps/common/errors.py#L1-L84)

### 统一权限基元

全局域主要使用三种权限约束：

| 权限类或判断 | 允许访问者 | 典型使用位置 |
|---|---|---|
| `IsSystemSuperAdmin` | 登录成功且 `is_superuser = True` 的系统超级管理员 | 用户管理、学校写入、成员指派、日志导出、插件注册表、奖牌资产管理、限流配置 |
| `IsSystemOrCompetitionSuperAdmin` | 当前实现等价于系统超级管理员 | 比赛包上传、变更审批、包列表、产业/合同类型查询 |
| `IsAuthenticated` | 已登录用户 | 作业提交、队伍操作、邀请兑换、个人档案、站内信、文件读取与上传、地图背景 |

此外，`get_membership(user, competition_id)` 返回用户在当前比赛的有效身份，被多个模块用于“系统超级管理员 **或** 本比赛成员”的判断。

**小节来源**
- [common/permissions.py:1-38](file://BusinessCompetitionManagerWeb/apps/common/permissions.py#L1-L38)

### 认证与会话顶号

注册、登录、密码修改与用户重置密码均围绕同一会话机制：

- 登录成功后签发含 `tv`、`username`、`is_superuser` 信息的 JWT；
- `MeView`、`ChangePasswordView` 和用户重置密码都会调用 `bump_token_version()`；
- 版本号变化后，所有已通过签发的 JWT 失效，客户端必须重新登录。

设备登记会在登录时完成，并把设备快照写入 `Device`，供网络日志和设备列表展示。

**小节来源**
- [accounts/views.py:30-120](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L30-L120)
- [accounts/views.py:120-200](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L120-L200)

## 架构总览

```mermaid
graph TB
    subgraph "客户端"
        FE["前端应用"]
        Admin["系统管理员控制台"]
    end

    subgraph "API 网关层"
        URLConf["根路由<br/>统一 /api 前缀"]
        Auth["JWT 认证"]
        Permission["权限判断"]
    end

    subgraph "全局域"
        AccountSrv["账号认证与个人信息"]
        UserSrv["用户管理"]
        SchoolSrv["学校主数据"]
        JobSrv["后台作业调度"]
        MemberSrv["成员身份"]
        LogSrv["网络日志"]
        PackageSrv["比赛包导入与审批"]
        TeamSrv["队伍与组队码"]
        InviteSrv["激活码"]
        ProfileSrv["奖项与奖牌"]
        MessageSrv["站内信"]
        ConfigSrv["限流与网络日志开关"]
        FileSrv["文件存储"]
    end

    subgraph "共享设施"
        Cache["Django 缓存"]
        Storage["MEDIA_ROOT"]
        DefaultDb["默认数据库连接"]
    end

    FE --> URLConf
    Admin --> URLConf
    URLConf --> Auth
    Auth --> Permission
    Permission --> AccountSrv
    Permission --> UserSrv
    Permission --> SchoolSrv
    Permission --> JobSrv
    Permission --> MemberSrv
    Permission --> LogSrv
    Permission --> PackageSrv
    Permission --> TeamSrv
    Permission --> InviteSrv
    Permission --> ProfileSrv
    Permission --> MessageSrv
    Permission --> ConfigSrv
    Permission --> FileSrv
    JobSrv --> DefaultDb
    LogSrv --> DefaultDb
    PackageSrv --> Storage
    FileSrv --> Storage
    SchoolSrv --> Cache
    LogSrv --> Cache
    ConfigSrv --> Cache
```

**图表来源**
- [urls.py:10-72](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L10-L72)
- [useradmin/views.py:1-60](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L1-L60)
- [packages/views.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L1-L90)
- [sysconfig/views.py:1-45](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L1-L45)

## 各模块接口说明

以下接口均以 `https://{host}/api/...` 的形式理解。URL 模式中的 `<int:cid>` 表示正整数比赛 ID，`<int:pk>` 表示正整数资源 ID。

### 健康检查：`GET /api/health`

健康检查不要求认证，返回服务名称与依赖检查结果。

| 项目 | 说明 |
|---|---|
| 方法 | `GET` |
| URL | `/api/health` |
| 认证 | 不需要 |
| 权限 | 无 |
| 查询参数 | 无 |
| 成功状态码 | 200（数据库正常）；若 `database` 不是 `ok`，返回 503 |

#### 请求 Schema

无需请求体。

#### 响应 Schema

```json
{
  "status": "ok",
  "service": "gipfel",
  "checks": {
    "database": "ok",
    "jobs": {
      "pending": 0
    }
  }
}
```

| 字段 | 类型 | 含义 |
|---|---|---|
| `status` | 字符串 | `ok` 或 `error` |
| `service` | 字符串 | 固定为 `gipfel` |
| `checks.database` | 字符串 | 执行 `SELECT 1` 的结果标识，可能为 `ok` 或 `error` |
| `checks.jobs.pending` | 整数或 `null` | 数据库中等待中或运行中的任务数；查询失败时为 `null` |

**小节来源**
- [urls.py:10-33](file://BusinessCompetitionManagerWeb/BusinessCompetitionManagerWeb/urls.py#L10-L33)

### 用户管理：`users`

模块路由位于 `apps.global_.useradmin`，仅系统超级管理员可读写。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/users` | 仅系统超级管理员 | 分页列出用户及有效身份概要 |
| `POST` | `/api/users` | 仅系统超级管理员 | 新建用户账号 |
| `GET` | `/api/users/<pk>` | 仅系统超级管理员 | 获取用户详情 |
| `PATCH` | `/api/users/<pk>` | 仅系统超级管理员 | 修改用户属性 |
| `DELETE` | `/api/users/<pk>` | 仅系统超级管理员 | 删除用户 |
| `POST` | `/api/users/<pk>/password` | 仅系统超级管理员 | 重置密码并强制顶号 |

#### GET `/api/users`

| 查询参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `page` | 整数 | 否 | 页码，最小值为 1，默认 1 |
| `pageSize` | 整数 | 否 | 每页数量，范围 1–100，默认 20 |
| `q` | 字符串 | 否 | 模糊搜索用户名、显示名或邮箱 |

| 响应字段 | 类型 | 说明 |
|---|---|---|
| `items` | 对象数组 | 用户列表项 |
| `total` | 整数 | 满足条件的用户总数 |
| `page` | 整数 | 当前页码 |
| `pageSize` | 整数 | 当前页大小 |

单个用户对象的字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 账号主键 |
| `username` | 字符串 | 用户名 |
| `displayName` | 字符串 | 显示名 |
| `email` | 字符串或 `null` | 邮箱 |
| `school` | 对象或 `null` | `{ id, name }` |
| `isSuperuser` | 布尔值 | 是否为超级管理员 |
| `isActive` | 布尔值 | 是否启用 |
| `createdAt` | ISO 时间戳 | 注册时间 |
| `memberships` | 对象数组 | 有效身份列表，包含 `competitionId`、`identity`、`managedCompanies` |

#### POST `/api/users`

请求体关键字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `username` | 字符串 | 是 | 最长 150 个字符 |
| `password` | 字符串 | 是 | 8–128 位；另有系统密码强度规则 |
| `displayName` | 字符串 | 是 | 最长 100 个字符 |
| `email` | 字符串或 `null` | 否 | 合法邮箱，全局唯一 |
| `schoolId` | 整数或空 | 否 | 关联学校；无效 schoolId 报 400 |
| `isSuperuser` | 布尔值或空 | 否 | 同时设置 `is_staff`；默认关闭 |

成功返回 201 及序列化后的用户对象。

#### PATCH `/api/users/<pk>`

可选字段包括 `displayName`、`email`、`schoolId`、`isActive`、`isSuperuser`。写保护规则：

- 不允许取消最后一个活跃超级管理员；
- 不允许停用最后一个活跃超级管理员；
- 降级或停用时，调用 `bump_token_version()` 使该账号已有 JWT 全部失效。

#### DELETE `/api/users/<pk>`

删除保护：

- 不能删除最后一个超级管理员；
- 不能删除当前登录账号。

成功返回 `{ ok: true }`。

#### POST `/api/users/<pk>/password`

请求体字段 `password` 同样受 8–128 位和系统密码强度规则约束。成功后重置密码并顶号，返回：

```json
{ "ok": true, "message": "密码已重置" }
```

**小节来源**
- [useradmin/urls.py:1-20](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/urls.py#L1-L20)
- [useradmin/views.py:1-60](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L1-L60)
- [useradmin/views.py:90-160](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L90-L160)
- [useradmin/views.py:200-310](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L200-L310)
- [useradmin/serializers.py:1-72](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/serializers.py#L1-L72)

### 学校：`schools`

学校是公开读写的组织主数据，但所有写操作必须由系统超级管理员发起。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/schools` | 所有人 | 最多返回 200 条；支持 `q` 模糊查询 |
| `POST` | `/api/schools` | 仅系统超级管理员 | 新增学校 |
| `GET` | `/api/schools/<pk>` | 所有人 | 查看学校 |
| `PATCH` | `/api/schools/<pk>` | 仅系统超级管理员 | 修改学校名称或地区 |
| `DELETE` | `/api/schools/<pk>` | 仅系统超级管理员 | 删除学校；关联用户 `school` 置空 |

#### GET 查询参数

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `q` | 字符串 | 否 | 按名称模糊查找 |

#### 请求体字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | 字符串 | 是 | 非空且最长 120 个字符 |
| `region` | 字符串 | 否 | 地区信息 |

#### 响应 Schema

```json
{
  "id": 1,
  "name": "示例学校",
  "region": "华东"
}
```

#### 缓存策略

当不带 `q` 且不在测试环境时，全量结果以 `schools:all:v1` 为 key 缓存 30 秒；任何创建、更新或删除都会刷新该缓存。

**小节来源**
- [schools/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/schools/urls.py#L1-L8)
- [schools/views.py:1-105](file://BusinessCompetitionManagerWeb/apps/global_/schools/views.py#L1-L105)

### 后台作业：`jobs`

作业接口属于指定比赛，仅能由可管理该比赛的超管身份发起，返回列表与单个任务状态。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/competitions/<cid>/jobs` | 仅系统超级管理员 | 最近 20 条作业 |
| `POST` | `/api/competitions/<cid>/jobs` | 仅系统超级管理员 | 提交后台作业 |
| `GET` | `/api/competitions/<cid>/jobs/<pk>` | 仅系统超级管理员 | 轮询单个作业 |

#### POST 请求体

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `kind` | 字符串 | 是 | 作业类型，服务端转为大写 |
| `payload` | 对象或空 | 否 | 传入时必须为对象，否则报错 |

#### 成功响应

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 作业主键 |
| `competitionId` | 整数 | 所属比赛 |
| `kind` | 字符串 | 作业类型 |
| `status` | 字符串 | 作业状态 |
| `result` | 对象或 `null` | 成功时携带结果 |
| `errorMessage` | 字符串或 `null` | 失败原因 |
| `startedAt` | 字符串或 `null` | 开始时间 |
| `finishedAt` | 字符串或 `null` | 结束时间 |
| `createdAt` | 字符串 | 创建时间 |

**注意**：`GET /api/competitions/<cid>/jobs` 只返回列表；`GET .../jobs/<pk>` 才能获取完整进度对象。

**小节来源**
- [jobs/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/jobs/urls.py#L1-L8)
- [jobs/views.py:1-57](file://BusinessCompetitionManagerWeb/apps/global_/jobs/views.py#L1-L57)

### 成员身份：`memberships`

`memberships` 管理“用户 + 比赛”的有效身份及公司管辖范围。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/competitions/<cid>/members` | 仅系统超级管理员 | 列出该比赛的全部有效成员 |
| `POST` | `/api/competitions/<cid>/members` | 仅系统超级管理员 | 分配或调整身份与公司管辖范围 |
| `PATCH` | `/api/competitions/<cid>/members/<mid>` | 仅系统超级管理员 | 修改身份、所辖公司和启用状态 |

#### GET 响应 Schema

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 成员记录主键 |
| `userId` | 整数 | 用户主键 |
| `username` | 字符串 | 用户名 |
| `displayName` | 字符串 | 显示名 |
| `identity` | 字符串 | 角色标识 |
| `identityLabel` | 字符串 | 角色中文标签 |
| `managedCompanies` | 整数数组 | 管辖的公司编号 |
| `isActive` | 布尔值 | 是否有效 |

#### POST 请求体

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `username` | 字符串 | 是 | 用户必须存在 |
| `identity` | 字符串 | 是 | 必须是枚举中的合法身份 |
| `managedCompanies` | 整数数组 | 否 | 管辖公司列表 |

#### PATCH 请求体

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `identity` | 字符串 | 否 | 更新身份 |
| `managedCompanies` | 整数数组 | 否 | 更新管辖公司 |
| `isActive` | 布尔值或字符串 | 否 | 表单提交的 `'false'` 也会被识别为停用 |

**小节来源**
- [memberships/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/memberships/urls.py#L1-L8)
- [memberships/views.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/memberships/views.py#L1-L86)

### 网络日志：`logs`

网络日志只增不改，导出动作本身也会被计入日志。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/logs/network` | 仅系统超级管理员 | 分页查询网络日志 |
| `GET` | `/api/logs/devices` | 仅系统超级管理员 | 设备列表 |
| `POST` | `/api/logs/network/export` | 仅系统超级管理员 | 导出网络日志 JSON |

#### GET 查询参数

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `userId` | 整数 | 否 | 按用户过滤 |
| `competitionId` | 整数 | 否 | 按比赛过滤 |
| `deviceId` | 整数 | 否 | 按设备过滤 |
| `traceId` | 字符串 | 否 | 按追踪 ID 过滤 |
| `status` | 整数 | 否 | HTTP 状态码 |
| `method` | 字符串 | 否 | HTTP 方法，不区分大小写 |
| `path` | 字符串 | 否 | 子串匹配 |
| `from` | 时间戳 | 否 | 大于等于发生时间 |
| `to` | 时间戳 | 否 | 小于等于发生时间 |
| `limit` | 整数 | 否 | 默认 50，上限 200 |
| `offset` | 整数 | 否 | 默认 0，必须非负 |

#### GET 响应 Schema

| 字段 | 类型 | 说明 |
|---|---|---|
| `items` | 对象数组 | 日志记录 |
| `total` | 整数 | 满足查询条件且已被缓存复用的计数 |

单条日志关键字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 记录主键 |
| `traceId` | 字符串 | 追踪 ID |
| `occurredAt` | 字符串 | 发生时间 |
| `method` | 字符串 | HTTP 方法 |
| `path` | 字符串 | 请求路径 |
| `query` | 字符串 | 查询片段 |
| `status` | 整数 | HTTP 状态 |
| `durationMs` | 整数 | 耗时毫秒 |
| `ip` | 字符串 | 客户端 IP |
| `userId` | 整数或 `null` | 用户主键 |
| `username` | 字符串或 `null` | 用户名 |
| `competitionId` | 整数或 `null` | 所属比赛 |
| `deviceSnapshot` | 对象 | 本地化设备快照 |
| `payloadDigest` | 字符串或 `null` | 请求负载摘要 |
| `responseDigest` | 字符串或 `null` | 响应摘要 |

#### GET `/api/logs/devices`

| 查询参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `userId` | 整数 | 否 | 按用户过滤，最多返回 200 条 |

| 响应字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 设备主键 |
| `userId` | 整数 | 用户主键 |
| `username` | 字符串 | 用户名 |
| `os` | 字符串 | 操作系统 |
| `browser` | 字符串 | 浏览器 |
| `screen` | 字符串 | 屏幕分辨率 |
| `ip` | 字符串 | IP |
| `ua` | 字符串 | 原始 User-Agent |
| `firstLoginAt` | 字符串 | 首次登录时间 |
| `lastLoginAt` | 字符串 | 最近登录时间 |

#### POST 导出

请求体支持 `ids`：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `ids` | 整数数组 | 否 | 按主键导出，最多取前 1000 条；未传则按时间倒序取 1000 条 |

响应直接返回 `{ items: [...] }`，内容近似查询结果，但不返回查询级联计数。

**小节来源**
- [logs/urls.py:1-9](file://BusinessCompetitionManagerWeb/apps/global_/logs/urls.py#L1-L9)
- [logs/views.py:1-146](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L1-L146)

### 比赛包：`packages`

比赛包涉及上传、异步导入、历史列表与规则变更审批。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `POST` | `/api/competitions/<cid>/package` | 仅系统或比赛超管 | 上传 `.zip` 包 |
| `GET` | `/api/competitions/<cid>/packages` | 仅系统或比赛超管 | 导入历史 |
| `GET` | `/api/competitions/<cid>/package-requests` | 仅系统或比赛超管 | 变更申请列表 |
| `POST` | `/api/competitions/<cid>/package-requests/<pk>/approve` | 仅系统或比赛超管 | 批准并进入冻结窗口 |
| `POST` | `/api/competitions/<cid>/package-requests/<pk>/reject` | 仅系统或比赛超管 | 拒绝并释放等待 |
| `GET` | `/api/competitions/<cid>/contract-types` | 已认证用户 | 合同类型及 schema |
| `GET` | `/api/competitions/<cid>/industries` | 已认证用户 | 已导入的产业插件 |
| `GET` | `/api/plugins` | 仅系统超级管理员 | 插件注册表 |

#### POST 上传包

| 表单字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `file` | 二进制 | 是 | 必须是 `.zip` |
| `async` | 字符串 | 否 | `1`、`true`、`yes` 表示改为后台导入 |
| `reason` | 字符串 | 否 | 变更原因 |

##### 同步导入流程

```mermaid
flowchart TD
    Start(["接收上传"]) --> HasFile{"是否提供 file?"}
    HasFile -->|否| Missing["返回 400：缺少上传文件"]
    HasFile -->|是| IsZip{"扩展名是否为 .zip?"}
    IsZip -->|否| BadType["返回 400：必须为 zip"]
    IsZip -->|是| Closed{"比赛是否已结束？"}
    Closed -->|是| Conflict["返回 409：已结束不允许导入"]
    Closed -->|否| Active{"是否在报名/进行中或结算中？"}
    Active -->|是| Frozen{"规则是否已在冻结窗口？"}
    Frozen -->|是| Busy["返回 423：规则变更正在执行"]
    Frozen -->|否| Pending["暂存包并提交变更申请<br/>返回 202"]
    Active -->|否| Import["执行导入"]
    Import --> Success["返回 201：包信息"]
    Import --> Fail["返回 422：导入报告"]
```

##### 响应模型

同步导入成功：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 包主键 |
| `fileName` | 字符串 | 文件名 |
| `sha256` | 字符串 | 文件摘要 |
| `status` | 字符串 | 导入状态 |
| `report` | 字符串 | 导入报告 |
| `createdBy` | 整数 | 上传人 |
| `createdByUsername` | 字符串 | 上传用户名 |
| `createdAt` | 字符串 | 创建时间 |

异步返回 202 并包含作业对象。比赛中途上传失败或触发审批时，返回 202 及变更申请对象。

#### PATCH/PUT 审批

批准时服务端：

1. 锁定变更申请和比赛记录；
2. 校验状态必须为待处理；
3. 确保当前没有活动中的冻结窗口；
4. 把比赛标记为规则冻结，写入冻结时间；
5. 把申请状态改为已批准；
6. 入队 `PACKAGE_CHANGE_IMPORT` 作业。

拒绝时：

- 把申请改为已拒绝，记录审核人和备注；
- 尽力删除暂存文件；
- 不会因删除失败中断响应。

#### 插件注册表

| 查询参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `competitionId` 或 `cid` | 整数 | 否 | 过滤该比赛导入过的插件 |
| `kind` | 字符串 | 否 | 插件类别，不区分大小写 |

结果最多 200 条，并缓存 15 秒。单个插件对象包含 `id`、`kind`、`key`、`name`、`version`、`sha256`、`fileName`、`numberPrefix`、上传者信息与创建时间。

**小节来源**
- [packages/urls.py:1-16](file://BusinessCompetitionManagerWeb/apps/global_/packages/urls.py#L1-L16)
- [packages/views.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L1-L90)
- [packages/views.py:90-160](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L90-L160)
- [packages/views.py:200-334](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L200-L334)

### 队伍：`teams`

队伍接口负责建队、入队代码、行业志愿与管理员调整。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/competitions/<cid>/teams` | 已认证用户 | 本比赛队伍列表 |
| `POST` | `/api/competitions/<cid>/teams` | 已认证用户 | 队长创建队伍 |
| `GET` | `/api/competitions/<cid>/teams/<tid>` | 已认证用户 | 查看队伍 |
| `POST` | `/api/competitions/<cid>/teams/<tid>/join-codes` | 已认证用户 | 队长生成入队码 |
| `POST` | `/api/competitions/<cid>/teams/join` | 已认证用户 | 凭入队码加入队伍 |
| `PATCH` | `/api/competitions/<cid>/teams/<tid>/industry` | 已认证用户 | 管理员最终确定行业 |
| `POST` | `/api/competitions/<cid>/teams/<tid>/company` | 仅系统超级管理员 | 队伍公司指派 |

#### GET 队伍列表

只有系统超级管理员或拥有本比赛有效身份的用户可查看；失败返回 403。

#### POST 创建队伍

| 请求字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `name` | 字符串 | 是 | 队伍名称必填且唯一 |
| `industryChoice` | 字符串数组 | 否 | 首选行业 |
| `industryAdjustAccepted` | 字符串数组 | 否 | 接受调剂的行业 |

前置检查：

- 必须先有有效成员身份；
- 已停用成员身份会得到明确提示；
- 同一用户在同一比赛中只能有一支队伍；
- 同名队伍冲突会返回 400；
- 内部使用数据库事务锁住成员行，串行化并发请求。

#### POST 生成入队代码

| 请求字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `maxUses` | 整数 | 否 | 可用次数，最小 1；默认 1 |

返回 8 位随机码、过期时间和使用统计。过期时间为创建时间加 7 天。非超管用户仍需具备本比赛有效身份。

#### 队伍对象 Schema

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 队伍主键 |
| `competitionId` | 整数 | 所属比赛 |
| `name` | 字符串 | 队伍名称 |
| `captainId` | 整数 | 队长用户主键 |
| `captainName` | 字符串 | 队长用户名 |
| `industryChoice` | 字符串数组 | 首选行业 |
| `industryAdjustAccepted` | 字符串数组 | 接受调剂行业 |
| `industryFinal` | 字符串 | 管理员最终行业 |
| `companyId` | 整数或 `null` | 已分配公司主键 |
| `companyName` | 字符串 | 公司名 |
| `members` | 对象数组 | 队员列表 |
| `createdAt` | 字符串 | 创建时间 |

#### POST 公司指派

系统超级管理员可结合产业选项和公司名完成队伍与公司的映射。该接口用于队伍维护场景，不属于普通参赛者入口。

**小节来源**
- [teams/urls.py:1-14](file://BusinessCompetitionManagerWeb/apps/global_/teams/urls.py#L1-L14)
- [teams/views.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L1-L90)
- [teams/views.py:140-200](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L140-L200)

### 邀请码：`invites`

激活码用于批量发放比赛身份。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/competitions/<cid>/invites` | 仅系统或比赛超管 | 查看该比赛邀请码列表 |
| `POST` | `/api/competitions/<cid>/invites` | 仅系统或比赛超管 | 生成邀请码 |
| `POST` | `/api/invites/redeem` | 已认证用户 | 凭码加入比赛 |

#### POST 生成邀请码

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `identity` | 字符串 | 否 | 默认玩家身份；必须是合法身份 |
| `validDays` | 整数 | 否 | 有效天数，最小 1，默认 30 |
| `maxUses` | 整数 | 否 | 最大使用次数，最小 1，默认 1 |
| `note` | 字符串 | 否 | 备注 |

#### POST 兑换

兑换过程严格串行：

1. 查找并使用 `select_for_update` 锁定邀请记录；
2. 校验邀请码有效且未过期；
3. 同一个用户重复兑换返回 400；
4. 同一个用户对同一场比赛只能激活一次；
5. 创建有效成员身份并记录纪念票；
6. 增加使用计数。

成功返回：

| 字段 | 类型 | 说明 |
|---|---|---|
| `competitionId` | 整数 | 比赛主键 |
| `competitionName` | 字符串 | 比赛名称 |
| `identity` | 字符串 | 获得身份 |
| `identityLabel` | 字符串 | 身份中文标签 |
| `ticketNo` | 字符串 | 纪念票号 |

**小节来源**
- [invites/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/invites/urls.py#L1-L8)
- [invites/views.py:1-114](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py#L1-L114)

### 个人档案：`profiles`

个人档案面向已认证用户，提供奖项、纪念票与电子奖牌。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/me/awards` | 已认证用户 | 本人获奖记录 |
| `GET` | `/api/me/tickets` | 已认证用户 | 本人纪念票 |
| `GET` | `/api/me/medals` | 已认证用户 | 全部可展示奖牌 |
| `GET` | `/api/me/medals/<mid>` | 已认证用户 | 在线查看单个奖牌 |
| `POST` | `/api/medals` | 仅系统超级管理员 | 奖牌资产增改 |

#### GET `/api/me/awards`

返回真正获得奖项的记录，排除空奖项名称。每个奖项对象包含：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 奖项主键 |
| `competitionId` | 整数 | 比赛主键 |
| `competitionName` | 字符串 | 比赛名称 |
| `teamName` | 字符串 | 队伍名 |
| `awardName` | 字符串 | 奖项名 |
| `awardKind` | 字符串 | 个人或集体 |
| `awardKindLabel` | 字符串 | 中文分类 |
| `rank` | 整数 | 名次 |
| `awardLevel` | 字符串 | 奖牌等级 |
| `score` | 数值 | 分数 |
| `medalId` | 整数或 `null` | 关联奖牌 |
| `medalName` | 字符串或 `null` | 奖牌展示名 |
| `detail` | 字符串 | 详情 |
| `createdAt` | 字符串 | 创建时间 |

#### GET `/api/me/tickets`

返回有效成员对应的纪念票，优先使用加入时定格的快照；旧数据按会员信息和比赛信息补齐。

#### POST `/api/medals`

用于系统超级管理员设置奖牌资产，字段包括：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `awardLevel` | 字符串 | 是 | 作为幂等键 |
| `displayName` | 字符串 | 否 | 奖牌显示名 |
| `displayAsset` | 字符串 | 否 | 奖牌资源 |
| `meta` | 对象 | 否 | 扩展元数据 |

成功返回 201 和奖牌对象。

**小节来源**
- [profiles/urls.py:1-11](file://BusinessCompetitionManagerWeb/apps/global_/profiles/urls.py#L1-L11)
- [profiles/views.py:1-140](file://BusinessCompetitionManagerWeb/apps/global_/profiles/views.py#L1-L140)

### 站内信：`messages`

站内信独立于比赛，当前只保留阅读历史，发送功能被关闭。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/messages` | 已认证用户 | 我的收件箱 |
| `POST` | `/api/messages/read` | 已认证用户 | 标记某条站内信为已读 |
| `POST` | `/api/messages/read-all` | 已认证用户 | 全部已读 |
| `GET` | `/api/messages/sent` | 已认证用户 | 我发送的历史消息 |
| `POST` | `/api/messages/send` | 已认证用户 | 返回 403，发送功能已关闭 |
| `GET` | `/api/messages/address-book` | 已认证用户 | 通讯录候选 |
| `GET` | `/api/messages/<pk>/read` | 已认证用户 | 针对收件人记录的标记已读接口 |

#### GET 收件箱

| 查询参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `unread` | 字符串 | 否 | 传入 `1` 只显示未读 |
| `kind` | 字符串 | 否 | 消息类型，不区分大小写 |
| `limit` | 整数 | 否 | 默认 50，限制在 1–200 |
| `offset` | 整数 | 否 | 默认 0，必须非负 |

| 响应字段 | 类型 | 说明 |
|---|---|---|
| `total` | 整数 | 符合条件总数 |
| `unread` | 整数 | 未读数量 |
| `items` | 对象数组 | 收件箱条目 |

单个条目额外包含 `recipientId`，可通过该值调用单条已读接口。

#### POST 全部已读

返回：

```json
{ "ok": true, "updated": 实际更新的收件记录数 }
```

#### GET 通讯录

系统超级管理员可以看到所有比赛和全部活跃用户；普通用户只能看到自己参与的比赛，以及同比赛内的活跃用户集合（包含自己）。结果形如：

```json
{
  "competitions": [{ "id": 1, "name": "...", "memberCount": 0 }],
  "users": [{ "id": 1, "username": "...", "displayName": "..." }]
}
```

**小节来源**
- [messages/urls.py:1-12](file://BusinessCompetitionManagerWeb/apps/global_/messages/urls.py#L1-L12)
- [messages/views.py:1-165](file://BusinessCompetitionManagerWeb/apps/global_/messages/views.py#L1-L165)

### 系统设置：`system`

限流和网络日志开关均由系统超级管理员管理。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `GET` | `/api/system/rate-limit` | 仅系统超级管理员 | 读取配置和限流统计 |
| `PUT` | `/api/system/rate-limit` | 仅系统超级管理员 | 保存完整限流配置 |
| `POST` | `/api/system/rate-limit/reset` | 仅系统超级管理员 | 恢复默认配置 |
| `DELETE` | `/api/system/rate-limit/records` | 仅系统超级管理员 | 清空限流记录并失效配置缓存 |
| `GET` | `/api/system/network-log` | 仅系统超级管理员 | 查询网络日志开关 |
| `PUT` | `/api/system/network-log` | 仅系统超级管理员 | 打开或关闭网络日志 |

#### GET `/api/system/rate-limit`

| 响应字段 | 类型 | 说明 |
|---|---|---|
| `config` | 对象 | 当前生效的配置 |
| `stats.throttleRecords` | 整数 | 请求限流与登录失败限流记录总数 |
| `stats.activeLocks` | 整数 | 仍有效的锁记录数 |

#### PUT 网络日志开关

请求体：

```json
{ "networkLogEnabled": true }
```

参数必须为布尔值，否则返回 400。成功返回相同键的新值。关闭后中间件不再写入 `NetworkLog`，历史数据仍然可查。

#### DELETE 清空记录

| 响应字段 | 类型 | 说明 |
|---|---|---|
| `cleared` | 整数 | RequestThrottle 与 LoginThrottle 合计删除数 |
| `ok` | 布尔值 | 操作标识 |

**小节来源**
- [sysconfig/urls.py:1-12](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/urls.py#L1-L12)
- [sysconfig/views.py:1-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L1-L85)

### 文件服务：`files`

文件服务统一落盘到 `MEDIA_ROOT`，对外访问路径为 `/api/files/view/<相对路径>`。

| 方法 | URL 模式 | 权限 | 说明 |
|---|---|---|---|
| `POST` | `/api/files/upload` | 已认证用户 | 通用文件上传 |
| `GET` | `/api/files/view/<name>` | 已认证用户 | 读取白名单目录中的文件 |
| `GET` | `/api/competitions/<cid>/files/map-background` | 已认证用户 | 读取地图背景 |
| `POST` | `/api/competitions/<cid>/files/map-background` | 已认证用户 | 上传或替换地图背景 |
| `PATCH` | `/api/competitions/<cid>/files/map-background` | 已认证用户 | 只更新坐标变换 |
| `DELETE` | `/api/competitions/<cid>/files/map-background` | 已认证用户 | 删除地图背景和磁盘文件 |
| `POST` | `/api/messages/upload-image` | 已认证用户 | 站内信图片上传 |

#### 通用上传

| 表单字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `file` | 二进制 | 是 | 受扩展名白名单和 100MB 限制 |

允许的扩展名包括 png、jpg、jpeg、gif、webp、pdf、xlsx、csv、zip、txt、md。成功返回 201：

| 字段 | 类型 | 说明 |
|---|---|---|
| `url` | 字符串 | 可直接访问的文件 URL |
| `fileName` | 字符串 | 原始文件名 |
| `size` | 整数 | 字节数 |
| `contentType` | 字符串 | Content-Type |
| `uploadedAt` | 字符串 | 上传时间 |

#### 文件读取安全策略

读取行为不是简单的路径转发，而是经过安全检查：

1. 目标必须是 `MEDIA_ROOT` 下的真实文件；
2. 相对于 `MEDIA_ROOT` 的路径必须以白名单前缀开头；
3. 白名单目录为 `uploads/`、`map_backgrounds/`、`messages/`；
4. `plugins/`、`packages/` 等非白名单路径一律返回 404；
5. 防止路径穿越。

#### 地图背景

读取需要 `can_read_competition`；写入需要 `can_manage_competition`。POST 支持的图像格式为 png、jpg、jpeg、gif、webp；还支持 transform 参数：

| transform 字段 | 类型 | 默认值 | 说明 |
|---|---|---|---|
| `scale` | 浮点数 | 1 | 缩放比例 |
| `x` | 浮点数 | 0 | 水平偏移 |
| `y` | 浮点数 | 0 | 垂直偏移 |

transform 支持直接传 JSON 对象或 JSON 字符串；非法格式返回 400。

#### 站内信图片上传

站内信图片遵循独立的尺寸上限，由 `MESSAGE_IMAGE_MAX_BYTES` 控制，避免富文本内嵌大图导致响应膨胀。

**小节来源**
- [files/urls.py:1-20](file://BusinessCompetitionManagerWeb/apps/global_/files/urls.py#L1-L20)
- [files/views.py:1-120](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L1-L120)
- [files/views.py:120-200](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L120-L200)

## 依赖关系分析

全局域接口之间的依赖集中在几个公共能力上：权限判断、比赛上下文、缓存、文件存储、默认数据库和后台作业服务。

```mermaid
graph LR
    Api["REST 接口"] --> Perm["IsSystemSuperAdmin / IsAuthenticated"]
    Api --> Comp["比赛模型"]
    Api --> Db["默认数据库"]
    Api --> Cache["缓存"]
    Api --> Store["MEDIA_ROOT 文件系统"]
    Api --> Job["后台作业服务"]

    Packages --> Job
    Jobs --> Db
    Logs --> Db
    Files --> Store
    Schools --> Cache
    Config --> Cache
    Accounts --> Store
    Memberships --> Comp
    Teams --> Comp
    Teams --> Membership
    Invites --> Membership
```

**图表来源**
- [common/permissions.py:1-38](file://BusinessCompetitionManagerWeb/apps/common/permissions.py#L1-L38)
- [packages/views.py:1-90](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L1-L90)
- [logs/views.py:1-60](file://BusinessCompetitionManagerWeb/apps/global_/logs/views.py#L1-L60)
- [sysconfig/views.py:1-85](file://BusinessCompetitionManagerWeb/apps/global_/sysconfig/views.py#L1-L85)
- [files/views.py:1-120](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L1-L120)

关键依赖特征：

- 文件相关接口强依赖 `MEDIA_ROOT`；
- 网络日志和历史统计依赖默认数据库；
- 学校列表、网络日志总计数、插件注册表和限流配置使用缓存；
- 比赛包和规则变更通过后台作业服务解耦耗时流程；
- 队伍列表需要临时切换到比赛库查询公司名字，并在 `finally` 块中还原上下文；
- 成员管理和邀请兑换使用悲观锁串行化同一用户和同一邀请的并发请求。

**小节来源**
- [teams/views.py:90-140](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L90-L140)
- [invites/views.py:60-114](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py#L60-L114)
- [packages/views.py:200-334](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L200-L334)

## 性能考虑

以下为通用建议，不绑定特定源码行：

1. 分页参数应显式使用 `limit`/`offset`，不要依赖无限返回；多数接口已内置默认值和上限。
2. 网络日志查询会对筛选条件做 SHA-256 缓存 key 计算，10 秒内复用总数；大批量查询时应尽量稳定筛选维度。
3. 学校全量列表缓存 30 秒，适合频繁下拉选择；高并发写入场景下短暂不一致是可接受代价。
4. 插件注册表按比赛和 `kind` 组合缓存 15 秒。
5. 网络日志导出最多取 1000 条；如需更多记录，应分批按 `traceId`、时间范围或 `ids` 导出。
6. 地图背景、文件读取和登录接口都有扩展名、扩展目录和白名单校验，不建议绕过这些逻辑。
7. 后台导入和规则变更导入已入队；上传接口应在 `async=1` 模式下进行，避免同步建库和迁移拖住请求线程。

## 故障排查指南

| 现象 | 可能原因 | 处理方式 |
|---|---|---|
| 登录返回 429 并带 `Retry-After` | 用户名加 IP 组合失败次数超限 | 等待锁定时间结束后重试，或更换 IP |
| 用户管理报“不能删除最后一个超级管理员” | 当前是唯一活跃超级管理员 | 先创建并启用第二个超级管理员 |
| 修改用户报“不能停用最后一个超级管理员” | 禁用后将使无人可用 | 取消停用，或同时启用其他超级管理员 |
| 用户重置密码后页面立即退出登录 | `tokenVersion` 自增，旧 JWT 失效 | 使用新刷新令牌重新登录 |
| 学校创建报“名称已存在” | 名称唯一约束 | 修改名称或合并重复数据 |
| 网络日志查询返回 `limit/offset 必须是整数` | 查询参数不是数字 | 显式传递整数 |
| 网络日志导出为空 | 请求未传 `ids` 且近期无日志 | 先确认网络日志开关是否开启 |
| 地图背景上传返回格式错误 | transform 字段不是合法的 scale/x/y 对象 | 使用 JSON 对象，或传可解析的 JSON 字符串 |
| 文件读取返回“文件不存在” | 路径不在白名单目录或路径穿越被拦截 | 仅读取 `/api/files/upload` 返回的 URL |
| 包上传返回 409 | 比赛已进入终局状态 | 停止继续上传；规则变更应在冻结窗口之外处理 |
| 包上传返回 423 | 已经有规则变更在导入 | 等待或拒绝待处理申请 |
| 包审批返回 409 | 申请已处理或当前已在冻结窗口 | 先检查变更列表状态和比赛冻结标志 |

诊断顺序建议：

1. 先看 `code` 与 `message`；
2. 再查看 `details` 字段；
3. 认证问题优先检查 JWT 是否还携带最新 `tv`；
4. 比赛相关权限失败时，检查是否存在有效成员身份；
5. 文件和问题优先核对存储目录和白名单；
6. 网络日志问题优先切换 `/api/system/network-log`，确认写入是否被关闭。

**小节来源**
- [accounts/views.py:80-160](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L80-L160)
- [useradmin/views.py:200-310](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L200-L310)
- [files/views.py:100-200](file://BusinessCompetitionManagerWeb/apps/global_/files/views.py#L100-L200)
- [packages/views.py:90-160](file://BusinessCompetitionManagerWeb/apps/global_/packages/views.py#L90-L160)

## 结论

全局域 REST API 的核心目标是把多比赛系统的底层支撑能力抽象成统一的 `/api` 前缀资源。它通过三层机制完成安全治理：HTTP 认证、细粒度权限类与比赛上下文检查；并通过缓存、分页、白名单、锁和后台作业等机制控制性能和一致性。

对外契约的关键要点是：

- 所有业务错误统一为 `{ code, message, details }`；
- 面向用户的 `message` 始终为中文；
- 敏感管理接口集中在 `IsSystemSuperAdmin`；
- 涉及下载、导入、审批和账号生命周期的接口都必须配合权限和状态检查；
- 健康检查同时汇报数据库和后台作业队列的可观测性。

在实际对接时，建议从 `/api/health` 和健康响应结构入手，再按用户、学校、成员、包、队伍、邀请、档案、站内信、系统设置和文件的顺序逐步集成，避免跨越比赛上下文直接操作比赛库。