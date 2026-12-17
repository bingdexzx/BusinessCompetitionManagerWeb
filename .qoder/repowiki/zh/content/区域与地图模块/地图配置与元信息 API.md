# 地图配置与元信息 API

<cite>
**本文档引用的文件**
- [views.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py)
- [map_payload.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py)
- [urls.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py)
- [models.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py)
- [cache.py](file://BusinessCompetitionManagerWeb/apps/common/cache.py)
- [tests_map_settings_api.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/tests_map_settings_api.py)
- [mapApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts)
- [mapTypes.ts](file://BusinessCompetitionManagerWebFrontend/src/api/mapTypes.ts)
- [MapsManager.vue](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue)
</cite>

## 目录

1. [简介](#简介)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖分析](#依赖分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)

## 简介

本文档面向「地图配置与元信息 API」，涵盖后端视图、读缓存与前端调用契约。该能力的目标是：让 QGIS 导入的地图（含可能达到数 MB 的面图层几何）不再拖慢首屏加载——`map-settings` 只返回轻量元信息（模式、范围、图层名、类型、颜色、要素数量），而具体的面图层几何走 `map-layer?name=` 按需拉取；当用户在前端图例中勾选某个图层时，才触发一次请求获取对应图层的全部几何数据。

后端通过 `_stamp()` 读取 `MapSettings.updated_at` 作为缓存版本号，配合 `META_TIMEOUT=600` / `GEOMETRY_TIMEOUT=3600` 两级超时实现失效语义；`remember` 封装则负责命名空间 + 版本号的统一缓存 key 生成与写入回退。

## 项目结构

地图配置相关代码分布在后端 `apps/competition/basedata` 包与前端 `src/api` 下，路由注册在 `urls.py` 中，视图层位于 `views.py`，核心元信息/几何拼装逻辑位于 `map_payload.py`，缓存基础能力位于 `apps/common/cache.py`，模型定义位于 `models.py`。

```mermaid
graph TB
    subgraph "后端"
        Urls["urls.py<br/>路由注册"]
        Views["views.py<br/>MapSettingsView / MapLayerGeometryView"]
        Payload["map_payload.py<br/>map_meta() / layer_geometry()"]
        Models["models.py<br/>MapSettings.load()"]
        Cache["common/cache.py<br/>remember() / make_key()"]
    end

    subgraph "前端"
        Api["mapApi.ts<br/>getMapSettings() / getMapLayer()"]
        Types["mapTypes.ts<br/>MapLayerSetting / MapLayerGeometry"]
        View["MapsManager.vue<br/>图例 + 地图渲染"]
    end

    Urls --> Views
    Views --> Payload
    Payload --> Models
    Payload --> Cache
    Api --> Types
    View --> Api
```

**图表来源**
- [urls.py:14-19](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L14-L19)
- [views.py:588-614](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L588-L614)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)
- [cache.py:1-84](file://BusinessCompetitionManagerWeb/apps/common/cache.py#L1-L84)
- [mapApi.ts:119-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L119-L152)

**Section sources**
- [urls.py:14-19](file://BusinessCompetitionManagerWeb/apps/competition/basedata/urls.py#L14-L19)
- [views.py:588-614](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L588-L614)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)

## 核心组件

### 后端入口：MapSettingsView 与 MapLayerGeometryView

两个视图类均使用 `IsAuthenticated` 权限校验，并通过内部的 `_require_member` 检查当前用户是否为本比赛成员；非成员返回 `{code: 403, message: '仅比赛成员可操作', details: ''}`。

- **MapSettingsView（GET `.../basedata/map-settings`）**：不传参，内部调用 `map_payload.map_meta(cid)` 并直接序列化返回。
- **MapLayerGeometryView（GET `.../basedata/map-layer`）**：要求查询参数 `name`（会做 `.strip()`），若缺失则返回 400 `{'code': 400, 'message': '缺少图层名'}`；若找到图层则返回该图层 geometry，否则返回 404 `{'code': 404, 'message': '图层不存在', 'details': name}`。

关键约束：`map-settings` 接口注释明确指出「面几何不在本接口返回：QGIS 工程可能有几 MB，按图层走 map-layer 懒加载」。

**Section sources**
- [views.py:588-614](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L588-L614)

### 元信息拼装：map_meta() / _meta_payload() / _layer_meta()

`map_meta(cid)` 是整个配置的入口，它通过 `remember('basedata-map', (cid, 'meta', _stamp()), _meta_payload, timeout=META_TIMEOUT)` 拿到缓存或执行 `_meta_payload()`。

`_meta_payload()` 读取 `MapSettings.load()`（单例 pk=1，不存在则创建默认 PIXEL 配置），拼装出顶层字段：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `mode` | string | `PIXEL` 或 `GEO` |
| `bounds` | number[] | `[minLon, minLat, maxLon, maxLat]`，为空时返回 `[]` |
| `source` | string | 地图来源字符串 |
| `importedAt` | string \| null | 导入时间 ISO 字符串，无值时为 null |
| `layers` | array | 每层由 `_layer_meta()` 转换而成 |

`_layer_meta(layer)` 对每个图层产出固定字段：

| 字段 | 类型 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `name` | string | `''` | 图层名 |
| `kind` | string | `'POLYGON'` | 点/线/面类型 |
| `role` | string | `'DECORATION'` | 角色：NODE / EDGE / REGION / DECORATION |
| `color` | string | `''` | 渲染色 |
| `visible` | boolean | `true` | 是否可见 |
| `nodeTypeId` | number \| undefined | — | 所属节点类型 |
| `pathTypeId` | number \| undefined | — | 所属路径类型 |
| `featureCount` | number | `len(features)` | 面要素数量 |
| `features` | array | `[]` | **恒为空数组**，兼容旧版前端读 `layer.features.length` |

测试用例验证了：`mode`、`bounds`、`role='DECORATION'`、`featureCount` 正确，且 `features` 恒为空数组、`regions` 不出现在响应中，同时响应体小于 2048 字节。

**Section sources**
- [map_payload.py:27-57](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L27-L57)
- [tests_map_settings_api.py:50-70](file://BusinessCompetitionManagerWeb/apps/competition/basedata/tests_map_settings_api.py#L50-L70)

### 几何拼装：layer_geometry()

`layer_geometry(cid, name)` 先读取 `stamp = _stamp()`，然后构造 `build()` 闭包：遍历 `settings.layers`，用 `str(layer.get('name') or '') != name` 精确匹配图层名。命中时返回含 `name/kind/role/color/features` 的字典；未命中返回空字典。最终 `payload or None`，视图层把空字典转为 404。

**Section sources**
- [map_payload.py:60-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L60-L80)

### 缓存键与失效：_stamp()、remember、命名空间

`_stamp()` 从 `MapSettings` 表取 `updated_at` 列的首行值（`order_by('pk').values_list(...).first()`），以 ISO 形式返回；若无可记录则返回空字符串 `''`。该值直接参与 `remember` 的 key 分片，因此重新导入/保存 `MapSettings` 后 `updated_at` 变化，缓存自动失效。

`remember(namespace, parts, producer, timeout=None)` 的实现要点：

- 通过 `make_key(namespace, *parts)` 拼接出 `f'{namespace}:v{version}:{suffix}'`，其中 version 来自 `cachever:{namespace}`，并发安全（`cache.add` 初始化）。
- 读失败时记录警告并**直接执行 producer**，保证 Redis 宕机不影响业务。
- 写失败时记录警告并仍返回结果，即 `remember` 是「尽力而为」的只读缓存。
- 同一命名空间的失效由 `bump(*namespaces)` 对版本号自增完成；`bump_for_resource(resource)` 借助 `RESOURCE_NAMESPACES` 映射表把资源变更转成命名空间失效。

缓存 key 形如：

- `basedata-map:(cid, meta, stamp)` → 即 `basedata-map:v{N}:(cid, meta, {timestamp})`
- `basedata-map:(cid, layer, name, stamp)` → 即 `basedata-map:v{N}:(cid, layer, {name}, {timestamp})`

其中 `N` 为 `cachever:basedata-map` 的值，默认超时 1 年，避免频繁重建。

`basedata` 资源的失效映射为 `RESOURCE_NAMESPACES['baseddata'] = ('basedata',)`，即基于数据变动会 `bump('basedata')`。注意 `map_meta` 使用的命名空间是硬编码字符串 `'basedata-map'`，而非经由 `bump_for_resource` 触发的 `basedata`。这意味着**针对这两个接口的失效，依赖 `updated_at` 的变化或手动 bump('basedata-map')**。

**Section sources**
- [map_payload.py:21-25](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L21-L25)
- [cache.py:1-84](file://BusinessCompetitionManagerWeb/apps/common/cache.py#L1-L84)

### 前端契约：mapApi.ts 与类型定义

`mapApi.ts` 提供三个方法：

| 函数 | 目的 | 参数 |
| --- | --- | --- |
| `getMapSettings(cid)` | 拉取地图元信息 | 比赛 id |
| `getMapLayer(cid, name)` | 拉取单个面图层几何 | 比赛 id + 图层名 |
| `importQGISMap(cid, file, options)` | 上传 .zip/.qgz 工程 | File + `{ replace }` |

类型定义中：

- `MapLayerSetting`（元信息）包含 `name`、`kind`、`role`、`color`、`visible`、`nodeTypeId`、`pathTypeId`、`featureCount?`，以及兼容旧版的 `features?`。
- `MapLayerGeometry`（几何载荷）包含 `name`、`kind: 'POLYGON' | 'POINT' | 'LINE'`、`role: 'NODE' | 'EDGE' | 'REGION' | 'DECORATION'`、`color?`、`features`。

前端策略：**只在图例勾选图层时才调用 `getMapLayer`**，避免首屏下载数 MB 的几何。

**Section sources**
- [mapApi.ts:119-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L119-L152)
- [mapTypes.ts:94-131](file://BusinessCompetitionManagerWebFrontend/src/api/mapTypes.ts#L94-L131)

### 模型定义：MapSettings

`MapSettings` 是比赛地图配置的**单例模型（pk=1）**，字段包括：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `mode` | CharField(8) | `PIXEL` / `GEO`，默认 PIXEL |
| `bounds` | JSONField | `[minLon,minLat,maxLon,maxLat]`，默认 `[]` |
| `regions` | JSONField | 区域面 GeoJSON 环列表 |
| `layers` | JSONField | 多图层地图，含 `name/kind/role/color/visible/features` |
| `source` | CharField(32) | 来源字符串 |
| `imported_at` | DateTimeField(null) | 导入时间 |
| `updated_at` | DateTimeField(auto_now) | 最后更新时间，被 `_stamp()` 用作缓存版本 |

`load()` 类方法用 `objects.get_or_create(pk=1)` 保证始终存在默认配置。

**Section sources**
- [models.py:125-170](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L125-L170)

## 架构总览

下图展示从浏览器到数据库的完整链路，包括缓存命中与失效分支。

```mermaid
sequenceDiagram
    participant FE as "MapsManager.vue"
    participant API as "mapApi.ts"
    participant V1 as "MapSettingsView"
    participant P1 as "map_payload.map_meta"
    participant C as "common.cache.remember"
    participant M as "MapSettings.load()"

    FE->>API: getMapSettings(cid)
    API->>V1: GET /competitions/{cid}/basedata/map-settings
    V1->>V1: _require_member(user, cid)
    V1->>P1: map_meta(cid)
    P1->>C: remember("basedata-map", (cid,"meta",_stamp()))
    C->>C: make_key("basedata-map",...) v{N}
    alt 缓存命中
        C-->>P1: 返回元信息
    else 缓存未命中
        P1->>M: MapSettings.load()
        M-->>P1: settings
        P1->>P1: _meta_payload()
        P1->>C: cache.set(key, payload, META_TIMEOUT=600)
        C-->>P1: payload
    end
    P1-->>V1: dict
    V1-->>FE: {mode,bounds,source,importedAt,layers[]}
    Note over P1,C: layers[].features 恒为空数组

    FE->>API: getMapLayer(cid,name) 仅在图例勾选时
    API->>V2: GET .../map-layer?name=...
    V2->>P2: map_payload.layer_geometry(cid,name)
    P2->>C: remember("basedata-map", (cid,"layer",name,_stamp()))
    alt 命中
        C-->>P2: 已有 geometry
    else 未命中
        P2->>M: MapSettings.load()
        M-->>P2: settings
        P2->>P2: 遍历 layers 按 name 匹配
        P2->>C: cache.set(key, payload, GEOMETRY_TIMEOUT=3600)
        C-->>P2: payload
    end
    P2-->>V2: {name,kind,role,color,features} 或 None
    V2-->>FE: 200 或 404
```

**图表来源**
- [views.py:588-614](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L588-L614)
- [map_payload.py:27-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L27-L80)
- [cache.py:37-56](file://BusinessCompetitionManagerWeb/apps/common/cache.py#L37-L56)
- [mapApi.ts:119-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L119-L152)

## 详细组件分析

### 时序流程详解

#### 1. meta → 渲染图例

1) 页面首次加载时调用 `getMapSettings(cid)`；
2) `MapSettingsView` 校验成员身份后委托给 `map_meta(cid)`；
3) `map_meta` 用 `(cid, 'meta', _stamp())` 作为 `remember` 的 parts，timeout 为 `META_TIMEOUT=600` 秒；
4) 返回 `{mode, bounds, source, importedAt, layers[]}`；
5) 前端根据每层的 `role`、`color`、`visible`、`nodeTypeId`、`pathTypeId`、`featureCount` 渲染图例条目（不含几何）。

关键点：由于 `layers[].features` 恒为空数组，**前端绝不能从 meta 推断几何，必须通过 `map-layer` 接口拉取**。

#### 2. 按需拉取某图层 geometry

前端用户在图例中勾选某个图层后才调用 `getMapLayer(cid, name)`，此时：

1) `MapLayerGeometryView` 校验成员身份，取出 `name` 并 strip；
2) `name` 为空 → 400 `{'code':400,'message':'缺少图层名'}`；
3) `layer_geometry` 命中缓存 → 直接返回；
4) 未命中 → 遍历 `settings.layers` 按 `name` 精确匹配，命中即返回含 `features` 的字典；
5) 未找到匹配图层 → 返回空字典 → `payload or None` → 视图层返回 404 `{'code':404,'message':'图层不存在','details':name}`。

#### 3. 监听重建事件刷新版本戳

当 QGIS 工程被重新导入（`MapImportView`）或 `MapSettings` 被修改时，`updated_at` 更新 → `_stamp()` 返回新值 → `basedata-map:v{N}:...` 中的 `N` 或 suffix 变化 → 原缓存键不再命中 → 重新计算并回填缓存。这就是「自动失效」机制。

**Section sources**
- [map_payload.py:21-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L21-L80)
- [views.py:588-614](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L588-L614)

### 缓存失效流程图

```mermaid
flowchart TD
    Start(["缓存 read"]) --> MakeKey["make_key(namespace, *parts)"]
    MakeKey --> Version{"cachever:{namespace}<br/>是否存在?"}
    Version -->|否| Init["cache.add -> 1"]
    Version -->|是| Read["value = cache.get(key)"]
    Init --> Read
    Read --> Hit{"命中?"}
    Hit -->|是| ReturnHit["返回缓存值"]
    Hit -->|否| Producer["执行 producer()"]
    Producer --> WriteTry["try: cache.set(key, value, timeout)"]
    WriteTry --> WriteOk{"写入成功?"}
    WriteOk -->|是| Done(["返回 producer 返回值"])
    WriteOk -->|否| LogWarn["record warning"]
    LogWarn --> Done
    Read --> GetFail{"cache.get 抛异常?"}
    GetFail -->|是| SkipCache["跳过缓存，直接 producer()"]
    SkipCache --> Done
```

**图表来源**
- [cache.py:37-56](file://BusinessCompetitionManagerWeb/apps/common/cache.py#L37-L56)

### 缓存 key 结构与层级关系

`remember` 的 key 结构可抽象为三层命名空间：

```
basedata-map : v{N} : (cid, role, ...)
                └─「meta」→ 整份图层元信息
                └─「layer」+ name → 单个图层几何
```

其中：

- `N` 由 `cachever:basedata-map` 决定，初始为 1，后续由 `bump('basedata-map')` 自增。
- 元信息键：`basedata-map:v{N}:(cid, meta, {iso_timestamp})`，timeout `600`。
- 几何键：`basedata-map:v{N}:(cid, layer, {name}, {iso_timestamp})`，timeout `3600`。

**Section sources**
- [map_payload.py:55-79](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L55-L79)
- [cache.py:29-56](file://BusinessCompetitionManagerWeb/apps/common/cache.py#L29-L56)

### 图层 role、color 与 visible 的前端影响

| 配置项 | 取值 | 前端子集行为 |
| --- | --- | --- |
| `role` | `NODE` / `EDGE` / `REGION` / `DECORATION` | 决定图层显示类别；`DECORATION` 表示装饰性图层（如无属性数据的省份底图），通常不参与交互 |
| `color` | 十六进制颜色串 | 用作该图层特征渲染主色 |
| `visible` | boolean（默认 true） | 控制图例是否默认勾选；为 false 时不调用 `getMapLayer` |
| `nodeTypeId` / `pathTypeId` | 外键 ID | 关联 `map_node_types` / `path_types` 的颜色与名称 |
| `featureCount` | number | 供前端预览数量，用于提示该图层几何量级 |
| `kind` | `POINT` / `LINE` / `POLYGON` | 决定几何数据结构形态（ring vs coordinate） |

新增图层 `role` 为 `DECORATION` 的典型场景：例如「省份轮廓」这类纯装饰图层。前端在图例渲染时可把它标记为非交互式图层；若 `visible=false`，则不会发起任何 `map-layer` 请求。

**Section sources**
- [map_payload.py:27-44](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L27-L44)
- [mapTypes.ts:94-131](file://BusinessCompetitionManagerWebFrontend/src/api/mapTypes.ts#L94-L131)

### 常用调用示例（步骤说明）

1. **拉取元信息**：`GET /competitions/{cid}/basedata/map-settings`，得到 `mode`、`bounds`、`importedAt` 和 `layers[]`。
2. **渲染图例**：遍历 `layers`，用 `role`/`color`/`visible`/`featureCount` 生成每条图例。
3. **按需拉取几何**：用户勾选图层 N 时 `GET /competitions/{cid}/basedata/map-layer?name=N`，获得该层 `features`。
4. **监听重建**：导入成功后，`updated_at` 变更使 `_stamp()` 出新值，下次请求自动失效旧缓存；若手动维护缓存，应 `bump('basedata-map')`。

测试中模拟的数据（见 `PLANE_FEATURES`）展示了 `POLYGON` + `DECORATION` + `features` 实际填充时的形态：`name` 为省份名，`rings` 为经纬度环数组。

**Section sources**
- [tests_map_settings_api.py:16-79](file://BusinessCompetitionManagerWeb/apps/competition/basedata/tests_map_settings_api.py#L16-L79)

## 依赖分析

```mermaid
graph LR
    A["views.MapSettingsView"] --> B["map_payload.map_meta"]
    A2["views.MapLayerGeometryView"] --> B2["map_payload.layer_geometry"]
    B --> C["cache.remember"]
    B2 --> C
    B --> D["models.MapSettings.load"]
    B2 --> D
    C --> E["Django core.cache"]
    F["ResourceNamespaces"] -.->|"bump_for_resource"| C
```

耦合关系说明：

- 视图层 (`views.py`) 是薄壳，职责仅为权限校验 + 参数抽取 + 委托给 `map_payload`。
- `map_payload.py` 是领域逻辑核心：组装 payload 与缓存 key。
- `common/cache.py` 提供通用的命名空间 + 版本号失效，**不对任何业务层产生反向依赖**。
- `models.py` 仅提供 `MapSettings.load()` 单例读取，`_stamp()` 只读 `updated_at` 列，不加载 JSON 字段。

可能的循环依赖风险：视图层在请求到来时才 `from . import map_payload`（惰性导入），避免启动期导入，进一步切断了启动链路依赖。

**Section sources**
- [views.py:588-614](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L588-L614)
- [map_payload.py:27-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L27-L80)
- [cache.py:1-84](file://BusinessCompetitionManagerWeb/apps/common/cache.py#L1-L84)

## 性能考量

- **首屏体积控制**：`map-settings` 响应体被测试断言 `< 2048` 字节，因为 `features` 恒为空数组。这避免了 QGIS 导入的省份平面图等数 MB 几何在首屏传输。
- **两级超时**：`META_TIMEOUT=600`（10 分钟）适合较稳定的配置；`GEOMETRY_TIMEOUT=3600`（1 小时）适合较大的几何负载，重复勾选同一图层不再重复解析。
- **惰性导入**：视图内 `from . import map_payload` 延迟到请求处理阶段，减小进程启动成本。
- **N+1 防御**：`_stamp()` 仅读一列 `updated_at`，不 load `layers` JSON，因此在高并发下元信息查询保持极轻。
- **容错设计**：`cache.remember` 在 `cache.get` 失败时会记录 warning 并直接 fallback 执行 producer；写入失败同样 log 警告并返回正常结果，保证服务可用优先于缓存命中率。
- **版本递增开销低**：`bump()` 使用 `cache.incr`，失败时回落为 `cache.set(key, 2, VERSION_TIMEOUT)`，不会产生阻塞的 SCAN。

**Section sources**
- [map_payload.py:16-18](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L16-L18)
- [map_payload.py:21-25](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L21-L25)
- [cache.py:29-61](file://BusinessCompetitionManagerWeb/apps/common/cache.py#L29-L61)
- [tests_map_settings_api.py:66-70](file://BusinessCompetitionManagerWeb/apps/competition/basedata/tests_map_settings_api.py#L66-L70)

## 故障排查指南

### 症状：缓存未失效导致显示旧几何

**现象**：重新导入地图或修改 `MapSettings` 后，前端看到的图层几何仍是旧内容。

**排查步骤**：

1. **确认 `_stamp()` 返回值已变化**。检查数据库中 `map_settings` 表的 `updated_at` 列是否在导入后确实被更新。若手动编辑数据库而未走 ORM，需注意 `auto_now=True` 的行为边界。
2. **确认缓存 key 后缀生效**。由于 `map_meta`/`layer_geometry` 都把 `_stamp()` 拼入 key 的 suffix 部分（`(cid, meta, stamp)` 与 `(cid, layer, name, stamp)`），只要 `updated_at` 变化就应失效。请观察 Redis 中 `basedata-map:v{N}:...` 的 key 集合是否出现新的 `v{N}` 编号。
3. **确认命名空间**。`map_meta`/`layer_geometry` 使用的命名空间是字面量 `'basedata-map'`，并非 `RESOURCE_NAMESPACES` 中的 `'basedata'`。因此调用 `bump_for_resource('basedata')` **不会**清空这两个接口的缓存。需要显式 `bump('basedata-map')` 才会强制刷新。
4. **确认超时窗口**。元信息在 600 秒内、几何在 3600 秒内会优先命中旧值；如果期望立即生效但仍在窗口内，请耐心等待或显式 bump。
5. **检查 `cachever` 是否可写**。若 Redis 不可用，`_version()` 会捕获异常并返回 0，且 `cache.add` 也会失败回退；此时 `make_key` 会稳定输出 `v0`，相当于每次都未命中——这种情况下不会出现“旧几何”问题，而是每次重新计算。若在本地 Dev 环境看到陈旧值，通常是 Redis/LocMem 残留键导致。
6. **检查 `name` 匹配方式**。`layer_geometry` 用 `str(layer.get('name') or '') != name` 比较，大小写敏感。若前端传入的名称与数据库里不一致，会静默返回 404（`'图层不存在'`），看起来像「拉到了旧几何」的错觉。
7. **检查 `name` 是否为空**。若 `name` 为空，视图层会返回 400 而非 404，容易混淆。确认上游调用是否做了 `.strip()`。
8. **调试建议**：在测试中可以复用 `PLANE_FEATURES` 构造数据，对比 `featureCount`、`role`、`features` 三段输出，分别定位是元信息还是几何侧的问题。

**Section sources**
- [map_payload.py:21-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L21-L80)
- [views.py:600-614](file://BusinessCompetitionManagerWeb/apps/competition/basedata/views.py#L600-L614)
- [cache.py:20-61](file://BusinessCompetitionManagerWeb/apps/common/cache.py#L20-L61)

### 常见问题速查

| 问题 | 原因 | 解决 |
| --- | --- | --- |
| `map-settings` 返回 403 | 当前用户不是本比赛成员 | 使用比赛成员账号登录 |
| `map-layer` 返回 400 | 缺少 `name` 查询参数 | 补上图层名 |
| `map-layer` 返回 404 | 图层名不存在或大小写不匹配 | 从 `layers[].name` 精确复制 |
| 几何不更新 | `updated_at` 未变或缓存超时未到 | 重新导入或显式 `bump('basedata-map')` |
| 首屏卡顿 | 误以为要拉全量 layers | 遵循契约：meta 只渲染图例，geometry 按需拉 |
| 旧版本前端报错 | 老 bundle 读 `layer.features.length` | 后端保证 `features=[]` 兼容 |

## 结论

「地图配置与元信息 API」通过 `map_meta` / `layer_geometry` 两个端点，配合 `_stamp()` 驱动的版本号缓存键与两级超时，实现了**首屏只传 KB 级元信息、面几何按需懒加载**的设计目标。其关键约定是：

- `map-settings` 的 `layers[].features` **恒为空数组**，所有几何都必须通过 `map-layer?name=` 获取；
- 失效语义由 `MapSettings.updated_at` 决定，key 形如 `basedata-map:(cid, meta|layer, stamp)`；
- 元信息超时 600 秒、几何超时 3600 秒；
- 前端必须在图例勾选后再调用 `getMapLayer`，从而规避首屏数 MB 的网络与解析开销。

新增图层时，务必设置正确的 `role`、`color` 与 `visible`，这些字段直接指导前端的图例分类、渲染色彩与是否发起 geometry 请求。排查缓存问题时，重点检查 `updated_at` 是否变化、`name` 是否严格匹配，以及是否需要 `bump('basedata-map')` 主动刷新。