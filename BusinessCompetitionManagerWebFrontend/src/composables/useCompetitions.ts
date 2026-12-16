// 比赛列表共享缓存：顶栏切换器 + 比赛列表页共用一次请求（同页并发/先后挂载不重复拉）。
// 写操作与广播用 force 刷新；登出/切换账号 invalidate，避免跨账号脏数据。
import { ref, type Ref } from 'vue'
import { getCompetitions } from '@/api'
import type { Competition } from '@/api/types'

const competitions = ref<Competition[]>([])
const CACHE_TTL_MS = 30_000
let loaded = false
let loadedAt = 0
let inflight: Promise<Competition[]> | null = null
let seq = 0

/** 失效缓存（登出/切换账号/外部清空）：下次 load 必重拉 */
export function invalidateCompetitions(): void {
  loaded = false
  loadedAt = 0
  inflight = null
  seq += 1
}

export function loadCompetitions(
  options: { force?: boolean } = {},
): Promise<Competition[]> {
  if (!options.force && loaded && Date.now() - loadedAt < CACHE_TTL_MS) {
    return Promise.resolve(competitions.value)
  }
  if (options.force) {
    // 强制刷新：作废在飞旧请求（旧响应由 seq 丢弃），本次重新拉取
    loaded = false
    inflight = null
    seq += 1
  }
  if (inflight) return inflight
  seq += 1
  const mine = seq
  const request = getCompetitions()
    .then((rows) => {
      if (mine === seq) {
        competitions.value = rows
        loaded = true
        loadedAt = Date.now()
      }
      return competitions.value
    })
    .finally(() => {
      if (inflight === request) inflight = null
    })
  inflight = request
  return request
}

export function useCompetitions(): {
  competitions: Ref<Competition[]>
  load: (options?: { force?: boolean }) => Promise<Competition[]>
} {
  return { competitions, load: loadCompetitions }
}
