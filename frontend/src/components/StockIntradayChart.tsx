import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, Loader2, WifiOff } from 'lucide-react'
import { api, type MinuteKlineRow } from '@/lib/api'
import { klineMinuteQueryOptions, minuteRefetchInterval } from '@/lib/kline'
import { EChartsIntraday } from '@/components/EChartsIntraday'
import { TFitBadge, tFitPollMs } from '@/components/TFitBadge'
import { TStrategyLabRow } from '@/components/TStrategyLabRow'
import { cn } from '@/lib/cn'
import type { DailySummary } from '@/lib/intraday-chart'

interface Props {
  symbol: string
  date: string | null
  height?: number
  prevClose?: number
  dailySummary?: DailySummary
  className?: string
  onPriceHover?: (price: number | null) => void
  onPriceDoubleClick?: (price: number, currentPrice: number) => void
  currentPrice?: number
  priceLines?: { value: number; label?: string; color?: string }[]
  /** 自动刷新间隔(ms)。undefined/0 = 不轮询(默认)。个股对话框盘中实时刷新时传入。 */
  refetchIntervalMs?: number
}

export function StockIntradayChart({
  symbol,
  date,
  height = 520,
  prevClose,
  dailySummary,
  className,
  onPriceHover,
  onPriceDoubleClick,
  currentPrice,
  priceLines,
  refetchIntervalMs,
}: Props) {
  const qc = useQueryClient()
  const [refreshing, setRefreshing] = useState(false)

  const minute = useQuery({
    // 轮询上下文 (个股详情) 传 live: 当日盘中后端直接实时拉取最新K,
    // 避免读到分钟增量落盘的上一轮本地分区; 历史日期后端自行忽略 live。
    ...klineMinuteQueryOptions(symbol, date ?? undefined, refetchIntervalMs != null),
    enabled: !!symbol && !!date,
    refetchInterval: minuteRefetchInterval(refetchIntervalMs),
  })

  // 「重新获取」= 重跑同一读取：后端会在本地缺失时依次回退付费源与免费源，
  // 不需要前端再触发落库写入（免费档也没有写权限）。
  const refreshMinute = async () => {
    setRefreshing(true)
    try {
      await qc.invalidateQueries({ queryKey: ['kline-minute', symbol] })
      await minute.refetch()
    } finally {
      setRefreshing(false)
    }
  }

  const minuteRows: MinuteKlineRow[] = useMemo(() => minute.data?.rows ?? [], [minute.data?.rows])
  const isFreeSource = minute.data?.source === 'free'
  // 指数分钟K无本地存储且不支持落库获取 (后端 sync_minute_single 显式拒绝), 不显示获取按钮
  const isIndex = minute.data?.asset_type === 'index'

  // 做T分时信号 (A档): 有分钟数据才拉取; 盘中跟随分时刷新节奏
  const tSignals = useQuery({
    queryKey: ['t-signals', symbol, date],
    queryFn: () => api.intradayTSignals(symbol, date ?? undefined),
    enabled: !!symbol && !!date && minuteRows.length > 0,
    refetchInterval: minuteRefetchInterval(refetchIntervalMs),
  })

  // 打开即补齐: 右栏没有分钟数据时 tSignals 不会发请求, 画像也就无从触发补齐,
  // 所以这里挂一条独立的 t-fit 查询 (有分钟数据后改由 tSignals 携带, 不重复请求)。
  const tFit = useQuery({
    // 'auto' 后缀: 与「分时」tab (MultiDay, auto_backfill=false) 的缓存条目分开,
    // 否则同一 key 下两个 queryFn 会互相覆盖, 补齐行为不稳定
    queryKey: ['intraday-t-fit', symbol, 'auto'],
    queryFn: () => api.intradayTFit(symbol),
    enabled: !!symbol && !isIndex && minuteRows.length === 0,
    staleTime: 60_000,
    refetchInterval: (q) => tFitPollMs(q.state.data, q.state.dataUpdateCount),
  })

  // 补齐完成 (画像从"样本不足"变为可用) 后拉一次分钟数据与信号, 让分时图自动出现
  const fitReadyRef = useRef(false)
  useEffect(() => {
    const d = tFit.data
    if (!d) return
    const ready = !d.insufficient
    if (ready && !fitReadyRef.current) {
      fitReadyRef.current = true
      qc.invalidateQueries({ queryKey: ['kline-minute', symbol] })
      qc.invalidateQueries({ queryKey: ['t-signals', symbol] })
    } else if (!ready) {
      fitReadyRef.current = false
    }
  }, [tFit.data, qc, symbol])

  useEffect(() => {
    onPriceHover?.(null)
  }, [date, onPriceHover])

  // 数据可用性提示：只在交易时段有意义，非交易时段不打扰
  const dataHint = useMemo(() => {
    const ds = tSignals.data?.data_status
    if (!ds || !ds.is_trading_hours) return null
    if (ds.minute_bars === 0) {
      const reason = ds.stale_reason === 'st_or_delisted'
        ? 'ST/退市警示股不做做T信号'
        : '该股今日分钟数据未取到（数据源未提供），做T 信号不可用'
      return { tone: 'warn' as const, text: reason }
    }
    if (!ds.quote_enabled) {
      return { tone: 'info' as const, text: '实时行情未开启，做T 信号基于最近落库数据，可能有延迟' }
    }
    if (ds.quote_age_ms != null && ds.quote_age_ms > 120_000) {
      const mins = Math.floor(ds.quote_age_ms / 60_000)
      return { tone: 'warn' as const, text: `实时行情已 ${mins} 分钟未更新（数据源可能断供），做T 信号可能滞后` }
    }
    if (ds.last_bar_at) {
      const lastAt = new Date(ds.last_bar_at.replace(' ', 'T')).getTime()
      const lagMin = Math.floor((Date.now() - lastAt) / 60_000)
      if (Number.isFinite(lagMin) && lagMin > 10) {
        return {
          tone: 'warn' as const,
          text: `分时数据停在 ${ds.last_bar_time ?? ''}（约 ${lagMin} 分钟前），信号可能不完整`,
        }
      }
    }
    return null
  }, [tSignals.data])

  if (!symbol || !date) return null

  const fit = tSignals.data?.fit ?? tFit.data
  // 画像卡占约 58px, 有画像时压缩图表高度, 保持与左侧日K大致等高
  const chartHeight = fit ? Math.max(200, height - 58) : height

  return (
    <div className={className} style={{ height, flexShrink: 0 }}>
      {minute.isLoading && <div className="text-xs text-muted py-2">分时加载中…</div>}
      {!minute.isLoading && minuteRows.length === 0 && (
        <>
          {refreshing ? (
            <div className="flex items-center justify-center h-full gap-2 text-xs text-accent">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              <span>正在获取分钟K数据…</span>
            </div>
          ) : isIndex ? (
            // 指数: 分钟K仅支持实时读取, 无落库获取入口
            <div className="flex items-center justify-center h-full text-xs text-muted">指数暂无分钟数据</div>
          ) : (
            // 后端已用本地 → 付费源 → 免费源(新浪) 三级兜底, 走到这里说明这一天
            // 本地和免费源都没有 (停牌/复牌延迟/更早日期的 5 分钟窗口之外)。
            <div className="flex flex-col items-center justify-center h-full gap-2">
              <div className="text-xs text-muted">该日暂无分钟数据</div>
              <div className="text-[11px] text-muted">本地与免费数据源均未提供该交易日</div>
              <button
                onClick={() => refreshMinute()}
                className="mt-1 px-4 py-1.5 rounded-btn bg-elevated text-secondary text-xs font-medium hover:bg-elevated/80 transition-colors duration-150"
              >
                重新获取
              </button>
            </div>
          )}
        </>
      )}
      {minuteRows.length > 0 && (
        <>
          {isFreeSource && (
            <div
              className="mb-1 inline-flex items-center rounded border border-border/70 px-1.5 py-px text-[10px] text-muted"
              title="本地暂无该交易日分钟数据，已用新浪免费源只读兜底；免费源不落库，不参与做T信号"
            >
              免费源 · 新浪{minute.data?.granularity === 5 ? '5' : '1'}分钟K
            </div>
          )}
          {dataHint && (
            <div
              role="status"
              className={cn(
                'mb-2 flex items-start gap-1.5 rounded-btn border px-2.5 py-1.5 text-[11px] leading-relaxed',
                dataHint.tone === 'warn'
                  ? 'border-warning/30 bg-warning/10 text-warning'
                  : 'border-border bg-elevated/50 text-muted',
              )}
            >
              {dataHint.tone === 'warn'
                ? <WifiOff className="mt-px h-3.5 w-3.5 shrink-0" />
                : <AlertTriangle className="mt-px h-3.5 w-3.5 shrink-0" />}
              <span>{dataHint.text}</span>
            </div>
          )}
          {fit && <TFitBadge fit={fit} className="mb-2" />}
          <TStrategyLabRow symbol={symbol} />
          <EChartsIntraday
            data={minuteRows}
            height={chartHeight}
            prevClose={minute.data?.prev_close ?? prevClose}
            dailySummary={dailySummary}
            date={date}
            priceLimit={minute.data?.price_limit ?? undefined}
            onPriceHover={onPriceHover}
            onPriceDoubleClick={onPriceDoubleClick}
            currentPrice={currentPrice}
            priceLines={priceLines}
            tSignals={tSignals.data?.signals ?? []}
            tCoefficients={tSignals.data?.coefficients}
          />
        </>
      )}
    </div>
  )
}
