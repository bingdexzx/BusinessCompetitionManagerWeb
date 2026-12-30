import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import DashboardView from '@/views/DashboardView.vue'
import type { DashboardLayout } from '@/api/dashboardApi'

type TableRow = {
  company: typeof a
  fields: { key: string; values: Record<string, unknown> }[]
}

const api = vi.hoisted(() => ({
  companies: vi.fn<(cid: string) => Promise<(typeof a)[]>>(),
  tables: vi.fn<(cid: string, table: 'entity' | 'finance') => Promise<TableRow[]>>(),
  layout: vi.fn<(cid: string) => Promise<Partial<DashboardLayout>>>(),
  refresh: vi.fn<(events: string[], reload: () => Promise<void>) => void>(),
}))
vi.mock('@/api', () => ({ getCompanies: api.companies, getCompaniesTables: api.tables }))
vi.mock('@/api/dashboardApi', () => ({ getDashboardLayout: api.layout }))
vi.mock('@/composables/useCatalog', () => ({
  useCatalog: () => ({ industryLabel: (key: string) => key }),
}))
vi.mock('@/composables/useNotifications', () => ({
  subscribeCompetition: vi.fn<(cid: number | string) => void>(),
  useResourceRefresh: (events: string[], reload: () => Promise<void>) =>
    api.refresh(events, reload),
}))

const a = { id: 1, name: '松平矿业', industryKey: 'mines' }
const b = { id: 2, name: '青山矿业', industryKey: 'mines' }
const c = { id: 3, name: '海湾物流', industryKey: 'cargo' }
const balance = {
  type: 'number',
  title: '余额',
  suffix: '元',
  bind: { table: 'entity', fieldKey: 'cash', aggregate: 'sum' },
} as const
const stock = {
  type: 'table',
  title: '库存',
  suffix: 'kg',
  bind: { table: 'entity', fieldKey: 'stock' },
} as const
const profit = {
  type: 'number',
  title: '净利润',
  bind: { table: 'finance', fieldKey: 'profit', aggregate: 'average' },
} as const
const data = [
  {
    company: a,
    fields: [
      { key: 'cash', values: { null: 125 } },
      { key: 'stock', values: { null: { 铜: 12.5 } } },
    ],
  },
  {
    company: b,
    fields: [
      { key: 'cash', values: { null: 305 } },
      { key: 'stock', values: { null: { 煤: 26 } } },
    ],
  },
  { company: c, fields: [{ key: 'cash', values: { null: 900 } }] },
]
function render() {
  return mount(DashboardView, { props: { cid: '7' } })
}
beforeEach(() => {
  vi.resetAllMocks()
  api.companies.mockResolvedValue([a, b])
  api.layout.mockResolvedValue({
    title: '经营看板',
    components: [balance],
    industries: {
      mines: { title: '采矿业', components: [balance, stock, profit] },
      cargo: {
        title: '物流业',
        components: [{ type: 'text', title: '物流公告', text: '运输范围' }],
      },
    },
  })
  api.tables.mockImplementation(async (_cid: string, t: string) =>
    t === 'entity'
      ? data
      : [
          { company: a, fields: [{ key: 'profit', values: { null: 1000, 2: 123, 10: -77 } }] },
          { company: b, fields: [{ key: 'profit', values: { 1: 0 } }] },
        ],
  )
})

describe('按公司展示经营看板', () => {
  it('同产业同字段分别取值，库存、财年和表格按公司隔离', async () => {
    const wrapper = render()
    await flushPromises()
    const cards = wrapper.findAll('article')
    expect(cards).toHaveLength(2)
    expect(cards[0]!.text()).toContain('松平矿业')
    expect(cards[0]!.text()).toContain('125.00元')
    expect(cards[0]!.text()).toContain('铜12.5kg')
    expect(cards[0]!.text()).not.toContain('煤')
    expect(cards[0]!.text()).toContain('净利润-77')
    expect(cards[1]!.text()).toContain('青山矿业')
    expect(cards[1]!.text()).toContain('305.00元')
    expect(cards[1]!.text()).toContain('净利润0')
    expect(cards[1]!.text()).toContain('煤26kg')
    expect(wrapper.text()).not.toContain('海湾物流')
    expect(wrapper.text()).not.toContain('物流业')
    expect(api.tables).toHaveBeenCalledTimes(2)
    wrapper.unmount()
  })
  it('默认混合展示各产业模板，筛选后权限收回时回到可见公司', async () => {
    api.companies.mockResolvedValueOnce([a, c])
    const wrapper = render()
    await flushPromises()
    const cards = wrapper.findAll('article')
    expect(cards[0]!.text()).toContain('125.00元')
    expect(cards[1]!.text()).toContain('运输范围')
    expect(cards[1]!.text()).not.toContain('库存')
    await wrapper
      .findAll('[role="tab"]')
      .find((t) => t.text() === '物流业')!
      .trigger('click')
    await flushPromises()
    expect(wrapper.findAll('article')).toHaveLength(1)
    expect(wrapper.text()).not.toContain('松平矿业')
    const [events, reload] = api.refresh.mock.calls[0]!
    expect(events).toEqual(expect.arrayContaining(['members', 'companies', 'contracts']))
    await reload()
    await flushPromises()
    expect(wrapper.text()).not.toContain('海湾物流')
    expect(wrapper.findAll('article')).toHaveLength(2)
    wrapper.unmount()
  })
  it('无专属模板时使用通用布局，缺值不展示成零，切换比赛清空旧值', async () => {
    api.layout.mockResolvedValue({
      components: [{ ...balance, bind: { ...balance.bind, aggregate: 'latest' } }],
    })
    api.tables.mockResolvedValue([
      data[0]!,
      { company: b, fields: [{ key: 'cash', values: { null: null } }] },
    ])
    const wrapper = render()
    await flushPromises()
    expect(wrapper.findAll('.metric-value').map((v) => v.text())).toEqual(['125.00元', '—'])
    expect(api.tables).toHaveBeenCalledTimes(1)
    api.companies.mockResolvedValue([])
    await wrapper.setProps({ cid: '8' })
    await flushPromises()
    expect(wrapper.findAll('article')).toHaveLength(0)
    expect(wrapper.text()).toContain('暂无可查看的公司')
    expect(api.tables).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })
})
