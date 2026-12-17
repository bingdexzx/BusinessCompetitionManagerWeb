/**
 * 地图背景图加载：/api/files/view 需要 Bearer（<img src> 不会带 header），
 * 先 fetch 成 object URL 再交给 Image 解码。带 401 刷新重试、加载序号防竞态与卸载释放。
 */
import { ensureFreshAccessToken, getAccessToken } from '@/api/client'

export interface MapBackgroundLoaderHooks {
  onLoaded: (img: HTMLImageElement) => void
  onFailed: () => void
}

export function useMapBackgroundLoader(hooks: MapBackgroundLoaderHooks) {
  let objectUrl: string | null = null
  let loadSeq = 0

  function releaseObjectUrl(): void {
    if (objectUrl) {
      URL.revokeObjectURL(objectUrl)
      objectUrl = null
    }
  }

  /** 作废进行中的加载并释放已持有的 object URL。 */
  function cancel(): void {
    loadSeq += 1
    releaseObjectUrl()
  }

  async function load(url: string): Promise<void> {
    const seq = ++loadSeq
    releaseObjectUrl()
    const protectedUrl =
      url.startsWith('/api/files/view/') ||
      url.startsWith(`${window.location.origin}/api/files/view/`)
    let src = url
    if (protectedUrl) {
      try {
        let token = getAccessToken()
        let response = await fetch(
          url,
          token ? { headers: { Authorization: `Bearer ${token}` } } : {},
        )
        if (response.status === 401) {
          await ensureFreshAccessToken()
          token = getAccessToken()
          response = await fetch(
            url,
            token ? { headers: { Authorization: `Bearer ${token}` } } : {},
          )
        }
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        objectUrl = URL.createObjectURL(await response.blob())
        src = objectUrl
      } catch {
        if (seq === loadSeq) hooks.onFailed()
        return
      }
    }
    if (seq !== loadSeq) return
    const img = new Image()
    img.onload = () => {
      if (seq !== loadSeq) return
      hooks.onLoaded(img)
    }
    img.onerror = () => {
      if (seq !== loadSeq) return
      hooks.onFailed()
    }
    img.src = src
  }

  return { load, cancel, releaseObjectUrl }
}
