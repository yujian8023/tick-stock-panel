import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { X, ChevronLeft, ChevronRight, ExternalLink, Loader2, Network } from 'lucide-react'
import { api, type CbDualLowRow, type CbKlineRow } from '@/lib/api'
import { EChartsCandlestick, type OHLC } from '@/components/EChartsCandlestick'
import { BondIntradayChart } from '@/components/BondIntradayChart'
import { withExchange } from '@/lib/symbols'

export interface BondPreviewProps {
  /** 当前预览的券（null 时弹窗关闭） */
  row: CbDualLowRow | null
  /** 可左右切换的券列表（一般传当前候选全量） */
  navList: CbDualLowRow[]
  onClose: () => void
  onNavigate: (row: CbDualLowRow) => void
  /** 点正股时跳个股预览（symbol 带后缀） */
  onOpenStock: (symbol: string, name?: string) => void
  /** 可选上下文，例如从条款事件进入时显示事件与日期 */
  note?: string
}

type BondView = 'daily' | 'intraday'

function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}

function fmtPct(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`
}

function fmtAmt(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  if (v >= 1e8) return `${(v / 1e8).toFixed(2)}亿`
  if (v >= 1e4) return `${(v / 1e4).toFixed(0)}万`
  return v.toFixed(0)
}

/** 日线补均线：EChartsCandlestick 只负责画，MA 需要调用方给值 */
function withMA(rows: CbKlineRow[]): OHLC[] {
  const closes = rows.map(r => r.close)
  const ma = (n: number, i: number): number | null => {
    if (i < n - 1) return null
    let s = 0
    for (let j = i - n + 1; j <= i; j += 1) s += closes[j]
    return s / n
  }
  return rows.map((r, i) => ({
    date: r.date,
    open: r.open,
    high: r.high,
    low: r.low,
    close: r.close,
    volume: r.volume ?? undefined,
    ma5: ma(5, i),
    ma10: ma(10, i),
    ma20: ma(20, i),
    ma60: ma(60, i),
  }))
}

function Metric({ label, value, tone }: { label: string; value: string; tone?: 'up' | 'down' | 'muted' }) {
  const cls = tone === 'up' ? 'text-danger' : tone === 'down' ? 'text-bear' : 'text-foreground'
  return (
    <div className="min-w-0">
      <div className="text-[10px] text-muted">{label}</div>
      <div className={`mt-0.5 truncate font-mono text-[13px] tabular-nums ${cls}`}>{value}</div>
    </div>
  )
}

export function BondPreviewDialog({ row, navList, onClose, onNavigate, onOpenStock, note }: BondPreviewProps) {
  const [view, setView] = useState<BondView>('daily')
  const code = row?.code ?? null

  // 面板切换时重置视图，避免上一只券停留在分时
  useEffect(() => { setView('daily') }, [code])

  const kline = useQuery({
    queryKey: ['cb-kline', code],
    queryFn: () => api.cbKline(code!, 400),
    enabled: !!code,
    staleTime: 5 * 60 * 1000,
  })
  const intraday = useQuery({
    queryKey: ['cb-intraday', code],
    queryFn: () => api.cbIntraday(code!, 5),
    enabled: !!code && view === 'intraday',
    staleTime: 60 * 1000,
  })

  const navIdx = useMemo(
    () => (row ? navList.findIndex(r => r.code === row.code) : -1),
    [navList, row],
  )

  // 左右键切券
  useEffect(() => {
    if (!row || navList.length < 2) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return
      const target = e.target as HTMLElement | null
      if (target && /INPUT|TEXTAREA|SELECT/.test(target.tagName)) return
      const step = e.key === 'ArrowLeft' ? -1 : 1
      const next = navList[(navIdx + step + navList.length) % navList.length]
      if (next) onNavigate(next)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [row, navList, navIdx, onNavigate])

  useEffect(() => {
    if (!row) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [row, onClose])

  const rows = kline.data?.rows ?? []
  const ohlc = useMemo(() => withMA(rows), [rows])

  if (!row) return null

  const latest = ohlc.length ? ohlc[ohlc.length - 1] : null
  const prevClose = ohlc.length > 1 ? ohlc[ohlc.length - 2].close : null
  const changePct = latest && prevClose ? (latest.close - prevClose) / prevClose * 100 : null

  const stockSymbol = row.stock_code ? withExchange(row.stock_code) : ''
  const canPrev = navIdx > 0
  const canNext = navIdx >= 0 && navIdx < navList.length - 1
  const hasValuation = [
    row.dblow, row.premium_rt, row.convert_value, row.convert_price, row.curr_iss_amt,
    row.amount_est, row.stock_price, row.convert_dt, row.maturity_dt, row.redeem_dt,
    row.adjust_count_days, row.rank,
  ].some(v => v != null && v !== '' && v !== 0)

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-3 backdrop-blur-sm sm:p-6"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={`${row.name ?? row.code} 转债详情`}
    >
      <div
        className="flex h-[min(88vh,900px)] w-[min(96vw,1080px)] flex-col overflow-hidden rounded-lg border border-border bg-surface shadow-2xl"
        onClick={e => e.stopPropagation()}
      >
        {/* 顶栏：名称 + 报价 + 切券 + 关闭 */}
        <div className="flex shrink-0 items-center gap-3 border-b border-border px-4 py-3">
          <div className="flex min-w-0 items-baseline gap-2">
            <span className="truncate text-[17px] font-semibold text-foreground">{row.name ?? '—'}</span>
            <span className="shrink-0 font-mono text-[11px] text-muted">{row.code}</span>
            {row.rating && (
              <span className="shrink-0 rounded border border-border/60 px-1 py-0.5 text-[10px] text-muted">{row.rating}</span>
            )}
            {row.stale && <span className="shrink-0 text-[10px] text-warning">快照过期</span>}
          </div>

          <div className="ml-auto flex shrink-0 items-center gap-3">
            {latest && (
              <div className="flex items-baseline gap-1.5">
                <span className={`font-mono text-[18px] font-semibold tabular-nums ${(changePct ?? 0) >= 0 ? 'text-danger' : 'text-bear'}`}>
                  {latest.close.toFixed(3)}
                </span>
                <span className={`font-mono text-[12px] tabular-nums ${(changePct ?? 0) >= 0 ? 'text-danger' : 'text-bear'}`}>
                  {fmtPct(changePct)}
                </span>
              </div>
            )}

            {navList.length > 1 && (
              <div className="flex items-center gap-1 rounded border border-border/60 px-1 py-0.5">
                <button
                  type="button"
                  disabled={!canPrev}
                  onClick={() => canPrev && onNavigate(navList[navIdx - 1])}
                  className="rounded p-1 text-muted transition-colors hover:bg-elevated hover:text-foreground disabled:opacity-30"
                  title="上一只（←）"
                  aria-label="上一只"
                >
                  <ChevronLeft className="h-3.5 w-3.5" />
                </button>
                <span className="min-w-[46px] text-center font-mono text-[10px] text-muted">
                  {navIdx + 1} / {navList.length}
                </span>
                <button
                  type="button"
                  disabled={!canNext}
                  onClick={() => canNext && onNavigate(navList[navIdx + 1])}
                  className="rounded p-1 text-muted transition-colors hover:bg-elevated hover:text-foreground disabled:opacity-30"
                  title="下一只（→）"
                  aria-label="下一只"
                >
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            <button
              type="button"
              onClick={onClose}
              className="rounded-btn p-1.5 text-secondary transition-colors hover:bg-danger/15 hover:text-danger"
              aria-label="关闭转债详情"
              title="关闭"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {note && (
          <div className="shrink-0 border-b border-border bg-base/20 px-4 py-1.5 text-[11px] text-secondary">
            {note}
          </div>
        )}

        {/* 条款与估值条：条款事件入口没有完整快照时隐藏，避免整行“—” */}
        {hasValuation && (
        <div className="grid shrink-0 grid-cols-3 gap-x-4 gap-y-2 border-b border-border bg-base/30 px-4 py-2.5 sm:grid-cols-6">
          <Metric label="双低值" value={fmtNum(row.dblow, 2)} />
          <Metric label="溢价率" value={row.premium_rt == null ? '—' : `${row.premium_rt.toFixed(2)}%`} tone={row.premium_rt != null && row.premium_rt < 0 ? 'down' : undefined} />
          <Metric label="转股价值" value={fmtNum(row.convert_value, 2)} />
          <Metric label="转股价" value={fmtNum(row.convert_price, 3)} />
          <Metric label="剩余规模" value={row.curr_iss_amt == null ? '—' : `${row.curr_iss_amt.toFixed(2)} 亿`} />
          <Metric label="成交额(估)" value={fmtAmt(row.amount_est)} />
          <Metric label="正股价" value={fmtNum(row.stock_price, 2)} />
          <Metric label="转股起始" value={row.convert_dt ?? '—'} />
          <Metric label="到期日" value={row.maturity_dt ?? '—'} />
          <Metric label="强赎" value={row.redeem_dt ? `${row.redeem_dt} 强赎` : '未公告'} tone={row.redeem_dt ? 'up' : undefined} />
          <Metric label="下修计数" value={row.adjust_count_days == null ? '—' : `${row.adjust_count_days} 天`} />
          <Metric label="双低排名" value={row.rank ? `#${row.rank}` : '—'} />
        </div>
        )}

        {/* 工具条：视图切换 + 正股入口 */}
        <div className="flex shrink-0 flex-wrap items-center gap-3 border-b border-border/60 px-4 py-2">
          <div className="inline-flex items-center rounded border border-border/60 bg-base/60 p-0.5">
            {(['daily', 'intraday'] as const).map(v => (
              <button
                key={v}
                type="button"
                onClick={() => setView(v)}
                className={`h-6 rounded px-2.5 text-[11px] transition-colors ${
                  view === v ? 'bg-accent/20 font-medium text-accent' : 'text-muted hover:bg-elevated/60 hover:text-secondary'
                }`}
              >
                {v === 'daily' ? '日K' : '分时'}
              </button>
            ))}
          </div>

          {row.stock_code && (
            <button
              type="button"
              onClick={() => onOpenStock(stockSymbol, row.stock_name ?? undefined)}
              className="inline-flex items-center gap-1 rounded border border-border/60 px-2 py-1 text-[11px] text-secondary transition-colors hover:border-accent/50 hover:text-accent"
              title="打开正股（日K / 分时）"
            >
              正股 {row.stock_code}{row.stock_name ? ` ${row.stock_name}` : ''}
              <ExternalLink className="h-3 w-3" />
            </button>
          )}

          {/* 转债 → 正股 → 同一实控人/共同股东：新标签打开, 不打断券池浏览 */}
          {stockSymbol && (
            <Link
              to={`/equity-link?symbol=${stockSymbol}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 rounded border border-border/60 px-2 py-1 text-[11px] text-secondary transition-colors hover:border-accent/50 hover:text-accent"
              title="查看正股的实控人与关联公司（新标签）"
            >
              <Network className="h-3 w-3" />
              股权关联
            </Link>
          )}

          <span className="ml-auto text-[10px] text-muted">
            {view === 'daily'
              ? `日线 ${rows.length} 根${rows.length ? ` · ${rows[0].date} ~ ${rows[rows.length - 1].date}` : ''}`
              : intraday.data?.date ? `${intraday.data.date} · ${intraday.data.rows.length} 根` : '当日分时'}
          </span>
        </div>

        {/* 图表 */}
        <div className="flex-1 overflow-auto p-3">
          {kline.isLoading ? (
            <div className="flex h-full items-center justify-center text-[12px] text-muted">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" /> 正在加载转债日线…
            </div>
          ) : kline.isError ? (
            <div className="flex h-full items-center justify-center text-[12px] text-danger">
              日线加载失败：{String(kline.error).slice(0, 160)}
            </div>
          ) : view === 'daily' ? (
            ohlc.length === 0 ? (
              <div className="flex h-full items-center justify-center text-[12px] text-muted">无日线数据</div>
            ) : (
              <div className="rounded border border-border/50 bg-base/30 p-2">
                <EChartsCandlestick
                  data={ohlc}
                  height={480}
                  showMA
                  showInfoBar
                  visibleBars={120}
                  activeIndicators={['vol']}
                />
              </div>
            )
          ) : intraday.isLoading ? (
            <div className="flex h-full items-center justify-center text-[12px] text-muted">
              <Loader2 className="mr-2 h-4 w-4 animate-spin" /> 正在加载当日分时…
            </div>
          ) : (intraday.data?.rows?.length ?? 0) === 0 ? (
            <div className="flex h-full items-center justify-center text-[12px] text-muted">
              {intraday.data?.note || '当日无分钟数据'}
            </div>
          ) : (
            <div className="rounded border border-border/50 bg-base/30 p-2">
              <BondIntradayChart
                rows={intraday.data!.rows}
                prevClose={intraday.data?.prev_close ?? null}
                height={440}
              />
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
