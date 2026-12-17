import { http } from './client'
import type {
  AwardRecord,
  InmailMessage,
  InmailPage,
  LoginResponse,
  MedalAsset,
  MyTicket,
  RefreshResponse,
  RegisterPayload,
  UpdateLog,
  UpdateLogLatest,
  UpdateMePayload,
  User,
} from './types'

export function login(username: string, password: string): Promise<LoginResponse> {
  return http.post<LoginResponse>(
    '/auth/login',
    { username, password },
    { skipAuth: true, skipRefresh: true },
  )
}

export function register(payload: RegisterPayload): Promise<User> {
  return http.post<User>('/auth/register', payload, { skipAuth: true, skipRefresh: true })
}

export function refresh(refreshToken: string): Promise<RefreshResponse> {
  return http.post<RefreshResponse>(
    '/auth/refresh',
    { refresh: refreshToken },
    { skipAuth: true, skipRefresh: true },
  )
}

export function getMe(): Promise<User> {
  return http.get<User>('/me')
}

export function updateMe(payload: UpdateMePayload): Promise<User> {
  return http.patch<User>('/me', payload)
}

export function getLatestUpdateLog(): Promise<UpdateLogLatest> {
  return http.get<UpdateLogLatest>('/update-logs/latest')
}

export function markUpdateLogRead(id: number): Promise<{ seen: number }> {
  return http.post<{ seen: number }>(`/update-logs/${id}/read`)
}

export function getUpdateLogs(): Promise<UpdateLog[]> {
  return http.get<UpdateLog[]>('/update-logs')
}

export function createUpdateLog(payload: {
  version: string
  title: string
  content: string
}): Promise<UpdateLog> {
  return http.post<UpdateLog>('/update-logs', payload)
}

// 改密后后端顶号（旧 token 失效），需重新登录
export function changePassword(
  oldPassword: string,
  newPassword: string,
): Promise<{ ok: boolean; message: string }> {
  return http.post<{ ok: boolean; message: string }>('/auth/change-password', {
    oldPassword,
    newPassword,
  })
}

export function fetchVersion(): Promise<{ version: string }> {
  return http.get<{ version: string }>('/version', { skipAuth: true, skipRefresh: true })
}

/** 我的纪念票（加入比赛时定格的票面） */
export function getMyTickets(): Promise<MyTicket[]> {
  return http.get<MyTicket[]>('/me/tickets')
}

export function getMyAwards(): Promise<AwardRecord[]> {
  return http.get<AwardRecord[]>('/me/awards')
}

export function getMedal(id: number): Promise<MedalAsset> {
  return http.get<MedalAsset>(`/me/medals/${id}`)
}

export function getInbox(
  query: { unread?: boolean; kind?: string; limit?: number; offset?: number } = {},
): Promise<InmailPage> {
  return http.get<InmailPage>('/messages', {
    query: {
      unread: query.unread ? 1 : undefined,
      kind: query.kind,
      limit: query.limit,
      offset: query.offset,
    },
  })
}

export function getSentInmails(): Promise<InmailMessage[]> {
  return http.get<InmailMessage[]>('/messages/sent')
}

export function readInmail(recipientId: number): Promise<{ ok: boolean }> {
  return http.post<{ ok: boolean }>(`/messages/${recipientId}/read`, {})
}

export function readAllInmails(): Promise<{ ok: boolean; updated: number }> {
  return http.post<{ ok: boolean; updated: number }>('/messages/read-all', {})
}
