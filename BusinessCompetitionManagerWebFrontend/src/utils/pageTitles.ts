/**
 * 顶栏面包屑的页面名：与侧栏、页面 h1 用同一套叫法。
 * 任何页面都应返回非空标题；新增路由时在这里登记。
 */

const STANDALONE: Record<string, string> = {
  '/competitions': '比赛列表',
  '/messages': '消息中心',
  '/profile': '个人档案',
  '/logs': '网络日志中心',
  '/plugins': '插件管理',
  '/users': '账号管理',
  '/schools': '学校管理',
  '/settings': '系统设置',
  '/update-logs': '更新日志',
}

const SECTIONS: Record<string, string> = {
  teams: '组队管理',
  companies: '公司管理',
  contracts: '合同工作台',
  fiscal: '财年管理',
  'fiscal-snapshots': '快照管理',
  settlement: '结算管理',
  logs: '字段日志',
  audit: '审计流水',
  'region-overview': '区域总览',
  plugins: '插件管理',
  dashboard: '仪表盘',
  maps: '地图',
  'data-modeling': '数据建模',
}

const DATA_TYPE_TITLES: Record<string, string> = {
  materials: '原料',
  parts: '零件',
  products: '产品',
  fuels: '燃料',
  warehouses: '仓库',
  vehicles: '载具',
  infrastructures: '基建',
  tech_nodes: '科技树',
  production_lines: '生产线',
  maps: '地图',
}

const BASEDATA_TYPES: Record<string, string> = {
  ...DATA_TYPE_TITLES,
  'production-lines': '生产线',
  'tech-tree': '科技树',
}

const TOOLS: Record<string, string> = {
  'material-price': '原料价格工具',
  'part-materials': '零件用量',
  'product-parts': '产品用量',
  navigation: '路径导航',
  timers: '计时器',
}

/** 路由 → 页码名（永不为空） */
export function pageTitleOf(path: string, query: Record<string, unknown> = {}): string {
  const clean = path.replace(/\/+$/, '') || '/'
  if (STANDALONE[clean]) return STANDALONE[clean]

  const toolMatch = /^\/competitions\/[^/]+\/tools\/([^/]+)/.exec(clean)
  if (toolMatch) return TOOLS[toolMatch[1] ?? ''] ?? '工具箱'

  const competitionMatch = /^\/competitions\/([^/]+)(?:\/([^/]+))?(?:\/([^/]+))?/.exec(clean)
  if (!competitionMatch) return ''

  const section = competitionMatch[2] ?? ''
  const sub = competitionMatch[3] ?? ''
  if (!section) return '比赛详情'
  if (section === 'contracts') return sub ? '合同详情' : '合同工作台'
  if (section === 'stocks') {
    if (sub === 'manage') return '交易管理'
    if (sub === 'admin') return '股票管理'
    return '股票行情'
  }
  if (section === 'basedata') {
    const type = String(query.type ?? 'maps')
    return BASEDATA_TYPES[type] ?? '数据管理'
  }
  if (section === 'dynamic-data') {
    const type = String(query.type ?? '')
    return DATA_TYPE_TITLES[type] ?? '数据管理'
  }
  return SECTIONS[section] ?? ''
}
