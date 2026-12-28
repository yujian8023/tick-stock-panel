import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Loader2, RefreshCw } from 'lucide-react'
import { api, type MarketMetricItem } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { useQuoteStatus } from '@/lib/useSharedQueries'
import { TopBotIndexChart } from './TopBotIndexChart'
import { buildHitMarkers } from './topbotHits'
import {
  TOPBOT_CHART_WINDOW,
  mergeQuoteRow,
  normalizeIndexDailyRow,
  quoteTime,
  quoteToKlineRow,
} from './topbotIndexLive'

const SYMBOL = '000001.SH'
const HISTORY_DAYS = 1900
const CHART_WINDOW = TOPBOT_CHART_WINDOW
const STATS_WINDOW = 250
/** 同侧至少 2 个指标同时击中才画标记；单指标连续命中太密，会把 K 线糊满。 */
const MIN_MARKER_HITS = 2

function fmt(v: number | null | undefined, digits = 2) {
  if (v == null || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}

function fmtPct(v: number | null | undefined) {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`
}

function Stat({
  label,
  value,
  sub,
  subTone = 'muted',
}: {
  label: string
  value: string
  sub: string
  subTone?: 'up' | 'down' | 'muted'
}) {
  const tone =
    subTone === 'up' ? 'text-rose-500' : subTone === 'down' ? 'text-sky-600' : 'text-muted'
  return (
    <div className="min-w-0">
      <div className="text-[10px] text-muted">{label}</div>
      <div className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">{value}</div>
      <div className={`mt-0.5 text-[10px] tabular-nums ${tone}`}>{sub}</div>
    </div>
  )
}

/** 顶底命中条右侧展开区：上证日 K + 历史顶底击中峰值标记 */
export function TopBotIndexPanel({ metrics }: { metrics: MarketMetricItem[] }) {
  const quoteStatus = useQuoteStatus()
  const indexQuery = useQuery({
    queryKey: QK.indexDailyLast(SYMBOL, HISTORY_DAYS),
    queryFn: () => api.indexDaily(SYMBOL, HISTORY_DAYS),
    staleTime: 5 * 60 * 1000,
    retry: 1,
  })

  // 只取单只指数的实时报价：由此前的日线全量轮询改为独立轻量 query。
  // SSE quotes_updated 会按 'index-quotes' 前缀自动失效；另加盘中 6s 兜底，
  // 保证全局「实时行情」关闭时展开面板仍能更新（关闭后不轮询，避免空转）。
  const quoteQuery = useQuery({
    queryKey: [...QK.indexQuotes, 'topbot-index', SYMBOL],
    queryFn: () => api.indexQuotes([SYMBOL]),
    staleTime: 5_000,
    refetchInterval: quoteStatus.data?.is_trading_hours ? 6_000 : false,
    retry: 1,
  })

  const historyQuery = useQuery({
    queryKey: QK.topbotHistory(CHART_WINDOW),
    queryFn: () => api.marketMetricsTopbotHistory(CHART_WINDOW),
    staleTime: 5 * 60 * 1000,
    retry: 1,
  })

  const baseRows = useMemo(() => {
    const raw = indexQuery.data?.rows ?? []
    return [...raw]
      .filter(r => r?.date != null && Number.isFinite(Number(r.close)))
      .sort((a, b) => String(a.date).localeCompare(String(b.date)))
      .map(normalizeIndexDailyRow)
      .slice(-CHART_WINDOW)
  }, [indexQuery.data])

  const quote = useMemo(
    () => quoteQuery.data?.rows?.find(r => r.symbol === SYMBOL),
    [quoteQuery.data],
  )

  const quoteRow = useMemo(() => {
    if (!quote) return null
    const fallbackDate = String(baseRows[baseRows.length - 1]?.date ?? '').slice(0, 10)
    return quoteToKlineRow(quote, fallbackDate, quoteQuery.data?.source === 'realtime')
  }, [quote, quoteQuery.data?.source, baseRows])

  const chartRows = useMemo(
    () => mergeQuoteRow(baseRows, quoteRow),
    [baseRows, quoteRow],
  )

  const statsRows = useMemo(
    () => chartRows.slice(-STATS_WINDOW),
    [chartRows],
  )

  const stats = useMemo(() => {
    if (statsRows.length < 2) return null
    const last = statsRows[statsRows.length - 1]
    const prev = statsRows[statsRows.length - 2]
    const close = Number(last.close)
    const prevClose = Number(prev.close)
    const changePct =
      last.change_pct != null && Number.isFinite(Number(last.change_pct))
        ? Number(last.change_pct)
        : prevClose > 0
          ? (close / prevClose - 1) * 100
          : null

    const closes = statsRows.map(r => Number(r.close)).filter(v => Number.isFinite(v))
    const high250 = closes.length ? Math.max(...closes) : null
    const low250 = closes.length ? Math.min(...closes) : null
    const ma250 = closes.length
      ? closes.reduce((sum, v) => sum + v, 0) / closes.length
      : null

    return {
      close,
      changePct,
      high250,
      low250,
      ma250,
      fromHigh: high250 ? (close / high250 - 1) * 100 : null,
      fromLow: low250 ? (close / low250 - 1) * 100 : null,
      maDev: ma250 ? (close / ma250 - 1) * 100 : null,
      asOf: String(last.date).slice(0, 10),
      liveTime: quoteTime(quote),
      isLive: Boolean(last.is_realtime),
      firstDate: String(statsRows[0].date).slice(0, 10),
      lastDate: String(last.date).slice(0, 10),
      count: statsRows.length,
    }
  }, [statsRows, quote])

  const activeKeys = useMemo(() => new Set(metrics.map(m => m.key)), [metrics])
  const metricNames = useMemo(
    () => Object.fromEntries(metrics.map(m => [m.key, m.name])) as Record<string, string>,
    [metrics],
  )
  const markers = useMemo(
    () => buildHitMarkers(historyQuery.data?.rows ?? [], activeKeys, MIN_MARKER_HITS),
    [historyQuery.data, activeKeys],
  )

  if (indexQuery.isLoading) {
    return (
      <div className="flex items-center gap-2 py-4 text-xs text-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        加载上证指数…
      </div>
    )
  }

  if (indexQuery.isError || !stats) {
    return (
      <div className="flex flex-wrap items-center gap-2 py-4 text-xs text-muted">
        <span>上证指数暂不可用。</span>
        <button
          type="button"
          onClick={() => void indexQuery.refetch()}
          className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-1 text-[10px] text-secondary hover:bg-base"
        >
          <RefreshCw className="h-3 w-3" />
          重试
        </button>
      </div>
    )
  }

  const changeTone = stats.changePct == null ? 'muted' : stats.changePct >= 0 ? 'up' : 'down'

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-[11px] font-medium text-secondary">
            <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
            上证指数
            <span className="font-normal text-muted">000001.SH</span>
            {stats.isLive && (
              <span className="inline-flex items-center gap-1 rounded-full bg-rose-500/10 px-1.5 py-0.5 text-[10px] font-normal text-rose-500">
                <span className="h-1 w-1 animate-pulse rounded-full bg-rose-500" />
                实时
              </span>
            )}
          </div>
          <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <span className="text-xl font-semibold tabular-nums leading-none text-foreground">
              {fmt(stats.close)}
            </span>
            <span
              className={`text-xs font-medium tabular-nums ${
                changeTone === 'up'
                  ? 'text-rose-500'
                  : changeTone === 'down'
                    ? 'text-sky-600'
                    : 'text-muted'
              }`}
            >
              {fmtPct(stats.changePct)}
            </span>
            <span className="text-[10px] tabular-nums text-muted">
              截至 {stats.asOf}{stats.isLive && stats.liveTime ? ` ${stats.liveTime}` : ''}
            </span>
          </div>
        </div>

        <span className="inline-flex items-center rounded-full border border-border px-2.5 py-1 text-[10px] text-muted">
          默认最近1年 · 拖动时间轴看近5年
        </span>
      </div>

      <div className="grid grid-cols-2 gap-x-5 gap-y-3 sm:grid-cols-4">
        <Stat label="近1年收盘高" value={fmt(stats.high250)} sub={`距高 ${fmtPct(stats.fromHigh)}`} subTone="down" />
        <Stat label="近1年收盘低" value={fmt(stats.low250)} sub={`距低 ${fmtPct(stats.fromLow)}`} />
        <Stat label="年线 MA250" value={fmt(stats.ma250)} sub={`偏离 ${fmtPct(stats.maDev)}`} subTone={stats.maDev != null && stats.maDev < 0 ? 'down' : 'up'} />
        <div className="min-w-0">
          <div className="text-[10px] text-muted">近1年区间</div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">
            {stats.firstDate.slice(2)} ~ {stats.lastDate.slice(2)}
          </div>
          <div className="mt-0.5 text-[10px] tabular-nums text-muted">{stats.count} 个交易日</div>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[10px] text-muted">
        <span>
          日K · 近5年 {chartRows.length} 个交易日 · 默认显示最近1年
          {stats.isLive ? ' · 当日实时' : ''}
        </span>
        <span className="inline-flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-rose-500" />
            顶击中
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="inline-block h-1.5 w-1.5 rounded-full bg-sky-600" />
            底击中
          </span>
          <span>同侧 ≥{MIN_MARKER_HITS} 个指标</span>
        </span>
      </div>

      <TopBotIndexChart rows={chartRows} markers={markers} metricNames={metricNames} />

      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[10px] text-muted">
        <span>红涨绿跌；三角为连续击中区间的峰值日，不是买卖信号。</span>
        {historyQuery.isError && (
          <button
            type="button"
            onClick={() => void historyQuery.refetch()}
            className="text-[10px] text-accent hover:underline"
          >
            击中标记暂不可用，重试
          </button>
        )}
      </div>
    </div>
  )
}
