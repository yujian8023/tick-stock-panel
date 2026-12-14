import { useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, Loader2, Lock, RefreshCw, Search } from 'lucide-react'
import { api, type IndexInstrument, type KlineRow, type MinuteKlineRow } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { setPageContext } from '@/custom/assistant/store'
import { useCapabilities } from '@/lib/useSharedQueries'
import { EChartsCandlestick, type OHLC } from '@/components/EChartsCandlestick'
import { EChartsIntraday } from '@/components/EChartsIntraday'
import { IndexMarketProfilePanel } from '@/components/IndexMarketProfilePanel'
import { CoverageNotice } from '@/components/CoverageNotice'
import { cnToday } from '@/lib/format'

function defaultRange() {
  const now = new Date()
  const end = now.toISOString().slice(0, 10)
  const s = new Date(now)
  s.setMonth(s.getMonth() - 6)
  return { start: s.toISOString().slice(0, 10), end }
}

function toOHLC(rows: KlineRow[]): OHLC[] {
  return rows
    .filter(r => r?.date != null && r.open != null && r.close != null)
    .map(r => ({
      date: typeof r.date === 'string' ? r.date.slice(0, 10) : String(r.date),
      open: Number(r.open),
      high: Number(r.high),
      low: Number(r.low),
      close: Number(r.close),
      volume: Number(r.volume ?? 0),
      ma5: r.ma5 != null ? Number(r.ma5) : null,
      ma10: r.ma10 != null ? Number(r.ma10) : null,
      ma20: r.ma20 != null ? Number(r.ma20) : null,
      ma60: r.ma60 != null ? Number(r.ma60) : null,
      macd_dif: r.macd_dif != null ? Number(r.macd_dif) : null,
      macd_dea: r.macd_dea != null ? Number(r.macd_dea) : null,
      macd_hist: r.macd_hist != null ? Number(r.macd_hist) : null,
      rsi_6: r.rsi_6 != null ? Number(r.rsi_6) : null,
      rsi_14: r.rsi_14 != null ? Number(r.rsi_14) : null,
      rsi_24: r.rsi_24 != null ? Number(r.rsi_24) : null,
      kdj_k: r.kdj_k != null ? Number(r.kdj_k) : null,
      kdj_d: r.kdj_d != null ? Number(r.kdj_d) : null,
      kdj_j: r.kdj_j != null ? Number(r.kdj_j) : null,
      boll_upper: r.boll_upper != null ? Number(r.boll_upper) : null,
      boll_lower: r.boll_lower != null ? Number(r.boll_lower) : null,
    }))
}

function fmtPct(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  return `${Number(v).toFixed(2)}%`
}

function fmtNum(v: number | null | undefined, digits = 2) {
  if (v == null || Number.isNaN(Number(v))) return '--'
  return Number(v).toFixed(digits)
}

const PINNED_INDEXES = [
  { symbol: '000001.SH', name: '上证指数' },
  { symbol: '399001.SZ', name: '深证成指' },
  { symbol: '399006.SZ', name: '创业板指' },
  { symbol: '000680.SH', name: '科创综指' },
]

// 精选 20 只特色指数 (宽基/风格/行业代表, 全部在 instruments_index 中真实存在)
const SPOTLIGHT_INDEXES = [
  { symbol: '000300.SH', name: '沪深300' },
  { symbol: '000905.SH', name: '中证500' },
  { symbol: '000852.SH', name: '中证1000' },
  { symbol: '932000.SH', name: '中证2000' },
  { symbol: '000016.SH', name: '上证50' },
  { symbol: '000688.SH', name: '科创50' },
  { symbol: '000698.SH', name: '科创100' },
  { symbol: '399673.SZ', name: '创业板50' },
  { symbol: '399303.SZ', name: '国证2000' },
  { symbol: '000510.SH', name: '中证A500' },
  { symbol: '899050.BJ', name: '北证50' },
  { symbol: '000906.SH', name: '中证800' },
  { symbol: '399330.SZ', name: '深证100' },
  { symbol: '000985.SH', name: '中证全指' },
  { symbol: '399310.SZ', name: '国证A50' },
  { symbol: '000922.SH', name: '中证红利' },
  { symbol: '000058.SH', name: '全指价值' },
  { symbol: '000057.SH', name: '全指成长' },
  { symbol: '399997.SZ', name: '中证白酒' },
  { symbol: '399975.SZ', name: '证券公司' },
]

export function Indices() {
  const qc = useQueryClient()
  const [searchParams, setSearchParams] = useSearchParams()
  const symbolParam = searchParams.get('symbol') ?? ''
  const [selected, setSelected] = useState<string>(symbolParam)
  const [range, setRange] = useState(defaultRange)
  const [selectedDate, setSelectedDate] = useState<string | null>(null)
  const [linkedPrice, setLinkedPrice] = useState<number | null>(null)

  // 分时数据依赖分钟K批量数据 (kline.minute.batch)
  const caps = useCapabilities()
  const hasMinuteCap = !!caps.data?.capabilities?.['kline.minute.batch']

  // 核心 + 特色共 24 只, 全指数用搜索框浏览 (instruments_index 共 599 只)
  const topRows: IndexInstrument[] = [
    ...PINNED_INDEXES.map(p => ({ symbol: p.symbol, name: p.name, asset_type: 'index' as const, group: 'core' as const })),
    ...SPOTLIGHT_INDEXES.map(p => ({ symbol: p.symbol, name: p.name, asset_type: 'index' as const, group: 'spotlight' as const })),
  ]

  const selectedSymbol = selected || topRows[0]?.symbol || ''

  useEffect(() => {
    if (symbolParam && symbolParam !== selected) setSelected(symbolParam)
  }, [selected, symbolParam])

  const selectIndex = (symbol: string) => {
    setSelected(symbol)
    setSearchParams(symbol ? { symbol } : {})
  }

  // ── 全指数搜索 (instruments_index 599 只, 300ms 防抖) ──
  const [searchQ, setSearchQ] = useState('')
  const [searchResults, setSearchResults] = useState<{ symbol: string; name: string }[] | null>(null)
  const [searching, setSearching] = useState(false)
  useEffect(() => {
    const q = searchQ.trim()
    if (!q) { setSearchResults(null); setSearching(false); return }
    setSearching(true)
    const t = setTimeout(async () => {
      try {
        const r = await api.indexList(q)
        setSearchResults(r.rows)
      } catch { setSearchResults([]) }
      setSearching(false)
    }, 300)
    return () => clearTimeout(t)
  }, [searchQ])
  const pickSearch = (symbol: string) => {
    setSearchQ('')
    setSearchResults(null)
    selectIndex(symbol)
  }

  const quotes = useQuery({
    queryKey: QK.indexQuotes,
    queryFn: () => api.indexQuotes(),
    placeholderData: (prev) => prev,
  })

  const daily = useQuery({
    queryKey: QK.indexDaily(selectedSymbol, range.start, range.end),
    queryFn: () => api.indexDaily(selectedSymbol, 180, range),
    enabled: !!selectedSymbol,
    placeholderData: (prev) => prev,
  })

  const minute = useQuery({
    queryKey: QK.indexMinute(selectedSymbol, selectedDate ?? ''),
    queryFn: () => api.indexMinute(selectedSymbol, selectedDate ?? undefined),
    enabled: !!selectedSymbol && !!selectedDate && hasMinuteCap,
  })

  // 角色: 指数日K同步仅管理员可用
  const me = useQuery({
    queryKey: ['account-me'],
    queryFn: () => api.accountMe().then(r => r.user),
  })
  const isAdmin = me.data?.role === 'admin'

  const syncDaily = useMutation({
    mutationFn: () => api.syncIndexDaily(365),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: QK.indexQuotes })
      qc.invalidateQueries({ queryKey: ['index-daily'] })
    },
  })

  // 当日台账: 只看指数相关数据集, 避免股票缺口在指数页误报
  const quality = useQuery({
    queryKey: QK.dataQualityDay(cnToday()),
    queryFn: () => api.dataQualityDay(cnToday()),
    staleTime: 60_000,
  })

  const quoteBySymbol = useMemo(() => {
    const m = new Map<string, any>()
    for (const q of quotes.data?.rows ?? []) m.set(q.symbol, q)
    return m
  }, [quotes.data?.rows])
  const selectedQuote = selectedSymbol ? quoteBySymbol.get(selectedSymbol) : null
  const selectedQuoteValue = selectedQuote?.last_price ?? selectedQuote?.price ?? selectedQuote?.close
  const selectedQuotePct = selectedQuote?.change_pct ?? selectedQuote?.pct

  const chartRows = useMemo(() => toOHLC(daily.data?.rows ?? []), [daily.data?.rows])
  const selectedInfo = topRows.find(r => r.symbol === selectedSymbol) || daily.data?.index_info
  const minuteRows: MinuteKlineRow[] = minute.data?.symbol === selectedSymbol
    && minute.data?.date === selectedDate && daily.data?.symbol === selectedSymbol
    ? minute.data.rows : []
  const selectedIdx = selectedDate ? chartRows.findIndex(r => r.date === selectedDate) : -1
  const prevClose = selectedIdx > 0
    ? chartRows[selectedIdx - 1].close
    : chartRows.length >= 2
      ? chartRows[chartRows.length - 2].close
      : undefined

  useEffect(() => {
    setPageContext({
      page: '指数',
      route: '/indices',
      page_data: {
        symbol: selectedSymbol,
        name: selectedInfo?.name ?? selectedQuote?.name ?? '',
        range_start: range.start,
        range_end: range.end,
        selected_date: selectedDate ?? '',
        change_pct: selectedQuotePct ?? null,
        daily_rows: chartRows.length,
      },
    }, '/indices')
  }, [selectedSymbol, selectedInfo?.name, selectedQuote?.name, range.start, range.end, selectedDate, selectedQuotePct, chartRows.length])

  useEffect(() => {
    setSelectedDate(null)
    setLinkedPrice(null)
  }, [selectedSymbol])

  useEffect(() => {
    if ((!selectedDate || !chartRows.some(r => r.date === selectedDate)) && chartRows.length > 0 && daily.data?.symbol === selectedSymbol) {
      setSelectedDate(chartRows[chartRows.length - 1].date)
    }
  }, [chartRows, daily.data?.symbol, selectedDate, selectedSymbol])
  const renderIndexItem = (item: IndexInstrument) => {
    const q = quoteBySymbol.get(item.symbol)
    const pct = q?.change_pct ?? q?.pct
    const current = q?.last_price ?? q?.price ?? q?.close
    const active = item.symbol === selectedSymbol
    return (
      <button
        key={item.symbol}
        onClick={() => selectIndex(item.symbol)}
        className={`w-full rounded-btn px-2 py-2 text-left transition-colors ${active ? 'bg-accent/15 text-foreground' : 'hover:bg-elevated text-secondary'}`}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="truncate text-xs font-medium">{item.name || item.symbol}</span>
          <span className={`text-[10px] font-mono ${Number(pct ?? 0) >= 0 ? 'text-bull' : 'text-bear'}`}>{fmtPct(pct)}</span>
        </div>
        <div className="mt-0.5 flex items-center justify-between text-[10px] font-mono text-muted">
          <span>{item.symbol}</span>
          <span>{fmtNum(current)}</span>
        </div>
      </button>
    )
  }

  return (
    <div className="h-full overflow-auto bg-base p-4">
      <div className="mb-4 flex items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-foreground">指数</h1>
          <p className="mt-1 text-xs text-muted">
            指数使用独立 kline_index_* parquet，不进入股票选股和策略链路。
          </p>
        </div>
        <div className="flex items-center gap-2">
          {isAdmin && (
            <button
              onClick={() => syncDaily.mutate()}
              disabled={syncDaily.isPending}
              className="inline-flex items-center gap-1.5 rounded-btn bg-accent px-3 py-1.5 text-xs font-medium text-white hover:bg-accent/90 disabled:opacity-50"
            >
              {syncDaily.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
              同步指数日K
            </button>
          )}
        </div>
      </div>

      <CoverageNotice
        quality={quality.data}
        keys={['index_daily', 'index_enriched']}
        hint="缺日会让均线/分时对比错位，空值不代表当日无行情"
        className="mb-4"
      />

      <div className="grid grid-cols-[15rem_1fr] gap-4">
        <aside className="rounded-card border border-border bg-surface p-3">
          {/* 全指数搜索 */}
          <div className="relative mb-2">
            <div className="flex items-center gap-1.5 rounded-btn border border-border bg-base px-2 py-1.5">
              <Search className="h-3.5 w-3.5 shrink-0 text-muted" />
              <input
                value={searchQ}
                onChange={e => setSearchQ(e.target.value)}
                placeholder="搜索全量指数 (代码/名称)"
                className="w-full bg-transparent text-xs text-secondary outline-none placeholder:text-muted/60"
              />
              {searching && <Loader2 className="h-3 w-3 shrink-0 animate-spin text-muted" />}
            </div>
            {searchResults && (
              <div className="absolute z-10 mt-1 max-h-80 w-full overflow-auto rounded-card border border-border bg-surface shadow-lg">
                {searchResults.length === 0 ? (
                  <div className="px-3 py-4 text-center text-xs text-muted">未找到匹配指数</div>
                ) : (
                  <>
                    {searchResults.map(r => (
                      <button
                        key={r.symbol}
                        onClick={() => pickSearch(r.symbol)}
                        className={`flex w-full items-center justify-between px-3 py-2 text-left transition-colors hover:bg-elevated ${r.symbol === selectedSymbol ? 'bg-accent/10' : ''}`}
                      >
                        <span className="truncate text-xs text-foreground">{r.name}</span>
                        <span className="ml-2 shrink-0 font-mono text-[10px] text-muted">{r.symbol}</span>
                      </button>
                    ))}
                    <div className="border-t border-border px-3 py-1.5 text-[10px] text-muted">找到 {searchResults.length} 条</div>
                  </>
                )}
              </div>
            )}
          </div>

          <div className="mb-2 px-1 text-[11px] uppercase tracking-wider text-muted">核心指数</div>
          <div className="space-y-1">
            {topRows.filter(r => r.group === 'core').map(renderIndexItem)}
          </div>
          <div className="mb-2 mt-3 px-1 text-[11px] uppercase tracking-wider text-muted">特色指数 · 20</div>
          <div className="space-y-1">
            {topRows.filter(r => r.group === 'spotlight').map(renderIndexItem)}
          </div>
        </aside>

        <main className="min-w-0 rounded-card border border-border bg-surface p-3">
          <div className="mb-3 flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-accent" />
                <h2 className="truncate text-sm font-semibold text-foreground">
                  {selectedInfo?.name || selectedSymbol || '未选择指数'}
                </h2>
                {selectedSymbol && <span className="font-mono text-xs text-muted">{selectedSymbol}</span>}
                {selectedSymbol && <span className="font-mono text-xs text-foreground">{fmtNum(selectedQuoteValue)}</span>}
                {selectedSymbol && <span className={`font-mono text-xs ${Number(selectedQuotePct ?? 0) >= 0 ? 'text-bull' : 'text-bear'}`}>{fmtPct(selectedQuotePct)}</span>}
              </div>
              <div className="mt-1 text-xs text-muted">
                实时缓存 {quotes.data?.count ?? 0} 只指数 · 日K来源 {daily.data?.source ?? '--'}
              </div>
            </div>
            <div className="flex flex-wrap items-center justify-end gap-2 text-xs">
              {selectedSymbol === '000001.SH' && (
                <button
                  type="button"
                  onClick={() =>
                    document
                      .getElementById('index-market-profile')
                      ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                  }
                  className="inline-flex items-center gap-1 rounded-btn border border-accent/40 bg-accent/10 px-2 py-1 text-[11px] text-accent hover:bg-accent/20"
                >
                  四度空间
                  <span aria-hidden>↓</span>
                </button>
              )}
              <input
                type="date"
                value={range.start}
                onChange={e => setRange(r => ({ ...r, start: e.target.value }))}
                className="rounded-btn border border-border bg-base px-2 py-1 text-secondary outline-none focus:border-accent"
              />
              <span className="text-muted">至</span>
              <input
                type="date"
                value={range.end}
                onChange={e => setRange(r => ({ ...r, end: e.target.value }))}
                className="rounded-btn border border-border bg-base px-2 py-1 text-secondary outline-none focus:border-accent"
              />
            </div>
          </div>

          {daily.isLoading && <div className="py-10 text-center text-sm text-muted">日K加载中…</div>}
          {daily.isError && <div className="py-4 text-sm text-danger">指数日K加载失败</div>}
          {!daily.isLoading && !daily.isError && chartRows.length === 0 && (
            <div className="rounded-card bg-elevated p-6 text-center text-sm text-muted">
              暂无日K数据。{isAdmin ? '可以先同步指数日K，或' : '数据由管理员维护，请'}选择其他指数。
            </div>
          )}
          {chartRows.length > 0 && (
            <div className="flex items-start gap-3">
              <div className="min-w-0 flex-1">
                <EChartsCandlestick
                  data={chartRows}
                  height={620}
                  showMA={true}
                  showInfoBar={true}
                  showMarkers={false}
                  symbol={selectedSymbol}
                  linkedPrice={linkedPrice}
                  onDateClick={(date) => {
                    setSelectedDate(date)
                    setLinkedPrice(null)
                  }}
                  visibleBars={48}
                  activeIndicators={['vol', 'macd']}
                />
              </div>
              <div className="min-w-0 flex-1 border-l border-border pl-3" style={{ height: 620 }}>
                {!hasMinuteCap ? (
                  <div className="flex h-full flex-col items-center justify-center gap-2 text-center">
                    <Lock className="h-5 w-5 text-muted" />
                    <div className="text-xs text-secondary">指数分时数据不可用</div>
                    <div className="text-[10px] text-muted">分钟K(批量)数据不可用</div>
                  </div>
                ) : (
                  <>
                    {minute.isLoading && <div className="py-2 text-xs text-muted">分时加载中…</div>}
                    {!minute.isLoading && minuteRows.length === 0 && (
                      <div className="flex h-full items-center justify-center text-xs text-muted">
                        暂无分时数据
                      </div>
                    )}
                    {minuteRows.length > 0 && (
                      <EChartsIntraday
                        key={`${selectedSymbol}:${selectedDate}`}
                        data={minuteRows}
                        height={620}
                        prevClose={prevClose}
                        date={selectedDate ?? undefined}
                        showLimitLines={false}
                        showAvgLine={false}
                        onPriceHover={setLinkedPrice}
                      />
                    )}
                  </>
                )}
              </div>
            </div>
          )}
        </main>
      </div>

      {selectedSymbol === '000001.SH' && (
        <IndexMarketProfilePanel livePrice={selectedQuoteValue} />
      )}
    </div>
  )
}
