import { afterEach, describe, expect, it, vi } from 'vitest'
import { request } from '../client'

describe('client 请求超时（悬挂请求不再让 loading 永远转圈）', () => {
  afterEach(() => {
    vi.unstubAllGlobals()
    vi.useRealTimers()
  })

  it('fetch 悬挂时按 timeoutMs 抛 408 ApiError', async () => {
    vi.useFakeTimers()
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_url: string, init: RequestInit) =>
          new Promise((_resolve, reject) => {
            init.signal?.addEventListener('abort', () =>
              reject(new DOMException('Aborted', 'AbortError')),
            )
          }),
      ),
    )
    const pending = request('/slow', { timeoutMs: 1000 })
    // 先挂空 catch：推进定时器触发超时拒绝时不会出现未处理拒绝
    pending.catch(() => {})
    await vi.advanceTimersByTimeAsync(1000)
    await expect(pending).rejects.toMatchObject({ status: 408, code: 408 })
  })

  it('正常响应在超时前返回，不触发超时', async () => {
    vi.useFakeTimers()
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        text: async () => '{"a":1}',
      })),
    )
    await expect(request('/fast', { timeoutMs: 1000 })).resolves.toEqual({ a: 1 })
  })
})
