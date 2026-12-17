// 分页响应归一：兼容裸数组与 { total, items }
export function toPage<T>(res: { total?: number; items?: T[] } | T[] | null | undefined): {
  total: number
  items: T[]
} {
  if (Array.isArray(res)) return { total: res.length, items: res }
  const items = res?.items ?? []
  return { total: typeof res?.total === 'number' ? res.total : items.length, items }
}
