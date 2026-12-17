import { beforeEach, describe, expect, it, vi } from 'vitest'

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
})
