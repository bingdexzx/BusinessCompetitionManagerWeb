<template>
  <div class="dashboard page">
    <PageHeader
      :title="layout?.title || '仪表盘'"
      :hint="loaded && companies.length ? companyCount : ''"
    >
      <template #actions>
        <el-button :icon="Refresh" @click="load">刷新</el-button>
      </template>
    </PageHeader>
    <el-alert
      v-if="loadError"
      class="dashboard-error"
      type="error"
      :closable="false"
      show-icon
      :title="loadError"
    >
      <el-button size="small" @click="load">重试</el-button>
    </el-alert>
    <div v-if="!loaded" class="dash-skeleton">
      <div class="metric-grid">
        <div v-for="n in 4" :key="`sk-metric-${n}`" class="metric-card metric-skeleton">
          <div class="skeleton skeleton-line metric-skeleton-label"></div>
          <div class="skeleton metric-skeleton-value"></div>
        </div>
      </div>
      <div class="grid">
        <div v-for="n in 2" :key="`sk-panel-${n}`" class="panel comp-wide panel-skeleton">
          <div class="skeleton skeleton-line panel-skeleton-title"></div>
          <div class="skeleton skeleton-line"></div>
          <div class="skeleton skeleton-line"></div>
        </div>
      </div>
    </div>

    <template v-else-if="!loadError">
      <el-empty v-if="!companies.length" description="暂无可查看的公司" :image-size="72" />
      <el-empty
        v-else-if="!hasLayout"
        description="比赛包未提供可用的仪表盘布局"
        :image-size="72"
      />
      <template v-else>
        <el-tabs v-if="industryTabs.length > 1" v-model="activeTab" class="industry-tabs">
          <el-tab-pane label="全部公司" name="__all__" />
          <el-tab-pane
            v-for="tab in industryTabs"
            :key="tab.key"
            :name="tab.key"
            :label="tab.label"
          />
        </el-tabs>
        <CompanyDashboard
          v-for="company in pageCompanies"
          :key="company.id"
          :company="company"
          :industry="industryName(company.industryKey)"
          :components="componentsFor(layout, company)"
          :tables="tables[company.id]"
        />
        <el-pagination
          v-if="scopedCompanies.length > pageSize"
          v-model:current-page="page"
          :page-size="pageSize"
          :total="scopedCompanies.length"
          layout="prev, pager, next"
          :pager-count="5"
          class="company-pages"
        />
      </template>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import CompanyDashboard from '@/components/competition/CompanyDashboard.vue'
import PageHeader from '@/components/common/PageHeader.vue'
import * as api from '@/api'
import { getDashboardLayout } from '@/api/dashboardApi'
import type { DashboardComponent, DashboardLayout } from '@/api/dashboardApi'
import type { Company, CompanyTable } from '@/api/types'
import { errorMessage } from '@/utils/errors'
import { ElMessage } from 'element-plus'
import { Refresh } from '@element-plus/icons-vue'
import { subscribeCompetition, useResourceRefresh } from '@/composables/useNotifications'
import { useCatalog } from '@/composables/useCatalog'
const props = defineProps<{ cid: string }>()
// 产业键 → 中文名（仪表盘布局未给 title 时用它兜底）
const catalog = useCatalog(() => props.cid)
const industryLabel = catalog.industryLabel
const layout = ref<DashboardLayout | null>(null)
const companies = ref<Company[]>([])
const tables = ref<Record<number, Record<string, CompanyTable>>>({})
const loaded = ref(false)
const activeTab = ref('__all__')
const loadError = ref('')

const page = ref(1)
const pageSize = 12
function industryName(key: string) {
  return layout.value?.industries?.[key]?.title || industryLabel(key) || '未分配产业'
}

function componentsFor(current: DashboardLayout | null, company: Company): DashboardComponent[] {
  const specific = current?.industries?.[company.industryKey]?.components
  return specific?.length ? specific : (current?.components ?? [])
}

const industryTabs = computed(() =>
  [...new Set(companies.value.map((c) => c.industryKey))].map((key) => ({
    key,
    label: industryName(key),
  })),
)
const scopedCompanies = computed(() =>
  activeTab.value === '__all__'
    ? companies.value
    : companies.value.filter((c) => c.industryKey === activeTab.value),
)
const companyCount = computed(() => '共 ' + scopedCompanies.value.length + ' 家公司')
const hasLayout = computed(() => companies.value.some((c) => componentsFor(layout.value, c).length))
const pageCompanies = computed(() =>
  scopedCompanies.value.slice((page.value - 1) * pageSize, page.value * pageSize),
)
watch(activeTab, () => {
  page.value = 1
})
watch(scopedCompanies, (rows) => {
  page.value = Math.min(page.value, Math.ceil(rows.length / pageSize) || 1)
})

// 请求竞态防护：切比赛/快速刷新时旧响应后到不得覆盖新数据
let loadEpoch = 0
async function load(): Promise<void> {
  const epoch = ++loadEpoch
  loadError.value = ''
  try {
    const [layoutData, companyList] = await Promise.all([
      getDashboardLayout(props.cid),
      api.getCompanies(props.cid),
    ])
    if (epoch !== loadEpoch) return

    // 只请求可见公司实际用到的表，每种表一次批量请求。
    const needed = new Set<'entity' | 'finance'>()
    for (const company of companyList) {
      for (const comp of componentsFor(layoutData, company)) {
        if (comp.bind) needed.add(comp.bind.table)
      }
    }
    const results = await Promise.all(
      [...needed].map(async (table) => ({
        table,
        items: await api.getCompaniesTables(props.cid, table),
      })),
    )
    if (epoch !== loadEpoch) return
    const byCompany: Record<number, Record<string, CompanyTable>> = {}
    for (const { table, items } of results) {
      for (const item of items) {
        const per = (byCompany[item.company.id] ??= {})
        per[table] = item
      }
    }
    layout.value = layoutData
    companies.value = companyList
    if (!companyList.some((c) => c.industryKey === activeTab.value)) activeTab.value = '__all__'
    tables.value = byCompany
  } catch (e) {
    if (epoch !== loadEpoch) return
    companies.value = []
    tables.value = {}
    loadError.value = errorMessage(e, '仪表盘加载失败')
    ElMessage.error(loadError.value)
  } finally {
    if (epoch === loadEpoch) loaded.value = true
  }
}
watch(
  () => props.cid,
  () => {
    if (props.cid) subscribeCompetition(props.cid)
    activeTab.value = '__all__'
    page.value = 1
    layout.value = null
    companies.value = []
    tables.value = {}
    loaded.value = false
    void load()
  },
  { immediate: true },
)
useResourceRefresh(
  [
    'contracts',
    'companies',
    'fiscal-years',
    'basedata',
    'regions',
    'packages',
    'dashboard',
    'members',
    'permissions',
    'teams',
  ],
  load,
)
</script>
<style scoped>
.dashboard {
  min-width: 0;
}
.dashboard-error {
  margin-bottom: 16px;
}
.industry-tabs {
  margin-bottom: 8px;
}
.company-pages {
  margin-top: 24px;
  justify-content: center;
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr));
  gap: 16px;
}
.dash-skeleton {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.metric-skeleton {
  min-height: 118px;
}
.metric-skeleton-label {
  width: 46%;
}
.metric-skeleton-value {
  height: 28px;
  width: 62%;
}
.panel-skeleton {
  padding: 20px;
  min-height: 128px;
}
.panel-skeleton .panel-skeleton-title {
  width: 34%;
  height: 16px;
  margin-bottom: 16px;
}
</style>
