import { useEffect, useMemo } from 'react'
import { createPortal } from 'react-dom'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, Loader2, X } from 'lucide-react'
import { api, type DelistDetail, type DelistHistoryItem, type DelistRule } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { fmtBigNum, fmtDate, fmtPct, fmtPrice } from '@/lib/format'
import { cn } from '@/lib/cn'
import { RiskBadge } from './RiskBadge'

const BOARD_LABEL: Record<string, string> = {
  main: '主板',
  gem: '创业板',
  star: '科创板',
  bj: '北交所',
}

const FIELD_LABEL: Record<string, string> = {
  revenue: '营收',
  net_profit: '净利润',
  revenue_max: '营收上限',
  net_profit_max: '净利润上限',
  equity_fy: '年报净资产',
  equity_fy_prev: '上年净资产',
  equity_latest: '最新净资产',
  equity_min: '净资产下限',
  years: '年数',
}

function statusCls(status: string): string {
  if (status === '已触及') return 'border-danger/30 bg-danger/10 text-danger'
  if (status === '预警' || status === '临界' || status === '待核') {
    return 'border-warning/30 bg-warning/10 text-warning'
  }
  if (status === '仅展示') return 'border-border bg-base text-muted'
  return 'border-border/70 bg-base text-secondary'
}

function fmtMetric(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'number') {
    if (!Number.isFinite(v)) return '—'
    if (Math.abs(v) >= 1e8) {
      const sign = v < 0 ? '-' : ''
      return `${sign}${(Math.abs(v) / 1e8).toFixed(2)}亿`
    }
    if (Math.abs(v) >= 1e4) {
      const sign = v < 0 ? '-' : ''
      return `${sign}${(Math.abs(v) / 1e4).toFixed(0)}万`
    }
    return Number.isInteger(v) ? String(v) : v.toFixed(2)
  }
  if (typeof v === 'object') {
    return Object.entries(v as Record<string, unknown>)
      .map(([k, val]) => `${FIELD_LABEL[k] ?? k} ${fmtMetric(val)}`)
      .join(' · ')
  }
  return String(v)
}

function Sparkline({ data }: { data: DelistHistoryItem[] }) {
  const points = data.filter(d => d.close != null) as Array<DelistHistoryItem & { close: number }>
  if (points.length < 2) {
    return <div className="grid h-28 place-items-center text-[11px] text-muted">历史行情不足</div>
  }
  const values = points.map(p => p.close)
  const min = Math.min(...values, 1)
  const max = Math.max(...values, 1)
  const span = max - min || 1
  const w = 600
  const h = 140
  const x = (i: number) => (i / (points.length - 1)) * w
  const y = (v: number) => 12 + ((max - v) / span) * (h - 24)
  const path = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${y(p.close).toFixed(1)}`).join(' ')
  const last = points[points.length - 1].close
  const lineColor = last < 1 ? 'hsl(var(--danger))' : 'hsl(var(--accent))'
  const oneY = y(1)

  return (
    <div className="rounded-md border border-border/70 bg-base/40 px-3 pb-2 pt-3">
      <div className="mb-1 flex items-center justify-between text-[10px] text-muted">
        <span>近 {points.length} 个交易日收盘价</span>
        <span className="text-danger">虚线 = 1 元面值线</span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="h-28 w-full" preserveAspectRatio="none" role="img" aria-label="收盘价走势">
        <line x1="0" x2={w} y1={oneY} y2={oneY} stroke="hsl(var(--danger))" strokeWidth="1" strokeDasharray="5 4" opacity="0.65" />
        <path d={path} fill="none" stroke={lineColor} strokeWidth="2" vectorEffect="non-scaling-stroke" />
        <circle cx={x(points.length - 1)} cy={y(last)} r="3" fill={lineColor} />
      </svg>
      <div className="flex justify-between text-[10px] text-muted">
        <span>{fmtDate(points[0].date)}</span>
        <span>{fmtPrice(last)} 元</span>
        <span>{fmtDate(points[points.length - 1].date)}</span>
      </div>
    </div>
  )
}

function fmtRuleGap(rule: DelistRule) {
  const gap = rule.gap
  if (gap == null) return '—'
  const suffix = rule.id.startsWith('T') ? '%' : ''
  if (Math.abs(gap) >= 1000) return `${gap > 0 ? '>' : '<'}${gap > 0 ? '999' : '-999'}${suffix}`
  return `${gap > 0 ? '+' : ''}${gap.toFixed(2)}${suffix}`
}

function RuleRow({ rule }: { rule: DelistRule }) {
  return (
    <div className="rounded-md border border-border/70 bg-base/40 px-3 py-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 items-center gap-2">
          <span className="shrink-0 rounded bg-elevated px-1.5 py-0.5 font-mono text-[10px] text-secondary">{rule.id}</span>
          <span className="truncate text-xs font-medium text-foreground">{rule.name}</span>
        </div>
        <span className={cn('shrink-0 rounded-full border px-2 py-0.5 text-[10px]', statusCls(rule.status))}>
          {rule.status}
        </span>
      </div>
      <div className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-0.5 text-[10px] text-secondary">
        <span className="truncate">当前：{fmtMetric(rule.actual)}</span>
        <span className="truncate">阈值：{fmtMetric(rule.threshold)}</span>
      </div>
      <div className="mt-0.5 flex flex-wrap gap-x-3 text-[10px] text-muted">
        {rule.period && <span>报告期 {rule.period}</span>}
        {rule.gap != null && (
          <span>差额 {fmtRuleGap(rule)}</span>
        )}
        <span className="min-w-0">{rule.note}</span>
      </div>
    </div>
  )
}

function FinanceTable({
  title,
  rows,
  kind,
}: {
  title: string
  rows: DelistDetail['income']
  kind: 'income' | 'balance'
}) {
  const recent = [...rows].slice(-6).reverse()
  return (
    <div>
      <div className="mb-1 text-[11px] font-medium text-secondary">{title}</div>
      <div className="overflow-hidden rounded-md border border-border/70">
        <table className="w-full text-[10px]">
          <thead className="bg-elevated/60 text-muted">
            <tr>
              <th className="px-2 py-1.5 text-left font-normal">报告期</th>
              {kind === 'income' ? (
                <>
                  <th className="px-2 py-1.5 text-right font-normal">营收</th>
                  <th className="px-2 py-1.5 text-right font-normal">净利润</th>
                </>
              ) : (
                <>
                  <th className="px-2 py-1.5 text-right font-normal">净资产</th>
                  <th className="px-2 py-1.5 text-right font-normal">总负债</th>
                </>
              )}
            </tr>
          </thead>
          <tbody>
            {recent.map(r => (
              <tr key={r.pe} className="border-t border-border/50 text-secondary">
                <td className="px-2 py-1.5">{r.pe}</td>
                {kind === 'income' ? (
                  <>
                    <td className="px-2 py-1.5 text-right">{fmtMetric(r.revenue)}</td>
                    <td className={cn('px-2 py-1.5 text-right', (r.net_income ?? 0) < 0 && 'text-danger')}>
                      {fmtMetric(r.net_income)}
                    </td>
                  </>
                ) : (
                  <>
                    <td className={cn('px-2 py-1.5 text-right', (r.total_equity ?? 0) < 0 && 'text-danger')}>
                      {fmtMetric(r.total_equity)}
                    </td>
                    <td className="px-2 py-1.5 text-right">{fmtMetric(r.total_liabilities)}</td>
                  </>
                )}
              </tr>
            ))}
            {recent.length === 0 && (
              <tr>
                <td colSpan={3} className="px-2 py-4 text-center text-muted">暂无数据</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export function DelistDetailDrawer({
  symbol,
  name,
  onClose,
}: {
  symbol: string
  name?: string
  onClose: () => void
}) {
  const q = useQuery({
    queryKey: QK.delistDetail(symbol),
    queryFn: () => api.delistDetail(symbol),
    staleTime: 60_000,
  })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const d = q.data
  const row = d?.item
  const title = row?.name || name || symbol
  const ruleSummary = useMemo(() => {
    const hits = row?.rule_hits ?? []
    return hits.length ? hits.join(' · ') : '暂无命中规则'
  }, [row])

  return createPortal(
    <div className="fixed inset-0 z-[60] flex justify-end" role="dialog" aria-modal="true" aria-label={`${title} 退市详情`}>
      <button
        type="button"
        aria-label="关闭详情"
        className="absolute inset-0 bg-black/45 backdrop-blur-[1px]"
        onClick={onClose}
      />
      <aside className="relative flex h-full w-full max-w-2xl flex-col border-l border-border bg-surface shadow-2xl">
        <header className="flex shrink-0 items-start justify-between gap-3 border-b border-border px-4 py-3">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="truncate text-base font-semibold text-foreground">{title}</h2>
              {row && (
                <RiskBadge
                  level={row.risk_level}
                  label={row.delist_status === 'delisting' ? '退市整理' : undefined}
                />
              )}
              {row?.st && (
                <span className="rounded-full border border-warning/30 bg-warning/10 px-2 py-0.5 text-[10px] text-warning">
                  {row.st_type || 'ST'}
                </span>
              )}
              {row?.halted && (
                <span className="rounded-full border border-border bg-base px-2 py-0.5 text-[10px] text-muted">停牌</span>
              )}
            </div>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-muted">
              <span className="font-mono">{symbol}</span>
              {row && <span>{BOARD_LABEL[row.board] ?? row.board}</span>}
              {row?.listing_date && <span>上市 {row.listing_date}</span>}
              <span className="truncate">命中：{q.isLoading ? '加载中' : row ? ruleSummary : '—'}</span>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="grid h-8 w-8 shrink-0 place-items-center rounded-md border border-border text-muted transition-colors hover:bg-elevated hover:text-foreground"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </header>

        <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
          {q.isLoading && (
            <div className="grid h-48 place-items-center text-secondary">
              <Loader2 className="h-5 w-5 animate-spin" />
            </div>
          )}
          {q.isError && (
            <div className="rounded-md border border-danger/30 bg-danger/10 px-3 py-3 text-xs text-danger">
              详情加载失败：{(q.error as Error)?.message || '请稍后重试'}
            </div>
          )}
          {d && row && (
            <div className="space-y-4">
              <section className="grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[
                  { label: '最新价', value: `${fmtPrice(row.close)} 元`, tone: (row.close ?? 1) < 1 ? 'text-danger' : 'text-foreground' },
                  { label: '涨跌幅', value: fmtPct(row.pct_chg), tone: (row.pct_chg ?? 0) < 0 ? 'text-bear' : 'text-bull' },
                  { label: '总市值', value: fmtBigNum(row.total_mv), tone: 'text-foreground' },
                  { label: '成交额', value: fmtBigNum(row.amount), tone: 'text-foreground' },
                ].map(c => (
                  <div key={c.label} className="rounded-md border border-border/70 bg-base/40 px-2.5 py-2">
                    <div className="text-[10px] text-muted">{c.label}</div>
                    <div className={cn('mt-0.5 truncate text-sm font-semibold tabular-nums', c.tone)}>{c.value}</div>
                  </div>
                ))}
              </section>

              <section className="grid grid-cols-2 gap-2">
                <div className="rounded-md border border-border/70 bg-base/40 px-3 py-2">
                  <div className="text-[10px] text-muted">连续低于 1 元</div>
                  <div className="mt-0.5 text-sm font-semibold text-foreground">
                    {row.price_days_below_1} 日
                    <span className="ml-2 text-[10px] font-normal text-muted">
                      剩余 {row.price_days_remaining} 日
                    </span>
                  </div>
                  {row.price_locked && (
                    <div className="mt-0.5 text-[10px] text-danger">
                      按 {Math.round((row.price_limit_pct ?? 0) * 100)}% 涨停测算，最高 {fmtPrice(row.price_lock_max)} 元，已锁定
                    </div>
                  )}
                </div>
                <div className="rounded-md border border-border/70 bg-base/40 px-3 py-2">
                  <div className="text-[10px] text-muted">连续低于市值线</div>
                  <div className="mt-0.5 text-sm font-semibold text-foreground">
                    {row.mv_days_below_line} 日
                    <span className="ml-2 text-[10px] font-normal text-muted">
                      红线 {fmtBigNum(row.mv_line)}
                    </span>
                  </div>
                </div>
              </section>

              <Sparkline data={d.history} />

              <section>
                <div className="mb-1.5 flex items-center justify-between">
                  <h3 className="text-[11px] font-medium text-secondary">规则清单</h3>
                  <span className="text-[10px] text-muted">硬规则，不做评分</span>
                </div>
                <div className="space-y-1.5">
                  {d.rules.map(r => <RuleRow key={r.id} rule={r} />)}
                </div>
              </section>

              <section className="grid gap-3 sm:grid-cols-2">
                <FinanceTable title="利润表（最近 6 期）" rows={d.income} kind="income" />
                <FinanceTable title="资产负债表（最近 6 期）" rows={d.balance_sheet} kind="balance" />
              </section>

              <section className="rounded-md border border-warning/25 bg-warning/10 px-3 py-2 text-[10px] text-secondary">
                <div className="mb-1 flex items-center gap-1.5 font-medium text-warning">
                  <AlertTriangle className="h-3.5 w-3.5" />
                  口径缺口
                </div>
                <ul className="list-disc space-y-0.5 pl-4">
                  {d.gaps.map(g => <li key={g}>{g}</li>)}
                </ul>
              </section>
            </div>
          )}
        </div>

        <footer className="shrink-0 border-t border-border px-4 py-2 text-[10px] leading-relaxed text-muted">
          仅做量化预筛，不构成退市结论或投资建议；最终以交易所公告为准。
        </footer>
      </aside>
    </div>,
    document.body,
  )
}
