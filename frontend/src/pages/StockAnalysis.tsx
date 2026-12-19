import { useState, useEffect, useMemo } from 'react'
import { useSearchParams, Link } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Sparkles, LineChart, History as HistoryIcon, Loader2, ExternalLink, Bell, AlertTriangle, Star, Network } from 'lucide-react'
import { isStockSymbol } from '@/lib/symbols'
import { PageHeader } from '@/components/PageHeader'
import { AdminCoverageNotice } from '@/components/AdminCoverageNotice'
import { EmptyState } from '@/components/EmptyState'
import { WatchlistAddMenu } from '@/components/WatchlistAddMenu'
import { StockFinancialSearch } from '@/components/financials/StockFinancialSearch'
import { StockPreviewDialog } from '@/components/StockPreviewDialog'
import { LastStockChip } from '@/components/LastStockChip'
import { AnalysisKChart, type ChanOverlay, type PriceLevel, type LevelType } from '@/components/stock-analysis/AnalysisKChart'
import { PriceAlertDialog } from '@/components/stock-analysis/PriceAlertDialog'
import { api } from '@/lib/api'
import { useLastStock } from '@/lib/useLastStock'
import { QK } from '@/lib/queryKeys'
import { toast } from '@/components/Toast'
import {
  startAnalysis, findTodayReport, useHistoryReports,
  deleteReport, openHistoryReport, loadHistory,
} from '@/lib/stockAnalysisStore'

/**
 * 个股分析页 —— 日 K + 关键价位(压力/支撑/密集区/枢轴/前高前低)+ AI 四维分析。
 *
 * 与财务分析页的区别:
 *  - 以【行情 + 关键价位】为视觉主体(专用日 K 图表,不复用个股对话框图表)
 *  - AI 分析输出客观技术状态与风险提示(非买卖建议、非财务质量评级)
 *  - 报告胶囊用蓝色系,与财务分析(紫色)并存
 */
export function StockAnalysis() {
  const [symbol, setSymbol] = useState<string>('')
  const [name, setName] = useState<string>('')
  const [checking, setChecking] = useState(false)
  const [confirmReport, setConfirmReport] = useState<{ id: string; created_at: string; focus: string } | null>(null)
  const [previewSymbol, setPreviewSymbol] = useState<string | null>(null)
  const [showPriceAlerts, setShowPriceAlerts] = useState(false)
  const [wlPending, setWlPending] = useState(false)
  const { last: lastStock, remember: rememberStock } = useLastStock('stock-analysis')
  const [searchParams] = useSearchParams()
  const qc = useQueryClient()

  // 自选状态：自选页 / 其他入口带 ?symbol= 跳转过来时，星标要显示当前是否已在自选
  const wlQuery = useQuery({
    queryKey: QK.watchlist,
    queryFn: api.watchlistList,
    enabled: !!symbol,
    staleTime: 30_000,
  })
  const inWatchlist = useMemo(
    () => (wlQuery.data?.symbols ?? []).some((e) => e.symbol === symbol),
    [wlQuery.data, symbol],
  )

  // 进入页面立即加载历史报告(供右侧常驻列表)。store 内部有 historyLoaded 去重, 重复调用安全。
  useEffect(() => { loadHistory() }, [])

  // 自动恢复上次选中的股票(切走再回来不丢)。useLastStock 的 last 来自 localStorage, 同步可用。
  // URL 带 ?symbol= 时以它为准(自选页「分析」入口), 并覆盖 localStorage 里的上次记录。
  useEffect(() => {
    const fromUrl = searchParams.get('symbol')
    if (fromUrl) {
      if (fromUrl !== symbol) {
        setSymbol(fromUrl)
        setName('')
        rememberStock(fromUrl, '')
      }
      return
    }
    if (!symbol && lastStock) {
      setSymbol(lastStock.symbol)
      setName(lastStock.name)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams])

  // 从 URL（自选页「分析」入口）或上次记录进来时只有代码, 补一次名称:
  // 标题统一显示「名称 代码」, 与搜索选中效果一致; 顺带让 AI 分析带上正确名称。
  useEffect(() => {
    if (!symbol || name) return
    const fromWl = wlQuery.data?.symbols.find((e) => e.symbol === symbol)?.name
    if (fromWl) {
      setName(fromWl)
      rememberStock(symbol, fromWl)
      return
    }
    let cancelled = false
    api.instrumentNames([symbol])
      .then((r) => {
        const nm = r.names?.[symbol]
        if (!cancelled && nm) {
          setName(nm)
          rememberStock(symbol, nm)
        }
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [symbol, name, wlQuery.data])

  const onSelect = (sym: string, nm: string) => {
    setSymbol(sym)
    setName(nm)
    setConfirmReport(null)
    setShowPriceAlerts(false)
    rememberStock(sym, nm)
  }

  const handleAnalyze = async () => {
    if (!symbol || checking) return
    setChecking(true)
    try {
      // 当日已分析过 → 二次确认(查看今日报告 / 重新分析)
      const today = await findTodayReport(symbol)
      if (today) {
        setConfirmReport({ id: today.id, created_at: today.created_at, focus: today.focus })
      } else {
        await doAnalysis()
      }
    } catch {
      await doAnalysis()
    } finally {
      setChecking(false)
    }
  }

  const doAnalysis = async () => {
    const r = await startAnalysis(symbol, name)
    if (r.error) toast(r.error, 'error')
  }

  const handleAddToWatchlist = async (groupId: string | null) => {
    setWlPending(true)
    try {
      await api.watchlistAdd(symbol, '', groupId)
      toast(`${name || symbol} 已加入自选`, 'success')
      await qc.invalidateQueries({ queryKey: QK.watchlist })
    } catch {
      toast('加入自选失败', 'error')
    } finally {
      setWlPending(false)
    }
  }

  const handleRemoveFromWatchlist = async () => {
    setWlPending(true)
    try {
      await api.watchlistRemove(symbol)
      toast(`${name || symbol} 已移出自选`, 'success')
      await qc.invalidateQueries({ queryKey: QK.watchlist })
    } catch {
      toast('移出自选失败', 'error')
    } finally {
      setWlPending(false)
    }
  }

  return (
    <>
      <PageHeader
        title="个股分析"
        subtitle="日 K · 关键价位 · AI 四维分析(技术 / 基本面 / 财务 / 消息面)"
        right={
          <div className="flex items-center gap-2">
            <LastStockChip stock={lastStock} onSelect={onSelect} />
          </div>
        }
      />

      <div className="w-full px-8 py-6 space-y-6">
        <AdminCoverageNotice
          keys={['stock_daily', 'stock_enriched']}
          hint="个股分析基于日K与 enriched 表，缺口会让指标与信号滞后"
        />

        {/* 搜索栏 */}
        <div className="flex flex-wrap items-center gap-3">
          <div className="w-72 shrink-0">
            <StockFinancialSearch onSelect={onSelect} assetTypes="stock,index" />
          </div>
          {symbol && (
            <>
              <button
                onClick={() => setPreviewSymbol(symbol)}
                title="查看个股日 K 详情"
                className="group flex items-center gap-2 text-sm rounded-md px-1.5 py-0.5 -mx-1.5 hover:bg-elevated transition-colors whitespace-nowrap"
              >
                {name ? (
                  <>
                    <span className="text-foreground font-medium group-hover:text-sky-300 transition-colors">{name}</span>
                    <span className="text-[10px] font-mono text-muted">{symbol}</span>
                  </>
                ) : (
                  <span className="text-foreground font-medium group-hover:text-sky-300 transition-colors font-mono">{symbol}</span>
                )}
                <ExternalLink className="h-3 w-3 text-muted opacity-0 group-hover:opacity-100 transition-opacity" />
              </button>
              <button
                onClick={handleAnalyze}
                disabled={checking}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-btn bg-gradient-to-r from-sky-500/25 to-blue-500/15 border border-sky-400/30 text-sky-300 text-xs font-medium hover:from-sky-500/35 hover:to-blue-500/25 transition-all disabled:opacity-40 disabled:cursor-not-allowed whitespace-nowrap shrink-0"
              >
                {checking ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                AI 个股分析
              </button>
              <button
                onClick={() => setShowPriceAlerts(true)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-btn border border-sky-400/25 bg-sky-400/[0.08] text-sky-300 text-xs font-medium hover:border-sky-400/40 hover:bg-sky-400/[0.12] transition-all whitespace-nowrap shrink-0"
                title="设置价格点位提醒"
              >
                <Bell className="h-3.5 w-3.5" />
                点位提醒
              </button>
              {/* 股权关联入口: 个股/指数共用一个搜索框, 指数没有股东数据, 只在个股显示 */}
              {isStockSymbol(symbol) && (
                <Link
                  to={`/equity-link?symbol=${symbol}`}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-btn border border-border bg-elevated/40 text-secondary text-xs font-medium hover:text-foreground hover:border-border transition-all whitespace-nowrap shrink-0"
                  title="按实控人 / 十大股东查看跨公司关系"
                >
                  <Network className="h-3.5 w-3.5" />
                  股权关联
                </Link>
              )}
              {/* 自选互链: 分析页直接加/移自选, 不用切到自选页 */}
              {inWatchlist ? (
                <button
                  onClick={handleRemoveFromWatchlist}
                  disabled={wlPending}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-btn border border-amber-400/30 bg-amber-400/10 text-amber-300 text-xs font-medium hover:bg-amber-400/15 transition-all disabled:opacity-40 whitespace-nowrap shrink-0"
                  title="已加入自选，点击移出"
                >
                  <Star className="h-3.5 w-3.5 fill-current" />
                  已自选
                </button>
              ) : (
                <WatchlistAddMenu
                  onSelect={handleAddToWatchlist}
                  disabled={wlPending}
                  triggerClassName="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-btn border border-border bg-elevated/40 text-secondary text-xs font-medium hover:text-foreground hover:border-border transition-all disabled:opacity-40 whitespace-nowrap shrink-0"
                  ariaLabel={`将 ${symbol} 加入自选`}
                  title="加入自选"
                >
                  <Star className="h-3.5 w-3.5" />
                  加自选
                </WatchlistAddMenu>
              )}
            </>
          )}
        </div>

        {/* 主体:左侧当前个股看板 + 右侧常驻历史报告 */}
        <div className="grid grid-cols-[1fr_288px] gap-6 items-start">
          <div className="min-w-0">
            {!symbol ? (
              <EmptyState
                icon={LineChart}
                title="选择一只股票开始分析"
                hint="搜索代码或名称,查看日 K 与关键价位,并可让 AI 进行技术面 / 基本面 / 财务面 / 消息面四维综合分析。"
              />
            ) : (
              <StockAnalysisBoard symbol={symbol} />
            )}
          </div>
          <HistorySidebar />
        </div>
      </div>

      {/* 二次确认:已有历史报告 */}
      {confirmReport && (
        <ConfirmModal
          report={confirmReport}
          onView={() => { openHistoryReport(confirmReport.id); setConfirmReport(null) }}
          onRedo={async () => { setConfirmReport(null); await doAnalysis() }}
          onClose={() => setConfirmReport(null)}
        />
      )}

      {/* 个股日 K 详情对话框(点击名称/代码打开) */}
      <StockPreviewDialog
        symbol={previewSymbol}
        name={previewSymbol === symbol ? name : undefined}
        triggerInfo={null}
        onClose={() => setPreviewSymbol(null)}
      />

      {showPriceAlerts && symbol && (
        <PriceAlertDialog
          key={symbol}
          symbol={symbol}
          name={name}
          onClose={() => setShowPriceAlerts(false)}
        />
      )}
    </>
  )
}

// ===== 分析看板:日 K + 关键价位 =====
function StockAnalysisBoard({ symbol }: { symbol: string }) {
  const kline = useQuery({
    queryKey: ['kline', symbol, ''],
    queryFn: () => api.klineDaily(symbol, 250),
    enabled: !!symbol,
    staleTime: 60_000,
  })

  const levelsQ = useQuery({
    queryKey: QK.stockLevels(symbol),
    queryFn: () => api.stockAnalysisLevels(symbol, 250),
    enabled: !!symbol,
    staleTime: 60_000,
  })

  // 缠论逐日结构序列(分型/笔/中枢) —— K 线叠加层; 后端无数据时静默降级(不阻塞主图)
  const chanQ = useQuery({
    queryKey: ['chan-series', symbol],
    queryFn: () => api.chanSeries(symbol, 150),
    enabled: !!symbol,
    staleTime: 5 * 60_000,
    retry: 1,
  })

  if (kline.isLoading) {
    return <div className="flex items-center justify-center py-20"><Loader2 className="h-5 w-5 animate-spin text-muted" /></div>
  }

  if (kline.isError) {
    return (
      <EmptyState
        icon={AlertTriangle}
        title="日 K 数据加载失败"
        hint="请检查网络或数据源配置后重试。"
      />
    )
  }

  const rows = kline.data?.rows ?? []
  if (rows.length === 0) {
    return <EmptyState icon={LineChart} title="暂无日 K 数据" hint="该标的尚未同步日 K,请先在数据页或自选页同步。" />
  }

  const levels = (levelsQ.data?.levels ?? {}) as Record<LevelType, PriceLevel[]>

  // 缠论序列 → AnalysisKChart 叠加层: 分型箭头(markPoint) / 中枢区间(markArea) / 笔折线
  // 笔折线按 rows 日期对齐: 每笔端点日期填价格, 其余 null(线段断开)
  const chanOverlay: ChanOverlay | undefined = (() => {
    const cd = chanQ.data
    if (!cd || !cd.fx || cd.fx.length === 0) return undefined
    // 日期归一化(2026-11-27 / 2026/11/27 / 2026-11-27T00:00:00 统一成 20261127)
    const norm = (s: unknown) => String(s ?? '').slice(0, 10).replace(/[-/]/g, '')
    // 笔 → 与 rows 日期对齐的折线数组（每笔两端有值，笔间 null 断开）
    const toLine = (bis: typeof cd.bi) => {
      const pointMap = new Map<string, number>()
      for (const b of bis) {
        pointMap.set(norm(b.a_dt), b.a_price)
        pointMap.set(norm(b.b_dt), b.b_price)
      }
      return rows.map(r => pointMap.get(norm(r.date)) ?? null)
    }
    const confBi = cd.confirmed?.bi ?? cd.bi
    const pendBi = cd.pending?.bi ?? []
    const confZs = cd.confirmed?.zs ?? cd.zs
    const pendZs = cd.pending?.zs ?? []
    // 逐笔线段: 端点日期换回 rows 里的原始 date 字符串(category 轴按字符串匹配)
    const dateByNorm = new Map(rows.map(r => [norm(r.date), String(r.date)]))
    const toSegs = (bis: typeof cd.bi) => bis.map(b => ({
      x1: dateByNorm.get(norm(b.a_dt)) ?? b.a_dt, y1: b.a_price,
      x2: dateByNorm.get(norm(b.b_dt)) ?? b.b_dt, y2: b.b_price,
    }))
    return {
      fx: cd.fx.map(f => ({
        date: f.dt,
        label: f.type,
        color: f.type === '顶分型' ? '#EF4444' : '#22C55E',
        above: f.type === '顶分型',
      })),
      zs: [...confZs, ...pendZs].map(z => ({ start: z.start, end: z.end, label: '中枢', color: 'rgba(139,92,246,0.10)' })),
      bi: toLine([...confBi, ...pendBi]),
      // 分层：已确认走实线，进行中走虚线
      biConfirmed: toLine(confBi),
      biPending: toLine(pendBi),
      segsConfirmed: toSegs(confBi),
      segsPending: toSegs(pendBi),
      zsConfirmed: confZs.map(z => ({ start: z.start, end: z.end, color: 'rgba(139,92,246,0.18)' })),
      zsPending: pendZs.map(z => ({ start: z.start, end: z.end, color: 'rgba(139,92,246,0.08)' })),
      stats: {
        fx: cd.fx.length,
        biConf: confBi.length,
        biPend: pendBi.length,
        zsConf: confZs.length,
        zsPend: pendZs.length,
      },
    }
  })()

  // 涨跌色:最后一根 K 线收 vs 前一根收(无前日则按开收判断)
  const last = rows[rows.length - 1]
  const prev = rows[rows.length - 2]
  const curClose = levelsQ.data?.close
  const isUp = prev ? (last.close >= prev.close) : (last.close >= last.open)

  return (
    <div className="rounded-card border border-border/60 bg-surface/40 overflow-hidden">
      <div className="px-4 py-3 border-b border-border/40">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <LineChart className="h-4 w-4 text-sky-400 shrink-0" />
            <span className="text-sm font-medium text-foreground">关键价位分析</span>
          </div>
          <div className="flex items-baseline gap-2 shrink-0">
            <span className="text-[10px] text-muted">{rows.length} 个交易日</span>
            <span className="text-[10px] text-muted/60">·</span>
            <span className="text-[10px] text-muted">当前价</span>
            <span className={`text-[16px] leading-6 font-mono font-bold ${isUp ? 'text-bull' : 'text-bear'}`}>
              {curClose?.toFixed(2) ?? '—'}
            </span>
          </div>
        </div>
      </div>
      <div className="p-3">
        <AnalysisKChart
          rows={rows}
          levels={levels}
          series={levelsQ.data?.series}
          seriesDates={levelsQ.data?.dates}
          defaultLevelTypes={['sr', 'pivot', 'keltner_s']}
          chan={chanOverlay}
          height={480}
        />
      </div>
    </div>
  )
}

// ===== 左侧常驻:历史报告侧栏(所有股票,按时间倒序平铺) =====
function HistorySidebar() {
  const { reports, loaded } = useHistoryReports()

  return (
    <aside className="self-start sticky top-0">
      <div className="rounded-card border border-border/60 bg-surface/40 overflow-hidden">
        <div className="px-3 py-2.5 border-b border-border/40 flex items-center gap-2">
          <HistoryIcon className="h-3.5 w-3.5 text-sky-400 shrink-0" />
          <span className="text-xs font-medium text-foreground">历史报告</span>
          {loaded && reports.length > 0 && (
            <span className="ml-auto text-[10px] text-muted">{reports.length}</span>
          )}
        </div>

        {!loaded ? (
          <div className="flex items-center justify-center py-16">
            <Loader2 className="h-4 w-4 animate-spin text-muted" />
          </div>
        ) : reports.length === 0 ? (
          <div className="px-3 py-10 text-center">
            <p className="text-xs text-muted">还没有任何个股分析报告</p>
            <p className="text-[10px] text-muted/60 mt-1">选一只股票,点「AI 个股分析」生成</p>
          </div>
        ) : (
          <div className="max-h-[calc(100vh-220px)] overflow-y-auto p-2 space-y-1.5">
            {reports.map(r => (
              <div
                key={r.id}
                className="group rounded-lg border border-border/40 bg-elevated/20 p-2.5 hover:border-border hover:bg-elevated/40 transition-colors"
              >
                <div className="flex items-center justify-between gap-2">
                  <button
                    onClick={() => openHistoryReport(r.id)}
                    className="flex-1 text-left min-w-0"
                  >
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span className="text-xs font-medium text-foreground truncate">{r.name || r.symbol}</span>
                      <span className="text-[10px] font-mono text-muted shrink-0">{r.symbol}</span>
                    </div>
                    <div className="mt-0.5 flex items-center gap-2 text-[10px] text-muted">
                      <span>{fmtRelative(r.created_at)}</span>
                      {r.close != null && <span className="font-mono">价 {r.close.toFixed(2)}</span>}
                      {r.focus && <span className="text-sky-300/70 truncate">关注: {r.focus}</span>}
                    </div>
                    {r.summary && (
                      <div className="mt-1 text-[11px] text-muted truncate">{r.summary}</div>
                    )}
                  </button>
                  <button
                    onClick={() => { deleteReport(r.id); toast('已删除', 'success') }}
                    className="shrink-0 text-[10px] text-muted/60 hover:text-danger transition-colors px-1 py-0.5 opacity-0 group-hover:opacity-100"
                    title="删除"
                  >
                    删除
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </aside>
  )
}

// ===== 二次确认弹窗 =====
function ConfirmModal({ report, onView, onRedo, onClose }: {
  report: { id: string; created_at: string; focus: string }
  onView: () => void
  onRedo: () => void
  onClose: () => void
}) {
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm p-4" onClick={onClose}>
      <div
        className="w-full max-w-sm bg-surface border border-border rounded-2xl p-5 shadow-2xl"
        onClick={e => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 mb-2">
          <HistoryIcon className="h-4 w-4 text-sky-400" />
          <span className="text-sm font-medium text-foreground">该个股已有分析报告</span>
        </div>
        <p className="text-xs text-secondary leading-relaxed mb-1">
          最近一次报告生成于 <span className="text-foreground">{fmtRelative(report.created_at)}</span>。
        </p>
        {report.focus && <p className="text-xs text-muted mb-1">关注点: {report.focus}</p>}
        <p className="text-xs text-muted mb-4">可直接查看历史,或重新生成一份新报告。</p>
        <div className="flex gap-2">
          <button onClick={onView}
            className="flex-1 h-8 rounded-lg bg-elevated border border-border text-xs text-secondary hover:text-foreground transition-colors">
            查看历史
          </button>
          <button onClick={onRedo}
            className="flex-1 h-8 rounded-lg bg-gradient-to-r from-sky-500/20 to-blue-500/15 border border-sky-400/30 text-xs text-sky-300 hover:from-sky-500/30 transition-all">
            重新分析
          </button>
        </div>
      </div>
    </div>
  )
}

function fmtRelative(iso: string): string {
  try {
    const t = new Date(iso).getTime()
    const diff = Date.now() - t
    if (diff < 60_000) return '刚刚'
    if (diff < 3600_000) return `${Math.floor(diff / 60_000)} 分钟前`
    if (diff < 86400_000) return `${Math.floor(diff / 3600_000)} 小时前`
    if (diff < 7 * 86400_000) return `${Math.floor(diff / 86400_000)} 天前`
    return new Date(iso).toLocaleDateString('zh-CN')
  } catch { return iso }
}
