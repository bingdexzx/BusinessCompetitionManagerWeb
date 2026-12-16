<script setup lang="ts">
// 财年字段快照查询：仅系统超级管理员可见（路由、侧栏、接口三层限制）
import { computed, onMounted, ref, watch } from 'vue'
import PageHeader from '@/components/common/PageHeader.vue'
import { ElMessage } from 'element-plus'
import { Refresh, Search } from '@element-plus/icons-vue'
import { getFiscalFieldSnapshots, getFiscalYears } from '@/api'
import type {
  FiscalFieldSnapshotField,
  FiscalFieldSnapshotSubject,
  FiscalFieldSnapshots,
  FiscalSnapshotStage,
  FiscalYear,
} from '@/api/types'
import { formatDateTime, toDisplay } from '@/utils/format'
import { errorMessage } from '@/utils/errors'
import { useResourceRefresh } from '@/composables/useNotifications'

const props = defineProps<{ cid: string }>()

type Scope = 'COMPANY' | 'REGION'

interface SnapshotRow extends FiscalFieldSnapshotField {
  subjectId: number
  subjectName: string
}

const PAGE_SIZE = 50
const FIELD_TYPE_LABELS: Record<string, string> = {
  NUMBER: '数值',
  TEXT: '文本',
  BOOL: '布尔',
  REF: '引用',
  DATE: '日期',
  DICT: '字典',
  LIST: '列表',
}
const DATA_TABLE_LABELS: Record<string, string> = {
  ENTITY: '实体信息表',
  FINANCE: '财务报表',
  REGION: '区域字段',
}

const years = ref<FiscalYear[]>([])
const yearsLoading = ref(false)
const selectedYearId = ref<number | null>(null)
const stage = ref<FiscalSnapshotStage>('OPEN')
const scope = ref<Scope>('COMPANY')
const snapshot = ref<FiscalFieldSnapshots | null>(null)
const snapshotLoading = ref(false)
const subjectId = ref<number | null>(null)
const keyword = ref('')
const currentPage = ref(1)
let yearsRequest = 0
let snapshotRequest = 0

const sortedYears = computed(() =>
  [...years.value].sort((left, right) => right.year - left.year),
)
const scopeLabel = computed(() => (scope.value === 'COMPANY' ? '公司' : '区域'))
const subjectGroups = computed<FiscalFieldSnapshotSubject[]>(() =>
  scope.value === 'COMPANY'
    ? snapshot.value?.companies ?? []
    : snapshot.value?.regions ?? [],
)
const rows = computed<SnapshotRow[]>(() =>
  subjectGroups.value.flatMap((subject) =>
    subject.fields.map((field) => ({
      ...field,
      subjectId: subject.id,
      subjectName: subject.name,
    })),
  ),
)
const filteredRows = computed<SnapshotRow[]>(() => {
  const search = keyword.value.trim().toLowerCase()
  return rows.value.filter((row) => {
    if (subjectId.value !== null && row.subjectId !== subjectId.value) return false
    if (!search) return true
    return (
      row.name.toLowerCase().includes(search) ||
      row.key.toLowerCase().includes(search)
    )
  })
})
const totalPages = computed(() =>
  Math.max(1, Math.ceil(filteredRows.value.length / PAGE_SIZE)),
)
const pagedRows = computed(() => {
  const start = (currentPage.value - 1) * PAGE_SIZE
  return filteredRows.value.slice(start, start + PAGE_SIZE)
})
const emptyDescription = computed(() => {
  if (yearsLoading.value || snapshotLoading.value) return '加载中'
  if (!years.value.length) return '暂无财年'
  if (selectedYearId.value == null) return '请选择财年'
  if (!snapshot.value) return '暂无快照'
  if (!snapshot.value.companies.length && !snapshot.value.regions.length) {
    return `该财年暂无${stage.value === 'OPEN' ? '财年开始' : '财年结束'}快照`
  }
  if (!subjectGroups.value.length) {
    return scope.value === 'COMPANY'
      ? '该财年暂无公司字段快照'
      : '该财年暂无区域字段快照'
  }
  if (!filteredRows.value.length) return '没有匹配的字段'
  return '暂无数据'
})

function fieldTypeLabel(value: string): string {
  return FIELD_TYPE_LABELS[value] ?? value
}

function dataTableLabel(value: string): string {
  return DATA_TABLE_LABELS[value] ?? value
}

async function loadYears(): Promise<void> {
  const requestId = ++yearsRequest
  yearsLoading.value = true
  try {
    const data = await getFiscalYears(props.cid)
    if (requestId !== yearsRequest) return
    years.value = data
    const selectedStillExists = data.some((year) => year.id === selectedYearId.value)
    if (!selectedStillExists) {
      const openYear = data.find((year) => year.status === 'OPEN')
      const latestYear = [...data].sort((left, right) => right.year - left.year)[0]
      const chosen = openYear ?? latestYear ?? null
      selectedYearId.value = chosen?.id ?? null
      stage.value = chosen?.status === 'CLOSED' ? 'CLOSE' : 'OPEN'
      snapshot.value = null
      subjectId.value = null
      keyword.value = ''
      currentPage.value = 1
    }
    await loadSnapshot()
  } catch (error) {
    if (requestId === yearsRequest) {
      ElMessage.error(errorMessage(error, '加载财年失败'))
    }
  } finally {
    if (requestId === yearsRequest) yearsLoading.value = false
  }
}

async function loadSnapshot(): Promise<void> {
  if (selectedYearId.value == null) {
    snapshot.value = null
    return
  }
  const requestId = ++snapshotRequest
  snapshotLoading.value = true
  try {
    const data = await getFiscalFieldSnapshots(
      props.cid,
      selectedYearId.value,
      stage.value,
    )
    if (requestId !== snapshotRequest) return
    snapshot.value = data
  } catch (error) {
    if (requestId === snapshotRequest) {
      ElMessage.error(errorMessage(error, '加载快照失败'))
    }
  } finally {
    if (requestId === snapshotRequest) snapshotLoading.value = false
  }
}

function onSelectionChange(): void {
  snapshot.value = null
  subjectId.value = null
  keyword.value = ''
  currentPage.value = 1
  void loadSnapshot()
}

function refresh(): void {
  void loadYears()
}

watch(scope, () => {
  subjectId.value = null
  currentPage.value = 1
})
watch([subjectId, keyword], () => {
  currentPage.value = 1
})
watch(totalPages, (value) => {
  if (currentPage.value > value) currentPage.value = value
})
watch(
  () => props.cid,
  () => {
    snapshotRequest += 1
    snapshot.value = null
    selectedYearId.value = null
    subjectId.value = null
    keyword.value = ''
    currentPage.value = 1
    void loadYears()
  },
)

// 财年开关、补录执行/修改/回滚后，后端会广播 fiscal-snapshots，自动重拉当前快照。
useResourceRefresh(['fiscal-snapshots'], () => {
  void loadYears()
})

onMounted(loadYears)
</script>

<template>
  <div class="snapshot-page page">
    <PageHeader title="快照管理">
      <template #actions>
        <el-button
          :icon="Refresh"
          :loading="yearsLoading || snapshotLoading"
          @click="refresh"
        >
          刷新
        </el-button>
      </template>
    </PageHeader>

    <section class="panel snapshot-panel">
      <div class="panel-head">
        <div class="panel-heading">
          <h2 class="section-title">{{ scopeLabel }}字段快照</h2>
          <span class="count-tip value-num">共 {{ filteredRows.length }} 条</span>
        </div>
        <span v-if="snapshot?.capturedAt" class="capture-time">
          生成时间 {{ formatDateTime(snapshot.capturedAt) }}
        </span>
      </div>

      <el-form
        :inline="true"
        class="filter-bar query-toolbar"
        @submit.prevent
      >
        <el-form-item label="财年">
          <el-select
            v-model="selectedYearId"
            :loading="yearsLoading"
            placeholder="选择财年"
            style="width: 200px"
            @change="onSelectionChange"
          >
            <el-option
              v-for="year in sortedYears"
              :key="year.id"
              :label="`${year.year} 财年 · ${year.statusLabel}`"
              :value="year.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="阶段">
          <el-radio-group v-model="stage" @change="onSelectionChange">
            <el-radio-button value="OPEN">财年开始</el-radio-button>
            <el-radio-button value="CLOSE">财年结束</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="范围">
          <el-radio-group v-model="scope">
            <el-radio-button value="COMPANY">公司字段</el-radio-button>
            <el-radio-button value="REGION">区域字段</el-radio-button>
          </el-radio-group>
        </el-form-item>
        <el-form-item :label="scopeLabel">
          <el-select
            v-model="subjectId"
            filterable
            clearable
            :disabled="!subjectGroups.length"
            :placeholder="`全部${scopeLabel}`"
            style="width: 200px"
          >
            <el-option
              v-for="subject in subjectGroups"
              :key="subject.id"
              :label="subject.name"
              :value="subject.id"
            />
          </el-select>
        </el-form-item>
        <el-form-item label="字段">
          <el-input
            v-model="keyword"
            clearable
            :prefix-icon="Search"
            placeholder="名称或字段键"
            style="width: 200px"
          />
        </el-form-item>
      </el-form>

      <el-table
        v-loading="snapshotLoading"
        :data="pagedRows"
        border
        stripe
        style="width: 100%"
        size="small"
      >
        <template #empty>
          <el-empty :description="emptyDescription" :image-size="72" />
        </template>
        <el-table-column
          v-if="subjectId === null"
          prop="subjectName"
          :label="scopeLabel"
          min-width="160"
        />
        <el-table-column label="字段" min-width="180">
          <template #default="{ row }">
            <span class="field-name">{{ row.name }}</span>
            <el-tag
              v-if="row.fieldType"
              size="small"
              effect="plain"
              class="field-type-tag"
            >
              {{ fieldTypeLabel(row.fieldType) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="字段键" min-width="160">
          <template #default="{ row }">
            <span class="field-key">{{ row.key }}</span>
          </template>
        </el-table-column>
        <el-table-column v-if="scope === 'COMPANY'" label="数据表" width="120">
          <template #default="{ row }">
            {{ dataTableLabel(row.dataTable) }}
          </template>
        </el-table-column>
        <el-table-column label="快照值" min-width="240">
          <template #default="{ row }">
            <span class="snapshot-value">{{ toDisplay(row.value) }}</span>
          </template>
        </el-table-column>
      </el-table>

      <div v-if="totalPages > 1" class="pager">
        <el-pagination
          v-model:current-page="currentPage"
          :page-size="PAGE_SIZE"
          :total="filteredRows.length"
          layout="total, prev, pager, next"
          background
        />
      </div>
    </section>
  </div>
</template>

<style scoped lang="scss">
.snapshot-page {
  gap: 16px;
}

.snapshot-panel {
  padding: 18px 20px;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin: 0 -20px 14px;
  padding: 0 20px 12px;
  border-bottom: 1px solid var(--color-border);
}

.panel-heading {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}

.panel-heading .section-title {
  margin-bottom: 0;
}

.count-tip {
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
}

.capture-time {
  font-size: var(--font-xs);
  color: var(--color-text-tertiary);
}

.query-toolbar {
  padding: 12px 14px 2px;
  margin-bottom: 14px;
  background: var(--color-surface-2);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-sm);
}

.query-toolbar :deep(.el-form-item) {
  margin-bottom: 10px;
  margin-right: 12px;
}

.query-toolbar :deep(.el-form-item__label) {
  color: var(--color-text-secondary);
  font-size: var(--font-xs);
}

.field-name {
  font-weight: 500;
}

.field-type-tag {
  margin-left: 8px;
}

.field-key {
  font-family: "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
  color: var(--color-text-secondary);
  word-break: break-all;
}

.snapshot-value {
  white-space: pre-wrap;
  word-break: break-word;
}

.pager {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
</style>
