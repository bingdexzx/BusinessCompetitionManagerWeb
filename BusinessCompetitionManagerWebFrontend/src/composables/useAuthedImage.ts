/**
 * 受保护文件（/api/files/view/...）的图片预览：<img> 不带 Authorization 头会 401，
 * 改用 fetch + Bearer 拉取并转成 object URL，卸载/换图时释放。
 */
import { onBeforeUnmount, ref, watch } from 'vue'
import { ensureFreshAccessToken, getAccessToken } from '@/api/client'

export function useAuthedImage(source: () => string | null | undefined) {
  const src = ref('')
  let objectUrl: string | null = null
  // epoch 防竞态：source 快速变化时旧响应后到不得覆盖新图
  let epoch = 0

  function release(): void {
    if (objectUrl) {
      URL.revokeObjectURL(objectUrl)
      objectUrl = null
    }
  }

  async function load(url: string, retried = false): Promise<void> {
    const current = ++epoch
    release()
    src.value = ''
    try {
      const token = getAccessToken()
      const res = await fetch(url, token ? { headers: { Authorization: `Bearer ${token}` } } : {})
      if (res.status === 401 && !retried) {
        await ensureFreshAccessToken()
        if (current !== epoch) return
        return load(url, true)
      }
      if (!res.ok || current !== epoch) return
      const nextUrl = URL.createObjectURL(await res.blob())
      if (current !== epoch) {
        URL.revokeObjectURL(nextUrl)
        return
      }
      release()
      objectUrl = nextUrl
      src.value = objectUrl
    } catch {
      // 预览失败不阻塞业务（封面仍为已保存的 URL）
    }
  }

  watch(
    () => source(),
    (url) => {
      if (url) {
        void load(url)
      } else {
        epoch += 1
        release()
        src.value = ''
      }
    },
    { immediate: true },
  )

  onBeforeUnmount(() => {
    epoch += 1
    release()
  })
  return src
}
