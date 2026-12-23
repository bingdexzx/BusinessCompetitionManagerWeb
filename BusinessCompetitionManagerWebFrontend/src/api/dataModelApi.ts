// 数据管理动态建模 API：类型 / 字段 / 记录 / 关系 / 发布 / 配置导入导出 / 数据导入
import { http } from './client'

export const DATA_MODEL_CONFIG_FORMAT = 'bcm-data-model-config' as const
export const DATA_MODEL_CONFIG_VERSION = 1 as const
export const DATA_MODEL_DATA_FORMAT = 'bcm-data-model-data' as const
export const DATA_MODEL_DATA_VERSION = 1 as const

export type DataFieldType =
  | 'TEXT'
  | 'NUMBER'
  | 'INTEGER'
  | 'BOOLEAN'
  | 'DATE'
  | 'DATETIME'
  | 'ENUM'
  | 'LIST'
  | 'JSON'

export type DataRelationCardinality =
  | 'one_to_one'
  | 'one_to_many'
  | 'many_to_one'
  | 'many_to_many'

export interface DataFieldAttrSpec {
  key: string
  name: string
  fieldType: DataFieldType
  unit?: string
  required?: boolean
  options?: string[]
}

export interface DataField {
  id: number
  typeId: number
  key: string
  columnName: string
  name: string
  fieldType: DataFieldType
  fieldTypeLabel: string
  unit: string
  required: boolean
  unique: boolean
  defaultValue: unknown
  options: string[]
  description: string
  sortOrder: number
  isActive: boolean
  createdAt: string
  updatedAt: string
}

export interface DataRelationType {
  id: number
  key: string
  name: string
  fromTypeKey: string
  toTypeKey: string
  fromTypeName: string
  toTypeName: string
  cardinality: DataRelationCardinality
  cardinalityLabel: string
  attrsSchema: DataFieldAttrSpec[]
  description: string
  isActive: boolean
  createdAt: string
  updatedAt: string
}

export interface DataModelType {
  id: number
  key: string
  tableName: string
  name: string
  description: string
  icon: string
  source: 'CUSTOM' | 'LEGACY'
  schemaVersion: number
  publishedAt: string | null
  isActive: boolean
  fieldCount: number
  recordCount: number
  createdAt: string
  updatedAt: string
  fields?: DataField[]
  relations?: DataRelationType[]
}

export interface DataRecord {
  id: number
  typeId: number
  typeKey: string
  code: string
  name: string
  data: Record<string, unknown>
  schemaVersion: number
  createdAt: string
  updatedAt: string
  links?: DataRecordLinkSummary[]
}

export interface DataRecordLinkSummary {
  id: number
  relationKey: string
  relationName: string
  toTypeKey: string
  targetId: number
  targetName: string
  targetCode: string
  attrs: Record<string, unknown>
}

export interface DataRecordLink {
  id: number
  relationTypeId: number
  relationKey: string
  relationName: string
  fromTypeKey: string
  toTypeKey: string
  cardinality: DataRelationCardinality
  fromRecord: { id: number; name: string; code: string } | null
  toRecord: { id: number; name: string; code: string } | null
  attrs: Record<string, unknown>
  relationType: DataRelationType
  createdAt: string
}

export interface DataRecordPage {
  items: DataRecord[]
  total: number
  page: number
  pageSize: number
}

export interface DataTypePayload {
  name?: string
  key?: string
  description?: string
  icon?: string
  isActive?: boolean
}

export interface DataFieldPayload {
  name?: string
  key?: string
  fieldType?: DataFieldType
  unit?: string
  required?: boolean
  unique?: boolean
  defaultValue?: unknown
  options?: string[]
  description?: string
  sortOrder?: number
  isActive?: boolean
}

export interface DataRelationPayload {
  name?: string
  key?: string
  fromTypeKey?: string
  toTypeKey?: string
  cardinality?: DataRelationCardinality
  attrsSchema?: DataFieldAttrSpec[]
  description?: string
  isActive?: boolean
}

export interface DataRecordPayload {
  name?: string
  code?: string
  data?: Record<string, unknown>
}

export interface DataImportReport {
  totalRows: number
  imported: number
  skipped: number
  fieldsCreated: DataField[]
  columns: { header: string; key: string; name: string; fieldType: DataFieldType }[]
  unknownColumns: string[]
  errors: { row: number; message: string }[]
}

export interface DataModelConfigField {
  key: string
  name: string
  fieldType: DataFieldType
  unit: string
  required: boolean
  unique: boolean
  defaultValue: unknown
  options: string[]
  description: string
  sortOrder: number
  isActive: boolean
}

export interface DataModelConfigType {
  key: string
  name: string
  description: string
  icon: string
  source: DataModelType['source']
  isActive: boolean
  fields: DataModelConfigField[]
}

export interface DataModelConfigRelation {
  key: string
  name: string
  fromTypeKey: string
  toTypeKey: string
  cardinality: DataRelationCardinality
  attrsSchema: DataFieldAttrSpec[]
  description: string
  isActive: boolean
}

export interface DataModelConfig {
  format: typeof DATA_MODEL_CONFIG_FORMAT
  version: typeof DATA_MODEL_CONFIG_VERSION
  exportedAt: string
  types: DataModelConfigType[]
  relations: DataModelConfigRelation[]
}

export interface DataModelConfigImportReport {
  ok: boolean
  typesCreated: number
  typesUpdated: number
  fieldsCreated: number
  fieldsUpdated: number
  relationsCreated: number
  relationsUpdated: number
}

export interface DataModelDataRecord {
  code: string
  name: string
  data: Record<string, unknown>
}

export interface DataModelDataType {
  key: string
  records: DataModelDataRecord[]
}

export interface DataModelDataLinkEnd {
  typeKey: string
  code: string
  name: string
}

export interface DataModelDataLink {
  relation: string
  from: DataModelDataLinkEnd
  to: DataModelDataLinkEnd
  attrs: Record<string, unknown>
}

export interface DataModelDataFile {
  format: typeof DATA_MODEL_DATA_FORMAT
  version: typeof DATA_MODEL_DATA_VERSION
  exportedAt: string
  types: DataModelDataType[]
  relations: DataModelDataLink[]
  skippedNonRecordLinks: number
}

export interface DataModelDataImportReport {
  ok: boolean
  typesTotal: number
  typesMissing: string[]
  recordsTotal: number
  recordsCreated: number
  recordsSkipped: number
  linksTotal: number
  linksCreated: number
  linksSkipped: number
  linksMissing: number
  errors: string[]
}

const root = (cid: string | number) => `/competitions/${cid}/data-model`

export const dataModelApi = {
  listTypes(cid: string | number, params?: { activeOnly?: boolean }) {
    return http.get<{ items: DataModelType[]; total: number }>(`${root(cid)}/types`, {
      query: { activeOnly: params?.activeOnly ? '1' : undefined },
    })
  },
  getType(cid: string | number, id: number) {
    return http.get<DataModelType>(`${root(cid)}/types/${id}`)
  },
  createType(cid: string | number, body: DataTypePayload) {
    return http.post<DataModelType>(`${root(cid)}/types`, body)
  },
  updateType(cid: string | number, id: number, body: DataTypePayload) {
    return http.patch<DataModelType>(`${root(cid)}/types/${id}`, body)
  },
  deleteType(cid: string | number, id: number) {
    return http.delete<{ ok: boolean }>(`${root(cid)}/types/${id}`)
  },
  publishType(cid: string | number, id: number) {
    return http.post<{ ok: boolean; schemaVersion: number; versionId: number; publishedAt: string }>(
      `${root(cid)}/types/${id}/publish`,
    )
  },
  createField(cid: string | number, typeId: number, body: DataFieldPayload) {
    return http.post<DataField>(`${root(cid)}/types/${typeId}/fields`, body)
  },
  updateField(cid: string | number, fieldId: number, body: DataFieldPayload) {
    return http.patch<DataField>(`${root(cid)}/fields/${fieldId}`, body)
  },
  deleteField(cid: string | number, fieldId: number) {
    return http.delete<{ ok: boolean }>(`${root(cid)}/fields/${fieldId}`)
  },
  listRecords(
    cid: string | number,
    typeId: number,
    params?: { page?: number; pageSize?: number; q?: string; filters?: Record<string, string> },
  ) {
    const query: Record<string, string | number | undefined> = {
      page: params?.page,
      pageSize: params?.pageSize,
      q: params?.q,
    }
    for (const [key, value] of Object.entries(params?.filters ?? {})) {
      query[`filter.${key}`] = value
    }
    return http.get<DataRecordPage>(`${root(cid)}/types/${typeId}/records`, { query })
  },
  createRecord(cid: string | number, typeId: number, body: DataRecordPayload) {
    return http.post<DataRecord>(`${root(cid)}/types/${typeId}/records`, body)
  },
  getRecord(cid: string | number, id: number) {
    return http.get<DataRecord>(`${root(cid)}/records/${id}`)
  },
  updateRecord(cid: string | number, id: number, body: DataRecordPayload) {
    return http.patch<DataRecord>(`${root(cid)}/records/${id}`, body)
  },
  deleteRecord(cid: string | number, id: number) {
    return http.delete<{ ok: boolean }>(`${root(cid)}/records/${id}`)
  },
  listRecordLinks(cid: string | number, id: number) {
    return http.get<{ items: DataRecordLink[] }>(`${root(cid)}/records/${id}/links`)
  },
  addRecordLink(
    cid: string | number,
    recordId: number,
    body: { relationTypeId: number; fromRecordId: number; toRecordId: number; attrs?: Record<string, unknown> },
  ) {
    return http.post<DataRecordLink>(`${root(cid)}/records/${recordId}/links`, body)
  },
  deleteLink(cid: string | number, id: number) {
    return http.delete<{ ok: boolean }>(`${root(cid)}/links/${id}`)
  },
  listRelations(cid: string | number, params?: { typeKey?: string }) {
    return http.get<{ items: DataRelationType[]; total: number }>(`${root(cid)}/relations`, {
      query: { typeKey: params?.typeKey },
    })
  },
  createRelation(cid: string | number, body: DataRelationPayload) {
    return http.post<DataRelationType>(`${root(cid)}/relations`, body)
  },
  updateRelation(cid: string | number, id: number, body: DataRelationPayload) {
    return http.patch<DataRelationType>(`${root(cid)}/relations/${id}`, body)
  },
  deleteRelation(cid: string | number, id: number) {
    return http.delete<{ ok: boolean }>(`${root(cid)}/relations/${id}`)
  },
  exportConfig(cid: string | number) {
    return http.get<DataModelConfig>(`${root(cid)}/config/export`)
  },
  importConfig(cid: string | number, file: File) {
    const form = new FormData()
    form.append('file', file)
    return http.post<DataModelConfigImportReport>(`${root(cid)}/config/import`, form)
  },
  exportDataFile(cid: string | number) {
    return http.get<DataModelDataFile>(`${root(cid)}/data/export`)
  },
  importDataFile(cid: string | number, file: File) {
    const form = new FormData()
    form.append('file', file)
    return http.post<DataModelDataImportReport>(`${root(cid)}/data/import`, form)
  },
  importRecords(
    cid: string | number,
    typeId: number,
    file: File,
    createFields: boolean,
  ) {
    const form = new FormData()
    form.append('file', file)
    form.append('createFields', createFields ? 'true' : 'false')
    return http.post<DataImportReport>(`${root(cid)}/types/${typeId}/import`, form)
  },
}
