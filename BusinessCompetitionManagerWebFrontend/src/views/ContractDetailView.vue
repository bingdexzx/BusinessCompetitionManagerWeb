<script setup lang="ts">
import { computed, h, onMounted, ref, watch } from 'vue'
import ContractComparison from '@/components/ContractComparison.vue'
import PageHeader from '@/components/common/PageHeader.vue'
import { useRouter } from 'vue-router'
import { notify, dialogs } from '@/utils/feedback'
import {
  confirmContract,
  deleteContract,
  getCompanies,
  getContract,
  getTerminationPreview,
  type TerminationPreview,
  getContractEffects,
  getContractLedger,
  requestContractModify,
  retryContractExecution,
  returnContractToDraft,
  reviewBackfill,
  reviewContractModify,
  reviewTermination,
  withdrawContractRequest,
  rejectContract,
  submitContract,
  terminateContract,
  submitContractChanges,
  updateContractDraft,
} from '@/api'
import type { Company, ContractAction, Contract, ContractCheck, ContractEffect, ContractLedger, ContractParty, TimelineNode } from '@/api/types'
import { formatDateTime, toDisplay } from '@/utils/format'
import { opLabel } from '@/utils/fieldOps'
import { useAuthStore } from '@/stores/auth'
import { useNotifications, useResourceRefresh } from '@/composables/useNotifications'
import { listTableOf, refTableOf, useListOptions } from '@/composables/useListOptions'
import { useCatalog } from '@/composables/useCatalog'
import { contractCheckFailure, errorMessage, type ContractCheckFailure } from '@/utils/errors'
import { contractDisplayStatus, type TagType } from '@/utils/status'
const props = defineProps<{ cid: string; id: string }>()
// 字段键 / 合同类型 / 输入项 / 参与方角色 → 中文名（均来自比赛包插件定义）
const { fieldLabel, contractTypeLabel, contractTypes } = useCatalog(() => props.cid)
const router = useRouter()
const auth = useAuthStore()
const TIMELINE_META: Record<string, { label: string; type: TagType }> = {
  CONTRACT_EXEC_FAILED: { label: '执行失败', type: 'danger' },
  CONTRACT_RETRY_FAILED: { label: '重试失败', type: 'danger' },
  CONTRACT_RETURN_DRAFT: { label: '退回修改', type: 'warning' },
  CONTRACT_RETRY_EXECUTE: { label: '重试成功', type: 'success' },
  CONTRACT_SUBMIT: { label: '提交', type: 'primary' },
  CONTRACT_REJECT: { label: '拒签', type: 'danger' },
  CONTRACT_DRAFT_UPDATE: { label: '编辑', type: 'info' },
  CONTRACT_WITHDRAW: { label: '撤销', type: 'info' },
  CONTRACT_BACKFILL_REVIEW: { label: '补录审核', type: 'warning' },
  TERMINATED: { label: '已终止', type: 'danger' },
  CREATED: { label: '创建', type: 'info' },
  CONFIRM: { label: '参与方确认', type: 'primary' },
  NUMBERED: { label: '统一编号', type: 'warning' },
  EXECUTED: { label: '执行', type: 'success' },
  POSTED: { label: '落账', type: 'success' },
  TERM_APPLY: { label: '申请终止', type: 'warning' },
  TERM_REVIEW: { label: '终止审核', type: 'warning' },
  REQUEST_CANCELLED: { label: '申请取消', type: 'info' },
  MOD_APPLY: { label: '申请修改', type: 'warning' },
  MOD_REVIEW: { label: '修改审核', type: 'warning' },
  MOD_SUBMIT: { label: '提交修改内容', type: 'warning' },
  MOD_CONTENT_REVIEW: { label: '修改内容审核', type: 'warning' },
  MOD_OTHER_PARTY: { label: '其他方表态', type: 'warning' },
  FIELD: { label: '字段变更', type: 'info' },
  WAITING: { label: '等待确认', type: 'primary' },
}
function timelineMeta(type: string): { label: string; type: TagType } {
  return TIMELINE_META[type] ?? { label: type, type: 'info' }
}
const contract = ref<Contract | null>(null)
const schemaForContract = computed(() => {
  const current = contract.value
  if (!current) return undefined
  if (current.lockedSchema !== undefined) return current.lockedSchema
  return contractTypes.value.find(t => t.key === current.contractTypeKey &&
    (!current.pluginVersion || t.version === current.pluginVersion))
})
function inputLabel(_type: string | undefined, key: string) {
  return inputSchemaOf(key)?.label || key
}
function partyRoleLabel(_type: string | undefined, role?: string) {
  return schemaForContract.value?.partyRoles.find(p => p.role === role)?.label || role || ''
}
const effects = ref<ContractEffect[]>([])
/** 效果只展示当前生效链：已回滚轮次不进表格 */
const currentEffects = computed(() => effects.value.filter((e) => e.isCurrent))
const loading = ref(false)
const effectsLoading = ref(false)
const loaded = ref(false)
const loadError = ref('')
const initialLoading = computed(() => !loaded.value)
// 标签页：审计类标签仅对超级管理员可见（参赛代表只看合同内容）
type TabKey = 'basic' | 'timeline' | 'checks' | 'effects' | 'versions'
const activeTab = ref<TabKey>('basic')
let loadSequence = 0
async function load(): Promise<void> {
  const sequence = ++loadSequence
  loading.value = true
  loadError.value = ''
  try {
    const [contractData, companyRows] = await Promise.all([
      getContract(props.cid, Number(props.id)),
      getCompanies(props.cid).catch(() => [] as Company[]),
    ])
    if (sequence !== loadSequence) return
    contract.value = contractData
    companies.value = companyRows
  } catch (e) {
    if (sequence !== loadSequence) return
    loadError.value = errorMessage(e, '加载失败')
    notify.error(e, '加载失败')
  } finally {
    if (sequence === loadSequence) loading.value = false
    if (sequence === loadSequence) loaded.value = true
  }
}
let loadEffectsSequence = 0
async function loadEffects(): Promise<void> {
  const sequence = ++loadEffectsSequence
  // 效果审计只给超级管理员：非超级管理员不发起请求（后端同样会 403）
  if (!canViewAudit.value) {
    effects.value = []
    return
  }
  effectsLoading.value = true
  try {
    const result = await getContractEffects(props.cid, Number(props.id))
    if (sequence === loadEffectsSequence) effects.value = result
  } catch (e) {
    if (sequence !== loadEffectsSequence) return
    notify.error(e, '加载失败')
  } finally {
    if (sequence === loadEffectsSequence) effectsLoading.value = false
  }
}
// 账本链：当时值=审计，重演值=按当前内容重算
const ledger = ref<ContractLedger | null>(null)
let loadLedgerSequence = 0
async function loadLedger(): Promise<void> {
  const sequence = ++loadLedgerSequence
  // 账本链只给超级管理员：非超级管理员不发起请求（后端同样会 403）
  if (!canViewAudit.value) {
    ledger.value = null
    return
  }
  try {
    const result = await getContractLedger(props.cid, Number(props.id))
    if (sequence === loadLedgerSequence) ledger.value = result
  } catch {
    if (sequence !== loadLedgerSequence) return
    ledger.value = null // 账本链为增强展示，失败不阻塞页面
  }
}
// 检查记录：修改后按轮次回放，依据带重演值
const checks = computed<ContractCheck[]>(() => ledger.value?.checks ?? contract.value?.checks ?? [])
const inputEntries = computed<Array<[string, unknown]>>(() =>
  Object.entries(contract.value?.inputs ?? {}),
)
const modificationRows = computed(() => {
  const current = contract.value
  const pending = current?.pendingModification
  if (!current || !pending) return []
  const rows: { label: string; before: string; after: string }[] = []
  const proposed = pending.proposedInputs ?? current.inputs
  for (const key of new Set([...Object.keys(current.inputs), ...Object.keys(proposed)])) {
    const oldValue = current.inputs[key]
    const newValue = proposed[key]
    if (JSON.stringify(oldValue) === JSON.stringify(newValue)) continue
    const display = (value: unknown) => value === undefined ? '未设置' : inputDisplay(key, value)
    const sameLabel = display(oldValue) === display(newValue)
    const describe = (value: unknown) => sameLabel ? JSON.stringify(value) ?? '未设置' : display(value)
    rows.push({ label: inputLabel(current.contractTypeKey, key), before: describe(oldValue), after: describe(newValue) })
  }
  const parties = (items: ContractParty[]) => new Map(items.map(p => [p.role, p.companyId]))
  const before = parties(current.parties)
  const after = parties(pending.proposedParties ?? current.parties)
  const name = (id?: number | null) => id == null ? '未设置' : (companyNameById.value.get(id) || '公司') + ' #' + id
  for (const role of new Set([...before.keys(), ...after.keys()])) {
    if (before.get(role) !== after.get(role)) {
      rows.push({ label: partyRoleLabel(current.contractTypeKey, role), before: name(before.get(role)), after: name(after.get(role)) })
    }
  }
  const order = (items: ContractParty[]) => items.map(p => partyRoleLabel(current.contractTypeKey, p.role)).join(' → ')
  if (pending.proposedParties && order(current.parties) !== order(pending.proposedParties)) {
    rows.push({ label: '签署顺序', before: order(current.parties), after: order(pending.proposedParties) })
  }
  return rows
})
const pendingParties = computed(
  () => contract.value?.pendingModification?.proposedParties ?? [],
)
const pendingPartiesChanged = computed(() => {
  if (!pendingParties.value.length) return false
  const keyOf = (rows: Array<{ role: string; companyId?: number | null }>) =>
    rows
      .map((row) => `${row.role}:${row.companyId ?? ''}`)
      .sort()
      .join('|')
  return keyOf(pendingParties.value) !== keyOf(contract.value?.parties ?? [])
})
/** 效果对象：始终显示发起/归属的公司名（区域字段效果的公司为发起该效果的公司） */
function effectTargetName(row: ContractEffect): string {
  const party = (contract.value?.parties ?? []).find((p) => p.companyId === row.companyId)
  return party?.companyName || (row.companyId ? `#${row.companyId}` : '—')
}
const companies = ref<Company[]>([])
const companyNameById = computed(() => {
  const map = new Map<number, string>()
  for (const c of companies.value) map.set(c.id, c.name)
  for (const p of contract.value?.parties ?? []) {
    if (p.companyId != null && !map.has(p.companyId)) {
      map.set(p.companyId, p.companyName || `#${p.companyId}`)
    }
  }
  return map
})
function inputSchemaOf(key: string) {
  return (
    schemaForContract.value?.inputSchema ?? []
  ).find((s) => s.key === key)
}
/** LIST 类型输入（多选 + 数量）在详情页用表格展示 */
function isListKey(key: string): boolean {
  return String(inputSchemaOf(key)?.type ?? '').toUpperCase().startsWith('LIST')
}
function listRows(key: string, value: unknown): Array<Record<string, unknown>> {
  if (!Array.isArray(value)) return []
  return value.map((row) => (
    row && typeof row === 'object'
      ? (row as Record<string, unknown>)
      : { name: String(row) }
  ))
}
function listItemLabel(key: string): string {
  return inputSchemaOf(key)?.itemLabel || '条目'
}
/** 输入项展示：REF 对象显示名称，LIST 行显示名称与数量 */
function formatInputValue(value: unknown): string {
  if (Array.isArray(value)) {
    return value
      .map((row) => {
        if (row && typeof row === 'object') {
          const record = row as Record<string, unknown>
          const name = String(record.name ?? record.id ?? '')
          const quantity = record.quantity
          return quantity === undefined || quantity === null
            ? name
            : `${name} × ${quantity}`
        }
        return String(row)
      })
      .filter(Boolean)
      .join('；')
  }
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>
    if (typeof record.name === 'string') return record.name
    return JSON.stringify(value)
  }
  return toDisplay(value)
}
function inputDisplay(key: string, value: unknown): string {
  const type = String(inputSchemaOf(key)?.type ?? '').toUpperCase()
  if (type.startsWith('LIST')) return formatInputValue(value)
  if (type.startsWith('REF') && value && typeof value === 'object') {
    const record = value as Record<string, unknown>
    if (typeof record.name === 'string') return record.name
    if (record.id !== undefined && record.id !== null) return String(record.id)
  }
  return toDisplay(value)
}
// 本合同被他人确认/修改后刷新；1s 内多条信号合并为一次
let refreshTimer: ReturnType<typeof setTimeout> | null = null
useNotifications((message) => {
  if (message.competitionId != null && String(message.competitionId) !== String(props.cid)) return
  const payload = message.payload || {}
  if (payload.contractId !== Number(props.id)) return
  if (refreshTimer) return
  refreshTimer = setTimeout(() => {
    refreshTimer = null
    void load()
    void loadEffects()
    void loadLedger()
  }, 1000)
})
// 合同/公司/财年/股票/消费需求写操作后 400ms 去抖重拉；账本链依赖其他合同与字段变化，也需同步刷新
useResourceRefresh(
  ['contracts', 'companies', 'fiscal-years', 'stock', 'consumer-demands'],
  async () => {
    await Promise.all([load(), loadEffects(), loadLedger()])
    if (loadError.value) throw new Error(loadError.value)
  },
)
const sortedParties = computed<ContractParty[]>(() =>
  [...(contract.value?.parties ?? [])].sort((a, b) => a.confirmOrder - b.confirmOrder),
)
const signingParties = computed(() => contract.value?.status === 'MOD_SIGNING' && pendingParties.value.length
  ? pendingParties.value : sortedParties.value)
const confirmedPartyCount = computed(
  () => signingParties.value.filter((party) => party.confirmAt).length,
)
const confirmedPercent = computed(() => {
  const total = signingParties.value.length
  return total ? Math.round((confirmedPartyCount.value / total) * 100) : 0
})
const pendingParty = computed<ContractParty | null>(() => {
  const c = contract.value
  if (c?.status === 'MOD_SIGNING') {
    const p = pendingParties.value[c.pendingPartyIndex]
    return p ? { ...p, companyName: companyNameById.value.get(p.companyId ?? -1) || `公司 #${p.companyId}` } : null
  }
  if (!c || c.status !== 'PENDING_PARTY') return null
  return sortedParties.value[c.pendingPartyIndex] ?? null
})
// 主流程进度：草稿 → 参与方确认 → 待执行 → 已执行 → 已落账（修改环/失败/取消用提示说明）
type TrackStep = { key: string; label: string; state: 'done' | 'active' | 'todo' }
const TRACK_LABELS = ['草稿', '参与方确认', '待执行', '已执行', '已落账']
const TRACK_INDEX: Record<string, number> = {
  BACKFILL_REVIEW: 0,
  DRAFT: 0,
  PENDING_PARTY: 1,
  PENDING_EXEC: 2,
  EXECUTED: 3,
  POSTED: 4,
  MOD_APPLYING: 4,
  MOD_EDITING: 4,
  MOD_REVIEWING: 4,
  MOD_SIGNING: 4,
  TERM_REVIEW: 4,
  EXEC_FAILED: 3,
  CANCELLED: 4,
}
const statusTrack = computed<TrackStep[]>(() => {
  const status = contract.value?.status ?? ''
  // 已取消：主流程全部置灰，用 trackNote 说明，避免误读成已落账
  if (status === 'CANCELLED') {
    return TRACK_LABELS.map((label) => ({ key: label, label, state: 'todo' as const }))
  }
  const index = TRACK_INDEX[status] ?? 0
  return TRACK_LABELS.map((label, i) => ({
    key: label,
    label,
    state: i < index ? 'done' : i === index ? 'active' : 'todo',
  }))
})
const closedOrdinary = computed(() => contract.value?.fiscalYearClosed && !contract.value.isBackfill)
const trackNote = computed(() => {
  const c = contract.value
  if (!c) return ''
  if (closedOrdinary.value && c.status !== 'CANCELLED') {
    return c.postedAt || c.status === 'POSTED'
      ? '所属财年已关闭，已落账合同保留历史记录，不能直接修改或回滚。'
      : '所属财年已关闭，请在当前财年重新创建合同或申请补录。'
  }
  if (c.status === 'MOD_APPLYING') return '修改申请中：等待超级管理员审核'
  if (c.status === 'MOD_EDITING') return '修改中：申请方填写最终修改内容，提交后等待超级管理员审核'
  if (c.status === 'MOD_REVIEWING') return '修改内容通过审核后，新版全部参与方需重新签署。'
  if (c.status === 'MOD_SIGNING') return `等待${pendingParty.value?.companyName}签署新版，签齐前原合同继续生效。`
  if (c.status === 'TERM_REVIEW') return `终止申请待审核，原合同继续生效。申请理由：${c.pendingModification?.reason}`
  if (c.status === 'BACKFILL_REVIEW') return '补录合同：等待超级管理员审核后进入确认链'
  if (c.status === 'EXEC_FAILED') return '签署和编号已保留，本次未落账。可排除原因后重试，或退回草稿修改后重新签署。'
  if (c.status === 'CANCELLED') return '合同已取消'
  if (c.status === 'PENDING_PARTY' && pendingParty.value) {
    return `等待「${
      pendingParty.value.companyName ||
      partyRoleLabel(c.contractTypeKey, pendingParty.value.role)
    }」确认`
  }
  return ''
})
interface DisplayNode {
  type: string
  at: string
  title: string
  actor: string
  detail: string
  waiting: boolean
}
const timelineNodes = computed<DisplayNode[]>(() => {
  const nodes: DisplayNode[] = (contract.value?.timeline ?? []).map((n: TimelineNode) => ({
    type: n.type,
    at: n.at,
    title: n.title,
    actor: n.actor,
    detail: n.detail ?? '',
    waiting: false,
  }))
  const waiting = pendingParty.value
  if (waiting) {
    nodes.push({
      type: 'WAITING',
      at: '',
      title: `等待 ${waiting.companyName || partyRoleLabel(contract.value?.contractTypeKey, waiting.role)} 确认`,
      actor: '—',
      detail: `按确认顺序第 ${waiting.confirmOrder + 1} 位参与方尚未确认`,
      waiting: true,
    })
  }
  return nodes
})
// 权限仅前端预判，最终以后端校验为准
const canReview = computed(() => auth.isSuperuser)
const membership = computed(() =>
  auth.memberships.find((m) => String(m.id) === props.cid && m.identity === 'ADMIN'),
)
const canViewAudit = computed(() => canReview.value || !!membership.value)
function can(action: ContractAction) {
  return contract.value?.availableActions?.includes(action) ?? false
}
const actionLoading = ref(false)
async function runAction(action: () => Promise<unknown>, success: string, refreshOnError = false): Promise<void> {
  actionLoading.value = true
  try {
    await action()
    notify.success(success)
    await load()
    await loadEffects()
    await loadLedger()
  } catch (e) {
    const check = contractCheckFailure(e)
    if (check) {
      showCheckFailure(check)
    } else {
      notify.error(e, '操作失败')
    }
    if (refreshOnError) await load()
  } finally {
    actionLoading.value = false
  }
}
/** 检查未通过：弹完整问题清单（单行 toast 装不下多条原因） */
function showCheckFailure(failure: ContractCheckFailure): void {
  void dialogs.alert(
    h('div', null, [
      h('p', { style: 'margin:0 0 8px;font-weight:600;' },
        `${failure.checkpointLabel}未通过，共 ${failure.problems.length} 项问题：`),
      h(
        'ol',
        { style: 'margin:0 0 10px;padding-left:20px;max-height:40vh;overflow:auto;' },
        failure.problems.map((p) => h('li', { style: 'margin:4px 0;line-height:1.5;' }, p)),
      ),
      h('p', { style: 'margin:0;color:var(--el-text-color-secondary);font-size: var(--font-xs);' },
        '修复上述问题后可重新操作。'),
    ]),
    '合同检查未通过',
    { confirmButtonText: '我知道了', type: 'warning', customStyle: { maxWidth: '560px' } },
  ).catch(() => undefined)
}
async function doReject(): Promise<void> {
  const signing = contract.value?.status === 'MOD_SIGNING'
  const version = contract.value?.actionVersion
  if (!version) return
  const result = await dialogs.dangerPrompt('请填写拒绝原因（可留空）', '拒绝确认', {
    confirmButtonText: signing ? '拒签新版，保留原合同' : '拒绝并退回草稿',
    cancelButtonText: '取消',
    inputType: 'textarea',
    inputPlaceholder: '例如：价格与约定不一致',
  }).catch(() => null)
  if (!result) return
  await runAction(
    () => rejectContract(props.cid, Number(props.id), version, String(result.value ?? '')),
    signing ? '已拒签新版，原合同继续生效' : '已退回草稿，修改后可重新提交', true,
  )
}
/** 弹窗模式：提交修改 / 编辑草稿（草稿编辑走 PATCH 草稿接口） */
const changesMode = ref<'changes' | 'draft'>('changes')
function openDraftEdit(): void {
  openChangesDialog('draft')
}
function doSubmit(): void {
  void runAction(() => submitContract(props.cid, Number(props.id), contract.value?.actionVersion ?? ''), '合同已提交', true)
}
async function doConfirm(): Promise<void> {
  const version = contract.value?.actionVersion
  const party = pendingParty.value
  if (!version || !party || actionLoading.value) return
  const label = partyRoleLabel(contract.value?.contractTypeKey, party.role)
  const ok = await dialogs.confirm(
    `确定代表${party.companyName || ''}（${label}）签署？末方确认后将自动执行合同。`,
    '确认签署', { confirmButtonText: '签署', cancelButtonText: '取消' },
  ).catch(() => false)
  if (!ok) return
  await runAction(() => confirmContract(props.cid, Number(props.id), version), '已确认签署', true)
}
async function returnToDraft(): Promise<void> {
  const version = contract.value?.actionVersion
  if (!version || actionLoading.value) return
  const ok = await dialogs.confirm(
    '退回后保留合同编号和历史签署记录，原签署失效。修改并提交后，所有参与方须重新签署。确定退回草稿？',
    '退回修改',
    { type: 'warning', confirmButtonText: '退回修改', cancelButtonText: '取消' },
  ).catch(() => false)
  if (!ok) return
  await runAction(
    () => returnContractToDraft(props.cid, Number(props.id), version),
    '已退回草稿，请编辑后重新提交', true,
  )
}
function retryExecution(): void {
  void runAction(() => retryContractExecution(props.cid, Number(props.id), contract.value?.actionVersion ?? ''), '重试成功，合同已落账', true)
}
async function removeContract(): Promise<void> {
  const version = contract.value?.actionVersion
  if (!version) return
  const tip = '删除后将从列表中移除这份未落账合同，确定继续？'
  try {
    await dialogs.danger(tip, '删除合同', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return
  }
  actionLoading.value = true
  try {
    await deleteContract(props.cid, Number(props.id), version)
    notify.success('合同已删除')
    void router.push(`/competitions/${props.cid}/contracts`)
  } catch (e) {
    notify.error(e, '删除失败')
  } finally {
    actionLoading.value = false
  }
}
const showModifyDialog = ref(false)
const modifyReason = ref('')
const modifyVersion = ref('')
function openModifyDialog(): void {
  modifyVersion.value = contract.value?.actionVersion ?? ''
  modifyReason.value = ''
  showModifyDialog.value = true
}
function submitModifyRequest(): void {
  if (!modifyReason.value.trim()) {
    notify.warning('请填写修改原因')
    return
  }
  showModifyDialog.value = false
  void runAction(
    () => requestContractModify(props.cid, Number(props.id), modifyReason.value.trim(), modifyVersion.value),
    '修改申请已提交，等待超级管理员审核',
  )
}
type ReviewMode = 'modify' | 'modifyContent' | 'backfill' | 'termination'
const showReviewDialog = ref(false)
const reviewVersion = ref('')
const reviewMode = ref<ReviewMode>('modify')
const reviewAction = ref<'approve' | 'reject'>('approve')
const reviewNote = ref('')
const REVIEW_TITLES: Record<ReviewMode, string> = {
  modify: '修改申请审核',
  modifyContent: '修改内容审核',
  backfill: '补录审核',
  termination: '终止申请审核',
}
function impactProps(preview: TerminationPreview) {
  return {
    rollback: true,
    partial: preview.partial,
    rows: preview.changes.map(row => ({
      label: [row.kind, row.name, row.fiscalYear == null ? '' : 'FY' + row.fiscalYear, fieldLabel(row.field)].filter(Boolean).join(' · '),
      before: toDisplay(row.before),
      after: toDisplay(row.after),
    })),
  }
}
async function previewImpact() {
  const version = contract.value?.actionVersion
  try {
    const preview = await getTerminationPreview(props.cid, Number(props.id))
    if (preview.actionVersion === version && contract.value?.actionVersion === version) return preview
    notify.warning('合同已更新，请重新核对')
  } catch (error) {
    notify.error(error, '无法试算回滚影响')
  }
  await load()
  return null
}
const reviewImpact = ref<TerminationPreview | null>(null)
const negativeConfirmed = ref(false)
const negativeWarning = '撤销将产生或扩大负余额，请核对下方变动和后续合同。'
async function openReview(mode: ReviewMode, action: 'approve' | 'reject') {
  negativeConfirmed.value = false
  reviewImpact.value = null
  if (mode === 'termination' && action === 'approve') {
    reviewImpact.value = await previewImpact()
    if (!reviewImpact.value) return
  }
  reviewVersion.value = contract.value?.actionVersion ?? ''
  reviewMode.value = mode
  reviewAction.value = action
  reviewNote.value = ''
  showReviewDialog.value = true
}
function submitReview(): void {
  if (reviewImpact.value?.negativeImpact && !negativeConfirmed.value) {
    notify.warning('请先确认负余额风险')
    return
  }
  const version = reviewVersion.value
  if (!version || version !== contract.value?.actionVersion) {
    showReviewDialog.value = false
    notify.warning('审批内容已变更，请重新核对')
    return
  }
  const cid = props.cid
  const id = Number(props.id)
  const action = reviewAction.value
  const note = reviewNote.value.trim() || undefined
  showReviewDialog.value = false
  const label =
    reviewMode.value === 'modifyContent'
      ? action === 'approve'
        ? '修改内容已通过'
        : '修改内容已驳回'
      : action === 'approve'
        ? '已通过'
        : '已驳回'
  const apiCall =
    reviewMode.value === 'backfill'
      ? () => reviewBackfill(cid, id, version, action, note)
      : reviewMode.value === 'termination'
        ? () => reviewTermination(cid, id, version, action, note, reviewImpact.value?.impactVersion, negativeConfirmed.value)
        : () => reviewContractModify(cid, id, version, action, note)
  void runAction(apiCall, label, true)
}
interface EditField {
  key: string
  label?: string
  kind: 'number' | 'boolean' | 'json' | 'text' | 'list' | 'ref'
  /** 原始输入类型（LIST:parts / REF:companies 之类，用来选选项表） */
  type?: string
  /** 选填输入项：留空允许 */
  optional?: boolean
  itemLabel?: string
}
interface ListRow {
  id?: number
  name?: string
  quantity?: number
}
function setListRowNumber(row: ListRow, value: unknown): void {
  row.quantity = typeof value === 'number' ? value : undefined
}
function isValidSelectionId(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value > 0
}
const showChangesDialog = ref(false)
const editParties = ref<Array<{ role: string; companyId: number }>>([])
const editFields = ref<EditField[]>([])
const editNumbers = ref<Record<string, number | undefined>>({})
const editBools = ref<Record<string, boolean>>({})
const editJsons = ref<Record<string, string>>({})
const editTexts = ref<Record<string, string>>({})
const editRefs = ref<Record<string, number | undefined>>({})
const editRefNames = ref<Record<string, string>>({})
const editLists = ref<Record<string, ListRow[]>>({})
// 多选/单选条目选项按引用表取（内置数据源或动态类型）
const { optionsFor, nameFor, ensure: ensureListOptions } = useListOptions(Number(props.cid))
const listTable = listTableOf

function addEditListRow(key: string): void {
  const rows = editLists.value[key] ?? []
  rows.push({})
  editLists.value = { ...editLists.value, [key]: rows }
}
function removeEditListRow(key: string, index: number): void {
  const rows = editLists.value[key] ?? []
  rows.splice(index, 1)
  editLists.value = { ...editLists.value, [key]: rows }
}
function setNumber(key: string, v: unknown): void {
  editNumbers.value[key] = typeof v === 'number' && !Number.isNaN(v) ? v : undefined
}
/** 输入项类型 → 编辑控件种类 */
function kindOfInputType(type: string): EditField['kind'] {
  const t = String(type || '').toUpperCase()
  if (t.includes('NUMBER') || t === 'INT' || t === 'INTEGER' || t === 'FLOAT') return 'number'
  if (t.includes('BOOL')) return 'boolean'
  if (t.startsWith('LIST')) return 'list'
  if (t.startsWith('REF')) return 'ref'
  if (t.includes('JSON') || t.includes('OBJECT') || t.includes('ARRAY')) return 'json'
  return 'text'
}
const editName = ref('')
const editVersion = ref('')
const optionalRoles = computed(() => new Set(
  schemaForContract.value?.partyRoles.filter(p => p.optional).map(p => p.role) ?? [],
))
function openChangesDialog(mode: 'changes' | 'draft' = 'changes'): void {
  if (!schemaForContract.value) {
    notify.error('无法加载合同原版本的字段定义，请核对比赛包')
    return
  }
  changesMode.value = mode
  const pending = contract.value?.pendingModification
  editVersion.value = contract.value?.actionVersion ?? ''
  editParties.value = (pending?.proposedParties ?? contract.value?.parties ?? [])
    .map((p) => ({ role: p.role, companyId: Number(p.companyId) }))
  editName.value = contract.value?.name ?? ''
  for (const role of optionalRoles.value) {
    if (!editParties.value.some(p => p.role === role)) editParties.value.push({ role, companyId: 0 })
  }
  const inputs =
    mode === 'changes' && pending?.status === 'EDITING' && pending.proposedInputs
      ? pending.proposedInputs
      : (contract.value?.inputs ?? {})
  const schema =
    schemaForContract.value?.inputSchema ?? []
  const fields: EditField[] = []
  const nums: Record<string, number | undefined> = {}
  const bools: Record<string, boolean> = {}
  const jsons: Record<string, string> = {}
  const texts: Record<string, string> = {}
  const refs: Record<string, number | undefined> = {}
  const refNames: Record<string, string> = {}
  const lists: Record<string, ListRow[]> = {}
  // 先按合同类型的定义铺满所有输入项（历史合同缺项也能在这里补齐）
  const seen = new Set<string>()
  for (const s of schema) {
    seen.add(s.key)
    const kind = kindOfInputType(s.type)
    const value = inputs[s.key]
    if (kind === 'number') {
      fields.push({ key: s.key, label: s.label, kind, type: s.type })
      nums[s.key] = (typeof value === 'number' || (typeof value === 'string' && value.trim())) &&
        Number.isFinite(Number(value)) ? Number(value) : undefined
    } else if (kind === 'boolean') {
      fields.push({ key: s.key, label: s.label, kind })
      bools[s.key] = value === true
    } else if (kind === 'list') {
      fields.push({
        key: s.key,
        label: s.label,
        kind,
        type: s.type,
        optional: s.optional,
        itemLabel: s.itemLabel,
      })
      const rows = Array.isArray(value) ? value : []
      lists[s.key] = rows.map((row: Record<string, unknown>) => {
        const id = Number(row?.id)
        const quantity = Number(row?.quantity)
        return {
          id: Number.isInteger(id) && id > 0 ? id : undefined,
          name: typeof row?.name === 'string' ? row.name : '',
          quantity: Number.isFinite(quantity) ? quantity : undefined,
        }
      })
      if (!(lists[s.key] ?? []).length && !s.optional) {
        lists[s.key] = [{}]
      }
    } else if (kind === 'ref') {
      fields.push({
        key: s.key,
        label: s.label,
        kind,
        type: s.type,
        optional: s.optional,
      })
      if (value && typeof value === 'object') {
        const record = value as Record<string, unknown>
        const id = Number(record.id)
        refs[s.key] = Number.isInteger(id) && id > 0 ? id : undefined
        refNames[s.key] = typeof record.name === 'string' ? record.name : ''
      }
    } else if (kind === 'json') {
      fields.push({ key: s.key, label: s.label, kind })
      jsons[s.key] = value === null || value === undefined ? '' : JSON.stringify(value, null, 2)
    } else {
      fields.push({ key: s.key, label: s.label, kind, type: s.type })
      texts[s.key] = value === null || value === undefined ? '' : String(value)
    }
  }
  for (const [key, value] of Object.entries(inputs)) {
    if (seen.has(key)) continue
    const label = inputLabel(contract.value?.contractTypeKey, key)
    if (typeof value === 'number') {
      fields.push({ key, label, kind: 'number' })
      nums[key] = value
    } else if (typeof value === 'boolean') {
      fields.push({ key, label, kind: 'boolean' })
      bools[key] = value
    } else if (value !== null && typeof value === 'object') {
      fields.push({ key, label, kind: 'json' })
      jsons[key] = JSON.stringify(value, null, 2)
    } else {
      fields.push({ key, label, kind: 'text' })
      texts[key] = value === null || value === undefined ? '' : String(value)
    }
  }
  editFields.value = fields
  editNumbers.value = nums
  editBools.value = bools
  editJsons.value = jsons
  editTexts.value = texts
  editRefs.value = refs
  editRefNames.value = refNames
  editLists.value = lists
  for (const f of fields) {
    if (f.kind === 'list' && f.type) void ensureListOptions(listTable(f.type))
    else if (f.kind === 'ref' && f.type) {
      const refTable = refTableOf(f.type)
      if (refTable) void ensureListOptions(refTable)
    }
  }
  showChangesDialog.value = true
}
function submitChanges(): void {
  // 合同输入项一律必填，缺一项都不让提交
  const inputs: Record<string, unknown> = {}
  for (const f of editFields.value) {
    const label = f.label ?? f.key
    if (f.kind === 'number') {
      const value = editNumbers.value[f.key]
      if (value === undefined || value === null) {
        notify.warning(`请输入「${label}」`)
        return
      }
      inputs[f.key] = value
    } else if (f.kind === 'boolean') {
      inputs[f.key] = editBools.value[f.key] === true
    } else if (f.kind === 'ref') {
      const id = editRefs.value[f.key]
      if (!isValidSelectionId(id)) {
        if (f.optional) continue
        notify.warning(`请选择「${label}」`)
        return
      }
      inputs[f.key] = {
        id,
        name: nameFor(f.type, id, editRefNames.value[f.key] || ''),
      }
    } else if (f.kind === 'list') {
      const rows = editLists.value[f.key] ?? []
      if (!rows.length) {
        if (f.optional) continue
        notify.warning(`请添加「${label}」`)
        return
      }
      for (const row of rows) {
        if (!isValidSelectionId(row.id)) {
          notify.warning(`「${label}」有未选择${f.itemLabel || '明细'}的行`)
          return
        }
        if (row.quantity == null || !Number.isFinite(row.quantity) || row.quantity <= 0) {
          notify.warning(`「${label}」的数量必须大于 0`)
          return
        }
      }
      inputs[f.key] = rows.map((row) => {
        return {
          id: row.id,
          name: nameFor(f.type, row.id, row.name || ''),
          quantity: row.quantity,
        }
      })
      continue
    } else if (f.kind === 'json') {
      const raw = (editJsons.value[f.key] ?? '').trim()
      if (!raw) {
        notify.warning(`请输入「${label}」`)
        return
      }
      try {
        inputs[f.key] = JSON.parse(raw)
      } catch {
        notify.warning(`字段「${label}」不是合法 JSON`)
        return
      }
    } else {
      const value = (editTexts.value[f.key] ?? '').trim()
      if (!value) {
        notify.warning(`请输入「${label}」`)
        return
      }
      inputs[f.key] = value
    }
  }
  if (editVersion.value !== contract.value?.actionVersion) {
    notify.warning('合同已更新，请重新打开并核对后提交')
    return
  }
  const actionVersion = editVersion.value
  const parties = editParties.value.filter(p => p.companyId)
  if (!parties.length || editParties.value.some(p => !p.companyId && !optionalRoles.value.has(p.role))) {
    notify.warning('请选择必填参与方')
    return
  }
  if (changesMode.value === 'draft') {
    void runAction(
      async () => {
        await updateContractDraft(props.cid, Number(props.id), { inputs, actionVersion, name: editName.value, parties })
        showChangesDialog.value = false
      },
      contract.value.isBackfill ? '已保存，请查看补录审批状态' : '草稿已保存，可重新提交', true,
    )
    return
  }
  void runAction(
    async () => {
      await submitContractChanges(props.cid, Number(props.id), { inputs, parties, actionVersion })
      showChangesDialog.value = false
    },
    '修改内容已提交，等待超级管理员审核',
  )
}
onMounted(() => {
  void load()
  void loadEffects()
  void loadLedger()
})
watch(
  () => [props.cid, props.id] as const,
  () => {
    contract.value = null
    effects.value = []
    ledger.value = null
    showChangesDialog.value = showModifyDialog.value = showReviewDialog.value = false
    activeTab.value = 'basic'
    void load()
    void loadEffects()
    void loadLedger()
  },
)
function goBack(): void {
  void router.push(`/competitions/${props.cid}/contracts`)
}
function onMoreCommand(command: unknown): void {
  if (command === 'terminate') {
    void terminate()
    return
  }
  if (command === 'delete') void removeContract()
}
async function withdraw(): Promise<void> {
  const version = contract.value?.actionVersion
  if (!version) return
  const ok = await dialogs.danger('撤销后解除冻结，原合同继续生效。', '撤销申请').catch(() => false)
  if (ok) await runAction(() => withdrawContractRequest(props.cid, Number(props.id), version), '已撤销申请', true)
}
const needsApproval = computed(() => can('requestTermination'))
async function terminate(): Promise<void> {
  const version = contract.value?.actionVersion
  if (!version) return
  const apply = needsApproval.value
  const title = apply ? '申请终止' : '终止合同'
  const modifying = contract.value?.status.startsWith('MOD_')
  const posted = contract.value?.status === 'POSTED' || modifying
  const preview = posted ? await previewImpact() : null
  if (posted && !preview) return
  const result = await dialogs.dangerPrompt(
    h('div', [
      preview?.negativeImpact ? h('strong', { style: { color: 'var(--el-color-danger)' } }, negativeWarning) : null,
      preview ? h(ContractComparison, impactProps(preview)) : null,
      modifying ? '终止将同时取消修改申请并回滚原合同。请填写终止原因。' :
      apply ? '请填写原因。审批通过前原合同继续生效，相关资源冻结。' : '终止后保留历史记录。请填写终止原因。',
    ]),
    title,
    {
      customStyle: { maxWidth: '680px', width: '92vw' },
      confirmButtonText: title,
      inputValidator: (value) => (!!value?.trim() && value.length <= 200) || '请填写 1 至 200 字的原因',
      cancelButtonText: '取消',
      inputType: 'textarea',
      inputPlaceholder: '例如：比赛规则调整，该合同不再执行',
    },
  ).catch(() => null)
  if (!result || version !== contract.value?.actionVersion) return
  const confirmNegative = !apply && !!preview?.negativeImpact
  if (confirmNegative) {
    const accepted = await dialogs.danger(
      '确认允许出现负余额并终止合同？后续合同仍然生效。', '确认负余额风险',
      { type: 'warning', confirmButtonText: '允许负余额并终止', cancelButtonText: '取消' },
    ).catch(() => false)
    if (!accepted || version !== contract.value?.actionVersion) return
  }
  await runAction(
    () => terminateContract(props.cid, Number(props.id), version, result.value.trim(), preview?.impactVersion, confirmNegative),
    apply ? '已提交终止申请' : '合同已终止', true,
  )
}
</script>
<template>
  <div v-loading="loading && !initialLoading" class="contract-detail-page page">
    <div v-if="initialLoading" class="detail-skeleton" aria-busy="true">
      <div class="skeleton skeleton-head" />
      <div class="skeleton skeleton-block" />
      <div class="skeleton skeleton-block skeleton-block--tall" />
    </div>
    <template v-else>
      <el-alert
        v-if="contract?.status === 'EXEC_FAILED' && canViewAudit"
        type="error" :closable="false" show-icon
        :title="'执行失败 · ' + (contract.executionFailure?.detail || '请查看检查记录')"
      >
        {{ contract.executionFailure?.at ? formatDateTime(contract.executionFailure.at) : '' }}
        签署和编号已保留，尚未落账。{{ can('retry') ? '排除原因后可重试，无需重新签署。' : '' }}
      </el-alert>
      <!-- 头部：身份 + 状态 + 操作，一处收齐 -->
      <section class="panel head-panel anim-fade-in-up">
        <div class="head-main">
          <el-button class="back-btn" text @click="goBack">返回列表</el-button>
          <div class="head-title">
            <PageHeader :title="contract?.name || `合同 #${props.id}`" class="head-page-header">
              <template #meta>
                <el-tag :type="contractDisplayStatus(contract).type" effect="dark">
                  {{ contractDisplayStatus(contract).label }}
                </el-tag>
                <el-tag v-if="contract?.isBackfill" type="primary" effect="plain">补录</el-tag>
                <el-tag v-if="contract?.overdue" type="danger" effect="plain">等待处理超时</el-tag>
                <el-tag v-if="(contract?.roundNo ?? 0) > 0" type="info" effect="plain">
                  第 {{ contract?.roundNo }} 轮
                </el-tag>
              </template>
            </PageHeader>
          </div>
          <div class="head-meta">
            <span class="meta-item">
              <em>类型</em>{{ contractTypeLabel(contract?.contractTypeKey) || '—' }}
            </span>
            <span class="meta-item">
              <em>编号</em>
              <b v-if="contract?.unifiedNumber" class="value-num">{{ contract.unifiedNumber }}</b>
              <span v-else class="meta-muted">未编号</span>
            </span>
            <span class="meta-item"><em>财年</em>{{ contract?.fiscalYear ?? '—' }}</span>
            <span class="meta-item">
              <em>创建时间</em>{{ formatDateTime(contract?.createdAt) }}
            </span>
          </div>
        </div>
        <div v-if="canViewAudit" class="page-actions" role="group" aria-label="合同操作">
          <template v-if="closedOrdinary && contract?.status !== 'CANCELLED'">
            <el-tag type="info">财年已关闭</el-tag>
          </template>
          <template v-else-if="contract?.status === 'DRAFT'">
            <el-button v-if="can('editDraft')" :loading="actionLoading" @click="openDraftEdit">编辑草稿</el-button>
            <el-button v-if="can('submit')" type="primary" :loading="actionLoading" @click="doSubmit">提交</el-button>
          </template>
          <template v-else-if="contract?.status === 'TERM_REVIEW'">
            <template v-if="can('reviewTermination')">
              <el-button type="danger" @click="openReview('termination', 'approve')">批准终止</el-button>
              <el-button @click="openReview('termination', 'reject')">驳回终止</el-button>
            </template>
            <span v-else>等待超级管理员审核终止申请</span>
          </template>
          <template v-else-if="contract?.status === 'PENDING_PARTY' || contract?.status === 'MOD_SIGNING'">
            <el-button
              type="primary"
              :loading="actionLoading"
              v-if="can('confirm')"
              @click="doConfirm"
            >
              {{ contract.status === 'MOD_SIGNING' ? '签署新版' : '确认' }}
            </el-button>
            <el-button v-if="can('reject')" :loading="actionLoading" @click="doReject">拒绝确认</el-button>
            <span class="action-hint">
              <template v-if="can('confirm')">末方签署后自动落账</template>
              <template v-else>
                当前不是待确认方「{{
                  pendingParty?.companyName ||
                  partyRoleLabel(contract?.contractTypeKey, pendingParty?.role)
                }}」
              </template>
            </span>
          </template>
          <template v-else-if="contract?.status === 'EXEC_FAILED'">
            <el-button v-if="can('retry')" type="primary" :loading="actionLoading" @click="retryExecution">
              重试执行
            </el-button>
            <el-button v-if="can('returnToDraft')" :loading="actionLoading" @click="returnToDraft">
              退回修改
            </el-button>
          </template>
          <template v-else-if="contract?.status === 'POSTED'">
            <el-button v-if="can('requestModify')" type="warning" :loading="actionLoading" @click="openModifyDialog">
              申请修改
            </el-button>
            <span v-if="can('requestModify')" class="action-hint">需超级管理员审核</span>
          </template>
          <template v-else-if="contract?.status === 'MOD_APPLYING'">
            <template v-if="can('reviewModify')">
              <el-button type="primary" :loading="actionLoading" @click="openReview('modify', 'approve')">
                通过
              </el-button>
              <el-button type="danger" :loading="actionLoading" @click="openReview('modify', 'reject')">
                驳回
              </el-button>
            </template>
            <span v-else class="action-hint">待超级管理员审核</span>
          </template>
          <template v-else-if="contract?.status === 'MOD_EDITING'">
            <el-button v-if="can('submitChanges')" type="primary" :loading="actionLoading" @click="openChangesDialog('changes')">
              提交修改
            </el-button>
            <span v-if="can('submitChanges')" class="action-hint">审核通过后需新版全部参与方重新签署</span>
          </template>
          <template v-else-if="contract?.status === 'MOD_REVIEWING'">
            <template v-if="can('reviewContent')">
              <el-button
                type="primary"
                :loading="actionLoading"
                @click="openReview('modifyContent', 'approve')"
              >
                通过修改
              </el-button>
              <el-button
                type="danger"
                :loading="actionLoading"
                @click="openReview('modifyContent', 'reject')"
              >
                驳回修改
              </el-button>
            </template>
            <span v-else class="action-hint">修改内容已提交，等待超级管理员审核</span>
          </template>
          <template v-else-if="contract?.status === 'BACKFILL_REVIEW'">
            <template v-if="can('reviewBackfill')">
              <el-button type="primary" :loading="actionLoading" @click="openReview('backfill', 'approve')">
                补录通过
              </el-button>
              <el-button type="danger" :loading="actionLoading" @click="openReview('backfill', 'reject')">
                补录驳回
              </el-button>
            </template>
            <span v-else class="action-hint">待超级管理员审核</span>
          </template>
          <span v-else class="action-hint">暂无可用操作</span>
          <el-button
            v-if="can('withdraw')"
            :loading="actionLoading"
            @click="withdraw"
          >撤销申请</el-button>
          <el-dropdown
            v-if="can('terminate') || can('requestTermination') || can('delete')"
            trigger="click"
            class="more-dropdown"
            @command="onMoreCommand"
          >
            <el-button plain>更多</el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item v-if="can('terminate') || needsApproval" command="terminate">
                  {{ needsApproval ? '申请终止' : '终止合同' }}
                </el-dropdown-item>
                <el-dropdown-item
                  v-if="can('delete')"
                  command="delete"
                >
                  删除未落账合同
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </section>
      <!-- 状态进度轨：一眼看清合同走到哪一步 -->
      <section class="panel track-panel anim-fade-in-up">
        <ol class="status-track">
          <li
            v-for="step in statusTrack"
            :key="step.key"
            class="track-step"
            :class="`is-${step.state}`"
          >
            <span class="track-dot" />
            <span class="track-label">{{ step.label }}</span>
            <span
              v-if="step.key === '参与方确认' && sortedParties.length"
              class="track-count value-num"
            >{{ confirmedPartyCount }}/{{ signingParties.length }}</span>
          </li>
        </ol>
        <p v-if="trackNote" class="track-note">{{ trackNote }}</p>
      </section>
      <div v-if="loadError" class="notice notice--danger detail-error">
        <span>{{ loadError }}</span>
        <el-button link type="primary" @click="load">重试</el-button>
      </div>
      <!-- 主体：左侧内容标签页 + 右侧事实侧栏 -->
      <div class="detail-body">
        <section class="panel main-panel anim-fade-in-up">
          <el-tabs v-model="activeTab" class="detail-tabs">
            <el-tab-pane name="basic" label="合同内容">
              <div class="block-head">
                <h3 class="block-title">参与方确认</h3>
                <span class="block-note">
                  {{ contract?.status === 'MOD_SIGNING' ? '新版已签' : '已确认' }} {{ confirmedPartyCount }}/{{ signingParties.length }}
                </span>
              </div>
              <div v-if="sortedParties.length" class="party-list">
                <div
                  v-for="(p, i) in sortedParties"
                  :key="p.role"
                  class="party-row"
                  :class="{
                    'party-row--pending': pendingParty && p.role === pendingParty.role,
                  }"
                >
                  <span class="party-order value-num">{{ i + 1 }}</span>
                  <div class="party-main">
                    <div class="party-name">
                      {{ p.companyName || '—' }}
                      <el-tag size="small" effect="plain">
                        {{ partyRoleLabel(contract?.contractTypeKey, p.role) }}
                      </el-tag>
                    </div>
                    <div class="party-sub">
                      <template v-if="p.confirmAt">
                        已确认 · {{ p.confirmedBy || '—' }} · {{ formatDateTime(p.confirmAt) }}
                      </template>
                      <template v-else-if="pendingParty && p.role === pendingParty.role">
                        等待该参与方确认
                      </template>
                      <template v-else>未到确认顺序</template>
                    </div>
                  </div>
                  <el-tag
                    :type="p.confirmAt
                      ? 'success'
                      : pendingParty && p.role === pendingParty.role
                        ? 'warning'
                        : 'info'"
                    size="small"
                    effect="plain"
                  >
                    {{ p.confirmAt
                      ? '已确认'
                      : pendingParty && p.role === pendingParty.role
                        ? '等待中'
                        : '未确认' }}
                  </el-tag>
                </div>
              </div>
              <el-empty v-else :image-size="72" description="暂无参与方" />
              <div
                v-if="contract?.status === 'MOD_REVIEWING' || contract?.status === 'MOD_SIGNING'"
                class="pending-mod-block"
              >
                <div class="block-head">
                  <h3 class="block-title">{{ contract.status === 'MOD_SIGNING' ? '待签署的新版内容' : '待审核的修改内容' }}</h3>
                  <span class="block-note">签齐后才会替换当前版本并重新落账</span>
                </div>
                <ContractComparison :rows="modificationRows" />
                <div v-if="pendingPartiesChanged || contract.status === 'MOD_SIGNING'" class="pending-parties">
                  <span class="input-key">拟修改参与方：</span>
                  <span
                    v-for="party in pendingParties"
                    :key="party.role"
                    class="pending-party"
                  >
                    {{ partyRoleLabel(contract?.contractTypeKey, party.role) }}：
                    {{ companyNameById.get(party.companyId ?? -1) || `公司 #${party.companyId}` }}
                    <template v-if="contract.status === 'MOD_SIGNING'">
                      {{ party.confirmedBy ? '已签署 · ' + party.confirmedBy : '待签署' }}
                    </template>
                  </span>
                </div>
              </div>
              <h3 class="block-title block-title--spaced">输入项</h3>
              <div v-if="inputEntries.length" class="input-grid">
                <div
                  v-for="[key, value] in inputEntries"
                  :key="key"
                  class="input-item"
                  :class="{ 'input-item--list': isListKey(key) }"
                >
                  <span class="input-key">{{ inputLabel(contract?.contractTypeKey, key) }}</span>
                  <div v-if="isListKey(key)" class="input-list">
                    <el-table
                      :data="listRows(key, value)"
                      size="small"
                      border
                      class="input-list-table"
                     stripe>
                      <el-table-column
                        prop="name"
                        :label="listItemLabel(key)"
                        min-width="120"
                      />
                      <el-table-column
                        prop="quantity"
                        label="数量"
                        width="120"
                        align="right"
                      />
                      <template #empty>
                        <el-empty :image-size="72" description="清单为空" />
                      </template>
                    </el-table>
                  </div>
                  <span v-else class="input-value value-num">{{ inputDisplay(key, value) }}</span>
                </div>
              </div>
              <el-empty v-else :image-size="72" description="暂无输入项" />
            </el-tab-pane>
            <el-tab-pane v-if="canReview && contract?.versions?.length" name="versions" label="生效版本">
              <el-collapse>
                <el-collapse-item
                  v-for="v in contract.versions" :key="v.roundNo"
                  :title="`第 ${v.roundNo + 1} 版 · ${formatDateTime(v.postedAt)} · 插件 ${v.pluginVersion || '默认'}`"
                >
                  <p v-for="p in v.parties" :key="p.role">
                    {{ partyRoleLabel(contract.contractTypeKey, p.role) }} ·
                    {{ companyNameById.get(p.companyId ?? -1) || '#' + p.companyId }} ·
                    {{ p.confirmedBy || '未记录签署人' }} {{ formatDateTime(p.confirmAt) }}
                  </p>
                  <div class="input-grid">
                    <div v-for="(value, key) in v.inputs" :key="key" class="input-item">
                      <span class="input-key">{{ inputLabel(contract.contractTypeKey, String(key)) }}</span>
                      <span class="input-value">{{ inputDisplay(String(key), value) }}</span>
                    </div>
                  </div>
                </el-collapse-item>
              </el-collapse>
            </el-tab-pane>
            <el-tab-pane v-if="canViewAudit" name="timeline" label="确认时间线">
              <p v-if="contract?.timelineTruncated">仅展示最近的时间线记录。</p>
              <el-timeline v-if="timelineNodes.length > 0" class="confirm-timeline">
                <el-timeline-item
                  v-for="(node, idx) in timelineNodes"
                  :key="idx"
                  :type="timelineMeta(node.type).type"
                  :hollow="node.waiting"
                  :timestamp="node.at ? formatDateTime(node.at) : '进行中'"
                  placement="top"
                  :class="{ 'timeline-item--waiting': node.waiting }"
                >
                  <div class="node-card" :class="{ 'node-card--waiting': node.waiting }">
                    <div class="node-title">
                      <el-tag size="small" :type="timelineMeta(node.type).type">
                        {{ timelineMeta(node.type).label }}
                      </el-tag>
                      <b>{{ node.title }}</b>
                    </div>
                    <div class="node-meta">
                      <span>操作人：{{ node.actor }}</span>
                      <span v-if="node.at">时间：{{ formatDateTime(node.at) }}</span>
                    </div>
                    <div
                      v-if="node.detail"
                      class="node-detail"
                      :class="{ 'node-detail--confirm': node.type === 'CONFIRM' }"
                    >
                      <template v-if="node.type === 'CONFIRM'">
                        <div class="confirm-line">
                          {{ node.actor }} 于 {{ formatDateTime(node.at) }} 确认
                        </div>
                        <div class="device-line">设备信息：{{ node.detail }}</div>
                      </template>
                      <template v-else>{{ node.detail }}</template>
                    </div>
                  </div>
                </el-timeline-item>
              </el-timeline>
              <el-empty v-else description="暂无时间线记录"  :image-size="72" />
            </el-tab-pane>
            <el-tab-pane v-if="canViewAudit" name="checks" label="检查记录">
              <p v-if="contract?.checksTruncated">仅展示最近的检查记录。</p>
              <el-table :data="checks" border stripe size="small" class="detail-table">
                <template #empty>
                  <el-empty description="暂无检查记录"  :image-size="72" />
                </template>
                <el-table-column label="轮次" width="130" align="center">
                  <template #default="{ row }">
                    <el-tag v-if="row.roundStatus === 'ACTIVE'" type="success" size="small">
                      第 {{ row.roundNo }} 轮·生效
                    </el-tag>
                    <el-tag v-else type="info" size="small">第 {{ row.roundNo }} 轮·历史</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="检查点" width="150">
                  <template #default="{ row }">{{ row.checkpointLabel }}</template>
                </el-table-column>
                <el-table-column label="结果" width="90" align="center">
                  <template #default="{ row }">
                    <el-tag v-if="row.passed" type="success" size="small">通过</el-tag>
                    <el-tag v-else type="danger" size="small">未通过</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="问题清单" min-width="200">
                  <template #default="{ row }">
                    <span v-if="!row.problems || row.problems.length === 0" class="num-empty">无问题</span>
                    <div v-else class="check-problems">
                      <div v-for="(p, i) in row.problems" :key="i" class="check-problem">· {{ p }}</div>
                    </div>
                  </template>
                </el-table-column>
                <el-table-column label="检查依据" min-width="240">
                  <template #default="{ row }">
                    <div v-if="row.basis && Object.keys(row.basis).length" class="basis-list">
                      <div v-for="(fields, role) in row.basis" :key="role" class="basis-row">
                        <span class="basis-role">
                          {{ partyRoleLabel(contract?.contractTypeKey, String(role)) }}：
                        </span>
                        <template v-for="(val, field) in fields" :key="field">
                          <span class="basis-item">
                            {{ fieldLabel(String(field)) }}
                            <b class="basis-replay">{{ toDisplay(row.replayBasis?.[role]?.[field] ?? val) }}</b>
                            <span
                              v-if="toDisplay(row.replayBasis?.[role]?.[field] ?? val) !== toDisplay(val)"
                              class="basis-audit"
                            >（当时 {{ toDisplay(val) }}）</span>
                          </span>
                        </template>
                      </div>
                    </div>
                    <span v-else class="num-empty">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="检查人 / 时间" width="200">
                  <template #default="{ row }">
                    {{ row.checkedBy }} · {{ formatDateTime(row.checkedAt) }}
                  </template>
                </el-table-column>
              </el-table>
            </el-tab-pane>
            <el-tab-pane v-if="canViewAudit" name="effects" label="效果与账本">
              <div class="block-head">
                <h3 class="block-title">效果审计</h3>
                <span class="block-note">
                  {{ currentEffects.length }} 条 · 仅当前生效轮次（第 {{ contract?.roundNo ?? 0 }} 轮）
                </span>
              </div>
              <el-table
                v-loading="effectsLoading"
                :data="currentEffects"
                border
                stripe
                size="small"
                class="detail-table"
              >
                <template #empty>
                  <el-empty description="暂无落账效果"  :image-size="72" />
                </template>
                <el-table-column label="对象" min-width="140">
                  <template #default="{ row }">
                    <el-tag
                      v-if="row.target === 'REGION'"
                      size="small"
                      type="info"
                      class="effect-target-tag"
                    >
                      区域
                    </el-tag>
                    {{ effectTargetName(row) }}
                  </template>
                </el-table-column>
                <el-table-column label="字段" min-width="120">
                  <template #default="{ row }">{{ fieldLabel(row.fieldKey) }}</template>
                </el-table-column>
                <el-table-column prop="op" label="操作" width="80" align="center">
                  <template #default="{ row }">
                    <el-tag size="small" effect="plain">{{ opLabel(row.op) }}</el-tag>
                  </template>
                </el-table-column>
                <el-table-column label="值" width="100">
                  <template #default="{ row }">{{ toDisplay(row.value) }}</template>
                </el-table-column>
                <el-table-column label="当前链" min-width="190">
                  <template #default="{ row }">
                    <template v-if="row.isCurrent && row.replayBefore !== undefined">
                      <span
                        class="effect-replay"
                        :class="{ 'replay-drift': toDisplay(row.replayBefore) !== toDisplay(row.before) }"
                      >
                        {{ toDisplay(row.replayBefore) }} → {{ toDisplay(row.replayAfter) }}
                      </span>
                      <div
                        v-if="toDisplay(row.replayBefore) !== toDisplay(row.before)"
                        class="replay-tip"
                      >
                        上游已修改
                      </div>
                    </template>
                    <span v-else class="num-empty">—</span>
                  </template>
                </el-table-column>
                <el-table-column label="时间" width="160">
                  <template #default="{ row }">{{ formatDateTime(row.createdAt) }}</template>
                </el-table-column>
              </el-table>
              <template v-if="ledger?.chains?.length">
                <div class="block-head block-head--spaced">
                  <h3 class="block-title">资金账本链</h3>
                  <span class="block-note">当前值 = 字段真实值；括号内为只算合同效果的重演值</span>
                </div>
                <el-collapse class="ledger-collapse">
                  <el-collapse-item
                    v-for="chain in ledger.chains"
                    :key="`${chain.companyId}-${chain.fieldKey}`"
                    :name="`${chain.companyId}-${chain.fieldKey}`"
                  >
                    <template #title>
                      <span class="ledger-title">{{ fieldLabel(chain.fieldKey) }}</span>
                      <span class="ledger-title-sub">
                        {{ companyNameById.get(chain.companyId) || `公司 #${chain.companyId}` }}
                      </span>
                      <span class="ledger-range value-num">
                        {{ toDisplay(chain.initialValue) }}
                        <span class="effect-arrow">⇒</span>
                        {{ toDisplay(chain.currentValue) }}
                        <span
                          v-if="
                            chain.replayValue !== undefined &&
                            toDisplay(chain.replayValue) !== toDisplay(chain.currentValue)
                          "
                          class="ledger-drift"
                        >
                          （合同链重演 {{ toDisplay(chain.replayValue) }}）
                        </span>
                      </span>
                    </template>
                    <el-alert
                      v-if="chain.nonContractChanges && chain.nonContractChanges.length"
                      type="info"
                      :closable="false"
                      show-icon
                      class="ledger-note"
                    >
                      <template #title>
                        有 {{ chain.nonContractChanges.length }} 笔非合同变更（手工修改 / 财年定时器 /
                        公式重算 / 补录同步），最近一笔：
                        {{ chain.nonContractChanges[0]?.sourceLabel }}
                        {{ toDisplay(chain.nonContractChanges[0]?.before) }} →
                        {{ toDisplay(chain.nonContractChanges[0]?.after) }}
                        （{{ chain.nonContractChanges[0]?.operator }}）
                      </template>
                    </el-alert>
                    <el-table :data="chain.nodes" border size="small" class="detail-table" stripe>
                      <el-table-column label="合同" min-width="170">
                        <template #default="{ row }">
                          <span class="ledger-contract">{{ row.unifiedNumber || row.contractName }}</span>
                        </template>
                      </el-table-column>
                      <el-table-column label="效果" width="110">
                        <template #default="{ row }">{{ opLabel(row.op) }} {{ toDisplay(row.value) }}</template>
                      </el-table-column>
                      <el-table-column label="当前账目" min-width="160">
                        <template #default="{ row }">
                          <span class="effect-replay">
                            {{ toDisplay(row.replayBefore) }} → {{ toDisplay(row.replayAfter) }}
                          </span>
                        </template>
                      </el-table-column>
                    </el-table>
                  </el-collapse-item>
                </el-collapse>
              </template>
            </el-tab-pane>
          </el-tabs>
        </section>
        <aside class="panel aside-panel anim-fade-in-up">
          <h3 class="block-title">合同信息</h3>
          <dl class="fact-list">
            <div class="fact">
              <dt>状态</dt>
              <dd>
                <el-tag :type="contractDisplayStatus(contract).type" size="small">
                  {{ contractDisplayStatus(contract).label }}
                </el-tag>
              </dd>
            </div>
            <div v-if="contract?.cancelledAt" class="fact">
              <dt>终止</dt>
              <dd>
                {{ formatDateTime(contract.cancelledAt) }}
                <span class="meta-muted">（{{ contract.cancelledBy || '—' }}）</span>
                <div v-if="contract.cancelReason" class="meta-muted">
                  原因：{{ contract.cancelReason }}
                </div>
              </dd>
            </div>
            <div class="fact">
              <dt>落账轮次</dt>
              <dd class="value-num">第 {{ contract?.roundNo ?? 0 }} 轮</dd>
            </div>
            <div class="fact">
              <dt>参与方确认</dt>
              <dd>
                <span class="value-num">{{ confirmedPartyCount }}/{{ signingParties.length }}</span>
                <el-progress
                  :percentage="confirmedPercent"
                  :show-text="false"
                  :stroke-width="4"
                  class="fact-progress"
                />
              </dd>
            </div>
            <div v-if="canViewAudit" class="fact">
              <dt>落账效果</dt>
              <dd class="value-num">{{ effects.length }} 条</dd>
            </div>
            <div v-if="contract?.postedAt" class="fact">
              <dt>落账时间</dt>
              <dd>{{ formatDateTime(contract?.postedAt) }}</dd>
            </div>
          </dl>
        </aside>
      </div>
    </template>
    <el-dialog v-model="showModifyDialog" title="申请修改" width="var(--dialog-md)" append-to-body>
      <el-form>
        <el-form-item label="修改原因" required>
          <el-input
            v-model="modifyReason"
            type="textarea"
            :rows="4"
            placeholder="请说明申请修改的原因"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showModifyDialog = false">取消</el-button>
        <el-button type="primary" :loading="actionLoading" @click="submitModifyRequest">
          提交申请
        </el-button>
      </template>
    </el-dialog>
    <el-dialog
      v-model="showReviewDialog"
      :title="`${REVIEW_TITLES[reviewMode]}（${reviewAction === 'approve' ? '通过' : '驳回'}）`"
      width="var(--dialog-md)"
      append-to-body
    >
      <el-alert v-if="reviewImpact?.negativeImpact" type="warning" :closable="false" :title="negativeWarning" />
      <el-checkbox v-if="reviewImpact?.negativeImpact" v-model="negativeConfirmed">
        已核对后续合同，允许负余额
      </el-checkbox>
      <ContractComparison v-if="reviewImpact" v-bind="impactProps(reviewImpact)" />
      <ContractComparison v-if="reviewMode === 'modifyContent'" :rows="modificationRows" />
      <p v-if="reviewMode === 'modifyContent'" class="review-tip">
        审核通过后需由新版全部参与方重新签署，签齐前原合同继续生效。
      </p>
      <p v-if="reviewMode === 'termination'" class="review-tip">
        申请理由：{{ contract?.pendingModification?.reason }}。批准后将回滚当前合同效果并保留历史。
      </p>
      <el-form>
        <el-form-item label="审核意见">
          <el-input
            v-model="reviewNote"
            type="textarea"
            :rows="4"
            placeholder="可填写审核意见（可留空）"
          />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showReviewDialog = false">取消</el-button>
        <el-button
          :type="reviewAction === 'approve' ? 'success' : 'danger'"
          :loading="actionLoading"
          @click="submitReview"
        >
          {{ reviewAction === 'approve' ? '通过' : '驳回' }}
        </el-button>
      </template>
    </el-dialog>
    <el-dialog
      v-model="showChangesDialog"
      :title="changesMode === 'draft' ? '编辑草稿' : '提交修改'"
      width="var(--dialog-lg)"
      append-to-body
    >
      <el-form>
        <el-form-item v-if="changesMode === 'draft'" label="合同名称">
          <el-input v-model="editName" maxlength="200" />
        </el-form-item>
          <el-form-item v-for="p in editParties" :key="p.role" :label="partyRoleLabel(contract?.contractTypeKey, p.role)">
            <el-select v-model="p.companyId" filterable :clearable="optionalRoles.has(p.role)">
              <el-option v-if="optionalRoles.has(p.role)" label="不参与" :value="0" />
              <el-option v-for="company in companies" :key="company.id" :label="company.name" :value="company.id" />
            </el-select>
          </el-form-item>
        <el-form-item
          v-for="f in editFields"
          :key="f.key"
          :label="f.optional ? `${f.label ?? f.key}（选填）` : (f.label ?? f.key)"
          :required="!f.optional"
        >
          <el-input-number
            v-if="f.kind === 'number'"
            :model-value="editNumbers[f.key]"
            :controls="false"
            style="width: 100%"
            @update:model-value="(v: unknown) => setNumber(f.key, v)"
          />
          <el-switch v-else-if="f.kind === 'boolean'" v-model="editBools[f.key]" />
          <el-select
            v-else-if="f.kind === 'ref'"
            v-model="editRefs[f.key]"
            filterable
            clearable
            :placeholder="`选择${f.label || f.key}`"
            style="width: 100%"
          >
            <el-option
              v-for="option in optionsFor(f.type)"
              :key="option.id"
              :label="option.label || option.name"
              :value="option.id"
            />
          </el-select>
          <div v-else-if="f.kind === 'list'" class="list-editor">
            <div
              v-for="(row, index) in editLists[f.key] ?? []"
              :key="index"
              class="list-row"
            >
              <el-select
                v-model="row.id"
                filterable
                clearable
                :placeholder="`选择${f.itemLabel || '明细'}`"
                class="list-item-select"
              >
                <el-option
                  v-for="option in optionsFor(f.type)"
                  :key="option.id"
                  :label="option.label || option.name || `${f.itemLabel || '明细'} #${option.id}`"
                  :value="option.id"
                />
              </el-select>
              <el-input-number inputmode="decimal"
                :model-value="row.quantity"
                :min="0"
                :controls="false"
                placeholder="数量"
                class="list-qty"
                @update:model-value="(v: unknown) => setListRowNumber(row, v)"
              />
              <el-button link type="danger" @click="removeEditListRow(f.key, index)">
                删除
              </el-button>
            </div>
            <el-button size="small" @click="addEditListRow(f.key)">
              + 添加{{ f.itemLabel || '明细' }}
            </el-button>
          </div>
          <el-input
            v-else-if="f.kind === 'json'"
            v-model="editJsons[f.key]"
            type="textarea"
            :rows="4"
            placeholder="JSON 值"
          />
          <el-input v-else v-model="editTexts[f.key]" />
        </el-form-item>
        <el-empty
          v-if="editFields.length === 0 && changesMode === 'draft'"
          :image-size="72"
          description="该合同暂无可修改的数据字段"
        />
      </el-form>
      <template #footer>
        <el-button @click="showChangesDialog = false">取消</el-button>
        <el-button type="primary" :loading="actionLoading" @click="submitChanges">
          提交修改
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>
<style scoped lang="scss">
/* 清单类输入：整行铺满、标题在上（选择器带 .input-grid 提高优先级，避免被 .input-item 覆盖） */
.input-grid .input-item--list {
  grid-column: 1 / -1;
  display: block;
}
.input-grid .input-item--list .input-key {
  display: block;
  margin-bottom: 6px;
}
.input-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.input-list-table {
  width: 100%;
}
.input-list-total {
  color: var(--color-text-secondary);
  font-size: var(--font-xs);
  text-align: right;
}
.list-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}
.list-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.list-item-select {
  flex: 1;
}
.list-qty {
  width: 120px;
}
.ledger-drift {
  margin-left: 6px;
  color: var(--color-text-tertiary);
  font-weight: 500;
}
.ledger-note {
  margin: 4px 0 10px;
}
// ---------------- 头部 ----------------
.head-panel {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 20px;
  flex-wrap: wrap;
  padding: 16px 20px;
}
.head-main {
  flex: 1 1 420px;
  min-width: 0;
}
.back-btn {
  margin-bottom: 2px;
  margin-left: -8px;
}
.head-title {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.head-title .page-title {
  margin-bottom: 0;
}
.head-meta {
  display: flex;
  align-items: center;
  gap: 6px 0;
  flex-wrap: wrap;
  color: var(--color-text-primary);
  font-size: var(--font-sm);
}
.meta-item {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 0 14px;
  border-left: 1px solid var(--color-border);
}
.meta-item:first-child {
  padding-left: 0;
  border-left: 0;
}
.meta-item em {
  font-style: normal;
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
}
.meta-muted {
  color: var(--color-text-tertiary);
}
.page-actions .action-hint {
  color: var(--color-text-secondary);
  font-size: var(--font-sm);
  order: -1;
}
.more-dropdown {
  margin-left: 4px;
}
// ---------------- 状态进度轨 ----------------
.track-panel {
  padding: 12px 20px 14px;
}
.status-track {
  display: flex;
  align-items: flex-start;
  gap: 0;
  margin: 0;
  padding: 0;
  list-style: none;
}
.track-step {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  min-width: 0;
  padding-right: 10px;
}
.track-step::after {
  content: '';
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  left: 14px;
  right: -6px;
  height: 2px;
  background: var(--color-border);
  border-radius: 2px;
}
.track-step:last-child::after {
  display: none;
}
.track-dot {
  position: relative;
  z-index: 1;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid var(--color-border);
  background: var(--surface-raised);
  flex: none;
}
.track-label {
  position: relative;
  z-index: 1;
  font-size: var(--font-sm);
  color: var(--color-text-tertiary);
  background: var(--color-surface);
  padding-right: 6px;
  white-space: nowrap;
}
.track-count {
  position: relative;
  z-index: 1;
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
  background: var(--color-surface);
}
.track-step.is-done .track-dot {
  background: var(--color-primary);
  border-color: var(--color-primary);
}
.track-step.is-done::after {
  background: var(--color-primary);
}
.track-step.is-done .track-label {
  color: var(--color-text-secondary);
}
.track-step.is-active .track-dot {
  border-color: var(--color-primary);
  box-shadow: 0 0 0 4px rgba(var(--color-primary-rgb), 0.16);
}
.track-step.is-active .track-label,
.track-step.is-active .track-count {
  color: var(--color-text-primary);
  font-weight: 600;
}
.track-note {
  margin: 10px 0 0;
  color: var(--color-text-secondary);
  font-size: var(--font-sm);
}
// ---------------- 主体双栏 ----------------
.detail-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 318px;
  gap: 14px;
  align-items: start;
}
.main-panel {
  padding: 6px 20px 20px;
  min-width: 0;
}
.detail-tabs :deep(.el-tabs__header) {
  margin-bottom: 12px;
}
.detail-tabs :deep(.el-tabs__item) {
  height: 44px;
  font-size: var(--font-base);
}
.aside-panel {
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
// ---------------- 区块标题 ----------------
.block-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.block-title {
  margin: 0;
  font-size: var(--font-base);
  font-weight: 600;
  color: var(--color-text-primary);
}
.block-title--spaced,
.block-head--spaced {
  margin-top: 20px;
}
.block-note {
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
}
// ---------------- 参与方列表 ----------------
.party-list {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.party-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  background: var(--surface-raised);
}
.party-row + .party-row {
  border-top: 1px solid var(--color-border);
}
.party-row--pending {
  background: var(--color-warning-soft);
  box-shadow: inset 3px 0 0 var(--color-warning);
}
.party-order {
  width: 20px;
  text-align: center;
  color: var(--color-text-tertiary);
  font-size: var(--font-sm);
  font-weight: 600;
  flex: none;
}
.party-main {
  flex: 1;
  min-width: 0;
}
.party-name {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  color: var(--color-text-primary);
  flex-wrap: wrap;
}
.party-sub {
  margin-top: 2px;
  color: var(--color-text-secondary);
  font-size: var(--font-xs);
}
// ---------------- 输入项 ----------------
.input-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(230px, 1fr));
  gap: 8px 12px;
}
.input-item {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 12px;
  background: var(--surface-sunken);
  border-radius: var(--radius-sm);
}
.input-key {
  font-size: var(--font-sm);
  color: var(--color-text-secondary);
  word-break: break-all;
}
.input-value {
  font-size: var(--font-base);
  font-weight: 600;
  color: var(--color-text-primary);
  text-align: right;
  word-break: break-word;
}
.pending-mod-block {
  margin: 12px 0 4px;
  padding: 12px 14px;
  border: 1px solid var(--color-warning);
  border-radius: var(--radius-sm);
  background: var(--color-warning-soft);
}
.pending-mod-block .input-item {
  flex-wrap: wrap;
  row-gap: 2px;
}
.pending-old {
  flex-basis: 100%;
  font-size: var(--font-xs);
  color: var(--color-text-secondary);
  text-align: right;
}
.pending-parties {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 12px;
  margin-top: 10px;
  font-size: var(--font-sm);
}
.pending-party {
  color: var(--color-text-primary);
}
.review-tip {
  margin: 0 0 12px;
  font-size: var(--font-sm);
  color: var(--color-text-secondary);
  line-height: 1.6;
}
// ---------------- 侧栏事实列表 ----------------
.fact-list {
  display: flex;
  flex-direction: column;
  margin: 4px 0 0;
}
.fact {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  padding: 7px 0;
  border-bottom: 1px dashed var(--color-border);
}
.fact:last-child {
  border-bottom: 0;
}
.fact dt {
  color: var(--color-text-tertiary);
  font-size: var(--font-sm);
  flex: none;
}
.fact dd {
  margin: 0;
  color: var(--color-text-primary);
  font-size: var(--font-sm);
  text-align: right;
  word-break: break-all;
}
.fact-progress {
  margin-top: 6px;
}
// ---------------- 表格与审计 ----------------
.detail-table {
  width: 100%;
}
.effect-target-tag {
  margin-right: 4px;
}
.effect-arrow {
  color: var(--color-text-tertiary);
}
.check-problems {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.check-problem {
  color: var(--color-danger);
  font-size: var(--font-sm);
}
.basis-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: var(--font-sm);
}
.basis-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.basis-role {
  color: var(--color-text-tertiary);
}
.basis-item {
  color: var(--color-text-secondary);
}
.basis-replay {
  color: var(--color-primary);
  font-weight: 600;
}
.basis-audit {
  color: var(--color-text-tertiary);
  text-decoration: line-through;
}
.effect-replay {
  color: var(--color-accent);
  font-weight: 600;
}
.replay-drift {
  color: var(--color-warning);
}
.replay-tip {
  color: var(--color-warning);
  font-size: var(--font-xs);
  margin-top: 2px;
}
// ---------------- 账本链折叠 ----------------
.ledger-collapse {
  border-top: 1px solid var(--color-border);
}
.ledger-collapse :deep(.el-collapse-item__header) {
  height: auto;
  min-height: 44px;
  padding: 6px 0;
  line-height: 1.5;
}
.ledger-title {
  font-weight: 600;
  color: var(--color-text-primary);
}
.ledger-title-sub {
  margin-left: 8px;
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
}
.ledger-range {
  margin-left: auto;
  margin-right: 12px;
  color: var(--color-text-secondary);
  font-size: var(--font-sm);
}
.ledger-contract {
  font-weight: 500;
}
// ---------------- 时间线 ----------------
.confirm-timeline {
  padding-left: 4px;
}
.node-card {
  background: var(--surface-raised);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  padding: 8px 12px;
}
.node-card--waiting {
  border-color: rgba(var(--color-warning-soft-rgb), 0.5);
  background: var(--color-warning-soft);
}
.node-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}
.node-meta {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  color: var(--color-text-secondary);
  font-size: var(--font-sm);
}
.node-detail {
  margin-top: 6px;
  padding-top: 6px;
  border-top: 1px dashed var(--color-border);
  color: var(--el-text-color-regular);
  font-size: var(--font-sm);
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}
.node-detail--confirm {
  background: var(--color-info-soft);
  border: none;
  border-radius: var(--radius-xs);
  padding: 8px 10px;
  margin-top: 8px;
}
.confirm-line {
  font-weight: 600;
  color: var(--color-text-primary);
}
.device-line {
  color: var(--color-text-secondary);
  font-size: var(--font-xs);
}
// ---------------- 骨架屏 / 错误 ----------------
.detail-skeleton {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.skeleton-head {
  height: 96px;
}
.skeleton-block {
  height: 168px;
}
.skeleton-block--tall {
  height: 280px;
}
.detail-error {
  align-items: center;
  justify-content: space-between;
}
// ---------------- 响应式 ----------------
@media (max-width: 1080px) {
  .detail-body {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 640px) {
  .head-panel {
    padding: 14px 16px;
  }
  .page-actions {
    width: 100%;
    justify-content: flex-start;
  }
  .meta-item {
    padding: 0 10px;
  }
  .status-track {
    flex-wrap: wrap;
    gap: 10px 0;
  }
  .track-step {
    flex: 1 1 45%;
  }
  .track-step::after {
    display: none;
  }
}
</style>
