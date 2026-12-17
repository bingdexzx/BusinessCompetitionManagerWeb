import { http } from './client'
import type {
  BackgroundJob,
  JobKind,
} from './types'

/** 提交后台任务（结算 / 财年开启结束），返回任务记录用于轮询 */
export function createJob(
  cid: number | string,
  kind: JobKind,
  payload: Record<string, unknown> = {},
): Promise<BackgroundJob> {
  return http.post<BackgroundJob>(`/competitions/${cid}/jobs`, { kind, payload })
}

export function getJob(cid: number | string, id: number): Promise<BackgroundJob> {
  return http.get<BackgroundJob>(`/competitions/${cid}/jobs/${id}`)
}

/** 轮询超时：任务可能仍在后台执行，调用方不能当成成功 */
export class JobTimeoutError extends Error {
  job: BackgroundJob
  constructor(job: BackgroundJob) {
    super('后台任务仍在执行（等待超时），请稍后刷新查看结果')
    this.name = 'JobTimeoutError'
    this.job = job
  }
}

/** 轮询直到任务结束（成功/失败），返回最终状态；超时抛 JobTimeoutError */
export async function waitJob(
  cid: number | string,
  id: number,
  onProgress?: (job: BackgroundJob) => void,
  options: { intervalMs?: number; timeoutMs?: number } = {},
): Promise<BackgroundJob> {
  const interval = options.intervalMs ?? 1500
  const deadline = Date.now() + (options.timeoutMs ?? 120000)
  for (;;) {
    const job = await getJob(cid, id)
    onProgress?.(job)
    if (job.status === 'SUCCESS' || job.status === 'FAILED') return job
    if (Date.now() > deadline) throw new JobTimeoutError(job)
    await new Promise((resolve) => setTimeout(resolve, interval))
  }
}
