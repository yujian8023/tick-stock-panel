import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  mergeQuoteRow,
  normalizeIndexDailyRow,
  quoteToKlineRow,
  quoteTime,
} from './topbotIndexLive'
import type { IndexQuote, KlineRow } from '@/lib/api'

const SYMBOL = '000001.SH'

function daily(date: string, close: number): KlineRow {
  return { date, open: close - 1, high: close + 2, low: close - 2, close, volume: 1000 }
}

function quote(over: Partial<IndexQuote> = {}): IndexQuote {
  return {
    symbol: SYMBOL,
    last_price: 3553.87,
    close: 3553.87,
    prev_close: 3557.74,
    open: 3548.47,
    high: 3562.59,
    low: 3548.35,
    volume: 26_472_558_000,
    amount: 370_050_900_000,
    change_pct: -0.108777,
    timestamp: 1_798_434_827_000,
    ...over,
  }
}

describe('topbotIndexLive', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    // 2026-12-28 13:00 北京时间
    vi.setSystemTime(new Date('2026-12-28T05:00:00.000Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('日线 change_pct 小数归一化为百分数', () => {
    const row = normalizeIndexDailyRow({ ...daily('2026-12-25', 3557.74), change_pct: 0.0039 })
    expect(row.change_pct).toBeCloseTo(0.39, 6)
  })

  it('实时报价转当日 K：按北京日期、成交量转手、涨跌幅已是百分数', () => {
    const row = quoteToKlineRow(quote(), '', true)
    expect(row).not.toBeNull()
    expect(row!.date).toBe('2026-12-28')
    expect(row!.close).toBe(3553.87)
    expect(row!.volume).toBe(264_725_580)
    expect(row!.change_pct).toBeCloseTo(-0.108777, 6)
    expect(row!.is_realtime).toBe(true)
    expect(quoteTime(quote())).toBe('13:13:47')
  })

  it('同日实时报价覆盖最后一行，保留日线其他字段', () => {
    const rows = [daily('2026-12-25', 3557.74), { ...daily('2026-12-28', 3556.06), ma5: 3575.842 }]
    const merged = mergeQuoteRow(rows, quoteToKlineRow(quote(), '', true))
    expect(merged).toHaveLength(2)
    expect(merged[1].date).toBe('2026-12-28')
    expect(merged[1].close).toBe(3553.87)
    expect(merged[1].ma5).toBe(3575.842)
    expect(merged[1].is_realtime).toBe(true)
  })

  it('报价日期早于日线时不回退历史', () => {
    const rows = [daily('2026-12-25', 3557.74), daily('2026-12-28', 3556.06)]
    const stale = quoteToKlineRow(quote({ timestamp: 1_798_186_160_000 }), '', true)
    expect(mergeQuoteRow(rows, stale)).toEqual(rows)
  })

  it('新交易日追加并裁剪到窗口长度', () => {
    const rows = [daily('2026-12-24', 3583.72), daily('2026-12-25', 3557.74)]
    const merged = mergeQuoteRow(rows, quoteToKlineRow(quote(), '', true), 2)
    expect(merged).toHaveLength(2)
    expect(merged[0].date).toBe('2026-12-25')
    expect(merged[1].date).toBe('2026-12-28')
  })

  it('盘后/非当日报价不标记实时', () => {
    const row = quoteToKlineRow(quote({ timestamp: 1_798_186_160_000 }), '', true)
    expect(row!.date).toBe('2026-12-25')
    expect(row!.is_realtime).toBe(false)
  })
})
