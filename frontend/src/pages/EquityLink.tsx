/**
 * 股权关联（P3）— 基于实控人 / 十大股东的跨公司关系网。
 *
 * 数据只消费后端 `/api/equity/*`（读 data/equity/graph.sqlite），前端不重算关系与权重：
 *   controller      同一实控人（产业/个人，权重按集团规模 1.0 / 0.75 / 0.4）
 *   controller_gov  同一国资实控人（同分档 ×0.5，超 60 只只保留同行业弱边）
 *   group           同集团（实控人口径不一致时，用第一大产业股东补齐集团归属）
 *   holder          共同产业股东（0.6/√(成员数-1)，通道/QFII/产品/国资不参与）
 * 权限口径与财务分析一致（Cap.FINANCIAL）：关系由 F10 股东数据派生。
 */
import { useEffect, useMemo, useState } from 'react'
import { useSearchParams, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  Building2,
  ChevronRight,
  Filter,
  Flame,
  Info,
  Loader2,
  Lock,
  Network,
  RefreshCw,
  Route,
  Users,
  X,
} from 'lucide-react'
import { RunBar } from '@/components/RunBar'
import { PageHeader } from '@/components/PageHeader'
import { EmptyState } from '@/components/EmptyState'
import { LastStockChip } from '@/components/LastStockChip'
import { StockFinancialSearch } from '@/components/financials/StockFinancialSearch'
import { useCapabilities, useCapabilityMatrix, useIsAdmin } from '@/lib/useSharedQueries'
import { useLastStock } from '@/lib/useLastStock'
import { routeCapUsable } from '@/lib/capability-labels'
import { useFinancialStatus } from '@/lib/useFinancials'
import { api, type EquityHolder, type EquityLayer, type EquityPeer, type LimitLadderStock } from '@/lib/api'
import { fmtBigNum, fmtPct as fmtQuotePct, priceColorClass } from '@/lib/format'
import { QK } from '@/lib/queryKeys'
import { setPageContext } from '@/custom/assistant/store'

const cardCls =
  'rounded-card border border-border bg-surface/80 shadow-[0_1px_2px_hsl(var(--border)/0.4)] backdrop-blur-sm'

const LAYER_STYLE: Record<string, string> = {
  controller: 'border-accent/35 bg-accent/10 text-accent',
  controller_gov: 'border-warning/35 bg-warning/10 text-warning',
  controller_stake: 'border-accent/20 bg-accent/5 text-accent/80',
  group: 'border-accent/25 bg-accent/5 text-accent/90',
  soe_group: 'border-warning/25 bg-warning/5 text-warning/90',
  shareholder_listed: 'border-success/30 bg-success/10 text-success',
  holder: 'border-border bg-elevated/60 text-secondary',
  holder_fin: 'border-border/70 bg-elevated/30 text-muted',
}

// 与后端 _LAYER_LABEL 的建图层一一对应；顺序即强弱：实控人 → 集团 → 持股 → 持仓
const LAYER_CHIPS: { key: EquityLayer; label: string }[] = [
  { key: 'controller', label: '同实控人' },
  { key: 'controller_gov', label: '同国资' },
  { key: 'controller_stake', label: '实控人参股' },
  { key: 'group', label: '同集团' },
  { key: 'soe_group', label: '同国企' },
  { key: 'shareholder_listed', label: '上市持股' },
  { key: 'holder', label: '共同股东' },
  { key: 'holder_fin', label: '资管持仓' },
]

const NODE_STYLE: Record<string, string> = {
  industrial: 'text-foreground',
  gov: 'text-warning',
  person: 'text-accent',
  qfii: 'text-secondary',
  product: 'text-muted',
  channel: 'text-muted',
}

function fmtPct(v: number | null | undefined) {
  if (v == null || Number.isNaN(v)) return '—'
  return `${v.toFixed(2)}%`
}

function fmtDay(v: string | null | undefined) {
  return v ? v.slice(0, 10) : '—'
}

/** 空态下方的热门入口：今日首板，按封单额/成交额排序，点击直接带入股权关联查询。 */
function FirstBoardCard({ stock, onPick }: { stock: LimitLadderStock; onPick: () => void }) {
  const name = stock.name ?? stock.symbol
  const seal = stock.seal_money_yi
  const amount = stock.amount_yi
  return (
    <button
      type="button"
      onClick={onPick}
      className="group flex min-w-0 flex-col rounded-lg border border-border/70 bg-elevated/25 p-2.5 text-left transition-colors hover:border-warning/45 hover:bg-warning/[0.06]"
      title={`${name} ${stock.symbol}${stock.limit_reason ? ` · ${stock.limit_reason}` : ''}`}
    >
      <div className="flex min-w-0 items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate text-[12px] font-semibold text-foreground group-hover:text-warning">
            {name}
          </div>
          <div className="mt-0.5 font-mono text-[10px] text-muted">{stock.symbol}</div>
        </div>
        <span className="shrink-0 rounded border border-warning/30 bg-warning/10 px-1 py-0.5 text-[9px] leading-none text-warning">
          首板
        </span>
      </div>
      <div className="mt-2 flex items-baseline justify-between gap-2">
        <span className={`font-mono text-[13px] font-semibold tabular-nums ${priceColorClass(stock.change_pct)}`}>
          {fmtQuotePct(stock.change_pct)}
        </span>
        <span className="truncate text-[10px] text-muted">
          {seal != null
            ? `封单 ${seal.toFixed(2)}亿`
            : amount != null
              ? `成交 ${amount.toFixed(2)}亿`
              : '封单 —'}
        </span>
      </div>
      {stock.limit_reason && (
        <div className="mt-1 truncate text-[10px] leading-relaxed text-muted">{stock.limit_reason}</div>
      )}
    </button>
  )
}

const chipCls = (on: boolean) =>
  `inline-flex h-6 items-center gap-1 rounded-full border px-2 text-[10px] leading-none transition-colors ${
    on
      ? 'border-accent/45 bg-accent/10 text-accent'
      : 'border-border bg-elevated/30 text-muted hover:border-accent/30 hover:text-secondary'
  }`

function LayerBadge({ layer, label }: { layer: string; label: string }) {
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] leading-none whitespace-nowrap ${
        LAYER_STYLE[layer] ?? LAYER_STYLE.holder
      }`}
    >
      {label}
    </span>
  )
}

function WeightCell({ weight }: { weight: number }) {
  const pct = Math.max(2, Math.min(100, Math.round(weight * 100)))
  return (
    <div className="flex items-center justify-end gap-1.5">
      <div className="h-1 w-12 overflow-hidden rounded-full bg-elevated">
        <div
          className={`h-full ${weight >= 0.6 ? 'bg-accent' : 'bg-muted'}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="w-8 text-right font-mono text-[11px] tabular-nums text-secondary">
        {weight.toFixed(2)}
      </span>
    </div>
  )
}

function PeerTable({
  peers,
  recentPeriods = [],
  onPick,
  onPath,
  emptyText,
  dimFin = false,
}: {
  peers: EquityPeer[]
  /** 近 8 期标签，用于共同股东行的小时间轴（与抽屉同口径） */
  recentPeriods?: string[]
  onPick: (symbol: string, name: string) => void
  /** 共同股东层：展开「本股 ← 股东 → 名下其他股票」的路径 */
  onPath?: (p: EquityPeer) => void
  emptyText?: string
  /** 强关联视图里资管/创投线索灰显，提示是低置信补位 */
  dimFin?: boolean
}) {
  if (!peers.length) {
    return (
      <p className="py-6 text-center text-[11px] text-muted">
        {emptyText ?? '该股暂无关联股票（无实控人，也无共同产业股东）'}
      </p>
    )
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[620px] text-xs">
        <thead>
          <tr className="border-b border-border text-muted">
            <th className="px-1.5 py-1.5 text-left text-[11px] font-medium whitespace-nowrap">代码</th>
            <th className="px-1.5 py-1.5 text-left text-[11px] font-medium whitespace-nowrap">名称</th>
            <th className="px-1.5 py-1.5 text-left text-[11px] font-medium whitespace-nowrap">行业</th>
            <th className="px-1.5 py-1.5 text-left text-[11px] font-medium whitespace-nowrap">关系</th>
            <th className="px-1.5 py-1.5 text-right text-[11px] font-medium whitespace-nowrap">关联度</th>
            <th className="px-1.5 py-1.5 text-left text-[11px] font-medium whitespace-nowrap">证据</th>
          </tr>
        </thead>
        <tbody>
          {peers.map(p => (
            <tr
              key={`${p.peer}-${p.layer}`}
              onClick={() => onPick(p.peer, p.name ?? p.peer)}
              className={`cursor-pointer border-b border-border/40 transition-colors hover:bg-elevated/50 ${
                dimFin && p.layer === 'holder_fin' ? 'opacity-55' : ''
              }`}
            >
              <td className="px-1.5 py-1.5 font-mono text-[11px] text-muted">{p.peer}</td>
              <td className="whitespace-nowrap px-1.5 py-1.5 text-[11px] text-foreground">
                <span className="inline-flex items-center gap-0.5">
                  {p.name ?? '—'}
                  <ChevronRight className="h-3 w-3 text-muted" />
                </span>
              </td>
              <td className="whitespace-nowrap px-1.5 py-1.5 text-[11px] text-secondary">
                {p.industry ?? '—'}
              </td>
              <td className="px-1.5 py-1.5">
                <span className="flex flex-wrap items-center gap-1">
                  <LayerBadge layer={p.layer} label={p.layer_label} />
                  {p.layer === 'holder' && !!p.hold_periods && (
                    <span
                      className="inline-flex items-center rounded border border-border px-1 py-0.5 text-[9px] leading-none text-muted"
                      title={
                        p.run_periods && p.run_periods < p.hold_periods
                          ? `两侧同时出现在前十大股东的报告期数（全历史 ${p.hold_periods} 期），中间有断档，最长连续 ${p.run_periods} 期`
                          : '两侧同时出现在前十大股东的报告期数（全历史，连续）'
                      }
                    >
                      同持 {p.hold_periods} 期
                      {!!p.run_periods && p.run_periods < p.hold_periods && (
                        <span className="ml-1 text-accent/80">连续 {p.run_periods}</span>
                      )}
                    </span>
                  )}
                  {p.layer === 'holder' && p.sync_flag === 1 && (
                    <span
                      className="inline-flex items-center rounded border border-accent/40 bg-accent/10 px-1 py-0.5 text-[9px] leading-none text-accent"
                      title={`两侧首次进入前十大相差不超过 1 个报告期${p.since_period ? `（${p.since_period.slice(0, 7)} 起）` : ''}`}
                    >
                      同步建仓{p.since_period ? `·${p.since_period.slice(0, 4)}` : ''}
                    </span>
                  )}
                  {p.layer === 'holder' && onPath && (
                    <button
                      onClick={e => {
                        e.stopPropagation()
                        onPath(p)
                      }}
                      title="展开这条共同股东关系：本股 ← 股东 → 名下其他股票"
                      className="inline-flex items-center gap-0.5 rounded border border-accent/30 px-1 py-0.5 text-[9px] leading-none text-accent/90 hover:bg-accent/10"
                    >
                      <Route className="h-2.5 w-2.5" />
                      路径
                    </button>
                  )}
                </span>
              </td>
              <td className="px-1.5 py-1.5 text-right">
                <WeightCell weight={p.weight} />
              </td>
              <td className="max-w-[240px] px-1.5 py-1.5 text-[11px] text-muted">
                <div className="truncate" title={p.evidence}>
                  {p.evidence}
                </div>
                {!!p.co_timeline?.length && (
                  <div className="mt-0.5">
                    <MiniTimeline
                      labels={recentPeriods}
                      present={p.timeline}
                      coPresent={p.co_timeline}
                      title={`${recentPeriods.join(' / ')}（实心＝与本股同持 ${p.co_timeline.length} 期，空心＝仅该股东在册）`}
                    />
                  </div>
                )}
                {!!p.co_runs?.length && !!p.own_runs?.length && (
                  <RunBar
                    runs={p.co_runs}
                    overlayRuns={p.own_runs}
                    span={p.own_span ?? p.co_span}
                    width={120}
                    label="同持"
                    overlayLabel="仅在册"
                    className="mt-1"
                  />
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function ChgBadge({
  status,
  prev,
  cur,
}: {
  status?: string | null
  prev?: number | null
  cur?: number | null
}) {
  if (!status) return <span className="text-[10px] text-muted">—</span>
  const style =
    status === '新进'
      ? 'border-accent/40 text-accent'
      : status === '增持'
        ? 'border-up/40 text-up'
        : status === '减持'
          ? 'border-down/40 text-down'
          : 'border-border text-muted'
  const title =
    prev == null
      ? '上期未进入前十大'
      : `上期 ${prev.toFixed(2)}% → 本期 ${(cur ?? 0).toFixed(2)}%`
  return (
    <span
      title={title}
      className={`inline-block rounded-sm border px-1 text-[10px] leading-4 whitespace-nowrap ${style}`}
    >
      {status}
    </span>
  )
}

function HolderBlock({
  title,
  rows,
  onPickHolder,
}: {
  title: string
  rows: EquityHolder[]
  onPickHolder: (h: EquityHolder) => void
}) {
  return (
    <div>
      <div className="mb-1 flex items-center gap-1.5 text-[11px] text-muted">
        <Users className="h-3 w-3" />
        {title}
        <span className="text-muted/70">· {rows.length} 位</span>
      </div>
      <table className="w-full text-xs">
        <thead>
          <tr className="border-b border-border text-muted">
            <th className="px-1 py-1.5 text-right text-[11px] font-medium">#</th>
            <th className="px-1 py-1.5 text-left text-[11px] font-medium">股东名称</th>
            <th className="px-1 py-1.5 text-right text-[11px] font-medium whitespace-nowrap">占比</th>
            <th className="px-1 py-1.5 text-right text-[11px] font-medium whitespace-nowrap">持股数</th>
            <th className="px-1 py-1.5 text-right text-[11px] font-medium whitespace-nowrap">较上期</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((h, i) => (
            <tr key={`${h.board}-${h.rank}-${i}`} className="border-b border-border/40">
              <td className="px-1 py-1.5 text-right font-mono text-[11px] text-muted">{h.rank}</td>
              <td className="px-1 py-1.5 text-[11px]">
                <button
                  onClick={() => onPickHolder(h)}
                  title={`${h.holder_name} · 查看该股东名下个股`}
                  className="block max-w-[220px] truncate text-left text-foreground underline-offset-2 hover:text-accent hover:underline"
                >
                  {h.holder_name}
                </button>
                <span className={`text-[10px] ${NODE_STYLE[h.node_type] ?? 'text-muted'}`}>
                  {h.subtype_label || h.node_type_label}
                </span>
                {(h.ownership === 'central' || h.ownership === 'local') &&
                  h.ownership_label !== h.subtype_label && (
                    <span className="ml-1 rounded-sm border border-accent/30 px-1 text-[9px] text-accent">
                      {h.ownership_label}
                    </span>
                  )}
              </td>
              <td className="px-1 py-1.5 text-right font-mono text-[11px] tabular-nums">
                {fmtPct(h.ratio)}
              </td>
              <td className="px-1 py-1.5 text-right font-mono text-[11px] tabular-nums text-secondary">
                {h.shares == null ? '—' : fmtBigNum(h.shares)}
              </td>
              <td className="px-1 py-1.5 text-right">
                <ChgBadge status={h.chg_status} prev={h.prev_ratio} cur={h.ratio} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** 近 8 期迷你时间轴：和股东页同一套画法，亮格 = 该期在册 */
function MiniTimeline({
  labels,
  present,
  coPresent,
  title,
}: {
  labels: string[]
  present?: string[]
  /** 与本股同持的格子：实心；只在册不同持的格子画淡色 */
  coPresent?: string[]
  title?: string
}) {
  if (!labels.length) return <span className="text-[10px] text-muted">—</span>
  return (
    <span className="inline-flex items-center gap-[2px]" title={title}>
      {labels.map(q => {
        const on = present?.includes(q)
        const co = coPresent ? coPresent.includes(q) : on
        return (
          <span
            key={q}
            className={`h-2.5 w-[5px] rounded-[1px] ${
              co
                ? 'bg-accent/80'
                : on
                  ? 'bg-accent/20 ring-1 ring-inset ring-accent/45'
                  : 'bg-elevated'
            }`}
          />
        )
      })}
    </span>
  )
}

function HolderPathDrawer({
  target,
  onClose,
  onPick,
  onOpenHolder,
}: {
  target: { symbol: string; name: string; holder: string; key?: string | null }
  onClose: () => void
  onPick: (symbol: string, name: string) => void
  onOpenHolder: (holder: string) => void
}) {
  const q = useQuery({
    queryKey: ['equity', 'path', target.symbol, target.key ?? target.holder],
    queryFn: () =>
      api.equityHolderPath({
        symbol: target.symbol,
        key: target.key ?? undefined,
        name: target.holder,
        limit: 80,
      }),
    staleTime: 5 * 60_000,
    retry: false,
  })
  const d = q.data
  const sub = d?.subject

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return (
    <>
      <div className="fixed inset-0 z-40 bg-black/40 backdrop-blur-[1px]" onClick={onClose} />
      <aside className="fixed inset-y-0 right-0 z-50 flex w-full max-w-[460px] flex-col border-l border-border bg-surface shadow-2xl">
        <div className="flex items-start gap-2 border-b border-border px-3 py-2.5">
          <Route className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
          <div className="min-w-0 flex-1">
            <div className="text-[12px] font-medium text-foreground">关系路径</div>
            <div
              className="truncate text-[11px] text-secondary"
              title={target.holder || d?.holder.display_name}
            >
              {target.holder || d?.holder.display_name}
            </div>
            {d?.holder && (
              <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-muted">
                <span>{d.holder.subtype_label || d.holder.node_type_label}</span>
                {d.holder.ownership_label &&
                  d.holder.ownership_label !== d.holder.subtype_label && (
                    <span>· {d.holder.ownership_label}</span>
                  )}
                <span>· 报告期 {fmtDay(d.period_end)}</span>
              </div>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded p-1 text-muted hover:bg-elevated hover:text-secondary"
            title="关闭（Esc）"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        {q.isLoading && (
          <div className="flex flex-1 items-center justify-center gap-1.5 text-[11px] text-muted">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            读取该股东名下持仓…
          </div>
        )}
        {q.isError && (
          <div className="flex flex-1 items-center justify-center px-4 text-center text-[11px] text-muted">
            路径读取失败：{(q.error as Error)?.message || '请稍后重试'}
          </div>
        )}

        {d && (
          <>
            <div className="border-b border-border/60 px-3 py-2">
              <div className="rounded border border-border/60 bg-elevated/30 p-2 text-[11px] leading-relaxed">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-mono text-[10px] text-muted">{sub?.symbol}</span>
                  <span className="text-foreground">{sub?.name ?? target.name}</span>
                  {sub?.rank != null && <span className="text-muted">第 {sub.rank} 大股东</span>}
                  {sub?.ratio != null && (
                    <span className="font-mono text-secondary">{fmtPct(sub.ratio)}</span>
                  )}
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
                  <span>
                    该股东持有 {sub?.periods ?? 0} 期
                    {sub?.first_period ? `（${sub.first_period.slice(0, 7)} 起）` : ''}
                  </span>
                  {sub?.still_held === false && (
                    <span className="rounded border border-border px-1 text-muted">已退出</span>
                  )}
                </div>
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[10px] text-muted">
                <span className="rounded border border-border px-1.5 py-0.5">
                  名下共 <span className="font-mono text-secondary">{d.summary.total}</span> 只
                </span>
                <span className="rounded border border-border px-1.5 py-0.5">
                  本期仍在 <span className="font-mono text-secondary">{d.summary.still_held}</span> 只
                </span>
                <span className="rounded border border-accent/40 bg-accent/10 px-1.5 py-0.5 text-accent">
                  同期进入 <span className="font-mono">{d.summary.sync}</span> 只
                </span>
                {d.summary.exited > 0 && (
                  <span className="rounded border border-border px-1.5 py-0.5">
                    已退出 <span className="font-mono text-secondary">{d.summary.exited}</span> 只
                  </span>
                )}
              </div>
              <button
                onClick={() => onOpenHolder(d.holder.display_name || target.holder)}
                className="mt-2 inline-flex items-center gap-1 text-[10px] text-accent underline-offset-2 hover:underline"
              >
                打开股东板块（名下全部持仓与时间轴）
                <ChevronRight className="h-3 w-3" />
              </button>
              {d.legs.some(l => !l.is_subject && l.co_timeline) && (
                <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[9px] text-muted">
                  <span className="text-muted/70">近 8 期 / 全历史条</span>
                  <span className="inline-flex items-center gap-1">
                    <span className="inline-flex items-center gap-[2px]">
                      <span className="h-2.5 w-[5px] rounded-[1px] bg-accent/80" />
                      <span className="h-1 w-3 rounded-[1px] bg-accent/80" />
                    </span>
                    与本股同持
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <span className="inline-flex items-center gap-[2px]">
                      <span className="h-2.5 w-[5px] rounded-[1px] bg-accent/20 ring-1 ring-inset ring-accent/45" />
                      <span className="h-1 w-3 rounded-[1px] bg-accent/35 ring-1 ring-inset ring-accent/50" />
                    </span>
                    仅该股东在册
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <span className="inline-flex items-center gap-[2px]">
                      <span className="h-2.5 w-[5px] rounded-[1px] bg-elevated" />
                      <span className="h-1 w-3 rounded-[1px] bg-elevated" />
                    </span>
                    都不在册
                  </span>
                </div>
              )}
            </div>

            <div className="min-h-0 flex-1 overflow-y-auto">
              <table className="w-full text-xs">
                <thead className="sticky top-0 bg-surface">
                  <tr className="border-b border-border text-muted">
                    <th className="px-1.5 py-1.5 text-left text-[10px] font-medium">标的</th>
                    <th className="px-1.5 py-1.5 text-right text-[10px] font-medium">占比</th>
                    <th className="px-1.5 py-1.5 text-right text-[10px] font-medium">持期</th>
                    <th
                      className="px-1.5 py-1.5 text-left text-[10px] font-medium whitespace-nowrap"
                      title="最近 8 个报告期：实心 = 与本股同持，淡色描边 = 仅该股东在册，空心 = 不在册"
                    >
                      近 8 期
                    </th>
                    <th className="px-1.5 py-1.5 text-left text-[10px] font-medium">节奏</th>
                  </tr>
                </thead>
                <tbody>
                  {d.legs.map(l => (
                    <tr
                      key={l.symbol}
                      onClick={() => {
                        if (l.is_subject) return
                        onPick(l.symbol, l.name ?? l.symbol)
                        onClose()
                      }}
                      className={`border-b border-border/40 ${
                        l.is_subject
                          ? 'bg-accent/[0.06]'
                          : 'cursor-pointer transition-colors hover:bg-elevated/50'
                      }`}
                    >
                      <td className="px-1.5 py-1.5">
                        <div className="flex items-center gap-1">
                          <span className="font-mono text-[10px] text-muted">{l.symbol}</span>
                          {l.is_subject && (
                            <span className="rounded bg-accent/15 px-1 text-[9px] text-accent">
                              本股
                            </span>
                          )}
                          {!l.still_held && (
                            <span className="rounded border border-border px-1 text-[9px] text-muted">
                              已退出
                            </span>
                          )}
                        </div>
                        <div className="truncate text-[11px] text-foreground" title={l.name ?? ''}>
                          {l.name ?? '—'}
                          {l.industry && (
                            <span className="ml-1 text-[10px] text-muted">{l.industry}</span>
                          )}
                        </div>
                      </td>
                      <td className="px-1.5 py-1.5 text-right font-mono text-[10px] tabular-nums text-secondary">
                        {l.ratio == null ? '—' : fmtPct(l.ratio)}
                      </td>
                      <td className="px-1.5 py-1.5 text-right font-mono text-[10px] tabular-nums text-secondary">
                        <div title={`该股东共持有 ${l.periods ?? 0} 期`}>{l.periods || '—'}</div>
                        {!l.is_subject && !!l.co_periods && (
                          <div
                            className="text-[9px] font-normal text-muted"
                            title={
                              l.co_run != null && l.co_run < l.co_periods
                                ? `与本股同时上榜 ${l.co_periods} 期，中间有断档，最长连续 ${l.co_run} 期`
                                : `与本股同时上榜 ${l.co_periods} 期`
                            }
                          >
                            同持 {l.co_periods}
                            {l.co_run != null && l.co_run < l.co_periods && (
                              <span className="ml-1 text-accent/80">连续 {l.co_run}</span>
                            )}
                          </div>
                        )}
                        {!l.is_subject &&
                          (() => {
                            // 与区间条同一口径：own 总数减同持总数，就是条上浅色那几格
                            const ownOnly =
                              (l.own_runs ?? []).reduce((n, r) => n + r.len, 0) -
                              (l.co_periods ?? 0)
                            if (ownOnly <= 0) return null
                            return (
                              <div
                                className="text-[9px] font-normal text-accent/70"
                                title={`另有 ${ownOnly} 期仅该股东在册（条上的浅色段），本股当期未同榜`}
                              >
                                浅色 {ownOnly}
                              </div>
                            )
                          })()}
                      </td>
                      <td className="px-1.5 py-1.5">
                        <MiniTimeline
                          labels={d.recent_periods ?? []}
                          present={l.timeline}
                          coPresent={l.co_timeline}
                          title={`${(d.recent_periods ?? []).join(' / ')}${
                            l.is_subject
                              ? ''
                              : `（实心＝与本股同持 ${l.co_timeline?.length ?? 0} 期，淡色＝仅该股东在册）`
                          }`}
                        />
                      </td>
                      <td className="px-1.5 py-1.5">
                        <div className="flex flex-wrap gap-1">
                          {!l.is_subject && l.still_held && l.sync && (
                            <span
                              className="rounded border border-accent/40 bg-accent/10 px-1 text-[9px] leading-4 text-accent"
                              title={
                                l.first_delta === 0
                                  ? '与起点股票同一报告期进入前十大'
                                  : '与起点股票相差 1 个报告期进入前十大'
                              }
                            >
                              {l.first_delta === 0 ? '同期进入' : '相邻期进入'}
                              {l.first_period ? `·${l.first_period.slice(0, 4)}` : ''}
                            </span>
                          )}
                          {l.exit_sync && !l.still_held && (
                            <span
                              className="rounded border border-border px-1 text-[9px] leading-4 text-muted"
                              title="与起点股票同一报告期退出前十大"
                            >
                              同期退出
                            </span>
                          )}
                          {l.first_period && !(!l.is_subject && l.still_held && l.sync) && (
                            <span className="text-[9px] text-muted">
                              {l.first_period.slice(0, 7)} 起
                              {/* 已退出的腿把终点也写出来，避免把「起持时间」误读成「退出时间」 */}
                              {!l.still_held && l.last_period && ` → ${l.last_period.slice(0, 7)}`}
                            </span>
                          )}
                        </div>
                        {!!l.co_runs?.length && !!l.own_runs?.length && (
                          <RunBar
                            runs={l.co_runs}
                            overlayRuns={l.own_runs}
                            span={l.own_span ?? l.co_span}
                            label="同持"
                            overlayLabel="仅在册"
                            className="mt-1"
                          />
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="flex items-start gap-1.5 border-t border-border px-3 py-2 text-[10px] leading-relaxed text-muted">
              <Info className="mt-0.5 h-3 w-3 shrink-0 text-accent" />
              <span>
                路径只说明「同一个股东在同一口径下同时进出」，是关系线索，不代表涨跌相关；
                点击标的可继续沿关系跳转。
              </span>
            </div>
          </>
        )}
      </aside>
    </>
  )
}

export function EquityLink() {
  const isAdmin = useIsAdmin()
  const { data: caps } = useCapabilities()
  // 能力矩阵接口仅管理员可读, 普通用户不发起请求(否则 403 会弹全局错误提示)
  const { data: matrix } = useCapabilityMatrix(isAdmin === true)
  // 与财务分析页同一口径: 矩阵路由偏好 > 套餐能力 > 后端表可用状态
  const { data: finStatus, isLoading: finLoading } = useFinancialStatus()
  const hasFinancial = routeCapUsable(matrix, 'financial')
    ?? (caps?.capabilities?.['financial'] != null || finStatus?.available === true)

  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const deepSymbol = useMemo(() => (searchParams.get('symbol') ?? '').trim(), [searchParams])
  const [tab, setTab] = useState<'stock' | 'groups'>('stock')
  const [selected, setSelected] = useState<{ symbol: string; name: string } | null>(null)
  const [layer, setLayer] = useState<EquityLayer | 'all'>('all')
  const [strongOnly, setStrongOnly] = useState(false)
  // 强关联视图里默认保留资管/创投线索（权重≤0.35，灰显置底），符合「宁可留干扰项」
  const [includeFin, setIncludeFin] = useState(true)
  // 只看同步建仓：两侧首次进入前十大相差 ≤1 期（客户端筛选，不影响服务端计数口径）
  const [syncOnly, setSyncOnly] = useState(false)
  // 共同股东「路径」抽屉：本股 ← 股东 → 名下其他股票
  const [pathFor, setPathFor] = useState<{
    symbol: string
    name: string
    holder: string
    key?: string | null
  } | null>(
    null,
  )
  const { last, remember } = useLastStock('equity-link')
  const pick = (symbol: string, name: string) => {
    setPathFor(null)
    setSelected({ symbol, name })
    setTab('stock')
    // 换股后计数与关系分布都变了，筛选回到「全部」，避免误以为该股没有某类关系
    setLayer('all')
    setStrongOnly(false)
    setSyncOnly(false)
    remember(symbol, name)
  }

  // 点十大股东里的股东名 → 股东板块（名下全部 A 股持仓）；node_key 用于同名归一，缺失时退回名称匹配
  const openHolder = (h: EquityHolder) => {
    const p = new URLSearchParams({ name: h.holder_name })
    if (h.node_key) p.set('key', h.node_key)
    navigate(`/equity-holder?${p.toString()}`)
  }

  // 共同股东行 → 路径抽屉：优先用边上的 via_key（node_key）直连，
  // 旧库没有 via_key 时退回从 evidence「共同股东：NAME（共持 N 只）」里取名字
  const openPath = (p: EquityPeer) => {
    if (!selected) return
    const m = /(?:共同股东|共同持仓)：(.+?)（/.exec(p.evidence || '')
    const name = m?.[1]
    if (!p.via_key && !name) return
    setPathFor({ symbol: selected.symbol, name: selected.name, holder: name ?? '', key: p.via_key })
  }

  // 深层链接: 财务页「股权关联」按钮带 ?symbol= 进来时直接定位
  useEffect(() => {
    if (!deepSymbol) return
    setSelected(prev => (prev?.symbol === deepSymbol ? prev : { symbol: deepSymbol, name: deepSymbol }))
  }, [deepSymbol])

  const stats = useQuery({
    queryKey: ['equity', 'stats'],
    queryFn: () => api.equityStats(),
    staleTime: 5 * 60_000,
    enabled: hasFinancial,
  })

  const linkage = useQuery({
    queryKey: ['equity', 'linkage', selected?.symbol, layer, strongOnly, includeFin],
    queryFn: () =>
      api.equityLinkage(selected!.symbol, 60, {
        layers: layer === 'all' ? undefined : [layer],
        minWeight: strongOnly ? 0.6 : 0,
        includeFin: strongOnly && includeFin,
      }),
    enabled: hasFinancial && !!selected,
    staleTime: 10 * 60_000,
    retry: false,
  })

  const [groupQ, setGroupQ] = useState('')
  const [groupQuery, setGroupQuery] = useState('')
  useEffect(() => {
    const t = setTimeout(() => setGroupQuery(groupQ.trim()), 300)
    return () => clearTimeout(t)
  }, [groupQ])

  const groups = useQuery({
    queryKey: ['equity', 'groups', groupQuery],
    queryFn: () => api.equityGroups(groupQuery, 2, 60),
    staleTime: 5 * 60_000,
    enabled: hasFinancial && tab === 'groups',
  })

  // 空态引导：复用涨停梯队接口的「首板」层，再用图谱可读标的清单过滤。
  // 仅在没有选中标的时请求；选中后详情区已占满，用户不需要这份列表。
  const hotBoard = useQuery({
    queryKey: QK.limitLadder(),
    queryFn: () => api.limitLadder(),
    staleTime: 2 * 60_000,
    enabled: hasFinancial && tab === 'stock' && !selected,
  })

  // 热门卡是「点进去能看关系」的入口，必须与图谱可读标的口径对齐；
  // 否则首板里的小市值票可能一点就 404「无股权关联数据」。
  const equityUniverse = useQuery({
    queryKey: ['equity', 'symbols'],
    queryFn: () => api.equitySymbols(),
    staleTime: 30 * 60_000,
    enabled: hasFinancial && tab === 'stock' && !selected,
  })

  const firstBoardStocks = useMemo(() => {
    const tier = hotBoard.data?.tiers.find(t => t.boards === 1)
    const symbols = new Set(equityUniverse.data?.symbols ?? [])
    return (tier?.stocks ?? [])
      .filter(s => (s.status === 'limit_up' || !s.status) && symbols.has(s.symbol))
      .sort((a, b) =>
        (b.seal_money_yi ?? -1) - (a.seal_money_yi ?? -1)
        || (b.amount_yi ?? -1) - (a.amount_yi ?? -1)
        || a.symbol.localeCompare(b.symbol),
      )
  }, [hotBoard.data, equityUniverse.data])
  const firstBoardAll = useMemo(() => {
    const tier = hotBoard.data?.tiers.find(t => t.boards === 1)
    return (tier?.stocks ?? []).filter(s => s.status === 'limit_up' || !s.status)
  }, [hotBoard.data])
  const hotStocks = firstBoardStocks.slice(0, 12)
  const limitUpTotal = hotBoard.data?.counts?.up ?? 0
  const maxBoards = hotBoard.data?.tiers[0]?.boards ?? 0
  const hotLoading = finLoading || hotBoard.isLoading || equityUniverse.isLoading
  const hotError = hotBoard.isError || equityUniverse.isError

  const lk = linkage.data
  const strongCount = lk?.strong_total ?? 0
  const totalAll = lk?.peer_total_all ?? lk?.peer_total ?? 0
  const syncCount = lk?.peers?.filter(p => p.sync_flag === 1).length ?? 0
  const filtered = layer !== 'all' || strongOnly || syncOnly

  useEffect(() => {
    if (!selected) return
    setPageContext({
      page: '股权关联',
      route: '/equity-link',
      page_data: {
        symbol: selected.symbol,
        name: lk?.name ?? selected.name,
        industry: lk?.industry ?? null,
        period_end: lk?.period_end ?? null,
        controller: lk?.controller[0]?.controller_name ?? null,
        controller_group_size: lk?.controller[0]?.group_size ?? null,
        peer_total: lk?.peer_total ?? null,
        top_peers: (lk?.peers ?? []).slice(0, 5).map(p => `${p.name}(${p.peer}) ${p.layer_label} ${p.weight}`).join(' | '),
      },
    }, '/equity-link')
  }, [selected, lk])

  const headRight = (
    <div className="flex items-center gap-2">
      {stats.data && (
        <span className="hidden items-center gap-1 text-[10px] text-muted md:inline-flex">
          <Network className="h-3 w-3" />
          报告期 {fmtDay(stats.data.period_end)} · {stats.data.pairs.toLocaleString()} 条关系 ·{' '}
          {stats.data.stocks_with_peers.toLocaleString()} 只有关联
        </span>
      )}
      <LastStockChip stock={last} onSelect={pick} />
    </div>
  )

  if (!hasFinancial && !finLoading) {
    return (
      <>
        <PageHeader title="股权关联" subtitle="实控人 / 十大股东 · 跨公司关系网" />
        <div className="px-8 py-10">
          <div className="mx-auto max-w-md rounded-card border border-warning/30 bg-warning/[0.04] p-8 text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-warning/10">
              <Lock className="h-6 w-6 text-warning" />
            </div>
            <h3 className="mt-4 text-[16px] leading-6 font-semibold text-foreground">股权关联不可用</h3>
            <p className="mt-2 text-xs leading-relaxed text-secondary">
              关系网由财务 F10 十大股东与实控人派生，需要与财务分析相同的数据权限。
            </p>
          </div>
        </div>
      </>
    )
  }

  return (
    <>
      <PageHeader
        title="股权关联"
        subtitle="同实控人 / 同国资实控人 / 实控人参股 / 同集团 / 同国企集团 / 上市公司持股 / 共同产业股东 / 资管·创投持仓（低置信） · 关系来自东方财富 F10 十大股东"
        right={headRight}
      />

      <div className="px-4 py-3">
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg border border-border bg-elevated/30 p-0.5">
            {([
              ['stock', '个股关联'],
              ['groups', '实控人集团'],
            ] as const).map(([k, label]) => (
              <button
                key={k}
                onClick={() => setTab(k)}
                className={`rounded-md px-2.5 py-1 text-[11px] transition-colors ${
                  tab === k ? 'bg-surface text-foreground shadow-sm' : 'text-muted hover:text-secondary'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          {tab === 'stock' && (
            <div className="w-[260px]">
              <StockFinancialSearch onSelect={pick} assetTypes="stock" />
            </div>
          )}
          {tab === 'groups' && (
            <input
              value={groupQ}
              onChange={e => setGroupQ(e.target.value)}
              placeholder="搜索实控人名称，如 航空 / 国资委"
              className="h-7 w-[260px] rounded border border-border bg-surface px-2 text-[11px] text-foreground outline-none focus:border-accent"
            />
          )}
        </div>

        {tab === 'groups' ? (
          <div className={`${cardCls} p-3`}>
            <div className="mb-2 flex items-center gap-2 text-[11px] text-muted">
              {groups.isFetching && <Loader2 className="h-3 w-3 animate-spin" />}
              共 {groups.data?.total ?? 0} 个实控人集团（成员 ≥ 2 只），按成员数倒序
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="border-b border-border text-muted">
                    <th className="px-1.5 py-1.5 text-left text-[11px] font-medium">实控人</th>
                    <th className="px-1.5 py-1.5 text-left text-[11px] font-medium whitespace-nowrap">类型</th>
                    <th className="px-1.5 py-1.5 text-right text-[11px] font-medium whitespace-nowrap">成员</th>
                    <th className="px-1.5 py-1.5 text-left text-[11px] font-medium">成员标的（点击跳转）</th>
                  </tr>
                </thead>
                <tbody>
                  {(groups.data?.groups ?? []).map(g => (
                    <tr key={`${g.controller_name}-${g.layer}`} className="border-b border-border/40">
                      <td className="max-w-[260px] px-1.5 py-2 text-[11px]">
                        <div className="truncate text-foreground" title={g.controller_name}>
                          {g.controller_name}
                        </div>
                      </td>
                      <td className="px-1.5 py-2">
                        <LayerBadge layer={g.layer} label={g.layer_label} />
                      </td>
                      <td className="px-1.5 py-2 text-right font-mono text-[11px] tabular-nums text-secondary">
                        {g.members}
                      </td>
                      <td className="px-1.5 py-2">
                        <div className="flex flex-wrap gap-1">
                          {g.stocks.map(s => (
                            <button
                              key={s.symbol}
                              onClick={() => pick(s.symbol, s.name ?? s.symbol)}
                              className="inline-flex items-center gap-1 rounded border border-border/60 bg-elevated/40 px-1.5 py-0.5 text-[10px] text-secondary transition-colors hover:border-accent/40 hover:text-accent"
                              title={`${s.symbol}${s.industry ? ` · ${s.industry}` : ''}`}
                            >
                              {s.name ?? s.symbol}
                            </button>
                          ))}
                          {g.members > g.stocks.length && (
                            <span className="px-1 text-[10px] text-muted">+{g.members - g.stocks.length}</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {groups.isError && (
              <p className="py-6 text-center text-[11px] text-danger">集团列表加载失败，请稍后重试</p>
            )}
          </div>
        ) : !selected ? (
          <>
            <div className={cardCls}>
              <EmptyState
                icon={Network}
                title="先选一只股票"
                hint="输入代码或名称，查看它的实控人、实控人集团内其它标的、共同产业股东，以及最新一期十大股东。"
              />
            </div>

            <div className={`${cardCls} mt-3 p-3`}>
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="flex min-w-0 items-start gap-2">
                  <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-warning/10">
                    <Flame className="h-4 w-4 text-warning" />
                  </span>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-[13px] font-semibold text-foreground">热门个股</span>
                      <span className="rounded border border-warning/30 bg-warning/10 px-1.5 py-0.5 text-[9px] leading-none text-warning">
                        今日首板
                      </span>
                    </div>
                    <div className="mt-1 text-[10px] leading-relaxed text-muted">
                      {hotLoading
                        ? '正在读取今日涨停梯队…'
                        : hotError
                          ? '首板数据加载失败'
                          : `报告日 ${fmtDay(hotBoard.data?.as_of)} · 首板 ${firstBoardAll.length} 只 · 图谱可查 ${firstBoardStocks.length} 只 · 涨停 ${limitUpTotal} 只${maxBoards > 0 ? ` · 最高 ${maxBoards} 板` : ''}`}
                      {!hotLoading && !hotError && firstBoardStocks.length > hotStocks.length
                        ? ` · 展示封单额前 ${hotStocks.length} 只`
                        : ''}
                    </div>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => navigate('/limit-ladder')}
                  className="inline-flex h-7 shrink-0 items-center gap-1 rounded border border-border bg-elevated/30 px-2 text-[10px] text-secondary transition-colors hover:border-accent/40 hover:text-accent"
                >
                  全部涨停梯队
                  <ChevronRight className="h-3 w-3" />
                </button>
              </div>

              {hotLoading ? (
                <div className="mt-3 flex items-center justify-center gap-2 rounded-lg border border-dashed border-border py-8 text-[11px] text-muted">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" /> 正在读取首板…
                </div>
              ) : hotError ? (
                <div className="mt-3 flex flex-wrap items-center justify-center gap-2 rounded-lg border border-dashed border-border py-8 text-[11px] text-muted">
                  首板数据加载失败
                  <button
                    type="button"
                    onClick={() => {
                      hotBoard.refetch()
                      equityUniverse.refetch()
                    }}
                    className="inline-flex items-center gap-1 text-accent hover:underline"
                  >
                    <RefreshCw className="h-3 w-3" /> 重试
                  </button>
                </div>
              ) : hotStocks.length === 0 ? (
                <div className="mt-3 rounded-lg border border-dashed border-border py-8 text-center text-[11px] text-muted">
                  {firstBoardAll.length > 0
                    ? '今日首板暂无可读股权关联的标的；可去「连板梯队」看完整结构，或直接搜索其它股票。'
                    : '今日暂无首板数据，可能尚未更新；可稍后刷新，或去「连板梯队」看完整涨停结构。'}
                </div>
              ) : (
                <div className="mt-3 grid grid-cols-2 gap-2 lg:grid-cols-4">
                  {hotStocks.map(s => (
                    <FirstBoardCard
                      key={s.symbol}
                      stock={s}
                      onPick={() => pick(s.symbol, s.name ?? s.symbol)}
                    />
                  ))}
                </div>
              )}
            </div>
          </>
        ) : linkage.isLoading ? (
          <div className={`${cardCls} flex items-center justify-center gap-2 py-16 text-[11px] text-muted`}>
            <Loader2 className="h-4 w-4 animate-spin" /> 正在读取关联…
          </div>
        ) : linkage.isError || !lk ? (
          <div className={cardCls}>
            <EmptyState
              icon={Building2}
              title="该标的没有股权关联数据"
              hint="指数 / ETF / 无实控人且无共同产业股东的标的不会进入关系网；可换一只个股再试。"
            />
          </div>
        ) : (
          <div className="space-y-3">
            <div className="grid gap-3 md:grid-cols-3">
              <div className={`${cardCls} p-3 md:col-span-2`}>
                <div className="flex items-baseline gap-2">
                  <span className="text-[15px] font-semibold text-foreground">{lk.name ?? lk.symbol}</span>
                  <span className="font-mono text-[11px] text-muted">{lk.symbol}</span>
                  {lk.industry && (
                    <span className="rounded border border-border px-1.5 py-0.5 text-[10px] text-secondary">
                      {lk.industry}
                    </span>
                  )}
                  <span className="ml-auto text-[10px] text-muted">股东报告期 {fmtDay(lk.period_end)}</span>
                </div>
                <div className="mt-2 text-[11px] leading-relaxed">
                  {lk.controller.length ? (
                    lk.controller.map(c => (
                      <div key={c.controller_name} className="flex flex-wrap items-center gap-1.5">
                        <span className="text-muted">实控人</span>
                        <span className="text-foreground">{c.controller_name}</span>
                        {c.controller_ratio != null && (
                          <span className="font-mono text-secondary">{fmtPct(c.controller_ratio)}</span>
                        )}
                        <LayerBadge layer={c.layer} label={c.layer_label} />
                        <span className="text-muted">集团共 {c.group_size} 只</span>
                      </div>
                    ))
                  ) : (
                    <div className="text-muted">无实际控制人（股权分散或国资代持）</div>
                  )}
                </div>
              </div>
              <div className={`${cardCls} flex flex-col justify-center gap-1 p-3`}>
                <div className="text-[11px] text-muted">关联股票</div>
                <div className="flex items-baseline gap-1">
                  <span className="font-mono text-2xl font-semibold text-foreground">{totalAll}</span>
                  <span className="text-[11px] text-muted">只</span>
                </div>
                {filtered && (
                  <div className="text-[10px] text-muted">
                    当前筛选 <span className="font-mono text-secondary">{lk.peer_total}</span> 只
                  </div>
                )}
                <div className="text-[11px] text-secondary">
                  其中强关联（权重 ≥ 0.60）<span className="font-mono text-accent">{strongCount}</span> 只
                </div>
                <div className="text-[10px] text-muted">点击关联标的可继续顺藤摸瓜</div>
              </div>
            </div>

            <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_400px]">
              <div className={`${cardCls} p-3`}>
                <div className="mb-2 flex items-center gap-2">
                  <Network className="h-3.5 w-3.5 text-accent" />
                  <span className="text-[12px] font-medium text-foreground">关联股票</span>
                  <span className="text-[10px] text-muted">
                    {filtered
                      ? `筛选后 ${lk.peer_total} 只（全部 ${totalAll} 只）`
                      : `显示前 ${lk.peers.length} / ${lk.peer_total} 只`}
                    ，按关联度降序
                  </span>
                  <button
                    onClick={() => linkage.refetch()}
                    disabled={linkage.isFetching}
                    className="ml-auto inline-flex h-6 items-center gap-1 rounded border border-border px-1.5 text-[10px] text-secondary hover:bg-elevated disabled:opacity-50"
                  >
                    <RefreshCw className={`h-3 w-3 ${linkage.isFetching ? 'animate-spin' : ''}`} />
                    刷新
                  </button>
                </div>

                <div className="mb-2 flex flex-wrap items-center gap-1">
                  <Filter className="mr-0.5 h-3 w-3 text-muted" />
                  <button onClick={() => setLayer('all')} className={chipCls(layer === 'all')}>
                    全部
                    <span className="font-mono tabular-nums">{totalAll}</span>
                  </button>
                  {LAYER_CHIPS.map(c => {
                    const n = lk.peer_layers?.[c.key] ?? 0
                    const on = layer === c.key
                    return (
                      <button
                        key={c.key}
                        onClick={() => setLayer(on ? 'all' : c.key)}
                        disabled={!n && !on}
                        title={n ? `${c.label} ${n} 只` : `该股没有「${c.label}」关系`}
                        className={`${chipCls(on)} disabled:cursor-default disabled:opacity-35`}
                      >
                        {c.label}
                        {/* 只看强关联时不再显示分层计数：计数是整层口径，会被误读成筛选后数量 */}
                        {n > 0 && !strongOnly && (
                          <span className="font-mono tabular-nums">{n}</span>
                        )}
                      </button>
                    )
                  })}
                  <span className="mx-1 h-3 w-px bg-border" />
                  <button
                    onClick={() => setStrongOnly(v => !v)}
                    className={chipCls(strongOnly)}
                    title="只保留关联度 ≥ 0.60 的强关联"
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${strongOnly ? 'bg-accent' : 'bg-muted'}`}
                    />
                    只看强关联 ≥0.60
                  </button>
                  <button
                    onClick={() => setSyncOnly(v => !v)}
                    disabled={!syncCount && !syncOnly}
                    title="共同股东层里，两侧首次进入前十大相差不超过 1 个报告期的关系"
                    className={`${chipCls(syncOnly)} disabled:cursor-default disabled:opacity-35`}
                  >
                    <span
                      className={`h-1.5 w-1.5 rounded-full ${syncOnly ? 'bg-accent' : 'bg-muted'}`}
                    />
                    同步建仓
                    {syncCount > 0 && <span className="font-mono tabular-nums">{syncCount}</span>}
                  </button>
                  {strongOnly && (
                    <button
                      onClick={() => setIncludeFin(v => !v)}
                      className={chipCls(includeFin)}
                      title="资管/创投线索权重上限 0.35，够不到强关联；打开时仍列出但灰显置底"
                    >
                      <span
                        className={`h-1.5 w-1.5 rounded-full ${includeFin ? 'bg-accent' : 'bg-muted'}`}
                      />
                      含资管线索
                    </button>
                  )}
                  {filtered && (
                    <button
                      onClick={() => {
                        setLayer('all')
                        setStrongOnly(false)
                        setSyncOnly(false)
                      }}
                      className="h-6 rounded-full px-1.5 text-[10px] text-muted underline-offset-2 hover:text-secondary hover:underline"
                    >
                      清除
                    </button>
                  )}
                </div>

                <PeerTable
                  peers={syncOnly ? lk.peers.filter(p => p.sync_flag === 1) : lk.peers}
                  recentPeriods={lk.recent_periods ?? []}
                  onPick={pick}
                  onPath={openPath}
                  dimFin={strongOnly && includeFin}
                  emptyText={
                    totalAll > 0
                      ? strongOnly && includeFin
                        ? '该股没有强关联，也没有资管/创投线索'
                        : strongOnly
                          ? '该股没有强关联；可打开「含资管线索」或关闭强关联'
                          : '当前筛选下没有关联股票，切回「全部」即可'
                      : lk.controller.length > 0
                        ? '该股暂无其它关联股票；已展示实控人与最新十大股东'
                        : undefined
                  }
                />
                <div className="mt-2 flex items-start gap-1.5 border-t border-border/60 pt-2 text-[10px] leading-relaxed text-muted">
                  <Info className="mt-0.5 h-3 w-3 shrink-0 text-accent" />
                  <span>
                    关联度只是关系强度（集团规模、共同股东数量、是否同行业），不代表涨跌相关性；
                    同国资实控人分组在关联度上已折半；超过 60 只的国资集团只保留同行业弱关联；同集团用第一大产业股东补齐披露口径差异；实控人参股只算 ≥3% 且前 5 大股东，权重 ≤0.50；资管/创投持仓为低置信层（权重 ≤0.35），不参与强关联判定，但强关联视图默认保留成灰显线索，宁可多连也不丢线索。
                  </span>
                </div>
              </div>

              <div className={`${cardCls} space-y-3 p-3`}>
                <HolderBlock
                  title="十大股东"
                  rows={lk.holders.filter(h => h.board === 'total')}
                  onPickHolder={openHolder}
                />
                <HolderBlock
                  title="十大流通股东"
                  rows={lk.holders.filter(h => h.board === 'float')}
                  onPickHolder={openHolder}
                />
              </div>
            </div>
          </div>
        )}
      </div>
      {pathFor && (
        <HolderPathDrawer
          target={pathFor}
          onClose={() => setPathFor(null)}
          onPick={pick}
          onOpenHolder={name => {
            const p = new URLSearchParams({ name })
            navigate(`/equity-holder?${p.toString()}`)
          }}
        />
      )}
    </>
  )
}
