import { beforeEach, describe, expect, it, vi } from 'vitest'

const getCompetitions = vi.fn<() => Promise<unknown[]>>()
vi.mock('@/api', () => ({
  getCompetitions: () => getCompetitions(),
}))

describe('useCompetitions 共享缓存', () => {
  beforeEach(() => {
    vi.resetModules()
    getCompetitions.mockReset()
  })

  it('并发加载共用一次请求；force 刷新后更新共享列表', async () => {
    getCompetitions.mockResolvedValueOnce([{ id: 1, name: '甲赛' }] as never)
    const { useCompetitions } = await import('../useCompetitions')
    const topbar = useCompetitions()
    const listPage = useCompetitions()
    await Promise.all([topbar.load(), listPage.load()])
    expect(getCompetitions).toHaveBeenCalledTimes(1)
    expect(topbar.competitions.value).toHaveLength(1)
    expect(listPage.competitions.value).toHaveLength(1)

    getCompetitions.mockResolvedValueOnce([
      { id: 1, name: '甲赛' },
      { id: 2, name: '乙赛' },
    ] as never)
    await listPage.load({ force: true })
    expect(getCompetitions).toHaveBeenCalledTimes(2)
    expect(topbar.competitions.value).toHaveLength(2)
  })

  it('invalidate 后重新拉取；失败不缓存', async () => {
    getCompetitions.mockResolvedValueOnce([{ id: 1 }] as never)
    const { loadCompetitions, invalidateCompetitions } = await import('../useCompetitions')
    await loadCompetitions()
    await loadCompetitions()
    expect(getCompetitions).toHaveBeenCalledTimes(1)
    getCompetitions.mockResolvedValueOnce([{ id: 2 }] as never)
    invalidateCompetitions()
    expect(await loadCompetitions()).toEqual([{ id: 2 }])
    expect(getCompetitions).toHaveBeenCalledTimes(2)

    getCompetitions.mockRejectedValueOnce(new Error('boom'))
    getCompetitions.mockResolvedValueOnce([{ id: 3 }] as never)
    await expect(loadCompetitions({ force: true })).rejects.toThrow('boom')
    expect(await loadCompetitions()).toEqual([{ id: 3 }])
  })
})
