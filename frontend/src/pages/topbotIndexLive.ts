/**
 * 顶底命中 · 上证指数面板的实时数据合并。
 *
 * 日线接口给出 1900 天历史（含盘后 enriched），实时行情接口只给出单只指数的最新报价。
 * 这里不重拉历史，只把最新报价覆盖到当日日 K，供头部统计和图表最后一根蜡烛使用。
 */
import type { IndexQuote, KlineRow } from '@/lib/api'
import { cnToday } from '@/lib/format'

export const TOPBOT_CHART_WINDOW = 1250

const CN_DATE = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric', month: '2-digit', day: '2-digit',
})
const CN_TIME = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Shanghai',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false,
})

function num(v: number | null | undefined): number | null {
  return v != null && Number.isFinite(Number(v)) ? Number(v) : null
}

function epochMs(v: number | null | undefined): number | null {
  const ts = num(v)
  if (ts == null) return null
  // 兼容秒/毫秒时间戳
  return ts > 1e12 ? ts : ts * 1000
}

export function quoteDate(q: IndexQuote): string {
  if (q.date) return String(q.date).slice(0, 10)
  const ms = epochMs(q.timestamp)
  if (ms == null) return ''
  return CN_DATE.format(new Date(ms))
}

export function quoteTime(q: IndexQuote | undefined): string {
  const ms = epochMs(q?.timestamp)
  return ms == null ? '' : CN_TIME.format(new Date(ms))
}

/**
 * 指数日线的 change_pct 是小数 (0.01 = 1%)，实时行情接口已转成百分数。
 * 图表和头部统一按百分数消费，此处只归一化日线侧。
 */
export function normalizeIndexDailyRow(r: KlineRow): KlineRow {
  const cp = num(r.change_pct)
  return { ...r, change_pct: cp == null ? undefined : cp * 100 }
}

/** 实时指数报价 → 当日日 K。成交量按日线口径由股转手 (/100)。 */
export function quoteToKlineRow(
  q: IndexQuote,
  fallbackDate: string,
  realtime: boolean,
): KlineRow | null {
  const close = num(q.last_price ?? q.close)
  if (close == null || close <= 0) return null
  const date = quoteDate(q) || fallbackDate
  if (!date) return null
  const prevClose = num(q.prev_close)
  const changePct = num(q.change_pct) ?? (prevClose ? (close / prevClose - 1) * 100 : null)
  const open = num(q.open)
  const high = num(q.high)
  const low = num(q.low)
  const volume = num(q.volume)
  return {
    symbol: q.symbol,
    date,
    open: open != null && open > 0 ? open : close,
    high: high != null && high > 0 ? high : close,
    low: low != null && low > 0 ? low : close,
    close,
    volume: volume != null ? volume / 100 : undefined,
    amount: num(q.amount) ?? undefined,
    change_pct: changePct ?? undefined,
    is_live: true,
    is_realtime: realtime && date === cnToday(),
    quote_ts: q.timestamp ?? undefined,
  }
}

/** 用实时报价覆盖/追加日 K 最后一行；报价日期早于日线时不回退历史。 */
export function mergeQuoteRow(
  rows: KlineRow[],
  quoteRow: KlineRow | null,
  window = TOPBOT_CHART_WINDOW,
): KlineRow[] {
  if (!quoteRow) return rows
  const last = rows[rows.length - 1]
  if (!last) return [quoteRow]
  const lastDate = String(last.date).slice(0, 10)
  if (quoteRow.date > lastDate) return [...rows, quoteRow].slice(-window)
  if (quoteRow.date < lastDate) return rows
  const merged: KlineRow = { ...last, date: lastDate }
  for (const key of ['open', 'high', 'low', 'close', 'volume', 'amount', 'change_pct'] as const) {
    const v = quoteRow[key]
    if (v != null) (merged as Record<string, unknown>)[key] = v
  }
  merged.is_live = true
  merged.is_realtime = quoteRow.is_realtime
  if (quoteRow.quote_ts != null) merged.quote_ts = quoteRow.quote_ts
  return [...rows.slice(0, -1), merged]
}
