// 权限实时同步：权限矩阵 / 成员身份 / 账号变更后，刷新本人身份与菜单权限
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, shallowMount } from '@vue/test-utils'

type Loader = () => unknown
const subscriptions: Array<{ resources: string[] | 'all'; loader: Loader }> = []
const fetchMe = vi.fn<() => Promise<void>>(() => Promise.resolve())
const getCompetitionPermissions = vi.fn<
  (cid: number | string) => Promise<{ matrix: Record<string, string[]> }>
>(() =>
  Promise.resolve({ matrix: { ADMIN: ['view.companies'] } }),
)

vi.mock('@/composables/useNotifications', () => ({
  subscribeCompetition: vi.fn<(cid: number | string) => void>(),
  subscribeGlobal: vi.fn<() => void>(),
  unsubscribeCompetition: vi.fn<(cid: number | string) => void>(),
  useResourceRefresh: (resources: string[] | 'all', loader: Loader) => {
    subscriptions.push({ resources, loader })
    return { connected: { value: true } }
  },
}))

vi.mock('@/stores/auth', () => ({
  useAuthStore: () => ({
    booting: false,
    isAuthenticated: true,
    isSuperuser: false,
    selectedCompetitionId: 1,
    currentMembership: { id: 1, identity: 'ADMIN', competitionName: '测试比赛' },
    user: { id: 1, memberships: [] },
    selectCompetition: vi.fn<(id: number | string | null) => void>(),
    fetchMe,
    refreshMeIfStale: fetchMe,
  }),
}))

vi.mock('@/api', () => ({
  getCompetitionPermissions,
  getCompetition: vi.fn<() => Promise<{ name: string }>>(() =>
    Promise.resolve({ name: '测试比赛' }),
  ),
}))

vi.mock('vue-router', () => ({
  useRoute: () => ({
    params: { cid: '1' },
    path: '/competitions/1',
    fullPath: '/competitions/1',
    matched: [{}],
  }),
}))

function findSubscription(resource: string) {
  return subscriptions.find((item) => item.resources !== 'all' && item.resources.includes(resource))
}

// 侧栏用到 Element Plus 组件与图标（应用里全局注册）；测试里 stub 掉，避免解析告警
const COMPONENT_STUBS = Object.fromEntries(
  [
    'el-icon', 'el-menu', 'el-menu-item', 'el-menu-item-group', 'el-sub-menu', 'el-tag',
    'Bell', 'Box', 'Briefcase', 'Calendar', 'DataLine', 'Document', 'Files', 'Grid', 'InfoFilled',
    'MapLocation', 'Monitor', 'Notebook', 'Odometer', 'OfficeBuilding', 'Record',
    'Setting', 'TrendCharts', 'Trophy', 'TrophyBase', 'User', 'UserFilled',
    'router-link', 'RouterLink',
  ].map((name) => [name, true]),
)

describe('权限实时同步', () => {
  beforeEach(() => {
    subscriptions.length = 0
    fetchMe.mockClear()
    getCompetitionPermissions.mockClear()
    vi.stubGlobal(
      'matchMedia',
      vi.fn<
        () => { matches: boolean; addEventListener: () => void; removeEventListener: () => void }
      >(() => ({
        matches: false,
        addEventListener: vi.fn<() => void>(),
        removeEventListener: vi.fn<() => void>(),
      })),
    )
  })

  it('侧栏订阅 permissions/members，收到事件后重拉身份与权限矩阵', async () => {
    const { default: AppSidebar } = await import('@/components/layout/AppSidebar.vue')
    shallowMount(AppSidebar, {
      props: { drawer: false, open: false },
      global: { stubs: COMPONENT_STUBS },
    })
    await flushPromises()

    const subscription = findSubscription('permissions')
    expect(subscription?.resources).toEqual(['permissions', 'members'])
    expect(getCompetitionPermissions).toHaveBeenCalledWith('1')

    getCompetitionPermissions.mockClear()
    await subscription!.loader()
    expect(fetchMe).toHaveBeenCalledTimes(1)
    expect(getCompetitionPermissions).toHaveBeenCalledWith('1')
  })

  it('布局订阅账号变更（users），收到事件后刷新本人会话', async () => {
    const { default: AppLayout } = await import('@/components/layout/AppLayout.vue')
    shallowMount(AppLayout, {
      slots: { default: '<div />' },
      global: { stubs: COMPONENT_STUBS },
    })
    await flushPromises()

    const subscription = findSubscription('users')
    expect(subscription?.resources).toEqual(['users'])

    fetchMe.mockClear()
    await subscription!.loader()
    expect(fetchMe).toHaveBeenCalledTimes(1)
  })
})
