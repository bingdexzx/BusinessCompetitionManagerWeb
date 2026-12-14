// 地图管理基础数据类型，对应 /competitions/{cid}/basedata/{table} 通用契约：
// table ∈ map_node_types / path_types / map_nodes / map_edges，字段名为 camelCase。
import type { BasedataPage } from './types'

/** 删除影响查询（GET .../{id}/impact）：是否可直接删除 + 被引用清单 */
export interface MapImpactRef {
  /** 引用方类别（如 map_nodes / map_edges） */
  kind: string
  /** 展示用中文标签 */
  label: string
  /** 引用条数 */
  count: number
}

export interface MapImpact {
  /** false 表示存在阻断性引用，后端将拒绝删除 */
  removable: boolean
  refs: MapImpactRef[]
}

/** 通用分页（与 BasedataPage 同构，泛型化便于各表复用） */
export type MapPage<T> = Omit<BasedataPage, 'items'> & { items: T[] }

/** 节点类型（MapNodeType）行 */
export interface MapNodeTypeRow {
  id: number
  name: string
  description?: string | null
  color?: string | null
  createdAt?: string
  updatedAt?: string
  [key: string]: unknown
}

/** 路径类型（PathType）行 */
export interface PathTypeRow {
  id: number
  name: string
  description?: string | null
  color?: string | null
  createdAt?: string
  updatedAt?: string
  [key: string]: unknown
}

/** 地图节点（MapNode）行的 relations（GET 单行返回「行 + relations」） */
export interface MapNodeRelations {
  /** 关联地图边数量 */
  edgesCount?: number
  /** 所属节点类型（冗余展开，便于列表直接渲染） */
  nodeType?: Pick<MapNodeTypeRow, 'id' | 'name' | 'color'> | null
  [key: string]: unknown
}

/** 地图节点（MapNode）行 */
export interface MapNodeRow {
  id: number
  name: string
  region?: string | null
  /** 所属节点类型（MapNode.node_type 的 camelCase） */
  nodeTypeId?: number | null
  x: number
  y: number
  relations?: MapNodeRelations
  createdAt?: string
  updatedAt?: string
  [key: string]: unknown
}

/** 地图边（MapEdge）行的 relations */
export interface MapEdgeRelations {
  nodeA?: Pick<MapNodeRow, 'id' | 'name'> | null
  nodeB?: Pick<MapNodeRow, 'id' | 'name'> | null
  pathType?: Pick<PathTypeRow, 'id' | 'name' | 'color'> | null
  [key: string]: unknown
}

/** 地图边（MapEdge）行：distance + nodeAId/nodeBId/pathTypeId */
export interface MapEdgeRow {
  id: number
  distance?: number | null
  path?: number[][]
  nodeAId: number
  nodeBId: number
  pathTypeId?: number | null
  relations?: MapEdgeRelations
  createdAt?: string
  updatedAt?: string
  [key: string]: unknown
}

// ---------- 多图层地图 ----------

export interface MapLayerFeature {
  name: string
  region?: string
  rings: number[][][]
  color?: string
}

/**
 * 面图层几何（GET basedata/map-layer?name=）：QGIS 工程的面几何可能有几 MB，
 * 只在图例里勾开/默认可见时才拉，不随 map-settings 全量下发。
 */
export interface MapLayerGeometry {
  name: string
  kind: 'POLYGON' | 'POINT' | 'LINE'
  role: 'NODE' | 'EDGE' | 'REGION' | 'DECORATION'
  color?: string
  features: MapLayerFeature[]
}

/** 图层元信息（map-settings 返回，不含面几何） */
export interface MapLayerSetting {
  name: string
  kind: 'POINT' | 'LINE' | 'POLYGON'
  role: 'NODE' | 'EDGE' | 'REGION' | 'DECORATION'
  color?: string
  visible: boolean
  nodeTypeId?: number
  pathTypeId?: number
  /** 面要素数量（元信息；几何按需 GET map-layer?name=） */
  featureCount?: number
  /** 兼容旧版接口：旧后端直接在 map-settings 里内联面几何 */
  features?: MapLayerFeature[]
}

// ---------- 写入载荷（POST / PATCH body） ----------

export interface MapNodeTypePayload {
  name?: string
  description?: string | null
  color?: string | null
}

export type PathTypePayload = MapNodeTypePayload

export interface MapNodePayload {
  name?: string
  region?: string | null
  nodeTypeId?: number | null
  x?: number
  y?: number
}

export interface MapEdgePayload {
  distance?: number | null
  nodeAId?: number
  nodeBId?: number
  pathTypeId?: number | null
}
