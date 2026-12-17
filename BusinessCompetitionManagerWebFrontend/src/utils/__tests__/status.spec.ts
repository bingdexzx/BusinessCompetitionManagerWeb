import { describe, expect, it } from 'vitest'
import {
  CONTRACT_STATUS_META,
  competitionStatusTagType,
  contractStatusMeta,
} from '../status'

describe('合同状态元数据', () => {
  it('已知状态返回共享映射里的文案与色系', () => {
    expect(contractStatusMeta('POSTED')).toEqual(CONTRACT_STATUS_META.POSTED)
    expect(contractStatusMeta('POSTED')).toEqual({ label: '已落账', type: 'success' })
    expect(contractStatusMeta('DRAFT')).toEqual({ label: '草稿', type: 'info' })
  })

  it('未知状态回退为原值 + info', () => {
    expect(contractStatusMeta('SOMETHING_NEW')).toEqual({ label: 'SOMETHING_NEW', type: 'info' })
  })
})

describe('比赛状态标签色', () => {
  it('按生命周期链区分', () => {
    expect(competitionStatusTagType('ENROLLING')).toBe('warning')
    expect(competitionStatusTagType('RUNNING')).toBe('success')
    expect(competitionStatusTagType('SETTLING')).toBe('warning')
    expect(competitionStatusTagType('CLOSED')).toBe('info')
  })

  it('未知状态回退 info', () => {
    expect(competitionStatusTagType('CREATED')).toBe('info')
    expect(competitionStatusTagType('')).toBe('info')
  })
})
