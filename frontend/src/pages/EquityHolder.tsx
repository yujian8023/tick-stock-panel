/**
 * 股东板块 — 单个股东名下持有的 A 股清单。
 *
 * 入口：股权关联页「十大股东 / 十大流通股东」里点股东名，或本页搜索。
 * 数据只读 `/api/equity/holder`、`/api/equity/holders`（graph.sqlite 的 holder_node + stock_holder），
 * 不重算关系：双榜（十大股东 / 十大流通股东）按每只股票取最高披露比例去重。
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ChevronRight, Info, Loader2, Lock, Search, Users } from 'lucide-react'
import { PageHeader } from '@/components/PageHeader'
import { EmptyState } from '@/components/EmptyState'
import { useCapabilities, useCapabilityMatrix, useIsAdmin } from '@/lib/useSharedQueries'
import { routeCapUsable } from '@/lib/capability-labels'
import { useFinancialStatus } from '@/lib/useFinancials'
import { api, type EquityHolderProfile } from '@/lib/api'
import { fmtBigNum } from '@/lib/format'
import { setPageContext } from '@/custom/assistant/store'

const cardCls =
  'rounded-card border border-border bg-surface/80 shadow-[0_1px_2px_hsl(var(--border)/0.4)] backdrop-blur-sm'

function fmtPct(v: number | null | undefined) {
  if (v == null || Number.isNaN(v)) return '—'
  return `${v.toFixed(2)}%`
}

function fmtDay(v: string | null | undefined) {
  return v ? v.slice(0, 10) : '—'
}

function Badge({ children, tone = 'default' }: { children: ReactNode; tone?: 'default' | 'accent' }) {
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] leading-none whitespace-nowrap ${
        tone === 'accent'
          ? 'border-accent/35 bg-accent/10 text-accent'
          : 'border-border bg-elevated/40 text-secondary'
      }`}
    >
      {children}
    </span>
  )
}

function TimelineStrip({
  labels,
  present,
  title,
}: {
  labels: string[]
  present?: string[]
  title?: string
}) {
  if (!labels.length) return <span className="text-[10px] text-muted">—</span>
  return (
    <span className="inline-flex items-center gap-[2px]" title={title}>
      {labels.map(q => {
        const on = present?.includes(q)
        return (
          <span
            key={q}
            className={`h-2.5 w-[6px] rounded-[1px] ${on ? 'bg-accent/75' : 'bg-elevated'}`}
          />
        )
      })}
    </span>
  )
}

/** 季度标签转序号（与股权关联页同一套算法） */
function qOrd(q: string): number {
  const m = /^(\d{4})Q([1-4])$/.exec(q)
  return m ? Number(m[1]) * 4 + Number(m[2]) : 0
}

/** 全历史持有区间条：股东在这只股票上的连续持有段，缺口留底色 */
function HoldRunBar({
  runs,
  span,
}: {
  runs: { start: string; end: string; len: number }[]
  span: { start: string; end: string } | null | undefined
}) {
  if (!runs?.length || !span) return null
  const from = qOrd(span.start)
  const to = qOrd(span.end)
  if (!from || to < from) return null
  const on = new Set<number>()
  for (const r of runs) {
    for (let i = qOrd(r.start); i <= qOrd(r.end); i += 1) on.add(i)
  }
  const segs: { len: number; on: boolean }[] = []
  for (let i = from; i <= to; i += 1) {
    const cur = on.has(i)
    const last = segs[segs.length - 1]
    if (last && last.on === cur) last.len += 1
    else segs.push({ len: 1, on: cur })
  }
  const tip =
    `持有 ${runs.reduce((n, r) => n + r.len, 0)} 期，跨 ${to - from + 1} 个季度：` +
    runs.map(r => `${r.start}–${r.end}（${r.len} 期）`).join(' · ')
  return (
    <div className="mt-1 flex h-1 w-[76px] overflow-hidden rounded-[2px] bg-elevated" title={tip}>
      {segs.map((x, i) => (
        <span key={i} className={x.on ? 'bg-accent/80' : ''} style={{ flexGrow: x.len, flexBasis: 0 }} />
      ))}
    </div>
  )
}

function ResultRow({ h, onPick }: { h: EquityHolderProfile; onPick: () => void }) {
  return (
    <button
      onClick={onPick}
      className="flex w-full items-center gap-2 border-b border-border/40 px-1.5 py-2 text-left transition-colors last:border-0 hover:bg-elevated/50"
    >
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-1.5">
          <span className="truncate text-[12px] text-foreground">{h.display_name}</span>
          {h.ownership_label && <Badge tone="accent">{h.ownership_label}</Badge>}
        </span>
        <span className="mt-0.5 block text-[10px] text-muted">
          {h.subtype_label || h.node_type_label}
          {h.identity_label && h.identity_label !== (h.subtype_label || h.node_type_label)
            ? ` · ${h.identity_label}`
            : ''}
        </span>
      </span>
      <span className="shrink-0 text-right">
        <span className="block font-mono text-[11px] tabular-nums text-secondary">{h.stocks} 只</span>
        <span className="block text-[10px] text-muted">十大股东覆盖</span>
      </span>
      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted" />
    </button>
  )
}

export function EquityHolder() {
  const isAdmin = useIsAdmin()
  const { data: caps } = useCapabilities()
  const { data: matrix } = useCapabilityMatrix(isAdmin === true)
  const { data: finStatus, isLoading: finLoading } = useFinancialStatus()
  const hasFinancial = routeCapUsable(matrix, 'financial')
    ?? (caps?.capabilities?.['financial'] != null || finStatus?.available === true)

  const navigate = useNavigate()
  const [params, setParams] = useSearchParams()
  const key = (params.get('key') ?? '').trim()
  const name = (params.get('name') ?? '').trim()

  const [q, setQ] = useState('')
  const [query, setQuery] = useState('')
  useEffect(() => {
    const t = setTimeout(() => setQuery(q.trim()), 300)
    return () => clearTimeout(t)
  }, [q])

  const search = useQuery({
    queryKey: ['equity', 'holders', query],
    queryFn: () => api.equityHolderSearch(query, 20),
    enabled: hasFinancial && !!query,
    staleTime: 5 * 60_000,
    retry: false,
  })

  const detail = useQuery({
    queryKey: ['equity', 'holder', key, name],
    queryFn: () => api.equityHolder({ key: key || undefined, name: name || undefined }),
    enabled: hasFinancial && !!(key || name),
    staleTime: 10 * 60_000,
    retry: false,
  })

  const open = (h: EquityHolderProfile) => {
    setQ('')
    setParams({ key: h.node_key, name: h.display_name })
  }

  const dh = detail.data
  const holder = dh?.holder
  const period = useMemo(
    () => dh?.holdings.find(h => h.period_end)?.period_end ?? null,
    [dh],
  )

  useEffect(() => {
    if (!holder) return
    setPageContext({
      page: '股东板块',
      route: '/equity-holder',
      page_data: {
        holder: holder.display_name,
        node_key: holder.node_key,
        identity: holder.identity_label || holder.subtype_label || holder.node_type_label,
        holdings: dh?.holding_total ?? 0,
        top_holdings: (dh?.holdings ?? [])
          .slice(0, 5)
          .map(h => `${h.name}(${h.symbol}) ${fmtPct(h.ratio)}`)
          .join(' | '),
      },
    }, '/equity-holder')
  }, [holder, dh])

  if (!hasFinancial && !finLoading) {
    return (
      <>
        <PageHeader title="股东板块" subtitle="同一股东名下的 A 股持仓" />
        <div className="px-8 py-10">
          <div className="mx-auto max-w-md rounded-card border border-warning/30 bg-warning/[0.04] p-8 text-center">
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full bg-warning/10">
              <Lock className="h-6 w-6 text-warning" />
            </div>
            <h3 className="mt-4 text-[16px] leading-6 font-semibold text-foreground">股东板块不可用</h3>
            <p className="mt-2 text-xs leading-relaxed text-secondary">
              持仓来自财务 F10 十大股东，需要与财务分析相同的数据权限。
            </p>
          </div>
        </div>
      </>
    )
  }

  return (
    <>
      <PageHeader
        title="股东板块"
        subtitle="同一股东名下的 A 股持仓 · 双榜按每只股票取最高披露比例"
        right={
          <Link
            to="/equity-link"
            className="inline-flex h-7 items-center gap-1 rounded border border-border px-2 text-[11px] text-secondary hover:bg-elevated"
          >
            <ArrowLeft className="h-3 w-3" />
            股权关联
          </Link>
        }
      />

      <div className="space-y-3 px-4 py-3">
        {!key && !name ? (
          <>
            <div className={`${cardCls} p-3`}>
              <div className="mb-2 flex items-center gap-1.5 text-[11px] text-muted">
                <Search className="h-3 w-3" />
                搜索股东名称，进入该股东板块
              </div>
              <input
                value={q}
                onChange={e => setQ(e.target.value)}
                placeholder="如 中国广核集团 / 重庆渝富 / 香港中央结算"
                className="h-8 w-full max-w-[520px] rounded border border-border bg-surface px-2.5 text-[12px] text-foreground outline-none focus:border-accent"
              />
              {query && (
                <div className="mt-2 max-w-[720px]">
                  {search.isFetching ? (
                    <div className="flex items-center gap-1.5 py-3 text-[11px] text-muted">
                      <Loader2 className="h-3 w-3 animate-spin" /> 正在搜索…
                    </div>
                  ) : search.data?.holders?.length ? (
                    <div className="rounded border border-border/60">
                      {search.data.holders.map(h => (
                        <ResultRow key={h.node_key} h={h} onPick={() => open(h)} />
                      ))}
                    </div>
                  ) : (
                    <p className="py-3 text-[11px] text-muted">没有匹配的股东，换个关键词试试</p>
                  )}
                </div>
              )}
            </div>
            <div className={cardCls}>
              <EmptyState
                icon={Users}
                title="先选一位股东"
                hint="也可以在「股权关联」页的十大股东表里直接点股东名，跳到对应板块查看它名下的全部 A 股持仓。"
              />
            </div>
          </>
        ) : detail.isLoading ? (
          <div className={`${cardCls} flex items-center justify-center gap-2 py-16 text-[11px] text-muted`}>
            <Loader2 className="h-4 w-4 animate-spin" /> 正在读取股东持仓…
          </div>
        ) : detail.isError || !dh ? (
          <div className={cardCls}>
            <EmptyState
              icon={Users}
              title="没有找到这位股东"
              hint="股东名可能已变更，或该节点只在历史报告期出现。回到股权关联页重新选一只股票试试。"
            />
          </div>
        ) : (
          <>
            <div className={`${cardCls} p-3`}>
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="text-[15px] font-semibold text-foreground">{dh.holder.display_name}</span>
                <Badge tone="accent">{dh.holder.ownership_label || dh.holder.node_type_label}</Badge>
                {dh.holder.subtype_label && dh.holder.subtype_label !== dh.holder.ownership_label && (
                  <Badge>{dh.holder.subtype_label}</Badge>
                )}
                {dh.holder.identity_label &&
                  ![dh.holder.subtype_label, dh.holder.ownership_label].includes(dh.holder.identity_label) && (
                    <Badge>{dh.holder.identity_label}</Badge>
                  )}
                <span className="ml-auto text-[10px] text-muted">报告期 {fmtDay(period)}</span>
              </div>
              <div className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 text-[11px]">
                <span className="text-muted">
                  持股 <span className="font-mono text-foreground">{dh.holder.stocks}</span> 只
                </span>
                <span className="text-muted">
                  单只最高 <span className="font-mono text-foreground">{fmtPct(dh.max_ratio)}</span>
                </span>
                <span className="text-muted">
                  披露合计{' '}
                  <span className="font-mono text-secondary">{dh.sum_ratio.toFixed(2)}%</span>
                  <span className="ml-1 text-[10px] text-muted/70">（跨股票相加，仅作规模参考）</span>
                </span>
              </div>
              {dh.holder.node_key.includes(':') && (
                <div className="mt-1 truncate font-mono text-[10px] text-muted/70" title={dh.holder.node_key}>
                  {dh.holder.node_key}
                </div>
              )}
            </div>

            <div className={`${cardCls} p-3`}>
              <div className="mb-2 flex items-center gap-2">
                <Users className="h-3.5 w-3.5 text-accent" />
                <span className="text-[12px] font-medium text-foreground">名下个股</span>
                <span className="text-[10px] text-muted">
                  {dh.holding_total} 只，按持股比例降序；点击进入该股股权关联
                </span>
              </div>
              {dh.holdings.length ? (
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[760px] text-xs">
                    <thead>
                      <tr className="border-b border-border text-muted">
                        <th className="px-1.5 py-1.5 text-left text-[11px] font-medium">代码</th>
                        <th className="px-1.5 py-1.5 text-left text-[11px] font-medium">名称</th>
                        <th className="px-1.5 py-1.5 text-left text-[11px] font-medium">行业</th>
                        <th className="px-1.5 py-1.5 text-right text-[11px] font-medium">持股比例</th>
                        <th className="px-1.5 py-1.5 text-right text-[11px] font-medium">持股数</th>
                        <th className="px-1.5 py-1.5 text-right text-[11px] font-medium">名次</th>
                        <th className="px-1.5 py-1.5 text-right text-[11px] font-medium whitespace-nowrap">连续持有</th>
                        <th className="px-1.5 py-1.5 text-right text-[11px] font-medium whitespace-nowrap">首次进入</th>
                        <th
                          className="px-1.5 py-1.5 text-left text-[11px] font-medium whitespace-nowrap"
                          title="最近 8 个报告期，亮格 = 该股东在该期出现在前十大"
                        >
                          近 8 期
                        </th>
                        <th className="px-1.5 py-1.5 text-left text-[11px] font-medium">榜单</th>
                      </tr>
                    </thead>
                    <tbody>
                      {dh.holdings.map(h => (
                        <tr
                          key={h.symbol}
                          onClick={() =>
                            navigate(`/equity-link?symbol=${encodeURIComponent(h.symbol)}`)
                          }
                          className="cursor-pointer border-b border-border/40 transition-colors hover:bg-elevated/50"
                        >
                          <td className="px-1.5 py-1.5 font-mono text-[11px] text-muted">{h.symbol}</td>
                          <td className="px-1.5 py-1.5 text-[11px] text-foreground">
                            <span className="inline-flex items-center gap-0.5">
                              {h.name ?? '—'}
                              <ChevronRight className="h-3 w-3 text-muted" />
                            </span>
                          </td>
                          <td className="px-1.5 py-1.5 text-[11px] text-secondary">{h.industry ?? '—'}</td>
                          <td className="px-1.5 py-1.5 text-right font-mono text-[11px] tabular-nums text-foreground">
                            {fmtPct(h.ratio)}
                          </td>
                          <td className="px-1.5 py-1.5 text-right font-mono text-[11px] tabular-nums text-secondary">
                            {h.shares == null ? '—' : fmtBigNum(h.shares)}
                          </td>
                          <td className="px-1.5 py-1.5 text-right font-mono text-[11px] tabular-nums text-secondary">
                            {h.rank ?? '—'}
                          </td>
                          <td className="px-1.5 py-1.5 text-right font-mono text-[11px] tabular-nums text-secondary">
                            <div>{h.periods == null ? '—' : `${h.periods} 期`}</div>
                            <div className="flex justify-end">
                              <HoldRunBar runs={h.runs ?? []} span={h.span} />
                            </div>
                          </td>
                          <td className="px-1.5 py-1.5 text-right font-mono text-[11px] tabular-nums text-muted">
                            {fmtDay(h.first_period)}
                          </td>
                          <td className="px-1.5 py-1.5">
                            <TimelineStrip
                              labels={dh.recent_periods ?? []}
                              present={h.timeline}
                              title={`${dh.recent_periods?.join(' / ') ?? ''}`}
                            />
                          </td>
                          <td className="px-1.5 py-1.5">
                            <span className="flex flex-wrap gap-1">
                              {h.boards.includes('total') && <Badge>十大股东</Badge>}
                              {h.boards.includes('float') && <Badge>流通股东</Badge>}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="py-6 text-center text-[11px] text-muted">
                  该节点没有 A 股持仓记录（可能只在历史报告期出现）
                </p>
              )}
              {(dh.exits?.length ?? 0) > 0 && (
                <div className="mt-3 border-t border-border/60 pt-2">
                  <div className="mb-1 flex items-center gap-1.5 text-[11px] text-muted">
                    <Info className="h-3 w-3 text-accent" />
                    已退出前十大
                    <span className="text-muted/70">
                      · 共 {dh.exit_total ?? dh.exits!.length} 只
                      {dh.exits!.length < (dh.exit_total ?? 0) ? `，显示最近 ${dh.exits!.length} 只` : ''}
                    </span>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {dh.exits!.map(e => (
                      <button
                        key={e.symbol}
                        onClick={() => navigate(`/equity-link?symbol=${encodeURIComponent(e.symbol)}`)}
                        title={`${e.symbol} ${e.name ?? ''} · 持有 ${e.periods} 期，最后出现在 ${fmtDay(e.last_period)}`}
                        className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-[10px] text-secondary hover:border-accent/40 hover:text-accent"
                      >
                        <span className="font-mono">{e.symbol}</span>
                        <span className="max-w-[90px] truncate">{e.name ?? '—'}</span>
                        <span className="text-muted">{fmtDay(e.last_period)}</span>
                        <TimelineStrip
                          labels={dh.recent_periods ?? []}
                          present={e.timeline}
                          title={`${dh.recent_periods?.join(' / ') ?? ''}`}
                        />
                        <HoldRunBar runs={e.runs ?? []} span={e.span} />
                      </button>
                    ))}
                  </div>
                </div>
              )}
              <div className="mt-2 flex items-start gap-1.5 border-t border-border/60 pt-2 text-[10px] leading-relaxed text-muted">
                <Info className="mt-0.5 h-3 w-3 shrink-0 text-accent" />
                <span>
                  同一股东在十大股东与十大流通股东两个榜单会重复出现，这里按每只股票取最高披露比例去重；
                  名次取两榜中较靠前的一次。同名不同写法在建图时已归一到同一股东节点。
                  「连续持有」按全部报告期统计，「已退出」指最近一期已不在前十大名单里；
                  「近 8 期」亮格表示该期进入前十大，从左到右由旧到新；
                  「连续持有」下方细条是全历史持有区间，实色＝在册、底色缺口＝中途退出过，长度按季度数分配。
                </span>
              </div>
            </div>
          </>
        )}
      </div>
    </>
  )
}
