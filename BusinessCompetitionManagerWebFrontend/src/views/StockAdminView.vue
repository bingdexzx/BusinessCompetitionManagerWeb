<script setup lang="ts">
// 股票管理页：股票与资金账户的新增/编辑/删除（仅超级管理员可写，其余整页提示）
import { computed, onMounted, reactive, ref, watch } from 'vue'
import PageHeader from '@/components/common/PageHeader.vue'
import MobileCards from '@/components/common/MobileCards.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'
import { ElMessage, ElMessageBox } from 'element-plus'
import type { FormInstance, FormRules } from 'element-plus'
import { Plus } from '@element-plus/icons-vue'
import * as api from '@/api'
import type { RegionMapOverview } from '@/api'
import type {
  Company,
  CompetitionMember,
  StockAccount,
  StockAdmin,
  StockPeFieldOption,
  StockPeFieldRef,
} from '@/api/types'
import { useAuthStore } from '@/stores/auth'
import { useResourceRefresh } from '@/composables/useNotifications'
import { useCatalog } from '@/composables/useCatalog'
import { errorMessage } from '@/utils/errors'
import { toDisplay } from '@/utils/format'

const props = defineProps<{ cid: string }>()

// 产业字段目录：PE 绑定字段 / 账户绑定字段显示中文名，不再让管理员填数字 ID
const catalog = useCatalog(() => props.cid)
const auth = useAuthStore()

/** 系统超级管理员或本比赛超级管理员：可新增/编辑/删除（其余整页提示） */
const canManage = computed(() => auth.isSuperuser)

// ---------- 名称解析（关联公司 / 用户） ----------
const companies = ref<Company[]>([])
const members = ref<CompetitionMember[]>([])

function companyName(id: number | null | undefined): string {
  if (id == null) return '—'
  return companies.value.find((c) => c.id === id)?.name ?? `#${id}`
}

function userName(id: number | null | undefined): string {
  if (id == null) return '—'
  const m = members.value.find((x) => x.userId === id)
  return (m && (m.displayName || m.username)) || `#${id}`
}

/** 下拉选项：列表 + 兜底（原值不在列表时补一项，避免只显示裸 id） */
function companyOptions(extra?: number | null): Array<{ id: number; name: string }> {
  const list = companies.value.map((c) => ({ id: c.id, name: c.name }))
  if (extra != null && !list.some((c) => c.id === extra)) list.push({ id: extra, name: `#${extra}` })
  return list
}

function fieldLabelById(id: number | null | undefined): string {
  if (id == null) return '—'
  const hit = catalog.fields.value.find((f) => f.id === id)
  return hit ? hit.name || hit.key : `#${id}`
}

function userOptions(extra?: number | null): Array<{ id: number; name: string }> {
  const list = members.value.map((m) => ({ id: m.userId, name: m.displayName || m.username }))
  if (extra != null && !list.some((u) => u.id === extra)) list.push({ id: extra, name: `#${extra}` })
  return list
}

async function loadRefs(): Promise<void> {
  const [c, m] = await Promise.all([
    api.getCompanies(props.cid).catch(() => [] as Company[]),
    api.getCompetitionMembers(props.cid).catch(() => [] as CompetitionMember[]),
  ])
  companies.value = c
  members.value = m
}

// ---------- 数值归一（Decimal 出站可能是字符串） ----------
function toNum(value: unknown): number | undefined {
  if (value === undefined || value === '') return undefined
  const n = Number(value)
  return Number.isFinite(n) ? n : undefined
}

function toStr(value: unknown): string {
  return value === undefined ? '' : String(value)
}

function num(value: number | string | null | undefined): number | undefined {
  if (value === null || value === undefined || value === '') return undefined
  const n = Number(value)
  return Number.isFinite(n) ? n : undefined
}

// ---------- 股票列表（薄字段 + 详情补齐展示字段） ----------
type StockRow = StockAdmin & { changePct?: number; updatedAt?: string }
const { isPhone } = useBreakpoint()

const stockMobileColumns = [
  { label: '代码', formatter: (row: StockRow) => toDisplay(row.code) },
  { label: '现价', formatter: (row: StockRow) => toDisplay(row.currentPrice) },
  { label: '发行价', formatter: (row: StockRow) => toDisplay(row.initPrice) },
  { label: '股本', formatter: (row: StockRow) => toDisplay(row.totalShares) },
  { label: '净利润', formatter: (row: StockRow) => toDisplay(row.initNetProfit) },
  { label: '轮次', formatter: (row: StockRow) => toDisplay(row.round) },
]

const accountMobileColumns = [
  { label: '账户名', formatter: (row: StockAccount) => toDisplay(row.name) },
  { label: '归属类型', formatter: (row: StockAccount) => ownerLabel(row.ownerType) },
  { label: '关联公司或用户', formatter: (row: StockAccount) => (row.ownerType === 'USER' ? userName(row.userId) : companyName(row.companyId)) },
  { label: '现金余额', formatter: (row: StockAccount) => toDisplay(row.cashBalance) },
  { label: '绑定字段', formatter: (row: StockAccount) => fieldLabelById(row.bindFieldId) },
]

const stockRows = ref<StockRow[]>([])
const stockLoading = ref(false)

async function loadStocks(): Promise<void> {
  stockLoading.value = true
  try {
    const res = await api.getStocks(props.cid, { page: 1, pageSize: 500 })
    stockRows.value = res.items as unknown as StockRow[]
    void backfillStockDetails()
  } catch (err) {
    stockRows.value = []
    ElMessage.error(errorMessage(err, '加载失败'))
  } finally {
    stockLoading.value = false
  }
}

/** 列表只带薄字段：并发补齐股本/净利润等（失败静默，编辑时仍拉详情） */
async function backfillStockDetails(): Promise<void> {
  const rows = stockRows.value.filter((r) => r.totalShares == null).slice(0, 100)
  for (let i = 0; i < rows.length; i += 8) {
    await Promise.all(
      rows.slice(i, i + 8).map(async (row) => {
        try {
          const detail = (await api.getStock(props.cid, row.code)) as unknown as StockRow
          Object.assign(row, detail)
        } catch {
          /* 展示字段缺失不阻塞 */
        }
      }),
    )
  }
}

// ---------- 资金账户列表 ----------
const accountRows = ref<StockAccount[]>([])
const accountLoading = ref(false)

async function loadAccounts(): Promise<void> {
  accountLoading.value = true
  try {
    const res = await api.getStockAccounts(props.cid)
    accountRows.value = res.items
  } catch (err) {
    accountRows.value = []
    ElMessage.error(errorMessage(err, '加载失败'))
  } finally {
    accountLoading.value = false
  }
}

function load(): void {
  void loadStocks()
  void loadAccounts()
  void loadRefs()
  void loadMetricOptions()
}

// 资源变更实时刷新：股票数据被其他端写入后自动重拉列表/账户/关联项
useResourceRefresh(['stock', 'companies', 'fiscal-years'], load)

// ---------- 股票新增 / 编辑弹窗 ----------
interface StockForm {
  code: string
  name: string
  totalShares?: number
  initNetProfit?: number
  initPrice?: number
  currentPrice?: number
  /** 行业 PE：多选「公司 × 产业字段」的 key（companyId:fieldId） */
  peRefs: string[]
  /** 当前碳排 / 幸福度：区域数据框 key（单选） */
  carbonRef: string
  happinessRef: string
  /** 区域碳排均值：区域数据框 key 数组（多选） */
  avgCarbonRefs: string[]
  [key: string]: string | number | string[] | undefined
}

interface StockFieldConfig {
  key: string
  label: string
  kind: 'text' | 'number'
  required?: boolean
  placeholder?: string
}

const STOCK_FIELDS: StockFieldConfig[] = [
  { key: 'code', label: '代码', kind: 'text', required: true },
  { key: 'name', label: '名称', kind: 'text', required: true },
  { key: 'totalShares', label: '股本', kind: 'number', required: true },
  { key: 'initNetProfit', label: '净利润', kind: 'number', required: true },
  { key: 'initPrice', label: '发行价', kind: 'number', required: true },
  { key: 'currentPrice', label: '现价', kind: 'number', placeholder: '留空 = 发行价' },
]

function emptyStockForm(): StockForm {
  return { code: '', name: '', peRefs: [], carbonRef: '', happinessRef: '', avgCarbonRefs: [] }
}

const showStockForm = ref(false)
const stockSaving = ref(false)
const editingCode = ref<string | null>(null)
const stockFormRef = ref<FormInstance>()
const stockForm = reactive<StockForm>(emptyStockForm())

// ---------- 指标绑定：行业 PE（公司×产业字段多选）/ 区域数据框（单选、多选） ----------
interface RegionCardOption {
  key: string
  label: string
  valid: boolean
}

interface PeSelectOption {
  key: string
  label: string
  value?: number
}

const peOptions = ref<StockPeFieldOption[]>([])
const regionCards = ref<RegionCardOption[]>([])
const metricOptionsLoading = ref(false)
/** 编辑时的当前 PE（未选字段时每轮随机 0-20，这里仅用于提示） */
const currentPe = ref<number | undefined>()

function peKey(companyId: number, fieldId: number): string {
  return `${companyId}:${fieldId}`
}

function parsePeKey(key: string): StockPeFieldRef | null {
  const [companyRaw, fieldRaw] = key.split(':')
  const companyId = Number(companyRaw)
  const fieldId = Number(fieldRaw)
  return Number.isInteger(companyId) && Number.isInteger(fieldId)
    ? { companyId, fieldId }
    : null
}

function cardKey(region: string, cardId: string | number): string {
  return JSON.stringify([region, String(cardId)])
}

function parseCardKey(key: string): { region: string; cardId: string } | null {
  try {
    const value = JSON.parse(key) as unknown
    if (Array.isArray(value) && value.length === 2 && typeof value[0] === 'string') {
      return { region: value[0], cardId: String(value[1]) }
    }
  } catch {
    /* 非法 key 视为未绑定 */
  }
  return null
}

function parseCardRef(raw: string | null | undefined): string {
  if (!raw) return ''
  try {
    const value = JSON.parse(raw) as { region?: unknown; cardId?: unknown }
    if (typeof value.region === 'string' && value.cardId != null) {
      return cardKey(value.region, String(value.cardId))
    }
  } catch {
    /* 旧数据非法 JSON 视为未绑定 */
  }
  return ''
}

function parseCardRefs(raw: string | null | undefined): string[] {
  if (!raw) return []
  try {
    const value = JSON.parse(raw) as unknown
    if (!Array.isArray(value)) return []
    return value
      .map((item) => {
        const obj = item as { region?: unknown; cardId?: unknown }
        return typeof obj?.region === 'string' && obj.cardId != null
          ? cardKey(obj.region, String(obj.cardId))
          : ''
      })
      .filter((key) => key !== '')
  } catch {
    /* 旧数据非法 JSON 视为未绑定 */
    return []
  }
}

function toCardRef(key: string): string | null {
  const parsed = parseCardKey(key)
  return parsed ? JSON.stringify({ region: parsed.region, cardId: parsed.cardId }) : null
}

function toCardRefs(keys: string[]): string | null {
  const refs = keys
    .map((key) => parseCardKey(key))
    .filter((value): value is { region: string; cardId: string } => value != null)
  return refs.length ? JSON.stringify(refs) : null
}

function formatMetricValue(value: unknown): string {
  if (value === null || value === undefined || value === '') return ''
  const n = Number(value)
  return Number.isFinite(n) ? String(Math.round(n * 100) / 100) : String(value)
}

const peSelectOptions = computed<PeSelectOption[]>(() => {
  const list: PeSelectOption[] = peOptions.value.map((opt) => ({
    key: peKey(opt.companyId, opt.fieldId),
    label: `${opt.companyName} · ${opt.fieldName}（${formatMetricValue(opt.value)}）`,
    value: opt.value,
  }))
  const known = new Set(list.map((opt) => opt.key))
  for (const key of stockForm.peRefs) {
    if (!known.has(key)) list.push({ key, label: `已失效绑定 #${key}` })
  }
  return list
})

/** 选中字段值的平均（预览；保存后后端按同一口径重算） */
const peAverage = computed<number | null>(() => {
  const values = stockForm.peRefs
    .map((key) => peSelectOptions.value.find((opt) => opt.key === key)?.value)
    .filter((value): value is number => typeof value === 'number')
  if (!values.length) return null
  return Math.round((values.reduce((a, b) => a + b, 0) / values.length) * 100) / 100
})

const cardOptions = computed<RegionCardOption[]>(() => {
  const list = [...regionCards.value]
  const known = new Set(list.map((opt) => opt.key))
  for (const key of [stockForm.carbonRef, stockForm.happinessRef, ...stockForm.avgCarbonRefs]) {
    if (!key || known.has(key)) continue
    const parsed = parseCardKey(key)
    if (!parsed) continue
    known.add(key)
    list.push({ key, label: `${parsed.region} · #${parsed.cardId}（已失效）`, valid: false })
  }
  return list
})

async function loadMetricOptions(): Promise<void> {
  metricOptionsLoading.value = true
  try {
    const [peRes, overview] = await Promise.all([
      api.getStockPeFieldOptions(props.cid).catch(() => ({ items: [] as StockPeFieldOption[] })),
      api.getRegionMapOverview(props.cid).catch(() => [] as RegionMapOverview[]),
    ])
    peOptions.value = peRes.items
    const cards: RegionCardOption[] = []
    for (const region of overview) {
      for (const card of region.cards) {
        const valueText = card.valid === false ? '已失效' : formatMetricValue(card.value)
        cards.push({
          key: cardKey(region.region, card.id),
          label: `${region.region} · ${card.displayName}${valueText ? `（${valueText}）` : ''}`,
          valid: card.valid !== false,
        })
      }
    }
    regionCards.value = cards
  } finally {
    metricOptionsLoading.value = false
  }
}

const stockRules: FormRules = {
  code: [{ required: true, message: '请输入代码', trigger: 'blur' }],
  name: [{ required: true, message: '请输入名称', trigger: 'blur' }],
  totalShares: [{ required: true, message: '请输入股本', trigger: 'change' }],
  initNetProfit: [{ required: true, message: '请输入净利润', trigger: 'change' }],
  initPrice: [{ required: true, message: '请输入发行价', trigger: 'change' }],
}

function setText(key: string, value: string): void {
  stockForm[key] = value
}

function setNum(key: string, value: number | undefined): void {
  stockForm[key] = value
}

function openStockCreate(): void {
  editingCode.value = null
  Object.assign(stockForm, emptyStockForm())
  currentPe.value = undefined
  void loadMetricOptions()
  showStockForm.value = true
}

async function openStockEdit(row: StockRow): Promise<void> {
  try {
    const detail = (await api.getStock(props.cid, row.code)) as unknown as StockAdmin
    editingCode.value = detail.code ?? row.code
    stockForm.code = detail.code ?? row.code ?? ''
    stockForm.name = detail.name ?? row.name ?? ''
    stockForm.totalShares = num(detail.totalShares)
    stockForm.initNetProfit = num(detail.initNetProfit)
    stockForm.initPrice = num(detail.initPrice)
    stockForm.currentPrice = num(detail.currentPrice)
    stockForm.peRefs = (detail.peFieldRefs ?? []).map((ref) => peKey(ref.companyId, ref.fieldId))
    stockForm.carbonRef = parseCardRef(detail.carbonFieldRef)
    stockForm.happinessRef = parseCardRef(detail.happinessFieldRef)
    stockForm.avgCarbonRefs = parseCardRefs(detail.industryAvgCarbonRefs)
    currentPe.value = num(detail.industryPe ?? detail.industryPE)
    void loadMetricOptions()
    showStockForm.value = true
  } catch (err) {
    ElMessage.error(errorMessage(err, '保存失败'))
  }
}

function buildStockPayload(): Partial<StockAdmin> {
  const refs = stockForm.peRefs
    .map((key) => parsePeKey(key))
    .filter((ref): ref is StockPeFieldRef => ref != null)
  const payload: Partial<StockAdmin> = {
    code: stockForm.code.trim(),
    name: stockForm.name.trim(),
    totalShares: toNum(stockForm.totalShares),
    initNetProfit: toNum(stockForm.initNetProfit),
    initPrice: toNum(stockForm.initPrice),
    currentPrice: toNum(stockForm.currentPrice),
    peFieldRefs: refs,
    carbonFieldRef: toCardRef(stockForm.carbonRef),
    happinessFieldRef: toCardRef(stockForm.happinessRef),
    industryAvgCarbonRefs: toCardRefs(stockForm.avgCarbonRefs),
  }
  return payload
}

async function submitStock(): Promise<void> {
  try {
    await stockFormRef.value?.validate()
  } catch {
    return
  }
  stockSaving.value = true
  try {
    const payload = buildStockPayload()
    if (editingCode.value == null) {
      await api.createStock(props.cid, payload)
      ElMessage.success('股票已新增')
    } else {
      await api.updateStock(props.cid, editingCode.value, payload)
      ElMessage.success('股票已保存')
    }
    showStockForm.value = false
    load()
  } catch (err) {
    ElMessage.error(errorMessage(err, '保存失败'))
  } finally {
    stockSaving.value = false
  }
}

async function removeStock(row: StockRow): Promise<void> {
  const label = `${row.name || row.code}（${row.code}）`
  try {
    await ElMessageBox.confirm(`确定删除股票「${label}」？`, '删除股票', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return // 用户取消
  }
  try {
    await api.deleteStock(props.cid, row.code)
    ElMessage.success('股票已删除')
    load()
  } catch (err) {
    ElMessage.error(errorMessage(err, '删除失败'))
  }
}

// ---------- 资金账户新增 / 编辑弹窗 ----------
interface AccountForm {
  name: string
  ownerType: 'USER' | 'COMPANY'
  userId?: number
  companyId?: number
  cashBalance?: number
  bindFieldId?: number
}

const OWNER_LABELS: Record<'USER' | 'COMPANY', string> = { USER: '个人', COMPANY: '公司' }

function ownerLabel(value: unknown): string {
  return value === 'USER' || value === 'COMPANY' ? OWNER_LABELS[value] : toDisplay(value)
}

function emptyAccountForm(): AccountForm {
  return { name: '', ownerType: 'USER' }
}

const showAccountForm = ref(false)
const accountSaving = ref(false)
const editingAccountId = ref<number | null>(null)
const accountFormRef = ref<FormInstance>()
const accountForm = reactive<AccountForm>(emptyAccountForm())

/** 所选公司（带 industryKey，用于限定可绑定的产业字段） */
const accountCompany = computed(() => companies.value.find((c) => c.id === accountForm.companyId))

/** 账户绑定字段候选：仅该公司所属产业的字段 */
const accountFieldOptions = computed(() => {
  const company = accountCompany.value
  if (!company?.industryKey) return []
  return catalog.fields.value
    .filter(
      (f) => {
        const owner = f.industryKey || f.pluginKey
        const available = !owner || owner === company.industryKey
        return (
          available &&
          f.fieldType === 'NUMBER' &&
          !f.isCalculated &&
          !(f.formula || '').trim()
        )
      },
    )
    .map((f) => ({
      id: f.id,
      label: f.name && f.name !== f.key ? `${f.name}（${f.key}）` : f.name || f.key,
    }))
})

const catalogReady = computed(() => catalog.ready.value)

// 绑定的字段必须属于所选公司的产业：目录就绪/公司变化后，清掉不属于该产业的旧绑定
watch(
  [
    () => accountForm.bindFieldId,
    () => accountForm.companyId,
    () => accountForm.ownerType,
    accountFieldOptions,
    catalogReady,
  ],
  () => {
    if (!catalogReady.value || accountForm.ownerType !== 'COMPANY' || !accountForm.companyId) return
    if (
      accountForm.bindFieldId != null &&
      !accountFieldOptions.value.some((opt) => opt.id === accountForm.bindFieldId)
    ) {
      accountForm.bindFieldId = undefined
    }
  },
)

const accountRules = computed<FormRules>(() => ({
  name: [{ required: true, message: '请输入账户名', trigger: 'blur' }],
  userId:
    accountForm.ownerType === 'USER'
      ? [{ required: true, message: '请选择归属用户', trigger: 'change' }]
      : [],
  companyId:
    accountForm.ownerType === 'COMPANY'
      ? [{ required: true, message: '请选择归属公司', trigger: 'change' }]
      : [],
}))

function onOwnerTypeChange(): void {
  accountForm.userId = undefined
  accountForm.companyId = undefined
  accountForm.bindFieldId = undefined
  accountForm.cashBalance = undefined
}

function onAccountCompanyChange(): void {
  accountForm.bindFieldId = undefined
}

function openAccountCreate(): void {
  editingAccountId.value = null
  Object.assign(accountForm, emptyAccountForm())
  showAccountForm.value = true
}

function openAccountEdit(row: StockAccount): void {
  editingAccountId.value = row.id ?? null
  accountForm.name = row.name
  accountForm.ownerType = row.ownerType === 'COMPANY' ? 'COMPANY' : 'USER'
  accountForm.userId = row.userId ?? undefined
  accountForm.companyId = row.companyId ?? undefined
  accountForm.cashBalance = num(row.cashBalance)
  accountForm.bindFieldId = row.bindFieldId ?? undefined
  showAccountForm.value = true
}

function buildAccountPayload(): Partial<StockAccount> {
  return {
    name: accountForm.name.trim(),
    ownerType: accountForm.ownerType,
    userId: accountForm.ownerType === 'USER' ? (accountForm.userId ?? null) : null,
    companyId: accountForm.ownerType === 'COMPANY' ? (accountForm.companyId ?? null) : null,
    cashBalance: accountForm.ownerType === 'USER' ? toNum(accountForm.cashBalance) : undefined,
    bindFieldId: accountForm.ownerType === 'COMPANY' ? (accountForm.bindFieldId ?? null) : null,
  }
}

async function submitAccount(): Promise<void> {
  try {
    await accountFormRef.value?.validate()
  } catch {
    return
  }
  accountSaving.value = true
  try {
    const payload = buildAccountPayload()
    if (editingAccountId.value == null) {
      await api.createStockAccount(props.cid, payload)
      ElMessage.success('资金账户已新增')
    } else {
      await api.updateStockAccount(props.cid, editingAccountId.value, payload)
      ElMessage.success('资金账户已保存')
    }
    showAccountForm.value = false
    loadAccounts()
  } catch (err) {
    ElMessage.error(errorMessage(err, '保存失败'))
  } finally {
    accountSaving.value = false
  }
}

async function removeAccount(row: StockAccount): Promise<void> {
  const label = row.name || (row.id != null ? `#${row.id}` : '')
  try {
    await ElMessageBox.confirm(`确定删除账户「${label}」？`, '删除账户', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消',
    })
  } catch {
    return // 用户取消
  }
  try {
    await api.deleteStockAccount(props.cid, row.id ?? 0)
    ElMessage.success('资金账户已删除')
    loadAccounts()
  } catch (err) {
    ElMessage.error(errorMessage(err, '删除失败'))
  }
}

// ---------- 初始化 ----------
onMounted(() => {
  if (canManage.value) load()
})
watch(
  () => props.cid,
  () => {
    if (canManage.value) load()
  },
)
</script>

<template>
  <div class="stock-admin-page page">
    <PageHeader title="股票管理" />

    <el-empty v-if="!canManage" description="仅超级管理员可管理股票与账户"  :image-size="72" />

    <template v-else>
      <!-- 股票管理 -->
      <el-card shadow="never" class="section-card anim-fade-in-up">
        <template #header>
          <div class="card-header">
            <span class="card-title">股票管理</span>
            <div class="card-tools">
              <el-tag v-if="stockRows.length" size="small" type="info" effect="plain">
                共 {{ stockRows.length }} 只
              </el-tag>
              <el-button type="primary" size="small" @click="openStockCreate">
                <el-icon><Plus /></el-icon>
                <span>新增股票</span>
              </el-button>
            </div>
          </div>
        </template>

        <!-- 首屏加载：骨架代替空表，避免「暂无记录」误判 -->
        <div v-if="stockLoading && !stockRows.length" class="table-skeleton">
          <div v-for="i in 6" :key="i" class="skeleton skeleton-line" />
        </div>
        <el-table v-else-if="!isPhone" v-loading="stockLoading" :data="stockRows" border stripe size="small">
          <template #empty>
            <el-empty description="暂无股票数据" :image-size="72" />
          </template>
          <el-table-column label="代码" width="100">
            <template #default="{ row }">{{ toDisplay(row.code) }}</template>
          </el-table-column>
          <el-table-column label="名称" min-width="120">
            <template #default="{ row }">{{ toDisplay(row.name) }}</template>
          </el-table-column>
          <el-table-column label="现价" width="100" align="right">
            <template #default="{ row }">
              <span class="value-num">{{ toDisplay(row.currentPrice) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="发行价" width="100" align="right">
            <template #default="{ row }">
              <span class="value-num">{{ toDisplay(row.initPrice) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="股本" min-width="110" align="right">
            <template #default="{ row }">
              <span class="value-num">{{ toDisplay(row.totalShares) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="净利润" min-width="110" align="right">
            <template #default="{ row }">
              <span class="value-num">{{ toDisplay(row.initNetProfit) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="轮次" width="70" align="center">
            <template #default="{ row }">{{ toDisplay(row.round) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="130" fixed="right">
            <template #default="{ row }">
              <div class="row-actions">
                <el-button size="small" link type="primary" @click="openStockEdit(row)">
                  编辑
                </el-button>
                <el-button size="small" link type="danger" class="danger-op" @click="removeStock(row)">
                  删除
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
        <MobileCards
          v-else
          :data="stockRows"
          :columns="stockMobileColumns"
          :loading="stockLoading"
          :row-key="(row: StockRow) => row.id ?? row.code"
          title-key="name"
          empty-text="暂无股票数据"
        >
          <template #actions="{ row }">
            <el-button size="small" link type="primary" @click="openStockEdit(row)">编辑</el-button>
            <el-button size="small" link type="danger" class="danger-op" @click="removeStock(row)">
              删除
            </el-button>
          </template>
        </MobileCards>
      </el-card>

      <!-- 资金账户管理 -->
      <el-card shadow="never" class="section-card anim-fade-in-up">
        <template #header>
          <div class="card-header">
            <span class="card-title">资金账户管理</span>
            <div class="card-tools">
              <el-tag v-if="accountRows.length" size="small" type="info" effect="plain">
                共 {{ accountRows.length }} 个
              </el-tag>
              <el-button type="primary" size="small" @click="openAccountCreate">
                <el-icon><Plus /></el-icon>
                <span>新增账户</span>
              </el-button>
            </div>
          </div>
        </template>

        <div v-if="accountLoading && !accountRows.length" class="table-skeleton">
          <div v-for="i in 5" :key="i" class="skeleton skeleton-line" />
        </div>
        <el-table v-else-if="!isPhone" v-loading="accountLoading" :data="accountRows" border stripe size="small">
          <template #empty>
            <el-empty description="暂无资金账户" :image-size="72" />
          </template>
          <el-table-column label="账户名" min-width="130">
            <template #default="{ row }">{{ toDisplay(row.name) }}</template>
          </el-table-column>
          <el-table-column label="归属类型" width="90">
            <template #default="{ row }">{{ ownerLabel(row.ownerType) }}</template>
          </el-table-column>
          <el-table-column label="关联公司或用户" min-width="140">
            <template #default="{ row }">
              {{ row.ownerType === 'USER' ? userName(row.userId) : companyName(row.companyId) }}
            </template>
          </el-table-column>
          <el-table-column label="现金余额" min-width="110" align="right">
            <template #default="{ row }">
              <span class="value-num">{{ toDisplay(row.cashBalance) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="绑定字段" min-width="130" show-overflow-tooltip>
            <template #default="{ row }">{{ fieldLabelById(row.bindFieldId) }}</template>
          </el-table-column>
          <el-table-column label="操作" width="130" fixed="right">
            <template #default="{ row }">
              <div class="row-actions">
                <el-button size="small" link type="primary" @click="openAccountEdit(row)">
                  编辑
                </el-button>
                <el-button size="small" link type="danger" class="danger-op" @click="removeAccount(row)">
                  删除
                </el-button>
              </div>
            </template>
          </el-table-column>
        </el-table>
        <MobileCards
          v-else
          :data="accountRows"
          :columns="accountMobileColumns"
          :loading="accountLoading"
          :row-key="(row: StockAccount) => row.id ?? row.name"
          title-key="name"
          empty-text="暂无资金账户"
        >
          <template #actions="{ row }">
            <el-button size="small" link type="primary" @click="openAccountEdit(row)">编辑</el-button>
            <el-button size="small" link type="danger" class="danger-op" @click="removeAccount(row)">
              删除
            </el-button>
          </template>
        </MobileCards>
      </el-card>
    </template>

    <!-- 股票新增 / 编辑弹窗 -->
    <el-dialog
      v-model="showStockForm"
      :title="editingCode == null ? '新增股票' : '编辑股票'"
      width="var(--dialog-lg)"
      destroy-on-close
    >
      <el-form
        ref="stockFormRef"
        :model="stockForm"
        :rules="stockRules"
        label-width="96px"
        @submit.prevent
      >
        <el-form-item v-for="f in STOCK_FIELDS" :key="f.key" :label="f.label" :prop="f.key">
          <el-input-number
            v-if="f.kind === 'number'"
            :model-value="toNum(stockForm[f.key])"
            :placeholder="f.placeholder || '请输入' + f.label"
            :controls="false"
            style="width: 100%"
            @update:model-value="setNum(f.key, $event)"
          />
          <el-input
            v-else
            :model-value="toStr(stockForm[f.key])"
            :placeholder="f.placeholder || '请输入' + f.label"
            maxlength="100"
            @update:model-value="setText(f.key, $event)"
          />
        </el-form-item>
        <div class="stock-form-section">股票指标</div>
        <div
          v-if="!metricOptionsLoading && peOptions.length === 0"
          class="stock-form-hint stock-form-hint--warn"
        >
          当前比赛没有可用的数值型产业字段值，行业 PE 暂时无法绑定。
        </div>
        <div
          v-if="!metricOptionsLoading && regionCards.length === 0"
          class="stock-form-hint stock-form-hint--warn"
        >
          当前比赛还没有配置区域数据框：请先到「区域总览」为区域添加数据框，再回来配置碳排 / 幸福度。
        </div>
        <el-form-item label="行业PE">
          <el-select
            v-model="stockForm.peRefs"
            multiple
            filterable
            collapse-tags
            clearable
            :loading="metricOptionsLoading"
            placeholder="多选公司产业字段，PE = 所选值的平均"
            style="width: 100%"
          >
            <el-option
              v-for="opt in peSelectOptions"
              :key="opt.key"
              :label="opt.label"
              :value="opt.key"
            />
          </el-select>
          <div class="stock-form-hint">
            {{
              peAverage != null
                ? `选中字段平均值：${peAverage}`
                : currentPe != null
                  ? `未选字段时每轮随机 0-20（当前 PE：${currentPe}）`
                  : '未选字段时每轮随机生成 0-20 的 PE'
            }}
          </div>
        </el-form-item>
        <el-form-item label="当前碳排">
          <el-select
            v-model="stockForm.carbonRef"
            clearable
            filterable
            placeholder="选择区域字段（区域总览数据框，单选）"
            style="width: 100%"
          >
            <el-option
              v-for="opt in cardOptions"
              :key="opt.key"
              :label="opt.label"
              :value="opt.key"
              :disabled="!opt.valid"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="区域碳排均值">
          <el-select
            v-model="stockForm.avgCarbonRefs"
            multiple
            filterable
            collapse-tags
            clearable
            placeholder="多选区域字段，求平均"
            style="width: 100%"
          >
            <el-option
              v-for="opt in cardOptions"
              :key="opt.key"
              :label="opt.label"
              :value="opt.key"
              :disabled="!opt.valid"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="幸福度">
          <el-select
            v-model="stockForm.happinessRef"
            clearable
            filterable
            placeholder="选择区域字段（区域总览数据框，单选）"
            style="width: 100%"
          >
            <el-option
              v-for="opt in cardOptions"
              :key="opt.key"
              :label="opt.label"
              :value="opt.key"
              :disabled="!opt.valid"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showStockForm = false">取消</el-button>
        <el-button type="primary" :loading="stockSaving" @click="submitStock">保存</el-button>
      </template>
    </el-dialog>

    <!-- 资金账户新增 / 编辑弹窗 -->
    <el-dialog
      v-model="showAccountForm"
      :title="editingAccountId == null ? '新增资金账户' : '编辑资金账户'"
      width="var(--dialog-md)"
      destroy-on-close
    >
      <el-form
        ref="accountFormRef"
        :model="accountForm"
        :rules="accountRules"
        label-width="96px"
        @submit.prevent
      >
        <el-form-item label="账户名" prop="name">
          <el-input v-model="accountForm.name" placeholder="请输入账户名" maxlength="100" />
        </el-form-item>
        <el-form-item label="归属类型" prop="ownerType">
          <el-radio-group v-model="accountForm.ownerType" @change="onOwnerTypeChange">
            <el-radio-button value="USER">个人</el-radio-button>
            <el-radio-button value="COMPANY">公司</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item v-if="accountForm.ownerType === 'USER'" label="归属用户" prop="userId">
          <el-select
            v-model="accountForm.userId"
            placeholder="选择用户"
            clearable
            filterable
            style="width: 100%"
          >
            <el-option
              v-for="u in userOptions(accountForm.userId)"
              :key="u.id"
              :label="u.name"
              :value="u.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item v-else label="归属公司" prop="companyId">
          <el-select
            v-model="accountForm.companyId"
            placeholder="请选择公司"
            clearable
            filterable
            style="width: 100%"
            @change="onAccountCompanyChange"
          >
            <el-option
              v-for="c in companyOptions(accountForm.companyId)"
              :key="c.id"
              :label="c.name"
              :value="c.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item
          v-if="accountForm.ownerType === 'USER'"
          label="现金余额"
          prop="cashBalance"
        >
          <el-input-number
            v-model="accountForm.cashBalance"
            placeholder="请输入现金余额"
            :controls="false"
            style="width: 100%"
          />
        </el-form-item>
        <el-form-item
          v-if="accountForm.ownerType === 'COMPANY'"
          label="绑定字段"
          prop="bindFieldId"
        >
          <el-select
            v-model="accountForm.bindFieldId"
            :disabled="!accountForm.companyId"
            :placeholder="accountCompany?.industryKey ? '选择该公司对应产业的字段（可空）' : '请先选择公司'"
            clearable
            filterable
            style="width: 100%"
          >
            <el-option
              v-for="opt in accountFieldOptions"
              :key="opt.id"
              :label="opt.label"
              :value="opt.id"
            />
          </el-select>
          <div
            v-if="accountForm.companyId && accountCompany && !accountCompany.industryKey"
            class="stock-form-hint stock-form-hint--warn"
          >
            该公司尚未分配产业，不能绑定产业字段
          </div>
          <div
            v-else-if="
              accountForm.companyId &&
              accountCompany?.industryKey &&
              catalogReady &&
              accountFieldOptions.length === 0
            "
            class="stock-form-hint stock-form-hint--warn"
          >
            该公司对应产业暂无可绑定的数值字段（金额字段不能是公式字段）
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showAccountForm = false">取消</el-button>
        <el-button type="primary" :loading="accountSaving" @click="submitAccount">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
.page-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 8px;
}

.section-card {
  margin-bottom: 16px;
}

.card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}

.card-title {
  font-weight: 600;
}

/* 工具条分组：主操作与计数收敛到右侧一组，和标题分成两个视觉块 */
.card-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 行内操作：主次分明，危险操作默认弱化 */
.row-actions {
  display: flex;
  align-items: center;
  gap: 4px;
}
.section-card :deep(.danger-op) {
  color: var(--color-text-tertiary);
}
.section-card :deep(.danger-op:hover) {
  color: var(--color-danger);
}

/* 首屏骨架行：高度贴近真实行，减少加载完成后的跳动 */
.table-skeleton {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 4px 0;
}
.table-skeleton .skeleton-line {
  height: 38px;
  margin-bottom: 0;
}
.table-skeleton .skeleton-line:last-child {
  width: 100%;
}

/* 股票表单：基础字段与指标分区；指标下拉下方给口径提示 */
.stock-form-section {
  margin: 6px 0 14px;
  padding-top: 12px;
  border-top: 1px dashed var(--color-border);
  font-weight: 600;
  color: var(--color-text-secondary);
}
.stock-form-hint {
  margin-top: 4px;
  color: var(--color-text-secondary);
  font-size: var(--font-xs);
  line-height: 1.5;
}
.stock-form-hint--warn {
  margin-top: 0;
  margin-bottom: 12px;
  color: var(--color-warning-soft-fg);
}
</style>
