import { createRouter, createWebHistory } from 'vue-router'
import { useAuthStore } from '@/stores/auth'

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/', redirect: '/competitions' },
    {
      path: '/login',
      name: 'login',
      component: () => import('../views/LoginView.vue'),
      meta: { public: true },
    },
    {
      path: '/register',
      name: 'register',
      component: () => import('../views/RegisterView.vue'),
      meta: { public: true },
    },
    {
      path: '/competitions',
      name: 'competitions',
      component: () => import('../views/CompetitionsView.vue'),
    },
    {
      path: '/competitions/:cid',
      name: 'competition-detail',
      component: () => import('../views/CompetitionDetailView.vue'),
      props: true,
      // 比赛详情仅系统超级管理员可见；普通用户进入比赛统一落到仪表盘
      meta: { superuser: true },
    },
    {
      path: '/competitions/:cid/teams',
      name: 'competition-teams',
      component: () => import('../views/TeamsView.vue'),
      props: true,
      // 组队管理仅系统超级管理员可见（管理员/参赛选手不可进入）
      meta: { manager: true },
    },
    {
      path: '/competitions/:cid/companies',
      name: 'competition-companies',
      component: () => import('../views/CompanyManagementView.vue'),
      props: true,
      // 公司字段值（现金/库存等）敏感：仅系统超级管理员可见
      meta: { manager: true },
    },
    {
      path: '/competitions/:cid/contracts',
      name: 'competition-contracts',
      component: () => import('../views/ContractsView.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/stocks',
      name: 'competition-stocks',
      component: () => import('../views/StockMarketView.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/stocks/manage',
      name: 'competition-stocks-manage',
      component: () => import('../views/StockManageView.vue'),
      props: true,
      meta: { participant: true },
    },
    {
      path: '/competitions/:cid/stocks/admin',
      name: 'competition-stocks-admin',
      component: () => import('../views/StockAdminView.vue'),
      props: true,
      // 股票管理是比赛级配置：与后端 can_manage_competition 一致，仅系统超级管理员
      meta: { manager: true },
    },
    {
      path: '/competitions/:cid/contracts/:id',
      name: 'contract-detail',
      component: () => import('../views/ContractDetailView.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/fiscal',
      name: 'competition-fiscal',
      component: () => import('../views/FiscalView.vue'),
      props: true,
      // 财年管理仅系统超级管理员可见（管理员/参赛选手不可进入）
      meta: { manager: true },
    },
    {
      path: '/competitions/:cid/fiscal-snapshots',
      name: 'competition-fiscal-snapshots',
      component: () => import('../views/FiscalSnapshotsView.vue'),
      props: true,
      // 财年字段快照含公司敏感数据，仅系统超级管理员可见
      meta: { superuser: true },
    },
    {
      path: '/competitions/:cid/basedata',
      name: 'competition-basedata',
      component: () => import('../views/data-management/DataManagementView.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/dynamic-data',
      name: 'competition-dynamic-data',
      component: () => import('../views/DynamicDataView.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/data-modeling',
      name: 'competition-data-modeling',
      component: () => import('../views/DataModelingView.vue'),
      props: true,
      // 结构建模仅系统超级管理员可见；动态数据的录入页对所有成员开放（只读）
      meta: { manager: true },
    },
    {
      path: '/competitions/:cid/tools/material-price',
      name: 'tool-material-price',
      component: () => import('../views/tools/MaterialPriceTool.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/tools/part-materials',
      name: 'tool-part-materials',
      component: () => import('../views/tools/PartMaterialTool.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/tools/product-parts',
      name: 'tool-product-parts',
      component: () => import('../views/tools/ProductPartTool.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/tools/navigation',
      name: 'tool-navigation',
      component: () => import('../views/tools/NavigationTool.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/tools/timers',
      name: 'tool-timers',
      component: () => import('../views/tools/TimerTool.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/maps',
      // 地图管理挂在数据管理枢纽下（页内切换，顶部数据域菜单常驻），旧链接转发至此
      redirect: (to) => ({
        path: `/competitions/${to.params.cid}/basedata`,
        query: { type: 'maps' },
      }),
    },
    {
      path: '/competitions/:cid/settlement',
      name: 'competition-settlement',
      component: () => import('../views/SettlementView.vue'),
      props: true,
      meta: { manager: true },
    },
    {
      path: '/competitions/:cid/logs',
      name: 'competition-logs',
      component: () => import('../views/FieldLogsView.vue'),
      props: true,
      // 字段日志只给超级管理员看：会暴露各公司成本/利润等敏感数据，参赛代表不可见
      meta: { manager: true },
    },
    {
      path: '/competitions/:cid/audit',
      name: 'competition-audit',
      component: () => import('../views/AuditLogView.vue'),
      props: true,
      meta: { manager: true },
    },
    {
      path: '/competitions/:cid/region-overview',
      name: 'competition-region-overview',
      component: () => import('../views/RegionOverviewView.vue'),
      props: true,
    },
    {
      path: '/competitions/:cid/dashboard',
      name: 'competition-dashboard',
      component: () => import('../views/DashboardView.vue'),
      props: true,
      meta: { participant: true },
    },
    {
      path: '/messages',
      name: 'messages',
      component: () => import('../views/MessagesView.vue'),
    },
    {
      path: '/profile',
      name: 'profile',
      component: () => import('../views/ProfileView.vue'),
    },
    {
      path: '/logs',
      name: 'logs',
      component: () => import('../views/LogsView.vue'),
      meta: { superuser: true },
    },
    {
      path: '/competitions/:cid/plugins',
      name: 'competition-plugins',
      component: () => import('../views/PluginsView.vue'),
      props: true,
      // 插件按比赛隔离：仅系统超级管理员可看本比赛导入的合同/产业插件
      meta: { manager: true },
    },
    {
      path: '/plugins',
      // 旧链接：插件管理已归到当前比赛分组下
      redirect: '/competitions',
    },
    {
      path: '/users',
      name: 'users',
      component: () => import('../views/UserManagementView.vue'),
      meta: { superuser: true },
    },
    {
      path: '/update-logs',
      name: 'update-logs',
      component: () => import('../views/UpdateLogsView.vue'),
      meta: { superuser: true },
    },
    {
      path: '/schools',
      name: 'schools',
      component: () => import('../views/SchoolManageView.vue'),
      meta: { superuser: true },
    },
    {
      path: '/settings',
      name: 'settings',
      component: () => import('../views/SettingsView.vue'),
      meta: { superuser: true },
    },
    { path: '/:pathMatch(.*)*', redirect: '/competitions' },
  ],
})

// 路由守卫：未登录跳 /login；系统页仅系统超级管理员；已登录不进登录/注册页
router.beforeEach(async (to) => {
  const auth = useAuthStore()

  if (to.meta.public) {
    if (auth.isAuthenticated) return { name: 'competitions' }
    return true
  }

  if (!auth.isAuthenticated) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  // 刷新/深链进来时用户资料可能还没加载：先补齐会话再判权限，否则系统超级管理员会被误判成无权限
  await auth.ensureSession()
  if (!auth.isAuthenticated) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  if (to.meta.superuser && !auth.isSuperuser) {
    // 比赛详情仅超级管理员可见；普通用户进入比赛看到仪表盘
    if (to.name === 'competition-detail' && to.params.cid) {
      return { name: 'competition-dashboard', params: { cid: to.params.cid } }
    }
    return { name: 'competitions' }
  }

  // cid 必须是纯数字：拦截 /competitions/undefined 等非法链接（否则会发无效请求 → 404 噪音）
  const rawCid = to.params.cid
  if (rawCid !== undefined && !/^\d+$/.test(String(rawCid))) {
    return { name: 'competitions' }
  }

  if (to.meta.manager) {
    // 比赛管理页仅系统超级管理员可见
    if (!auth.isSuperuser) {
      return { name: 'competitions' }
    }
  }

  if (to.meta.participant) {
    const cid = String(to.params.cid ?? '')
    const isMember = auth.memberships.some((m) => String(m.id) === cid)
    if (!auth.isSuperuser && !isMember) {
      return { name: 'competitions' }
    }
  }

  return true
})

// ---------- 空闲预取：首屏渲染完成后利用浏览器空闲时间拉取常用业务页 chunk ----------
// 只下载路由异步组件（JS/CSS），不执行页面逻辑；用户站内切页时无需再等待下载。
const PREFETCH_BASE_ROUTES = [
  'competitions',
  'competition-dashboard',
  'competition-contracts',
  'competition-region-overview',
]
const PREFETCH_MANAGER_ROUTES = [
  'competition-companies',
  'competition-basedata',
  'competition-fiscal',
  'competition-settlement',
]
const prefetchedRoutes = new Set<string>()
let prefetchScheduled = false

function idleSchedule(callback: () => void): void {
  if (typeof window.requestIdleCallback === 'function') {
    window.requestIdleCallback(callback, { timeout: 3000 })
  } else {
    window.setTimeout(callback, 300)
  }
}

function prefetchRouteChunk(name: string): void {
  if (prefetchedRoutes.has(name)) return
  const record = router.getRoutes().find((item) => item.name === name)
  const loader = record?.components?.default
  if (typeof loader !== 'function') return
  prefetchedRoutes.add(name)
  ;(loader as () => Promise<unknown>)().catch(() => {
    prefetchedRoutes.delete(name)
  })
}

/** 登录后的业务布局挂载时调用一次；按空闲时间切片逐个预取，失败静默交给正常导航回退 */
function scheduleRoutePrefetch(includeManagerRoutes: boolean): void {
  if (prefetchScheduled || typeof window === 'undefined') return
  prefetchScheduled = true
  const names = includeManagerRoutes
    ? [...PREFETCH_BASE_ROUTES, ...PREFETCH_MANAGER_ROUTES]
    : PREFETCH_BASE_ROUTES
  let index = 0
  const step = (): void => {
    if (index >= names.length) return
    prefetchRouteChunk(names[index++]!)
    idleSchedule(step)
  }
  idleSchedule(step)
}

// 首次进入业务页（非公开页）后，等首屏接口/渲染稳定再安排一次空闲预取（公开页不预取）
let prefetchTimer: number | undefined
router.afterEach((to) => {
  if (to.meta.public || prefetchScheduled || prefetchTimer !== undefined) return
  prefetchTimer = window.setTimeout(() => {
    prefetchTimer = undefined
    scheduleRoutePrefetch(useAuthStore().isSuperuser)
  }, 2500)
})

export default router
