// 后端 API 数据结构（对齐 docs/API契约.md，camelCase）

export type MemberIdentity = 'ADMIN' | 'PLAYER'

export const MEMBER_IDENTITIES: MemberIdentity[] = ['ADMIN', 'PLAYER']

export const MEMBER_IDENTITY_LABELS: Record<MemberIdentity, string> = {
  ADMIN: '管理员',
  PLAYER: '参赛代表',
}

export const COMPETITION_STATUS_CHAIN = [
  'CREATED',
  'PACKAGE_IMPORTED',
  'ENROLLING',
  'RUNNING',
  'SETTLING',
  'CLOSED',
] as const

export interface ApiErrorBody {
  code: number
  message: string
  details: unknown
}

export interface Membership {
  id: number
  competitionName: string
  competitionStatus: string
  identity: string
  identityLabel: string
  managedCompanies: number[]
}

export interface User {
  id: number
  username: string
  email: string | null
  displayName: string
  avatar: string
  firm: number | null
  firmName: string | null
  isActive: boolean
  isSuperuser: boolean
  dateJoined: string
  memberships: Membership[]
}

export interface LoginResponse {
  access: string
  refresh: string
  user: User
}

export interface RefreshResponse {
  access: string
}

export interface RegisterPayload {
  username: string
  password: string
  email?: string | null
  displayName?: string
  firmId?: number | null
}

export interface UpdateMePayload {
  displayName?: string
  avatar?: string
  email?: string
  firmId?: number | null
}

export interface UpdateLog {
  id: number
  version: string
  title: string
  content: string
  createdByUsername: string
  publishedAt: string
}

export interface UpdateLogLatest {
  log: UpdateLog | null
  shouldShow: boolean
}



export interface Firm {
  id: number
  name: string
  region: string
}

export interface CreateFirmPayload {
  name: string
  region?: string
}

export type JobKind = 'SETTLEMENT' | 'FISCAL_OPEN' | 'FISCAL_CLOSE'
export type JobStatus = 'PENDING' | 'RUNNING' | 'SUCCESS' | 'FAILED'

export interface BackgroundJob {
  id: number
  kind: JobKind
  kindLabel: string
  status: JobStatus
  statusLabel: string
  progress: number
  message: string
  result: Record<string, unknown>
  error: string
  createdAt: string
  startedAt: string | null
  finishedAt: string | null
}

export interface PermissionCapability {
  key: string
  label: string
  group: string
}

export interface CompetitionPermissionConfig {
  roles: Array<{ key: string; label: string }>
  capabilities: PermissionCapability[]
  matrix: Record<string, string[]>
  defaults: Record<string, string[]>
}

export interface Competition {
  id: number
  name: string
  code: string
  coverImage: string
  /** 纪念票图（加入比赛时的入场券背景） */
  ticketImage?: string
  hostFirmIds: number[]
  hostFirmNames: string[]
  /** 兼容单值字段：首个主办商社 */
  hostFirmId: number | null
  hostFirmName: string | null
  location: string
  staffingInfo: string
  status: string
  statusLabel: string
  dbName: string
  createdBy: number | null
  createdAt: string
}

export interface CompetitionStatusEvent {
  id: number
  fromStatus: string
  toStatus: string
  action: string
  note: string
  actorId: number | null
  actorUsername: string
  createdAt: string
}

export interface CreateCompetitionPayload {
  name: string
  code?: string
  coverImage?: string
  /** 纪念票图：铺在加入比赛时那张票的左侧主票上 */
  ticketImage?: string
  hostFirmIds?: number[]
  /** 兼容旧调用方 */
  hostFirmId?: number | null
  location?: string
  staffingInfo?: string
}

export type CompetitionMetaPayload = Partial<CreateCompetitionPayload>

export interface CompetitionMember {
  id: number
  userId: number
  username: string
  displayName: string
  identity: string
  identityLabel: string
  managedCompanies: number[]
  isActive: boolean
}

export interface AssignMemberPayload {
  username: string
  identity: string
  managedCompanies?: number[]
}

export interface UpdateMemberPayload {
  identity?: string
  managedCompanies?: number[]
  isActive?: boolean
}

export interface TeamMemberInfo {
  userId: number
  username: string
  displayName: string
  role: string
}

export interface Team {
  id: number
  competitionId: number
  name: string
  captainId: number
  captainName: string
  industryChoice: string[]
  industryAdjustAccepted: string[]
  industryFinal: string
  companyId: number | null
  companyName?: string
  members: TeamMemberInfo[]
  createdAt: string
}

export interface CreateTeamPayload {
  name: string
  industryChoice?: string[]
  industryAdjustAccepted?: string[]
}

export interface TeamJoinCode {
  id: number
  code: string
  expiresAt: string | null
  maxUses: number
  usedCount: number
}

export interface InviteCode {
  id: number
  competitionId: number
  code: string
  identity: string
  identityLabel: string
  expiresAt: string | null
  maxUses: number
  usedCount: number
  note: string
  createdAt: string
}

export interface CreateInvitePayload {
  identity?: string
  maxUses?: number
  validDays?: number
  note?: string
}

export interface InviteRedeemResult {
  competitionId: number
  competitionName: string
  identity: string
  identityLabel: string
  /** 纪念券票号：比赛内自增（展示时补足 5 位） */
  ticketNo?: number | null
}

export interface ImportReport {
  status: string
  startedAt: string
  finishedAt: string | null
  files: Array<{ file: string; stage: string; rows: number; errors: string[]; warnings: string[] }>
  plugins: Array<{
    file: string
    key: string
    kind: string
    /** 插件中文名（manifest.name / 插件 INDUSTRY_NAME|CONTRACT_NAME） */
    name?: string
    version: string
    sha256: string
  }>
  createdDatabase: string | null
  fieldMigrations: Array<{
    industryKey: string
    /** 产业中文名 */
    industryName?: string
    added: number
    updated: number
    total: number
  }>
  errors: string[]
  warnings: string[]
}

export interface PackageRecord {
  id: number
  fileName: string
  sha256: string
  status: 'SUCCESS' | 'FAILED'
  report: ImportReport
  createdBy: number | null
  createdByUsername: string
  createdAt: string
}

export type PackageChangeStatus = 'PENDING' | 'APPROVED' | 'IMPORTED' | 'REJECTED' | 'FAILED'

export interface PackageChangeRequest {
  id: number
  competitionId: number
  fileName: string
  sha256: string
  status: PackageChangeStatus
  requestedBy: number | null
  requestedByUsername: string
  reviewedBy: number | null
  reviewedByUsername: string
  reason: string
  reviewNote: string
  packageId: number | null
  report: ImportReport
  createdAt: string
  reviewedAt: string | null
  finishedAt: string | null
}

/** 进行中比赛上传包时后端返回审批申请，而不是直接导入 */
export interface PackageChangeSubmitResult {
  request: PackageChangeRequest
  message?: string
}

export interface ContractType {
  key: string
  name: string
  version: string
  numberPrefix?: string
  partyRoles: Array<{ role: string; label: string; optional?: boolean }>
  inputSchema: Array<{
    key: string
    label: string
    type: string
    min?: number
    required?: boolean
    /** 选填输入项：留空不算缺失（REF/LIST 均支持） */
    optional?: boolean
    /** LIST 类型：行项目（原料/产品…）的中文名称 */
    itemLabel?: string
    minItems?: number
  }>
  errors?: string[]
}

export interface IndustryOption {
  key: string
  name: string
  version?: string
}

/** 产业字段元数据：界面用 key → name 把 cash 这类字段键显示成中文 */
export interface IndustryFieldMeta {
  id: number
  key: string
  name: string
  fieldType: string
  dataTable?: string
  industryKey?: string
  pluginKey?: string
  industryKeys?: string[]
  formula?: string
  isCalculated?: boolean
  timerEnabled?: boolean
  timerTrigger?: string
  timerOp?: 'SET' | 'ADD' | 'SUB' | ''
  timerValue?: unknown
  timerValueField?: string
}

export type PluginKind = 'CONTRACT' | 'INDUSTRY'

export interface PluginDryRunResult {
  contractTypeKey: string
  pluginVersion: string
  parties: Record<string, string>
  inputs: Record<string, unknown>
  problems: string[]
  effects: Array<{
    company: string
    field: string
    op: string
    value: unknown
    region: string
  }>
  warnings: string[]
  error: string
}

export interface PluginRecord {
  id: number
  kind: PluginKind
  key: string
  name: string
  version: string
  sha256: string
  fileName: string
  numberPrefix: string
  uploadedBy: number | null
  uploadedByUsername: string
  auditTrail: Array<{ event: string; actor: string; detail: Record<string, unknown> }>
  createdAt: string
}

export type ContractStatus =
  | 'BACKFILL_REVIEW'
  | 'DRAFT'
  | 'PENDING_PARTY'
  | 'PENDING_EXEC'
  | 'EXECUTED'
  | 'POSTED'
  | 'MOD_APPLYING'
  | 'MOD_EDITING'
  | 'MOD_REVIEWING'
  | 'MOD_SIGNING'
  | 'TERM_REVIEW'
  | 'EXEC_FAILED'
  | 'CANCELLED'

export interface ContractParty {
  role: string
  companyId: number | null
  companyName: string
  confirmOrder: number
  confirmAt?: string | null
  confirmedBy?: string | null
  /** 拒绝确认（退回草稿）留痕 */
  rejectedAt?: string | null
  rejectedBy?: string | null
  rejectReason?: string
}

export interface TimelineNode {
  type: string
  at: string
  title: string
  actor: string
  detail: string
  traceId?: string
}

export type ContractAction =
  | 'editDraft' | 'submit' | 'confirm' | 'reject' | 'retry' | 'requestModify' | 'submitChanges'
  | 'reviewModify' | 'reviewContent' | 'reviewTermination' | 'reviewBackfill' | 'withdraw'
  | 'delete' | 'requestTermination' | 'terminate' | 'previewTermination'

export interface Contract {
  lockedSchema?: Pick<ContractType, 'partyRoles' | 'inputSchema'> | null
  availableActions?: ContractAction[]
  executionFailure?: TimelineNode | null
  /** 详情或操作响应携带，列表不提供。 */
  actionVersion?: string
  id: number
  contractTypeKey: string
  pluginVersion: string
  name: string
  status: ContractStatus
  statusLabel: string
  pendingPartyIndex: number
  parties: ContractParty[]
  inputs: Record<string, unknown>
  unifiedNumber: string
  numberedAt: string | null
  executedAt: string | null
  postedAt: string | null
  roundNo: number
  isBackfill: boolean
  fiscalYearId: number | null
  fiscalYear: number | null
  fiscalYearClosed?: boolean
  createdBy: number
  createdAt: string
  /** 待审批超过 24 小时（修改申请 / 补录审核） */
  overdue?: boolean
  /** 终止（作废）信息 */
  cancelledAt?: string | null
  cancelledBy?: string
  cancelReason?: string
  checksTruncated?: boolean
  timelineTruncated?: boolean
  timeline?: TimelineNode[]
  /** 检查点落库；修改后按轮次回放当时的检查内容 */
  checks?: ContractCheck[]
  /** 当前进行中的修改流程（含待审核的最终修改内容） */
  pendingModification?: PendingModification
  versions?: Array<{
    roundNo: number
    postedAt: string | null
    pluginVersion: string
    inputs: Record<string, unknown>
    parties: ContractParty[]
  }>
}

export interface PendingModification {
  id: number
  status: 'APPLYING' | 'EDITING' | 'SUBMITTED' | 'SIGNING'
  requestedBy: number
  isTermination: boolean
  statusLabel: string
  reason: string
  requestedByUsername: string
  createdAt: string
  reviewedBy?: number | null
  reviewedAt?: string | null
  reviewNote?: string
  proposedInputs?: Record<string, unknown> | null
  proposedParties?: ContractParty[] | null
  submittedAt?: string | null
  submittedByUsername?: string
  contentReviewedBy?: number | null
  contentReviewedByUsername?: string
  contentReviewedAt?: string | null
  contentReviewNote?: string
}

export interface ContractCheck {
  id: number
  roundNo: number
  checkpoint: 'CREATE' | 'SUBMIT' | 'RECHECK' | 'MODIFY' | 'BACKFILL'
  checkpointLabel: string
  problems: string[]
  passed: boolean
  checkedBy: string
  checkedAt: string
  roundStatus: 'ACTIVE' | 'HISTORY'
  basis?: Record<string, Record<string, unknown>>
  replayBasis?: Record<string, Record<string, unknown>>
}

export interface ContractEffect {
  id: number
  companyId: number
  fieldKey: string
  /** COMPANY=公司字段；REGION=区域字段（此时 regionId/regionName 有值） */
  target?: 'COMPANY' | 'REGION'
  regionId?: number | null
  regionName?: string
  op: 'ADD' | 'SUB' | 'SET'
  value: unknown
  before: unknown
  after: unknown
  roundNo: number
  createdAt: string
  /** ACTIVE=当前生效轮次；ROLLED_BACK=已回滚（旧轮效果转为审计历史） */
  roundStatus: 'ACTIVE' | 'ROLLED_BACK'
  isCurrent: boolean
  replayBefore?: unknown
  replayAfter?: unknown
}

/** 区域字段（每区域一套，实体字段不分财年） */
export interface RegionField {
  id: number
  key: string
  name: string
  fieldType: string
  defaultValue: unknown
  /** 比赛包 region-fields.json 的 visible 定义：false = 不在区域总览展示（仍参与公式与合同效果） */
  visible?: boolean
  timerEnabled?: boolean
  timerTrigger?: string
  timerOp?: 'SET' | 'ADD' | 'SUB' | ''
  timerValue?: unknown
  timerValueField?: string
  value: unknown
  updatedAt?: string
}

/** 当时值=审计；重演值=按当前内容重算（上游合同修改后自动同步） */
export interface LedgerNode {
  effectId: number
  contractId: number
  contractName: string
  unifiedNumber: string
  roundNo: number
  op: string
  value: unknown
  auditBefore: unknown
  auditAfter: unknown
  replayBefore: unknown
  replayAfter: unknown
}

export interface LedgerNonContractChange {
  id: number
  source: string
  sourceLabel: string
  op: string
  before: unknown
  after: unknown
  operator: string
  occurredAt: string
}

export interface LedgerChain {
  companyId: number
  fieldKey: string
  initialValue: unknown
  /** 字段真实值（手工修改 / 股票 / 公式重算都算数） */
  currentValue: unknown
  /** 只重演合同效果得到的值 */
  replayValue?: unknown
  /** currentValue - replayValue（非数值时为 null） */
  drift?: number | null
  /** 不入合同链的变更（手工修改 / 定时器 / 公式重算 / 补录同步） */
  nonContractChanges?: LedgerNonContractChange[]
  nodes: LedgerNode[]
}

export interface ContractLedger {
  chains: LedgerChain[]
  checks: ContractCheck[]
}

export interface ContractListPage {
  items: Contract[]
  total: number
  page: number
  pageSize: number
}

export interface CreateContractPayload {
  contractTypeKey: string
  pluginVersion?: string
  name?: string
  parties: Array<{ role: string; companyId: number }>
  inputs: Record<string, unknown>
  isBackfill?: boolean
  fiscalYearId?: number
}

export interface Company {
  id: number
  name: string
  industryKey: string
  teamId: number | null
  teamName?: string
  regionId: number | null
  status: string
  createdAt?: string
}

export interface CompanyField {
  key: string
  name: string
  type: string
  industryKey?: string
  isCalculated: boolean
  formula: string
  /** 展示分组（插件 FIELDS[].group）；空 = 其他 */
  group?: string
  /** 数值字段的可填范围（插件 meta.min / meta.max） */
  min?: number | null
  max?: number | null
  values: Record<string, unknown>
  /** 每个财年行的版本号（手工修改时做乐观锁校验） */
  versions?: Record<string, number>
}

export interface CompanyTable {
  company: Company
  table: string
  fields: CompanyField[]
}

export interface FiscalYear {
  id: number
  year: number
  status: 'OPEN' | 'CLOSED' | 'BACKFILL'
  statusLabel: string
  openedAt: string
  closedAt: string | null
  backupCount: number
  pendingContractCount?: number
}

export interface FiscalYearBackup {
  id: number
  companyId: number
  companyName: string
  snapshot: Record<string, unknown>
  createdAt: string
}

export type FiscalSnapshotStage = 'OPEN' | 'CLOSE'

export interface FiscalFieldSnapshotField {
  key: string
  name: string
  fieldType: string
  dataTable: string
  value: unknown
}

export interface FiscalFieldSnapshotSubject {
  id: number
  name: string
  fields: FiscalFieldSnapshotField[]
}

export interface FiscalFieldSnapshots {
  fiscalYear: {
    id: number
    year: number
    status: FiscalYear['status']
    statusLabel: string
  }
  stage: FiscalSnapshotStage
  stageLabel: string
  capturedAt: string | null
  companies: FiscalFieldSnapshotSubject[]
  regions: FiscalFieldSnapshotSubject[]
}

export interface ScoringCriterion {
  id: number
  name: string
  fieldKey: string
  aggregation: 'SUM' | 'LATEST' | 'AVERAGE'
  direction: 'HIGHER_BETTER' | 'LOWER_BETTER'
  weight: number
  enabled: boolean
}

/** 个人奖=1 人；集体奖=所选公司队伍全员 */
export type AwardKind = 'INDIVIDUAL' | 'COLLECTIVE'

export interface AwardDefinition {
  id: number
  name: string
  kind: AwardKind
  kindLabel: string
  description: string
  medalLevel: string | null
}

export interface ScoringConfig {
  criteria: ScoringCriterion[]
  awards: AwardDefinition[]
}

export interface SettlementEntry {
  companyId: number
  companyName: string
  rank: number
  score: number
  detail: Record<string, { value: number; normalized: number; weight: number; score: number }>
}

export interface SettlementPreviewEntry {
  companyId: number
  companyName: string
  rank: number
  score: number
  detail: Record<string, { value: number; normalized: number; weight: number; score: number }>
}

export interface SettlementPreview {
  criteria: Array<{
    id: number
    name: string
    fieldKey: string
    aggregation: string
    direction: string
    weight: number
  }>
  entries: SettlementPreviewEntry[]
  preview: boolean
}

export interface SettlementResult {
  incompleteDetail?: boolean
  run: { id: number; createdAt: string; criteria: unknown[] } | null
  entries: SettlementEntry[]
}

/** kind 为配置项判别符；awardKind 才是奖项类型 */
export type SettlementConfigPayload =
  | {
      kind: 'criterion'
      name: string
      fieldKey: string
      aggregation: ScoringCriterion['aggregation']
      direction: ScoringCriterion['direction']
      weight: number
    }
  | {
      kind: 'award'
      name: string
      awardKind: AwardKind
      description?: string
      medalLevel?: string
    }

export interface AwardCandidate {
  userId: number
  username: string
  displayName: string
  companyId: number | null
  companyName: string
}

export interface AwardGrant {
  id: number
  awardId: number
  awardName: string
  kind: AwardKind
  kindLabel: string
  medalLevel: string | null
  userId: number | null
  userName: string
  companyId: number | null
  companyName: string
  recipientCount: number
  note: string
  grantedByUsername: string
  grantedAt: string
}

export type AwardGrantPayload =
  | { awardId: number; userId: number }
  | { awardId: number; companyId: number; note?: string }

export interface AwardGrantResult {
  id: number
  recipientCount: number
  recipients: Array<{ userId: number; userName: string }>
}

export interface AwardInfo {
  companyId: number
  companyName: string
  rank: number
  score: number
  awardLevel: string
}

/** 集体奖对每个受益成员各记一条 */
/** 我的纪念票（加入比赛时定格的左侧票面） */
export interface MyTicket {
  competitionId: number
  competitionName: string
  ticketNo: number | null
  ticketImage: string
  identity: string
  identityLabel: string
  userName: string
  joinedAt: string
}

export interface AwardRecord {
  id: number
  competitionId: number
  competitionName: string
  teamName: string
  awardName: string
  awardKind: string
  awardKindLabel: string
  rank: number | null
  score: number | null
  medalId: number | null
  medalName: string | null
  detail: Record<string, unknown>
  createdAt: string
}

export interface MedalAsset {
  id: number
  awardLevel: string
  displayName: string
  displayAsset: string
  meta: Record<string, unknown>
}

export interface NetworkLogItem {
  id: number
  traceId: string
  occurredAt: string
  method: string
  path: string
  query: string
  status: number
  durationMs: number | null
  ip: string | null
  userId: number | null
  username: string | null
  competitionId: number | null
  deviceSnapshot: Record<string, string>
  payloadDigest: string
  responseDigest: string
}

export interface NetworkLogPage {
  total: number
  items: NetworkLogItem[]
}

export interface NetworkLogQuery {
  userId?: number
  competitionId?: number
  deviceId?: number
  traceId?: string
  status?: number
  method?: string
  path?: string
  from?: string
  to?: string
  limit?: number
  offset?: number
}

export interface AdminDevice {
  id: number
  userId: number
  username: string
  os: string
  browser: string
  screen: string
  ip: string | null
  ua: string
  firstLoginAt: string
  lastLoginAt: string
}

export interface FieldLogItem {
  id: number
  companyId: number | null
  companyName: string | null
  regionId?: number | null
  regionName?: string | null
  fieldKey: string
  dataTable: string
  event: 'VALUE_CHANGE' | 'SCHEMA_CHANGE'
  op: string
  before: unknown
  after: unknown
  source: string
  sourceLabel: string
  contractId: number | null
  roundNo: number
  operatorId: number | null
  operatorUsername: string
  deviceSnapshot: Record<string, string>
  traceId: string
  occurredAt: string
}

export interface FieldLogPage {
  total: number
  items: FieldLogItem[]
}

export interface FieldLogQuery {
  companyId?: number
  fieldKey?: string
  contractId?: number
  operatorId?: number
  source?: string
  event?: string
  traceId?: string
  from?: string
  to?: string
  limit?: number
  offset?: number
}

/** 字段日志「公司」筛选项：仅本比赛（且有字段日志）的公司 */
export interface FieldLogCompanyOption {
  id: number
  name: string
}

export type InmailKind = 'PERSONAL' | 'ANNOUNCE' | 'SYSTEM'

export interface InmailMessage {
  id: number
  kind: InmailKind
  kindLabel: string
  title: string
  body: string
  payload: Record<string, unknown>
  competitionId: number | null
  senderId: number | null
  senderName: string
  readAt: string | null
  createdAt: string
  recipients?: Array<{ userId: number; username: string; readAt: string | null }>
}

export interface InmailPage {
  total: number
  unread: number
  items: InmailMessage[]
}

export interface AuditLogItem {
  id: number
  action: string
  actorId: number | null
  actorUsername: string
  target: string
  payload: Record<string, unknown>
  traceId: string
  occurredAt: string
}

/** 列表/增量只带薄字段；Decimal 出站可能是数字字符串，运算前用 Number() 归一 */
export interface Stock {
  id: number
  code: string
  name: string
  currentPrice: number
  initPrice: number
  round: number
  changePct: number
  changePrice?: number
  updatedAt: string
  totalShares?: number
  initNetProfit?: number
  industryPE?: number
  currentCarbon?: number
  industryAvgCarbon?: number
  happiness?: number
}

export interface StockCandle {
  id?: number
  stockCode: string
  round: number
  open: number
  high: number
  low: number
  close: number
  changePct: number
  volume: number
  updatedAt?: string
}

export type StockOrderSide = 'BUY' | 'SELL'
export type StockOrderStatus = 'PENDING' | 'FILLED' | 'CANCELLED'

export interface StockOrder {
  id: number
  stockId: number
  stockCode: string
  /** 后端薄序列化可能不含名称，视图用代码兜底 */
  stockName?: string
  fundsAccountId: number
  side: StockOrderSide
  price: number
  quantity: number
  amount: number
  status: StockOrderStatus
  round: number
  createdAt: string
  updatedAt: string
}

export interface StockHolding {
  id: number
  fundsAccountId: number
  stockId: number
  stockCode: string
  stockName: string
  currentPrice?: number | null
  shares: number
  costPrice: number
  marketValue?: number | null
  updatedAt: string
}

export interface StockFundsAccount {
  id: number
  name: string
  ownerType: 'COMPANY' | 'USER'
  companyId: number | null
  userId: number | null
  cashBalance: number
  bindFieldId: number | null
  /** 绑定产业字段时的实时现金（优先于 cashBalance） */
  fieldBalance?: number | null
  updatedAt: string
}

export interface StockMarketOverview {
  round: number
  stockCount: number
  updatedAt: string
}

/** owner 匹配 user 或所辖公司 */
export interface StockBook {
  accounts: StockFundsAccount[]
  holdings: StockHolding[]
}

export interface PlaceStockOrderPayload {
  code: string
  side: StockOrderSide
  price: number | string
  quantity: number | string
}

export interface StockPage {
  total: number
  items: Stock[]
}

export interface StockOrderPage {
  total: number
  items: StockOrder[]
}

export interface StockRoundAdvanceResult {
  round?: number
  [key: string]: unknown
}

/** since 空 = snapshot（快照起步）；带 since = delta（游标合并） */
export interface StockSyncPage {
  mode: 'snapshot' | 'delta'
  serverTime: string
  /** v2 复合游标：续拉时原样回传给 since（缺省回退 serverTime，兼容旧响应） */
  cursor?: string
  round: number
  hasMore: boolean
  stocks: Stock[]
  candles: StockCandle[]
  orders: StockOrder[]
  holdings: StockHolding[]
  accounts: StockFundsAccount[]
}

/** POST/PATCH 与写回同名 camelCase；行业 PE 管理端为 industryPe、详情为 industryPE */
export interface StockAdmin {
  id?: number
  code: string
  name: string
  totalShares?: number | string | null
  initNetProfit?: number | string | null
  industryPe?: number | string | null
  industryPE?: number | string | null
  currentCarbon?: number | null
  industryAvgCarbon?: number | null
  happiness?: number | null
  initPrice?: number | string | null
  currentPrice?: number | string | null
  round?: number
  /** 行业 PE：多选「公司 × 产业字段」，PE = 选中值的平均 */
  peFieldRefs?: StockPeFieldRef[] | null
  carbonFieldRef?: string | null
  happinessFieldRef?: string | null
  industryAvgCarbonRefs?: string | null
  /** 后端按 peFieldRefs 计算出的有效 PE（详情才有） */
  effectivePb?: number
}

/** 行业 PE 绑定：某个公司的一个产业字段 */
export interface StockPeFieldRef {
  companyId: number
  fieldId: number
}

/** 行业 PE 多选候选：公司 × 数值型产业字段的当前值 */
export interface StockPeFieldOption extends StockPeFieldRef {
  companyName: string
  fieldKey: string
  fieldName: string
  value: number
}

export type StockAccountOwnerType = 'USER' | 'COMPANY'

export interface StockAccount {
  id?: number
  name: string
  ownerType: StockAccountOwnerType
  userId?: number | null
  companyId?: number | null
  cashBalance?: number | string | null
  bindFieldId?: number | null
}

export type BasedataTable =
  | 'fuels'
  | 'warehouses'
  | 'vehicles'
  | 'maps'
  | 'materials'
  | 'products'
  | 'parts'
  | 'infrastructures'
  | 'tech_trees'
  | 'production_lines'

export interface BasedataRow {
  id: number
  code?: string
  name?: string
  notes?: string
  unit?: string
  energyValue?: number
  price?: number
  capacity?: number
  regionCode?: string
  vehicleType?: string
  loadCapacity?: number
  speed?: number
  fuelCode?: string
  fuelConsumption?: number
  regionType?: string
  adjacentCodes?: string
  distance?: number
  basePrice?: number
  compatibleTypes?: string
  infraType?: string
  buildCost?: number
  maintenanceCost?: number
  prerequisiteCodes?: string
  researchCost?: number
  [key: string]: unknown
}

/** 工具箱计时器：名称 + 倒计时时长，前端按秒显示剩余 */
export interface CompetitionTimer {
  id: number
  name: string
  /** 倒计时总时长（秒） */
  durationSeconds: number
  /** 开始时间（ISO） */
  startedAt: string
  /** 结束时刻 = 开始 + 时长（ISO，服务端算好） */
  targetAt: string
  /** 剩余秒数（服务端快照；前端以 startedAt + durationSeconds 实时计算） */
  remainingSeconds?: number
  note?: string
  createdByUsername?: string
  createdAt?: string
  updatedAt?: string
}

export interface CreateTimerPayload {
  name: string
  durationSeconds: number
  note?: string
}

export interface BasedataPage {
  items: BasedataRow[]
  total: number
  page: number
  pageSize: number
}
