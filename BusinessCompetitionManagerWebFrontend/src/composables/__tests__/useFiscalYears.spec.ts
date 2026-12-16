import { beforeEach, describe, expect, it, vi } from 'vitest'

const getFiscalYears = vi.fn<(cid: number | string) => Promise<unknown[]>>()
vi.mock('@/api', () => ({
  getFiscalYears: (cid: number | string) => getFiscalYears(cid),
}))

describe('useFiscalYears 共享缓存', () => {
  beforeEach(() => {
    vi.resetModules()
    getFiscalYears.mockReset()
  })

  it('同比赛多组件共用一次请求，强制刷新后更新共享数据', async () => {
    getFiscalYears.mockResolvedValueOnce([{ id: 1, year: 2026, status: 'OPEN' }] as never)
    const { useFiscalYears } = await import('../useFiscalYears')
    const a = useFiscalYears(() => '7')
    const b = useFiscalYears(() => 7)
    await Promise.all([a.load(), b.load()])
    expect(getFiscalYears).toHaveBeenCalledTimes(1)
    expect(a.years.value).toHaveLength(1)
    expect(b.years.value).toHaveLength(1)

    getFiscalYears.mockResolvedValueOnce([
      { id: 1, year: 2026, status: 'CLOSED' },
      { id: 2, year: 2027, status: 'OPEN' },
    ] as never)
    await a.load({ force: true })
    expect(getFiscalYears).toHaveBeenCalledTimes(2)
    expect(b.years.value).toHaveLength(2)
  })

  it('不同比赛各自缓存；失效后重新拉取', async () => {
    getFiscalYears.mockResolvedValueOnce([{ id: 1 }] as never)
    getFiscalYears.mockResolvedValueOnce([{ id: 2 }] as never)
    const { loadFiscalYears, invalidateFiscalYears } = await import('../useFiscalYears')
    const first = await loadFiscalYears('8')
    const second = await loadFiscalYears('9')
    expect(first).toEqual([{ id: 1 }])
    expect(second).toEqual([{ id: 2 }])
    expect(getFiscalYears).toHaveBeenCalledTimes(2)
    await loadFiscalYears('8')
    expect(getFiscalYears).toHaveBeenCalledTimes(2)
    getFiscalYears.mockResolvedValueOnce([{ id: 1, year: 2027 }] as never)
    invalidateFiscalYears('8')
    await loadFiscalYears('8')
    expect(getFiscalYears).toHaveBeenCalledTimes(3)
  })

  it('失败不缓存：下次调用重试', async () => {
    getFiscalYears.mockRejectedValueOnce(new Error('boom'))
    getFiscalYears.mockResolvedValueOnce([{ id: 3 }] as never)
    const { loadFiscalYears } = await import('../useFiscalYears')
    await expect(loadFiscalYears('10')).rejects.toThrow('boom')
    const rows = await loadFiscalYears('10')
    expect(rows).toEqual([{ id: 3 }])
    expect(getFiscalYears).toHaveBeenCalledTimes(2)
  })
})
