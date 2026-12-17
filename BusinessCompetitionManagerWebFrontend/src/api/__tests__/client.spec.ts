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
    const assertion = expect(pending).rejects.toMatchObject({ status: 408, code: 408 })
    await vi.advanceTimersByTimeAsync(1000)
    await assertion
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
