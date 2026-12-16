<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import PageHeader from '@/components/common/PageHeader.vue'
import MobileCards from '@/components/common/MobileCards.vue'
import { useBreakpoint } from '@/composables/useBreakpoint'
import { ElMessage, ElMessageBox } from 'element-plus'
import { createJob, waitJob } from '@/api'
import { loadFiscalYears } from '@/composables/useFiscalYears'
import type { FiscalYear } from '@/api/types'
import { useCountUp } from '@/composables/useMotion'
import { useResourceRefresh } from '@/composables/useNotifications'
import { formatDateTime } from '@/utils/format'
import { useAuthStore } from '@/stores/auth'
import { errorMessage } from '@/utils/errors'

const props = defineProps<{ cid: string }>()
const auth = useAuthStore()

type TagType = 'primary' | 'success' | 'warning' | 'info' | 'danger'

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
    ElMessage.error(errorMessage(e, '加载失败'))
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
      ElMessage.error(finalJob.error || '执行失败')
      return
    }
    ElMessage.success(success)
    await loadYears(true)
  } catch (e) {
    ElMessage.error(errorMessage(e, '操作失败'))
  } finally {
    acting.value = false
  }
}

async function handleOpen(): Promise<void> {
  await runFiscalJob('FISCAL_OPEN', '财年已开启')
}

async function handleClose(): Promise<void> {
  try {
    await ElMessageBox.confirm(
      '确定结束当前财年？将自动备份各公司字段数据表（实体信息表 + 财务报表），并触发财年末定时器。',
      '结束财年',
      { type: 'warning', confirmButtonText: '结束财年', cancelButtonText: '取消' },
    )
  } catch {
    return // 用户取消
  }
  await runFiscalJob('FISCAL_CLOSE', '财年已结束，已自动备份')
}

// 资源变更广播（400ms 去抖合并）：财年/合同/公司写操作后自动刷新财年列表
useResourceRefresh(['fiscal-years', 'contracts', 'companies'], () => {
  void loadYears(true)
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
.fiscal-page {
  display: flex;
  flex-direction: column;
  gap: 16px;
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
