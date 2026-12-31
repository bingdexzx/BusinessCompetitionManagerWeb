import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ResourceChangeEvent } from '../useNotifications'

let notify: (events: ResourceChangeEvent[]) => void
vi.mock('../useNotifications', async () => {
  const { ref } = await import('vue')
  return {
    useResourceChanged(handler: typeof notify) {
      notify = handler
      return { connected: ref(false) }
    },
  }
})

vi.mock('@/api', () => ({
  syncStockMarket: vi.fn<(...args: unknown[]) => Promise<unknown>>(),
}))

describe('useStockSync', () => {
  beforeEach(() => {
    vi.resetModules()
    vi.clearAllMocks()
  })

  it('snapshot 合并股票并按 0 股移除持仓', async () => {
    const { syncStockMarket } = await import('@/api')
    const mocked = vi.mocked(syncStockMarket)
    mocked.mockResolvedValueOnce({
      stocks: [{ code: 'AAA', name: '甲公司', currentPrice: '10' }],
      candles: [],
      orders: [],
      accounts: [],
      holdings: [
        { id: 1, shares: '10', stockCode: 'AAA' },
        { id: 2, shares: '0', stockCode: 'AAA' },
      ],
      round: 3,
      serverTime: '2026-12-10T10:00:00Z',
      hasMore: false,
      mode: 'snapshot',
    } as never)

    const { useStockSync } = await import('../useStockSync')
    const sync = useStockSync(() => '42')
    await sync.syncNow(true)

    expect(sync.stocks.value).toHaveLength(1)
    expect(sync.holdings.value.map((h) => h.id)).toEqual([1])
    expect(sync.round.value).toBe(3)
    expect(sync.lastSyncAt.value).toBe('2026-12-10T10:00:00Z')
    expect(mocked).toHaveBeenCalledWith('42', '', 2000)
  })

  it('hasMore 续拉优先使用响应 cursor，缺省回退 serverTime', async () => {
    const { syncStockMarket } = await import('@/api')
    const mocked = vi.mocked(syncStockMarket)
    mocked.mockResolvedValueOnce({
      stocks: [],
      candles: [],
      orders: [],
      accounts: [],
      holdings: [],
      round: 1,
      serverTime: '2026-12-10T10:00:00Z',
      cursor: 'v2.token-1',
      hasMore: true,
      mode: 'snapshot',
    } as never)
    mocked.mockResolvedValueOnce({
      stocks: [],
      candles: [],
      orders: [],
      accounts: [],
      holdings: [],
      round: 2,
      serverTime: '2026-12-10T10:00:01Z',
      cursor: 'v2.token-2',
      hasMore: false,
      mode: 'delta',
    } as never)

    const { useStockSync } = await import('../useStockSync')
    const sync = useStockSync(() => '42')
    await sync.syncNow(true)

    expect(mocked).toHaveBeenNthCalledWith(1, '42', '', 2000)
    expect(mocked).toHaveBeenNthCalledWith(2, '42', 'v2.token-1', 2000)
    expect(sync.lastSyncAt.value).toBe('2026-12-10T10:00:01Z')
  })

  it('首次载入（游标为空）按快照上限分页续拉，而不是 500/页', async () => {
    const { syncStockMarket } = await import('@/api')
    const mocked = vi.mocked(syncStockMarket)
    mocked.mockResolvedValueOnce({
      stocks: [],
      candles: [],
      orders: [],
      accounts: [],
      holdings: [],
      round: 1,
      serverTime: '2026-12-10T10:00:00Z',
      cursor: 'v2.token-1',
      hasMore: true,
      mode: 'snapshot',
    } as never)
    mocked.mockResolvedValueOnce({
      stocks: [],
      candles: [],
      orders: [],
      accounts: [],
      holdings: [],
      round: 1,
      serverTime: '2026-12-10T10:00:01Z',
      cursor: 'v2.token-2',
      hasMore: false,
      mode: 'delta',
    } as never)

    const { useStockSync } = await import('../useStockSync')
    const sync = useStockSync(() => '42')
    await sync.syncNow(false)

    expect(mocked).toHaveBeenNthCalledWith(1, '42', '', 2000)
    expect(mocked).toHaveBeenNthCalledWith(2, '42', 'v2.token-1', 2000)
  })

  it('只对本比赛的物理删除重拉快照，并移除股票、K 线和资金账户', async () => {
    const { syncStockMarket } = await import('@/api')
    const request = vi.mocked(syncStockMarket)
    request.mockResolvedValueOnce({
      mode: 'snapshot', cursor: 'first', stocks: [{ code: 'AAA' }],
      candles: [{ stockCode: 'AAA', round: 1 }], accounts: [{ id: 1 }],
    } as never).mockResolvedValueOnce({
      mode: 'snapshot', cursor: 'next', stocks: [{ code: 'BBB' }],
    } as never)
    const { useStockSync } = await import('../useStockSync')
    const sync = useStockSync(() => '42')
    await sync.syncNow()
    expect(sync.accounts.value).toHaveLength(1)
    expect(sync.candles.value).toHaveLength(1)
    const event = { resource: 'stock', action: 'deleted', competitionId: 42 }
    notify([{ ...event, competitionId: 43 }, { ...event, payload: { path: '/stock/orders/9' } }])
    expect(request).toHaveBeenCalledTimes(1)
    notify(['accounts/1', 'stocks/AAA'].map(path => ({
      ...event, payload: { path: '/api/competitions/42/stock/' + path },
    })))
    await vi.waitFor(() => expect(sync.syncing.value).toBe(false))
    expect(request).toHaveBeenCalledTimes(2)
    expect(request).toHaveBeenLastCalledWith('42', '', 2000)
    expect(sync.stocks.value.map(s => s.code)).toEqual(['BBB'])
    expect(sync.accounts.value).toEqual([])
    expect(sync.candles.value).toEqual([])
  })

  it('离开后重新进入时清除期间被删的账户', async () => {
    const { syncStockMarket } = await import('@/api')
    const request = vi.mocked(syncStockMarket)
    request.mockResolvedValueOnce({ cursor: 'old', accounts: [{ id: 7 }] } as never)
      .mockResolvedValueOnce({ cursor: 'new', accounts: [] } as never)
    const { useStockSync } = await import('../useStockSync')
    const sync = useStockSync(() => '42')
    sync.start()
    await sync.syncNow()
    sync.stop()
    sync.start()
    await sync.syncNow()
    sync.stop()
    expect(request).toHaveBeenLastCalledWith('42', '', 2000)
    expect(sync.accounts.value).toEqual([])
  })
  it('切换比赛后旧请求异常不阻塞新比赛，不标记新比赛失效', async () => {
    const {syncStockMarket} = await import('@/api')
    const {ApiError} = await import('@/api/client')
    let rejectOld!: (error: Error) => void
    vi.mocked(syncStockMarket)
      .mockImplementationOnce(() => new Promise((_, reject) => { rejectOld = reject }))
      .mockResolvedValueOnce({cursor:'new',stocks:[{code:'NEW'}]} as never)
    let cid = '42'
    const sync = (await import('../useStockSync')).useStockSync(() => cid)
    const old = sync.syncNow(true)
    cid = '43'
    await sync.syncNow(true)
    rejectOld(new ApiError('已删除',404,404))
    await old
    expect(sync.missing.value).toBe(false)
    expect(sync.stocks.value[0]?.code).toBe('NEW')
    expect(sync.lastError.value).toBe('')
  })
  it('旧交易回执不能写入新比赛或权限变更后的缓存', async () => {
    const { useStockSync } = await import('../useStockSync')
    const { syncStockMarket } = await import('@/api')
    vi.mocked(syncStockMarket).mockResolvedValue({cursor:'current'} as never)
    const a = useStockSync('1')
    a.start()
    const old = a.beginOrderUpdate()
    a.stop()
    const b = useStockSync('2')
    b.start()
    const live = b.beginOrderUpdate()
    live.applyLocalOrder({id:1,stockCode:'B'} as never)
    old.applyLocalOrder({id:1,stockCode:'A'} as never)
    old.removeLocalOrder(1)
    expect(b.orders.value[0]?.stockCode).toBe('B')
    notify([{competitionId:2,resource:'members'}])
    expect(b.orders.value).toEqual([])
    live.applyLocalOrder({id:1,stockCode:'B'} as never)
    expect(b.orders.value).toEqual([])
    b.stop()
  })
})
