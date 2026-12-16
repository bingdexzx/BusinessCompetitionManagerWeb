/** K 线首拉起点（拷问决策⑤）：后端 /candles 是 round > fromRound 的升序 keyset，
 * 不带 fromRound 会拿到最旧的 limit 根。首拉应从当前轮次往前取最近 count 根。 */
export function initialCandleFromRound(currentRound: number, count: number): number {
  const round =
    Number.isFinite(currentRound) && currentRound > 0 ? Math.floor(currentRound) : 0
  const size = Number.isFinite(count) && count >= 1 ? Math.floor(count) : 1
  return Math.max(0, round - size + 1)
}
