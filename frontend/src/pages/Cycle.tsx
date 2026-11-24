/**
 * 周期定位页 — 六阶段（酝酿/启动/主升/狂热/退潮/磨底）全市场快照。
 *
 * 数据来源: 后端 cycle_stage 引擎盘后扫描落盘 (data/cycle_scan/date=YYYY-MM-DD/part.parquet)。
 * 回测口径: 突破信号(首上250日高位+量比2~3倍+收上1/3), 560 日 2736 事件、20 日横截面超额
 *          中盘 +0.42% / 大盘 +2.01%; 主升/狂热+量比2-3+大盘 n=276 达 +3.57%/超额+3.25/胜率51.5%。
 *          stage=2(启动期)触发 20 日超额 -2.08% 已剔除; 小盘无效, 信号只推 ≥50 亿。
 *          详见 docs/cycle-breakout-optimization-plan.md。
 */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  Loader2, Radio, Layers, Info, X, ArrowUpRight, Sparkles,
} from 'lucide-react'
import { api, type CycleRow, type CycleStageMeta } from '@/lib/api'
import { PageHeader } from '@/components/PageHeader'
import { EmptyState } from '@/components/EmptyState'
import { StockPreviewDialog } from '@/components/StockPreviewDialog'
import { CycleHistoryChart } from '@/components/CycleHistoryChart'
import { toNavItems } from '@/lib/listNav'
import { cn } from '@/lib/cn'

const CAP_GROUPS = ['大盘', '中盘', '小盘'] as const

function pct(v: number | null | undefined, digits = 1): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${(v * 100).toFixed(digits)}%`
}
function num(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}
/** 亿元市值加千分位 */
function cap(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return Math.round(v).toLocaleString('zh-CN')
}
/** 过渡态保留其最接近的阶段归属, 显示为「退潮期·过渡」 */
function stageLabel(name: string, stageId: number | null, metas: CycleStageMeta[]): string {
  if (name !== '过渡态') return name
  const base = metas.find(m => m.id === stageId)?.name
  return base ? `${base}·过渡` : '过渡态'
}
/** 市值分组兜底: 维表缺流通股本(新股未收录)时后端归「未知」, 前端显示为「待补元数据」 */
function capGroupLabel(name: string): string {
  return name === '未知' ? '待补元数据' : name
}

export function Cycle() {
  const nav = useNavigate()
  /** 跳到个股分析页(该页支持 ?symbol= 直达) */
  const gotoAnalysis = (sym: string) => {
    nav(`/stock-analysis?symbol=${encodeURIComponent(sym)}`)
  }
  const [stage, setStage] = useState<number | null>(null)
  const [capGroup, setCapGroup] = useState<string>('')
  const [signalOnly, setSignalOnly] = useState(false)
  /** 只看「一般」（中盘观察档，不推送；同层 20 日超额 -0.18） */
  const [watchOnly, setWatchOnly] = useState(false)
  const [detail, setDetail] = useState<string | null>(null)
  /** 日K/分时预览弹窗 (点名称/代码打开) */
  const [preview, setPreview] = useState<{ symbol: string; name: string } | null>(null)
  const [q, setQ] = useState('')
  /** 历史分布图回看天数 */
  const [historyDays, setHistoryDays] = useState(120)

  const summary = useQuery({
    queryKey: ['cycle-summary'],
    queryFn: () => api.cycleSummary(),
    staleTime: 60_000,
    retry: false,
  })

  const history = useQuery({
    queryKey: ['cycle-history', historyDays],
    queryFn: () => api.cycleHistory(historyDays),
    staleTime: 5 * 60_000,
    retry: false,
    enabled: historyDays > 0,
  })

  const scan = useQuery({
    queryKey: ['cycle-scan', q, stage, capGroup, signalOnly, watchOnly],
    queryFn: () => api.cycleScan({
      q: q.trim() || null,
      stage, cap_group: capGroup || null, signal_only: signalOnly,
      grade: watchOnly ? '一般' : null, limit: 500,
    }),
    staleTime: 30_000,
    retry: false,
  })

  const stock = useQuery({
    queryKey: ['cycle-stock', detail],
    queryFn: () => api.cycleStock(detail as string, 120),
    enabled: !!detail,
    staleTime: 120_000,
    retry: false,
  })

  const stages = summary.data?.stages ?? []
  const rows = scan.data?.rows ?? []
  /** 弹窗内左右键切股: 限定在当前筛选命中的标的内 */
  const previewNav = toNavItems(rows)
  const breakdown = summary.data?.breakout
  /** 分级: 强=大盘(推送, 同层 +0.85), 一般=中盘(仅观察, -0.18); 旧快照无该列时按总数展示 */
  const gradeRows = breakdown?.by_grade ?? []
  const strongN = gradeRows.find(g => g.name === '强')?.count ?? 0
  const normalN = gradeRows.find(g => g.name === '一般')?.count ?? 0

  const stageColor = (id: number | null) =>
    stages.find(s => s.id === id)?.color ?? '#94a3b8'

  return (
    <div className="flex h-full min-h-0 flex-col bg-base">
      <PageHeader
        title="周期定位"
        subtitle="六阶段判定 · 突破信号: 主升/狂热 + 温和放量; 2015-2026 同层 20 日超额 大盘 +0.85(推送) / 中盘 -0.18(仅观察); 启动期已剔除"
        right={
          summary.data?.date ? (
            <span className="rounded-md border border-border bg-surface px-2 py-1 text-[10px] text-muted">
              盘后自动更新 · 快照 {summary.data.date}
            </span>
          ) : null
        }
      />

      {summary.isLoading ? (
        <div className="grid flex-1 place-items-center text-xs text-muted">
          <Loader2 className="h-5 w-5 animate-spin" />
        </div>
      ) : !summary.data?.total ? (
        <EmptyState
          icon={Radio}
          title="还没有周期快照"
          hint="快照在每日盘后管道自动生成；若为空请先跑一次盘后同步"
        />
      ) : (
        <>
          {/* 概览 */}
          <div className="grid grid-cols-2 gap-3 px-5 py-3 md:grid-cols-4">
            <div className="rounded-card border border-border bg-surface p-3">
              <div className="text-[10px] text-muted">覆盖标的</div>
              <div className="mt-1 text-lg font-semibold text-foreground">{summary.data.total}</div>
            </div>
            <div className="rounded-card border border-border bg-surface p-3">
              <div className="text-[10px] text-muted">突破信号（≥300 亿推送）</div>
              {gradeRows.length ? (
                <div className="mt-1 flex items-baseline gap-1">
                  <span className="text-lg font-semibold text-accent">{strongN}</span>
                  <span className="text-[10px] text-muted">推送</span>
                  <span className="mx-0.5 text-muted">/</span>
                  <span className="text-sm font-medium text-secondary">{normalN}</span>
                  <span className="text-[10px] text-muted">观察</span>
                </div>
              ) : (
                <div className="mt-1 text-lg font-semibold text-foreground">{breakdown?.signal ?? 0}</div>
              )}
              <div className="text-[10px] text-muted">推送=大盘(同层+0.85) · 观察=中盘(-0.18) · 事件 {breakdown?.total ?? 0}</div>
            </div>
            <div className="rounded-card border border-border bg-surface p-3">
              <div className="text-[10px] text-muted">市值分布</div>
              <div className="mt-1 flex gap-2 text-[11px] text-secondary">
                {(summary.data.cap_groups ?? []).map(g => (
                  <span key={g.name}>{capGroupLabel(g.name)} {g.count}</span>
                ))}
              </div>
            </div>
            <div className="rounded-card border border-border bg-surface p-3">
              <div className="text-[10px] text-muted">数据不足</div>
              <div className="mt-1 text-lg font-semibold text-foreground">
                {stages.reduce((a, s) => a + (s.count ?? 0), 0) === summary.data.total
                  ? 0
                  : summary.data.total - stages.reduce((a, s) => a + (s.count ?? 0), 0)}
              </div>
              <div className="text-[10px] text-muted">历史不足 120 日</div>
            </div>
          </div>

          {/* 历史快照统计: 每日各阶段股票数（堆叠面积） */}
          <div className="px-5 pb-3">
            <div className="rounded-card border border-border bg-surface p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="text-[11px] font-medium text-foreground">历史快照统计</div>
                  <div className="text-[10px] text-muted">
                    近 {history.data?.days ?? 0} 个交易日 · 每日各阶段股票数（与表格同口径，历史由当前算法回算）
                  </div>
                </div>
                <div className="flex items-center gap-1">
                  {[30, 60, 120].map(d => (
                    <button
                      key={d}
                      onClick={() => setHistoryDays(d)}
                      className={cn(
                        'rounded border px-2 py-0.5 text-[10px] transition-colors',
                        historyDays === d
                          ? 'border-accent/60 bg-accent/10 text-foreground'
                          : 'border-border bg-base text-secondary hover:text-foreground',
                      )}
                    >
                      {d}日
                    </button>
                  ))}
                </div>
              </div>
              {history.isLoading ? (
                <div className="grid h-[260px] place-items-center text-xs text-muted">
                  <Loader2 className="h-4 w-4 animate-spin" />
                </div>
              ) : history.data?.series?.length ? (
                <CycleHistoryChart data={history.data.series} stages={stages} />
              ) : (
                <div className="grid h-[120px] place-items-center text-xs text-muted">
                  暂无历史快照（盘后管道会逐日累积）
                </div>
              )}
            </div>
          </div>

          {/* 阶段分布（点击筛选） */}
          <div className="flex flex-wrap gap-2 px-5 pb-3">
            <button
              onClick={() => setStage(null)}
              className={cn(
                'rounded-md border px-2.5 py-1 text-[11px] transition-colors',
                stage == null
                  ? 'border-accent/60 bg-accent/10 text-foreground'
                  : 'border-border bg-surface text-secondary hover:text-foreground',
              )}
            >
              全部 {summary.data.total}
            </button>
            {stages.map(s => (
              <button
                key={s.id}
                onClick={() => setStage(stage === s.id ? null : s.id)}
                className={cn(
                  'flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-[11px] transition-colors',
                  stage === s.id
                    ? 'border-accent/60 bg-accent/10 text-foreground'
                    : 'border-border bg-surface text-secondary hover:text-foreground',
                )}
                title={`${s.desc} · ${s.action}`}
              >
                <span className="h-2 w-2 rounded-full" style={{ background: s.color }} />
                {s.name}
                <span className="text-muted">{s.count ?? 0}</span>
              </button>
            ))}
          </div>

          {/* 筛选条 */}
          <div className="flex flex-wrap items-center gap-2 px-5 pb-2 text-[11px]">
            <span className="text-muted">市值</span>
            {(['', ...CAP_GROUPS] as string[]).map(g => (
              <button
                key={g || 'all'}
                onClick={() => setCapGroup(g)}
                className={cn(
                  'rounded border px-2 py-0.5',
                  capGroup === g
                    ? 'border-accent/60 bg-accent/10 text-foreground'
                    : 'border-border bg-surface text-secondary hover:text-foreground',
                )}
              >
                {g || '全部'}
              </button>
            ))}
            <span className="mx-1 h-3 w-px bg-border" />
            <button
              onClick={() => {
                setWatchOnly(v => !v)
                setSignalOnly(false)
              }}
              className={cn(
                'flex items-center gap-1 rounded border px-2 py-0.5',
                watchOnly
                  ? 'border-accent/60 bg-accent/10 text-foreground'
                  : 'border-border bg-surface text-secondary hover:text-foreground',
              )}
            >
              <Radio className="h-3 w-3" />仅观察(一般)
            </button>
            <button
              onClick={() => {
                setSignalOnly(v => !v)
                setWatchOnly(false)
              }}
              className={cn(
                'flex items-center gap-1 rounded border px-2 py-0.5',
                signalOnly
                  ? 'border-accent/60 bg-accent/10 text-foreground'
                  : 'border-border bg-surface text-secondary hover:text-foreground',
              )}
            >
              <Radio className="h-3 w-3" />仅推送(强)
            </button>
            <input
              value={q}
              onChange={e => setQ(e.target.value)}
              placeholder="搜名称 / 代码"
              className="ml-2 w-32 rounded border border-border bg-surface px-2 py-0.5 text-[11px] text-foreground placeholder:text-muted focus:border-accent focus:outline-none"
            />
            <span className="ml-auto flex items-center gap-2 text-muted">
              <span className="text-[10px]">
                <span className="text-secondary">点名称/代码</span>→日K·分时
                <span className="mx-1 opacity-40">|</span>
                <span className="text-secondary">点收盘/阶段</span>→120日演进
              </span>
              <span className="opacity-40">·</span>
              <span>命中 {scan.data?.total ?? 0} / 显示 {scan.data?.returned ?? 0}</span>
            </span>
          </div>

          {/* 表格 */}
          <div className="min-h-0 flex-1 overflow-auto px-5 pb-5">
            {scan.isLoading ? (
              <div className="py-10 text-center text-xs text-muted">加载中…</div>
            ) : rows.length === 0 ? (
              <EmptyState icon={Layers} title="当前筛选没有命中" hint="换个阶段或放宽市值条件" />
            ) : (
              <table className="w-full text-left text-[11px]">
                <thead className="sticky top-0 z-10 bg-base">
                  <tr className="border-b border-border text-[10px] text-muted">
                    <th className="py-1.5 pr-2 font-medium">名称 / 代码</th>
                    <th className="py-1.5 pr-2 text-right font-medium">收盘</th>
                    <th className="py-1.5 pr-2 font-medium">阶段</th>
                    <th className="py-1.5 pr-2 font-medium">置信</th>
                    <th className="py-1.5 pr-2 text-right font-medium">持续</th>
                    <th className="py-1.5 pr-2 text-right font-medium">250日位置</th>
                    <th className="py-1.5 pr-2 text-right font-medium">量比</th>
                    <th className="py-1.5 pr-2 text-right font-medium">20日</th>
                    <th className="py-1.5 pr-2 text-right font-medium">市值(亿)</th>
                    <th className="py-1.5 pr-0 font-medium" aria-label="个股分析" />
                  </tr>
                </thead>
                <tbody>
                  {rows.map(r => (
                    <CycleTableRow
                      key={r.symbol}
                      r={r}
                      metas={stages}
                      color={stageColor(r.stage)}
                      onPreview={() => setPreview({ symbol: r.symbol, name: r.name || r.symbol })}
                      onDetail={() => setDetail(r.symbol)}
                      onAnalyze={() => gotoAnalysis(r.symbol)}
                    />
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </>
      )}

      {detail && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={() => setDetail(null)}>
          <div
            className="max-h-[86vh] w-full max-w-2xl overflow-auto rounded-card border border-border bg-elevated p-5 shadow-2xl"
            onClick={e => e.stopPropagation()}
          >
            <div className="mb-3 flex items-start justify-between">
              <div>
                <div className="text-base font-semibold text-foreground">
                  {stock.data?.name || detail} <span className="ml-1 text-[11px] text-muted">{detail}</span>
                </div>
                <div className="mt-0.5 text-[10px] text-muted">近 120 个交易日阶段演进</div>
              </div>
              <div className="flex items-center gap-1">
                <button
                  onClick={() => gotoAnalysis(detail)}
                  className="flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-[11px] text-secondary transition hover:border-accent hover:text-accent"
                >
                  <Sparkles className="h-3 w-3" />
                  个股分析
                </button>
                <button onClick={() => setDetail(null)} className="rounded p-1 text-muted hover:text-foreground">
                  <X className="h-4 w-4" />
                </button>
              </div>
            </div>

            {stock.isLoading ? (
              <div className="py-10 text-center text-xs text-muted">加载中…</div>
            ) : stock.data ? (
              <>
                <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4">
                  <Metric label="当前阶段" value={stageLabel(stock.data.current.stage_name, stock.data.current.stage, stock.data.stage_meta)} color={stageColor(stock.data.current.stage)} />
                  <Metric label="阶段持续" value={`${stock.data.current.days_in_stage ?? 0} 日`} />
                  <Metric label="250日位置" value={pct(stock.data.current.pos250, 0)} />
                  <Metric label="量比(vs20日)" value={num(stock.data.current.vol_ratio20)} />
                  <Metric label="20日涨幅" value={pct(stock.data.current.ret20)} />
                  <Metric label="市值" value={`${cap(stock.data.current.cap_yi)} 亿`} />
                  <Metric label="MA20 / MA60" value={`${num(stock.data.current.ma20)} / ${num(stock.data.current.ma60)}`} />
                  <Metric
                    label="突破信号"
                    value={stock.data.current.breakout_signal ? '强·推送'
                      : stock.data.current.signal_grade === '一般' ? '一般·观察' : '否'}
                  />
                </div>

                {/* 阶段色带 */}
                <div className="mb-1 flex h-6 w-full overflow-hidden rounded border border-border">
                  {stock.data.series.map(p => (
                    <div
                      key={p.date}
                      className="h-full flex-1"
                      title={`${p.date} ${p.stage_name} 分${num(p.stage_score, 0)}`}
                      style={{
                        background: stageColor(p.stage),
                        opacity: p.stage_conf === '低' ? 0.38 : 1,
                      }}
                    />
                  ))}
                </div>
                <div className="mb-4 flex justify-between text-[9px] text-muted">
                  <span>{stock.data.series[0]?.date}</span>
                  <span>{stock.data.series[stock.data.series.length - 1]?.date}</span>
                </div>

                {/* 图例 */}
                <div className="flex flex-wrap gap-3 text-[10px] text-secondary">
                  {stock.data.stage_meta.map(m => (
                    <span key={m.id} className="flex items-center gap-1">
                      <span className="h-2 w-2 rounded-full" style={{ background: m.color }} />
                      {m.name}
                    </span>
                  ))}
                  <span className="flex items-center gap-1 text-muted">
                    <Info className="h-3 w-3" /> 半透明 = 低置信（过渡态）
                  </span>
                </div>

                {/* 最近 12 日明细 */}
                <div className="mt-4 overflow-hidden rounded border border-border">
                  <table className="w-full text-left text-[10px]">
                    <thead className="bg-base text-muted">
                      <tr>
                        <th className="px-2 py-1 font-medium">日期</th>
                        <th className="px-2 py-1 font-medium">阶段</th>
                        <th className="px-2 py-1 text-right font-medium">得分</th>
                        <th className="px-2 py-1 text-right font-medium">位置</th>
                        <th className="px-2 py-1 text-right font-medium">收盘</th>
                      </tr>
                    </thead>
                    <tbody>
                      {stock.data.series.slice(-12).reverse().map(p => (
                        <tr key={p.date} className="border-t border-border/60">
                          <td className="px-2 py-1 text-muted">{p.date}</td>
                          <td className="px-2 py-1" style={{ color: stageColor(p.stage) }}>{stageLabel(p.stage_name, p.stage, stock.data!.stage_meta)}</td>
                          <td className="px-2 py-1 text-right text-secondary">{num(p.stage_score, 1)}</td>
                          <td className="px-2 py-1 text-right text-secondary">{pct(p.pos250, 0)}</td>
                          <td className="px-2 py-1 text-right text-foreground">{num(p.close)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            ) : (
              <div className="py-8 text-center text-xs text-muted">无该标的数据</div>
            )}
          </div>
        </div>
      )}

      {/* 日K / 分时预览弹窗 —— 点名称或代码打开, 支持在当前命中列表内左右切股 */}
      <StockPreviewDialog
        symbol={preview?.symbol ?? null}
        name={preview?.name}
        navList={previewNav}
        onClose={() => setPreview(null)}
        onNavigate={(sym, n) => setPreview({ symbol: sym, name: n || sym })}
      />
    </div>
  )
}

function CycleTableRow({ r, metas, color, onPreview, onDetail, onAnalyze }: {
  r: CycleRow; metas: CycleStageMeta[]; color: string
  /** 点名称/代码: 打开日K/分时预览 */
  onPreview: () => void
  /** 点收盘或阶段: 打开近 120 个交易日阶段演进 */
  onDetail: () => void
  onAnalyze: () => void
}) {
  return (
    <tr
      className="border-b border-border/50 transition hover:bg-surface/60"
    >
      {/* 名称 / 代码: 热区, 打开日K·分时预览 */}
      <td
        onClick={onPreview}
        title="打开日K / 分时"
        className="group cursor-pointer py-1.5 pr-2 transition hover:bg-accent/10"
      >
        <span className="text-foreground underline-offset-2 group-hover:text-accent group-hover:underline">
          {r.name || '—'}
        </span>{' '}
        <span className="text-[10px] text-muted">{r.symbol}</span>
        {r.signal_grade && (
          r.signal_grade === '强' ? (
            <span className="ml-1.5 rounded bg-accent px-1 py-0.5 text-[9px] font-medium text-white">强·推送</span>
          ) : (
            <span className="ml-1.5 rounded border border-border px-1 py-0.5 text-[9px] text-muted">一般·观察</span>
          )
        )}
      </td>
      {/* 收盘 / 阶段: 单独热区, 打开阶段演进弹窗 (不冒泡到整行的日K) */}
      <td
        onClick={e => { e.stopPropagation(); onDetail() }}
        title="查看近 120 个交易日阶段演进"
        className="cursor-pointer py-1.5 pr-2 text-right text-foreground transition hover:bg-accent/10"
      >
        {num(r.close)}
      </td>
      <td
        onClick={e => { e.stopPropagation(); onDetail() }}
        title="查看近 120 个交易日阶段演进"
        className="cursor-pointer py-1.5 pr-2 transition hover:bg-accent/10"
      >
        <span className="inline-flex items-center gap-1" style={{ color }}>
          <span className="h-1.5 w-1.5 rounded-full" style={{ background: color }} />
          {stageLabel(r.stage_name, r.stage, metas)}
        </span>
      </td>
      <td className="py-1.5 pr-2 text-muted">{r.stage_conf || '—'}</td>
      <td className="py-1.5 pr-2 text-right text-secondary">{r.days_in_stage ?? '—'}</td>
      <td className="py-1.5 pr-2 text-right text-secondary">{pct(r.pos250, 0)}</td>
      <td className="py-1.5 pr-2 text-right text-secondary">{num(r.vol_ratio20)}</td>
      <td className={cn('py-1.5 pr-2 text-right', (r.ret20 ?? 0) >= 0 ? 'text-bull' : 'text-bear')}>
        {pct(r.ret20)}
      </td>
      <td className="py-1.5 pr-2 text-right text-muted">{cap(r.cap_yi)}</td>
      <td className="py-1.5 pr-0 text-right">
        <button
          onClick={e => { e.stopPropagation(); onAnalyze() }}
          title="打开个股分析"
          className="rounded p-0.5 text-muted opacity-70 transition hover:text-accent hover:opacity-100"
        >
          <ArrowUpRight className="h-3.5 w-3.5" />
        </button>
      </td>
    </tr>
  )
}

function Metric({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div className="rounded border border-border bg-base px-2 py-1.5">
      <div className="text-[9px] text-muted">{label}</div>
      <div className="mt-0.5 text-[11px] font-medium" style={color ? { color } : undefined}>
        {value}
      </div>
    </div>
  )
}
