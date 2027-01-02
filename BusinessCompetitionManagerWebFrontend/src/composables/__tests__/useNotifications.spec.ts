import { effectScope } from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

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

  async function setup() {
    sessionStorage.clear()
    localStorage.setItem('bcm.userId', '123')
    const api = await import('../useNotifications')
    api.subscribeCompetition(42)
    api.subscribeGlobal()
    vi.useFakeTimers()
    api.startNotifications()
    await vi.advanceTimersByTimeAsync(0)
    const socket = FakeSocket.instances[0]!
    socket.onopen?.()
    socket.sent = []
    const send = (data: unknown) => socket.onmessage?.({ data: JSON.stringify(data) } as MessageEvent)
    return { api, socket, send }
  }

  const key = 'gipfel:replay-v2:123:42'
  const event = (seq: number) => ({type:'resource:changed', competitionId:42, resource:'stock', seq})
  afterEach(() => {
    vi.useRealTimers()
    localStorage.clear()
    sessionStorage.clear()
    vi.unstubAllGlobals()
  })

  it('实时先到不跳过旧事件，同批及重放均去重，游标按标签页隔离', async () => {
    const { api, send } = await setup()
    const seen: number[] = []
    const scope = effectScope()
    scope.run(() => api.useResourceChanged(batch => { seen.push(...batch.filter(e=>e.seq).map(e => e.seq!)) }))
    localStorage.setItem(key,'100')
    send(event(12))
    send(event(12))
    await vi.advanceTimersByTimeAsync(400)
    expect(sessionStorage.getItem(key)).toBeNull()
    send({type:'resource:replay',competitionId:42,events:[event(11),event(12)]})
    await vi.advanceTimersByTimeAsync(400)
    expect(seen).toEqual([12,11])
    expect(sessionStorage.getItem(key)).toBe('12')
    scope.stop()
    api.stopNotifications()
  })

  it('刷新失败不确认，重试成功后保存进度', async () => {
    const {api,send} = await setup()
    const load = vi.fn<() => Promise<void>>().mockRejectedValueOnce(new Error()).mockResolvedValue(undefined)
    api.useResourceRefresh(['stock'], load)
    send({type:'resource:replay',competitionId:42,events:[event(20)]})
    await vi.advanceTimersByTimeAsync(400)
    expect(sessionStorage.getItem(key)).toBeNull()
    await vi.advanceTimersByTimeAsync(5000)
    expect(sessionStorage.getItem(key)).toBe('20')
    api.stopNotifications()
  })

  it('全局与比赛交错补发，分页互不干扰', async () => {
    const {api,send,socket} = await setup()
    await vi.advanceTimersByTimeAsync(60000)
    send({type:'resource:replay',competitionId:null,events:[{seq:200}],hasMore:true})
    send({type:'resource:replay',competitionId:42,events:[event(300)],hasMore:true})
    expect(parseSent(socket).slice(-2)).toMatchObject([
      {type:'replay',scope:'global',lastSeq:200},{type:'replay',competitionId:42,lastSeq:300},
    ])
    api.stopNotifications()
  })
  it('重复订阅无副作用，离开比赛后忽略迟到帧，旧连接关闭不重连', async () => {
    const {api,send,socket} = await setup()
    api.subscribeCompetition(42)
    expect(socket.sent).toHaveLength(0)
    const load = vi.fn<() => void>()
    api.useResourceRefresh(['stock'], load)
    send(event(1))
    api.unsubscribeCompetition(42)
    send(event(2))
    await vi.advanceTimersByTimeAsync(500)
    expect(load).not.toHaveBeenCalled()
    api.stopNotifications()
    api.startNotifications()
    await vi.advanceTimersByTimeAsync(0)
    FakeSocket.instances[1]!.onopen?.()
    socket.onclose?.()
    await vi.advanceTimersByTimeAsync(5000)
    expect(FakeSocket.instances).toHaveLength(2)
    expect(api.useNotifications().connected.value).toBe(true)
    api.stopNotifications()
  })
  it('股票按比赛合并，已读信号刷新收件箱而不增加未读数', async () => {
    const {api, send} = await setup()
    await vi.advanceTimersByTimeAsync(400)
    const stock = vi.fn<() => void>()
    const inbox = vi.fn<() => void>()
    api.useResourceRefresh(['stock'], stock)
    api.useResourceRefresh(['messages'], inbox)
    send({type:'stock-updated', competitionId:43})
    await vi.advanceTimersByTimeAsync(400)
    expect(stock).not.toHaveBeenCalled()
    send({type:'stock-updated', competitionId:42})
    send(event(30))
    send({type:'inbox:changed'})
    await vi.advanceTimersByTimeAsync(400)
    expect(stock).toHaveBeenCalledTimes(1)
    expect(inbox).toHaveBeenCalledTimes(1)
    expect(api.useNotifications().unreadCount.value).toBe(0)
    api.stopNotifications()
  })
  it('补发历史过期后重新加载，确认后从新位置继续', async () => {
    const {api,send,socket} = await setup()
    sessionStorage.setItem(key,'500')
    const load = vi.fn<() => void>()
    api.useResourceRefresh(['contracts'],load)
    send({type:'resource:replay',competitionId:42,events:[],resetSeq:7})
    expect(sessionStorage.getItem(key)).toBe('500')
    await vi.advanceTimersByTimeAsync(400)
    expect(load).toHaveBeenCalledTimes(1)
    expect(sessionStorage.getItem(key)).toBe('7')
    await vi.advanceTimersByTimeAsync(60000)
    expect(parseSent(socket).filter(frame => frame.type === 'replay').slice(-1)[0]).toMatchObject({competitionId:42,lastSeq:7})
    api.stopNotifications()
  })

  it('一万次重复投递只触发一次刷新，确认五千个唯一事件', async () => {
    const {api,send} = await setup()
    const load = vi.fn<() => void>()
    api.useResourceRefresh(['stock'],load)
    for (let i=1;i<=5000;i++) {
      send(event(i))
      send(event(i))
    }
    for (let i=0;i<25;i++) {
      send({type:'resource:replay',competitionId:42,
        events:Array.from({length:200},(_,j)=>event(i*200+j+1)),hasMore:i<24})
    }
    await vi.advanceTimersByTimeAsync(400)
    expect(load).toHaveBeenCalledTimes(1)
    expect(sessionStorage.getItem(key)).toBe('5000')
    api.stopNotifications()
  })

  it('暂时无法刷新登录凭证时自动恢复连接', async () => {
    const client = await import('@/api/client')
    vi.mocked(client.ensureFreshAccessToken).mockResolvedValueOnce('')
    vi.useFakeTimers()
    const api = await import('../useNotifications')
    api.startNotifications()
    await vi.advanceTimersByTimeAsync(0)
    expect(api.useNotifications().retrying.value).toBe(true)
    await vi.advanceTimersByTimeAsync(1100)
    FakeSocket.instances[0]!.onopen?.()
    expect(api.useNotifications().retrying.value).toBe(false)
    api.stopNotifications()
  })
  it('隐藏期间不刷新也不推进，回到前台后合并刷新', async () => {
    const {api,send} = await setup()
    const load = vi.fn<() => void>()
    api.useResourceRefresh(['stock'], load)
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true)
    try {
      send({type:'resource:replay',competitionId:42,events:[event(9)]})
      await vi.advanceTimersByTimeAsync(500)
      expect(load).not.toHaveBeenCalled()
      expect(sessionStorage.getItem(key)).toBeNull()
      hidden.mockReturnValue(false)
      document.dispatchEvent(new Event('visibilitychange'))
      await vi.advanceTimersByTimeAsync(500)
      expect(load).toHaveBeenCalledTimes(1)
      expect(sessionStorage.getItem(key)).toBe('9')
    } finally {
      hidden.mockRestore()
      api.stopNotifications()
    }
  })
  it('撤权期间不分发比赛信号，恢复后校准所有页面数据', async () => {
    const {api,send} = await setup()
    const load = vi.fn<() => void>()
    api.useResourceRefresh(['contracts'],load)
    send({type:'resource:denied',competitionId:42})
    send({...event(40), resource:'contracts'})
    await vi.advanceTimersByTimeAsync(500)
    expect(load).not.toHaveBeenCalled()
    expect(api.useNotifications().accessDenied.value).toBe(true)
    send({type:'resource:subscribed',competitionId:42})
    await vi.advanceTimersByTimeAsync(500)
    expect(load).toHaveBeenCalledTimes(1)
    expect(api.useNotifications().accessDenied.value).toBe(false)
    api.stopNotifications()
  })
  it('刷新失败只重试对应订阅，不阻塞其他资源', async () => {
    const {api,send} = await setup()
    const failing = vi.fn<() => Promise<void>>().mockRejectedValueOnce(new Error('网络故障'))
    const healthy = vi.fn<() => void>()
    api.useResourceRefresh(['stock'], failing)
    api.useResourceRefresh(['stock','users'], healthy)
    send({type:'resource:replay',competitionId:42,events:[event(4)]})
    await vi.advanceTimersByTimeAsync(400)
    send({type:'resource:replay',competitionId:null,events:[{seq:5,resource:'users'}]})
    await vi.advanceTimersByTimeAsync(400)
    expect(healthy).toHaveBeenCalledTimes(2)
    expect(sessionStorage.getItem('gipfel:replay-v2:123:global')).toBe('5')
    expect(sessionStorage.getItem(key)).toBeNull()
    await vi.advanceTimersByTimeAsync(5000)
    expect(failing).toHaveBeenCalledTimes(2)
    expect(healthy).toHaveBeenCalledTimes(2)
    expect(sessionStorage.getItem(key)).toBe('4')
    api.stopNotifications()
  })

  it('保存中暂缓并补刷，内部已提示的网络错误仍需重试', async () => {
    const {api,send} = await setup()
    const {trackRead} = await import('@/api/refreshReads')
    const load = vi.fn<() => false | Promise<void>>().mockReturnValueOnce(false).mockImplementationOnce(async () => {
      await trackRead(Promise.reject(new Error('离线'))).catch(() => undefined)
    })
    api.useResourceRefresh(['stock'],load)
    send({type:'resource:replay',competitionId:42,events:[event(7)]})
    await vi.advanceTimersByTimeAsync(900)
    expect(load).toHaveBeenCalledTimes(2)
    expect(sessionStorage.getItem(key)).toBeNull()
    await vi.advanceTimersByTimeAsync(5000)
    expect(sessionStorage.getItem(key)).toBe('7')
    api.stopNotifications()
  })
})
