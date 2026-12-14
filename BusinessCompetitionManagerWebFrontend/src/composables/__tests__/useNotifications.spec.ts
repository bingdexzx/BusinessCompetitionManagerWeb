import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/api/client', () => ({
  ensureFreshAccessToken: vi.fn<(...args: unknown[]) => Promise<string>>(() =>
    Promise.resolve('token-1'),
  ),
  getAccessToken: vi.fn<() => string>(() => 'token-1'),
}))

class FakeSocket {
  static OPEN = 1
  static instances: FakeSocket[] = []
  readyState = FakeSocket.OPEN
  sent: string[] = []
  onopen: (() => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null

  constructor(public url: string) {
    FakeSocket.instances.push(this)
  }

  send(data: string): void {
    this.sent.push(data)
  }

  close(): void {
    this.readyState = 3
  }
}

function parseSent(socket: FakeSocket): Array<Record<string, unknown>> {
  return socket.sent.map((item) => JSON.parse(item) as Record<string, unknown>)
}

describe('useNotifications replay', () => {
  beforeEach(() => {
    vi.resetModules()
    vi.clearAllMocks()
    FakeSocket.instances = []
    vi.stubGlobal('WebSocket', FakeSocket)
  })

  it('hasMore=true 时带最后一条 seq 继续请求重放', async () => {
    const { startNotifications, stopNotifications } = await import('../useNotifications')
    startNotifications()
    await vi.waitFor(() => expect(FakeSocket.instances).toHaveLength(1))
    const socket = FakeSocket.instances[0]!
    socket.onopen?.()

    const events = Array.from({ length: 200 }, (_, index) => ({
      seq: index + 1,
      resource: 'contracts',
      action: 'updated',
      competitionId: 42,
      payload: {},
      ts: '2026-12-10T10:00:00Z',
    }))
    socket.onmessage?.({
      data: JSON.stringify({
        type: 'resource:replay',
        competitionId: 42,
        events,
        hasMore: true,
      }),
    } as MessageEvent)

    const replay = parseSent(socket).find((item) => item.type === 'replay')
    expect(replay).toMatchObject({ competitionId: 42, lastSeq: 200 })
    stopNotifications()
  })
})
