import { http } from './client'
import type {
  FiscalFieldSnapshots,
  FiscalSnapshotStage,
  FiscalYear,
  FiscalYearBackup,
} from './types'

export function getFiscalYears(cid: number | string): Promise<FiscalYear[]> {
  return http.get<FiscalYear[]>(`/competitions/${cid}/fiscal-years`)
}

export function getFiscalYearBackups(
  cid: number | string,
  fiscalYearId: number,
): Promise<FiscalYearBackup[]> {
  return http.get<FiscalYearBackup[]>(`/competitions/${cid}/fiscal-years/${fiscalYearId}/backups`)
}

export function getFiscalFieldSnapshots(
  cid: number | string,
  fiscalYearId: number,
  stage: FiscalSnapshotStage,
): Promise<FiscalFieldSnapshots> {
  return http.get<FiscalFieldSnapshots>(
    `/competitions/${cid}/fiscal-years/${fiscalYearId}/field-snapshots`,
    { query: { stage } },
  )
}
