/** 业务状态 → 展示元数据（标签文案与色系），跨视图共享，避免各页各写一份。 */

export type TagType = 'primary' | 'success' | 'warning' | 'info' | 'danger'

export interface StatusMeta {
  label: string
  type: TagType
}

export const CONTRACT_STATUS_META: Record<string, StatusMeta> = {
  BACKFILL_REVIEW: { label: '补录待审核', type: 'warning' },
  DRAFT: { label: '草稿', type: 'info' },
  PENDING_PARTY: { label: '待确认', type: 'warning' },
  PENDING_EXEC: { label: '待执行', type: 'primary' },
  EXECUTED: { label: '已执行', type: 'primary' },
  POSTED: { label: '已落账', type: 'success' },
  MOD_APPLYING: { label: '修改申请中', type: 'warning' },
  MOD_EDITING: { label: '修改中', type: 'warning' },
  MOD_REVIEWING: { label: '修改内容待审核', type: 'warning' },
  MOD_SIGNING: { label: '修改待重新签署', type: 'warning' },
  TERM_REVIEW: { label: '终止待审核', type: 'warning' },
  EXEC_FAILED: { label: '执行失败', type: 'danger' },
  CANCELLED: { label: '已取消', type: 'info' },
}

export function contractStatusMeta(status: string): StatusMeta {
  return CONTRACT_STATUS_META[status] ?? { label: status, type: 'info' }
}

export function contractDisplayStatus(row?: {
  status: string
  fiscalYearClosed?: boolean
  isBackfill?: boolean
} | null): StatusMeta {
  if (row?.status === 'PENDING_PARTY' && row.fiscalYearClosed && !row.isBackfill) {
    return { label: '签署已过期', type: 'info' }
  }
  return contractStatusMeta(row?.status ?? '')
}

export function competitionStatusTagType(status: string): TagType {
  switch (status) {
    case 'ENROLLING':
      return 'warning'
    case 'RUNNING':
      return 'success'
    case 'SETTLING':
      return 'warning'
    case 'CLOSED':
      return 'info'
    default:
      return 'info'
  }
}
