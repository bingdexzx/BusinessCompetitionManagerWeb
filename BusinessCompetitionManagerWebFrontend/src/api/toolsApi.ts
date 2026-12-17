import { http } from './client'
import type {
  CompetitionTimer,
  CreateTimerPayload,
} from './types'

// ---------- 工具箱：计时器 ----------
export async function getTimers(cid: number | string): Promise<CompetitionTimer[]> {
  const res = await http.get<{ items: CompetitionTimer[] } | CompetitionTimer[]>(
    `/competitions/${cid}/timers`,
  )
  return Array.isArray(res) ? res : (res.items ?? [])
}

export function createTimer(
  cid: number | string,
  payload: CreateTimerPayload,
): Promise<CompetitionTimer> {
  return http.post<CompetitionTimer>(`/competitions/${cid}/timers`, payload)
}

export function deleteTimer(cid: number | string, id: number): Promise<void> {
  return http.delete<void>(`/competitions/${cid}/timers/${id}`)
}
