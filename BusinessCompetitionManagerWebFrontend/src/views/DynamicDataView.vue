<template>
  <div class="page dynamic-data">
    <template v-if="currentType">
      <PageHeader :title="currentType.name" />

      <el-card shadow="never" class="dm-card data-card anim-fade-in-up">
        <template #header>
          <div class="card-head">
            <div class="card-heading">
              <span class="section-title">{{ currentType.name }}列表</span>
              <span class="count-tip value-num">共 {{ total }} 条</span>
            </div>
            <div class="filter-bar">
              <el-input v-model="searchText" clearable placeholder="搜索名称" />
              <el-button :icon="Refresh" :loading="loadingRecords" @click="loadRecords">刷新</el-button>
              <el-button v-if="canManage" :icon="Upload" @click="openImport">导入</el-button>
              <el-button
                v-if="canManage"
                type="primary"
                :icon="Plus"
                @click="openCreateRecord"
              >
                新建记录
              </el-button>
            </div>
          </div>
        </template>
        <el-table
          v-loading="loadingRecords"
          :data="records"
          row-key="id"
          stripe
          size="small"
          border
          style="width: 100%"
        >
          <el-table-column label="名称" min-width="180">
            <template #default="{ row }">
              <span class="record-name">{{ row.name || '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column
            v-for="field in activeFields"
            :key="field.key"
            :label="fieldLabel(field)"
            min-width="150"
          >
            <template #default="{ row }">
              <template v-if="field.key === 'origin'">
                <span
                  v-if="!parseOriginValue(row.data?.[field.key]).length"
                  class="cell-empty"
                >—</span>
                <el-tag
                  v-for="origin in parseOriginValue(row.data?.[field.key])"
                  :key="origin"
                  size="small"
                  class="tag-chip"
                >{{ origin }}</el-tag>
              </template>
              <template v-else-if="field.key === 'node_prices'">
                <div v-if="!rowNodePrices(row).length" class="np-none">—</div>
                <div
                  v-for="item in rowNodePrices(row)"
                  :key="item.nodeId"
                  class="np-line"
                >
                  <span class="np-name">{{ item.nodeName }}</span>
                  <span v-if="isPriceUnset(item.price)" class="np-val np-unset">未填价</span>
                  <span v-else class="np-val">{{ formatPrice(item.price) }}</span>
                </div>
              </template>
              <template v-else-if="field.key === 'path_type_ids'">
                <span
                  v-if="!rowPathTypeIds(row).length"
                  class="cell-empty"
                >—</span>
                <el-tag
                  v-for="pathTypeId in rowPathTypeIds(row)"
                  :key="pathTypeId"
                  size="small"
                  class="tag-chip"
                >{{ pathTypeName(pathTypeId) }}</el-tag>
              </template>
              <template v-else-if="currentType.key === 'warehouses' && field.key === 'type'">
                <el-tag size="small">{{ warehouseTypeLabel(row.data?.[field.key]) }}</el-tag>
              </template>
              <template v-else>
                <span class="value-cell">{{ formatValue(field, row.data?.[field.key]) }}</span>
              </template>
            </template>
          </el-table-column>
          <el-table-column
            v-for="relation in relationColumns"
            :key="relation.key"
            :label="relation.label"
            min-width="200"
          >
            <template #default="{ row }">
              <span v-if="!relationItems(row, relation.key).length" class="cell-empty">-</span>
              <el-tag
                v-for="link in relationItems(row, relation.key)"
                :key="link.id"
                size="small"
                class="tag-chip"
              >{{ relationTagText(link) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="180" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" size="small" @click="openLinks(row)">关联</el-button>
              <el-button v-if="canManage" link type="primary" size="small" @click="openEditRecord(row)">
                编辑
              </el-button>
              <el-button v-if="canManage" link type="danger" size="small" @click="handleDeleteRecord(row)">
                删除
              </el-button>
            </template>
          </el-table-column>
          <template #empty>
            <el-empty :image-size="72" :description="searchText ? '没有匹配记录' : '暂无记录'" />
          </template>
        </el-table>
        <TablePager v-model:page="page" v-model:page-size="pageSize" :total="total" />
      </el-card>
    </template>

    <template v-else>
      <el-card shadow="never" class="dm-card">
        <div v-if="loadingTypes || visibleTypes.length" v-loading="true" class="type-loading" />
        <div v-else class="empty-wrap">
          <el-empty description="还没有可用的动态数据类型">
            <el-button v-if="authStore.isSuperuser" type="primary" @click="goModeling">
              去数据建模
            </el-button>
          </el-empty>
        </div>
      </el-card>
    </template>

    <!-- 记录编辑 -->
    <el-dialog
      v-model="recordDialogVisible"
      :title="recordForm.id ? '编辑记录' : '新建记录'"
      width="var(--dialog-lg)"
      append-to-body
      destroy-on-close
    >
      <el-form label-width="130px" @submit.prevent>
        <el-form-item label="名称">
          <el-input v-model="recordForm.name" placeholder="显示名称" />
        </el-form-item>
        <el-form-item
          v-for="field in activeFields"
          :key="field.key"
          :label="fieldLabel(field)"
          :required="field.required"
        >
          <el-input
            v-if="field.fieldType === 'TEXT'"
            v-model="recordForm.data[field.key]"
            :placeholder="field.description || field.name"
            clearable
          />
          <BigNumberInput
            v-else-if="field.fieldType === 'NUMBER' || field.fieldType === 'INTEGER'"
            v-model="recordForm.data[field.key]"
            :placeholder="field.name"
            clearable
          />
          <el-select
            v-else-if="field.fieldType === 'BOOLEAN'"
            v-model="recordForm.data[field.key]"
            clearable
            style="width: 100%"
          >
            <el-option label="是" :value="true" />
            <el-option label="否" :value="false" />
          </el-select>
          <el-date-picker
            v-else-if="field.fieldType === 'DATE'"
            v-model="recordForm.data[field.key]"
            type="date"
            value-format="YYYY-MM-DD"
            style="width: 100%"
          />
          <el-date-picker
            v-else-if="field.fieldType === 'DATETIME'"
            v-model="recordForm.data[field.key]"
            type="datetime"
            value-format="YYYY-MM-DDTHH:mm:ss"
            style="width: 100%"
          />
          <el-select
            v-else-if="field.fieldType === 'ENUM'"
            v-model="recordForm.data[field.key]"
            clearable
            filterable
            style="width: 100%"
          >
            <el-option v-for="option in field.options" :key="option" :label="option" :value="option" />
          </el-select>
          <el-select
            v-else-if="field.key === 'path_type_ids'"
            v-model="recordForm.data[field.key]"
            multiple
            filterable
            clearable
            placeholder="请选择可通过路径类型"
            style="width: 100%"
          >
            <el-option v-for="pt in pathTypes" :key="pt.id" :label="pt.name" :value="pt.id" />
          </el-select>
          <el-input
            v-else
            v-model="jsonTexts[field.key]"
            type="textarea"
            :rows="3"
            :placeholder="field.fieldType === 'LIST' ? 'JSON 数组，如 [&quot;A&quot;,&quot;B&quot;]' : 'JSON 值'"
          />
          <div v-if="field.unit" class="field-unit">单位：{{ field.unit }}</div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="recordDialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="savingRecord" @click="saveRecord">保存</el-button>
      </template>
    </el-dialog>

    <!-- 记录关联 -->
    <el-drawer
      v-model="linkDrawerVisible"
      :title="`关联关系 · ${linkRecord?.name || linkRecord?.code || ''}`"
      size="560px"
      append-to-body
      destroy-on-close
    >
      <div v-if="linkRecord" class="link-panel">
        <div v-if="canManage" class="link-add-card">
          <div class="section-title">添加关联</div>
          <el-form label-width="96px" @submit.prevent>
            <el-form-item label="关系">
              <el-select
                v-model="addLinkForm.relationTypeId"
                placeholder="选择关系定义"
                style="width: 100%"
                @change="handleLinkRelationChange"
              >
                <el-option
                  v-for="relation in linkableRelations"
                  :key="relation.id"
                  :label="`${relation.name}（${relation.fromTypeName} → ${relation.toTypeName}）`"
                  :value="relation.id"
                />
              </el-select>
            </el-form-item>
            <el-form-item v-if="selectedLinkRelation" label="关联记录">
              <el-select
                v-model="addLinkForm.targetRecordId"
                :placeholder="`选择${linkTargetTypeName}`"
                filterable
                clearable
                :loading="loadingTargets"
                style="width: 100%"
              >
                <el-option
                  v-for="item in targetOptions"
                  :key="item.id"
                  :label="item.name || item.code || `#${item.id}`"
                  :value="item.id"
                />
              </el-select>
            </el-form-item>
            <template v-if="selectedLinkRelation?.attrsSchema?.length">
              <el-form-item
                v-for="attr in selectedLinkRelation.attrsSchema"
                :key="attr.key"
                :label="attr.name"
              >
                <el-input v-model="addLinkForm.attrs[attr.key]" :placeholder="attr.unit || attr.name" />
              </el-form-item>
            </template>
            <el-button
              v-if="selectedLinkRelation"
              type="primary"
              :loading="addingLink"
              :disabled="!addLinkForm.targetRecordId"
              @click="addLink"
            >
              添加关联
            </el-button>
            <div v-if="!linkableRelations.length" class="muted hint">
              还没有涉及这个类型的关系定义，请先在数据建模里添加。
            </div>
          </el-form>
        </div>

        <div class="section-title">已有关系</div>
        <div v-if="loadingLinks" v-loading="true" class="link-loading" />
        <div v-else-if="!links.length" class="muted">该记录还没有关联。</div>
        <div v-else class="link-list">
          <div v-for="link in links" :key="link.id" class="link-item">
            <div class="link-item-head">
              <span class="link-name">{{ link.relationName }}</span>
              <el-button
                v-if="canManage"
                link
                type="danger"
                size="small"
                @click="removeLink(link)"
              >移除</el-button>
            </div>
            <div class="link-target">
              <span class="link-direction">{{ linkOtherPrefix(link) }}</span>
              <span>{{ otherRecordName(link) }}</span>
            </div>
            <div v-if="Object.keys(link.attrs || {}).length" class="link-attrs">
              <span v-for="(value, key) in link.attrs" :key="key">
                {{ attrLabel(link, String(key)) }}：{{ value }}
              </span>
            </div>
          </div>
        </div>
      </div>
    </el-drawer>

    <!-- 导入 -->
    <el-dialog
      v-model="importDialogVisible"
      title="导入数据"
      width="var(--dialog-md)"
      append-to-body
      destroy-on-close
    >
      <div class="import-tip">
        第一行为表头，列名对应字段名或字段键；名称/编码列会自动写入系统字段。
        编码未填写时会自动生成。支持 CSV 和 XLSX。
      </div>
      <input type="file" accept=".csv,.xlsx" class="file-input" @change="onImportFileChange" />
      <el-checkbox v-model="importCreateFields" class="import-check">
        自动创建表头中尚未定义的字段，并推断类型
      </el-checkbox>
      <div v-if="importReport" class="import-report">
        <div>共 {{ importReport.totalRows }} 行，成功 {{ importReport.imported }} 行，跳过 {{ importReport.skipped }} 行。</div>
        <div v-if="importReport.fieldsCreated.length">
          新建字段：{{ importReport.fieldsCreated.map((f) => f.name).join('、') }}
        </div>
        <div v-if="importReport.unknownColumns.length">
          未识别列：{{ importReport.unknownColumns.join('、') }}
        </div>
        <ul v-if="importReport.errors.length" class="import-errors">
          <li v-for="(err, idx) in importReport.errors.slice(0, 8)" :key="idx">
            第 {{ err.row }} 行：{{ err.message }}
          </li>
        </ul>
      </div>
      <template #footer>
        <el-button @click="importDialogVisible = false">关闭</el-button>
        <el-button type="primary" :loading="importing" :disabled="!importFile" @click="submitImport">
          开始导入
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh, Upload } from '@element-plus/icons-vue'
import PageHeader from '@/components/common/PageHeader.vue'
import TablePager from '@/components/common/TablePager.vue'
import BigNumberInput from '@/components/common/BigNumberInput.vue'
import { useAuthStore } from '@/stores/auth'
import { useResourceRefresh } from '@/composables/useNotifications'
import { errorMessage } from '@/utils/errors'
import { listMapNodes } from '@/api/basedataApi'
import { pathTypeApi } from '@/api/mapApi'
import type { PathTypeRow } from '@/api/mapTypes'
import {
  dataModelApi,
  type DataField,
  type DataImportReport,
  type DataModelType,
  type DataRecord,
  type DataRecordLink,
  type DataRecordLinkSummary,
  type DataRelationType,
} from '@/api/dataModelApi'

const props = defineProps<{ cid: string }>()
const route = useRoute()
const router = useRouter()
const authStore = useAuthStore()
const canManage = computed(() => authStore.isSuperuser)

const types = ref<DataModelType[]>([])
const detail = ref<DataModelType | null>(null)
const loadingTypes = ref(false)
const loadingRecords = ref(false)
const records = ref<DataRecord[]>([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(20)
const searchText = ref('')
let searchTimer: number | undefined
const mapNodes = ref<{ id: number; name: string; region: string }[]>([])
let mapNodesLoaded = false
let mapNodesSeq = 0
const pathTypes = ref<Pick<PathTypeRow, 'id' | 'name' | 'color'>[]>([])
let pathTypesLoaded = false
let pathTypesSeq = 0

const typeKey = computed(() =>
  typeof route.query.type === 'string' ? route.query.type.trim() : '',
)
const visibleTypes = computed(() => types.value.filter((item) => item.isActive))
const currentType = computed(() => types.value.find((item) => item.key === typeKey.value) || null)
const activeFields = computed<DataField[]>(() =>
  (detail.value?.fields || []).filter((field) => field.isActive),
)
const linkableRelations = computed<DataRelationType[]>(() =>
  (detail.value?.relations || []).filter((relation) => relation.isActive),
)
const RELATION_COLUMN_LABELS: Record<string, string> = {
  'parts.materials': '原料配比',
  'products.parts': '零件配比',
  'tech_nodes.prerequisites': '前置依赖',
}
const relationColumns = computed(() => {
  const typeKey = currentType.value?.key || ''
  return (detail.value?.relations || [])
    .filter(
      (relation) =>
        relation.isActive &&
        relation.fromTypeKey === typeKey &&
        relation.key in RELATION_COLUMN_LABELS,
    )
    .map((relation) => ({
      key: relation.key,
      label: RELATION_COLUMN_LABELS[relation.key],
    }))
})

function fieldLabel(field: DataField): string {
  return field.unit ? `${field.name}（${field.unit}）` : field.name
}
function formatValue(field: DataField, value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (field.fieldType === 'BOOLEAN') return value ? '是' : '否'
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch {
      return String(value)
    }
  }
  return String(value)
}

function parseOriginValue(value: unknown): string[] {
  if (value === null || value === undefined || value === '') return []
  if (Array.isArray(value)) return value.map((item) => String(item)).filter(Boolean)
  if (typeof value === 'string') {
    const text = value.trim()
    if (!text) return []
    try {
      const parsed = JSON.parse(text)
      if (Array.isArray(parsed)) return parsed.map((item) => String(item)).filter(Boolean)
    } catch {
      return text.split(',').map((part) => part.trim()).filter(Boolean)
    }
    return [text]
  }
  return []
}

function parseNodePricesValue(value: unknown): Record<string, unknown> {
  if (!value) return {}
  if (typeof value === 'object' && !Array.isArray(value)) {
    return value as Record<string, unknown>
  }
  if (typeof value !== 'string') return {}
  try {
    const parsed = JSON.parse(value)
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : {}
  } catch {
    return {}
  }
}

function rowNodePrices(row: DataRecord) {
  const parsed = parseNodePricesValue(row.data?.node_prices)
  const names = new Map(mapNodes.value.map((node) => [String(node.id), node.name]))
  return Object.entries(parsed)
    .filter(([, value]) =>
      typeof value === 'number' ||
      (typeof value === 'string' && /^[+-]?\d+(\.\d+)?$/.test(value)))
    .map(([nodeId, price]) => ({
      nodeId,
      nodeName: names.get(nodeId) || `节点#${nodeId}`,
      price,
    }))
}

function isPriceUnset(value: unknown): boolean {
  if (value === null || value === undefined || value === '') return true
  const number = Number(value)
  return !Number.isFinite(number) || number === 0
}

function formatPrice(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  if (!Number.isFinite(number)) return String(value)
  return number.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
}

function warehouseTypeLabel(value: unknown): string {
  const labels: Record<string, string> = {
    MATERIAL: '原料仓库',
    PART: '零件仓库',
    PRODUCT: '成品仓库',
    FUEL: '燃料仓库',
  }
  return labels[String(value)] || String(value ?? '')
}

function relationItems(row: DataRecord, relationKey: string): DataRecordLinkSummary[] {
  return (row.links || []).filter((link) => link.relationKey === relationKey)
}

function relationTagText(link: DataRecordLinkSummary): string {
  const target = link.targetName || link.targetCode || `#${link.targetId}`
  const ratio = (link.attrs || {}).ratio
  return ratio === null || ratio === undefined || ratio === '' ? target : `${target}x${ratio}`
}

function typeNeedsMapNodes(): boolean {
  return (detail.value?.fields || []).some((field) => field.key === 'node_prices')
}

async function loadMapNodes(): Promise<void> {
  if (!props.cid || mapNodesLoaded) return
  const seq = ++mapNodesSeq
  try {
    const items = await listMapNodes(props.cid)
    if (seq !== mapNodesSeq) return
    mapNodes.value = (items || []).map((node) => ({
      id: Number(node.id),
      name: String(node.name ?? ''),
      region: String(node.region ?? ''),
    }))
    mapNodesLoaded = true
  } catch {
    if (seq === mapNodesSeq) mapNodes.value = []
  }
}

function parseIdListValue(value: unknown): number[] {
  let source: unknown = value
  if (typeof value === 'string') {
    const text = value.trim()
    if (!text) return []
    try {
      source = JSON.parse(text)
    } catch {
      return []
    }
  }
  if (!Array.isArray(source)) return []
  const ids = source
    .map((item) => Number(item))
    .filter((item) => Number.isInteger(item) && item > 0)
  return [...new Set(ids)]
}

function rowPathTypeIds(row: DataRecord): number[] {
  return parseIdListValue(row.data?.path_type_ids)
}

function pathTypeName(id: number): string {
  return pathTypes.value.find((item) => item.id === id)?.name || `路径类型#${id}`
}

function typeNeedsPathTypes(): boolean {
  return (detail.value?.fields || []).some((field) => field.key === 'path_type_ids')
}

async function loadPathTypes(): Promise<void> {
  if (!props.cid || pathTypesLoaded) return
  const seq = ++pathTypesSeq
  try {
    const pageSize = 500
    const first = await pathTypeApi.list(props.cid, { page: 1, pageSize })
    const items = [...(first.items || [])]
    const total = Number(first.total ?? items.length)
    let page = 1
    while (items.length < total) {
      page += 1
      const next = await pathTypeApi.list(props.cid, { page, pageSize })
      if (!next.items?.length) break
      items.push(...next.items)
    }
    if (seq !== pathTypesSeq) return
    pathTypes.value = items.map((item) => ({
      id: Number(item.id),
      name: String(item.name ?? ''),
      color: item.color ?? null,
    }))
    pathTypesLoaded = true
  } catch {
    if (seq === pathTypesSeq) pathTypes.value = []
  }
}

async function loadTypes() {
  loadingTypes.value = true
  try {
    types.value = (await dataModelApi.listTypes(props.cid)).items
  } catch (error) {
    ElMessage.error(errorMessage(error, '加载数据类型失败'))
  } finally {
    loadingTypes.value = false
  }
}

async function loadCurrentType() {
  if (!typeKey.value) {
    detail.value = null
    records.value = []
    total.value = 0
    return
  }
  if (!currentType.value) {
    // 类型可能刚被创建/当前列表缓存过期
    await loadTypes()
  }
  const target = types.value.find((item) => item.key === typeKey.value)
  if (!target) {
    detail.value = null
    records.value = []
    total.value = 0
    if (!visibleTypes.value.length) ElMessage.warning('数据类型不存在')
    return
  }
  try {
    detail.value = await dataModelApi.getType(props.cid, target.id)
    if (typeNeedsMapNodes()) await loadMapNodes()
    if (typeNeedsPathTypes()) await loadPathTypes()
    page.value = 1
    await loadRecords()
  } catch (error) {
    ElMessage.error(errorMessage(error, '加载数据失败'))
  }
}

async function loadRecords() {
  if (!detail.value) return
  loadingRecords.value = true
  try {
    const result = await dataModelApi.listRecords(props.cid, detail.value.id, {
      page: page.value,
      pageSize: pageSize.value,
      q: searchText.value || undefined,
    })
    records.value = result.items
    total.value = result.total
  } catch (error) {
    ElMessage.error(errorMessage(error, '加载记录失败'))
  } finally {
    loadingRecords.value = false
  }
}

function goModeling() {
  void router.push({ name: 'competition-data-modeling', params: { cid: props.cid } })
}

watch(
  () => route.query.type,
  () => {
    void loadCurrentType()
  },
)
watch(
  () => props.cid,
  () => {
    mapNodesSeq += 1
    mapNodesLoaded = false
    mapNodes.value = []
    pathTypesSeq += 1
    pathTypesLoaded = false
    pathTypes.value = []
    void loadTypes().then(() => loadCurrentType())
  },
)
// 不再提供“全部类型”总览页：没有带类型访问时自动打开第一个启用的类型。
watch(
  [typeKey, types],
  () => {
    if (currentType.value || !types.value.length) return
    const first = visibleTypes.value[0]
    if (!first) return
    void router.replace({
      name: 'competition-dynamic-data',
      params: { cid: props.cid },
      query: { type: first.key },
    })
  },
  { immediate: true },
)
watch(searchText, () => {
  page.value = 1
  window.clearTimeout(searchTimer)
  searchTimer = window.setTimeout(() => {
    void loadRecords()
  }, 300)
})
watch([page, pageSize], () => {
  void loadRecords()
})
onMounted(async () => {
  await loadTypes()
  await loadCurrentType()
})

// ---------------------------------------------------------------- 记录
const recordDialogVisible = ref(false)
const savingRecord = ref(false)
const jsonTexts = reactive<Record<string, string>>({})
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const recordForm = reactive<Record<string, any>>({
  id: null as number | null,
  name: '',
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  data: {} as Record<string, any>,
})

function openCreateRecord() {
  recordForm.id = null
  recordForm.name = ''
  recordForm.data = {}
  for (const key of Object.keys(jsonTexts)) delete jsonTexts[key]
  for (const field of activeFields.value) {
    if (field.key === 'path_type_ids') {
      recordForm.data[field.key] = parseIdListValue(field.defaultValue)
      continue
    }
    if (field.defaultValue === null || field.defaultValue === undefined) continue
    if (field.fieldType === 'LIST' || field.fieldType === 'JSON') {
      jsonTexts[field.key] = JSON.stringify(field.defaultValue, null, 2)
    } else {
      recordForm.data[field.key] = field.defaultValue
    }
  }
  recordDialogVisible.value = true
}
function openEditRecord(record: DataRecord) {
  recordForm.id = record.id
  recordForm.name = record.name
  recordForm.data = { ...record.data }
  for (const key of Object.keys(jsonTexts)) delete jsonTexts[key]
  for (const field of activeFields.value) {
    const value = record.data?.[field.key]
    if (field.key === 'path_type_ids') {
      recordForm.data[field.key] = parseIdListValue(value)
      continue
    }
    if (field.fieldType === 'LIST' || field.fieldType === 'JSON') {
      jsonTexts[field.key] = value === null || value === undefined ? '' : JSON.stringify(value, null, 2)
    }
  }
  recordDialogVisible.value = true
}
async function saveRecord() {
  if (!detail.value) return
  const data: Record<string, unknown> = {}
  try {
    for (const field of activeFields.value) {
      if (field.key === 'path_type_ids') {
        data[field.key] = parseIdListValue(recordForm.data[field.key])
        continue
      }
      if (field.fieldType === 'LIST' || field.fieldType === 'JSON') {
        const text = (jsonTexts[field.key] || '').trim()
        if (!text) {
          if (recordForm.id && recordForm.data[field.key] !== undefined) data[field.key] = null
          continue
        }
        data[field.key] = JSON.parse(text)
      } else {
        const value = recordForm.data[field.key]
        if (value === undefined || value === '') {
          if (recordForm.id && recordForm.data[field.key] !== undefined) data[field.key] = null
          continue
        }
        data[field.key] = value
      }
    }
  } catch {
    ElMessage.warning('列表/JSON 字段需要填写合法 JSON')
    return
  }
  savingRecord.value = true
  try {
    if (recordForm.id) {
      await dataModelApi.updateRecord(props.cid, recordForm.id, {
        name: recordForm.name,
        data,
      })
    } else {
      await dataModelApi.createRecord(props.cid, detail.value.id, {
        name: recordForm.name,
        data,
      })
    }
    recordDialogVisible.value = false
    ElMessage.success('记录已保存')
    await loadRecords()
    await loadTypes()
  } catch (error) {
    ElMessage.error(errorMessage(error, '保存记录失败'))
  } finally {
    savingRecord.value = false
  }
}
async function handleDeleteRecord(record: DataRecord) {
  try {
    await ElMessageBox.confirm(
      `确定删除记录「${record.name || record.code || record.id}」吗？它的关联关系也会被删除。`,
      '删除记录',
      { type: 'warning' },
    )
  } catch {
    return
  }
  try {
    await dataModelApi.deleteRecord(props.cid, record.id)
    ElMessage.success('记录已删除')
    if (records.value.length === 1 && page.value > 1) page.value -= 1
    await loadRecords()
    await loadTypes()
  } catch (error) {
    ElMessage.error(errorMessage(error, '删除记录失败'))
  }
}

// ---------------------------------------------------------------- 关联
const linkDrawerVisible = ref(false)
const linkRecord = ref<DataRecord | null>(null)
const links = ref<DataRecordLink[]>([])
const loadingLinks = ref(false)
const loadingTargets = ref(false)
const addingLink = ref(false)
const targetOptions = ref<DataRecord[]>([])
const addLinkForm = reactive({
  relationTypeId: null as number | null,
  targetRecordId: null as number | null,
  attrs: {} as Record<string, string>,
})
const selectedLinkRelation = computed(() => {
  return linkableRelations.value.find((item) => item.id === addLinkForm.relationTypeId) || null
})
const linkTargetTypeName = computed(() => {
  const relation = selectedLinkRelation.value
  if (!relation || !detail.value) return '记录'
  const targetKey =
    relation.fromTypeKey === detail.value.key ? relation.toTypeKey : relation.fromTypeKey
  return types.value.find((item) => item.key === targetKey)?.name || targetKey
})
const linkTargetTypeKey = computed(() => {
  const relation = selectedLinkRelation.value
  if (!relation || !detail.value) return ''
  return relation.fromTypeKey === detail.value.key ? relation.toTypeKey : relation.fromTypeKey
})

async function loadLinks() {
  if (!linkRecord.value) return
  loadingLinks.value = true
  try {
    links.value = (await dataModelApi.listRecordLinks(props.cid, linkRecord.value.id)).items
  } catch (error) {
    ElMessage.error(errorMessage(error, '加载关联失败'))
  } finally {
    loadingLinks.value = false
  }
}
async function openLinks(record: DataRecord) {
  linkRecord.value = record
  linkDrawerVisible.value = true
  addLinkForm.relationTypeId = null
  addLinkForm.targetRecordId = null
  addLinkForm.attrs = {}
  targetOptions.value = []
  await loadLinks()
}
async function handleLinkRelationChange() {
  addLinkForm.targetRecordId = null
  addLinkForm.attrs = {}
  targetOptions.value = []
  const relation = selectedLinkRelation.value
  if (!relation) return
  for (const attr of relation.attrsSchema || []) addLinkForm.attrs[attr.key] = ''
  const target = types.value.find((item) => item.key === linkTargetTypeKey.value)
  if (!target) return
  loadingTargets.value = true
  try {
    const result = await dataModelApi.listRecords(props.cid, target.id, { pageSize: 200 })
    targetOptions.value = result.items
  } catch (error) {
    ElMessage.error(errorMessage(error, '加载目标记录失败'))
  } finally {
    loadingTargets.value = false
  }
}
async function addLink() {
  if (!linkRecord.value || !selectedLinkRelation.value || !addLinkForm.targetRecordId) return
  if (!detail.value) return
  const relation = selectedLinkRelation.value
  const outgoing = relation.fromTypeKey === detail.value.key
  const attrs: Record<string, unknown> = {}
  for (const attr of relation.attrsSchema || []) {
    const raw = (addLinkForm.attrs[attr.key] || '').trim()
    if (!raw) continue
    if (attr.fieldType === 'LIST' || attr.fieldType === 'JSON') {
      try {
        attrs[attr.key] = JSON.parse(raw)
      } catch {
        ElMessage.warning(`关系属性「${attr.name}」不是合法的 JSON`)
        return
      }
    } else {
      attrs[attr.key] = raw
    }
  }
  addingLink.value = true
  try {
    await dataModelApi.addRecordLink(props.cid, linkRecord.value.id, {
      relationTypeId: relation.id,
      fromRecordId: outgoing ? linkRecord.value.id : addLinkForm.targetRecordId,
      toRecordId: outgoing ? addLinkForm.targetRecordId : linkRecord.value.id,
      attrs,
    })
    ElMessage.success('关联已添加')
    addLinkForm.targetRecordId = null
    addLinkForm.attrs = {}
    await Promise.all([loadLinks(), loadRecords()])
  } catch (error) {
    ElMessage.error(errorMessage(error, '添加关联失败'))
  } finally {
    addingLink.value = false
  }
}
async function removeLink(link: DataRecordLink) {
  try {
    await ElMessageBox.confirm('确定移除这条关联吗？', '移除关联', { type: 'warning' })
  } catch {
    return
  }
  try {
    await dataModelApi.deleteLink(props.cid, link.id)
    ElMessage.success('关联已移除')
    await Promise.all([loadLinks(), loadRecords()])
  } catch (error) {
    ElMessage.error(errorMessage(error, '移除关联失败'))
  }
}
function otherRecord(link: DataRecordLink) {
  if (!linkRecord.value) return link.toRecord
  return link.fromRecord?.id === linkRecord.value.id ? link.toRecord : link.fromRecord
}
function otherRecordName(link: DataRecordLink) {
  const other = otherRecord(link)
  return other ? other.name || other.code || `#${other.id}` : '—'
}
function linkOtherPrefix(link: DataRecordLink) {
  return link.fromRecord?.id === linkRecord.value?.id ? '→' : '←'
}
function attrLabel(link: DataRecordLink, key: string) {
  return link.relationType?.attrsSchema?.find((attr) => attr.key === key)?.name || key
}

// ---------------------------------------------------------------- 导入
const importDialogVisible = ref(false)
const importFile = ref<File | null>(null)
const importCreateFields = ref(true)
const importing = ref(false)
const importReport = ref<DataImportReport | null>(null)

function openImport() {
  importFile.value = null
  importReport.value = null
  importCreateFields.value = true
  importDialogVisible.value = true
}
function onImportFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  importFile.value = input.files?.[0] || null
  importReport.value = null
}
async function submitImport() {
  if (!detail.value || !importFile.value) return
  importing.value = true
  try {
    importReport.value = await dataModelApi.importRecords(
      props.cid, detail.value.id, importFile.value, importCreateFields.value,
    )
    ElMessage.success(
      `导入完成：成功 ${importReport.value.imported} 行，跳过 ${importReport.value.skipped} 行`,
    )
    await loadTypes()
    detail.value = await dataModelApi.getType(props.cid, detail.value.id)
    await loadRecords()
  } catch (error) {
    ElMessage.error(errorMessage(error, '导入失败'))
  } finally {
    importing.value = false
  }
}

useResourceRefresh(['data-model', 'basedata'], () => {
  if (savingRecord.value || importing.value) return
  void loadTypes().then(() => loadCurrentType())
})
</script>

<style scoped>
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.card-heading {
  display: flex;
  align-items: baseline;
  gap: 8px;
}
.card-heading .section-title {
  margin-bottom: 0;
}
.count-tip {
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
}
.type-loading,
.link-loading {
  min-height: 120px;
}
.empty-wrap {
  padding: 40px 0;
}
.record-name {
  font-weight: 500;
}
.cell-empty {
  color: var(--color-text-tertiary);
}
.tag-chip {
  margin: 2px;
}
.np-none {
  color: var(--color-text-tertiary);
}
.np-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 2px 0;
}
.np-name {
  font-size: var(--font-sm);
  color: var(--color-text-primary);
  text-align: left;
}
.np-val {
  font-size: var(--font-sm);
  color: var(--color-text-primary);
  text-align: right;
  font-variant-numeric: tabular-nums;
}
.np-unset {
  color: var(--color-text-secondary);
  font-style: italic;
}
.value-cell {
  display: inline-block;
  max-width: 280px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}
.field-unit {
  width: 100%;
  margin-top: 2px;
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
}
.link-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.link-add-card {
  padding: 14px 16px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  background: var(--color-surface-2);
}
.link-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.link-item {
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  background: var(--color-surface);
}
.link-item-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.link-name {
  font-weight: 600;
  font-size: var(--font-sm);
}
.link-target {
  margin-top: 4px;
  font-size: var(--font-sm);
}
.link-direction {
  color: var(--el-color-primary);
  margin-right: 6px;
}
.link-attrs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 6px;
  font-size: var(--font-xs);
  color: var(--color-text-secondary);
}
.muted {
  color: var(--color-text-tertiary);
  font-size: var(--font-xs);
}
.hint {
  margin-top: 8px;
}
.import-tip {
  font-size: var(--font-sm);
  color: var(--color-text-secondary);
  line-height: 1.6;
  margin-bottom: 12px;
}
.file-input {
  width: 100%;
}
.import-check {
  margin: 12px 0;
}
.import-report {
  margin-top: 10px;
  padding: 10px 12px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
  background: var(--color-surface-2);
  font-size: var(--font-xs);
  line-height: 1.7;
}
.import-errors {
  margin: 6px 0 0;
  padding-left: 18px;
  color: var(--el-color-danger);
}
</style>
