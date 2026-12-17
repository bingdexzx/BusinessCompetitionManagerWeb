import { http } from './client'
import type {
  AdminDevice,
  AuditLogItem,
  FieldLogCompanyOption,
  FieldLogPage,
  FieldLogQuery,
  NetworkLogPage,
  NetworkLogQuery,
} from './types'
import { downloadFile } from './download'

export function exportFieldLogsXlsx(
  cid: number | string,
  ids: number[] = [],
): Promise<Blob> {
  return downloadFile(`/competitions/${cid}/logs/fields/export`, {
    format: 'xlsx',
    ids,
  })
}

export function getNetworkLogs(query: NetworkLogQuery = {}): Promise<NetworkLogPage> {
  return http.get<NetworkLogPage>('/logs/network', { query: { ...query } })
}

export function exportNetworkLogs(ids?: number[]): Promise<{ items: unknown[] }> {
  return http.post<{ items: unknown[] }>('/logs/network/export', ids ? { ids } : {})
}

export function getAdminDevices(userId?: number): Promise<AdminDevice[]> {
  return http.get<AdminDevice[]>('/logs/devices', { query: { userId } })
}

export function getFieldLogs(
  cid: number | string,
  query: FieldLogQuery = {},
): Promise<FieldLogPage> {
  return http.get<FieldLogPage>(`/competitions/${cid}/logs/fields`, { query: { ...query } })
}

export function getFieldLogCompanyOptions(
  cid: number | string,
): Promise<FieldLogCompanyOption[]> {
  return http.get<FieldLogCompanyOption[]>(`/competitions/${cid}/logs/fields/companies`)
}

export function exportFieldLogs(
  cid: number | string,
  ids?: number[],
): Promise<{ items: unknown[] }> {
  return http.post<{ items: unknown[] }>(`/competitions/${cid}/logs/fields/export`, ids ? { ids } : {})
}

export function getAuditLogs(
  cid: number | string,
  query: {
    actorId?: number
    actor?: string
    action?: string
    target?: string
    from?: string
    to?: string
    limit?: number
  } = {},
): Promise<AuditLogItem[]> {
  return http.get<AuditLogItem[]>(`/competitions/${cid}/audit-logs`, { query: { ...query } })
}

