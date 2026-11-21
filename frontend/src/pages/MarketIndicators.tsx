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
      grid: { left: 52, right: hasOverlay ? 54 : 16, top: hasOverlay ? 26 : 12, bottom: 44 },
      legend: hasOverlay || cmpSeries
        ? {
            data: [
              mainLabel,
              ...(cmpSeries ? [cmpSeries.name] : []),
              ...ovList.map((o) => o.name),
            ],
            top: 2,
            itemWidth: 12,
            itemHeight: 8,
            textStyle: { fontSize: 10, color: '#94a3b8' },
          }
        : undefined,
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
