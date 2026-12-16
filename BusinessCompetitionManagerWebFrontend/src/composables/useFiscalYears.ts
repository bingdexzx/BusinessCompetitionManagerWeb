// 财年列表共享缓存：同一比赛多组件（侧栏财年徽标 + 各业务页）共用一份数据 / 一次请求。
// 写操作后通过 force 刷新（或先 invalidate）避免读旧；失败不写缓存，下次调用自动重试。
import { computed, ref, type ComputedRef, type Ref } from 'vue'
import { getFiscalYears } from '@/api'
import type { FiscalYear } from '@/api/types'

const yearsByCid = new Map<string, Ref<FiscalYear[]>>()
const loadedCids = new Set<string>()
const inflight = new Map<string, Promise<FiscalYear[]>>()
const seqByCid = new Map<string, number>()

function ensureYears(cid: string): Ref<FiscalYear[]> {
  let entry = yearsByCid.get(cid)
  if (!entry) {
    entry = ref<FiscalYear[]>([])
    yearsByCid.set(cid, entry)
  }
  return entry
}

function bumpSeq(cid: string): number {
  const next = (seqByCid.get(cid) ?? 0) + 1
  seqByCid.set(cid, next)
  return next
}

/** 作废某比赛的缓存与在飞请求（旧响应由 seq 丢弃），下次 load 会重拉 */
export function invalidateFiscalYears(cid: string | number): void {
  const key = String(cid ?? '')
  if (!key) return
  loadedCids.delete(key)
  inflight.delete(key)
  bumpSeq(key)
}

export function loadFiscalYears(
  cid: string | number,
  options: { force?: boolean } = {},
): Promise<FiscalYear[]> {
  const key = String(cid ?? '')
  if (!key) return Promise.resolve([])
  const target = ensureYears(key)
  if (!options.force && loadedCids.has(key)) return Promise.resolve(target.value)
  if (options.force) {
    // 强制刷新：作废在飞旧请求，让本次调用重新拉取
    loadedCids.delete(key)
    inflight.delete(key)
    bumpSeq(key)
  }
  const existing = inflight.get(key)
  if (existing) return existing
  const seq = bumpSeq(key)
  const request = getFiscalYears(key)
    .then((rows) => {
      if (seqByCid.get(key) === seq) {
        target.value = rows
        loadedCids.add(key)
      }
      return target.value
    })
    .finally(() => {
      if (inflight.get(key) === request) inflight.delete(key)
    })
  inflight.set(key, request)
  return request
}

/** 组件内用法：`years` 为共享响应式列表；`load({ force: true })` 用于广播/写操作后刷新 */
export function useFiscalYears(cidSource: () => string | number | null | undefined): {
  years: ComputedRef<FiscalYear[]>
  loading: Ref<boolean>
  load: (options?: { force?: boolean }) => Promise<FiscalYear[]>
} {
  const cid = computed(() => String(cidSource() ?? ''))
  const years = computed<FiscalYear[]>(() => ensureYears(cid.value).value)
  const loading = ref(false)
  async function load(options: { force?: boolean } = {}): Promise<FiscalYear[]> {
    loading.value = true
    try {
      return await loadFiscalYears(cid.value, options)
    } finally {
      loading.value = false
    }
  }
  return { years, loading, load }
}
