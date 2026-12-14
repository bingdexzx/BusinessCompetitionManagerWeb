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
})
