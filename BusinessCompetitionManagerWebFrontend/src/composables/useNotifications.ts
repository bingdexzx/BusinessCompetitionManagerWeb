// WebSocket 实时通知客户端：/ws/notifications，JWT 鉴权 + 自动重连
import { computed, getCurrentScope, onScopeDispose, ref } from 'vue'
import { runRefresh } from '@/api/refreshReads'
import { ensureFreshAccessToken, getAccessToken } from '@/api/client'

export interface NotificationPayload {
  type?: string
  id?: number
  kind?: string
  title?: string
  body?: string
  payload?: Record<string, unknown>
  createdAt?: string
  competitionId?: number
  competitionName?: string
}

type Handler = (message: NotificationPayload) => void

export interface ResourceChangeEvent {
  type?: string
  seq?: number
  resource?: string
  action?: string
  competitionId?: number | null
  payload?: Record<string, unknown>
  ts?: string
}

type ResourceHandler = (events: ResourceChangeEvent[]) => unknown

const handlers = new Set<Handler>()
interface Subscription {
  run: ResourceHandler
  accepts: (event: ResourceChangeEvent) => boolean
}
interface RefreshJob {
  queue: Map<string, ResourceChangeEvent>
  scopes: Set<Scope>
  timer?: ReturnType<typeof setTimeout>
  running: boolean
  failures: number
}
const resourceHandlers = new Set<Subscription>()
const jobs = new Map<Subscription, RefreshJob>()
const connected = ref(false)
const lastMessage = ref<NotificationPayload | null>(null)
const unreadCount = ref(0)

let socket: WebSocket | null = null
let retryTimer: ReturnType<typeof setTimeout> | null = null
let replayTimer: ReturnType<typeof setInterval> | null = null
let retryDelay = 1000
let started = false
let globalSubscribed = false
const subscriptions = new Set<number>()
const denied = ref(new Set<number>())
type Scope = string | number
const pending = new Map<string, ResourceChangeEvent>()
const confirmed = new Map<Scope, number>()
const delivered = new Set<string>()
const replayPages = new Map<Scope, number>()
let flushTimer: ReturnType<typeof setTimeout> | null = null
let flushing = false
let session = 0
let anonymousEvent = 0
const refreshFailed = ref(false)
const retrying = ref(false)
const pendingReset = new Map<Scope, number>()
const syncStatus = computed(() => {
  if (retrying.value) return '实时连接中断，正在重连'
  if (denied.value.size) return '比赛订阅被拒绝，请检查访问权限'
  if (refreshFailed.value) return '数据刷新失败，正在重试'
  return connected.value ? '实时连接正常' : '正在连接'
})
/** 心跳：半开连接（NAT/代理静默断开）期间事件全丢，靠 ping/pong 探活强制重连 */
let pingTimer: ReturnType<typeof setInterval> | null = null
let lastActivityAt = 0

const REPLAY_SEQ_PREFIX = 'gipfel:replay-v2:'
const ANON_USER_KEY = 'gipfel:anon-user:'
const MAX_REPLAY_PAGES = 20
/** 连接正常时也定时用 seq 重放补漏，覆盖推送队列溢出/瞬时发送失败 */
const REPLAY_INTERVAL_MS = 60_000
/** 系统级作用域：无比赛上下文的全局库资源（与后端 global 分组一致） */
const GLOBAL_SCOPE = 'global'

/** 控制帧（心跳/订阅确认/拒绝）：不得进入 lastMessage 或通知处理器 */
const CONTROL_TYPES = new Set([
  'pong',
  'resource:subscribed',
  'resource:unsubscribed',
  'resource:denied',
])

/** 从 JWT 解出用户 id：Django simplejwt 默认 user_id，兼容 userId/sub/uid/id */
function tokenUserId(token: string): string {
  if (!token) return ''
  try {
    const parts = token.split('.')
    if (parts.length < 2) return ''
    const payload = parts[1]
    if (!payload) return ''
    const base64 = payload.replace(/-/g, '+').replace(/_/g, '/')
    const padded = base64.padEnd(Math.ceil(base64.length / 4) * 4, '=')
    const json = decodeURIComponent(
      window
        .atob(padded)
        .split('')
        .map((c) => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2))
        .join(''),
    )
    const claims = JSON.parse(json) as Record<string, unknown>
    const id = claims.user_id ?? claims.userId ?? claims.sub ?? claims.uid ?? claims.id
    if (id === undefined || id === null) return ''
    const str = String(id)
    return str && str !== 'null' && str !== 'undefined' ? str : ''
  } catch {
    return ''
  }
}

/** 用户桶键：优先 token user id，其次 localStorage 用户 id，都没有则落稳定匿名桶（刷新不变） */
function getUserKey(): string {
  const fromToken = tokenUserId(getAccessToken())
  if (fromToken) return fromToken
  try {
    const storedId = window.localStorage.getItem('bcm.userId')
    if (storedId) return storedId
    const userJson = window.localStorage.getItem('bcm.user')
    if (userJson) {
      const user = JSON.parse(userJson) as { id?: number | string } | null
      if (user?.id !== undefined && user.id !== null && String(user.id) !== '') {
        return String(user.id)
      }
    }
  } catch {
    // 忽略脏 localStorage
  }
  let anon = window.localStorage.getItem(ANON_USER_KEY)
  if (!anon) {
    anon =
      (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : '') || `anon-${Date.now()}-${Math.random().toString(16).slice(2)}`
    try {
      window.localStorage.setItem(ANON_USER_KEY, anon)
    } catch {
      // 存储不可用时退化为本次会话内匿名桶
    }
  }
  return anon
}

function scopeOf(ev: ResourceChangeEvent): string | number {
  return ev.competitionId ? ev.competitionId : GLOBAL_SCOPE
}

function seqKey(scope: string | number): string {
  return `${REPLAY_SEQ_PREFIX}${getUserKey()}:${scope}`
}

function loadSeq(scope: Scope): number {
  const seq = Number(window.sessionStorage.getItem(seqKey(scope)))
  return Number.isSafeInteger(seq) && seq > 0 ? seq : 0
}

// 实时推送可乱序，只有顺序重放页可以推进持久化游标。
function queueResourceEvents(events: ResourceChangeEvent[], replay?: Scope): void {
  for (const ev of events) {
    const scope = scopeOf(ev)
    if (typeof scope === "number" && (!subscriptions.has(scope) || denied.value.has(scope))) continue
    if (replay !== undefined && scope !== replay) continue
    if (ev.seq && ev.seq <= loadSeq(scope)) continue
    // 后台不无限堆积推送。回到前台按资源重拉，再用未推进的游标核对历史。
    if (document.hidden && ev.seq && replay === undefined) {
      const resource = ev.action === 'deleted' ? '*' : ev.resource
      pending.set('hidden:' + scope + ':' + resource, { competitionId: ev.competitionId, resource })
      continue
    }
    const key = ev.seq ? scope + ':' + ev.seq
      : ev.resource ? 'signal:' + scope + ':' + ev.resource : 'anon:' + ++anonymousEvent
    if (!delivered.has(key)) pending.set(key, ev)
    if (replay !== undefined && ev.seq) {
      confirmed.set(scope, Math.max(confirmed.get(scope) ?? 0, ev.seq))
    }
  }
  scheduleFlush(400)
}

function scheduleFlush(delay: number) {
  if (flushTimer || flushing || (!pending.size && !confirmed.size && !pendingReset.size)) return
  flushTimer = setTimeout(() => void flushBatch(), delay)
}

function active(event: ResourceChangeEvent) {
  const cid = event.competitionId
  return !cid || (subscriptions.has(cid) && !denied.value.has(cid))
}

// 每个订阅单独串行重试。仅当某作用域的相关刷新均完成后，才提交该作用域的游标。
function checkpoint() {
  refreshFailed.value = [...jobs.values()].some(job => job.failures > 0)
  if (flushing || pending.size) return
  const blocked = new Set([...jobs.values()].flatMap(job => [...job.scopes]))
  for (const [scope, seq] of pendingReset) {
    if (blocked.has(scope)) continue
    window.sessionStorage.setItem(seqKey(scope), String(seq))
    pendingReset.delete(scope)
  }
  for (const [scope, seq] of confirmed) {
    if (blocked.has(scope)) continue
    if (seq > loadSeq(scope)) window.sessionStorage.setItem(seqKey(scope), String(seq))
    confirmed.delete(scope)
  }
}

function cancelJob(sub: Subscription) {
  const job = jobs.get(sub)
  if (job?.timer) clearTimeout(job.timer)
  jobs.delete(sub)
}

async function runJob(sub: Subscription, job: RefreshJob) {
  if (job.running || job.timer || document.hidden || jobs.get(sub) !== job) return
  job.running = true
  const batch = [...job.queue.values()].filter(active)
  job.queue.clear()
  let delay = 0
  try {
    const busy = batch.length && (await sub.run(batch)) === false
    if (busy) delay = 500 // 正在保存，稍后补刷
    else job.failures = 0
  } catch {
    delay = Math.min(60000, 5000 * 2 ** job.failures++)
  }
  if (jobs.get(sub) !== job) return
  job.running = false
  if (delay) {
    for (const event of batch) {
      const key = refreshKey(event)
      if (!job.queue.has(key)) job.queue.set(key, event)
    }
    job.timer = setTimeout(() => {
      job.timer = undefined
      void runJob(sub, job)
    }, delay)
  } else if (job.queue.size) {
    job.scopes = new Set([...job.queue.values()].map(scopeOf))
    void runJob(sub, job)
  } else {
    jobs.delete(sub)
  }
  checkpoint()
}

function refreshKey(event: ResourceChangeEvent) {
  return [scopeOf(event), event.resource, event.action, event.payload?.path, event.payload?.reason].join(':')
}

function flushBatch() {
  flushTimer = null
  if (document.hidden) return
  flushing = true
  const batch = [...pending].filter(([, event]) => active(event))
  pending.clear()
  const events = batch.map(([, event]) => event).sort((a, b) => (a.seq ?? 0) - (b.seq ?? 0))
  for (const sub of resourceHandlers) {
    const relevant = events.filter(sub.accepts)
    if (!relevant.length) continue
    const job: RefreshJob = jobs.get(sub) ?? {
      queue: new Map(), scopes: new Set(), running: false, failures: 0,
    }
    jobs.set(sub, job)
    for (const event of relevant) {
      job.scopes.add(scopeOf(event))
      // 等待重试时同类变更只需重拉一次，避免离线期间堆积大量任务。
      const key = event.seq && !job.timer ? scopeOf(event) + ':' + event.seq : refreshKey(event)
      job.queue.set(key, event)
    }
    void runJob(sub, job)
  }
  for (const [key, event] of batch) if (event.seq) delivered.add(key)
  while (delivered.size > 5000) delivered.delete(delivered.values().next().value!)
  flushing = false
  checkpoint()
  if (pending.size) scheduleFlush(400)
}

function sendSubscribe(cid: number): void {
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ type: 'subscribe', competitionId: cid }))
    // 断线期间可能漏事件：带上本地 seq 游标请求重放
    socket.send(JSON.stringify({ type: 'replay', allowReset: true, competitionId: cid, lastSeq: loadSeq(cid) }))
  }
}

function sendSubscribeGlobal(): void {
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ type: 'subscribe', scope: GLOBAL_SCOPE }))
    socket.send(
      JSON.stringify({ type: 'replay', allowReset: true, scope: GLOBAL_SCOPE, lastSeq: loadSeq(GLOBAL_SCOPE) }),
    )
  }
}

/** 请求某一作用域的重放；hasMore 时由调用方带最后一条 seq 续拉 */
function requestReplay(scope: string | number, lastSeq: number): void {
  if (!socket || socket.readyState !== WebSocket.OPEN) return
  if (scope === GLOBAL_SCOPE) {
    socket.send(JSON.stringify({ type: 'replay', allowReset: true, scope: GLOBAL_SCOPE, lastSeq }))
  } else {
    socket.send(JSON.stringify({ type: 'replay', allowReset: true, competitionId: Number(scope), lastSeq }))
  }
}

function replayAllScopes(): void {
  if (!socket || socket.readyState !== WebSocket.OPEN) return
  if (globalSubscribed) queueResourceEvents([{ resource: 'messages' }])
  if (globalSubscribed) requestReplay(GLOBAL_SCOPE, loadSeq(GLOBAL_SCOPE))
  for (const cid of subscriptions.keys()) {
    if (denied.value.has(cid)) sendSubscribe(cid)
    else requestReplay(cid, loadSeq(cid))
  }
}

function wsUrl(token: string): string {
  const proto = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${proto}://${window.location.host}/ws/notifications?token=${encodeURIComponent(token)}`
}

let openedAt = 0
/** 下次连接前强制换新 token（握手被拒时置位，避免拿失效 token 空转重连） */
let forceRefreshNext = false

async function connect(): Promise<void> {
  if (!started) return
  const epoch = session
  const token = await ensureFreshAccessToken({ force: forceRefreshNext }).catch(() => '')
  if (!started || session !== epoch || socket) return
  if (!token) {
    scheduleReconnect()
    return
  }
  forceRefreshNext = false
  try {
    socket = new WebSocket(wsUrl(token))
  } catch {
    scheduleReconnect()
    return
  }
  const current = socket
  socket.onopen = () => {
    if (current !== socket || epoch !== session) return
    openedAt = Date.now()
    lastActivityAt = openedAt
    connected.value = true
    retrying.value = false
    retryDelay = 1000
    replayPages.clear()
    if (globalSubscribed) sendSubscribeGlobal()
    subscriptions.forEach(sendSubscribe)
    startPing()
    queueResourceEvents([{ resource: 'messages' }])
  }
  socket.onmessage = (event: MessageEvent) => {
    if (current !== socket || epoch !== session) return
    lastActivityAt = Date.now()
    try {
      const data = JSON.parse(String(event.data)) as NotificationPayload & {
        events?: ResourceChangeEvent[]
        hasMore?: boolean
        resetSeq?: number
      }
      const cid = Number(data.competitionId)
      if (cid && subscriptions.has(cid)) {
        if (data.type === 'resource:denied') denied.value.add(cid)
        if (data.type === 'resource:subscribed' && denied.value.delete(cid)) {
          queueResourceEvents([{ competitionId: cid, resource: '*' }])
        }
      }
      if (!data.type || CONTROL_TYPES.has(data.type)) return
      if (data.type === 'resource:changed') {
        queueResourceEvents([data as ResourceChangeEvent])
        return
      }
      if (data.type === 'resource:replay') {
        const events = Array.isArray(data.events) ? data.events : []
        const scope = Number(data.competitionId) || GLOBAL_SCOPE
        if (cid && (!subscriptions.has(cid) || denied.value.has(cid))) return
        if (typeof data.resetSeq === 'number' && Number.isSafeInteger(data.resetSeq) && data.resetSeq >= 0) {
          replayPages.delete(scope)
          confirmed.delete(scope)
          pendingReset.set(scope, data.resetSeq)
          for (const key of delivered) if (key.startsWith(scope + ':')) delivered.delete(key)
          queueResourceEvents([{ competitionId: cid || null, resource: '*' }])
          return
        }
        queueResourceEvents(events, scope)
        const lastSeq = Number(events[events.length - 1]?.seq ?? 0)
        const pages = replayPages.get(scope) ?? 0
        if (data.hasMore && lastSeq > 0 && pages < MAX_REPLAY_PAGES) {
          replayPages.set(scope, pages + 1)
          requestReplay(scope, lastSeq)
        } else {
          replayPages.delete(scope)
        }
        return
      }
      if (data.type === 'stock-updated' || data.payload?.type === 'stock-updated') {
        if (cid && subscriptions.has(cid)) {
          queueResourceEvents([{ competitionId: cid, resource: 'stock', action: 'updated' }])
        }
        return
      }
      if (data.type === 'inbox:changed' || data.type === 'notification') {
        queueResourceEvents([{ resource: 'messages' }])
        if (data.type === 'inbox:changed') return
      }
      lastMessage.value = data
      if (data.type === 'notification') unreadCount.value += 1
      handlers.forEach((handler) => handler(data))
    } catch {
      // 忽略非 JSON 帧
    }
  }
  socket.onclose = () => {
    if (current !== socket || epoch !== session) return
    socket = null
    connected.value = false
    stopPing()
    const lived = openedAt ? Date.now() - openedAt : 0
    openedAt = 0
    if (lived < 1000) forceRefreshNext = true
    scheduleReconnect()
  }
  socket.onerror = () => {
    if (current !== socket || epoch !== session) return
    socket?.close()
  }
}

function scheduleReconnect(): void {
  if (!started || retryTimer) return
  retrying.value = true
  retryTimer = setTimeout(() => {
    retryTimer = null
    if (!started) return
    retryDelay = Math.min(retryDelay * 2, 30_000)
    void connect()
  }, retryDelay)
}

const PING_INTERVAL_MS = 30_000
/** 超过该时长没收到任何帧（含 pong）就视为半开连接，主动断开触发重连 */
const STALE_AFTER_MS = 70_000

function startPing(): void {
  stopPing()
  pingTimer = setInterval(() => {
    if (!socket || socket.readyState !== WebSocket.OPEN) return
    if (Date.now() - lastActivityAt > STALE_AFTER_MS) {
      // 静默半开连接：服务端/中间设备已丢状态，主动断开走重连+seq 重放
      socket.close()
      return
    }
    socket.send(JSON.stringify({ type: 'ping' }))
  }, PING_INTERVAL_MS)
}

function stopPing(): void {
  if (pingTimer) {
    clearInterval(pingTimer)
    pingTimer = null
  }
}

function resumeSync() {
  if (document.hidden) return
  for (const [sub, job] of jobs) void runJob(sub, job)
  scheduleFlush(0)
  if (Date.now() - lastActivityAt > STALE_AFTER_MS && socket?.readyState === WebSocket.OPEN) {
    socket.close()
  } else {
    replayAllScopes()
  }
}

export function startNotifications(): void {
  if (started) return
  started = true
  document.addEventListener("visibilitychange", resumeSync)
  replayTimer = setInterval(() => {
    if (!document.hidden) replayAllScopes()
  }, REPLAY_INTERVAL_MS)
  void connect()
}

export function stopNotifications(): void {
  started = false
  document.removeEventListener("visibilitychange", resumeSync)
  globalSubscribed = false
  openedAt = 0
  forceRefreshNext = false
  subscriptions.clear()
  denied.value.clear()
  lastMessage.value = null
  for (const sub of jobs.keys()) cancelJob(sub)
  session++
  retrying.value = false
  pendingReset.clear()
  flushing = false
  refreshFailed.value = false
  pending.clear()
  confirmed.clear()
  delivered.clear()
  replayPages.clear()
  if (flushTimer) {
    clearTimeout(flushTimer)
    flushTimer = null
  }
  if (retryTimer) {
    clearTimeout(retryTimer)
    retryTimer = null
  }
  if (replayTimer) {
    clearInterval(replayTimer)
    replayTimer = null
  }
  stopPing()
  const previous = socket
  socket = null
  previous?.close()
  connected.value = false
  unreadCount.value = 0
}

export function subscribeCompetition(cid: number | string): void {
  const id = Number(cid)
  if (!id) return
  if (subscriptions.has(id)) return
  subscriptions.add(id)
  sendSubscribe(id)
}

export function unsubscribeCompetition(cid: number | string): void {
  const id = Number(cid)
  if (!subscriptions.delete(id)) return
  denied.value.delete(id)
  confirmed.delete(id)
  pendingReset.delete(id)
  replayPages.delete(id)
  for (const [key, event] of pending) {
    if (scopeOf(event) === id) pending.delete(key)
  }
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ type: 'unsubscribe', competitionId: id }))
  }
}

/** 订阅系统级资源变更（登录后常驻；重连自动恢复 + 本地 seq 游标重放） */
export function subscribeGlobal(): void {
  if (globalSubscribed) return
  globalSubscribed = true
  sendSubscribeGlobal()
}

/** 组件内订阅资源变更：400ms 去抖合并后回调事件批次（通常就在回调里增量重拉） */
export function useResourceChanged(handler: ResourceHandler, accepts: Subscription['accepts'] = () => true) {
  const sub = { run: handler, accepts }
  resourceHandlers.add(sub)
  if (getCurrentScope()) onScopeDispose(() => {
    resourceHandlers.delete(sub)
    cancelJob(sub)
    checkpoint()
  })
  return { connected }
}

/** 返回 false 表示当前正在保存，队列保留变更并在空闲后补刷。 */
export function useResourceRefresh(
  resources: string[] | 'all',
  loader: () => unknown,
) {
  const wanted = resources === 'all' ? null : new Set(resources)
  return useResourceChanged(() => runRefresh(loader), ev => ev.resource === '*' || !wanted || wanted.has(ev.resource ?? ''))
}

export function setUnread(count: number): void {
  unreadCount.value = Math.max(0, Math.trunc(count) || 0)
}

export function resetUnread(): void {
  setUnread(0)
}

export function useNotifications(handler?: Handler) {
  if (handler) {
    handlers.add(handler)
    if (getCurrentScope()) onScopeDispose(() => handlers.delete(handler))
  }
  return {
    connected,
    lastMessage,
    syncStatus,
    retrying,
    refreshFailed,
    accessDenied: computed(() => denied.value.size > 0),
    unreadCount: computed(() => unreadCount.value),
    startNotifications,
    stopNotifications,
    resetUnread,
    setUnread,
  }
}
