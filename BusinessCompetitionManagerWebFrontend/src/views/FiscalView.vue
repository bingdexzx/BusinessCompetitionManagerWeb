<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import PageHeader from '@/components/common/PageHeader.vue'
import MobileCards from '@/components/common/MobileCards.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'
import { notify, dialogs } from '@/utils/feedback'
import { createJob, getFiscalYears, waitJob } from '@/api'
import { loadFiscalYears } from '@/composables/useFiscalYears'
import type { FiscalYear } from '@/api/types'
import { useCountUp } from '@/composables/useMotion'
import { useResourceRefresh } from '@/composables/useNotifications'
import { formatDateTime } from '@/utils/format'
import { useAuthStore } from '@/stores/auth'
import type { TagType } from '@/utils/status'

const props = defineProps<{ cid: string }>()
const auth = useAuthStore()

// 财年状态展示映射
const STATUS_META: Record<string, { label: string; type: TagType }> = {
  OPEN: { label: '开启中', type: 'success' },
  CLOSED: { label: '已结束', type: 'info' },
  BACKFILL: { label: '补录', type: 'warning' },
}

function statusMeta(status: string): { label: string; type: TagType } {
  return STATUS_META[status] ?? { label: status, type: 'info' }
}

// ---------- 权限：系统超级管理员 / 本比赛超级管理员 ----------
const canManage = computed(() => auth.isSuperuser)

// ---------- 财年列表 ----------
const years = ref<FiscalYear[]>([])
const { isPhone } = useBreakpoint()

const mobileColumns = [
  { label: '状态', slot: 'status' },
  { label: '开启时间', formatter: (row: FiscalYear) => formatDateTime(row.openedAt) },
  { label: '结束时间', formatter: (row: FiscalYear) => formatDateTime(row.closedAt) },
]
const loading = ref(false)
const acting = ref(false)

async function loadYears(force = false): Promise<void> {
  loading.value = true
  try {
    years.value = await loadFiscalYears(props.cid, { force })
  } catch (e) {
    notify.error(e, '加载失败')
  } finally {
    loading.value = false
  }
}

// ---------- 关键数字（顶部指标卡，数值变化时滚动落位） ----------
const yearTotal = computed(() => years.value.length)
const openTotal = computed(() => years.value.filter((y) => y.status === 'OPEN').length)
const closedTotal = computed(() => years.value.filter((y) => y.status === 'CLOSED').length)
const yearTotalShown = useCountUp(yearTotal)
const openTotalShown = useCountUp(openTotal)
const closedTotalShown = useCountUp(closedTotal)

// ---------- 开启 / 结束财年 ----------
/** 开启/结束财年都走后台任务：定时器执行、整表备份耗时较长，避免阻塞请求 */
async function runFiscalJob(kind: 'FISCAL_OPEN' | 'FISCAL_CLOSE', success: string): Promise<void> {
  acting.value = true
  try {
    const job = await createJob(props.cid, kind)
    const finalJob = await waitJob(props.cid, job.id)
    if (finalJob.status === 'FAILED') {
      notify.error(finalJob.error || '执行失败')
      return
    }
    notify.success(success)
    await loadYears(true)
  } catch (e) {
    notify.error(e, '操作失败')
  } finally {
    acting.value = false
  }
}

async function handleOpen(): Promise<void> {
  await runFiscalJob('FISCAL_OPEN', '财年已开启')
}

async function handleClose(): Promise<void> {
  if (acting.value) return
  const cid = props.cid
  acting.value = true
  try {
    const current = (await getFiscalYears(cid)).find((year) => year.status === 'OPEN')
    if (cid !== props.cid) return
    if (!current) {
      notify.warning('当前没有开放财年')
      return
    }
    const count = current.pendingContractCount
    const warning = count
      ? `还有 ${count} 份普通合同待签。关账后无法继续签署，需在新财年重新创建或申请补录。`
      : ''
    await dialogs.confirm(
      `${warning}确定结束第 ${current.year} 财年？系统将备份公司字段并触发财年末定时器。`,
      '结束财年',
      { type: 'warning', confirmButtonText: '结束财年', cancelButtonText: '取消' },
    )
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') notify.error(error, '核对待签合同失败')
    return
  } finally {
    acting.value = false
  }
  if (props.cid !== cid) return
  await runFiscalJob('FISCAL_CLOSE', '财年已结束，已自动备份')
}

// 资源变更广播（400ms 去抖合并）：财年/合同/公司写操作后自动刷新财年列表
useResourceRefresh(['fiscal-years', 'contracts', 'companies'], async () => {
  await loadYears(true)
})

// ---------- 初始化 ----------
onMounted(() => void loadYears())
watch(() => props.cid, () => void loadYears())
</script>

<template>
  <div class="fiscal-page page">
    <PageHeader title="财年管理">
      <template v-if="canManage" #actions>
        <el-button type="primary" :loading="acting" @click="handleOpen">开启财年</el-button>
        <el-button type="danger" :loading="acting" @click="handleClose">结束财年</el-button>
      </template>
    </PageHeader>

    <!-- 关键数字：财年 / 状态 -->
    <div class="metric-grid anim-fade-in-up" :class="{ 'metrics-loading': loading && !years.length }">
      <div class="metric-card">
        <div class="metric-label">财年总数</div>
        <div class="metric-value">{{ yearTotalShown }}<span class="metric-unit">个</span></div>
      </div>
      <div class="metric-card">
        <div class="metric-label">开启中</div>
        <div class="metric-value">{{ openTotalShown }}<span class="metric-unit">个</span></div>
      </div>
      <div class="metric-card">
        <div class="metric-label">已结束</div>
        <div class="metric-value">{{ closedTotalShown }}<span class="metric-unit">个</span></div>
      </div>
    </div>

    <!-- 财年列表 -->
    <el-card shadow="never">
      <h2 class="section-title">财年一览</h2>
      <el-table
        v-if="!isPhone"
        v-loading="loading"
        :data="years"
        row-key="id"
        border
        stripe
        style="width: 100%"
       size="small">
        <template #empty>
          <el-empty description="暂无财年"  :image-size="72" />
        </template>
        <el-table-column label="财年" width="120" align="center">
          <template #default="{ row }">
            <b class="fy-year value-num">{{ row.year }}</b>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="120" align="center">
          <template #default="{ row }">
            <el-tag :type="statusMeta(row.status).type">
              {{ row.statusLabel || statusMeta(row.status).label }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="开启时间" min-width="170">
          <template #default="{ row }">
            <span class="value-num">{{ formatDateTime(row.openedAt) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="结束时间" min-width="170">
          <template #default="{ row }">
            <span class="value-num">{{ formatDateTime(row.closedAt) }}</span>
          </template>
        </el-table-column>
      </el-table>
      <MobileCards
        v-else
        :data="years"
        :columns="mobileColumns"
        :loading="loading"
        :row-key="(row: FiscalYear) => row.id"
        :title-formatter="(row: FiscalYear) => `FY${row.year}`"
        empty-text="暂无财年"
      >
        <template #status="{ row }">
          <el-tag :type="statusMeta(row.status).type">
            {{ row.statusLabel || statusMeta(row.status).label }}
          </el-tag>
        </template>
      </MobileCards>
    </el-card>
  </div>
</template>

<style scoped lang="scss">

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

.backfill-alert {
  margin-bottom: 0;
}

.section-title {
  margin-bottom: 14px;
}

.fy-year {
  font-size: var(--font-lg);
  color: var(--color-text-primary);
}
</style>
