import { ref } from 'vue'

import { getCompanies } from '@/api'
import {
  fuelsApi,
  infrastructuresApi,
  listMapNodes,
  materialsApi,
  mapNodesApi,
  partsApi,
  productionLinesApi,
  productsApi,
  techNodesApi,
  vehiclesApi,
  warehousesApi,
} from '@/api/basedataApi'
import { http } from '@/api/client'
import { dataModelApi, type DataModelType } from '@/api/dataModelApi'

/**
 * 合同 REF/LIST 数据模型输入的条目选项（按 `REF:<table>` / `LIST:<table>` 的引用表取数据）。
 * 支持内置数据源与数据建模中的任意动态类型，同页同表只拉一次。
 */
export interface ListOption {
  id: number
  /** 合同输入里记录的展示名；插件收到的 name/data 由后端按 ID 实时解析 */
  name: string
  /** 下拉里显示的文字（缺省用 name；地图节点会补上所属区域） */
  label?: string
}

// 动态类型列表：按比赛跨组件共享一次请求（侧栏菜单、REF/LIST 选项、数据建模等多处共用同一份）
const sharedTypesCache = new Map<number, Promise<DataModelType[]>>()

export function getDataModelTypes(cid: number): Promise<DataModelType[]> {
  let pending = sharedTypesCache.get(cid)
  if (!pending) {
    pending = dataModelApi
      .listTypes(cid, { activeOnly: true })
      .then((res) => res.items)
      .catch((err) => {
        sharedTypesCache.delete(cid) // 失败不缓存，下次调用可重试
        throw err
      })
    sharedTypesCache.set(cid, pending)
  }
  return pending
}

function dynamicTypesOf(cid: number): Promise<{ key: string; id: number }[]> {
  return getDataModelTypes(cid).then((items) =>
    items.map((item) => ({ key: item.key, id: item.id })),
  )
}

/** 清空动态类型键缓存（data-model 广播后调用，让各页面重新拿到最新类型） */
export function invalidateListTypesCache(): void {
  sharedTypesCache.clear()
}

/** 地图里自动命名的路网点（``节点(x,y)``）不是可采购地点，不进选项。 */
const ANONYMOUS_NODE = /^\s*节点\(/

const LOADERS: Record<string, (cid: number) => Promise<ListOption[]>> = {
  materials: async (cid) => {
    const page = await materialsApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  parts: async (cid) => {
    const page = await partsApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  products: async (cid) => {
    const page = await productsApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  fuels: async (cid) => {
    const page = await fuelsApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  tech_nodes: async (cid) => {
    const page = await techNodesApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  infrastructures: async (cid) => {
    const page = await infrastructuresApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  warehouses: async (cid) => {
    const page = await warehousesApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  production_lines: async (cid) => {
    const page = await productionLinesApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  vehicles: async (cid) => {
    const page = await vehiclesApi.list(cid, { page: 1, pageSize: 500 })
    return (page.items ?? []) as ListOption[]
  },
  cities: async (cid) => {
    // 只取「城市点位」节点：矿点/车站/路网顶点不进合同下拉
    const page = await mapNodesApi.list(cid, { page: 1, pageSize: 500, nodeType: '城市点位' })
    return (page.items ?? []) as ListOption[]
  },
  companies: async (cid) => {
    // 兼容数组与 {items} 两种返回形状
    type CompanyRow = { id: number; name: string }
    const res = await getCompanies(cid)
    const rows = Array.isArray(res) ? (res as CompanyRow[]) : []
    return rows.map((company) => ({ id: company.id, name: company.name }))
  },
  regions: async (cid) => {
    // 该接口直接返回数组（不是 {items}）；兼容两种形状，避免下拉为空
    type RegionRow = { id: number; name: string }
    const res = await http.get<RegionRow[] | { items: RegionRow[] }>(
      `/competitions/${cid}/regions`,
    )
    const rows = Array.isArray(res) ? res : (res.items ?? [])
    return rows.map((region) => ({ id: region.id, name: region.name }))
  },
  map_nodes: async (cid) => {
    const rows = (await listMapNodes(cid)) as Array<ListOption & { region?: string }>
    // 去掉自动命名的路网点（节点(x,y)），同名节点只留第一条（下拉里重复会让人选错）
    const seen = new Set<string>()
    const options: ListOption[] = []
    for (const row of rows) {
      const name = String(row.name ?? '').trim()
      if (!name || ANONYMOUS_NODE.test(name) || seen.has(name)) continue
      seen.add(name)
      options.push({
        id: row.id,
        name,
        label: row.region ? `${name} · ${row.region}` : name,
      })
    }
    return options
  },
}

/** `LIST:parts` → `parts`；不是多选类型返回空串。 */
export function listTableOf(type: string | undefined): string {
  const raw = String(type ?? '')
  if (!raw.toUpperCase().startsWith('LIST')) return ''
  return raw.split(':')[1]?.trim().toLowerCase() || 'materials'
}

/** `REF:companies` → `companies`；不是单选类型返回空串。 */
export function refTableOf(type: string | undefined): string {
  const raw = String(type ?? '')
  if (!raw.toUpperCase().startsWith('REF')) return ''
  return (raw.split(':')[1] ?? '').trim().toLowerCase()
}

export function useListOptions(cid: number) {
  const options = ref<Record<string, ListOption[]>>({})
  const loading = ref<Record<string, boolean>>({})

  /** 任意动态类型：按类型键加载动态记录作为多选/单选选项。 */
  async function loadDynamicType(table: string): Promise<ListOption[]> {
    const types = await dynamicTypesOf(cid)
    const type = types.find((item) => item.key === table)
    if (!type) return []
    const page = await dataModelApi.listRecords(cid, type.id, { page: 1, pageSize: 500 })
    return (page.items ?? []).map((row) => ({ id: row.id, name: row.name || `#${row.id}` }))
  }

  /** 按引用表懒加载选项（失败按空列表处理，不影响表单其余部分）。 */
  async function ensure(table: string): Promise<ListOption[]> {
    if (!table) return []
    const existing = options.value[table]
    if (existing) return existing
    if (loading.value[table]) return []
    const loader = LOADERS[table] ?? (() => loadDynamicType(table))
    loading.value[table] = true
    try {
      const items = await loader(cid)
      options.value = { ...options.value, [table]: items }
      return items
    } catch {
      options.value = { ...options.value, [table]: [] }
      return []
    } finally {
      loading.value = { ...loading.value, [table]: false }
    }
  }

  /** 模板里直接用：`optionsFor(f.type)`（LIST: 与 REF: 都按同一张表取选项）。 */
  function optionsFor(type: string | undefined): ListOption[] {
    const table = listTableOf(type) || refTableOf(type)
    if (table && !options.value[table]) void ensure(table)
    return options.value[table] ?? []
  }

  /** 按条目 ID 取展示名；选项未加载/已删除时退回表单保存的 name。 */
  function nameFor(type: string | undefined, id: number | null | undefined,
                   fallback = ''): string {
    const table = listTableOf(type) || refTableOf(type)
    if (id == null || !table) return fallback
    return options.value[table]?.find((option) => option.id === id)?.name ?? fallback
  }

  return { optionsFor, ensure, listTableOf, refTableOf, nameFor }
}
