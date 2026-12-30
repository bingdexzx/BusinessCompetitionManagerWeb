import { http } from './client'
import type {
  PlaceStockOrderPayload,
  Stock,
  StockAccount,
  StockAdmin,
  StockCandle,
  StockMarketOverview,
  StockOrder,
  StockOrderStatus,
  StockPage,
  StockPeFieldOption,
  StockRoundAdvanceResult,
  StockSyncPage,
} from './types'
import { toPage } from './pagination'

export async function getStocks(
  cid: number | string,
  query: { page?: number; pageSize?: number } = {},
): Promise<StockPage> {
  const res = await http.get<StockPage | Stock[]>(`/competitions/${cid}/stock/stocks`, {
    query: { ...query },
  })
  return toPage<Stock>(res)
}

export function getStock(cid: number | string, code: string): Promise<Stock> {
  return http.get<Stock>(`/competitions/${cid}/stock/stocks/${encodeURIComponent(code)}`)
}

// keyset 增量：?fromRound&limit，返回轮次 > fromRound 的 K 线（选中股票才拉）
export async function getStockCandles(
  cid: number | string,
  code: string,
  query: { fromRound?: number; limit?: number } = {},
): Promise<StockCandle[]> {
  const res = await http.get<
    | { items?: StockCandle[]; hasMore?: boolean; nextFromRound?: number }
    | { candles?: StockCandle[] }
    | StockCandle[]
  >(`/competitions/${cid}/stock/stocks/${encodeURIComponent(code)}/candles`, {
    query: { ...query },
  })
  if (Array.isArray(res)) return res
  const wrapped = res as { items?: StockCandle[]; candles?: StockCandle[] }
  return wrapped.items ?? wrapped.candles ?? []
}

export function placeStockOrder(
  cid: number | string,
  payload: PlaceStockOrderPayload,
): Promise<StockOrder> {
  return http.post<StockOrder>(`/competitions/${cid}/stock/orders`, payload)
}

// 仅 PENDING 且本人；本地按 id 合并状态
export function cancelStockOrder(
  cid: number | string,
  id: number,
): Promise<{ id: number; status: StockOrderStatus }> {
  return http.delete<{ id: number; status: StockOrderStatus }>(
    `/competitions/${cid}/stock/orders/${id}`,
  )
}

// 超级管理员；撮合 + 定价 + K 线，单事务。expectedRound 防止并发点击推进两轮
export function advanceStockRound(
  cid: number | string,
  expectedRound?: number,
): Promise<StockRoundAdvanceResult> {
  return http.post<StockRoundAdvanceResult>(
    `/competitions/${cid}/stock/round/advance`,
    expectedRound !== undefined ? { expectedRound } : {},
  )
}

export interface StockAutoAdvance {
  enabled: boolean
  intervalSeconds: number
  nextAt: string | null
  serverTime: string
  lastError: string
}

export function getStockAutoAdvance(cid: string) {
  return http.get<StockAutoAdvance>(`/competitions/${cid}/stock/round/auto`)
}

export function setStockAutoAdvance(cid: string, enabled: boolean, intervalSeconds?: number) {
  return http.post<StockAutoAdvance>(`/competitions/${cid}/stock/round/auto`, {
    enabled,
    intervalSeconds,
  })
}

export function getStockMarket(cid: number | string): Promise<StockMarketOverview> {
  return http.get<StockMarketOverview>(`/competitions/${cid}/stock/market`)
}

// since 空 = snapshot 快照起步；带 since = delta 增量（续拉用上一响应的 cursor，缺省回退 serverTime）
export async function syncStockMarket(
  cid: number | string,
  since = '',
  limit = 500,
): Promise<StockSyncPage> {
  const res = await http.get<StockSyncPage>(`/competitions/${cid}/stock/sync`, {
    query: { since, limit },
  })
  return {
    mode: res?.mode === 'delta' ? 'delta' : 'snapshot',
    serverTime: res?.serverTime ?? '',
    cursor: res?.cursor ?? '',
    round: res?.round ?? 0,
    hasMore: Boolean(res?.hasMore),
    stocks: res?.stocks ?? [],
    candles: res?.candles ?? [],
    orders: res?.orders ?? [],
    holdings: res?.holdings ?? [],
    accounts: res?.accounts ?? [],
  }
}

// code/name 必填；currentPrice 缺省 = initPrice
export function createStock(
  cid: number | string,
  payload: Partial<StockAdmin>,
): Promise<StockAdmin> {
  return http.post<StockAdmin>(`/competitions/${cid}/stock/stocks`, payload)
}

export function updateStock(
  cid: number | string,
  code: string,
  payload: Partial<StockAdmin>,
): Promise<StockAdmin> {
  return http.patch<StockAdmin>(
    `/competitions/${cid}/stock/stocks/${encodeURIComponent(code)}`,
    payload,
  )
}

/** 行业 PE 多选候选：所有「公司 × 数值型产业字段」的当前值（仅超级管理员） */
export function getStockPeFieldOptions(
  cid: number | string,
): Promise<{ items: StockPeFieldOption[] }> {
  return http.get<{ items: StockPeFieldOption[] }>(
    `/competitions/${cid}/stock/pe-field-options`,
  )
}

// 有委托单/持仓时后端拒绝，直接展示 message
export function deleteStock(cid: number | string, code: string): Promise<{ ok: boolean }> {
  return http.delete<{ ok: boolean }>(
    `/competitions/${cid}/stock/stocks/${encodeURIComponent(code)}`,
  )
}

export async function getStockAccounts(
  cid: number | string,
): Promise<{ items: StockAccount[]; total: number }> {
  const res = await http.get<{ items?: StockAccount[]; total?: number } | StockAccount[]>(
    `/competitions/${cid}/stock/accounts`,
  )
  return toPage<StockAccount>(res)
}

export function createStockAccount(
  cid: number | string,
  payload: Partial<StockAccount>,
): Promise<StockAccount> {
  return http.post<StockAccount>(`/competitions/${cid}/stock/accounts`, payload)
}

export function updateStockAccount(
  cid: number | string,
  id: number,
  payload: Partial<StockAccount>,
): Promise<StockAccount> {
  return http.patch<StockAccount>(`/competitions/${cid}/stock/accounts/${id}`, payload)
}

export function deleteStockAccount(cid: number | string, id: number): Promise<{ ok: boolean }> {
  return http.delete<{ ok: boolean }>(`/competitions/${cid}/stock/accounts/${id}`)
}
