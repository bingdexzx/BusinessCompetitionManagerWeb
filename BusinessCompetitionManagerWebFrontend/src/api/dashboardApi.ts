// 仪表盘：布局来自比赛包 dashboard.json，组件绑定产业字段值，不支持自定义拖拽
import { http } from './client'

export interface DashboardBind {
  table: 'entity' | 'finance'
  fieldKey: string
  /** 兼容旧包。每个组件只取所属公司自身的最新值。 */
  aggregate?: 'sum' | 'latest' | 'average'
  max?: number
}

export interface DashboardComponent {
  id?: string
  type: 'number' | 'gauge' | 'table' | 'text'
  title: string
  zone?: string
  text?: string
  suffix?: string
  description?: string
  bind?: DashboardBind
}

export interface DashboardLayout {
  title: string
  /** 无专属组件时使用的通用公司模板 */
  components: DashboardComponent[]
  /** 产业键对应的公司模板，同一产业的各家公司独立渲染 */
  industries?: Record<string, { title?: string; components: DashboardComponent[] }>
  updatedAt: string
}

export function getDashboardLayout(cid: number | string): Promise<DashboardLayout> {
  return http.get<DashboardLayout>(`/competitions/${cid}/dashboard`)
}
