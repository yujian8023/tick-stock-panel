import { SIGNAL_TRIGGERS, type SignalTrigger } from './marketSignalTriggers'

/** 与顶底命中条相同的闭开区间判定；最高档包含 100。 */
export function inBand(v: number, t: SignalTrigger) {
  return t.bands.some(([lo, hi]) => v >= lo && (hi >= 100 ? v <= 100 : v < hi))
}

export interface HitDayInput {
  date: string
  pcts: Record<string, number | null | undefined>
  variants?: Record<string, number | null | undefined>
}

export type HitSide = 'bot' | 'top'

export interface HitMarker {
  /** 标记日：连续击中区间内命中数最多的那天 */
  date: string
  side: HitSide
  count: number
  keys: string[]
}

/** 某一天、某一侧命中的指标 key；只统计当前页面仍在展示的指标。 */
export function hitKeysForSide(
  day: HitDayInput,
  side: HitSide,
  activeKeys: Set<string>,
): string[] {
  const hits: string[] = []
  for (const key of Object.keys(SIGNAL_TRIGGERS)) {
    if (!activeKeys.has(key)) continue
    const t = SIGNAL_TRIGGERS[key][side]
    if (!t) continue
    const v = t.source ? day.variants?.[t.source] : day.pcts[key]
    if (v == null || !Number.isFinite(v)) continue
    if (inBand(v, t)) hits.push(key)
  }
  return hits
}

/**
 * 把逐日命中压成标记：同一侧连续命中的区间只保留峰值日，且峰值至少 `minCount` 个指标。
 *
 * 不逐日画点：底侧 dd250/ma60_dev 等档位会连续数周甚至数月不退出，
 * 250 个交易日里 230 天都有至少 1 个命中，逐日画会把 K 线糊满。
 */
export function buildHitMarkers(
  rows: HitDayInput[],
  activeKeys: Set<string>,
  minCount = 2,
): HitMarker[] {
  const out: HitMarker[] = []

  for (const side of ['bot', 'top'] as const) {
    let run: { peakDate: string; peakKeys: string[] } | null = null
    const flush = () => {
      if (run && run.peakKeys.length >= minCount) {
        out.push({ date: run.peakDate, side, count: run.peakKeys.length, keys: run.peakKeys })
      }
      run = null
    }

    for (const day of rows) {
      const keys = hitKeysForSide(day, side, activeKeys)
      if (keys.length === 0) {
        flush()
        continue
      }
      if (!run || keys.length > run.peakKeys.length) {
        run = { peakDate: day.date, peakKeys: keys }
      }
    }
    flush()
  }

  return out.sort((a, b) => a.date.localeCompare(b.date) || a.side.localeCompare(b.side))
}
