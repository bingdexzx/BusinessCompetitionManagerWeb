import { getAccessToken, getCompetitionId } from './client'
import type {
} from './types'

/** 下载二进制文件（xlsx 等）：走同一个鉴权头，返回 Blob 由调用方保存 */
export async function downloadFile(
  path: string,
  payload?: Record<string, unknown>,
): Promise<Blob> {
  const response = await fetch(`/api${path}`, {
    method: payload ? 'POST' : 'GET',
    headers: {
      Authorization: `Bearer ${getAccessToken()}`,
      'X-Competition-Id': getCompetitionId(),
      ...(payload ? { 'Content-Type': 'application/json' } : {}),
    },
    body: payload ? JSON.stringify(payload) : undefined,
  })
  if (!response.ok) {
    let message = '导出失败'
    try {
      const body = await response.json()
      if (body && typeof body.message === 'string') message = body.message
    } catch {
      /* 非 JSON 响应保持默认文案 */
    }
    throw new Error(message)
  }
  return response.blob()
}

/** 下载并触发浏览器保存 */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  anchor.click()
  URL.revokeObjectURL(url)
}
