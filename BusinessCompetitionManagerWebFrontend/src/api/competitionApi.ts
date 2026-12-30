import { http } from './client'
import type {
  AssignMemberPayload,
  BackgroundJob,
  BasedataPage,
  BasedataTable,
  Competition,
  CompetitionMember,
  CompetitionMetaPayload,
  CompetitionPermissionConfig,
  CompetitionStatusEvent,
  ContractType,
  CreateCompetitionPayload,
  CreateFirmPayload,
  CreateInvitePayload,
  CreateTeamPayload,
  Firm,
  IndustryFieldMeta,
  IndustryOption,
  InviteCode,
  InviteRedeemResult,
  PackageChangeRequest,
  PackageChangeSubmitResult,
  PackageRecord,
  PluginKind,
  PluginRecord,
  Team,
  TeamJoinCode,
  UpdateMemberPayload,
} from './types'

export function getFirms(q?: string): Promise<Firm[]> {
  // 公开接口但 optionalAuth：已登录带 token 计入本人额度；匿名则共用按 IP 额度，几处搜索易 429
  return http.get<Firm[]>('/firms', { query: { q }, optionalAuth: true })
}

export function createFirm(payload: CreateFirmPayload): Promise<Firm> {
  return http.post<Firm>('/firms', payload)
}

export function updateFirm(
  id: number,
  payload: Partial<CreateFirmPayload>,
): Promise<Firm> {
  return http.patch<Firm>(`/firms/${id}`, payload)
}

export function deleteFirm(id: number): Promise<{ ok: boolean }> {
  return http.delete<{ ok: boolean }>(`/firms/${id}`)
}

export function getCompetitions(): Promise<Competition[]> {
  return http.get<Competition[]>('/competitions')
}

export function getCompetition(id: number | string): Promise<Competition> {
  return http.get<Competition>(`/competitions/${id}`)
}

export function createCompetition(payload: CreateCompetitionPayload): Promise<Competition> {
  return http.post<Competition>('/competitions', payload)
}

export function updateCompetitionMeta(
  id: number | string,
  payload: CompetitionMetaPayload,
): Promise<Competition> {
  return http.patch<Competition>(`/competitions/${id}/meta`, payload)
}

export function transitionCompetition(id: number | string, target: string): Promise<Competition> {
  return http.post<Competition>(`/competitions/${id}/transition`, { target })
}

export function getRollbackSummary(id: number | string) {
  return http.get<{
    companies: number
    contracts: number
    effects: number
    fiscalYears: number
    settlements: number
    grants: number
  }>(`/competitions/${id}/rollback`)
}

export function rollbackCompetition(
  id: number | string,
  target: string,
  note = '',
): Promise<Competition> {
  return http.post<Competition>(`/competitions/${id}/rollback`, { target, note })
}

export function cancelCompetition(id: number | string, note = ''): Promise<Competition> {
  return http.post<Competition>(`/competitions/${id}/cancel`, { note })
}

export function getCompetitionStatusEvents(
  id: number | string,
): Promise<CompetitionStatusEvent[]> {
  return http.get<CompetitionStatusEvent[]>(`/competitions/${id}/status-events`)
}

export function getCompetitionMembers(id: number | string): Promise<CompetitionMember[]> {
  return http.get<CompetitionMember[]>(`/competitions/${id}/members`)
}

export function assignCompetitionMember(
  id: number | string,
  payload: AssignMemberPayload,
): Promise<CompetitionMember> {
  return http.post<CompetitionMember>(`/competitions/${id}/members`, payload)
}

export function updateCompetitionMember(
  id: number | string,
  memberId: number,
  payload: UpdateMemberPayload,
): Promise<CompetitionMember> {
  return http.patch<CompetitionMember>(`/competitions/${id}/members/${memberId}`, payload)
}

export function getTeams(cid: number | string): Promise<Team[]> {
  return http.get<Team[]>(`/competitions/${cid}/teams`)
}

export function createTeam(cid: number | string, payload: CreateTeamPayload): Promise<Team> {
  return http.post<Team>(`/competitions/${cid}/teams`, payload)
}

export function createTeamJoinCode(
  cid: number | string,
  tid: number,
  maxUses?: number,
): Promise<TeamJoinCode> {
  return http.post<TeamJoinCode>(`/competitions/${cid}/teams/${tid}/join-codes`, { maxUses })
}

export function joinTeam(cid: number | string, code: string): Promise<Team> {
  return http.post<Team>(`/competitions/${cid}/teams/join`, { code })
}

export function adjustTeamIndustry(
  cid: number | string,
  tid: number,
  payload: { industryFinal: string; industryChoice?: string[]; industryAdjustAccepted?: string[] },
): Promise<Team> {
  return http.patch<Team>(`/competitions/${cid}/teams/${tid}/industry`, payload)
}

export function getIndustries(cid: number | string): Promise<IndustryOption[]> {
  return http.get<IndustryOption[]>(`/competitions/${cid}/industries`)
}

/** 产业字段元数据（字段键 → 中文名 / 类型），用于把 cash 这类键展示成中文 */
export function getIndustryFields(cid: number | string): Promise<IndustryFieldMeta[]> {
  return http.get<IndustryFieldMeta[]>(`/competitions/${cid}/industry-fields`)
}

/** 设置字段展示分组（仅系统超级管理员；分组名称必填，对本比赛全部公司生效） */
export function updateIndustryFieldGroup(
  cid: number | string,
  fieldKey: string,
  group: string,
  industryKey?: string,
): Promise<{ key: string; group: string }> {
  return http.patch(`/competitions/${cid}/industry-fields/${fieldKey}`, {
    group,
    ...(industryKey ? { industryKey } : {}),
  })
}

// 选产业 + 公司名；后端创建/更新公司并绑定，队长据此获得操作权
export function assignTeamCompany(
  cid: number | string,
  tid: number,
  payload: { industryKey: string; companyName: string },
): Promise<Team> {
  return http.post<Team>(`/competitions/${cid}/teams/${tid}/company`, payload)
}

export function getInviteCodes(cid: number | string): Promise<InviteCode[]> {
  return http.get<InviteCode[]>(`/competitions/${cid}/invites`)
}

export function createInviteCode(
  cid: number | string,
  payload: CreateInvitePayload,
): Promise<InviteCode> {
  return http.post<InviteCode>(`/competitions/${cid}/invites`, payload)
}

export function redeemInvite(code: string): Promise<InviteRedeemResult> {
  return http.post<InviteRedeemResult>('/invites/redeem', { code })
}

export function importCompetitionPackage(
  id: number | string,
  file: File,
): Promise<PackageRecord | PackageChangeSubmitResult> {
  const form = new FormData()
  form.append('file', file)
  return http.post<PackageRecord | PackageChangeSubmitResult>(
    `/competitions/${id}/package`,
    form,
  )
}

/** 后台导入比赛包：立刻返回任务，导入在 worker 里跑（大包推荐） */
export function importCompetitionPackageAsync(
  id: number | string,
  file: File,
): Promise<{ job: BackgroundJob } | PackageChangeSubmitResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('async', '1')
  return http.post<{ job: BackgroundJob } | PackageChangeSubmitResult>(
    `/competitions/${id}/package`,
    form,
  )
}

export function getCompetitionPackages(id: number | string): Promise<PackageRecord[]> {
  return http.get<PackageRecord[]>(`/competitions/${id}/packages`)
}

export function listPackageChangeRequests(
  id: number | string,
): Promise<PackageChangeRequest[]> {
  return http.get<PackageChangeRequest[]>(`/competitions/${id}/package-requests`)
}

export function approvePackageChangeRequest(
  id: number | string,
  requestId: number,
  note = '',
): Promise<{ request: PackageChangeRequest; job: BackgroundJob }> {
  return http.post<{ request: PackageChangeRequest; job: BackgroundJob }>(
    `/competitions/${id}/package-requests/${requestId}/approve`,
    { note },
  )
}

export function rejectPackageChangeRequest(
  id: number | string,
  requestId: number,
  note = '',
): Promise<{ request: PackageChangeRequest }> {
  return http.post<{ request: PackageChangeRequest }>(
    `/competitions/${id}/package-requests/${requestId}/reject`,
    { note },
  )
}

export function getContractTypes(id: number | string): Promise<ContractType[]> {
  return http.get<ContractType[]>(`/competitions/${id}/contract-types`)
}

export function getPlugins(
  kind?: PluginKind,
  competitionId?: number | string,
): Promise<PluginRecord[]> {
  return http.get<PluginRecord[]>('/plugins', { query: { kind, competitionId } })
}

export function getBasedata(
  cid: number | string,
  table: BasedataTable,
  params: { q?: string; page?: number; pageSize?: number } = {},
): Promise<BasedataPage> {
  return http.get<BasedataPage>(`/competitions/${cid}/basedata/${table}`, {
    query: { q: params.q, page: params.page, pageSize: params.pageSize },
  })
}

export function getCompetitionPermissions(
  cid: number | string,
): Promise<CompetitionPermissionConfig> {
  return http.get<CompetitionPermissionConfig>(`/competitions/${cid}/permissions`)
}
