<script setup lang="ts">
import { computed, h, onMounted, ref, watch } from 'vue'
import PageHeader from '@/components/common/PageHeader.vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useListOptions } from '@/composables/useListOptions'
import { loadFiscalYears } from '@/composables/useFiscalYears'
import {
  createContract,
  getCompanies,
  getContractTypes,
  getContracts,
} from '@/api'
import { subscribeCompetition, useNotifications, useResourceRefresh } from '@/composables/useNotifications'
import type { Company, Contract, ContractType, FiscalYear } from '@/api/types'
import { formatDateTime } from '@/utils/format'
import { contractCheckFailure, errorMessage } from '@/utils/errors'
import type { ContractCheckFailure } from '@/utils/errors'
import {
  CONTRACT_STATUS_META as STATUS_META,
  contractStatusMeta as statusMeta,
  type TagType,
} from '@/utils/status'

const props = defineProps<{ cid: string }>()
const router = useRouter()
const auth = useAuthStore()

/** 仅系统超级管理员 / 管理员可以创建合同；参赛选手只能查看与确认 */
const canCreateContract = computed(() => {
  if (auth.isSuperuser) return true
  const membership = auth.memberships.find((m) => String(m.id) === String(props.cid))
  return membership?.identity === 'ADMIN'
})

// 状态色只作视觉分组，文案与业务值原样保留
type StatusTone = 'neutral' | 'pending' | 'active' | 'done' | 'alert'

const TAG_TONE: Record<TagType, StatusTone> = {
  info: 'neutral',
  warning: 'pending',
  primary: 'active',
  success: 'done',
  danger: 'alert',
}

function statusTone(status: string): StatusTone {
  return TAG_TONE[statusMeta(status).type]
}

const STATUS_OPTIONS = Object.keys(STATUS_META)

const contracts = ref<Contract[]>([])
const loading = ref(false)
const loaded = ref(false)
const loadError = ref('')
const initialLoading = computed(() => !loaded.value)
const statusFilter = ref('')
const keyword = ref('')
// 2000+ 合同走服务端分页，不能整表拉取
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)

function partiesSummary(row: Contract): string {
  if (!row.parties || row.parties.length === 0) return '—'
  return row.parties
    .map((p) => `${partyRoleLabel(row.contractTypeKey, p.role)}：${p.companyName || '—'}`)
    .join('、')
}

/** 参与方角色 → 中文名（插件 PARTY_ROLES[].label，未知回退角色键） */
function partyRoleLabel(typeKey: string | null | undefined, role: string | null | undefined): string {
  const raw = String(role ?? '')
  if (!raw) return ''
  const row = contractTypes.value
    .find((t) => t.key === typeKey)
    ?.partyRoles?.find((item) => item.role === raw)
  return row?.label || raw
}

let pageSequence = 0
async function loadPage(nextPage = page.value): Promise<void> {
  const sequence = ++pageSequence
  loading.value = true
  loadError.value = ''
  try {
    const result = await getContracts(props.cid, {
      page: nextPage,
      pageSize: pageSize.value,
      status: statusFilter.value || undefined,
      q: keyword.value.trim() || undefined,
    })
    if (sequence !== pageSequence) return
    contracts.value = result.items
    total.value = result.total
    page.value = result.page
  } catch (e) {
    if (sequence !== pageSequence) return
    loadError.value = errorMessage(e, '加载失败')
    ElMessage.error(errorMessage(e, '加载失败'))
  } finally {
    if (sequence === pageSequence) {
      loading.value = false
      loaded.value = true
    }
  }
}

// 「同步」= 重拉当前页：列表带筛选/分页，增量 upsert 无法删除行、也拼不回分页视图；
// 删除/状态变化已有 resource:changed 触发整页重拉兜底
async function loadContracts(): Promise<void> {
  await loadPage(page.value)
}

// 筛选变化回第 1 页，关键字防抖 300ms
let keywordTimer: ReturnType<typeof setTimeout> | null = null
watch(statusFilter, () => void loadPage(1))
watch(keyword, () => {
  if (keywordTimer) clearTimeout(keywordTimer)
  keywordTimer = setTimeout(() => void loadPage(1), 300)
})


function onPageChange(next: number): void {
  void loadPage(next)
}
function onSizeChange(size: number): void {
  pageSize.value = size
  void loadPage(1)
}

useNotifications((message) => {
  const payload = message.payload || {}
  const isContractEvent = typeof message.kind === 'string' && message.kind.startsWith('CONTRACT')
  if (isContractEvent || payload.contractId != null) {
    // 整页重拉：合同状态变化/删除都要反映出来（增量同步只 upsert，删不掉行）
    void loadPage(page.value)
  }
})

// 合同/公司/财年等变更后 400ms 去抖增量刷新
const REFRESH_RESOURCES = ['contracts', 'companies', 'fiscal-years', 'basedata', 'packages']
useResourceRefresh(REFRESH_RESOURCES, () => {
  // 资源变更（含别处删除合同）→ 重拉当前页，保证删除也能同步到界面
  void loadPage(page.value)
  void loadBaseData(true)
})

function openDetail(row: Contract): void {
  void router.push(`/competitions/${props.cid}/contracts/${row.id}`)
}

const showCreate = ref(false)
const creating = ref(false)
const contractTypes = ref<ContractType[]>([])
const companies = ref<Company[]>([])
const fiscalYears = ref<FiscalYear[]>([])

const createTypeKey = ref('')
const createName = ref('')
const createParties = ref<Record<string, number | null>>({})
const createTexts = ref<Record<string, string>>({})
const createNumbers = ref<Record<string, number | undefined>>({})
const createBools = ref<Record<string, boolean>>({})
/** REF 单选输入：key → 条目 ID；提交时再补 name 给合同展示 */
const createRefs = ref<Record<string, number | undefined>>({})
/** LIST 多选输入：key → 有序行；数量固定由 quantity 承载 */
interface ListRow {
  id?: number
  name?: string
  quantity?: number
}
const createLists = ref<Record<string, ListRow[]>>({})
/** 创建表单的内联校验错误（显示在字段下方，替代 toast） */
const createErrors = ref<Record<string, string>>({})

function setCreateError(key: string, message: string): void {
  createErrors.value = { ...createErrors.value, [key]: message }
}

function clearCreateError(prefix: string): void {
  const next = { ...createErrors.value }
  for (const key of Object.keys(next)) {
    if (key.startsWith(prefix)) delete next[key]
  }
  createErrors.value = next
}
// 选项按引用表取（原料/零件/产品/地图节点/动态类型）
const { optionsFor, nameFor, ensure: ensureListOptions } = useListOptions(Number(props.cid))

function isListField(type: string | undefined): boolean {
  return String(type ?? '').toUpperCase().startsWith('LIST')
}

/** REF:<表> 输入项：用下拉选条目（公司 / 产品 / 地点 / 城市 / 区域…） */
function isRefField(type: string | undefined): boolean {
  return String(type ?? '').toUpperCase().startsWith('REF')
}

function listTable(type: string | undefined): string {
  return String(type ?? '').split(':')[1]?.trim().toLowerCase() || 'materials'
}

function refTable(type: string | undefined): string {
  return (String(type ?? '').split(':')[1] ?? '').trim().toLowerCase()
}

function emptyListRow(): ListRow {
  return {}
}

function addListRow(key: string): void {
  const rows = createLists.value[key] ?? []
  rows.push(emptyListRow())
  createLists.value = { ...createLists.value, [key]: rows }
}

function setListRowNumber(row: ListRow, value: unknown): void {
  row.quantity = typeof value === 'number' ? value : undefined
}

function isValidSelectionId(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value > 0
}

function removeListRow(key: string, index: number): void {
  const rows = createLists.value[key] ?? []
  rows.splice(index, 1)
  createLists.value = { ...createLists.value, [key]: rows }
}
const createIsBackfill = ref(false)
const createFiscalYearId = ref<number | null>(null)

const selectedType = computed<ContractType | null>(
  () => contractTypes.value.find((t) => t.key === createTypeKey.value) ?? null,
)

// 合同类型键 → 中文名（列表「类型」列不显示 loan/purchase 这类键）
function typeLabel(key: string | null | undefined): string {
  const raw = String(key ?? '')
  if (!raw) return '—'
  return contractTypes.value.find((t) => t.key === raw)?.name || raw
}

// 补录只能选已结束财年
const closedFiscalYears = computed(() => fiscalYears.value.filter((f) => f.status === 'CLOSED'))

function isNumberField(type: string | undefined): boolean {
  return (type ?? '').toUpperCase() === 'NUMBER'
}

/** BOOLEAN / BOOL：用开关录入 */
function isBoolField(type: string | undefined): boolean {
  const t = (type ?? '').toUpperCase()
  return t === 'BOOLEAN' || t === 'BOOL'
}

watch(createParties, () => clearCreateError('party:'), { deep: true })
watch([createNumbers, createTexts, createBools, createRefs, createLists],
  () => clearCreateError('input:'), { deep: true })
watch(createFiscalYearId, () => clearCreateError('fiscal'))

function onTypeChange(): void {
  createErrors.value = {}
  createParties.value = {}
  createTexts.value = {}
  createNumbers.value = {}
  createBools.value = {}
  createRefs.value = {}
  createLists.value = {}
  // 按所选类型的引用表预加载选项（清单与 REF 下拉都用同一套）
  for (const f of selectedType.value?.inputSchema ?? []) {
    if (isListField(f.type)) void ensureListOptions(listTable(f.type))
    else if (isRefField(f.type)) void ensureListOptions(refTable(f.type))
  }
}

function openCreate(): void {
  createErrors.value = {}
  // 每次打开都重拉基础数据：避免首屏加载失败/权限变化后参与方下拉一直「无数据」
  void loadBaseData(true)
  createTypeKey.value = ''
  createName.value = ''
  createIsBackfill.value = false
  createFiscalYearId.value = null
  onTypeChange()
  showCreate.value = true
}

/** 创建前检查未通过：弹完整问题清单 */
function showCheckFailure(failure: ContractCheckFailure): void {
  void ElMessageBox.alert(
    h('div', null, [
      h('p', { style: 'margin:0 0 8px;font-weight:600;' },
        `${failure.checkpointLabel}未通过，共 ${failure.problems.length} 项问题：`),
      h(
        'ol',
        { style: 'margin:0 0 10px;padding-left:20px;max-height:40vh;overflow:auto;' },
        failure.problems.map((p) => h('li', { style: 'margin:4px 0;line-height:1.5;' }, p)),
      ),
      h('p', { style: 'margin:0;color:var(--el-text-color-secondary);font-size:12px;' },
        '修复上述问题后可重新创建。'),
    ]),
    '合同创建检查未通过',
    { confirmButtonText: '我知道了', type: 'warning', customStyle: { maxWidth: '560px' } },
  ).catch(() => undefined)
}

async function submitCreate(): Promise<void> {
  const type = selectedType.value
  if (!type) {
    setCreateError('type', '请选择合同类型')
    return
  }
  for (const p of type.partyRoles) {
    if (!p.optional && !createParties.value[p.role]) {
      setCreateError(`party:${p.role}`, `请选择「${p.label || p.role}」对应的公司`)
      return
    }
  }
  // 普通输入项必填；`optional: true` 的 REF/LIST 可留空，但至少要有一行清单
  let listRowsTotal = 0
  for (const f of type.inputSchema) {
    if (isListField(f.type)) {
      const rows = createLists.value[f.key] ?? []
      listRowsTotal += rows.filter((row) => isValidSelectionId(row.id)).length
      if (!rows.length) {
        if (f.optional) continue
        setCreateError(`input:${f.key}`, `请添加「${f.label || f.key}」`)
        return
      }
      for (const row of rows) {
        if (!isValidSelectionId(row.id)) {
          setCreateError(`input:${f.key}`,
            `「${f.label || f.key}」有未选择${f.itemLabel || '明细'}的行`)
          return
        }
        if (row.quantity == null || !Number.isFinite(row.quantity) || row.quantity <= 0) {
          setCreateError(`input:${f.key}`,
            `「${f.label || f.key}」的数量必须大于 0`)
          return
        }
      }
      continue
    }
    if (isRefField(f.type)) {
      const id = createRefs.value[f.key]
      if (!isValidSelectionId(id)) {
        if (f.optional) continue
        setCreateError(`input:${f.key}`, `请选择「${f.label || f.key}」`)
        return
      }
      continue
    }
    if (isBoolField(f.type)) continue
    const empty = isNumberField(f.type)
      ? createNumbers.value[f.key] === undefined
      : !(createTexts.value[f.key] ?? '').trim()
    if (empty) {
      setCreateError(`input:${f.key}`, `请输入「${f.label || f.key}」`)
      return
    }
  }
  if (type.inputSchema.some((f) => f.optional && isListField(f.type)) && listRowsTotal === 0) {
    const target = type.inputSchema.find((f) => f.optional && isListField(f.type))
    if (target) setCreateError(`input:${target.key}`, '至少填写一项采购清单')
    return
  }
  if (createIsBackfill.value && !createFiscalYearId.value) {
    setCreateError('fiscal', '补录合同必须选择财年')
    return
  }

  const inputs: Record<string, unknown> = {}
  for (const f of type.inputSchema) {
    if (isListField(f.type)) {
      inputs[f.key] = (createLists.value[f.key] ?? []).map((row) => {
        return {
          id: row.id,
          name: nameFor(f.type, row.id, row.name || ''),
          quantity: row.quantity,
        }
      })
      continue
    }
    if (isRefField(f.type)) {
      const id = createRefs.value[f.key]
      if (isValidSelectionId(id)) {
        inputs[f.key] = { id, name: nameFor(f.type, id) }
      }
      continue
    }
    if (isBoolField(f.type)) {
      inputs[f.key] = createBools.value[f.key] === true
    } else if (isNumberField(f.type)) {
      if (createNumbers.value[f.key] !== undefined) inputs[f.key] = createNumbers.value[f.key]
    } else {
      const v = (createTexts.value[f.key] ?? '').trim()
      if (v) inputs[f.key] = v
    }
  }
  const parties = type.partyRoles
    .filter((p) => createParties.value[p.role] != null)
    .map((p) => ({ role: p.role, companyId: createParties.value[p.role] as number }))
  const managed = auth.memberships.find((m) => String(m.id) === String(props.cid))?.managedCompanies ?? []
  if (!auth.isSuperuser && !parties.some((p) => managed.includes(p.companyId))) {
    ElMessage.warning('至少一方必须是你所辖的公司，其他方可跨辖区选择')
    return
  }

  creating.value = true
  try {
    const created = await createContract(props.cid, {
      contractTypeKey: type.key,
      pluginVersion: type.version,
      name: createName.value.trim() || undefined,
      parties,
      inputs,
      isBackfill: createIsBackfill.value || undefined,
      fiscalYearId: createIsBackfill.value ? (createFiscalYearId.value as number) : undefined,
    })
    showCreate.value = false
    ElMessage.success(createIsBackfill.value ? '补录合同已创建，待超级管理员审核' : '合同已创建（草稿）')
    await loadContracts()
    if (created?.id) openDetail(created)
  } catch (e) {
    const check = contractCheckFailure(e)
    if (check) {
      showCheckFailure(check)
    } else {
      ElMessage.error(errorMessage(e, '保存失败'))
    }
  } finally {
    creating.value = false
  }
}

async function loadBaseData(force = false): Promise<void> {
  try {
    const [types, comps, fys] = await Promise.all([
      getContractTypes(props.cid),
      // all=1：管理员/超管拿全部公司；无权限的角色后端自动退回其可见范围
      getCompanies(props.cid, { all: true }),
      loadFiscalYears(props.cid, { force }),
    ])
    contractTypes.value = types
    companies.value = comps
    fiscalYears.value = fys
  } catch (e) {
    ElMessage.error(errorMessage(e, '加载失败'))
  }
}

onMounted(() => {
  // 订阅资源广播；重连自动恢复，断线按 seq 重放
  subscribeCompetition(props.cid)
  void loadContracts()
  void loadBaseData()
})

watch(
  () => props.cid,
  () => {
    contracts.value = []
    subscribeCompetition(props.cid)
    void loadContracts()
    void loadBaseData()
  },
)
</script>

<template>
  <div class="contracts-page page">
    <div class="page-toolbar">
      <PageHeader title="合同工作台">
        <template #actions>
      <div class="page-actions">
        <el-input
          v-model="keyword"
          clearable
          placeholder="搜索名称 / 统一编号"
          aria-label="搜索名称 / 统一编号"
          class="search-input"
        />
        <el-select
          v-model="statusFilter"
          clearable
          placeholder="按状态筛选"
          aria-label="按状态筛选"
          class="filter-status"
        >
          <el-option
            v-for="s in STATUS_OPTIONS"
            :key="s"
            :label="statusMeta(s).label"
            :value="s"
          />
        </el-select>
        <span class="filters-divider" aria-hidden="true" />
        <el-button :loading="loading" @click="loadContracts()">同步</el-button>
        <el-button v-if="canCreateContract" type="primary" @click="openCreate">
        创建合同
      </el-button>
      </div>
        </template>
      </PageHeader>
    </div>

    <div v-if="loadError" class="notice notice--danger contracts-error">
      <span>{{ loadError }}</span>
      <el-button link type="primary" @click="loadPage(page)">重试</el-button>
    </div>

    <div v-if="initialLoading" class="skeleton-table panel" aria-busy="true">
      <div v-for="n in 8" :key="n" class="skeleton skeleton-line skeleton-row" />
    </div>

    <template v-else>
      <div class="table-block anim-stagger">
        <el-table
          v-loading="loading"
          :data="contracts"
          border
          stripe
          class="clickable-table"
          style="width: 100%"
          @row-click="openDetail"
         size="small">
          <template #empty>
            <el-empty description="暂无合同"  :image-size="72" />
          </template>
          <el-table-column prop="name" label="合同名称" min-width="160">
            <template #default="{ row }">
              <el-button
                link
                type="primary"
                class="contract-name"
                @click.stop="openDetail(row)"
              >
                {{ row.name || `合同 #${row.id}` }}
              </el-button>
            </template>
          </el-table-column>
          <el-table-column label="类型" min-width="118">
            <template #default="{ row }">{{ typeLabel(row.contractTypeKey) }}</template>
          </el-table-column>
          <el-table-column label="统一编号" min-width="148">
            <template #default="{ row }">
              <span v-if="row.unifiedNumber" class="unified-number value-num">
                {{ row.unifiedNumber }}
              </span>
              <span v-else class="num-empty">未编号</span>
            </template>
          </el-table-column>
          <el-table-column label="状态" width="150" align="center">
            <template #default="{ row }">
              <span class="status-pill" :class="`tone-${statusTone(row.status)}`">
                {{ statusMeta(row.status).label }}
              </span>
              <el-tag
                v-if="row.overdue"
                size="small"
                type="danger"
                effect="plain"
                class="overdue-tag"
              >
                超时
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="轮次" width="70" align="right">
            <template #default="{ row }">
              <span class="value-num">{{ row.roundNo }}</span>
            </template>
          </el-table-column>
          <el-table-column label="补录" width="74" align="center">
            <template #default="{ row }">
              <el-tag v-if="row.isBackfill" type="warning" size="small">补录</el-tag>
              <span v-else class="num-empty">—</span>
            </template>
          </el-table-column>
          <el-table-column label="财年" width="80" align="right">
            <template #default="{ row }">
              <span class="value-num">{{ row.fiscalYear ?? '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="参与方" min-width="190">
            <template #default="{ row }">
              <span class="party-summary">{{ partiesSummary(row) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="创建时间" width="164">
            <template #default="{ row }">
              <span class="value-num">{{ formatDateTime(row.createdAt) }}</span>
            </template>
          </el-table-column>
        </el-table>

        <el-pagination
          class="contracts-pager"
          background
          layout="total, sizes, prev, pager, next"
          :total="total"
          :current-page="page"
          :page-size="pageSize"
          :page-sizes="[20, 50, 100]"
          @current-change="onPageChange"
          @size-change="onSizeChange"
        />
      </div>
    </template>

    <el-dialog v-model="showCreate" title="创建合同" width="720px" append-to-body>
      <!-- el-form 渲染为原生 form；拦截隐式提交，避免数字输入按回车刷新页面 -->
      <el-form @submit.prevent>
        <el-form-item label="合同类型" required :error="createErrors.type">
          <el-select
            v-model="createTypeKey"
            filterable
            placeholder="选择合同类型"
            style="width: 100%"
            @change="onTypeChange"
          >
            <el-option
              v-for="t in contractTypes"
              :key="t.key"
              :label="t.name"
              :value="t.key"
            />
          </el-select>
        </el-form-item>

        <el-form-item label="合同名称">
          <el-input v-model="createName" placeholder="可留空，由系统按类型生成" />
        </el-form-item>

        <template v-if="selectedType">
          <el-divider>参与方</el-divider>
          <el-form-item
            v-for="p in selectedType.partyRoles"
            :key="p.role"
            :required="!p.optional"
            :label="`${p.label || p.role}${p.optional ? '（可选）' : ''}`"
            :error="createErrors[`party:${p.role}`]"
          >
            <el-select
              v-model="createParties[p.role]"
              clearable
              filterable
              placeholder="请选择公司"
              style="width: 100%"
            >
              <el-option v-for="c in companies" :key="c.id" :label="c.name" :value="c.id" />
            </el-select>
          </el-form-item>

          <el-divider>合同数据</el-divider>
          <el-form-item
            v-for="f in selectedType.inputSchema"
            :key="f.key"
            :required="!f.optional"
            :label="`${f.label || f.key}${f.optional ? '（选填）' : ''}${f.min !== undefined ? `（最小值 ${f.min}）` : ''}`"
            :error="createErrors[`input:${f.key}`]"
          >
            <el-input-number
              v-if="isNumberField(f.type)"
              :model-value="createNumbers[f.key]"
              :min="f.min"
              :controls="false"
              style="width: 100%"
              @update:model-value="(v: unknown) => (createNumbers[f.key] = typeof v === 'number' ? v : undefined)"
            />
            <div v-else-if="isListField(f.type)" class="list-editor">
              <div
                v-for="(row, index) in createLists[f.key] ?? []"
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
                <el-input-number
                  :model-value="row.quantity"
                  :min="0"
                  :controls="false"
                  placeholder="数量"
                  class="list-qty"
                  @update:model-value="(v: unknown) => setListRowNumber(row, v)"
                />
                <el-button link type="danger" @click="removeListRow(f.key, index)">
                  删除
                </el-button>
              </div>
              <el-button size="small" @click="addListRow(f.key)">
                + 添加{{ f.itemLabel || '明细' }}
              </el-button>
            </div>
            <el-switch
              v-else-if="isBoolField(f.type)"
              v-model="createBools[f.key]"
            />
            <el-select
              v-else-if="isRefField(f.type)"
              v-model="createRefs[f.key]"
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
            <el-input v-else v-model="createTexts[f.key]" :placeholder="`请输入${f.label || f.key}`" />
          </el-form-item>

          <el-divider>补录</el-divider>
          <el-form-item>
            <el-checkbox v-model="createIsBackfill">补录合同（需超级管理员审核）</el-checkbox>
          </el-form-item>
          <el-form-item v-if="createIsBackfill" label="补录财年" required :error="createErrors.fiscal">
            <el-select
              v-model="createFiscalYearId"
              placeholder="选择已结束的财年"
              style="width: 100%"
            >
              <el-option
                v-for="fy in closedFiscalYears"
                :key="fy.id"
                :label="`${fy.year} 财年（已结束）`"
                :value="fy.id"
              />
            </el-select>
          </el-form-item>
        </template>
      </el-form>
      <template #footer>
        <el-button @click="showCreate = false">取消</el-button>
        <el-button type="primary" :loading="creating" @click="submitCreate">创建</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped lang="scss">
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
.overdue-tag {
  margin-left: 6px;
}

.contracts-page {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.page-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.page-toolbar .page-title {
  margin-bottom: 0;
}

.page-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}

.filter-status {
  width: 150px;
}

.filters-divider {
  width: 1px;
  height: 22px;
  background: var(--color-border);
}

.contracts-error {
  align-items: center;
  justify-content: space-between;
}

.skeleton-table {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 20px;
}

.skeleton-row {
  height: 18px;
  margin-bottom: 0;
}

.skeleton-row:nth-child(even) {
  width: 82%;
}

/* 整表入场，行内不位移，避免增量同步时整表重放 */
.table-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.clickable-table :deep(.el-table__row) {
  cursor: pointer;
}

.clickable-table :deep(.el-table__body tr > td.el-table__cell) {
  transition: background-color var(--dur-fast) var(--ease-standard),
    box-shadow var(--dur-fast) var(--ease-standard);
}

.clickable-table :deep(.el-table__body tr:hover > td.el-table__cell:first-child) {
  box-shadow: inset 3px 0 0 var(--color-primary);
}

.clickable-table :deep(.el-table__body tr:hover .contract-name) {
  color: var(--color-primary);
}

.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 10px;
  border-radius: var(--radius-full);
  font-size: var(--font-xs);
  font-weight: 600;
  line-height: 20px;
  white-space: nowrap;
  color: var(--color-text-primary);

  &::before {
    content: "";
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--color-text-tertiary);
  }

  &.tone-neutral {
    color: var(--color-text-secondary);
    background: var(--surface-sunken);
  }

  &.tone-pending {
    background: var(--color-warning-soft);

    &::before {
      background: var(--color-warning);
    }
  }

  &.tone-active {
    background: rgba(var(--color-primary-rgb), 0.1);

    &::before {
      background: var(--color-primary);
    }
  }

  &.tone-done {
    background: var(--color-success-soft);

    &::before {
      background: var(--color-success);
    }
  }

  &.tone-alert {
    background: var(--color-danger-soft);

    &::before {
      background: var(--color-danger);
    }
  }
}

.contract-name {
  font-weight: 600;
  color: var(--color-text-primary);
  transition: color var(--dur-fast) var(--ease-standard);
}

.unified-number {
  font-weight: 600;
  color: var(--color-primary);
  letter-spacing: 0.02em;
}

.num-empty {
  color: var(--color-text-tertiary);
}

.party-summary {
  color: var(--el-text-color-regular);
  font-size: var(--font-sm);
}

.contracts-pager {
  justify-content: flex-end;
}


@media (max-width: 1024px) {
  .filter-status {
    width: 130px;
  }
}

@media (max-width: 640px) {
  .page-actions {
    width: 100%;
    justify-content: flex-start;
  }

  .filter-status {
    width: 100%;
  }

  .filters-divider {
    display: none;
  }
}
</style>
