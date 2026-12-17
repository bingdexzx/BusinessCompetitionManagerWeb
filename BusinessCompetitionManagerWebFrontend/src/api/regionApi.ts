import { http, request } from './client'
import type {
  RegionField,
} from './types'

// 值由服务端按公司产业字段算好；valid=false 表示公司/字段已失效
export interface RegionOverviewCard {
  id: string
  displayName: string
  companyId: number
  industryFieldId: number | null
  zone?: 'top' | 'bottom'
  value?: unknown
  valid?: boolean
  // 兼容旧值 BOOLEAN/STRING/DICTIONARY/LIST
  fieldType?: string
}

export interface RegionMapOverview {
  id: number | null
  region: string
  companies: Array<{ id: number; name: string; industryKey: string }>
  cards: RegionOverviewCard[]
}

export interface CompanyIndustryField {
  id: number
  key: string
  name: string
  fieldType: string
  visible?: boolean
}

export function getRegionMapOverview(cid: number | string): Promise<RegionMapOverview[]> {
  return http.get<RegionMapOverview[]>(`/competitions/${cid}/regions/map-overview`)
}

// 按区域名整表替换（body { cards }；zone ∈ 'top' | 'bottom'）
export function saveRegionCardsByName(
  cid: number | string,
  regionName: string,
  cards: RegionOverviewCard[],
): Promise<{ success: boolean }> {
  return request<{ success: boolean }>(
    `/competitions/${cid}/regions/by-name/${encodeURIComponent(regionName)}/overview-cards`,
    { method: 'PUT', body: { cards } },
  )
}

// ---------------------------------------------------------------- 区域字段

/** 某区域的全部区域字段值（定义由比赛包提供；读不到该区域时返回默认值） */
export function getRegionFieldValues(
  cid: number | string,
  regionName: string,
): Promise<RegionField[]> {
  return http.get<RegionField[]>(
    `/competitions/${cid}/regions/by-name/${encodeURIComponent(regionName)}/field-values`,
  )
}

/** 批量获取多个区域的可见区域字段值（区域总览一次拉全，避免按区域 N+1 请求） */
export async function getRegionFieldValuesBatch(
  cid: number | string,
  regionNames: string[],
): Promise<Record<string, RegionField[]>> {
  if (!regionNames.length) return {}
  const res = await http.get<{ values?: Record<string, RegionField[]> }>(
    `/competitions/${cid}/regions/field-values`,
    { query: { names: JSON.stringify(regionNames) } },
  )
  return res?.values ?? {}
}

export function setRegionFieldValue(
  cid: number | string,
  regionName: string,
  key: string,
  value: unknown,
): Promise<{ key: string; value: unknown; version: number }> {
  return http.patch(
    `/competitions/${cid}/regions/by-name/${encodeURIComponent(regionName)}/field-values/${encodeURIComponent(key)}`,
    { value },
  )
}

export function getCompanyIndustryFields(
  cid: number | string,
  companyId: number,
): Promise<CompanyIndustryField[]> {
  return http.get<CompanyIndustryField[]>(
    `/competitions/${cid}/companies/${companyId}/industry-fields`,
  )
}

// 区域实体：地图页新建/删除，节点 region 字段按名称引用；区域总览只读
export interface RegionItem {
  id: number
  name: string
  description: string
  demandCount: number | null
  updatedAt: string
}

export interface ConsumerDemandItem {
  id: number
  regionId: number | null
  regionName: string
  productId: number | null
  productName: string
  quantity: number
  note: string
  updatedAt: string
}

export function createRegion(
  cid: number | string,
  payload: { name: string; description?: string },
): Promise<RegionItem> {
  return http.post<RegionItem>(`/competitions/${cid}/regions`, payload)
}

export function deleteRegion(cid: number | string, id: number): Promise<{ ok: boolean }> {
  return http.delete<{ ok: boolean }>(`/competitions/${cid}/regions/${id}`)
}

export function getConsumerDemands(
  cid: number | string,
  regionId?: number,
): Promise<ConsumerDemandItem[]> {
  const query = regionId ? `?regionId=${regionId}` : ''
  return http.get<ConsumerDemandItem[]>(`/competitions/${cid}/consumer-demands${query}`)
}

export function createConsumerDemand(
  cid: number | string,
  payload: {
    region?: string
    regionId?: number
    productId?: number
    productName?: string
    // 大数安全：允许数字字符串（BigNumberInput 直传，避免 > 2^53 丢精度）
    quantity: number | string
    note?: string
  },
): Promise<ConsumerDemandItem> {
  return http.post<ConsumerDemandItem>(`/competitions/${cid}/consumer-demands`, payload)
}

export function updateConsumerDemand(
  cid: number | string,
  id: number,
  payload: Partial<{
    region: string
    regionId: number
    productName: string
    productId: number
    quantity: number | string
    note: string
  }>,
): Promise<ConsumerDemandItem> {
  return http.patch<ConsumerDemandItem>(`/competitions/${cid}/consumer-demands/${id}`, payload)
}

export function deleteConsumerDemand(cid: number | string, id: number): Promise<{ ok: boolean }> {
  return http.delete<{ ok: boolean }>(`/competitions/${cid}/consumer-demands/${id}`)
}
