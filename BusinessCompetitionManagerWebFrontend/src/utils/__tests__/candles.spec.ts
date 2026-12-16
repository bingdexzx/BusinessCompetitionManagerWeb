import { describe, expect, it } from 'vitest'
import { initialCandleFromRound } from '../candles'

describe('initialCandleFromRound（K 线首拉起点，拷问决策⑤）', () => {
  it('当前轮次足够大时：取最近 count 根（fromRound = round - count + 1，后端 round > fromRound 升序）', () => {
    expect(initialCandleFromRound(600, 500)).toBe(101)
    expect(initialCandleFromRound(502, 500)).toBe(3)
  })

  it('轮次不足 count 根时从 0 开始，不出现负数', () => {
    expect(initialCandleFromRound(300, 500)).toBe(0)
    expect(initialCandleFromRound(1, 500)).toBe(0)
  })

  it('轮次未知（0/负数/非有限数）时从 0 开始，行为与旧版一致', () => {
    expect(initialCandleFromRound(0, 500)).toBe(0)
    expect(initialCandleFromRound(-5, 500)).toBe(0)
    expect(initialCandleFromRound(Number.NaN, 500)).toBe(0)
  })

  it('count 非法时按 1 根处理（取当前轮次本身）', () => {
    expect(initialCandleFromRound(600, 0)).toBe(600)
    expect(initialCandleFromRound(600, -3)).toBe(600)
    expect(initialCandleFromRound(600, Number.NaN)).toBe(600)
  })
})
