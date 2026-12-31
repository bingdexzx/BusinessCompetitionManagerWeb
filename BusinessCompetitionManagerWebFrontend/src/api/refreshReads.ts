// 只收集该 loader 同步发起的读取。await 期间解除收集，避免把并发的用户操作算入刷新。
let reads: Promise<unknown>[] | undefined

export function trackRead<T>(request: Promise<T>) {
  if (reads) {
    reads.push(request.then(() => undefined, error => {
      // 页面可能已自行展示过错误，仍需让同步队列知道网络或服务暂时不可用。
      const status = Number(error?.status)
      if (!status || status === 408 || status === 429 || status >= 500) {
        return error ?? new Error('读取失败')
      }
    }))
  }
  return request
}

export async function runRefresh(loader: () => unknown) {
  const previous = reads
  const requests: Promise<unknown>[] = []
  reads = requests
  let result: unknown
  try {
    result = loader()
  } finally {
    reads = previous
  }
  const outcome = await result
  const failure = (await Promise.all(requests)).find(Boolean)
  if (failure) throw failure
  return outcome
}
