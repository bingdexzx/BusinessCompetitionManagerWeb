# 账号与组织管理 API

<cite>
**本文引用的文件**
- [useradmin/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/urls.py)
- [useradmin/views.py](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py)
- [useradmin/serializers.py](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/serializers.py)
- [accounts/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/urls.py)
- [accounts/views.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py)
- [accounts/serializers.py](file://BusinessCompetitionManagerWeb/apps/global_/accounts/serializers.py)
- [schools/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/schools/urls.py)
- [schools/views.py](file://BusinessCompetitionManagerWeb/apps/global_/schools/views.py)
- [memberships/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/memberships/urls.py)
- [memberships/views.py](file://BusinessCompetitionManagerWeb/apps/global_/memberships/views.py)
- [memberships/models.py](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py)
- [teams/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/teams/urls.py)
- [teams/views.py](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py)
- [teams/models.py](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py)
- [invites/urls.py](file://BusinessCompetitionManagerWeb/apps/global_/invites/urls.py)
- [invites/views.py](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py)
</cite>

## 目录

1. [接口总览](#接口总览)
2. [认证与会话](#认证与会话)
3. [用户管理：`users`](#用户管理users)
4. [学校管理：`schools`](#学校管理schools)
5. [比赛成员身份：`memberships`](#比赛成员身份memberships)
6. [队伍与组队码：`teams`](#队伍与组队码teams)
7. [激活码：`invites`](#激活码invites)
8. [错误码约定](#错误码约定)
9. [权限与安全注意事项](#权限与安全注意事项)
10. [常见问题排查](#常见问题排查)
11. [附录：端到端流程示意](#附录端到端流程示意)

## 接口总览

本模块提供「账号、组织、身份、队伍与邀请」相关的全局 REST 能力，统一以 `/api` 为前缀。所有接口由 Django 根路由加载到全局域 `apps.global_.*` 子应用；URL 定义中的路径是相对路径，不包含前导斜杠或 `/api`。

| 模块 | 基础 URL | 认证要求 | 说明 |
|---|---|---|---|
| 用户管理 | `/api/users*` | 系统超级管理员 | 账号列表、新建、详情、修改、删除、重置密码并顶号 |
| 登录注册 | `/api/auth/*`、`/api/me`、`/api/version` | 公开或已认证 | 注册、登录（含设备登记）、刷新令牌、个人信息 |
| 学校 | `/api/schools`、`/api/schools/<int:pk>` | 读取公开；写操作需系统超级管理员 | 学校主数据 |
| 比赛成员 | `/api/competitions/<int:cid>/members*` | 系统超级管理员 | 查看/指派比赛内身份及所辖公司 |
| 队伍 | `/api/competitions/<int:cid>/teams*` | 已认证；写队依赖队长/管理员权限 | 建队、入队、生成入队码、调整产业、分配公司 |
| 激活码 | `/api/competitions/<int:cid>/invites`、`/api/invites/redeem` | 生成需系统或比赛超级管理员；兑换需已认证 | 生成激活码并凭激活码加入比赛并获得身份 |

对外错误响应使用统一结构，包含 `code`、`message`、`details` 三个字段，例如 `{ "code": 400, "message": "用户名必填", "details": "" }`。

```mermaid
graph TB
    subgraph 客户端
        FE["前端业务页面"]
        ADMIN["管理系统页面"]
    end

    subgraph API 网关
        PREFIX["/api 前缀路由"]
    end

    subgraph 账号子系统
        AUTH["账户视图<br/>登录/注册/刷新/Me"]
        USERADM["用户管理视图<br/>账号 CRUD + 重置密码"]
    end

    subgraph 组织资源
        SCHOOL["学校列表与详情"]
        COMPETITION["比赛上下文"]
        INVITE["激活码"]
    end

    subgraph 队伍关系
        MEMBERSHIP["成员身份"]
        TEAM["队伍、组队码"]
    end

    FE --> PREFIX
    ADMIN --> PREFIX
    PREFIX --> AUTH
    PREFIX --> USERADM
    PREFIX --> SCHOOL
    PREFIX --> COMPETITION
    PREFIX --> INVITE
    INVITE --> MEMBER ["创建成员身份"]
    MEMBER --> TEAM
    TEAM --> MEMBER
```

**图表来源**
- [useradmin/urls.py:1-20](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/urls.py#L1-L20)
- [accounts/urls.py:1-16](file://BusinessCompetitionManagerWeb/apps/global_/accounts/urls.py#L1-L16)
- [schools/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/schools/urls.py#L1-L8)
- [memberships/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/memberships/urls.py#L1-L8)
- [teams/urls.py:1-14](file://BusinessCompetitionManagerWeb/apps/global_/teams/urls.py#L1-L14)
- [invites/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/invites/urls.py#L1-L8)

**本节来源**
- [useradmin/urls.py:1-20](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/urls.py#L1-L20)
- [accounts/urls.py:1-16](file://BusinessCompetitionManagerWeb/apps/global_/accounts/urls.py#L1-L16)
- [schools/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/schools/urls.py#L1-L8)
- [teams/urls.py:1-14](file://BusinessCompetitionManagerWeb/apps/global_/teams/urls.py#L1-L14)
- [invites/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/invites/urls.py#L1-L8)

## 认证与会话

账号会话通过 JWT 维持，访问令牌与刷新令牌在登录时返回。`access` 用于受保护请求的授权头，`refresh` 可用于续期令牌。登录会登记设备，并且向访问令牌写入 `tv`（`token_version`）、`username`、`is_superuser`；密码修改、停用或取消超级管理员时会递增 `token_version`，使已签发令牌失效，客户端需要重新登录。

| 方法 | URL | 认证 | 用途 |
|---|---|---|---|
| POST | `/api/auth/register` | 允许匿名 | 注册新账号 |
| POST | `/api/auth/login` | 允许匿名 | 登录并返回 `access`、`refresh`、当前用户 |
| POST | `/api/auth/refresh` | 允许匿名 | 刷新访问令牌并进行 `token_version` 校验 |
| GET | `/api/me` | 已认证 | 获取当前用户 |
| PATCH | `/api/me` | 已认证 | 修改显示名、头像、邮箱、关联学校 |
| POST | `/api/auth/change-password` | 已认证 | 修改密码并令该账号所有已有令牌失效 |

`/api/auth/login` 在失败时会触发基于用户名和 IP 的限流：同一窗口失败次数过多将返回 `429`，并在响应头中携带 `Retry-After`。

`UserSerializer` 在用户对象上暴露基本信息、所在学校以及有效成员身份列表。成员身份序列化包括 `id`、`competitionName`、`competitionStatus`、`identity`、`identityLabel`、`managedCompanies` 等字段。

### 登录序列

```mermaid
sequenceDiagram
    participant Client as "客户端"
    participant Login as "LoginView"
    participant Throttle as "登录限流"
    participant UserDB as "用户表"
    participant Device as "设备快照"
    participant Token as "JWT"

    Client->>Login: POST /api/auth/login {username,password}
    Login->>Throttle: 检查失败锁定
    alt 已被锁定
        Throttle-->>Client: 429 Retry-After
    else 未锁定
        Login->>UserDB: 按用户名查用户并校验密码
        alt 用户不存在/密码错/被停用
            Login->>Throttle: 记录失败
            Login-->>Client: 401 用户名或密码错误
        else 登录成功
            Login->>Device: 登记或更新设备
            Login->>Token: 签发 access + refresh，写入 tokenVersion
            Login-->>Client: access, refresh, user
        end
    end
```

**图表来源**
- [accounts/views.py:59-133](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L59-L133)
- [accounts/serializers.py:1-127](file://BusinessCompetitionManagerWeb/apps/global_/accounts/serializers.py#L1-L127)

**本节来源**
- [accounts/views.py:59-160](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L59-L160)
- [accounts/serializers.py:20-127](file://BusinessCompetitionManagerWeb/apps/global_/accounts/serializers.py#L20-L127)

## 用户管理：`users`

`/api/users` 属于系统超级管理员专用模块，负责全局账号的查询、创建、查看详情、修改和删除；`POST /api/users/<int:pk>/password` 用于重置某用户密码并使该账号已签发令牌失效。

### GET `/api/users`

查询账号分页列表。参数均可为空时使用默认页大小：`page` 最小为 1，`pageSize` 取值范围从 1 到 100，默认 20；`q` 会对用户名、显示名和邮箱做不区分大小写的模糊搜索。

| 参数 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `page` | 整数 | 否 | 页码，至少为 1 |
| `pageSize` | 整数 | 否 | 每页条数，取值范围 1–100 |
| `q` | 字符串 | 否 | 对用户名、显示名、邮箱做模糊搜索 |

**响应数据结构**

| 字段 | 类型 | 说明 |
|---|---|---|
| `items` | 数组 | 账号项列表 |
| `total` | 整数 | 满足条件的总条数 |
| `page` | 整数 | 当前页码 |
| `pageSize` | 整数 | 当前页大小 |

每个账号项遵循以下形状：

| 字段 | 类型 | 是否只读 | 说明 |
|---|---|---|---|
| `id` | 整数 | 是 | 账号主键 |
| `username` | 字符串 | 是 | 用户名 |
| `displayName` | 字符串 | 否 | 显示名 |
| `email` | 字符串或 null | 否 | 邮箱，可空 |
| `school` | 对象或 null | 否 | `{ id, name }`，空时为 null |
| `isSuperuser` | 布尔值 | 否 | 是否超级管理员 |
| `isActive` | 布尔值 | 否 | 账号是否启用 |
| `createdAt` | 时间戳 | 是 | 注册时间 |
| `memberships` | 数组 | 否 | 有效成员身份概要 |

`memberships` 每项包含 `competitionId`、`identity`、`managedCompanies`。批量列出时采用预取结构避免 N+1 查询。

**请求示例**

```bash
curl -H "Authorization: Bearer <access>" \
     "https://example.com/api/users?page=1&pageSize=20&q=张三"
```

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 401 | 未携带有效令牌或令牌已失效 | 未认证或 `token_version` 不一致 |
| 403 | 无权执行此操作 | 调用者不是系统超级管理员 |
| 429 | 请求过于频繁 | 限流策略触发 |

### POST `/api/users`

新建账号。新增前先做用户名、密码、显示名、邮箱、学校、布尔字段的逐项校验。用户名长度上限为 150，显示名长度上限为 100，密码长度为 8–128 位并需通过服务器端的强度规则；邮箱为空时入库为 null，非空时需符合标准邮件格式且在全站唯一（忽略大小写）。

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `username` | 字符串 | 是 | 用户名，不含空白两端 |
| `password` | 字符串 | 是 | 密码，长度 8–128 |
| `displayName` | 字符串 | 是 | 真实显示名 |
| `email` | 字符串或 null | 否 | 可选邮箱 |
| `schoolId` | 整数或 null | 否 | 所属学校主键；无效学校视为错误 |
| `isSuperuser` | 布尔值 | 否 | 是否为超级管理员，未提供时默认为 false |

**响应数据结构**

返回完整账号对象，字段与 `GET` 项一致，HTTP 状态为 `201`。

**请求示例**

```bash
curl -X POST -H "Authorization: Bearer <access>" \
     -H "Content-Type: application/json" \
     --data '{
       "username": "zhangsan",
       "password": "DemoPassword123",
       "displayName": "张三",
       "email": "zhangsan@example.com",
       "schoolId": 2
     }' https://example.com/api/users
```

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 400 | 用户名必填 / 用户名最长 150 个字符 / 用户名已存在 | 输入不合法或冲突 |
| 400 | 密码长度需为 8-128 位 | 不符合长度限制 |
| 400 | 显示名必填 / 显示名最长 100 个字符 | 显示名校验失败 |
| 400 | 邮箱格式不正确 / 该邮箱已被使用 | 邮箱非法或与其他用户冲突 |
| 400 | 学校不存在 | `schoolId` 无效 |
| 400 | 是否超级管理员需为布尔值 | 布尔字段类型错误 |

### GET `/api/users/<int:pk>`

获取单个账号详情，返回字段与列表项相同，但不再走分页结构；找不到目标账号时返回 404。

**请求示例**

```bash
curl -H "Authorization: Bearer <access>" \
     https://example.com/api/users/7
```

### PATCH `/api/users/<int:pk>`

修改账号信息。支持修改显示名、邮箱、学校、启用状态和超级管理员标记。修改为超管时会将 `is_staff` 同步设置。

| 请求字段 | 类型 | 说明 |
|---|---|---|
| `displayName` | 字符串 | 非空，最长 100 |
| `email` | 字符串或 null | 空值清除邮箱；非空必须合法且唯一 |
| `schoolId` | 整数或 null | 有效主键可切换学校；null 或空清除 |
| `isActive` | 布尔值 | 控制账号启用 |
| `isSuperuser` | 布尔值 | 同时影响登录与管理权限 |

**安全性规则**

不允许把最后一个处于活跃状态的超级管理员降级或停用，否则返回相应中文提示。当用户被取消超级管理员或被停用时，调用方会触发 `token_version` 递增，已签发令牌立即失效。

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 404 | 用户不存在 | 主键无效 |
| 400 | 不能取消最后一个超级管理员 | 防误删最后超管 |
| 400 | 不能停用最后一个超级管理员 | 防误停用最后超管 |
| 400 | 显示名必填 / 显示名过长 | 显示名校验失败 |
| 400 | 邮箱格式不正确 / 该邮箱已被使用 | 邮箱不合法或与其余用户冲突 |
| 400 | 学校不存在 | `schoolId` 无效 |
| 400 | 是否启用需为布尔值 / 是否超级管理员需为布尔值 | 布尔字段类型错误 |

### DELETE `/api/users/<int:pk>`

删除账号有两条前置保护：

1. 不能删除最后一个系统超级管理员。
2. 不能删除当前正在操作的账号。

删除成功返回 `{ "ok": true }`，状态码为 `200`。

### POST `/api/users/<int:pk>/password`

管理员为用户重置密码。接收 `password` 字段，先做普通长度校验再调用统一密码规则；校验通过后写回密码，并调用 `bump_token_version()`，让该账号所有已有 `access` 与 `refresh` 立刻失效。

**请求示例**

```bash
curl -X POST -H "Authorization: Bearer <access>" \
     -H "Content-Type: application/json" \
     --data '{"password": "NewResetPassword123"}' \
     https://example.com/api/users/7/password
```

**响应**

成功时返回：

| 字段 | 类型 | 说明 |
|---|---|---|
| `ok` | 布尔值 | 始终为 true |
| `message` | 字符串 | 中文操作结果提示 |

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 404 | 用户不存在 | 目标账号主键不存在 |
| 400 | 密码必填 | 请求体缺少密码 |
| 400 | 密码长度需为 8-128 位 | 不符合长度限制 |
| 400 | 服务端密码强度规则拒绝 | 新密码不符合复杂策略 |

**本节来源**
- [useradmin/urls.py:1-20](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/urls.py#L1-L20)
- [useradmin/views.py:50-200](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L50-L200)
- [useradmin/views.py:200-310](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L200-L310)
- [useradmin/serializers.py:1-72](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/serializers.py#L1-L72)

## 学校管理：`schools`

学校是全球级组织主数据。读接口对所有人开放，写接口限定为系统超级管理员。删除学校不会删除关联账号，只会把用户表中的学校外键置空。

| 方法 | URL | 认证 | 行为 |
|---|---|---|---|
| GET | `/api/schools` | 公开 | 可选 `?q=` 搜索，最多返回 200 条 |
| POST | `/api/schools` | 系统超级管理员 | 新建学校 |
| GET | `/api/schools/<int:pk>` | 公开 | 读取一条学校 |
| PATCH | `/api/schools/<int:pk>` | 系统超级管理员 | 改名和修改地区 |
| DELETE | `/api/schools/<int:pk>` | 系统超级管理员 | 删除学校并清空列表缓存 |

### GET `/api/schools`

当没有搜索词时返回列表会被短期缓存；搜索请求跳过缓存并按名称做不区分大小写匹配。

| 参数 | 类型 | 说明 |
|---|---|---|
| `q` | 字符串 | 学校名称搜索关键字 |

**响应**

返回学校对象数组，每项包含：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 学校主键 |
| `name` | 字符串 | 清洗后的名称 |
| `region` | 字符串或空 | 地区信息 |

### POST `/api/schools`

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `name` | 字符串 | 是 | 去除首尾空白，最长 120 |
| `region` | 字符串 | 否 | 地区；写入前会清理两端空白 |

创建成功后返回同结构的学校对象，状态码为 `201`，并同时删除全局学校列表缓存。

### GET/PATCH/DELETE `/api/schools/<int:pk>`

单条详情同样直接按主键查找；缺失时返回 `404` 与 `学校不存在`。PATCH 会逐个合并提交字段，改名为空则保持原值，重复名称除自身外会拒绝写入。删除后返回 `{ "ok": true }`。

**本节来源**
- [schools/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/schools/urls.py#L1-L8)
- [schools/views.py:1-105](file://BusinessCompetitionManagerWeb/apps/global_/schools/views.py#L1-L105)

## 比赛成员身份：`memberships`

比赛成员表示一个账号在某场比赛内的有效身份。`Identity` 目前定义两种取值：`ADMIN` 表示管理员，`PLAYER` 表示参赛代表。管理员可通过 `managed_companies` 指定其管理权覆盖的公司集合；成员身份由 `is_active` 决定是否仍生效。

| 方法 | URL | 认证 | 行为 |
|---|---|---|---|
| GET | `/api/competitions/<int:cid>/members` | 系统超级管理员 | 列出该比赛所有有效成员 |
| POST | `/api/competitions/<int:cid>/members` | 系统超级管理员 | 新增或更新成员身份与管辖公司 |
| PATCH | `/api/competitions/<int:cid>/members/<int:mid>` | 系统超级管理员 | 调整身份、管辖公司和有效性 |

### GET `/api/competitions/<int:cid>/members`

返回该比赛下 `is_active` 为 true 的成员。结果按身份和用户名字母排序。

| 参数 | 类型 | 说明 |
|---|---|---|
| `cid` | 路径 | 比赛主键 |

**响应项**

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 成员记录主键 |
| `userId` | 整数 | 用户主键 |
| `username` | 字符串 | 用户名 |
| `displayName` | 字符串 | 显示名 |
| `identity` | 字符串 | `ADMIN` 或 `PLAYER` |
| `identityLabel` | 字符串 | 本地化显示名 |
| `managedCompanies` | 数组 | 管理员所辖公司主键列表 |
| `isActive` | 布尔值 | 当前成员身份是否有效 |

### POST `/api/competitions/<int:cid>/members`

创建或更新某用户在本比赛的成员身份。若已有该用户—比赛记录则更新身份、所辖公司与激活状态，因此该接口可视为“指派”。

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `username` | 字符串 | 是 | 要指派的用户名 |
| `identity` | 字符串 | 否 | 合法身份值，缺省可依赖模型默认 |
| `managedCompanies` | 数组 | 否 | 管理员所管公司主键列表 |

成功返回成员数据，状态码为 `201`。

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 404 | 用户不存在 | 用户名无法解析 |
| 400 | 非法身份类型 | `identity` 不在允许值内 |

### PATCH `/api/competitions/<int:cid>/members/<int:mid>`

按成员主键调整以下字段：

| 请求字段 | 类型 | 说明 |
|---|---|---|
| `identity` | 字符串 | 必须在模型合法值范围内 |
| `managedCompanies` | 数组 | 管理员管辖公司列表 |
| `isActive` | 布尔值 | 表单提交字符串时仅接受 `true`、`1`、`yes` |

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 404 | 目标成员记录不存在 | `cid` 或 `mid` 不符 |
| 400 | 非法身份类型 | `identity` 不属于合法枚举 |

### 成员角色与资源可见范围

`memberships` 定义的是“账号 vs 比赛”的有效身份，而不是队列式的队长/队员结构。它通过身份字段与所辖公司共同决定管理员能否查看或操作股票、合同与公司数据：

- `identity` 为 `ADMIN` 时，`managed_companies` 决定该管理员在对应业务资源上的管理范围。
- `identity` 为 `PLAYER` 的角色由队伍模型表达；同一账号可在不同比赛中拥有多个成员身份，也可同时在多支队伍中成为队长或队员。
- `is_active` 为 false 的成员会被查询排除，也会被队伍接口识别为不可参与后续操作。

```mermaid
flowchart TD
    Identity["CompetitionMembership<br/>身份 + 有效性"] --> AdminCheck["管理员检查<br/>managedCompanies"]
    Identity --> PlayerFlow["参赛代表流程<br/>可参加建队与入队"]
    IsActive{"is_active 为真？"} -->|否| Exclude["不参与成员列表与后续组队"]
    IsActive -->|是| List["参与成员列表与资源校验"]
    Identity --> TicketNo["票号按比赛自增"]
```

**图表来源**
- [memberships/models.py:1-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L1-L80)
- [memberships/views.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/memberships/views.py#L1-L86)

**本节来源**
- [memberships/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/memberships/urls.py#L1-L8)
- [memberships/views.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/memberships/views.py#L1-L86)
- [memberships/models.py:1-80](file://BusinessCompetitionManagerWeb/apps/global_/memberships/models.py#L1-L80)

## 队伍与组队码：`teams`

队伍资源位于指定比赛上下文中，包括队伍名称、队长、期望产业、可接受的调剂产业、最终产业、绑定公司以及成员列表。队伍模型包含两个核心约束：同比赛内队伍名唯一；同一用户只能进入一支队伍。

| 方法 | URL | 认证 | 权限要点 |
|---|---|---|---|
| GET | `/api/competitions/<int:cid>/teams` | 已认证 | 需是系统超级管理员或该比赛成员 |
| POST | `/api/competitions/<int:cid>/teams` | 已认证 | 必须是有效参赛代表，且尚未加入该比赛任何队伍 |
| POST | `/api/competitions/<int:cid>/teams/join` | 已认证 | 凭有效组队码加入指定队伍 |
| GET | `/api/competitions/<int:cid>/teams/<int:tid>` | 已认证 | 需是系统超级管理员或该比赛成员 |
| POST | `/api/competitions/<int:cid>/teams/<int:tid>/join-codes` | 已认证 | 只有队长或系统超级管理员可生成 |
| PATCH | `/api/competitions/<int:cid>/teams/<int:tid>/industry` | 系统或比赛超级管理员 | 最终决定产业并发布公司变更事件 |
| POST | `/api/competitions/<int:cid>/teams/<int:tid>/company` | 系统或比赛超级管理员 | 分配公司，写入公司名称 |

### GET `/api/competitions/<int:cid>/teams`

返回该比赛下的全部队伍及其成员、选择产业、最终产业与已分配公司名。调用方需属于该比赛或由系统超级管理员调用，否则返回 403。

**请求示例**

```bash
curl -H "Authorization: Bearer <access>" \
     https://example.com/api/competitions/1/teams
```

### POST `/api/competitions/<int:cid>/teams`

队长创建队伍，需提供队伍名称、期望产业与可接受调剂的产业。接口会：

1. 校验用户已进入该比赛且身份有效。
2. 校验该用户在该比赛中尚未加入其他队伍。
3. 校验队伍名称未被占用。
4. 用事务锁住成员行，串行处理并发创建请求。
5. 创建队伍并将创建者设为 `CAPTAIN`。

| 请求字段 | 类型 | 说明 |
|---|---|---|
| `name` | 字符串 | 非空，同比赛内唯一 |
| `industryChoice` | 数组 | 队长想要的产业 |
| `industryAdjustAccepted` | 数组 | 同意调至的其他产业 |

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 400 | 队伍名称必填 | 名称为空 |
| 403 | 请先加入本比赛 | 无有效成员身份 |
| 403 | 你的参赛身份已被停用 | 成员已停用 |
| 400 | 你已加入其他队伍 | 该用户已在其他队伍 |
| 400 | 队伍名称已存在 | 名称冲突或约束违反 |

### POST `/api/competitions/<int:cid>/teams/join`

参赛代表凭组队码加入队伍。调用过程在事务中进行：先确认调用者是有效成员，再对组队码加行锁并校验有效期与剩余次数；确认后插入队伍成员，并把代码的 `used_count` 加一。

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `code` | 字符串 | 是 | 八位组队码，去掉两端空白 |

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 403 | 请先加入本比赛 | 尚无有效成员身份 |
| 403 | 你的参赛身份已被停用 | 成员已停用 |
| 400 | 组队码无效或已过期 | 代码不存在、归属错误、过期或用尽 |
| 400 | 你已加入其他队伍 | 该用户在同一比赛已有队伍 |
| 400 | 你已加入该队伍 | 重复加入的唯一约束被触发 |

### GET `/api/competitions/<int:cid>/teams/<int:tid>`

返回指定队伍的完整数据，包括队长、成员、产业选择与最终产业。调用者需具备该比赛成员身份或系统超级管理员权限。

### POST `/api/competitions/<int:cid>/teams/<int:tid>/join-codes`

只有队伍队长或系统超级管理员可以生成组队码。默认有效期为 7 天，`maxUses` 缺省为 1。

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `maxUses` | 整数 | 否 | 最大使用次数，小于 1 报错 |

**响应**

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 组队码主键 |
| `code` | 字符串 | 实际生成的组队码 |
| `expiresAt` | 时间戳 | 过期时间 |
| `maxUses` | 整数 | 最大可用次数 |
| `usedCount` | 整数 | 已使用次数 |

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 403 | 只有队长可以生成组队码 | 调用者既非队长也非超管 |
| 403 | 请先加入本比赛 | 未持有有效成员身份 |
| 400 | 可用次数必须是整数 | `maxUses` 解析失败 |
| 400 | 可用次数必须大于 0 | 传入数值小于 1 |

### PATCH `/api/competitions/<int:cid>/teams/<int:tid>/industry`

管理员对该队伍的产业进行最终调整。如果提交有效 `industryFinal`，接口会检查该产业是否在比赛包中导入，随后更新最终产业与可选择/可调产业；若仍有最终产业，会同步比赛库的公司并重新计算字段。

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `industryFinal` | 字符串 | 否 | 管理员确定的产业 |
| `industryChoice` | 数组 | 否 | 替换队长志愿 |
| `industryAdjustAccepted` | 数组 | 否 | 替换可接受调剂名单 |

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 400 | 产业「{name}」尚未在本比赛导入 | 未随比赛包引入该产业插件 |

### POST `/api/competitions/<int:cid>/teams/<int:tid>/company`

该入口由系统或比赛超级管理员使用，用于正式为队伍分配公司：同时确定最终产业，并向比赛库创建或更新公司记录，然后按产业插件初始化财务字段并推送资源变更事件。

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `industryKey` | 字符串 | 是 | 产业键；可省略时回退到 `industryFinal` |
| `companyName` | 字符串 | 是 | 公司名，最长 120 |

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 400 | 请选择产业 | 未提供产业 |
| 400 | 请输入公司名称 | 公司名缺失 |
| 400 | 公司名称最长 120 个字符 | 输入过长 |
| 400 | 产业「{name}」尚未在本比赛导入 | 产业未引入 |

### 队伍数据模型关系

```mermaid
classDiagram
    class Team {
        +competition_id
        +string name
        +captain_id
        +array industry_choice
        +array industry_adjust_accepted
        +string industry_final
        +bigint company_id
        +created_at
        +updated_at
    }

    class TeamMember {
        +team_id
        +user_id
        +role
        +joined_at
    }

    class TeamJoinCode {
        +team_id
        +string code
        +expires_at
        +max_uses
        +used_count
        +created_by
        +created_at
        +is_valid() bool
    }

    class Competition {
        +int id
        +string name
        +teams() list
    }

    class User {
        +int id
        +string username
        +string display_name
        +captained_teams() list
        +team_memberships() list
    }

    Competition "1" --> "many" Team
    Team "1" --> "many" TeamMember
    Team "1" --> "many" TeamJoinCode
    TeamMember --> User : "member"
    Team --> User : "captain"
```

**图表来源**
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)
- [teams/views.py:1-367](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L1-L367)

**本节来源**
- [teams/urls.py:1-14](file://BusinessCompetitionManagerWeb/apps/global_/teams/urls.py#L1-L14)
- [teams/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L1-L200)
- [teams/views.py:200-367](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L200-L367)
- [teams/models.py:1-86](file://BusinessCompetitionManagerWeb/apps/global_/teams/models.py#L1-L86)

## 激活码：`invites`

激活码由管理员创建，参赛者通过 `/api/invites/redeem` 兑换并加入比赛。激活成功后会在全局库创建有效成员身份，并生成纪念票快照。

| 方法 | URL | 认证 | 权限 |
|---|---|---|---|
| GET | `/api/competitions/<int:cid>/invites` | 已认证 | 系统或比赛超级管理员 |
| POST | `/api/competitions/<int:cid>/invites` | 已认证 | 系统或比赛超级管理员 |
| POST | `/api/invites/redeem` | 已认证 | 任意有效用户 |

### POST `/api/competitions/<int:cid>/invites`

生成激活码；`identity` 缺省为 `PLAYER`。

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `identity` | 字符串 | 否 | 分配给兑换者的身份 |
| `validDays` | 整数 | 否 | 有效天数，大于 0，缺省 30 |
| `maxUses` | 整数 | 否 | 最大使用次数，大于 0，缺省 1 |
| `note` | 字符串 | 否 | 备注 |

成功返回激活码对象；状态码为 `201`。

### GET `/api/competitions/<int:cid>/invites`

列出该比赛的前 200 个激活码。响应项包括：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | 整数 | 激活码主键 |
| `competitionId` | 整数 | 所属比赛 |
| `code` | 字符串 | 激活码 |
| `identity` | 字符串 | 预期身份 |
| `identityLabel` | 字符串 | 本地化显示 |
| `expiresAt` | 时间戳或 null | 过期时间 |
| `maxUses` | 整数 | 最大可用次数 |
| `usedCount` | 整数 | 已使用次数 |
| `note` | 字符串 | 备注 |
| `createdAt` | 时间戳 | 创建时间 |

### POST `/api/invites/redeem`

兑换接口在一个事务中执行以下校验：

1. 激活码是否存在且未过期。
2. 当前用户是否已兑换过该码。
3. 当前用户是否已激活过该比赛。
4. 通过后创建成员身份、生成纪念券票号与快照，写入兑换记录并增加使用计数。

| 请求字段 | 类型 | 是否必填 | 说明 |
|---|---|---|---|
| `code` | 字符串 | 是 | 十位激活码，去掉两端空白 |

**成功响应**

| 字段 | 类型 | 说明 |
|---|---|---|
| `competitionId` | 整数 | 所属比赛 |
| `competitionName` | 字符串 | 比赛名称 |
| `identity` | 字符串 | 获得的身份 |
| `identityLabel` | 字符串 | 显示标签 |
| `ticketNo` | 整数 | 纪念票票号 |

**常见失败原因**

| HTTP 状态 | message | 说明 |
|---|---|---|
| 400 | 激活码无效或已过期 | 代码不存在、过期或未命中 |
| 400 | 你已使用过该激活码 | 同一用户重复兑换 |
| 400 | 你已激活过这场比赛，每人每场只能激活一次 | 已有成员身份 |

```mermaid
sequenceDiagram
    participant Admin as "管理员"
    participant InviteAPI as "InviteListCreateView"
    participant Redeem as "InviteRedeemView"
    participant Member as "成员身份"
    participant Ticket as "纪念票"

    Admin->>InviteAPI: 创建活动身份 + validDays + maxUses
    InviteAPI-->>Admin: 激活码对象

    Admin->>Redeem: POST redeem {code}
    Redeem->>Redeem: 校验是否过期
    alt 已使用或无效
        Redeem-->>Admin: 400
    else 可用
        Redeem->>Member: 创建有效身份并生成票号
        Redeem->>Ticket: capture_ticket 快照
        Redeem->>Redeem: used_count += 1
        Redeem-->>Admin: 比赛ID + 票号 + identityLabel
    end
```

**图表来源**
- [invites/views.py:1-114](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py#L1-L114)

**本节来源**
- [invites/urls.py:1-8](file://BusinessCompetitionManagerWeb/apps/global_/invites/urls.py#L1-L8)
- [invites/views.py:1-114](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py#L1-L114)

## 错误码约定

各接口返回的错误结构基本一致，由 `code`、`message`、`details` 构成。下表汇总了本章节涉及的主要语义。

| 状态码 | 常见 message 场景 | 通常含义 |
|---|---|---|
| 400 | 用户名/密码/姓名/邮箱/学校/人数/长度校验失败 | 请求参数不合法或存在数据冲突 |
| 400 | 激活码无效或已过期 | 兑换条件不成立 |
| 400 | 你已加入该队伍 / 你已加入其他队伍 | 队伍唯一约束或业务前提不满足 |
| 400 | 团队名称已存在 / 行业未导入 | 唯一约束或比赛包配置不完整 |
| 401 | 用户名或密码错误 | 登录失败，可能记录失败次数 |
| 403 | 无权查看该比赛 / 请先加入本比赛 | 缺少比赛成员身份或资源归属校验失败 |
| 403 | 只有队长可以生成组队码 | 队列级操作主体错误 |
| 403 | 不能取消/停用最后一个超级管理员 | 系统安全保护 |
| 404 | 用户不存在 / 学校不存在 | 主键不存在 |
| 429 | 登录失败次数过多，账号已锁定 | 暴力破解保护 |

前端应在收到 429 时根据 `Retry-After` 或本地计时延迟重试，并优先展示人类可读的 `message` 字段；`details` 可保留以便技术追踪。

**本节来源**
- [useradmin/views.py:20-48](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L20-L48)
- [accounts/views.py:72-120](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L72-L120)
- [schools/views.py:12-40](file://BusinessCompetitionManagerWeb/apps/global_/schools/views.py#L12-L40)

## 权限与安全注意事项

| 范围 | 权限模型 | 安全效果 |
|---|---|---|
| 用户管理 | `IsSystemSuperAdmin` | 账号、编辑、删除、重置密码仅限系统超级管理员 |
| 学校写入 | 系统超级管理员 | 学校作为全站主数据，禁止普通用户修改 |
| 成员身份 | 系统超级管理员 | 防止用户自行提升管理权限 |
| 队伍读取 | 系统超级管理员或该比赛成员 | 限制跨比赛窥探 |
| 建队/入队 | 有效比赛成员 | 必须先成为该比赛成员 |
| 入队码生成 | 队长或系统超级管理员 | 防止随意发放入队凭证 |
| 产业与公司分配 | 系统或比赛超级管理员 | 管理员定夺产业与财务实体 |
| 令牌刷新 | 携带 `token_version` | 修改密码、降级或停用后旧令牌全部失效 |

密码相关逻辑贯穿注册用户、修改密码与管理员重置三条路径，并统一调用内部密码复杂度工具；登录失败采用用户名与 IP 组合的锁定策略。管理员对用户执行停用或降权后，`token_version` 自动递增；普通用户修改自身密码也会触发同一机制。

**本节来源**
- [useradmin/views.py:155-290](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L155-L290)
- [accounts/views.py:97-133](file://BusinessCompetitionManagerWeb/apps/global_/accounts/views.py#L97-L133)
- [accounts/serializers.py:90-127](file://BusinessCompetitionManagerWeb/apps/global_/accounts/serializers.py#L90-L127)

## 常见问题排查

| 现象 | 定位方向 | 建议处理方式 |
|---|---|---|
| 登录后立即被要求重新登录 | 密码修改、停用账号或取消超管触发了令牌版本变更 | 使用 `refresh` 续期；`token_version` 不匹配时应引导重新登录 |
| 登录返回 429 并带 `Retry-After` | 用户名+IP 连续失败超过阈值 | 等待窗口结束后再试，避免快速重试加重限流 |
| 激活码兑换报“每人每场只能激活一次” | 已有成员身份 | 联系管理员核对身份状态 |
| 组队码总是“无效或已过期” | `maxUses` 耗尽、`expires_at` 超时或队伍归属不符 | 让队长重新生成入队码 |
| 已加入其他队伍时再次建队/入队失败 | 队伍唯一性约束 | 先退出或联系管理员处理现有队伍 |
| 产业调整报“尚未在本比赛导入” | 产业插件未随比赛包加载 | 在比赛包环境中完成插件导入后再分配 |
| 管理员无法停用最后一个超管 | 防止系统无人可管的保护 | 先新增活跃超级管理员 |
| 用户列表返回成员信息缓慢 | N+1 查询 | 确保通过后端预取的 memberships 结构渲染 |

**本节来源**
- [useradmin/views.py:50-155](file://BusinessCompetitionManagerWeb/apps/global_/useradmin/views.py#L50-L155)
- [teams/views.py:86-200](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L86-L200)
- [teams/views.py:200-367](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L200-L367)
- [invites/views.py:60-114](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py#L60-L114)

## 附录：端到端流程示意

下图给出管理员创建激活码 → 用户兑换 → 取得成员身份 → 建立队伍 → 生成入队码 → 队友入队的典型生命周期。

```mermaid
flowchart TD
    A["系统超级管理员<br/>POST /api/competitions/{cid}/invites"] --> B["获得激活码"]
    B --> C["参赛者<br/>POST /api/invites/redeem"]
    C --> D["创建成员身份并取得票号"]
    D --> E["队长<br/>POST /api/competitions/{cid}/teams"]
    E --> F["队伍创建成功"]
    F --> G["队长<br/>POST .../teams/{tid}/join-codes"]
    G --> H["生成组队码"]
    H --> I["队友<br/>POST .../teams/join"]
    I --> J["成为队员"]
```

**图表来源**
- [invites/views.py:40-114](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py#L40-L114)
- [teams/views.py:86-200](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L86-L200)

**本节来源**
- [invites/views.py:1-114](file://BusinessCompetitionManagerWeb/apps/global_/invites/views.py#L1-L114)
- [teams/views.py:1-200](file://BusinessCompetitionManagerWeb/apps/global_/teams/views.py#L1-L200)