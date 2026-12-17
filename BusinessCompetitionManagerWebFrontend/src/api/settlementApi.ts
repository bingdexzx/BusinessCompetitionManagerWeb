import { http } from './client'
import type {
  AwardCandidate,
  AwardGrant,
  AwardGrantPayload,
  AwardGrantResult,
  ScoringConfig,
  SettlementConfigPayload,
  SettlementPreview,
  SettlementResult,
} from './types'
import { downloadFile } from './download'

export function getSettlementConfig(cid: number | string): Promise<ScoringConfig> {
  return http.get<ScoringConfig>(`/competitions/${cid}/settlement/config`)
}

// 新增配置项：评分准则 { kind:'criterion', name, fieldKey, aggregation, direction, weight }；奖项定义 { kind:'award', awardKind:'INDIVIDUAL'|'COLLECTIVE', ... }
export function createSettlementConfigItem(
  cid: number | string,
  payload: SettlementConfigPayload,
): Promise<{ id: number }> {
  return http.post<{ id: number }>(`/competitions/${cid}/settlement/config`, payload)
}

// 删除奖项定义会一并撤销其已发放记录
export function deleteSettlementConfigItem(
  cid: number | string,
  kind: 'criterion' | 'award',
  id: number,
): Promise<{ ok: boolean }> {
  return http.delete<{ ok: boolean }>(`/competitions/${cid}/settlement/config/${kind}/${id}`)
}

export const deleteScoringItem = deleteSettlementConfigItem

export function previewSettlement(cid: number | string): Promise<SettlementPreview> {
  return http.post<SettlementPreview>(`/competitions/${cid}/settlement/preview`, {})
}

export function exportSettlement(cid: number | string): Promise<Blob> {
  return downloadFile(`/competitions/${cid}/settlement/export`)
}

export function getSettlementResult(cid: number | string): Promise<SettlementResult> {
  return http.get<SettlementResult>(`/competitions/${cid}/settlement/result`)
}

export function getAwardCandidates(
  cid: number | string,
  q?: string,
): Promise<AwardCandidate[]> {
  return http.get<AwardCandidate[]>(`/competitions/${cid}/settlement/candidates`, {
    query: { q },
  })
}

export function getAwardGrants(cid: number | string): Promise<AwardGrant[]> {
  return http.get<AwardGrant[]>(`/competitions/${cid}/awards/grants`)
}

// 个人奖 { awardId, userId }；集体奖 { awardId, companyId, note? }
export function createAwardGrant(
  cid: number | string,
  payload: AwardGrantPayload,
): Promise<AwardGrantResult> {
  return http.post<AwardGrantResult>(`/competitions/${cid}/awards/grants`, payload)
}

// removed = 回收的个人获奖记录条数
export function deleteAwardGrant(
  cid: number | string,
  id: number,
): Promise<{ ok: boolean; removed: number }> {
  return http.delete<{ ok: boolean; removed: number }>(`/competitions/${cid}/awards/grants/${id}`)
}
