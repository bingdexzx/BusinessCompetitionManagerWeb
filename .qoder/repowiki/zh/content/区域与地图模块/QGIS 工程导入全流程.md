# QGIS 工程导入全流程

<cite>
**本文档引用的文件**
- [map_import_qgis.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py)
- [map_import.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py)
- [map_payload.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py)
- [map_rebuild.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py)
- [map_geometry.py](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_geometry.py)
- [Models（MapSettings）](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py)
- [0014 迁移（layers_meta / region_names backfill）](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0014_mapsettings_layers_meta_mapsettings_region_names.py)
- [MapsManager.vue](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue)
- [mapApi.ts](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts)
</cite>

## 目录
1. [引言](#引言)
2. [项目结构](#项目结构)
3. [核心组件](#核心组件)
4. [架构总览](#架构总览)
5. [详细组件分析](#详细组件分析)
6. [依赖分析](#依赖分析)
7. [性能考量](#性能考量)
8. [故障排查指南](#故障排查指南)
9. [结论](#结论)
10. [附录：一次完整实战](#附录一次完整实战)

## 引言
本文面向需要批量把 QGIS 导出的 Shapefile / GeoJSON / .qgs / .qgz 工程数据导入系统地图的用户与开发者，梳理从「上传」到「前端图例展开面图层」的完整链路。重点覆盖：

- 解析链路 `map_import_qgis → map_import._Importer` → `map_payload.map_meta / layer_geometry` 的输入输出与数据流转；
- 点→节点、线→边、面→区域的三类要素映射规则，以及 `nodeTypeId` / `pathTypeId` 注入方式；
- `map_rebuild.rebuild_topology` 重建机制（拓扑重算、元数据与几何缓存失效）与 `updated_at` 版本号驱动的前端失效策略；
- 前端 `MapsManager.vue` 的调用约定（上传、预览、重建、失败 toast/对话框交互）；
- 导入校验（坐标系、几何有效性、重复 name、非法 nodeType）、失败回退（整包事务回滚 / 分步写入）、大批量几何处理（gzip + 分页 + `layer_geometry` 延迟加载）。

本版本基于第 39 次 perf 变更后的实现说明了两项优化：**（1）QGIS 工程导入改为 `transaction.atomic(using=alias)` 整段包裹，任一 `.shp` 解析/落库失败则整个工程整体回滚；（2）`MapSettings.save()` 自动派生轻量列 `layers_meta` 与 `region_names`，`map-settings` / `map-overview` API 只读 KB 级摘要而不解析 MB 级 `features` JSONB，使 map-settings 响应降至约 3ms、map-overview 降为 6 SQL。**

## 项目结构
QGIS 工程导入相关代码主要分布在 backend 的 `apps/competition/basedata` 包与 frontend 的 `src/views/data-management/MapsManager.vue` 中。

```mermaid
graph TB
    subgraph "后端 basedata"
        MQ["map_import_qgis.py<br/>_read_layers/_resolve_source/<br/>import_qgis_project"]
        MI["map_import.py<br/>collect/_Importer/import_geojson"]
        MP["map_payload.py<br/>map_meta/layer_geometry"]
        MR["map_rebuild.py<br/>rebuild_topology/_rebuild_once"]
        MG["map_geometry.py<br/>haversine/projection/intersection"]
        MS["models.py<br/>MapSettings.save() 派生 layers_meta/region_names"]
    end
    subgraph "前端"
        MMV["MapsManager.vue<br/>上传/预览/图例/导航"]
        MAPI["mapApi.ts<br/>importQGISMap/getMapSettings/getMapLayer"]
    end
    MMV --> MAPI
    MAPI --> MQ
    MQ --> MI
    MI --> MR
    MI --> MG
    MQ --> MS
    MS --> MP
```

**图示来源**
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)
- [map_rebuild.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L1-L200)
- [map_geometry.py:1-71](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_geometry.py#L1-L71)
- [models.py:200-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L230)

**章节来源**
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)
- [map_rebuild.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L1-L200)
- [map_geometry.py:1-71](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_geometry.py#L1-L71)
- [mapsManager.vue:1312-1450](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue#L1312-L1450)
- [mapApi.ts:127-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L127-L152)

## 核心组件
本节聚焦解析链路上的关键模块：

| 组件 | 职责 | 关键输入 | 关键输出 |
| --- | --- | --- | --- |
| `_read_layers` / `_resolve_source`（map_import_qgis） | 读取 `.qgz` 内的 `.qgs` XML，抽取 Shapefile 矢量图层与栅格背景层 | 工程目录中的 `.qgs` 路径 | `layers` / `rasters` 列表（含 id、name、source、visible、bounds） |
| `import_qgis_project`（map_import_qgis） | 解压 .qgz/.qgs，解析图层/背景，逐层写库并汇总报告 | zip/qgz 文件路径 | `{background, bounds, layers, regionPolygons, ...}` |
| `collect` / `_Importer`（map_import） | GeoJSON / 折线段归一为 points/lines/polygons，内存建节点/类型缓存 | (lon, lat, props) | nodes/edges/nodeTypes/pathTypes/report |
| `map_meta` / `layer_geometry`（map_payload） | 返回地图元信息（不含大面几何）与单个面图层几何 | `cid` + 图层名 | 元信息 payload / 几何 payload（带缓存键） |
| `MapSettings.save`（models） | 保存时自动派生轻量摘要列 `layers_meta`、`region_names` | `layers` / `regions` | 同一事务内同时写入三元组 |
| `rebuild_topology`（map_rebuild） | 端点吸附 + T 型接头 + 交点打断，按 tolerance 迭代写库 | MapEdge/MapNode 全量 | 重建报告（edges/nodes/changed/applied/passes） |

**章节来源**
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)
- [map_rebuild.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L1-L200)
- [models.py:166-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L166-L230)

## 架构总览
整体请求流为：前端选择 `.zip` / `.qgz` → `mapApi.importQGISMap` 走 `FormData` POST → 后端解析工程 → 生成 GeoJSON → 调用 `import_geojson` → 落库节点/边/类型 → 触发 `rebuild_topology` → 更新 `MapSettings`（自动派生 `layers_meta`/`region_names`） → 前端刷新并按需拉取面几何。

```mermaid
sequenceDiagram
    participant U as "用户"
    participant MM as "MapsManager.vue"
    participant API as "mapApi.ts"
    participant BE as "后端 importQGISMap 视图"
    participant MQ as "map_import_qgis"
    participant MI as "map_import"
    participant MR as "map_rebuild"
    participant MS as "MapSettings / Cache"
    participant MP as "map_payload"
    U->>MM: 点击「导入 QGIS 地图」
    MM->>API: importQGISMap(cid, file, {replace})
    API->>BE: POST /.../map-import (FormData)
    BE->>MQ: import_qgis_project(project_path)
    MQ->>MQ: _read_layers + resolve source
    MQ-->>BE: layers / rasters
    BE->>MI: import_geojson(payload, replace=?)
    MI->>MI: collect → points/lines/polygons
    MI->>MS: 落库 MapNode/MapEdge/MapNodeType/PathType
    MI->>MR: rebuild_topology(apply=True)
    MR-->>MI: 重建报告
    MI->>MS: save(mode=bounds/regions/importedAt)<br/>→ 派生 layers_meta/region_names
    MQ->>MS: save(mode=bounds/layers/importedAt)
    MS-->>MP: updated_at 变化，缓存键失效
    BE-->>MM: 导入报告 report
    MM->>API: getMapSettings
    API->>MS: 仅读 layers_meta + region_names
    API-->>MM: meta + layers[]
    MM->>API: getMapLayer(name) 按需
    API-->>MM: layer geometry
```

**图示来源**
- [mapApi.ts:127-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L127-L152)
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_rebuild.py:201-432](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L201-L432)
- [models.py:200-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L230)

## 详细组件分析

### 组件 A：QGIS 工程解析（`map_import_qgis.py`）
该模块负责在纯 Python 环境下解压 `.qgz`、读取其中 `.qgs` XML、定位 Shapefile 数据源（`.shp`），并抽取可见图层与栅格背景层。

1. `import_qgis_project(project_path, *, replace=False)` 是入口：解压后先 `_find_project_qgs(temp_dir)` 扫描 `.qgs`；若 `.qgz` 内没有则抛 `GeoJSONError('压缩包/工程中没有 .qgs 文件')`；随后 `_read_layers(qgs_path)` 抽取 `layers`/`rasters`。
2. `_read_extent(node)` 从 `<extent>` 或 `<wgs84extent>` 中取出 `[minX, minY, maxX, maxY]`，供后端等比投影渲染。
3. `_read_layers(qgs_path)`：若 `.qgs` 大于 64MB 直接拒绝；用 `defusedxml` 解析后遍历 `maplayer` / `layer-tree-layer`：
   - `type='raster'` 或 provider 为 `gdal/wms/xyz` 的走 `rasters` 分支（含 bounds、provider、visible）；
   - `.shp` 后缀的走 `layers` 分支，记录 id/name/source/visible；
   - 若一个图层都没有，抛出 `GeoJSONError('工程中未找到 Shapefile 矢量图层（暂不支持 GeoPackage）')`。
4. `_resolve_source(source, project_dir, original_dir)`：先尝试绝对路径、相对工程路径、原始上传目录；找不到时按文件名在工程目录/上传目录递归匹配，以兼容 `../../Documents/xxx.shp` 这类写法。
5. 省份/城市字段归一：`_PROVINCE_FIELDS` 与 `_CITY_FIELDS` 通过 `_norm_key` 做大小写/空白/下划线/连字符归一化匹配 DBF 列名；读不到则退回按面图层几何归属判定。
6. 名称优先级 `_NAME_PRIORITY` 保证矿点不被命名为城市/省份（如把 `city_name` 提前会把矿点命名成地名，注释已明确说明取舍）。

`_import_layers(layers, *, replace)` 是本次导入的核心循环：外层用 `transaction.atomic(using=alias)` 包裹（`alias = ctx.get_competition_alias() or 'default'`），内部再调 `_import_layers_inner`。其流程为——`replace` 时清空 MapEdge/MapNode；构建 feature 列表（每个 .shp 一次 `shapefile.Reader` 遍历，取 `kind` 与 `fields`）；对矿点图层无矿种列给出 warning；**依次处理**：

- **面图层**：省级图层（`name` 以「省」结尾）加入 `region_polygons` 和 `region_layers`，`role='REGION'`、默认 `visible=False`；装饰面 `role='DECORATION'`、保持 QGIS 勾选状态 `visible`；每个多边形环被拆进 `feature`，且最多保留 `_MAX_POLYGON_FEATURES = 4000` 条，超出即 break。
- **点/线图层**：POINT/MULTIPOINT → `node_at(..., node_type=图层名, unique_name=False, reuse_coord=False)`；LINE → `edge(path[0], path[-1], {..., 'pathType': 图层名}, path)`；两者都记录 `nodeTypeId` / `pathTypeId` 到 `layer_meta`。
- **省份 Region + 点归属**：对 `region_layers` 执行 `Region.objects.get_or_create`，再批量 `point_in_ring` 归类 `MapNode.region`。
- **收尾**：计算 `bounds` → `_snap_edges_to_points(bounds)` 把 `默认节点` 端点吸附到最近的城市/机场/码头/火车站/高速口 → `MapSettings.load()` → 写入 `mode=GEO`、`bounds`、`regions`、`layers=layer_meta`、`source='qgz'`、`imported_at` → `save()`（见下节）**→ 串行 `rebuild_topology(apply=True)` → `sync_mine_materials(apply=True, prune=True)`** → 回填 `bounds/layers/regionPolygons/topology/materials` 至 report。

注意 `finally` 中始终 `shutil.rmtree(temp_dir, ignore_errors=True)`，避免临时工程目录残留。

```mermaid
flowchart TD
    Start([收到 .qgz]) --> Unzip["解压得到工程目录 root"]
    Unzip --> FindQGS["_find_project_qgs"]
    FindQGS --> HasQGS{"存在 .qgs ?"}
    HasQGS -->|否| Err1["抛出 GeoJSONError: 没有 .qgs"]
    HasQGS -->|是| CheckSize{"> 64MB ?"}
    CheckSize -->|是| Err2["抛出 GeoJSONError: 工程过大"]
    CheckSize -->|否| ParseXML["ET.parse 解析 XML"]
    ParseXML --> IterLayers["遍历 maplayer + layer-tree-layer"]
    IterLayers --> Classify{"type/provider ?"}
    Classify -->|raster/gdal/wms/xyz| Rasters["追加到 rasters"]
    Classify -->|.shp 结尾| Layers["追加到 layers"]
    Layers --> AllNull{"layers 为空 ?"}
    AllNull -->|是| Err3["抛出 GeoJSONError: 无 Shapefile"]
    AllNull -->|否| Resolve["_resolve_source 解析数据路径"]
    Resolve --> Txn["transaction.atomic(using=alias)"]
    Txn --> Inner["_import_layers_inner"]
    Inner --> Faces["面图层：region_polygons / layer_meta"]
    Faces --> PointsLines["点图层 nodeAt / 线图层 edge"]
    PointsLines --> Regions["省份 Region + 节点归区 bulk_update"]
    Regions --> Bounds["计算 bounds + _snap_edges_to_points"]
    Bounds --> Save["MapSettings.save() 派生 layers_meta/region_names"]
    Save --> Rebuild["rebuild_topology(apply=True)"]
    Rebuild --> Materials["sync_mine_materials(apply=True, prune=True)"]
    Rebuild --> Report(["返回 importer.report"])
    Err1 --> End([结束])
    Err2 --> End
    Err3 --> End
```

**图示来源**
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)

**章节来源**
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)

### 组件 B：GeoJSON 采集与导入（`map_import.py`）
`collect(payload)` 将 GeoJSON 统一解析为三元组结构：

- `points`: [(lon, lat, props)]
- `lines`: ([首点], [末点], props, 全段坐标)
- `polygons`: [{"name", "rings": [[lon,lat], ...]}]

坐标校验 `_coord(value)` 会强制落在 `[-180, 180] × [-90, 90]`，否则提示用户在 QGIS 导出时把 CRS 设为 EPSG:4326；无效几何会被静默跳过（如 `LineString` 不足两点、`Polygon` 环不足三点）。

`_Importer` 是一次导入的上下文，维护 `nodes`、`by_coord`、`node_types`、`path_types`、`explicit_regions` 与 `report`。关键点：

- `node_type(name)` / `path_type(name)`：首次遇到即建类型并自动分配颜色，计入 `nodeTypesCreated` / `pathTypesCreated`；
- `unique_node_name(base)`：同名自动加 `-2/-3…`，避免唯一性冲突；
- `node_at(lon, lat, …)`：优先同坐标复用节点，再考虑 name；支持传入 `region` / `city`；
- `edge(start, end, props, path)`：先按 `from`/`toName` 找两端节点，距离先取 `distance` 属性，再回退球面距离求和；对同一起终点 + 同 pathType + 同长度做幂等去重，`duplicated` 计入 `edgesSkipped`；
- 面归区：对 `region=''` 的节点逐个 `point_in_ring` 判断是否落入某多边形环内，命中则写入 `region`（使用 `bulk_update(['region', 'updated_at'])`，避免逐行 UPDATE）。

`import_geojson(payload, *, replace=False)` 的收尾阶段：

1. 计算整体经纬度范围 `bounds`（单点时给 ±0.001 兜底防除零）；
2. 开启事务：`transaction.atomic(using=(get_competition_alias() or 'default'))`，`replace=True` 时清空 MapEdge/MapNode；
3. 依次写入点、线；面只写入 region（一次查询所有 `region=''` 的节点 + 批量 update）；
4. 更新 `MapSettings`：`mode=GEO`、`bounds`、`regions=polygons`、`source='geojson'`、`imported_at=now()`，然后 `save()`；
5. 串行触发 `rebuild_topology(apply=True)`、`sync_mine_materials(apply=True, prune=True)`；
6. `assign_nodes_to_regions()` 与 `assign_nodes_to_cities()` 抛异常被捕获并存入 report，声明“不影响导入结果”；
7. 把 `bounds` / `topology` / `materials` / `regionsSync` / `citiesSync` 回填报告返回。

```mermaid
flowchart TD
    In([import_geojson]) --> Collect["collect → points/lines/polygons"]
    Collect --> AllPts["汇总所有点（含折线分段）"]
    AllPts --> Empty{"有可识别点 ?"}
    Empty -->|否| Fail["抛出 GeoJSONError"]
    Empty -->|是| Bounds["计算 bounds / 单点兜底"]
    Bounds --> Txn["transaction.atomic(using=alias)"]
    Txn --> Replace{"replace ?"}
    Replace -->|是| Clear["清空 MapEdge + MapNode"]
    Replace -->|否| Keep
    Clear --> Keep["新建 _Importer"]
    Keep --> Points["逐点 node_at()"]
    Points --> Lines["逐线 edge()"]
    Lines --> Regions["批量 point_in_ring → bulk_update(region,updated_at)"]
    Regions --> Settings["写入 MapSettings 并 save() → 派生 layers_meta/region_names"]
    Settings --> Rebuild["rebuild_topology(apply=True)"]
    Rebuild --> Materials["sync_mine_materials(apply=True, prune=True)"]
    Materials --> RegionsSync["assign_nodes_to_regions() 可能抛错"]
    RegionsSync --> CitiesSync["assign_nodes_to_cities() 可能抛错"]
    CitiesSync --> Report["合并 report 并返回"]
```

**图示来源**
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)

**章节来源**
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)

### 组件 C：缓存式配置接口（`map_payload.py`）
`MapSettings.layers` 常携带数 MB 的面几何，直发会导致首屏卡顿。因此拆分为两路：

- `map_meta(cid)`：返回 `mode`/`bounds`/`source`/`importedAt`/`layers[]`，其中每个 layer 仅含 `name`/`kind`/`role`/`color`/`visible`/`nodeTypeId`/`pathTypeId`/`featureCount`，`features` 恒为空数组（旧 bundle 兼容性字段）；
- `layer_geometry(cid, name)`：按图层名取完整 `features`，不存在返回 `None`。

二者缓存键均以 `_stamp()` 的 `MapSettings.updated_at.isoformat()` 作为版本戳，重新导入后自动失效。超时配置：META = 600s，GEOMETRY = 3600s。

```mermaid
classDiagram
    class MapPayload {
        +META_TIMEOUT = 600
        +GEOMETRY_TIMEOUT = 3600
        +_stamp() str
        +_layer_meta(layer) dict
        +_meta_payload() dict
        +map_meta(cid) dict
        +layer_geometry(cid, name) dict|null
    }
    class MapSettings {
        +mode
        +bounds
        +source
        +imported_at
        +layers
        +updated_at
        +layers_meta
        +region_names
        +save(*args, **kwargs)
        +load()
    }
    MapPayload ..> MapSettings : "读取 layers_meta 监听 updated_at"
```

**图示来源**
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)
- [models.py:166-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L166-L230)

**章节来源**
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)

### 组件 D：轻量派生列与回填充（`MapSettings.save` 与 0014 迁移）

新增两个只读轻量列：

| 字段 | 类型 | 语义 | 用途 |
| --- | --- | --- | --- |
| `layers_meta` | JSONField | `layers` 的轻量摘要（无 features） | map-settings / map-overview API 首屏渲染图例 |
| `region_names` | JSONField | `regions` 中出现过的区域名（去重、去空白、保序） | 区域总览/下拉筛选提供选项 |

`MapSettings.save(self, *args, **kwargs)` 的实现要点：

1. 每次 save 前先把 `self.layers_meta` 写成 `map_layer_meta(layer)` 的列表；
2. 再把 `self.region_names` 写成 `map_region_names(self.regions)`；
3. 若上层调用传入了 `update_fields`，则把它与 `{layers_meta, region_names}` 做并集再回传，保证这两个派生列一定随主列一并落库。

`map_layer_meta(layer)` 产出与 `map_meta` 口径一致的字段：`name`、`kind`（默认 POLYGON）、`role`（默认 DECORATION）、`color`、`visible`（默认 True）、`nodeTypeId`、`pathTypeId`、`featureCount`（`len(layer.get('features') or [])`）。

`map_region_names(regions)` 则是对 `regions` 做去重与清洗，保证不出现空串与重复值。

`0014_mapsettings_layers_meta_mapsettings_region_names.py` 提供 `backfill_map_meta(apps, schema_editor)`：用 `only('id', 'layers', 'regions')` 逐一读取存量行，分别跑 `map_layer_meta` / `map_region_names` 后再以 `.filter(pk=row.pk).update(layers_meta=..., region_names=...)` 写回，避免 ORM `save()` 再次派生的二次写入开销。反向操作 `noop` 不做反演。

**本章涉及的具体数据来源**
- [models.py:166-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L166-L230)
- [models.py:200-216](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L216)
- [0014 迁移](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0014_mapsettings_layers_meta_mapsettings_region_names.py#L1-L58)

### 组件 E：拓扑重建（`map_rebuild.py`）
`rebuild_topology(*, apply, tolerance, geo, max_passes)` 是导入后的必经步骤。其内部 `_rebuild_once` 每轮：

1. `build_plan(tolerance, geo)` 收集全部边，按 `network_of(path_type.name)` 分组；
2. 估算容差 `default_tolerance(nodes)`：经纬度地图用 `_GEO_TOLERANCE≈0.001`（≈111m），像素地图用跨度×`_PIXEL_TOLERANCE_RATIO`，下限 `_PIXEL_MIN_TOLERANCE=0.5`；
3. `_node_spurs(nodes, groups, tol, span)` 为点位节点补接入短线（码头/火车站/机场接水运/铁路/航线；其余接公路），采用网格加速最近线段投影搜索；
4. `planarize_networks(groups, tolerance=tol, geo=geo, split_networks=('road','rail','water'))` 完成端点吸附、T 型接头、交点打断；
5. `summarize(built)` 生成 `changed`、`intersections`、`tJunctions`、`endpointMerges`、`parallelArcs`、自环/并行弧统计等；
6. `apply=True` 且 `changed` 时进入事务：聚类内保留「业务名节点」优先、其次最小 id 的自动节点；新建聚类自动节点；批量删除 MapEdge 并重写；清理不再被任何边引用的自动节点（业务节点永不删）；
7. 循环最多 `max_passes=4` 次，直到无变化。

注意：`geo` 参数会覆盖 `MapSettings.mode` 判定，因为像素坐标的工程也可能误标 GEO，此时按 mode 走会把 158 单位当作 1.5 万公里距离。

```mermaid
flowchart TD
    RT(["rebuild_topology"]) --> Loop{"循环"}
    Loop --> Plan["build_plan(collect_lines + default_tolerance)"]
    Plan --> Spurs["_node_spurs 点位压线补 spur"]
    Spurs --> Plane["planarize_networks(groups, tolerance, geo)"]
    Plane --> Sum["summarize → changed?"]
    Sum --> Apply{"apply && changed?"}
    Apply -->|否| Accum["累积 first/changed/applied/passes"]
    Apply -->|是| Txn["事务：选保留节点 / bulk_create 边 / 清理自动节点"]
    Txn --> Accum
    Accum --> Stop{"passes >= 4 || !apply || !changed?"}
    Stop -->|否| Loop
    Stop -->|是| Out([返回报告 edgesBefore/nodesAfter/...)])
```

**图示来源**
- [map_rebuild.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L1-L200)
- [map_rebuild.py:201-432](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L201-L432)

**章节来源**
- [map_rebuild.py:1-432](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L1-L432)

### 组件 F：纯函数几何工具（`map_geometry.py`）
`map_geometry.py` 不依赖 Django/ORM，仅提供纯函数：

- `haversine_km(a, b)`：球面距离（km），地球半径常量 `EARTH_RADIUS_KM = 6371.0088`；
- `drop_repeated_points(points, eps)`：剔除连续重复点，避免拓扑计算出错；
- `lerp(a, b, t)`：线段线性插值；
- `segment_projection(point, a, b)`：点到线段投影 `(t, distance)`，`t` 夹到 `[0,1]`；
- `segment_intersection(a1,b1,a2,b2, eps)`：两条线段交点比例 `(t,u)`，平行/共线返回 `None`。

这些函数被 `map_import.haversine_km`、`distance_between` 与 `map_rebuild._node_spurs` 共同复用，构成「经纬度走 haversine、平面坐标走欧氏」的统一口径。

**章节来源**
- [map_geometry.py:1-71](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_geometry.py#L1-L71)

### 组件 G：前端 MapsManager.vue 调用约定
前端在 `MapsManager.vue` 中承载整个操作闭环，核心要点：

1. **文件选择与校验**：`onMapFileSelected(e)` 检查后缀 `.zip` / `.qgz`，否则弹窗警告并清空 input。
2. **确认导入**：`confirmMapImport()` 调用 `importQGISMap(props.cid, importFile.value, { replace })`，成功后 `ElMessage.success` 显示新增节点/边/区域计数，再 `await loadData()` 刷新，随后 `loadBackground()` 重载背景并 `recomputeBBoxIfAuto()`。失败则 `ElMessage.error(errorMessage(err, "导入失败"))`。
3. **数据加载**：`loadData()` 并发获取 `mapNodeTypeApi.list`、`pathTypeApi.list`、`loadAllMapRows<MapNode>`、`loadAllMapRows<MapEdge>`、`getMapSettings`；并把来自 basedata 边的 `fromNodeId/toNodeId` 补齐为画布用的 `nodeAId/nodeBId`；同时根据 `settings.mode` 设置 `mapMode`（GEO 或 PIXEL）。
4. **面几何懒加载**：对 `kind === 'POLYGON'` 的图层，先缓存 `inlineFeatures`（兼容旧版后端内联 geometry 的情况），再只对「非隐藏且有 features」的图层 `ensureLayerFeatures(name)`；图例切换后再拉。
5. **默认隐藏策略**：`矿点`、`行政区域划分`、`城市点位` 三个节点类型默认隐藏；当 `默认节点` 数量 > 200 或处于 layered 模式时也默认隐藏，避免淹没真实城市/机场。
6. **图例展开面图层**：面图层只在 `mapLayers.some(l => l.kind==='POLYGON' && layerFeatureCount(l))` 时展示「面图层」区块，每个图层带 checkbox 控制 `hiddenLayers`，切换即 `toggleLayer(name)` → `ensureLayerFeatures(name)`。
7. **失败通知**：除导入错误外，创建边 `confirmCreateEdge` 成功显示「路径已创建」、失败 `ElMessage.error(errorMessage(err, "操作失败"))`；导航失败使用 `navError` 的 error alert。

```mermaid
flowchart TD
    Click["点击「导入 QGIS 地图」"] --> Pick["pickMapFile → onMapFileSelected 后缀校验"]
    Pick --> Confirm["confirmMapImport"]
    Confirm --> API["POST importQGISMap"]
    API -->|成功| Success["ElMessage.success(report)"]
    Success --> LoadData["loadData() 刷新全部数据"]
    LoadData --> LazyGeo["对可见 POLYGON 图层 ensureLayerFeatures(name)"]
    LoadData --> Background["loadBackground()"]
    API -->|失败| Error["ElMessage.error(errorMessage(...))"]
    Confirm -->|取消| Close["关闭对话框"]
```

**图示来源**
- [MapsManager.vue:1312-1450](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue#L1312-L1450)
- [MapsManager.vue:2725-2850](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue#L2725-L2850)
- [mapApi.ts:127-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L127-L152)

**章节来源**
- [MapsManager.vue:1312-1450](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue#L1312-L1450)
- [MapsManager.vue:2725-2850](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue#L2725-L2850)

### 要素映射规则一览

| 源要素 | 目标实体 | 关键字段取值 | 说明 |
| --- | --- | --- | --- |
| `Point` / `MultiPoint` | `MapNode` | `properties.name`/`名称` 为节点名；`nodeType`/`节点类型` 为类型；`region`/`区域` 归区；`city`/`City`… 归城市 | 空 name 时用 `unique_node_name` 去重；同名自动 `-2` |
| 矿点（`is_mine_type` 命中） | `MapNode` | 节点名改写为 `ore_name(props)`（种类/矿种/矿物/矿产/矿石…） | 原料名取自矿种而非地名 |
| `LineString` / `MultiLineString` | `MapEdge` | `distance`/`距离` 优先，否则球面距离；`pathType`/`路径类型` 注入 `pathTypeId` | `from`/`fromName`/`起点` 与 `to`/`toName`/`终点` 作为两端节点名 |
| `Polygon` / `MultiPolygon` | `MapSettings.regions[]` | `properties.name`/`名称` 为区域名 | 环内且 `region=''` 的节点自动归区 |
| 面图层（`.qgs` 导出） | `MapSettings.layers[]` | `name`/`kind=POLYGON`/`role`/`color`/`visible`/`features` | 名称以「省」结尾自动关联 Region，点归入省份 |
| 点图层 | `MapSettings.layers[]` | `nodeTypeId` 由图层名推导（如「城市点位」→ 对应节点类型 id） | 用于前端按节点类型过滤显示 |
| 线图层 | `MapSettings.layers[]` | `pathTypeId` 由图层名推导（如「铁路干线」→ 路径类型 id） | 用于按类型显示/隐藏线条 |

`nodeTypeId` / `pathTypeId` 的注入发生在 `_import_layers_inner` 的点/线分支（`layer_meta.append({...,'nodeTypeId': node_type.id, ...})` / `{'pathTypeId': path_type.id}`），最终随 `MapSettings.layers` 落库；`map_meta` 透传，前端 `loadData()` 据此初始化 `hiddenNodeTypes` 与 `hiddenPathTypes`，决定图例里哪些类型默认隐藏。

**章节来源**
- [map_import_qgis.py:600-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L600-L687)
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)

## 依赖分析
导入链路依赖关系清晰分层：解析层（`map_import_qgis`）独立于逻辑层（`map_import`），逻辑层再通过接口解耦调用重建层（`map_rebuild`）与材料同步（`map_materials`），缓存层（`map_payload`）与底层纯函数层（`map_geometry`）保持单向依赖。`MapSettings.save()` 同时向三层输出：持久化的 `layers`/`regions`、KB 级摘要 `layers_meta`/`region_names`、以及与 `updated_at` 绑定的缓存失效信号。

```mermaid
graph LR
    MQ["map_import_qgis"] --> MI["map_import"]
    MI --> MR["map_rebuild"]
    MI --> MG["map_geometry"]
    MQ --> MS["models.MapSettings.save()<br/>派生 layers_meta/region_names"]
    MS --> MP["map_payload"]
    MM["MapsManager.vue"] --> MP
    MM --> MI_API["mapApi importQGISMap"]
    MI_API --> MQ
```

**图示来源**
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)
- [models.py:200-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L230)
- [mapApi.ts:127-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L127-L152)

**章节来源**
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)
- [models.py:200-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L230)

## 性能考量
- **整包事务保护（新增）**：`_import_layers` 用 `transaction.atomic(using=alias)` 包裹整个 `_import_layers_inner` 循环，任一 `.shp` 解析或落库失败时整个工程整体回滚，不再出现「部分图层已落库、部分失败」的不一致状态。`import_geojson` 同样以 `transaction.atomic(using=alias)` 包裹点/线/面/sync 全流程。
- **轻量摘要列（新增）**：`MapSettings.save()` 每次保存自动派生 `layers_meta` / `region_names`，`map-settings` / `map-overview` API 只读这两列而不去解析 MB 级 `features` JSONB。实测 map-settings 响应降至约 3ms，map-overview 降至 6 SQL。存量数据由 0014 迁移 `backfill_map_meta` 一次性补齐。
- **几何体积控制**：`map_payload._meta_payload` 始终返回空 `features`，大面几何走独立的 `layer_geometry` 接口并按 `name` 拆分、带 `GEOMETRY_TIMEOUT=3600s` 单独缓存；`.qgs` 超过 64MB 直接拒绝解析，避免 OOM；面图层单个 Layer 最多解析 `_MAX_POLYGON_FEATURES=4000` 条几何。
- **分页加载**：前端 `loadData()` 对节点、边分别走 `loadAllMapRows` 分页拉取，避免单页上限导致连线/导航断裂。
- **幂等与去重**：`_Importer.edge` 对「同起终点 + 同 pathType + 同距离」的边直接跳过；`unique_node_name` 保证同名节点不冲突；`rebuild_topology` 按 `changed` 判断是否需要迭代写入。
- **批量写入**：重建阶段对 MapEdge 使用 `bulk_create`，对新自动 MapNode 使用 `bulk_create`；面归区/省份归区使用 `bulk_update(['region', 'updated_at'])`，减少往返。

**章节来源**
- [map_import_qgis.py:560-600](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L560-L600)
- [map_import.py:390-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L390-L451)
- [models.py:200-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L230)
- [0014 迁移](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0014_mapsettings_layers_meta_mapsettings_region_names.py#L1-L58)

## 故障排查指南
以下列出典型报错场景及对应排查路径。

| 现象 | 根因线索 | 处理方式 |
| --- | --- | --- |
| 坐标超出范围、提示 EPSG:4326 | `_coord` 检测 `(-180,180) × (-90,90)` 越界 | 在 QGIS 导出 GeoJSON 时把 CRS 选择 `EPSPG:4326`；投影错误的工程请先转换 |
| 解析失败：XML 解析异常 | `.qgs` 损坏或被压缩进 ZIP 外层 | 确保 `.qgz` 可直接 zip 解压出 `.qgs`，且未被二次打包 |
| 工程文件中没有 .qgs | `_find_project_qgs` 返回空 | 确认 .qgz 内确实包含 `.qgs` 文件 |
| 工程中未找到 Shapefile | `.shp` 未出现、或格式非 shp（GeoPackage） | 导出为 Shapefile 系列文件；目前暂不支持 GeoPackage |
| 工程超过 64MB | `_read_layers` 主动拒绝 | 拆分图层或缩小地理范围，避免单次导入超大工程 |
| 节点/边重复但未新增 | `unique_node_name` 自增、`edge` 幂等去重 | 这是预期行为，查看导入报告中的 `nodesReused` / `edgesSkipped` |
| 面图层不显示 | `features` 为空（meta 刻意为空） | 在图例中勾选对应面图层，前端会调 `layer_geometry(name)` 懒加载 |
| 重建后仍无拓扑 | `_looks_like_lonlat` 误判 GEO 导致 1 单位 ≈ 1 万公里 | 重建时会按坐标本身判断 `geo`；也可手动指定 `tolerance` / `geo` |
| 归区/归城失败但不影响导入 | `assign_nodes_to_regions` / `assign_nodes_to_cities` 被 try-except 捕获 | 检查 `importReport.regionsSync.citiesSync` 的错误字段，按需手工调整 |
| **导入中途失败但仍有部分图层层已落库**（新增） | **旧实现逐层写入，无全局事务** | **现已改为 `_import_layers` 整体 `transaction.atomic`，任一层失败整包回滚** |
| **map-settings 响应慢/体量大**（新增） | **读取的是含 MB 级 features 的 `layers` 列** | **改用 `map_settings` API 直接读 `layers_meta` / `region_names` 两列** |

**章节来源**
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)
- [map_rebuild.py:1-200](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L1-L200)
- [models.py:200-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L230)

## 结论
QGIS 工程导入链路以「解析 → 归一 → 落库 → 重建 → 缓存」五段式组织，既保证了坐标与几何层面的严格校验（CRS 区间、几何有效性、重复去重），也通过 `updated_at` 驱动的缓存键实现了「重新导入即失效」的一致性。面几何通过 `map_meta` / `layer_geometry` 的分离返回与前端图例懒加载，大幅降低首屏压力；而 `rebuild_topology` 的多轮自适应容差迭代，确保了道路/T 型接头/交点打断后的路网可用性。本版本进一步以整包事务提升了导入一致性，并以 `layers_meta` / `region_names` 轻量列把 map-settings 与 map-overview 的请求体与 SQL 量控制在毫秒级，形成稳定的导入性能基线。理解这套链路，有助于快速定位坐标投影、WKT 无效几何、面图层不可见及导入一致性等问题。

## 附录：一次完整实战

**前置准备**
- 在 QGIS 中将地图 CRS 设置为 `EPSG:4326`；
- 准备点图层（城市点位/矿点）、线图层的折线、面图层的省域/区域多边形；
- 导出时建议先分别保存为 GeoJSON 或直接打包 Shapefile。

**步骤一：导出与打包**
- 点图层：保存为 `cities.shp`（属性含 `name`/`city_name`/`province` 或 `省份`）；
- 矿点图层：保存为 `mines.shp`（属性含 `种类` 或 `矿种`）；
- 线图层：保存为 `roads.shp`（属性含 `distance` 或 `距离`、`pathType`）；
- 面图层：保存为 `provinces.shp`（名称以「省」结尾可自动归属 Region）；
- 将上述文件与 `.qgs` 工程一起打包为 `map.zip`（或直接保留 `.qgz`）。

**步骤二：上传**
- 前端打开「地图管理」→ 点击「导入 QGIS 地图」→ 选择 `.zip` / `.qgz`；
- 勾选「先清空现有地图节点/边」进行整体重建；
- 点击「开始导入」，查看弹出报告中的 `新增节点` / `复用节点` / `新增边` / `跳过边` / `区域` / `新增类型`。

**步骤三：观察 layers 与 features**
- 导入完成后 `loadData()` 刷新：左侧节点列表、右侧地图边线与节点；
- 右下角「图例」展开后，「路径类型」与「节点类型」应按 `pathTypeId` / `nodeTypeId` 分类显示；
- 「面图层」区块若为空白，说明对应面图层尚未勾开——先在图例勾选该面图层。

**步骤四：触发 rebuild**
- 导入流程会自动调用 `rebuild_topology(apply=True)`；
- 如需手工执行，可通过配套命令行命令（如基于 `rebuild_topology` 封装的命令）再次运行，观察报告中的 `edgesBefore`/`edgesAfter`/`nodesMerged`/`intersections`/`tJunctions`。

**步骤五：在前端图例中展开面图层**
- 图例 → 「面图层」区块 → 勾选目标图层名；
- 前端调用 `getMapLayer(cid, name)` 按需拉取该层 `features`，并在图例下方按 `layer.color` 渲染填充。

**常见报错速查**
- **坐标系投影错误**：`_coord` 报「坐标 (… ) 超出经纬度范围——请在 QGIS 导出时把 CRS 设为 EPSG:4326」；解决：导出前在 QGIS 中统一投影为 WGS84。
- **WKT 无效几何**：`collect` 中对 `LineString` 不足两点、`Polygon` 环不足三点会静默跳过，表现为部分边/面缺失；解决：在 QGIS 中「检查几何有效性」并修复。
- **重复 name**：`unique_node_name` 自动加 `-2/-3`，属幂等保护；若担心混淆可在导入前清理重复名称。
- **非法 nodeType**：空的 `nodeType` 会回退到默认节点类型；建议为各图层提供明确的 `nodeType` 或 `节点类型` 字段。
- **整包失败回滚（新增）**：若任一 Shapefile 解析失败，`_import_layers` 的 `transaction.atomic` 会把已写的节点/边/类型一并撤销，无需人工清理脏数据。
- **map-settings 变快（新增）**：升级后 `map-settings` / `map-overview` 已只读 `layers_meta` / `region_names` 两列，无需修改前端对接方式。

**章节来源**
- [map_import_qgis.py:1-687](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import_qgis.py#L1-L687)
- [map_import.py:1-451](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_import.py#L1-L451)
- [map_payload.py:1-80](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_payload.py#L1-L80)
- [map_rebuild.py:1-432](file://BusinessCompetitionManagerWeb/apps/competition/basedata/map_rebuild.py#L1-L432)
- [models.py:200-230](file://BusinessCompetitionManagerWeb/apps/competition/basedata/models.py#L200-L230)
- [0014 迁移](file://BusinessCompetitionManagerWeb/apps/competition/basedata/migrations/0014_mapsettings_layers_meta_mapsettings_region_names.py#L1-L58)
- [MapsManager.vue:1312-1450](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue#L1312-L1450)
- [MapsManager.vue:2725-2850](file://BusinessCompetitionManagerWebFrontend/src/views/data-management/MapsManager.vue#L2725-L2850)
- [mapApi.ts:127-152](file://BusinessCompetitionManagerWebFrontend/src/api/mapApi.ts#L127-L152)