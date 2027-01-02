import { http } from './client'
import type {
  Contract,
  ContractEffect,
  ContractLedger,
  ContractListPage,
  CreateContractPayload,
  PluginDryRunResult,
} from './types'

// 服务端分页 + 薄字段；2000+ 合同不可整表拉取
export function getContracts(
  cid: number | string,
  params: { page?: number; pageSize?: number; status?: string; q?: string } = {},
): Promise<ContractListPage> {
  return http.get<ContractListPage>(`/competitions/${cid}/contracts`, {
    query: { page: params.page, pageSize: params.pageSize, status: params.status, q: params.q },
  })
}

export function createContract(
  cid: number | string,
  payload: CreateContractPayload,
): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts`, payload)
}

export function getContract(cid: number | string, id: number): Promise<Contract> {
  return http.get<Contract>(`/competitions/${cid}/contracts/${id}`)
}

export function submitContract(cid: number | string, id: number, actionVersion: string): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/submit`, { actionVersion })
}

export function confirmContract(cid: number | string, id: number, actionVersion: string): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/confirm`, { actionVersion })
}

export function getContractEffects(cid: number | string, id: number): Promise<ContractEffect[]> {
  return http.get<ContractEffect[]>(`/competitions/${cid}/contracts/${id}/effects`)
}

// 该合同触及字段的全链：当时值（审计）+ 重演值（自动同步）
export function getContractLedger(cid: number | string, id: number): Promise<ContractLedger> {
  return http.get<ContractLedger>(`/competitions/${cid}/contracts/${id}/ledger`)
}

export function requestContractModify(
  cid: number | string,
  id: number,
  reason: string,
  actionVersion: string,
): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/request-modify`, { reason, actionVersion })
}

export function terminateContract(
  cid: number | string,
  id: number,
  actionVersion: string,
  reason: string,
  impactVersion?: string, confirmNegative = false,
): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/terminate`, { reason, actionVersion, impactVersion, confirmNegative })
}

export function withdrawContractRequest(cid: string, id: number, actionVersion: string) {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/withdraw`, { actionVersion })
}

export function reviewTermination(
  cid: string, id: number, actionVersion: string, action: 'approve' | 'reject', note?: string, impactVersion?: string, confirmNegative = false,
) {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/terminate/review`, {
    actionVersion, action, note, impactVersion, confirmNegative,
  })
}

export function rejectContract(
  cid: number | string,
  id: number,
  actionVersion: string,
  reason?: string,
): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/reject`, { reason, actionVersion })
}

export function updateContractDraft(
  cid: number | string,
  id: number,
  payload: { actionVersion: string; inputs?: Record<string, unknown>; parties?: unknown[]; name?: string },
): Promise<Contract> {
  return http.patch<Contract>(`/competitions/${cid}/contracts/${id}`, payload)
}

export function reviewContractModify(
  cid: number | string,
  id: number,
  actionVersion: string,
  action: 'approve' | 'reject',
  note?: string,
): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/modify/review`, {
    actionVersion,
    action,
    note,
  })
}

export function submitContractChanges(
  cid: number | string,
  id: number,
  payload: { actionVersion: string; inputs?: Record<string, unknown>; parties?: Array<{ role: string; companyId: number }> },
): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/modify/submit`, payload)
}

export function reviewBackfill(
  cid: number | string,
  id: number,
  actionVersion: string,
  action: 'approve' | 'reject',
  note?: string,
): Promise<Contract> {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/backfill/review`, {
    actionVersion,
    action,
    note,
  })
}

export function dryRunContractPlugin(
  cid: number | string,
  key: string,
  payload: { inputs?: Record<string, unknown>; companyIds?: number[] } = {},
): Promise<PluginDryRunResult> {
  return http.post<PluginDryRunResult>(
    `/competitions/${cid}/contracts/plugins/${encodeURIComponent(key)}/dry-run`,
    payload,
  )
}

export function deleteContract(cid: number | string, id: number, actionVersion: string) {
  return http.delete<{ ok: boolean; id: number }>(`/competitions/${cid}/contracts/${id}`, { query: { actionVersion } })
}

export function returnContractToDraft(cid: number | string, id: number, actionVersion: string) {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/return-to-draft`, { actionVersion })
}

export function retryContractExecution(cid: number | string, id: number, actionVersion: string) {
  return http.post<Contract>(`/competitions/${cid}/contracts/${id}/retry-execute`, { actionVersion })
}

export interface TerminationPreview {
  negativeImpact: boolean
  impactVersion: string
  actionVersion: string
  partial: boolean
  changes: {
    kind: string
    targetId: number
    name: string
    fiscalYear: number | null
    field: string
    before: unknown
    after: unknown
  }[]
}

export function getTerminationPreview(cid: string, id: number) {
  return http.get<TerminationPreview>(`/competitions/${cid}/contracts/${id}/terminate`)
}
