import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { notify } from '@/utils/feedback'
import { getStockAutoAdvance, setStockAutoAdvance, type StockAutoAdvance } from '@/api'
import { errorMessage } from '@/utils/errors'
import { useResourceChanged } from './useNotifications'

export function useStockAutoAdvance(cid: () => string | null, sync: () => void) {
  const plan = ref<StockAutoAdvance>()
  const dialog = ref(false)
  const interval = ref(60)
  const saving = ref(false)
  const warning = ref('')
  const seconds = ref(0)
  const enabled = computed(() => !!plan.value?.enabled)
  let version = 0
  let due = 0
  let nextCheck = 0
  let reading = false

  function apply(value: StockAutoAdvance) {
    plan.value = value
    warning.value = value.lastError ? '自动推进已停止，' + value.lastError : ''
    if (!dialog.value) interval.value = value.intervalSeconds
    if (value.enabled) dialog.value = false
    if (value.nextAt) {
      due = Date.now() + Date.parse(value.nextAt) - Date.parse(value.serverTime)
      seconds.value = Math.ceil((due - Date.now()) / 1000)
    }
  }

  async function refresh(background = false) {
    const id = cid()
    if (!id) return
    if (saving.value) return false
    const request = ++version
    reading = true
    try {
      const data = await getStockAutoAdvance(id)
      if (request !== version) return
      if (enabled.value && plan.value?.nextAt !== data.nextAt) sync()
      apply(data)
    } catch (e) {
      if (request === version) warning.value = errorMessage(e, '无法读取自动推进状态')
      if (background) throw e
    } finally {
      if (request === version) {
        reading = false
        nextCheck = Date.now() + 3000
      }
    }
  }

  async function toggle(start: boolean) {
    const id = cid()
    if (!id) return
    if (saving.value) return false
    const request = ++version
    saving.value = true
    reading = false
    try {
      const data = await setStockAutoAdvance(id, start, start ? interval.value : undefined)
      if (request !== version) return
      apply(data)
      notify.success(start ? '已开启自动推进' : '已停止自动推进')
    } catch (e) {
      if (request !== version) return
      notify.error(e, '操作失败')
      saving.value = false
      void refresh()
    } finally {
      if (request === version) saving.value = false
    }
  }

  const { connected } = useResourceChanged((events) => {
    if (events.some(({ resource, payload, competitionId }) =>
      (!competitionId || String(competitionId) === cid()) &&
      (resource === '*' || resource === 'competitions' || payload?.reason === 'auto-advance' ||
        String(payload?.path).endsWith('/stock/round/auto')),
    )) return refresh(true)
  })
  watch(connected, (online) => { if (online) void refresh() })
  watch(cid, () => {
    version++
    plan.value = undefined
    warning.value = ''
    saving.value = dialog.value = reading = false
    void refresh()
  }, { immediate: true })

  // 浏览器仅显示倒计时。到期后若推送延迟，查询后台实际进度。
  watch(enabled, (active, _, cleanup) => {
    if (!active) return
    const timer = window.setInterval(() => {
      seconds.value = Math.ceil((due - Date.now()) / 1000)
      if (seconds.value <= 0 && !reading && Date.now() >= nextCheck && !document.hidden) {
        void refresh()
      }
    }, 1000)
    cleanup(() => window.clearInterval(timer))
  })
  onBeforeUnmount(() => { version++ })
  return { plan, dialog, interval, saving, warning, seconds, enabled, toggle, refresh }
}
