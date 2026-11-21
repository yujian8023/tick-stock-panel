/**
 * 市场指标页 — 按分类组织的可扩展市场择时指标库。
 *
 * 形态：分类分组卡墙 + 展开详情。
 * - 卡墙：每类一屏区块，卡片给「当前值 / 冷热分位 / 迷你走势 / 信号」。
 * - 详情：抽屉展示全历史曲线、双档分位（近 5 年滚动 / 全样本）与极值参考线。
 *
 * 分位口径：滚动 5 年（1,250 交易日）用于信号（无前视）；全样本仅作历史参照。
 * 冷热方向：heat=+1 数值越高越热；heat=-1 数值越高越冷（如回撤、ERP）；heat=0 只给分位。
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import * as echarts from 'echarts'
import {
  Loader2, RefreshCw, X, Gauge, Repeat, Waves, Wallet, Layers, Activity, Info,
} from 'lucide-react'
import {
  api,
  type MarketMetricItem,
  type MarketMetricCategory,
  type MetricSignalLevel,
} from '@/lib/api'

const cardCls =
  'rounded-card border border-border bg-surface/80 shadow-[0_1px_2px_hsl(var(--border)/0.4)] backdrop-blur-sm transition-shadow hover:shadow-[0_2px_8px_hsl(var(--border)/0.5)]'

const LEVEL_COLOR: Record<MetricSignalLevel, string> = {
  hot: '#e11d48',
  warm: '#d97706',
  neutral: '#64748b',
  cool: '#0284c7',
  cold: '#1d4ed8',
}

// 对照基准（右轴）配色：第一条橙色沿用原上证综指样式，第二条青色区分分子/分母
const OVERLAY_COLORS = ['#f59e0b', '#22d3ee', '#a78bfa']
const OVERLAY_COLOR_NAMES = ['橙色', '青色', '紫色']
// 同轴对照线（与主值同单位、共用左轴）：固定绿色，与橙色右轴、蓝色主值都能区分
const COMPARE_COLOR = '#10b981'

const LEVEL_BADGE: Record<MetricSignalLevel, string> = {
  hot: 'border-rose-500/30 bg-rose-500/10 text-rose-500',
  warm: 'border-amber-500/30 bg-amber-500/10 text-amber-600',
  neutral: 'border-border bg-base/60 text-secondary',
  cool: 'border-sky-500/30 bg-sky-500/10 text-sky-600',
  cold: 'border-blue-600/30 bg-blue-600/10 text-blue-600',
}

const CAT_ICON: Record<string, typeof Gauge> = {
  trap: Gauge,
  style: Repeat,
  trend: Waves,
  flow: Wallet,
  crowd: Layers,
}

const fmt = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? '—' : v.toFixed(digits)

// ── 迷你走势 (内联 SVG, 不做 22 个 echarts 实例) ──
function Spark({ data, color }: { data: number[]; color: string }) {
  if (!data || data.length < 3) return <div className="h-6" />
  const min = Math.min(...data)
  const max = Math.max(...data)
  const span = max - min || 1
  const w = 100
  const h = 24
  const pts = data
    .map((v, i) => `${((i / (data.length - 1)) * w).toFixed(2)},${(h - ((v - min) / span) * h).toFixed(2)}`)
    .join(' ')
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" className="h-6 w-full" aria-hidden>
      <polyline
        points={pts}
        fill="none"
        stroke={color}
        strokeWidth={1.3}
        vectorEffect="non-scaling-stroke"
        opacity={0.85}
      />
    </svg>
  )
}

// ── 分位条：冷区 / 中性 / 热区 + 当前位置指针 ──
function PctBar({ pct, heat }: { pct: number | null; heat: number }) {
  const p = pct === null ? null : Math.max(0, Math.min(100, pct))
  return (
    <div className="relative h-1.5 w-full overflow-hidden rounded-full bg-base ring-1 ring-border/60">
      {heat !== 0 && (
        <>
          <div className="absolute inset-y-0 left-0 w-[20%] bg-blue-600/20" />
          <div className="absolute inset-y-0 right-0 w-[20%] bg-rose-500/20" />
        </>
      )}
      {p !== null && (
        <div
          className="absolute top-1/2 h-3 w-[3px] -translate-y-1/2 rounded-full bg-foreground/70"
          style={{ left: `calc(${p}% - 1.5px)` }}
        />
      )}
    </div>
  )
}

function neutralTag(pct: number | null) {
  if (pct === null) return '—'
  if (pct >= 80) return '历史高位'
  if (pct <= 20) return '历史低位'
  return '区间中部'
}

function MetricCard({ m, onOpen }: { m: MarketMetricItem; onOpen: () => void }) {
  const pct = m.heat === 0 ? m.pct_roll : (m.heat_pct ?? m.pct_roll)
  const color = m.heat === 0 ? '#64748b' : LEVEL_COLOR[m.signal_level]
  const badge = m.heat === 0 ? 'border-border bg-base/60 text-secondary' : LEVEL_BADGE[m.signal_level]
  const tag = m.heat === 0 ? neutralTag(m.pct_roll) : m.signal

  return (
    <button
      type="button"
      onClick={onOpen}
      className={`${cardCls} group flex flex-col gap-2 p-3 text-left hover:border-accent/40`}
    >
      <div className="flex items-start justify-between gap-2">
        <span className="text-[11px] font-medium leading-tight text-secondary group-hover:text-foreground">
          {m.name}
        </span>
        <span
          className={`shrink-0 rounded-btn border px-1.5 py-0.5 text-[10px] leading-none ${badge}`}
          title={
            m.heat === 0
              ? '只做历史分位参照，不参与冷热判断'
              : '冷热分位 ≥80 偏热 / ≥90 过热；≤20 偏冷 / ≤10 冰点'
          }
        >
          {tag}
        </span>
      </div>

      <div className="flex items-baseline gap-1">
        <span className="text-xl font-semibold tabular-nums leading-none text-foreground">
          {fmt(m.value, m.digits)}
        </span>
        {m.unit && <span className="text-[10px] text-muted">{m.unit}</span>}
      </div>

      <Spark data={m.spark} color={color} />

      <div className="space-y-1">
        <PctBar pct={pct} heat={m.heat} />
        <div className="flex items-center justify-between text-[10px] tabular-nums text-muted">
          <span>
            {m.heat === 0 ? '5年分位' : '冷热分位'} <span className="text-foreground/80">{fmt(pct, 0)}%</span>
          </span>
          <span>
            全样本 <span className="text-foreground/60">{fmt(m.pct_all, 0)}%</span>
          </span>
        </div>
      </div>
    </button>
  )
}

function SectionTitle({
  icon: Icon,
  title,
  hint,
}: {
  icon: typeof Gauge
  title: string
  hint?: string
}) {
  return (
    <div className="flex items-baseline gap-2">
      <span className="h-3 w-0.5 self-center rounded-full bg-gradient-to-b from-accent to-accent/30" />
      <Icon className="h-3.5 w-3.5 self-center text-accent" />
      <h2 className="text-xs font-semibold text-foreground">{title}</h2>
      {hint && <span className="text-[10px] text-muted">{hint}</span>}
    </div>
  )
}

// ── 逃顶抄底共振读数 ──
function ReadoutStrip({ heat, cold, signal, level, count }: {
  heat: number
  cold: number
  signal: string
  level: MetricSignalLevel
  count: number
}) {
  const color = LEVEL_COLOR[level]
  return (
    <div className={`${cardCls} p-4`}>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-3">
        <div className="min-w-[9rem]">
          <div className="text-[10px] uppercase tracking-wide text-muted">
            逃顶抄底共振读数
          </div>
          <div className="mt-1 flex items-baseline gap-2">
            <span className="text-2xl font-semibold" style={{ color }}>
              {signal}
            </span>
            <span className="text-[10px] text-muted">{count} 项合成</span>
          </div>
        </div>

        <div className="min-w-[16rem] flex-1">
          <div className="relative h-2.5 overflow-hidden rounded-full bg-base ring-1 ring-border/60">
            <div className="absolute inset-y-0 left-0 w-[20%] bg-blue-600/25" />
            <div className="absolute inset-y-0 right-0 w-[20%] bg-rose-500/25" />
            <div
              className="absolute top-1/2 h-4 w-[3px] -translate-y-1/2 rounded-full"
              style={{ left: `calc(${heat}% - 1.5px)`, backgroundColor: color }}
            />
          </div>
          <div className="mt-1.5 flex justify-between text-[10px] tabular-nums text-muted">
            <span>冰点 0</span>
            <span className="text-foreground/80">
              热 <span className="font-semibold">{fmt(heat, 0)}</span> / 冷{' '}
              <span className="font-semibold">{fmt(cold, 0)}</span>
            </span>
            <span>过热 100</span>
          </div>
        </div>

        <div className="flex items-center gap-1 text-[10px] leading-relaxed text-muted">
          <Info className="h-3 w-3 shrink-0" />
          <span>各指标近 5 年分位按冷热方向归一后的均值</span>
        </div>
      </div>
    </div>
  )
}

export function MarketIndicators() {
  const qc = useQueryClient()
  const [activeKey, setActiveKey] = useState<string | null>(null)

  const overview = useQuery({
    queryKey: ['market-metrics-overview'],
    queryFn: () => api.marketMetricsOverview(),
    staleTime: 5 * 60_000,
  })

  const cats: MarketMetricCategory[] = overview.data?.categories ?? []
  const readout = overview.data?.readout
  const cov = overview.data?.coverage

  const activeMetric = useMemo(() => {
    if (!activeKey) return null
    for (const c of cats) {
      const hit = c.metrics.find((m) => m.key === activeKey)
      if (hit) return hit
    }
    return null
  }, [activeKey, cats])

  return (
    <div className="mx-auto max-w-[1440px] space-y-4 px-4 py-5">
      <div className={`${cardCls} flex flex-wrap items-start justify-between gap-3 py-3 pl-12 pr-4 lg:pl-4`}>
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-base font-semibold text-foreground">市场指标</h1>
            {overview.isFetching && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted" />}
          </div>
          <p className="mt-0.5 text-[11px] text-muted">
            按分类组织的市场择时指标库
            {cov && <> · 覆盖 {cov.rows.toLocaleString()} 个交易日（{cov.start} 起）</>}
          </p>
        </div>
        <button
          type="button"
          onClick={() => qc.invalidateQueries({ queryKey: ['market-metrics-overview'] })}
          disabled={overview.isFetching}
          className="inline-flex h-7 items-center gap-1.5 rounded-btn border border-border bg-base px-3 text-xs text-secondary transition-colors hover:border-accent/40 hover:text-accent disabled:opacity-50"
        >
          <RefreshCw className={`h-3 w-3 ${overview.isFetching ? 'animate-spin' : ''}`} />
          刷新
        </button>
      </div>

      {overview.isError && (
        <div className="rounded-card border border-border bg-surface/80 p-4 text-xs text-secondary">
          指标数据加载失败：{String((overview.error as Error)?.message ?? '未知错误')}
        </div>
      )}

      {overview.isLoading && (
        <div className="flex h-40 items-center justify-center gap-2 text-xs text-muted">
          <Loader2 className="h-4 w-4 animate-spin" />
          加载指标库…
        </div>
      )}

      {!overview.isLoading && !overview.isError && cats.length === 0 && (
        <div className="rounded-card border border-border bg-surface/80 p-6 text-center text-xs text-muted">
          暂无指标数据。请先构建 market_metrics.parquet。
        </div>
      )}

      {readout && (
        <ReadoutStrip
          heat={readout.heat}
          cold={readout.cold}
          signal={readout.signal}
          level={readout.level}
          count={readout.count}
        />
      )}

      {cats.map((c) => {
        const Icon = CAT_ICON[c.key] ?? Activity
        return (
          <section key={c.key} className="space-y-2.5">
            <SectionTitle icon={Icon} title={c.name} hint={c.desc} />
            <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4">
              {c.metrics.map((m) => (
                <MetricCard key={m.key} m={m} onOpen={() => setActiveKey(m.key)} />
              ))}
            </div>
          </section>
        )
      })}

      {activeKey && activeMetric && (
        <MetricDrawer metric={activeMetric} onClose={() => setActiveKey(null)} />
      )}
    </div>
  )
}

// ── 详情抽屉：全历史曲线 + 双档分位 + 极值参考线 ──
function MetricDrawer({ metric, onClose }: { metric: MarketMetricItem; onClose: () => void }) {
  const series = useQuery({
    queryKey: ['market-metric-series', metric.key],
    queryFn: () => api.marketMetricsSeries(metric.key),
    staleTime: 5 * 60_000,
  })
  // 沪市核心ETF净申购: 可累加指标, 额外展示「时间轴区间内的净申购合计」
  const isNetSub = metric.key === 'etf_net_sub_yi'
  // 各指标尾部日期可能不同(部分数据盘后才更新), 头部展示的数值对应它自己的最新一日
  const seriesRows = series.data?.rows ?? []
  const latestAsOf =
    metric.as_of ??
    series.data?.as_of ??
    (seriesRows.length > 0 ? seriesRows[seriesRows.length - 1].date : null)
  const [rangeSum, setRangeSum] = useState<
    { start: string; end: string; sum: number; days: number } | null
  >(null)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  // 页面容器带 space-y-4, 会给最后一个子节点加 margin-top, 导致 fixed 遮罩顶部漏白条;
  // 用 !mt-0 强制抹平(优先级高于 space-y 的普通规则)
  return (
    <div className="fixed inset-0 z-50 !mt-0 flex">
      <div className="flex-1 bg-black/45 backdrop-blur-[1px]" onClick={onClose} />
      <div
        className="flex h-full shrink-0 flex-col overflow-y-auto border-l border-border bg-base shadow-2xl"
        style={{ width: 'min(1440px, 100%)' }}
      >
        <div className="sticky top-0 z-10 flex items-start justify-between gap-3 border-b border-border bg-base/95 px-4 py-3 backdrop-blur">
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <h2 className="truncate text-sm font-semibold text-foreground">{metric.name}</h2>
              <span
                className={`shrink-0 rounded-btn border px-1.5 py-0.5 text-[10px] leading-none ${
                  metric.heat === 0 ? LEVEL_BADGE.neutral : LEVEL_BADGE[metric.signal_level]
                }`}
              >
                {metric.heat === 0 ? neutralTag(metric.pct_roll) : metric.signal}
              </span>
            </div>
            <p className="mt-0.5 text-[11px] text-muted">{metric.desc}</p>
          </div>
          <div className="flex items-center gap-3">
            <div className="text-right">
              <div className="text-lg font-semibold tabular-nums leading-none text-foreground">
                {fmt(metric.value, metric.digits)}
                <span className="ml-1 text-[10px] font-normal text-muted">{metric.unit}</span>
              </div>
              <div className="mt-1 text-[10px] tabular-nums text-muted">
                数据截至 {latestAsOf ?? '—'}
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="rounded-btn border border-border p-1.5 text-secondary hover:border-accent/40 hover:text-accent"
              aria-label="关闭"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        <div className="grid grid-cols-2 gap-2 px-4 pt-3 sm:grid-cols-4">
          <StatBox
            label={metric.heat === 0 ? '冷热分位' : '冷热分位（归一）'}
            value={metric.heat === 0 ? '—' : `${fmt(metric.heat_pct, 0)}%`}
          />
          <StatBox label="原始分位（近5年）" value={`${fmt(metric.pct_roll, 0)}%`} />
          <StatBox label="全样本分位" value={`${fmt(metric.pct_all, 0)}%`} />
          <StatBox
            label="历史区间 P10–P90"
            value={`${fmt(metric.p10, metric.digits)} ~ ${fmt(metric.p90, metric.digits)}${metric.unit}`}
          />
        </div>

        {isNetSub && (
          <div className="mx-2 mt-3 rounded-btn border border-border bg-surface/70 px-3 py-2">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
              <div className="text-[11px] text-muted">
                区间净申购合计
                <span className="ml-1.5 tabular-nums text-foreground/60">
                  {rangeSum
                    ? `${rangeSum.start} → ${rangeSum.end} · ${rangeSum.days} 个交易日`
                    : '拖动下方时间轴选择区间'}
                </span>
              </div>
              <div
                className="text-base font-semibold tabular-nums leading-none"
                style={{ color: rangeSum && rangeSum.sum < 0 ? '#0284c7' : '#e11d48' }}
              >
                {rangeSum ? `${rangeSum.sum > 0 ? '+' : ''}${fmt(rangeSum.sum, 0)} ${metric.unit ?? ''}` : '—'}
              </div>
            </div>
            <div className="mt-1 text-[10px] text-muted">
              区间内每日净申购累加，正为净申购、负为净赎回；默认最近 3 个月，随下方时间轴联动。
            </div>
          </div>
        )}

        {metric.key === 'erp' && <ErpBacktestNote />}
        {metric.key === 'ma250_dev' && <Ma250DevBacktestNote />}
        <BacktestNote metricKey={metric.key} />

        <div className="px-2 pt-3">
          {series.data?.compare && series.data.compare.rows.length > 0 && (
            <MaCompareReadout main={series.data.rows} cmp={series.data.compare} />
          )}
          {series.isLoading ? (
            <div className="flex h-72 items-center justify-center gap-2 text-xs text-muted">
              <Loader2 className="h-4 w-4 animate-spin" />
              加载历史序列…
            </div>
          ) : series.data && series.data.rows.length > 0 ? (
            <SeriesChart
              rows={series.data.rows}
              mainName={metric.name}
              p10={series.data.stats?.p10 ?? null}
              p90={series.data.stats?.p90 ?? null}
              color={metric.heat === 0 ? '#64748b' : LEVEL_COLOR[metric.signal_level]}
              overlay={series.data.overlay ?? null}
              overlays={series.data.overlays ?? null}
              compare={series.data.compare ?? null}
              unit={metric.unit}
              onRangeSum={isNetSub ? setRangeSum : undefined}
              defaultRecentDays={isNetSub ? 63 : 1250}
            />
          ) : (
            <div className="flex h-72 items-center justify-center text-xs text-muted">
              暂无序列数据
            </div>
          )}
        </div>

        <div className="px-4 pb-6 pt-2 text-[11px] leading-relaxed text-muted">
          <p>
            样本 {metric.samples.toLocaleString()} 个交易日，自 {metric.since} 起。
            灰色虚线为近 5 年的 10% / 90% 分位值；默认展示最近 {isNetSub ? '3 个月' : '5 年'}，可拖动下方滑块查看全历史。
          </p>
          {series.data?.compare && series.data.compare.rows.length > 0 && (
            <p className="mt-1">
              绿色线为{series.data.compare.name}（与本指标同为左轴、同单位{' '}
              {series.data.compare.unit ?? metric.unit}），可直接比较高低；两线之差反映短周期与长周期的位置关系。
            </p>
          )}
          {(() => {
            const ovs = (
              series.data?.overlays?.length
                ? series.data.overlays
                : series.data?.overlay
                  ? [series.data.overlay]
                  : []
            ).filter((o) => o.rows.length > 0)
            if (!ovs.length) return null
            return (
              <p className="mt-1">
                {ovs
                  .map(
                    (o, i) =>
                      `${OVERLAY_COLOR_NAMES[i % OVERLAY_COLOR_NAMES.length]}线为${o.name}`,
                  )
                  .join('、')}
                （右轴），仅作走势对照，不参与本指标的分位与极值计算。
              </p>
            )
          })()}
          {metric.heat !== 0 && (
            <p className="mt-1">
              冷热方向：{metric.heat > 0 ? '数值越高越偏热' : '数值越高越偏冷（利于抄底）'}；
              卡片上的「冷热分位」已按该方向归一，越高越热。
            </p>
          )}
        </div>
      </div>
    </div>
  )
}

// ── 股债性价比: 回测结论卡 ──
// 来源: scripts/market_metrics/erp_vs_shanghai_study.py 跑出, 完整结论见 docs/market-metrics-erp-vs-shanghai.md
// 样本 2005-04 ~ 2026-11-20(5,238 个 ERP 交易日); 数值为定稿口径, 改口径需同步脚本与文档
const ERP_WIN_TABLE: { label: string; win: number }[] = [
  { label: '< 0', win: 16 },
  { label: '0–2', win: 37 },
  { label: '2–4', win: 37 },
  { label: '4–6', win: 57 },
  { label: '6–8', win: 75 },
  { label: '≥ 8', win: 100 },
]

function ErpBacktestNote() {
  const [open, setOpen] = useState(false)
  return (
    <div className="mx-2 mt-3 rounded-btn border border-border bg-surface/70 px-3 py-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[11px] font-medium text-foreground">
          <Info className="h-3.5 w-3.5 text-accent" />
          回测结论
          <span className="font-normal tabular-nums text-muted">2005-04 ~ 2026-11-20 · 上证 5,238 个交易日</span>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="shrink-0 text-[10px] text-accent hover:underline"
        >
          {open ? '收起' : '展开细节'}
        </button>
      </div>

      <p className="mt-1.5 text-[11px] leading-relaxed text-secondary">
        <span className="font-medium text-foreground">能判断「底部区域」，不能判断「顶部时点」。</span>
        ERP 越高越便宜，历史上一旦进入高分位，未来一年上涨概率明显抬升；但泡沫期可以在极低分位维持很久，
        因此它适合当仓位温度计，不适合当精确择时开关。
      </p>

      <div className="mt-2 grid grid-cols-3 gap-2">
        {[
          { k: 'ERP ≥ 6', v: '一年后胜率 75%' },
          { k: '三大牛顶', v: '分位 1% / 3% / 6%' },
          { k: '熊底', v: '3/5 落在分位 ≥80' },
        ].map((it) => (
          <div key={it.k} className="rounded-btn border border-border bg-base/60 px-2 py-1.5">
            <div className="text-[10px] text-muted">{it.k}</div>
            <div className="mt-0.5 text-[11px] font-semibold tabular-nums text-foreground">{it.v}</div>
          </div>
        ))}
      </div>

      {open && (
        <div className="mt-2 space-y-2 border-t border-border pt-2 text-[11px] leading-relaxed text-secondary">
          <div>
            <div className="mb-1 text-[10px] text-muted">按 ERP 绝对值分档，未来 250 日上涨概率</div>
            <div className="grid grid-cols-3 gap-1 sm:grid-cols-6">
              {ERP_WIN_TABLE.map((r) => (
                <div
                  key={r.label}
                  className="flex items-baseline justify-between rounded-btn border border-border bg-base/60 px-1.5 py-1 tabular-nums"
                >
                  <span className="text-[10px] text-muted">{r.label}</span>
                  <span className="text-[11px] font-semibold text-foreground">{r.win}%</span>
                </div>
              ))}
            </div>
          </div>

          <ul className="list-disc space-y-1 pl-4">
            <li>
              <span className="text-foreground/80">「略贵」最危险：</span>
              20–40 分位未来一年平均 -4.8%、胜率仅 26%；0–20 的「极贵」反而 +14.2% / 40%，
              泡沫主升常出现在极贵区。
            </li>
            <li>
              <span className="text-foreground/80">底部要用耐心换：</span>
              分位 ≥80 的最长连续段达 430 个交易日，期间上证 -18.2%；分位 ≥90 出现过 16 次，
              2011–2013 连续 4 次触发后一年仍下跌。
            </li>
            <li>
              <span className="text-foreground/80">判顶基本无效：</span>
              低分位（≤10）9 次信号仅 5 次一年后下跌，2006-05 触发后一年还涨 162.9%；
              2009、2010、2021 三个中级顶当天分位只有 33% / 61% / 66%。
            </li>
            <li>
              <span className="text-foreground/80">加动量做右侧确认：</span>
              分位 ≥80 且近 20 日上涨时，一年胜率 66%；单纯左侧（仍在下跌）为 56%。
            </li>
            <li>
              <span className="text-foreground/80">ERP 是慢变量：</span>
              与上证同步日收益相关性 -0.05，与未来 250 日收益 +0.19，方向对但解释力弱。
            </li>
          </ul>

          <p className="text-[10px] text-muted">
            口径：ERP = 沪深300 盈利收益率 − 10 年期国债收益率（%），分位取过去 1,250 个交易日滚动百分位；
            前瞻收益以上证收盘计，不含分红与成本。逐日观测在一年窗口内重叠，胜率不等同独立样本概率；
            ERP &lt; 0 与 ERP ≥ 8 各只对应一轮行情，不能外推。
          </p>
        </div>
      )}
    </div>
  )
}

// ── 同轴对照读数: MA60 偏离 vs MA250 偏离（短长周期位置关系） ──
// 短长差 = MA60/MA250 − 1；负值=短均线在长均线下方(结构偏弱)，正值=在上方(结构偏强)
function MaCompareReadout({
  main,
  cmp,
}: {
  main: { date: string; value: number }[]
  cmp: { name: string; rows: { date: string; value: number }[] }
}) {
  const last = main[main.length - 1]
  if (!last) return null
  const peer =
    cmp.rows.find((r) => r.date === last.date) ?? cmp.rows[cmp.rows.length - 1]
  if (!peer) return null
  const ma250 = last.value
  const ma60 = peer.value
  const gap = ((1 + ma250 / 100) / (1 + ma60 / 100) - 1) * 100
  const signed = (v: number) => `${v > 0 ? '+' : ''}${v.toFixed(1)}%`
  return (
    <div className="mb-2 rounded-lg border border-border/60 bg-base/40 px-3 py-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        <span className="text-muted">短长差（MA60/MA250−1）</span>
        <span className="text-base font-semibold tabular-nums text-foreground">{signed(gap)}</span>
        <span className="text-muted">
          MA60 偏离 <span className="tabular-nums text-foreground">{signed(ma60)}</span>
        </span>
        <span className="text-muted">
          MA250 偏离 <span className="tabular-nums text-foreground">{signed(ma250)}</span>
        </span>
      </div>
      <div className="mt-1 text-[10px] leading-relaxed text-muted">
        负值＝短均线位于长均线下方（结构偏弱），正值＝短均线在上方（结构偏强）；|短长差| 越大，均线越发散。
      </div>
    </div>
  )
}

// ── 通用回测结论卡（数据驱动） ──
// 新增指标只往 BACKTEST_NOTES 加一段数据，不改组件；无数据的指标返回 null
type BacktestBand = { label: string; mean: number; win: number; dd?: number; n?: number }
type BacktestNoteData = {
  scope: string
  headline: string
  detail: string
  kpis: { k: string; v: string }[]
  bandTitle: string
  bands: BacktestBand[]
  findings: { label: string; text: string }[]
  method: string
}

// P3 五个弱信号指标：回测过，但一年期 |ρ| ≤ 0.034 且区间全跨 0，共用一张「无方向信号」说明卡
const NO_EDGE_NOTE: BacktestNoteData = {
  scope: '2005-01 ~ 2026-11-20 · 上证 5,065 个交易日',
  headline: '这个指标回测过了，但一年期相关性 |ρ| ≤ 0.034、置信区间全部跨 0：它描述当下状态，不预测一年方向。',
  detail:
    '五个弱信号指标（情绪综合分、涨停家数、涨跌家数比、站上 MA20 占比、20 日波动）用的是同一套口径：5 年滚动分位分 5 档、块 bootstrap 1,000 次。结果是五档一年均值只差 3–8 个百分点、胜率全部落在 45%–59%，没有一档能稳定区分未来一年。',
  kpis: [
    { k: '一年期 |ρ| 上限', v: '0.034' },
    { k: '分档胜率区间', v: '45%–59%' },
    { k: '覆盖率', v: '5,065 个交易日' },
    { k: '结论', v: '同步读数，非择时' },
  ],
  bandTitle: '',
  bands: [],
  findings: [
    {
      label: '逐指标相关系数：',
      text: '情绪综合分 +0.001、涨停家数 +0.003、涨跌家数比 +0.010、站上 MA20 占比 +0.034、20 日波动 -0.034；95% 区间全部跨 0。',
    },
    {
      label: '分档没有单调性：',
      text: '五档均值差 3–8 个百分点，胜率 45%–59%；与随机 50% 无法区分，硬讲「某档更好」会误导。',
    },
    {
      label: '彼此高度重叠：',
      text: '情绪综合分本身由这些分项合成；20 日波动与 60 日波动相关 0.87；涨停家数与连板高度相关仅 0.24 但同属情绪族。',
    },
    {
      label: '正确用法：',
      text: '当「当日情绪/宽度温度」读：配合量能、估值、拥挤度看共振，不单独作为买卖依据。',
    },
  ],
  method:
    '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；前瞻收益以上证收盘计，不含分红与成本；块 bootstrap（block=250，1,000 次）给 95% 区间；逐日观测高度重叠。',
}

const BACKTEST_NOTES: Record<string, BacktestNoteData> = {
  ind_conc5: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,065 个交易日',
    headline: '方向是顺势的，不是反转的：分位越高，未来一年越好；但顶和底都落在高分位，判不了顶。',
    detail:
      '分位从 0–20 到 80–100，一年后均值从 +4.9% 升到 +16.7%，最大回撤中位反而从 -11.3% 收窄到 -9.6%。抱团一旦形成，一年内大概率延续；代价是尾部风险集中，且统计上不显著。',
    kpis: [
      { k: '80–100 档', v: '一年 +16.7% / 63%' },
      { k: '顶与底同高', v: '2007 顶 95% · 2008 底 96%' },
      { k: 'ρ(一年)', v: '+0.166 · CI 跨 0' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 4.9, win: 36, dd: -11.3, n: 688 },
      { label: '20–40', mean: 6.7, win: 43, dd: -11.5, n: 763 },
      { label: '40–60', mean: 9.7, win: 53, dd: -10.0, n: 987 },
      { label: '60–80', mean: 12.5, win: 57, dd: -10.3, n: 1129 },
      { label: '80–100', mean: 16.7, win: 63, dd: -9.6, n: 1498 },
    ],
    findings: [
      { label: '顺势，不是反转：', text: '分位越高一年越好、回撤越小；与「抱团见顶」的直觉相反。' },
      {
        label: '顶底不可分：',
        text: '2007 顶 95%、2008 底 96%、2013 底 95%、2018 顶 99%，顶和底都在高分位；只有 2015 顶（25%）、2010 顶（7%）是低分位。',
      },
      {
        label: '尾部风险不对称：',
        text: '≥80 档 p10 -23.2%、最差 -70.9%（2007-09 后一年 -61.8%）。平均好不等于安全。',
      },
      {
        label: '统计不显著：',
        text: 'ρ +0.166，95%CI [-0.006, +0.349] 跨 0；2010 起 ρ +0.231，方向更干净但幅度不足以当独立信号。',
      },
      {
        label: '单日会被大盘股扭曲：',
        text: '2007-11-05 中石油上市，集中度单日 0.445→0.647，次日回落。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；前瞻收益以上证收盘计，不含分红与成本；逐日观测高度重叠，胜率不等同独立概率。行业标签用当前同花顺行业回填历史，存在轻微前视。',
  },
  amount_yi: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,065 个交易日',
    headline: '顶必放量，底不一定缩量；「缩量档 80% 胜率」是重叠样本造成的假象。',
    detail:
      '五轮牛市顶部的成交额分位都在 77% 以上，但 2013、2016 的放量恐慌底也在高位。低分位只有 250 天、去重后 3 次独立事件，不足以支撑「缩量抄底」。',
    kpis: [
      { k: '三轮牛顶分位', v: '89% / 100% / 99%' },
      { k: '缩量档独立事件', v: '3 次（非 250 天）' },
      { k: 'ρ(一年)', v: '-0.098 · CI 跨 0' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 16.0, win: 80, dd: -7.1, n: 250 },
      { label: '20–40', mean: 13.1, win: 63, dd: -10.2, n: 487 },
      { label: '40–60', mean: 8.3, win: 51, dd: -12.1, n: 776 },
      { label: '60–80', mean: 8.3, win: 55, dd: -10.2, n: 1311 },
      { label: '80–100', mean: 12.9, win: 45, dd: -11.1, n: 2241 },
    ],
    findings: [
      {
        label: '顶强底弱：',
        text: '2007 顶 89%、2009 顶 100%、2010 顶 99%、2015 顶 99%、2018 顶 77%；但 2013 底 61%、2016 底 76% 也在高位——「顶必放量，底不一定缩量」。',
      },
      {
        label: '80% 胜率是假象：',
        text: '≤20 分位 250 天去重后仅 3 次事件（2011-12 -7.4%、2012-07 -0.2%、2024-08 +33.9%），80% 来自 2024 年 240 多天的重叠观测。',
      },
      {
        label: '高分位均值高但胜率低：',
        text: '80–100 档均值 +12.9%、胜率仅 45%：放量不区分「牛市中继」和「顶部派发」。',
      },
      {
        label: '统计不显著：',
        text: 'ρ -0.098，95%CI [-0.386, +0.063]；2010 起 ρ -0.142，仍跨 0。',
      },
      {
        label: '漂移最严重：',
        text: '成交额 2005 年约 120 亿/日 → 2026 年约 24,067 亿/日，5 年分位只能粗略定位，z 口径更可信。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；前瞻收益以上证收盘计；缩量档胜率按独立事件而非逐日天数衡量。',
  },
  dd250: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,065 个交易日',
    headline: '回撤越深，一年后略好，但幅度与显著性都不够单独择时；它的日变化和 MA250 偏离几乎是同一条线。',
    detail:
      '按热度（回撤越深越高）从 0–20 到 80–100，一年均值从 -0.2% 升到 +2.6%，胜率从 43% 升到 58%，最大回撤中位基本不变。2010 年以后深回撤档胜率 64%、接近新高档 45%，方向更干净；但 ρ +0.095 的 95% 区间跨 0，且 9 次极深回撤中有 3 次一年后仍下跌。',
    kpis: [
      { k: '当前读数', v: '-16.7% · 热度 96%' },
      { k: '深回撤档（80–100）', v: '一年 +2.6% / 58%' },
      { k: 'ρ(一年)', v: '+0.095 · CI 跨 0' },
      { k: '与 MA250 偏离', v: '日变化相关 0.93' },
    ],
    bandTitle: '按 5 年滚动分位分档（热度=回撤深度），未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: -0.2, win: 43, dd: -10.3, n: 1044 },
      { label: '20–40', mean: 7.8, win: 47, dd: -11.2, n: 911 },
      { label: '40–60', mean: 2.0, win: 47, dd: -13.4, n: 1143 },
      { label: '60–80', mean: 3.4, win: 57, dd: -10.5, n: 863 },
      { label: '80–100', mean: 2.6, win: 58, dd: -10.4, n: 855 },
    ],
    findings: [
      {
        label: '恒等式，不是信号：',
        text: '牛顶当天必然 0%（创新高），熊底必然深（2008 -71%、2016 -49%、2019 -31%）；顶底读数由定义决定，只能事后确认，没有预测力。',
      },
      {
        label: '深回撤不等于见底：',
        text: '9 次热度≥90 的事件，一年后从 -69.1% 到 +74.5% 各半：2007-10 后 -69.1%、2015-07 后 -23.5%，但 2007-02 后 +74.5%、2008-10 后 +53.6%。',
      },
      {
        label: '2010 后方向更干净：',
        text: '深回撤档胜率 64%（469 天）vs 接近新高档 45%（879 天），ρ +0.103；比全样本更一致，仍不显著。',
      },
      {
        label: '与 MA250 偏离重叠：',
        text: '与 MA250 偏离日变化相关 0.93、水平相关 0.66；本质是同一偏离的「急跌版」，两者不要叠加使用。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日），方向取反（回撤越深=热度越高）；前瞻收益以上证收盘计，不含分红与成本；逐日观测高度重叠，胜率不等同独立概率。',
  },
  seal_rate: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,065 个交易日',
    headline: '封板率是日频情绪温度，不是择时器：高封板率后一年反而偏弱（ρ -0.090，区间不含 0），但幅度很小。',
    detail:
      '分位从 0–20 到 80–100，一年均值 +10.8% 降到 +7.1%，胜率 56% 降到 46%。这是本轮唯一置信区间不含 0 的指标，但 -0.09 的相关只能当「偏空提示」；熊底读数普遍很低（2%~22%），牛顶则在 22%~81% 之间分化。',
    kpis: [
      { k: '当前读数', v: '71.8% · 分位 59%' },
      { k: '高封板档（80–100）', v: '一年 +7.1% / 46%' },
      { k: 'ρ(一年)', v: '-0.090 · CI 不含 0' },
      { k: '与涨停家数', v: '日变化相关 0.29' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 10.8, win: 56, dd: -10.1, n: 899 },
      { label: '20–40', mean: 15.6, win: 57, dd: -10.2, n: 1042 },
      { label: '40–60', mean: 9.9, win: 54, dd: -10.4, n: 1051 },
      { label: '60–80', mean: 11.9, win: 49, dd: -10.3, n: 1068 },
      { label: '80–100', mean: 7.1, win: 46, dd: -12.1, n: 1005 },
    ],
    findings: [
      {
        label: '唯一显著，但很弱：',
        text: 'ρ -0.090，95%CI [-0.157, -0.020] 不含 0；2010 起 -0.073。方向稳定偏空，经济意义不足以单独触发卖出。',
      },
      {
        label: '熊底低封板：',
        text: '2016 底 2%、2008 底 18%、2019 底 21%、2013 底 22%；情绪冰点时涨停封不住，是同步确认而非领先信号。',
      },
      {
        label: '牛顶读数分化：',
        text: '2009 顶 81%、2010 顶 61%、2015 顶 58%、2007 顶 37%、2018 顶 22%；封板率不区分「强势主升」与「末端加速」。',
      },
      {
        label: '没有持续状态：',
        text: '≥80 从未连续 20 日，是日频跳动指标；单日读数噪声大，应看页面上的 5 日/20 日均值。',
      },
      {
        label: '与涨停家数不同源：',
        text: '与涨停家数日变化相关仅 0.29、与情绪评分 0.48；它衡量「封住的质量」而非「涨停的数量」，有独立信息。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；封板率=当日涨停未开板家数/涨停家数；前瞻收益以上证收盘计；逐日观测高度重叠，胜率不等同独立概率。',
  },
  avg_turnover: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,314 个交易日',
    headline: '单票成交额和全A成交额是同一条量能曲线的两种刻度（相关 0.87 / 日变化 0.91）；冷的时候一年胜率 73%，热的时候均值高但胜率只有 45%。',
    detail:
      '0–20 档一年 +10.6%、胜率 73%、回撤中位 -8.6%，是五档里最好的；80–100 档均值 +15.8% 但胜率仅 45%，均值被 2006–2007、2014–2015 的杠杆牛拉高，属于右偏分布。',
    kpis: [
      { k: '当前读数', v: '2.65 亿 · 分位 63%' },
      { k: '冷档（0–20）', v: '一年 +10.6% / 73%' },
      { k: '热档（80–100）', v: '一年 +15.8% / 45%' },
      { k: 'ρ(一年)', v: '-0.089 · CI 跨 0' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 10.6, win: 73, dd: -8.6, n: 541 },
      { label: '20–40', mean: 8.9, win: 49, dd: -11.8, n: 676 },
      { label: '40–60', mean: 8.4, win: 54, dd: -11.3, n: 867 },
      { label: '60–80', mean: 8.6, win: 54, dd: -9.8, n: 1255 },
      { label: '80–100', mean: 15.8, win: 45, dd: -11.4, n: 1726 },
    ],
    findings: [
      {
        label: '冷档胜率最高：',
        text: '0–20 档 541 天，一年 +10.6%、胜率 73%；但只有少数几段独立事件，需按事件而非天数理解。',
      },
      {
        label: '热档均值高、胜率低：',
        text: '80–100 档均值 +15.8% 但胜率 45%，均值与胜率背离，不要用均值判断方向。',
      },
      {
        label: '顶的确认强于底：',
        text: '2009 顶 99%、2015 顶 99%、2010 顶 98%、2007 顶 88%；熊底 2019 仅 8%、2016 底 74%。放量顶可靠，缩量底不可靠。',
      },
      {
        label: '与全A成交额重叠：',
        text: '与全A成交额水平相关 0.87、日变化 0.91，本质同一量能；两者只保留一个即可，不要叠加。',
      },
      {
        label: '长期漂移：',
        text: '2005 年约 0.19 亿/日 → 2026 年 2.65 亿/日，绝对水平不可比，只能用分位或去趋势 z。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；个股平均成交额=全A成交额/有成交个股数；前瞻收益以上证收盘计；逐日观测高度重叠。',
  },
  ma60_dev: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,065 个交易日',
    headline: '回测结果与 MA250 偏离几乎是同一条线（日变化相关 0.97）；低位胜率高，但全年相关系数接近 0。',
    detail:
      '0–20 档（超跌）一年胜率 65%、均值 +3.6%，2010 年以后过冷档胜率 72%；80–100 档（超买）均值 +14.0% 但胜率只有 53%。这是典型的「低位靠反转、高位靠趋势」——两段逻辑方向相反，合起来的 ρ 只有 +0.018。',
    kpis: [
      { k: '当前读数', v: '-6.7% · 分位 2%' },
      { k: '低位档（0–20）', v: '一年 +3.6% / 65%' },
      { k: 'ρ(一年)', v: '+0.018 · CI 跨 0' },
      { k: '与 MA250 偏离', v: '日变化相关 0.97' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 3.6, win: 65, dd: -11.2, n: 905 },
      { label: '20–40', mean: 4.7, win: 43, dd: -12.0, n: 1070 },
      { label: '40–60', mean: 13.5, win: 49, dd: -10.2, n: 1135 },
      { label: '60–80', mean: 11.2, win: 52, dd: -9.7, n: 901 },
      { label: '80–100', mean: 14.0, win: 53, dd: -9.5, n: 995 },
    ],
    findings: [
      {
        label: '低位靠反转：',
        text: '0–20 档一年胜率 65%，2010 起过冷档 72%（592 天）；均值只有 +3.6%，赢在概率不在幅度。',
      },
      {
        label: '高位靠趋势：',
        text: '80–100 档均值 +14.0%，但胜率 53%；超买不必然回落，多数时候是趋势中继。',
      },
      {
        label: '顶底读数干净：',
        text: '牛顶 86%~97%、熊底 0%~16%，五轮顶底全对；但这是同步确认，不是领先信号。',
      },
      {
        label: '与 MA250 偏离冗余：',
        text: '日变化相关 0.97、水平 0.72；MA60 只是更快的那条线，两张卡不要叠加使用。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；距 60 日均线偏离；前瞻收益以上证收盘计；逐日观测高度重叠。',
  },
  limit_down: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,065 个交易日',
    headline: '跌停家数几乎不预测收益（ρ -0.031）；它的价值只在描述情绪极值——熊底几乎必冷、牛顶几乎必热。',
    detail:
      '按热度（跌停越少越热）分档，五档一年均值 +5.6%~+14.7%、胜率 47%~58%，彼此差别不大。但顶底读数高度一致：2016 熊底 159 家、2013 底 9 家、2019 底 11 家、2008 底 13 家；五轮牛顶都是 0~3 家。',
    kpis: [
      { k: '当前读数', v: '65 家 · 热度 3%' },
      { k: '熊底读数', v: '159 家（2016-01）' },
      { k: '牛顶读数', v: '0–3 家（五轮全部）' },
      { k: 'ρ(一年)', v: '-0.031 · CI 跨 0' },
    ],
    bandTitle: '按 5 年滚动分位分档（热度=跌停越少越热），未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 9.9, win: 54, dd: -10.4, n: 1270 },
      { label: '20–40', mean: 13.6, win: 56, dd: -9.4, n: 1402 },
      { label: '40–60', mean: 8.5, win: 47, dd: -11.1, n: 1400 },
      { label: '60–80', mean: 14.7, win: 52, dd: -11.3, n: 778 },
      { label: '80–100', mean: 5.6, win: 58, dd: -10.3, n: 215 },
    ],
    findings: [
      {
        label: '前瞻几乎无效：',
        text: 'ρ(一年) -0.031，95%CI [-0.158,+0.058] 跨 0；2010 起 -0.039。跌停潮既可能是恐慌底，也可能是下跌中继。',
      },
      {
        label: '熊底必冷：',
        text: '2016 底 159 家、2008 底 13 家、2019 底 11 家、2013 底 9 家；跌停潮出现在底部区域，但常伴随继续下跌。',
      },
      {
        label: '牛顶必热：',
        text: '2007/2009/2010/2015/2018 五个顶都是 0~3 家跌停；极端平静反而是顶部特征之一。',
      },
      {
        label: '极值事件无规律：',
        text: '8 次「几乎无跌停」事件，一年后 -6.2% ~ +27.5%，样本太少，不能作为信号。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日），方向取反（跌停越多=热度越低）；前瞻收益以上证收盘计；逐日观测高度重叠。',
  },
  max_consecutive: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,065 个交易日',
    headline: '连板高度是接力情绪的极值刻度，但收益关系非单调：最高档和最低档都不差，中间 20–40 档最差。',
    detail:
      '80–100 档（高连板）一年 +16.6%、胜率 58%；0–20 档（无连板）+5.8%、胜率 60%；夹在中间的 20–40 档只有 +0.1%、胜率 45%、回撤中位 -13.1%。连板刚熄火的阶段反而是最差的位置。',
    kpis: [
      { k: '当前读数', v: '4 板 · 分位 34%' },
      { k: '最高档（80–100）', v: '一年 +16.6% / 58%' },
      { k: '最差档（20–40）', v: '一年 +0.1% / 45%' },
      { k: 'ρ(一年)', v: '+0.074 · CI 跨 0' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 5.8, win: 60, dd: -9.4, n: 392 },
      { label: '20–40', mean: 0.1, win: 45, dd: -13.1, n: 1029 },
      { label: '40–60', mean: 15.0, win: 53, dd: -10.9, n: 994 },
      { label: '60–80', mean: 11.9, win: 49, dd: -11.0, n: 1159 },
      { label: '80–100', mean: 16.6, win: 58, dd: -8.0, n: 1491 },
    ],
    findings: [
      {
        label: '非单调：',
        text: '20–40 档（连板高度刚回落）最差，+0.1% / 45% / 回撤 -13.1%；两端反而更好。',
      },
      {
        label: '高连板不等于必跌：',
        text: '80–100 档 +16.6% / 58%、回撤中位 -8.0%，是五档里回撤最小的；极端情绪往往对应主升段而非顶部。',
      },
      {
        label: '20 板只有一次：',
        text: '2015-06 的 20 板是样本内唯一极值；其余高位多在 11–17 板，高位档的结论依赖少数几段。',
      },
      {
        label: '与涨停家数近独立：',
        text: '与涨停家数日变化相关 0.049、与封板率 0.061；连板高度衡量「接力的极限」而非「涨停的广度」。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；连板高度为当日最高连续涨停板数；离散小整数，分位含义为「历史上少有的高度」；前瞻收益以上证收盘计。',
  },
  vol60: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,005 个交易日',
    headline: '波动率只有一头有用：高波动档一年回撤中位 -19.6%、均值 +3.9%，其余档位无序；相关系数接近 0。',
    detail:
      '80–100 档一年均值仅 +3.9%、回撤中位 -19.6%，是五档里唯一明确变差的；60–80 档看起来 +14.0% / 72%，但 918 天集中在少数几段高波动行情里，是重叠样本造成的。',
    kpis: [
      { k: '当前读数', v: '12.4% · 分位 35%' },
      { k: '高波动档（80–100）', v: '一年 +3.9% / 48%' },
      { k: '高波动档回撤', v: '中位 -19.6%' },
      { k: 'ρ(一年)', v: '+0.009 · CI 跨 0' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 11.5, win: 51, dd: -8.8, n: 1430 },
      { label: '20–40', mean: 8.5, win: 39, dd: -12.4, n: 1127 },
      { label: '40–60', mean: 8.7, win: 55, dd: -7.7, n: 613 },
      { label: '60–80', mean: 14.0, win: 72, dd: -8.6, n: 918 },
      { label: '80–100', mean: 3.9, win: 48, dd: -19.6, n: 917 },
    ],
    findings: [
      {
        label: '只有高波动是坏消息：',
        text: '80–100 档回撤中位 -19.6%（其余 -7.7%~-12.4%），均值 +3.9% 最低；高波动 = 尾部风险。',
      },
      {
        label: '60–80 的 72% 不可信：',
        text: '918 天集中在 2008、2015、2022 等少数高波动段，重叠观测把胜率放大，独立事件只有几次。',
      },
      {
        label: '与 20 日波动同源：',
        text: '水平相关 0.87、日变化 0.50；只是窗口不同，不应作为两张独立信号使用。',
      },
      {
        label: '顶底读数不区分：',
        text: '2008 底 48.5%（98%）、2015 顶 29.8%（96%）、2018 顶 10.1%（19%）；高波动既出现在顶也出现在底。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；60 日年化波动率；前瞻收益以上证收盘计；逐日观测高度重叠。',
  },
  amount_ma20_ratio: {
    scope: '2005-01 ~ 2026-11-20 · 上证 5,046 个交易日',
    headline: '只有 20 日尺度有微弱动量（ρ +0.080，区间不含 0），一年期完全没有信号。它适合解释「当天放没放量」，不适合判断一年方向。',
    detail:
      '分档看，高倍数档（80–100）一年 +13.3% / 58%，但 ρ(一年) 只有 +0.037、区间跨 0；而 ρ(20 日) +0.080、95%CI [+0.021,+0.139]，是本指标唯一站得住的统计事实——放量当天之后短期略强。',
    kpis: [
      { k: '当前读数', v: '0.87x · 分位 22%' },
      { k: 'ρ(20 日)', v: '+0.080 · CI 不含 0' },
      { k: 'ρ(一年)', v: '+0.037 · CI 跨 0' },
      { k: '80–100 档', v: '一年 +13.3% / 58%' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 8.7, win: 51, dd: -10.4, n: 902 },
      { label: '20–40', mean: 8.1, win: 52, dd: -10.6, n: 1076 },
      { label: '40–60', mean: 9.2, win: 51, dd: -10.9, n: 1098 },
      { label: '60–80', mean: 14.4, win: 50, dd: -10.8, n: 1053 },
      { label: '80–100', mean: 13.3, win: 58, dd: -9.2, n: 917 },
    ],
    findings: [
      {
        label: '只有短期有意义：',
        text: 'ρ(20 日) +0.080 且 CI 不含 0；ρ(60 日) +0.011、ρ(一年) +0.037 都跨 0。它是短线量能读数，不是年度择时。',
      },
      {
        label: '顶放量、底缩量：',
        text: '牛顶 1.01–1.19x（2018 顶 1.19）、熊底 0.65–0.73x（2016 底 0.73、2010 底 0.66）；描述力强，预测力弱。',
      },
      {
        label: '自除了长期漂移：',
        text: '因为除以 20 日均值，它与全 A 成交额水平相关只有 0.109（日变化 0.614），比成交额更适合跨年代比较。',
      },
      {
        label: '35 次放量事件分化大：',
        text: '一年后 -32.4%（2007-07）到 +160.3%（2006-03）；放量发生在牛市中继还是顶部派发，指标本身分不出。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口，最少 250 日）；成交额/20 日均成交额；前瞻收益以上证收盘计；逐日观测高度重叠。',
  },
  etf_ratio20: {
    scope: '2021-02 ~ 2026-11-20 · 上证 1,405 个交易日（仅 5.8 年）',
    headline: '样本只有 5.8 年，一年期 ρ≈0；20 日动量显著也只是短期噪声。不足以支撑年度择时，卡片仅作口径说明。',
    detail:
      '2021-02 才有 ETF 数据。分档 5 档天数 197–286 天，看似均衡，但只覆盖「2021 牛尾 → 2022 熊 → 2023–24 震荡 → 2025–26 反弹」这一轮，独立事件只有 4–5 段。ρ(一年) +0.001，几乎完全无关。',
    kpis: [
      { k: '当前读数', v: '2.32x · 分位 98%' },
      { k: '样本长度', v: '5.8 年（1,405 天）' },
      { k: 'ρ(一年)', v: '+0.001 · CI 跨 0' },
      { k: '与 ETF 成交额', v: '日变化相关 0.91' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 8.6, win: 68, dd: -8.8, n: 268 },
      { label: '20–40', mean: 4.9, win: 55, dd: -10.5, n: 201 },
      { label: '40–60', mean: 6.6, win: 60, dd: -9.5, n: 197 },
      { label: '60–80', mean: 5.9, win: 56, dd: -9.0, n: 204 },
      { label: '80–100', mean: 7.5, win: 67, dd: -8.2, n: 286 },
    ],
    findings: [
      {
        label: '样本不足：',
        text: '5.8 年只覆盖一轮完整牛熊 + 一段震荡，独立样本 4–5 段，任何分档差异都可能是这一轮的偶然。',
      },
      {
        label: '一年期无信号：',
        text: 'ρ(一年) +0.001、95%CI [-0.077,+0.092]；ρ(20 日) +0.127 显著，但那是短期动量，不能外推到年度。',
      },
      {
        label: '极值事件无规律：',
        text: '9 次热度≥90，一年后 -7.4% ~ +18.1%；9 次≤10，一年后 -7.7% ~ +35.7%，方向不一致。',
      },
      {
        label: '与 ETF 成交额同源：',
        text: '与核心 ETF 成交额日变化相关 0.91、水平 0.65；它是成交额的「相对刻度」，不是新信息。',
      },
    ],
    method:
      '口径：5 年滚动分位（1,250 日窗口）；ETF 量能倍数=核心 ETF 篮子成交额 ÷ 前 20 个交易日中位数；前瞻收益以上证收盘计。样本不足，结论仅供参考。',
  },
  etf_breadth: {
    scope: '2021-02 ~ 2026-11-20 · 上证 1,405 个交易日（仅 5.8 年）',
    headline: '5.8 年样本；分档看似有规律（20–40 档 83% 胜率），但该档只有 55 天，是重叠样本造成的假象。',
    detail:
      '20–40 档 55 天、一年 +13.4% / 83% / 回撤中位 -0.5%，看起来完美，但 55 天集中在 2–3 段行情里，独立样本只有个位数。ρ(一年) +0.093，95%CI 下限 -0.007 贴着 0，属于边缘不显著。',
    kpis: [
      { k: '当前读数', v: '35% · 分位 90%' },
      { k: '样本长度', v: '5.8 年（1,405 天）' },
      { k: 'ρ(一年)', v: '+0.093 · CI 跨 0' },
      { k: '20–40 档天数', v: '仅 55 天' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 7.2, win: 65, dd: -10.3, n: 182 },
      { label: '20–40', mean: 13.4, win: 83, dd: -0.5, n: 55 },
      { label: '40–60', mean: 5.3, win: 53, dd: -10.0, n: 400 },
      { label: '60–80', mean: 7.9, win: 69, dd: -9.0, n: 206 },
      { label: '80–100', mean: 7.5, win: 66, dd: -8.5, n: 313 },
    ],
    findings: [
      {
        label: '样本不足：',
        text: '5.8 年、1,405 天；与 etf_ratio20 同源（相关 0.75），两张卡不应叠加。',
      },
      {
        label: '83% 是假象：',
        text: '20–40 档仅 55 天、回撤中位 -0.5%，说明这 55 天全落在同一段上涨里；不是可复用的规律。',
      },
      {
        label: '边缘不显著：',
        text: 'ρ(一年) +0.093，95%CI [-0.007,+0.186]；下限贴 0，按 5.8 年样本不能判定为有效。',
      },
      {
        label: '当前在极端高位：',
        text: '当前 35%、分位 90%，属于「多数 ETF 同步放量」；历史上该位置一年后 +7.5% / 66%，与全样本均值接近。',
      },
    ],
    method:
      '口径：5 年滚动分位（样本仅 1,405 天）；放量广度=20 只核心 ETF 中「20 日中位倍数 ≥1.5」的只数占比；前瞻收益以上证收盘计。样本不足，结论仅供参考。',
  },
  score: NO_EDGE_NOTE,
  limit_up: NO_EDGE_NOTE,
  up_ratio: NO_EDGE_NOTE,
  above_ma20_pct: NO_EDGE_NOTE,
  vol20: NO_EDGE_NOTE,
  // ── P4：无冷热方向（heat=0）的 8 个指标，改用「20 日变化」口径回测 ──
  div_growth: {
    scope: '20 日变化口径 · 5 年滚动分位 · 分位可算 3,731 日',
    headline: '无效：20 日变化的分位高低与未来一年收益几乎无关（ρ +0.042，CI 跨 0）。',
    detail:
      '红利/创业板比值改看 20 日变化后，五档一年均值 +2.3% ~ +9.3%、胜率 51%–60%，40–60 与 60–80 档最好、两端反而略低，不构成单调规律。当前 20 日变化落在 5 年 99% 分位，即红利相对成长到了最极端的走强加速位置，这只能读作风格状态，不是买点或卖点。',
    kpis: [
      { k: '当前变化分位', v: '99%' },
      { k: 'ρ(一年)', v: '+0.042 · CI 跨 0' },
      { k: '分档胜率区间', v: '51%–60%' },
    ],
    bandTitle: '按 20 日变化的 5 年分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 2.3, win: 51, dd: -11.1, n: 790 },
      { label: '20–40', mean: 5.3, win: 52, dd: -10.9, n: 740 },
      { label: '40–60', mean: 9.3, win: 59, dd: -8.6, n: 744 },
      { label: '60–80', mean: 8.1, win: 60, dd: -8.2, n: 742 },
      { label: '80–100', mean: 4.8, win: 56, dd: -9.4, n: 715 },
    ],
    findings: [
      {
        label: '为什么不看水平：',
        text: '红利/成长比值本身随两方相对估值长期漂移，绝对水平没有可比含义，所以口径换成 20 日变化。',
      },
      {
        label: '变化也没有信息：',
        text: 'ρ(一年) +0.042、95%CI [-0.129,+0.181]；ρ(20 日) -0.045，三个月 +0.105 也只是贴边。',
      },
      {
        label: '正确用法：',
        text: '当风格轮动的同步读数：知道钱在往红利还是往成长流，不据此做一年期仓位决定。',
      },
    ],
    method:
      '口径：20 日变化值（当日比值 − 20 个交易日前比值）的 5 年滚动分位（1,250 日窗口，最少 250 日）；前瞻收益以上证收盘计；块 bootstrap（block=250，1,000 次）。',
  },
  large_small: {
    scope: '20 日变化口径 · 5 年滚动分位 · 分位可算 5,045 日',
    headline: '无效：分档均值差 12 个百分点但不单调，ρ(一年) +0.008，统计上与 0 无区别。',
    detail:
      '沪深300/中证1000 的 20 日变化分档，20–40 档一年 +17.1% / 55% 最好，0–20 档 +5.5% / 46% 最差，但 80–100 档又回到 +11.4% / 57%，没有方向性。2010 年以后过热档胜率 59%、过冷档 43%，看着有 16 个百分点的差，可换成均值只有 +0.021 的相关系数，撑不起规则。',
    kpis: [
      { k: '当前变化分位', v: '99%' },
      { k: 'ρ(一年)', v: '+0.008 · CI 跨 0' },
      { k: '2010 起过热/过冷胜率', v: '59% vs 43%' },
    ],
    bandTitle: '按 20 日变化的 5 年分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 5.5, win: 46, dd: -12.4, n: 827 },
      { label: '20–40', mean: 17.1, win: 55, dd: -10.0, n: 1104 },
      { label: '40–60', mean: 10.7, win: 49, dd: -11.0, n: 1136 },
      { label: '60–80', mean: 7.3, win: 54, dd: -9.8, n: 1059 },
      { label: '80–100', mean: 11.4, win: 57, dd: -8.5, n: 919 },
    ],
    findings: [
      {
        label: '20–40 档别当真：',
        text: '+17.1% 是 1,104 天的均值，被 2014–2015 与 2019–2020 两段小盘行情拉起来；单看均值会误判成强信号。',
      },
      {
        label: '胜率差不可迁移：',
        text: '2010 起过热 59% / 过冷 43%，但在 60–80 与 80–100 两档均值反而低于 20–40 档，说明不是单调关系。',
      },
      {
        label: '正确用法：',
        text: '当大小盘风格强弱的同步读数，与红利/成长、价值/成长一起看，判断钱在往哪个市值层走。',
      },
    ],
    method:
      '口径：20 日变化值的 5 年滚动分位；沪深300÷中证1000；前瞻收益以上证收盘计；块 bootstrap（block=250，1,000 次）。',
  },
  value_growth: {
    scope: '20 日变化口径 · 5 年滚动分位 · 分位可算 3,830 日',
    headline: '无效：只有 60–80 档突出（+11.6% / 64%），80–100 档立刻掉回 51%，是单档巧合。',
    detail:
      '全指价值/全指成长的 20 日变化分五档后，0–20 档 +1.4% / 53%、20–40 档 +0.1% / 42%、40–60 档 +9.5% / 59%、60–80 档 +11.6% / 64%、80–100 档 +4.0% / 51%。中间偏高档看起来最好，但最高档又回落，整体 ρ(一年) +0.055、CI [-0.079,+0.200]。',
    kpis: [
      { k: '当前变化分位', v: '99%' },
      { k: 'ρ(一年)', v: '+0.055 · CI 跨 0' },
      { k: '最佳档', v: '60–80 · 64%' },
    ],
    bandTitle: '按 20 日变化的 5 年分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 1.4, win: 53, dd: -10.8, n: 848 },
      { label: '20–40', mean: 0.1, win: 42, dd: -12.5, n: 649 },
      { label: '40–60', mean: 9.5, win: 59, dd: -8.1, n: 638 },
      { label: '60–80', mean: 11.6, win: 64, dd: -8.7, n: 745 },
      { label: '80–100', mean: 4.0, win: 51, dd: -9.9, n: 950 },
    ],
    findings: [
      {
        label: '64% 不能复用：',
        text: '60–80 档 64% 看似最好，但 80–100 档 951 天、胜率 51%，档位越高并不继续变好，属于样本内最优档而非规律。',
      },
      {
        label: '最差档有信息：',
        text: '20–40 档 +0.1% / 42% / 回撤 -12.5%，是五档里唯一明显偏负的位置：价值刚开始相对走强时，往往还在下跌途中。',
      },
      {
        label: '正确用法：',
        text: '与红利/成长同步读，只用于识别风格切换方向，不单独决定买卖。',
      },
    ],
    method:
      '口径：20 日变化值的 5 年滚动分位；全指价值÷全指成长；前瞻收益以上证收盘计；块 bootstrap（block=250，1,000 次）。',
  },
  etf_amount_yi: {
    scope: '2021-01 ~ 2026-11-20 · 1,425 个交易日 · 可分位 1,156 日（仅 5.6 年）',
    headline: '只有 20 日这个尺度有效（ρ +0.167，CI 不含 0）；一年期无效，且极端放量反而没有优势。',
    detail:
      '20 只核心 ETF 成交额合计的 20 日变化，分档后一年均值从 +4.6% 到 +9.4%，但 0–20 档（缩量）反而 +9.4% / 70%，80–100 档 +7.4% / 66%，过热并不比过冷好。真正成立的只有 20 日相关：ρ(20 日) +0.167、95%CI [+0.112,+0.239]。但 9 次分位≥90 的极端放量，未来 20 日 5 正 4 负、均值仅 +0.1%（区间 -5.2% ~ +4.7%），说明「温和放量偏强」在极端位置不成立。',
    kpis: [
      { k: '当前变化分位', v: '97%' },
      { k: 'ρ(20 日)', v: '+0.167 · CI 不含 0' },
      { k: 'ρ(一年)', v: '-0.023 · CI 跨 0' },
      { k: '极端档 20 日', v: '9 次 · 5 正 4 负' },
    ],
    bandTitle: '按 20 日变化的 5 年分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 9.4, win: 70, dd: -9.0, n: 324 },
      { label: '20–40', mean: 4.6, win: 52, dd: -10.9, n: 164 },
      { label: '40–60', mean: 4.9, win: 59, dd: -10.6, n: 157 },
      { label: '60–80', mean: 5.8, win: 53, dd: -8.8, n: 151 },
      { label: '80–100', mean: 7.4, win: 66, dd: -7.4, n: 360 },
    ],
    findings: [
      {
        label: '为什么换口径：',
        text: 'ETF 成交额随规模逐年扩张，2021 年的「高位」到 2024 年只是常态，绝对水平不可比，必须看变化。',
      },
      {
        label: '短周期还有效：',
        text: 'ρ(20 日) +0.167 是本轮 8 个指标里最强的正相关；但 ρ(60 日) +0.053、ρ(一年) -0.023 全部跨 0，只在当月尺度可用。',
      },
      {
        label: '极端位置要打问号：',
        text: '分位≥90 的 9 次事件，未来 20 日 5 正 4 负、均值 +0.1%（-5.2% ~ +4.7%），与 +0.167 的平均关系矛盾，说明关系是非线性的。',
      },
      {
        label: '样本只有 5.6 年：',
        text: '1,156 个可分位日，且经历过 2022 熊市与 2024–2025 两轮，结论稳定性远低于 20 年样本的指标。',
      },
    ],
    method:
      '口径：20 日变化值的 5 年滚动分位；标的为 20 只核心 ETF 二级市场成交额合计；前瞻收益以上证收盘计；块 bootstrap（block=250，1,000 次）。',
  },
  etf_net_sub_yi: {
    scope: '2015-01 ~ 2026-11-20 · 2,886 个交易日 · 可分位 2,617 日',
    headline: '弱的反向信号：ρ(20 日) -0.059 不含 0，但 20 次极端事件 11 正 9 负、均值 +0.4%，事件层面证不了。',
    detail:
      '沪市核心 ETF 当日净申购可正可负，改看 20 日变化后，0–20 档 +3.5% / 57%、20–40 档 +4.4% / 65%、40–60 档 +4.4% / 68%、60–80 档 +3.0% / 60%、80–100 档 +3.3% / 56%，中间两档最好、两端反而差。ρ(20 日) -0.059、95%CI [-0.093,-0.023] 不含 0，是本轮第二个「不含 0」的结果，但 |ρ| 太小，且 20 次极端事件 11 正 9 负、均值 +0.4%，分档与事件两条证据互相矛盾，结论只能停在「提示」。',
    kpis: [
      { k: '当前 20 日变化', v: '+91.1 亿 · 分位 93%' },
      { k: 'ρ(20 日)', v: '-0.059 · CI 不含 0' },
      { k: 'ρ(一年)', v: '-0.013 · CI 跨 0' },
      { k: '最佳档', v: '40–60 · 68%' },
    ],
    bandTitle: '按 20 日变化的 5 年分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 3.5, win: 57, dd: -9.5, n: 713 },
      { label: '20–40', mean: 4.4, win: 65, dd: -8.2, n: 419 },
      { label: '40–60', mean: 4.4, win: 68, dd: -6.4, n: 349 },
      { label: '60–80', mean: 3.0, win: 60, dd: -8.9, n: 402 },
      { label: '80–100', mean: 3.3, win: 56, dd: -9.2, n: 734 },
    ],
    findings: [
      {
        label: '为什么会反向：',
        text: 'ETF 大额净申购常发生在急跌之后（抄底资金进场），此时市场情绪尚未修复，未来 20 日继续磨底的概率更高。',
      },
      {
        label: '只有 20 日是负的：',
        text: 'ρ(20 日) -0.059 不含 0，但 ρ(60 日) -0.005、ρ(一年) -0.013 都跨 0；信号只在当月尺度、且强度很弱。',
      },
      {
        label: '极端档不一致：',
        text: '20 次分位≥90 的事件，未来 20 日 11 正 9 负、均值 +0.4%，其中 2024-08-29（+18.2%）、2020-03-06（-8.9%）、2025-03-11（-5.7%）跨度极大；事件层面看不出方向。',
      },
      {
        label: '正确用法：',
        text: '当「资金在抄底」的反向温度计：申购突然放大时，不必急着追，但也绝不据此做空。',
      },
    ],
    method:
      '口径：20 日变化值的 5 年滚动分位；标的为 16 只沪市核心 ETF 当日一级市场净申购（亿元）；前瞻收益以上证收盘计；块 bootstrap（block=250，1,000 次）。',
  },
  etf_net_sub_5d: {
    scope: '20 日变化口径 · 5 年滚动分位 · 分位可算 2,614 日',
    headline: '无效：五档胜率全部落在 55%–66%，ρ(一年) -0.003，与随机没有区别。',
    detail:
      '5 日累计净申购本身已平滑了单日噪声，再做 20 日变化后信息几乎没有增量：0–20 档 +4.4% / 60%、40–60 档 +3.6% / 66%、80–100 档 +3.9% / 55%，五档均值只差 1.7 个百分点，回撤中位 -6.2% ~ -9.7%。',
    kpis: [
      { k: '当前变化分位', v: '63%' },
      { k: 'ρ(一年)', v: '-0.003 · CI 跨 0' },
      { k: '分档均值区间', v: '+2.7% ~ +4.4%' },
    ],
    bandTitle: '按 20 日变化的 5 年分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 4.4, win: 60, dd: -9.7, n: 698 },
      { label: '20–40', mean: 2.7, win: 60, dd: -8.5, n: 408 },
      { label: '40–60', mean: 3.6, win: 66, dd: -6.2, n: 355 },
      { label: '60–80', mean: 3.1, win: 63, dd: -8.9, n: 391 },
      { label: '80–100', mean: 3.9, win: 55, dd: -9.3, n: 762 },
    ],
    findings: [
      {
        label: '二次平滑把信息抹掉了：',
        text: '净申购 → 5 日累计 → 再取 20 日变化，两层窗口叠加后基本只剩噪声，ρ 全部在 ±0.03 以内。',
      },
      {
        label: '和单日版本不同：',
        text: '单日净申购（20 日变化）还有 -0.059 的短期反向关系，5 日版本没有；想看资金信号优先看单日那张卡。',
      },
      {
        label: '正确用法：',
        text: '只作「近一周资金净流入规模」的展示，不参与判断。',
      },
    ],
    method:
      '口径：20 日变化值的 5 年滚动分位；标的为沪市核心 ETF 近 5 个交易日净申购累计；前瞻收益以上证收盘计；块 bootstrap（block=250，1,000 次）。',
  },
  ind_dispersion: {
    scope: '20 日变化口径 · 5 年滚动分位 · 分位可算 5,044 日',
    headline: '无效，且是 8 个里最平的一个：五档一年均值 +9.0% ~ +12.0%、胜率 50%–56%，ρ -0.004。',
    detail:
      '行业涨跌离散度的 20 日变化分五档后，均值差只有 3 个百分点、胜率差 6 个百分点，回撤中位 -9.8% ~ -11.2%。这是典型的「没有信息」形状：任何一档都接近全样本平均，讲「分化加剧→如何如何」全是事后叙事。',
    kpis: [
      { k: '当前变化分位', v: '81%' },
      { k: 'ρ(一年)', v: '-0.004 · CI 跨 0' },
      { k: '分档胜率区间', v: '50%–56%' },
    ],
    bandTitle: '按 20 日变化的 5 年分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 11.0, win: 50, dd: -11.2, n: 999 },
      { label: '20–40', mean: 12.0, win: 56, dd: -9.8, n: 1006 },
      { label: '40–60', mean: 9.6, win: 52, dd: -10.4, n: 1043 },
      { label: '60–80', mean: 9.0, win: 50, dd: -10.9, n: 993 },
      { label: '80–100', mean: 11.7, win: 53, dd: -10.2, n: 1003 },
    ],
    findings: [
      {
        label: '看极值更清楚：',
        text: '2007 顶 89%、2009 顶 97%、2015 顶 66%、2008 底 37%、2013 底 71%、2016 底 92%——牛顶熊底都出现过极高和极低读数，没有方向。',
      },
      {
        label: '与 ind_conc5 不同：',
        text: '抱团集中度（ind_conc5）有 +0.166 的顺势关系，离散度没有；这两个指标虽同属行业结构，但结论完全不同。',
      },
      {
        label: '正确用法：',
        text: '当「今天板块是齐涨齐跌还是各走各的」的同步描述，配合领涨行业切换看轮动，不做择时。',
      },
    ],
    method:
      '口径：20 日变化值的 5 年滚动分位；离散度=当日行业涨跌幅的截面标准差；前瞻收益以上证收盘计；块 bootstrap（block=250，1,000 次）。',
  },
  ind_switch_20: {
    scope: '水平分位口径 · 5 年滚动分位 · 分位可算 5,046 日',
    headline: '无效，但方向偏负：轮动越快、后续一年越弱（ρ -0.106）；置信区间太宽，扛不住结论。',
    detail:
      '20 日领涨行业切换次数本身就是 0–20 的次数，可比，直接用水平分位。分档结果：0–20 档一年 +25.0% / 55%（被 2006–2007 牛市拉高）、20–40 档 +10.9% / 55%、40–60 档 +6.3% / 55%、60–80 档 +6.6% / 47%、80–100 档 +8.5% / 46%。切换越频繁，一年胜率越低，但 ρ -0.106 的 95%CI 是 [-0.333,+0.144]，跨 0 跨得很彻底。',
    kpis: [
      { k: '当前读数', v: '4 次 · 分位 77%' },
      { k: 'ρ(一年)', v: '-0.106 · CI 跨 0' },
      { k: '2010 起 ρ(一年)', v: '-0.150 · 43% vs 46%' },
    ],
    bandTitle: '按 5 年滚动分位分档，未来 250 日表现（均值 / 胜率 / 回撤中位）',
    bands: [
      { label: '0–20', mean: 25.0, win: 55, dd: -14.1, n: 730 },
      { label: '20–40', mean: 10.9, win: 55, dd: -10.0, n: 1155 },
      { label: '40–60', mean: 6.3, win: 55, dd: -9.6, n: 1320 },
      { label: '60–80', mean: 6.6, win: 47, dd: -12.0, n: 905 },
      { label: '80–100', mean: 8.5, win: 46, dd: -8.5, n: 936 },
    ],
    findings: [
      {
        label: '+25% 是牛市残留：',
        text: '0–20 档 730 天里含 2006–2007 整段大牛市；2010 年以后落进过冷档（≤20 分位）的只剩 291 天，过热档胜率 43%、过冷档 46%，优势消失。',
      },
      {
        label: '负相关解释得通但证不了：',
        text: '轮动极快=没有主线、资金四处试探，一年后往往不如主线清晰时；但 CI [-0.333,+0.144] 太宽，不能用。',
      },
      {
        label: '牛顶熊底都读低值：',
        text: '2008 底 0 次、2013 底 0 次、2015 顶 0 次、2016 底 0 次，而 2010 底 1 次/95% 分位——极端位置读数无规律。',
      },
      {
        label: '正确用法：',
        text: '当「市场有没有主线」的同步描述：数值低=主线稳定，数值高=反复换手，不据此做仓位。',
      },
    ],
    method:
      '口径：20 日领涨切换次数（ind_top1_switch 的 20 日累计）的 5 年滚动分位；前瞻收益以上证收盘计；块 bootstrap（block=250，1,000 次）。',
  },
}

function BacktestNote({ metricKey }: { metricKey: string }) {
  const [open, setOpen] = useState(false)
  const d = BACKTEST_NOTES[metricKey]
  if (!d) return null
  return (
    <div className="mx-2 mt-3 rounded-btn border border-border bg-surface/70 px-3 py-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[11px] font-medium text-foreground">
          <Info className="h-3.5 w-3.5 text-accent" />
          回测结论
          <span className="font-normal tabular-nums text-muted">{d.scope}</span>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="shrink-0 text-[10px] text-accent hover:underline"
        >
          {open ? '收起' : '展开细节'}
        </button>
      </div>

      <p className="mt-1.5 text-[11px] leading-relaxed text-secondary">
        <span className="font-medium text-foreground">{d.headline}</span> {d.detail}
      </p>

      <div className="mt-2 grid grid-cols-3 gap-2">
        {d.kpis.map((it) => (
          <div key={it.k} className="rounded-btn border border-border bg-base/60 px-2 py-1.5">
            <div className="text-[10px] text-muted">{it.k}</div>
            <div className="mt-0.5 text-[11px] font-semibold tabular-nums text-foreground">{it.v}</div>
          </div>
        ))}
      </div>

      {open && (
        <div className="mt-2 space-y-2 border-t border-border pt-2 text-[11px] leading-relaxed text-secondary">
          {d.bands.length > 0 && (
            <div>
              <div className="mb-1 text-[10px] text-muted">{d.bandTitle}</div>
              <div className="grid grid-cols-2 gap-1 sm:grid-cols-5">
                {d.bands.map((r) => (
                  <div key={r.label} className="rounded-btn border border-border bg-base/60 px-1.5 py-1">
                    <div className="flex items-baseline justify-between text-[10px] tabular-nums text-muted">
                      <span>{r.label}</span>
                      {r.n !== undefined && <span>{r.n}</span>}
                    </div>
                    <div className="mt-0.5 flex items-baseline justify-between gap-1 tabular-nums">
                      <span className="text-[10px] text-foreground/70">
                        均值 {r.mean > 0 ? '+' : ''}{r.mean.toFixed(1)}%
                      </span>
                      <span className="text-[11px] font-semibold text-foreground">胜率 {r.win}%</span>
                    </div>
                    {r.dd !== undefined && (
                      <div className="mt-0.5 text-[10px] tabular-nums text-muted">
                        回撤中位 {r.dd.toFixed(1)}%
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          <ul className="list-disc space-y-1 pl-4">
            {d.findings.map((f) => (
              <li key={f.label}>
                <span className="text-foreground/80">{f.label}</span>
                {f.text}
              </li>
            ))}
          </ul>

          <p className="text-[10px] text-muted">{d.method}</p>
        </div>
      )}
    </div>
  )
}

// ── 距MA250偏离: 回测结论卡 ──
// 来源: scripts/market_metrics/backtest_engine.py ma250_dev 跑出,
// 完整结论见 docs/market-metrics-backtest-batch1.md
// 样本 2006-01 ~ 2026-11-20(分位可算 4,816 个交易日); 数值为定稿口径, 改口径需同步脚本与文档
const MA250_BANDS: { label: string; mean: number; win: number }[] = [
  { label: '0–20', mean: 9.9, win: 77 },
  { label: '20–40', mean: -0.4, win: 39 },
  { label: '40–60', mean: 8.0, win: 45 },
  { label: '60–80', mean: -2.5, win: 43 },
  { label: '80–100', mean: 0.7, win: 53 },
]

function Ma250DevBacktestNote() {
  const [open, setOpen] = useState(false)
  return (
    <div className="mx-2 mt-3 rounded-btn border border-border bg-surface/70 px-3 py-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[11px] font-medium text-foreground">
          <Info className="h-3.5 w-3.5 text-accent" />
          回测结论
          <span className="font-normal tabular-nums text-muted">2006-01 ~ 2026-11-20 · 上证 4,816 个交易日</span>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="shrink-0 text-[10px] text-accent hover:underline"
        >
          {open ? '收起' : '展开细节'}
        </button>
      </div>

      <p className="mt-1.5 text-[11px] leading-relaxed text-secondary">
        <span className="font-medium text-foreground">能双向标出顶部和底部的位置，但不能给出精确时点。</span>
        历史上牛顶当天几乎都在高分位、熊底几乎都在低分位，方向清晰；但独立顶底样本只有 10 组，
        统计显著性不足，适合当位置温度计，不适合当择时开关。
      </p>

      <div className="mt-2 grid grid-cols-3 gap-2">
        {[
          { k: '分位 ≤ 20', v: '一年后胜率 77%' },
          { k: '三大牛顶', v: '分位 96% / 100% / 81%' },
          { k: '三大熊底', v: '分位 1% / 0% / 8%' },
        ].map((it) => (
          <div key={it.k} className="rounded-btn border border-border bg-base/60 px-2 py-1.5">
            <div className="text-[10px] text-muted">{it.k}</div>
            <div className="mt-0.5 text-[11px] font-semibold tabular-nums text-foreground">{it.v}</div>
          </div>
        ))}
      </div>

      {open && (
        <div className="mt-2 space-y-2 border-t border-border pt-2 text-[11px] leading-relaxed text-secondary">
          <div>
            <div className="mb-1 text-[10px] text-muted">按 5 年滚动分位分档，未来 250 日表现</div>
            <div className="grid grid-cols-2 gap-1 sm:grid-cols-5">
              {MA250_BANDS.map((r) => (
                <div
                  key={r.label}
                  className="rounded-btn border border-border bg-base/60 px-1.5 py-1"
                >
                  <div className="text-[10px] tabular-nums text-muted">{r.label}</div>
                  <div className="mt-0.5 flex items-baseline justify-between gap-1 tabular-nums">
                    <span className="text-[10px] text-foreground/70">
                      均值 {r.mean > 0 ? '+' : ''}{r.mean.toFixed(1)}%
                    </span>
                    <span className="text-[11px] font-semibold text-foreground">胜率 {r.win}%</span>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <ul className="list-disc space-y-1 pl-4">
            <li>
              <span className="text-foreground/80">低位最扎实：</span>
              分位 ≤20 后一年平均 +9.9%、胜率 77%；2010 年起样本升到 86%。
            </li>
            <li>
              <span className="text-foreground/80">「刚跌破年线」最危险：</span>
              20–40 档一年平均 -0.4%、胜率仅 39%，比 40–60 档还差——跌不透的位置反弹概率最低。
            </li>
            <li>
              <span className="text-foreground/80">高位不等于见顶：</span>
              80–100 档一年胜率仍有 53%，但尾部风险集中：2007-08 后一年 -54.5%、2015-03 后 -17.2%。
            </li>
            <li>
              <span className="text-foreground/80">判得清但样本少：</span>
              ZigZag 30% 下只有 10 组顶底，ρ(未来一年) = -0.123，块 bootstrap 95% 区间
              [-0.408, +0.060]，方向稳、显著性不足。
            </li>
            <li>
              <span className="text-foreground/80">无长期漂移：</span>
              比率型指标，去趋势 z 口径（z ≤ -1 后一年 +11.5% / 78%）与分位口径一致。
            </li>
          </ul>

          <p className="text-[10px] text-muted">
            口径：分位取过去 1,250 个交易日的滚动百分位（最少 250 日窗口）；前瞻收益以上证收盘计，不含分红与成本。
            逐日观测在未来一年的窗口内高度重叠，胜率不等同独立样本概率；ZigZag 30% 的独立顶底仅 10 组，
            结论不能外推到更短周期。
          </p>
        </div>
      )}
    </div>
  )
}

function StatBox({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-btn border border-border bg-surface/70 px-2.5 py-2">
      <div className="text-[10px] text-muted">{label}</div>
      <div className="mt-0.5 truncate text-xs font-semibold tabular-nums text-foreground">{value}</div>
    </div>
  )
}

function SeriesChart({
  rows,
  mainName,
  p10,
  p90,
  color,
  overlay,
  overlays,
  compare,
  unit,
  onRangeSum,
  defaultRecentDays = 1250,
}: {
  rows: { date: string; value: number }[]
  // 主序列在图例中的名称：默认用指标名，避免统一显示「指标值」
  mainName?: string
  p10: number | null
  p90: number | null
  color: string
  overlay?: { name: string; rows: { date: string; value: number }[] } | null
  overlays?: { name: string; rows: { date: string; value: number }[] }[] | null
  // 同量纲同轴对照序列（共用左轴），如 MA60 偏离 vs MA250 偏离
  compare?: { name: string; unit?: string; rows: { date: string; value: number }[] } | null
  unit?: string
  // 启用后，时间轴区间变化时回传区间合计(供净申购这类可累加指标使用)
  onRangeSum?: (info: { start: string; end: string; sum: number; days: number } | null) => void
  // 默认可见窗口(交易日数): 5 年=1250; 3 个月≈63
  defaultRecentDays?: number
}) {
  const ref = useRef<HTMLDivElement>(null)
  const instRef = useRef<echarts.EChartsType | null>(null)

  const option = useMemo<echarts.EChartsOption | null>(() => {
    if (!rows.length) return null
    const xs = rows.map((r) => r.date)
    const ys = rows.map((r) => r.value)
    const zoomStart = Math.max(0, xs.length - defaultRecentDays)
    const mainLabel = mainName?.trim() || '指标值'
    const ovList = (overlays && overlays.length ? overlays : overlay ? [overlay] : []).filter(
      (o) => o.rows.length > 0,
    )
    const hasOverlay = ovList.length > 0
    const ovAxisColor = ovList.length === 1 ? OVERLAY_COLORS[0] : '#94a3b8'
    // 同轴对照线：与主值共用左轴(单位相同)，不占用右轴
    const cmpSeries =
      compare && compare.rows.length > 0
        ? (() => {
            const m = new Map(compare.rows.map((r) => [r.date, r.value]))
            return {
              name: compare.name,
              type: 'line' as const,
              yAxisIndex: 0,
              data: xs.map((d) => (m.has(d) ? m.get(d)! : null)),
              showSymbol: false,
              connectNulls: false,
              lineStyle: { width: 1, color: COMPARE_COLOR, opacity: 0.9 },
              itemStyle: { color: COMPARE_COLOR },
              z: 2,
              silent: true,
            }
          })()
        : null
    // 参照序列按主序列的日期轴对齐，缺日期留 null（不连接），避免错位
    const ovSeries = ovList.map((o, i) => {
      const m = new Map(o.rows.map((r) => [r.date, r.value]))
      return {
        name: o.name,
        type: 'line' as const,
        yAxisIndex: 1,
        data: xs.map((d) => (m.has(d) ? m.get(d)! : null)),
        showSymbol: false,
        connectNulls: false,
        lineStyle: { width: 1, color: OVERLAY_COLORS[i % OVERLAY_COLORS.length], opacity: 0.9 },
        // 图例色块跟随线色，避免落到默认调色板
        itemStyle: { color: OVERLAY_COLORS[i % OVERLAY_COLORS.length] },
        z: 1,
        silent: true,
      }
    })
    return {
      animation: false,
      // 所有指标统一显示图例（第一条固定为指标名），单线图也有标题，避免读图时不知在看什么
      grid: { left: 52, right: hasOverlay ? 54 : 16, top: 26, bottom: 44 },
      legend: {
        data: [
          mainLabel,
          ...(cmpSeries ? [cmpSeries.name] : []),
          ...ovList.map((o) => o.name),
        ],
        top: 2,
        itemWidth: 12,
        itemHeight: 8,
        // 图例只作标识，不允许点击隐藏曲线
        selectedMode: false,
        textStyle: { fontSize: 10, color: '#94a3b8' },
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'line' },
        textStyle: { fontSize: 11 },
        formatter: (params: any) => {
          const arr = (Array.isArray(params) ? params : [params]) as {
            marker?: string
            seriesName?: string
            value?: number | null
            axisValue?: string
            seriesIndex?: number
          }[]
          const head = arr[0]?.axisValue ?? ''
          const lines = arr.map((p) => {
            const v = p.value === null || p.value === undefined ? '—' : String(p.value)
            const suffix =
              p.seriesIndex === 0
                ? (unit ?? '')
                : compare && p.seriesName === compare.name
                  ? (compare.unit ?? '')
                  : ''
            return `${p.marker ?? ''} ${p.seriesName ?? ''}: ${v}${suffix}`
          })
          return [head, ...lines].join('<br/>')
        },
      },
      xAxis: {
        type: 'category',
        data: xs,
        boundaryGap: false,
        axisLabel: { fontSize: 10, hideOverlap: true, color: '#94a3b8' },
        axisLine: { lineStyle: { color: '#cbd5e1' } },
      },
      yAxis: hasOverlay
        ? [
            {
              type: 'value',
              scale: true,
              axisLabel: { fontSize: 10, color: '#94a3b8' },
              splitLine: { lineStyle: { color: '#e2e8f0', type: 'dashed' } },
            },
            {
              type: 'value',
              scale: true,
              position: 'right',
              axisLabel: { fontSize: 10, color: ovAxisColor },
              splitLine: { show: false },
              axisLine: { show: true, lineStyle: { color: ovAxisColor } },
            },
          ]
        : {
            type: 'value',
            scale: true,
            axisLabel: { fontSize: 10, color: '#94a3b8' },
            splitLine: { lineStyle: { color: '#e2e8f0', type: 'dashed' } },
          },
      dataZoom: [
        { type: 'inside', startValue: zoomStart },
        { type: 'slider', height: 16, bottom: 10, startValue: zoomStart, labelFormatter: () => '' },
      ],
      series: [
        {
          name: mainLabel,
          type: 'line',
          data: ys,
          showSymbol: false,
          lineStyle: { width: 1.4, color },
          areaStyle: { color, opacity: 0.07 },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { type: 'dashed', width: 1, color: '#94a3b8' },
            label: { fontSize: 9, color: '#64748b', position: 'insideEndTop' },
            data: [
              ...(p90 !== null ? [{ yAxis: p90, name: 'P90' }] : []),
              ...(p10 !== null ? [{ yAxis: p10, name: 'P10' }] : []),
              { yAxis: 0, lineStyle: { color: '#cbd5e1', type: 'dotted' }, label: { show: false } },
            ],
          },
        },
        ...(cmpSeries ? [cmpSeries] : []),
        ...(hasOverlay ? ovSeries : []),
      ],
    }
  }, [rows, mainName, p10, p90, color, overlay, overlays, compare, unit, defaultRecentDays])

  useEffect(() => {
    const onResize = () => instRef.current?.resize()
    window.addEventListener('resize', onResize)
    return () => {
      window.removeEventListener('resize', onResize)
      instRef.current?.dispose()
      instRef.current = null
    }
  }, [])

  useEffect(() => {
    if (!ref.current) return
    if (!instRef.current) {
      instRef.current = echarts.init(ref.current, undefined, { renderer: 'canvas' })
    }
    if (option) {
      instRef.current.setOption(option, { notMerge: true })
      instRef.current.resize()
    }
  }, [option])

  // 时间轴(dataZoom)联动: 计算当前可见区间的合计, 回传给抽屉展示
  useEffect(() => {
    const inst = instRef.current
    if (!inst || !onRangeSum || rows.length === 0) return
    const xs = rows.map((r) => r.date)
    const ys = rows.map((r) => r.value)
    const compute = () => {
      const opt = inst.getOption() as any
      const dz = Array.isArray(opt?.dataZoom) ? opt.dataZoom[0] : null
      if (!dz) return
      const last = rows.length - 1
      let s: number
      let e: number
      if (typeof dz.startValue === 'number' && typeof dz.endValue === 'number') {
        s = dz.startValue
        e = dz.endValue
      } else {
        // 只给出了百分比区间时按比例折算
        const sp = typeof dz.start === 'number' ? dz.start : 0
        const ep = typeof dz.end === 'number' ? dz.end : 100
        s = Math.round((sp / 100) * last)
        e = Math.round((ep / 100) * last)
      }
      s = Math.max(0, Math.min(s, last))
      e = Math.max(s, Math.min(e, last))
      let sum = 0
      let days = 0
      for (let i = s; i <= e; i++) {
        const v = ys[i]
        if (typeof v === 'number' && Number.isFinite(v)) {
          sum += v
          days += 1
        }
      }
      onRangeSum({ start: xs[s] ?? '', end: xs[e] ?? '', sum, days })
    }
    inst.on('dataZoom', compute)
    compute()
    return () => {
      inst.off('dataZoom', compute)
    }
  }, [rows, onRangeSum])

  return <div ref={ref} className="h-72 w-full" />
}
