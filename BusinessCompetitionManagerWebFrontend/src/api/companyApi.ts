import { http } from './client'
import type {
  Company,
  CompanyTable,
} from './types'

export function getCompanies(
  cid: number | string,
  options: { all?: boolean } = {},
): Promise<Company[]> {
  // all=1：管理员/ 超级管理员在「创建合同」时可选全部公司
  return http.get<Company[]>(`/competitions/${cid}/companies${options.all ? '?all=1' : ''}`)
}

/** 已分配公司：组队完成并分配公司后才出现（teamId 非空） */
export function getAssignedCompanies(cid: number | string): Promise<Company[]> {
  return http.get<Company[]>(`/competitions/${cid}/companies`, { query: { assigned: 1 } })
}

export function getCompanyTable(
  cid: number | string,
  companyId: number,
  table: 'entity' | 'finance',
): Promise<CompanyTable> {
  return http.get<CompanyTable>(`/competitions/${cid}/companies/${companyId}/tables/${table}`)
}

/** 批量公司数据表：一次返回当前用户可见的全部公司的某张表（仪表盘等聚合页用） */
export async function getCompaniesTables(
  cid: number | string,
  table: 'entity' | 'finance',
): Promise<CompanyTable[]> {
  const res = await http.get<{ table?: string; items?: CompanyTable[] }>(
    `/competitions/${cid}/companies/tables/${table}`,
  )
  return res?.items ?? []
}

/** 手工修改公司字段值（超级管理员；后端写入字段日志；公司有合同修改中时会拒绝） */
export function updateCompanyField(
  cid: number | string,
  companyId: number,
  payload: {
    fieldKey: string
    value: unknown
    fiscalYearId?: number | null
    /** 乐观锁：带上拿到的版本，服务端并发冲突时返回 409 */
    expectedVersion?: number
  },
): Promise<{ fieldKey: string; value: unknown; version: number }> {
  return http.patch(`/competitions/${cid}/companies/${companyId}/fields`, payload)
}
