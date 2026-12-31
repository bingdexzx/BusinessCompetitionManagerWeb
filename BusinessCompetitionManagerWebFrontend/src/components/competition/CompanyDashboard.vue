<template>
  <article class="company-dashboard" :aria-label="company.name">
    <header class="company-heading">
      <h2>{{ company.name }}</h2>
      <span v-if="industry" class="industry">{{ industry }}</span>
    </header>
    <el-empty v-if="!sections.length" description="该公司暂无可用的仪表盘布局" :image-size="72" />
    <section v-for="section in sections" :key="section.key" class="dash-section">
      <div v-if="section.metrics.length" class="metric-grid anim-stagger">
        <div
          v-for="{ comp, value } in section.metrics"
          :key="comp.id || comp.title"
          class="metric-card"
          :class="{ 'metric-card--gauge': comp.type === 'gauge' }"
        >
          <div class="metric-label">{{ comp.title }}</div>
          <div v-if="comp.type === 'gauge'" class="gauge-body">
            <div class="metric-value">
              <MetricValue
                :value="value"
                :precision="precisionOf(comp, value)"
                :suffix="comp.suffix || ''"
              />
            </div>
            <el-progress
              v-if="value !== null"
              class="metric-gauge"
              type="dashboard"
              :percentage="gaugePercent(comp, value)"
              :stroke-width="8"
              :width="92"
            />
          </div>
          <div v-else class="metric-value">
            <MetricValue
              :value="value"
              :precision="precisionOf(comp, value)"
              :suffix="comp.suffix || ''"
            />
          </div>
          <div v-if="comp.description" class="metric-note">{{ comp.description }}</div>
        </div>
      </div>

      <div v-if="section.panels.length" class="panels">
        <div v-for="{ comp, rows } in section.panels" :key="comp.id || comp.title" class="panel">
          <h3>{{ comp.title }}</h3>
          <div v-if="comp.type === 'text'" class="text-body">{{ comp.text }}</div>
          <dl v-else-if="rows.length">
            <div v-for="row in rows" :key="row.label" class="field-row">
              <dt>{{ row.label }}</dt>
              <dd>{{ row.value }}</dd>
            </div>
          </dl>
          <span v-else class="text-body">暂无明细</span>
          <div v-if="comp.description" class="metric-note">{{ comp.description }}</div>
        </div>
      </div>
    </section>
  </article>
</template>

<script setup lang="ts">
import { computed, defineComponent, h, watch, type PropType } from 'vue'
import type { DashboardComponent } from '@/api/dashboardApi'
import type { Company, CompanyField, CompanyTable } from '@/api/types'
import { useCountUp, useFlash } from '@/composables/useMotion'

const props = defineProps<{
  company: Company
  industry: string
  components: DashboardComponent[]
  tables?: Record<string, CompanyTable>
}>()

// dashboard.json 动态给组件，需按组件各建滚动/闪烁实例
const MetricValue = defineComponent({
  name: 'DashboardMetricValue',
  props: {
    value: { type: Number as PropType<number | null>, default: null },
    precision: { type: Number, default: 0 },
    suffix: { type: String, default: '' },
  },
  setup(props) {
    const shown = useCountUp(
      computed(() => props.value),
      {
        // 内部统一 2 位滚动，避免整数/小数切换时刻度不一致
        precision: 2,
      },
    )
    const { flashing, flash } = useFlash(900)
    watch(
      () => props.value,
      (next, prev) => {
        // 首次填充不算实时更新，仅数值变化才闪
        if (typeof next === 'number' && typeof prev === 'number' && next !== prev) flash()
      },
    )
    return () => {
      const hasValue = typeof props.value === 'number' && Number.isFinite(props.value)
      return h(
        'span',
        { class: { 'flash-updated': flashing.value } },
        hasValue
          ? [
              shown.value.toFixed(props.precision),
              props.suffix ? h('span', { class: 'metric-unit' }, props.suffix) : null,
            ]
          : '—',
      )
    }
  },
})

// 每张看板只接收一家公司的表。旧包的 sum / average 也不会把其他公司的值带入。
function latest(field: CompanyField | undefined): unknown {
  const values = field?.values ?? {}
  const ids = Object.keys(values).filter((key) => /^\d+$/.test(key))
  if (!ids.length) return values.null ?? values['']
  return values[ids.reduce((a, b) => (Number(a) > Number(b) ? a : b))]
}

function numeric(raw: unknown): number | null {
  if (typeof raw !== 'number' && !(typeof raw === 'string' && raw.trim())) return null
  const value = Number(raw)
  return Number.isFinite(value) ? value : null
}

function precisionOf(comp: DashboardComponent, value: number | null): number {
  if (/[元¥￥]/.test(comp.suffix ?? '')) return 2
  return value === null || Number.isInteger(value) ? 0 : 2
}

function gaugePercent(comp: DashboardComponent, value: number): number {
  return Math.max(0, Math.min(100, Math.round((value * 100) / (comp.bind?.max || 100))))
}

function tableRows(raw: unknown, comp: DashboardComponent) {
  const format = (value: unknown): string => {
    if (value == null || value === '') return '—'
    if (typeof value === 'number') return Number(value.toFixed(6)) + (comp.suffix ?? '')
    if (typeof value === 'boolean') return value ? '是' : '否'
    if (typeof value === 'object') return JSON.stringify(value)
    return String(value)
  }
  if (raw && typeof raw === 'object') {
    return Object.entries(raw).map(([key, value]) => ({
      label: Array.isArray(raw) ? String(Number(key) + 1) : key,
      value: format(value),
    }))
  }
  return [{ label: props.company.name, value: format(raw) }]
}

const sections = computed(() => {
  const items = props.components.map((comp) => {
    const bind = comp.bind
    const field = bind && props.tables?.[bind.table]?.fields.find((f) => f.key === bind.fieldKey)
    const raw = latest(field)
    return { comp, value: numeric(raw), rows: comp.type === 'table' ? tableRows(raw, comp) : [] }
  })
  return ['top', 'bottom']
    .map((key) => {
      const group = items.filter(({ comp }) => (comp.zone || 'top') === key)
      return {
        key,
        metrics: group.filter(({ comp }) => comp.type === 'number' || comp.type === 'gauge'),
        panels: group.filter(({ comp }) => comp.type === 'table' || comp.type === 'text'),
      }
    })
    .filter((section) => section.metrics.length || section.panels.length)
})
</script>

<style scoped>
.company-dashboard {
  min-width: 0;
  container-type: inline-size;
}
.company-dashboard + .company-dashboard {
  border-top: 1px solid var(--color-border);
  margin-top: 26px;
  padding-top: 24px;
}
.company-heading {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
h2,
h3,
dl,
dd {
  margin: 0;
  overflow-wrap: anywhere;
}
h2 {
  font-size: var(--font-xl);
  line-height: 1.4;
}
.industry {
  padding: 3px 9px;
  background: var(--color-surface-2);
  color: var(--color-text-secondary);
  font-size: var(--font-xs);
  border-radius: var(--radius-sm);
}
.metric-grid {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}
.metric-value {
  font-size: clamp(18px, 2.2cqi, 26px);
}
@container (max-width: 890px) {
  .metric-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@container (max-width: 430px) {
  .metric-grid {
    grid-template-columns: 1fr;
  }
}
.panels {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(260px, 100%), 1fr));
  gap: 16px;
}
.panel {
  padding: 14px 18px;
  min-width: 0;
}
h3 {
  font-size: var(--font-sm);
  margin-bottom: 8px;
}
dl {
  max-height: 184px;
  overflow: auto;
}
.field-row {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  font-size: var(--font-sm);
  padding: 6px 0;
}
.field-row + .field-row {
  border-top: 1px solid var(--color-border);
}
dt,
.text-body {
  color: var(--color-text-secondary);
  overflow-wrap: anywhere;
  font-size: var(--font-sm);
}
dd {
  font-variant-numeric: tabular-nums;
  text-align: right;
}
.dash-section {
  display: flex;
  flex-direction: column;
  gap: 16px;
  margin-bottom: 20px;
}
.dash-section:last-of-type {
  margin-bottom: 0;
}
/* 动画结束后交还 transform，保留悬停轻抬 */
.metric-grid > .metric-card,
.panels > * {
  animation-fill-mode: backwards;
}
.metric-card {
  min-width: 0;
}
.metric-card--gauge {
  display: flex;
  flex-direction: column;
}
.gauge-body {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 4px;
}
.metric-gauge {
  margin: 0;
}
.metric-card--gauge .metric-value {
  margin-top: 0;
}
/* 表盘默认蓝与全局品牌色不一致，需覆盖 */
.metric-gauge :deep(.el-progress-circle__path) {
  stroke: var(--color-primary);
}
.metric-note {
  margin-top: 6px;
  font-size: var(--font-xs);
  line-height: 1.6;
  color: var(--color-text-tertiary);
}
.metric-value :deep(.flash-updated) {
  display: inline-block;
  padding: 0 4px;
  margin: 0 -4px;
  border-radius: var(--radius-xs);
}
</style>
