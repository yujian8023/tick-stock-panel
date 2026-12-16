import { Fragment, useMemo, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowDown, ArrowRight, ChevronRight, ClipboardCheck, Layers3, RefreshCw, Rows3 } from 'lucide-react'
import { PageHeader } from '@/components/PageHeader'
import { StockPreviewDialog } from '@/components/StockPreviewDialog'
import {
  api,
  type IndustryChainAuditBucket,
  type IndustryChainBoard,
  type IndustryChainCompanyRow,
  type IndustryChainEvidence,
  type IndustryChainNodeRow,
} from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'
import { fmtBigNum, priceColorClass } from '@/lib/format'

const CHAIN_ID = 'embodied'
const PAGE_SIZE = 30

const EVIDENCE_ORDER: IndustryChainEvidence[] = ['solid', 'pending', 'concept', 'reference']

const EVIDENCE_TEXT: Record<IndustryChainEvidence, string> = {
  solid: '真料',
  pending: '待验',
  concept: '概念',
  reference: '参考',
}

const EVIDENCE_CLASS: Record<IndustryChainEvidence, string> = {
  solid: 'border-bull/40 bg-bull/10 text-bull',
  pending: 'border-amber-500/40 bg-amber-500/10 text-amber-500',
  concept: 'border-border bg-surface text-muted',
  reference: 'border-border/60 bg-transparent text-muted',
}

const EVIDENCE_DOT: Record<IndustryChainEvidence, string> = {
  solid: 'bg-bull',
  pending: 'bg-amber-500',
  concept: 'bg-muted-foreground/60',
  reference: 'bg-border',
}

const EVIDENCE_HINT: Record<IndustryChainEvidence, string> = {
  solid: '主营里点得到相关业务',
  pending: '有这块业务，但未单独披露占比',
  concept: '主题相关，主营里还看不见',
  reference: '海外/未上市，只做位置参考',
}

const ROLE_TEXT: Record<string, string> = {
  leader: '龙头',
  member: '成分',
  related: '关联',
  reference: '参考',
}

const LOCAL_TEXT: Record<string, string> = {
  full: '国产成熟',
  partial: '国产替代中',
  overseas: '海外主导',
  early: '早期',
}

const SUBSTITUTION_TEXT: Record<string, string> = {
  done: '已完成替代',
  partial: '部分替代',
  early: '早期',
  blocked: '被卡住',
}

const SUBSTITUTION_CLASS: Record<string, string> = {
  done: 'border-bull/40 bg-bull/10 text-bull',
  partial: 'border-amber-500/40 bg-amber-500/10 text-amber-500',
  early: 'border-border bg-surface text-muted',
  blocked: 'border-bear/40 bg-bear/10 text-bear',
}

const TIERS: { key: 'up' | 'mid' | 'down'; num: string; label: string; hint: string; flow?: string }[] = [
  { key: 'up', num: '①', label: '上游 · 核心零部件', hint: '零部件决定性能与成本，国产化在验证', flow: '零部件供给本体' },
  { key: 'mid', num: '②', label: '中游 · 本体与系统', hint: '整机、运动控制与具身大模型', flow: '本体进入场景' },
  { key: 'down', num: '③', label: '下游 · 应用场景', hint: '工业、物流、服务与特种作业' },
]

const TIER_STYLE: Record<string, { text: string; bar: string; rail: string }> = {
  up: { text: 'text-sky-400', bar: 'bg-sky-500/80', rail: 'border-sky-500/25' },
  mid: { text: 'text-violet-400', bar: 'bg-violet-500/80', rail: 'border-violet-500/25' },
  down: { text: 'text-emerald-400', bar: 'bg-emerald-500/80', rail: 'border-emerald-500/25' },
}

const SORTS = [
  { key: 'pct_chg' as const, label: '今日' },
  { key: 'pct_20d' as const, label: '20日' },
  { key: 'amount' as const, label: '成交额' },
]

function pctText(v: number | null) {
  if (v == null || Number.isNaN(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}%`
}

function EvidenceBadge({ level }: { level: IndustryChainEvidence }) {
  return (
    <span className={cn('rounded border px-1.5 py-0.5 text-[10px] leading-none', EVIDENCE_CLASS[level])}>
      {EVIDENCE_TEXT[level]}
    </span>
  )
}

function NodeBox({
  node,
  active,
  onPick,
  onOpenCompany,
}: {
  node: IndustryChainNodeRow
  active: boolean
  onPick: () => void
  onOpenCompany: (c: { symbol: string; name: string }) => void
}) {
  const stat = node.stats
  const counts = node.evidence_counts
  return (
    <div
      className={cn(
        'flex w-[252px] shrink-0 flex-col rounded-lg border bg-panel p-2.5 transition',
        active ? 'border-accent/70 ring-1 ring-accent/40' : 'border-border hover:border-accent/40',
      )}
    >
      <button type="button" onClick={onPick} className="text-left">
        <div className="flex items-start justify-between gap-2">
          <span className="text-sm font-medium leading-tight">{node.name}</span>
          <span className="shrink-0 rounded border border-border px-1 py-0.5 text-[10px] leading-none text-muted">
            {LOCAL_TEXT[node.localization] ?? node.localization}
          </span>
        </div>
        <p className="mt-1 line-clamp-2 text-[11px] leading-snug text-muted">{node.positioning}</p>
      </button>

      <div className="mt-2 grid grid-cols-3 gap-1 rounded bg-surface/60 px-1.5 py-1 text-center">
        <div>
          <div className={cn('text-xs font-semibold tabular-nums', priceColorClass(stat.pct_chg_median))}>
            {pctText(stat.pct_chg_median)}
          </div>
          <div className="text-[9px] text-muted">今日中位</div>
        </div>
        <div>
          <div className={cn('text-xs font-semibold tabular-nums', priceColorClass(stat.pct_20d_median))}>
            {pctText(stat.pct_20d_median)}
          </div>
          <div className="text-[9px] text-muted">20日中位</div>
        </div>
        <div>
          <div className="text-xs font-semibold tabular-nums text-foreground">
            {stat.quoted_count}/{node.company_count}
          </div>
          <div className="text-[9px] text-muted">有行情</div>
        </div>
      </div>

      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted">
        {EVIDENCE_ORDER.filter((k) => counts[k] > 0).map((k) => (
          <span key={k} className="flex items-center gap-1">
            <span className={cn('h-1.5 w-1.5 rounded-full', EVIDENCE_DOT[k])} />
            {EVIDENCE_TEXT[k]} {counts[k]}
          </span>
        ))}
      </div>

      <div className="mt-1.5 min-h-[98px] space-y-px border-t border-border/60 pt-1.5">
        {node.top_companies.map((c) => (
          <button
            key={c.symbol}
            type="button"
            onClick={() => onOpenCompany(c)}
            className="flex w-full items-center gap-1.5 overflow-hidden rounded px-1 py-[3px] text-left text-[11px] hover:bg-surface"
            title={`${c.name} ${c.symbol} · ${ROLE_TEXT[c.role] ?? c.role} · ${EVIDENCE_TEXT[c.evidence]}`}
          >
            <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', EVIDENCE_DOT[c.evidence])} />
            <span className="min-w-0 flex-1 truncate text-foreground/90">{c.name}</span>
            {c.role === 'leader' && (
              <span className="shrink-0 rounded border border-accent/40 px-1 text-[9px] leading-4 text-accent">龙头</span>
            )}
            <span className="shrink-0 text-[9px] text-muted">{EVIDENCE_TEXT[c.evidence]}</span>
          </button>
        ))}
      </div>

      <button
        type="button"
        onClick={onPick}
        className="mt-1.5 flex items-center justify-between border-t border-border/60 pt-1.5 text-[10px] text-muted hover:text-accent"
      >
        <span>共 {node.company_count} 家 · 看公司池</span>
        <ArrowRight className="h-3 w-3" />
      </button>
    </div>
  )
}

function CompanyTable({
  rows,
  onOpen,
}: {
  rows: IndustryChainCompanyRow[]
  onOpen: (row: IndustryChainCompanyRow) => void
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[1040px] border-collapse text-xs">
        <thead>
          <tr className="border-b border-border text-left text-[11px] text-muted [&>th]:whitespace-nowrap">
            <th className="py-1.5 pr-2 font-normal">名称 / 代码</th>
            <th className="py-1.5 pr-2 font-normal">环节</th>
            <th className="py-1.5 pr-2 font-normal">角色</th>
            <th className="py-1.5 pr-2 font-normal">证据</th>
            <th className="py-1.5 pr-2 text-right font-normal">收盘</th>
            <th className="py-1.5 pr-2 text-right font-normal">今日</th>
            <th className="py-1.5 pr-2 text-right font-normal">5日</th>
            <th className="py-1.5 pr-2 text-right font-normal">20日</th>
            <th className="py-1.5 pr-2 text-right font-normal">20日均额</th>
            <th className="py-1.5 font-normal">证据来源</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr
              key={`${row.symbol}-${row.node_id}`}
              className="border-b border-border/50 hover:bg-surface/60 [&>td]:whitespace-nowrap"
            >
              <td className="py-1.5 pr-2">
                <button
                  type="button"
                  className="text-left text-accent hover:underline"
                  onClick={() => onOpen(row)}
                >
                  {row.name}
                </button>
                <span className="ml-2 text-[11px] text-muted">{row.symbol}</span>
              </td>
              <td className="py-1.5 pr-2 text-muted">{row.node_name}</td>
              <td className="py-1.5 pr-2">
                <span className={cn('text-[11px]', row.role === 'leader' ? 'text-foreground' : 'text-muted')}>
                  {ROLE_TEXT[row.role] ?? row.role}
                </span>
              </td>
              <td className="py-1.5 pr-2">
                <EvidenceBadge level={row.evidence} />
              </td>
              <td className={cn('py-1.5 pr-2 text-right tabular-nums', priceColorClass(row.pct_chg))}>
                {row.close == null ? '—' : row.close.toFixed(2)}
              </td>
              <td className={cn('py-1.5 pr-2 text-right tabular-nums', priceColorClass(row.pct_chg))}>
                {pctText(row.pct_chg)}
              </td>
              <td className={cn('py-1.5 pr-2 text-right tabular-nums', priceColorClass(row.pct_5d))}>
                {pctText(row.pct_5d)}
              </td>
              <td className={cn('py-1.5 pr-2 text-right tabular-nums', priceColorClass(row.pct_20d))}>
                {pctText(row.pct_20d)}
              </td>
              <td className="py-1.5 pr-2 text-right tabular-nums text-muted">{fmtBigNum(row.amount_avg20)}</td>
              <td className="max-w-[300px] truncate py-1.5 text-[11px] text-muted" title={row.evidence_ref}>
                {row.evidence_ref}
              </td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={10} className="py-8 text-center text-muted">
                没有匹配的标的，换个环节或证据等级试试
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

function BomView({
  board,
  nodeId,
  onPick,
  onOpenCompany,
}: {
  board: IndustryChainBoard
  nodeId: string | null
  onPick: (id: string) => void
  onOpenCompany: (c: { symbol: string; name: string }) => void
}) {
  const byId = new Map(board.nodes.map((n) => [n.node_id, n]))
  return (
    <div className="space-y-1.5">
      {board.bom_layers.map((layer, i) => {
        const nodes = layer.node_ids.map((id) => byId.get(id)).filter((n): n is IndustryChainNodeRow => Boolean(n))
        const companies = nodes.reduce((acc, n) => acc + n.company_count, 0)
        const quoted = nodes.reduce((acc, n) => acc + n.stats.quoted_count, 0)
        return (
          <Fragment key={layer.no}>
            <div className="rounded-lg border border-border bg-panel">
              <div className="flex flex-wrap items-baseline gap-2 border-b border-border px-3 py-1.5">
                <span className="rounded bg-surface px-1.5 py-0.5 text-[10px] leading-none text-muted">L{layer.no}</span>
                <span className="text-[13px] font-medium">{layer.name}</span>
                <span className="text-[11px] text-muted">{layer.note}</span>
                <span className="ml-auto text-[10px] text-muted">
                  {nodes.length} 个环节 · {companies} 条标的 · 有行情 {quoted}
                </span>
              </div>
              <div className="flex gap-1 overflow-x-auto p-2">
                {nodes.map((node, j) => (
                  <Fragment key={node.node_id}>
                    {j > 0 && (
                      <div className="flex shrink-0 items-center px-0.5">
                        <ChevronRight className="h-4 w-4 text-muted/40" />
                      </div>
                    )}
                    <NodeBox
                      node={node}
                      active={node.node_id === nodeId}
                      onPick={() => onPick(node.node_id)}
                      onOpenCompany={onOpenCompany}
                    />
                  </Fragment>
                ))}
              </div>
            </div>
            {i < board.bom_layers.length - 1 && (
              <div className="flex justify-center">
                <ArrowDown className="h-3 w-3 text-border" />
              </div>
            )}
          </Fragment>
        )
      })}
    </div>
  )
}

function AuditBar({
  buckets,
  activeKey,
  onToggle,
  onOpenCompany,
}: {
  buckets: IndustryChainAuditBucket[]
  activeKey: string | null
  onToggle: (key: string) => void
  onOpenCompany: (c: { symbol: string; name: string }) => void
}) {
  const active = buckets.find((b) => b.key === activeKey)
  return (
    <section className="rounded-lg border border-border bg-panel">
      <div className="flex flex-wrap items-center gap-2 px-3 py-2 text-[11px]">
        <ClipboardCheck className="h-3.5 w-3.5 text-muted" />
        <span className="text-foreground">口径审计</span>
        <span className="text-muted">点数字看是哪几条</span>
        <div className="ml-auto flex flex-wrap items-center gap-1">
          {buckets.map((b) => (
            <button
              key={b.key}
              type="button"
              onClick={() => onToggle(b.key)}
              className={cn(
                'rounded border px-1.5 py-0.5',
                activeKey === b.key ? 'border-accent/60 bg-accent/10 text-accent' : 'border-border text-muted hover:text-foreground',
                b.count === 0 && 'opacity-50',
              )}
            >
              {b.label} <span className="tabular-nums">{b.count}</span>
            </button>
          ))}
        </div>
      </div>
      {active && (
        <div className="border-t border-border px-3 py-2">
          <p className="text-[11px] text-muted">{active.hint}</p>
          <div className="mt-1.5 flex flex-wrap gap-1">
            {active.items.map((it) => (
              <button
                key={`${it.symbol}-${it.node_id}`}
                type="button"
                onClick={() => onOpenCompany(it)}
                title={it.evidence_ref ?? ''}
                className="flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-[10px] text-foreground/85 hover:border-accent/40"
              >
                {it.name}
                <span className="text-muted">{it.node_name}</span>
                <span className={cn('h-1 w-1 rounded-full', EVIDENCE_DOT[it.evidence])} />
              </button>
            ))}
            {active.count > active.items.length && (
              <span className="self-center text-[10px] text-muted">另有 {active.count - active.items.length} 条</span>
            )}
            {active.count === 0 && <span className="text-[10px] text-muted">这一类是空的</span>}
          </div>
        </div>
      )}
    </section>
  )
}

export function IndustryChainEmbodied() {
  const route = useParams<{ chainId?: string }>()
  const chainId = route.chainId ?? CHAIN_ID
  const [nodeId, setNodeId] = useState<string | null>(null)
  const [evidence, setEvidence] = useState<IndustryChainEvidence | undefined>(undefined)
  const [sort, setSort] = useState<'pct_chg' | 'pct_20d' | 'amount'>('pct_chg')
  const [page, setPage] = useState(1)
  const [preview, setPreview] = useState<{ symbol: string; name: string } | null>(null)
  const [view, setView] = useState<'tier' | 'bom'>('tier')
  const [auditKey, setAuditKey] = useState<string | null>(null)
  const poolRef = useRef<HTMLDivElement>(null)

  const board = useQuery({
    queryKey: QK.industryChainBoard(chainId),
    queryFn: () => api.industryChainBoard(chainId),
    staleTime: 60_000,
  })

  const audit = useQuery({
    queryKey: QK.industryChainAudit(chainId),
    queryFn: () => api.industryChainAudit(chainId),
    staleTime: 60_000,
  })

  const params = useMemo(
    () => ({
      node_id: nodeId ?? undefined,
      evidence,
      sort,
      order: 'desc' as const,
      page,
      size: PAGE_SIZE,
    }),
    [nodeId, evidence, sort, page],
  )

  const list = useQuery({
    queryKey: QK.industryChainCompanies(chainId, JSON.stringify(params)),
    queryFn: () => api.industryChainCompanies(params, chainId),
    staleTime: 30_000,
  })

  const summary = board.data?.summary
  const total = list.data?.total ?? 0
  const maxPage = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const activeNode = board.data?.nodes.find((n) => n.node_id === nodeId)

  const nodesByTier = useMemo(() => {
    const nodes = board.data?.nodes ?? []
    return {
      up: nodes.filter((n) => n.tier === 'up'),
      mid: nodes.filter((n) => n.tier === 'mid'),
      down: nodes.filter((n) => n.tier === 'down'),
    }
  }, [board.data])

  // 真实供应关系条数：只用主数据 edges，不推断
  const edgeCounts = useMemo(() => {
    const nodes = board.data?.nodes ?? []
    const tierOf = new Map(nodes.map((n) => [n.node_id, n.tier]))
    const counts: Record<string, number> = { 'up>mid': 0, 'mid>down': 0 }
    for (const e of board.data?.edges ?? []) {
      const a = tierOf.get(e.src)
      const b = tierOf.get(e.dst)
      if (a && b) counts[`${a}>${b}`] = (counts[`${a}>${b}`] ?? 0) + 1
    }
    return counts
  }, [board.data])

  const tierQuoted = (tier: 'up' | 'mid' | 'down') => {
    const nodes = nodesByTier[tier]
    return {
      nodes: nodes.length,
      quoted: nodes.reduce((acc, n) => acc + n.stats.quoted_count, 0),
      companies: nodes.reduce((acc, n) => acc + n.company_count, 0),
    }
  }

  const pickNode = (id: string, scroll = false) => {
    setNodeId((cur) => (cur === id ? null : id))
    setPage(1)
    if (scroll) {
      requestAnimationFrame(() => poolRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' }))
    }
  }

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="产业链研究"
        subtitle={
          board.data
            ? `${board.data.chain.name} · 人工主数据 v${board.data.chain.version} · 数据日 ${board.data.as_of ?? '无行情'} · ${summary?.company_count ?? 0} 个标的`
            : '产业链研究 · 加载中'
        }
        right={
          <button
            type="button"
            onClick={() => {
              void board.refetch()
              void list.refetch()
            }}
            className="flex items-center gap-1 rounded border border-border px-2 py-1 text-xs text-muted hover:text-foreground"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', (board.isFetching || list.isFetching) && 'animate-spin')} />
            刷新
          </button>
        }
      />

      <div className="flex-1 space-y-4 overflow-auto px-5 py-4">
        {board.isError && (
          <div className="rounded border border-bear/40 bg-bear/10 px-3 py-2 text-xs text-bear">
            看板加载失败：{(board.error as Error)?.message ?? '未知错误'}
          </div>
        )}

        {/* 概览 + 口径备忘 */}
        <section className="rounded-lg border border-border bg-panel">
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b border-border px-3 py-2 text-xs text-muted">
            <span className="flex items-center gap-1 text-foreground">
              <Layers3 className="h-3.5 w-3.5" />
              {summary?.node_count ?? 0} 个环节
            </span>
            <span>标的 {summary?.record_count ?? 0} 条 / 去重 {summary?.company_count ?? 0}</span>
            <span>上市 {summary?.listed_count ?? 0}</span>
            <span className="text-bull">
              真料 {summary?.solid_count ?? 0}（{Math.round((summary?.solid_ratio ?? 0) * 100)}%）
            </span>
            <span>待验 {summary?.evidence_counts.pending ?? 0}</span>
            <span>概念 {summary?.evidence_counts.concept ?? 0}</span>
            <span>参考 {summary?.evidence_counts.reference ?? 0}</span>
            <span className="ml-auto hidden text-[11px] sm:inline">
              7 类零部件 → 3 类本体系统 → 4 类落地场景
            </span>
          </div>

          <div className="grid gap-3 p-3 text-[11px] leading-relaxed text-muted md:grid-cols-3">
            <div>
              <div className="mb-1 text-xs font-medium text-foreground">证据四级怎么读</div>
              <ul className="space-y-0.5">
                {EVIDENCE_ORDER.map((k) => (
                  <li key={k} className="flex gap-1.5">
                    <span className={cn('mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full', EVIDENCE_DOT[k])} />
                    <span>
                      <span className="text-foreground/85">{EVIDENCE_TEXT[k]}</span>：{EVIDENCE_HINT[k]}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <div className="mb-1 text-xs font-medium text-foreground">本链口径</div>
              <p>
                环节与公司全部人工定义，不从市场概念板块取数；概念只用来查漏项。A 股逐条核过东财 F10
                主营构成，看得到对应业务才升真料。行情只取本地日线，海外与未上市实体不给涨幅。
              </p>
            </div>
            <div>
              <div className="mb-1 text-xs font-medium text-foreground">已知缺口</div>
              <p>
                参考级 {summary?.evidence_counts.reference ?? 0} 条无行情，固定排在表格末段；待验
                {' '}
                {summary?.evidence_counts.pending ?? 0} 条等公司公告补占比。季度更新放
                {' '}
                <code className="rounded bg-surface px-1 text-[10px]">DATA_DIR/industry_chains/embodied.json</code>
                ，不必重建镜像。
              </p>
            </div>
          </div>
        </section>

        {board.data?.warning.map((w) => (
          <div key={w} className="rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-500">
            {w}
          </div>
        ))}

        {audit.data && (
          <AuditBar
            buckets={audit.data.buckets}
            activeKey={auditKey}
            onToggle={(k) => setAuditKey((cur) => (cur === k ? null : k))}
            onOpenCompany={(c) => setPreview({ symbol: c.symbol, name: c.name })}
          />
        )}

        {/* 全景链路 */}
        <section className="space-y-3 rounded-lg border border-border bg-panel/40 p-3">
          <div className="flex flex-wrap items-start gap-2">
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-medium text-foreground">{board.data?.chain.name ?? '产业链'}全景链路</h2>
              <p className="mt-0.5 text-[11px] leading-relaxed text-muted">
                {view === 'tier'
                  ? '按工序分层 —— ①上游·核心零部件 → ②中游·本体与系统 → ③下游·应用场景。同层为并行环节，箭头只表示跨层供给方向。'
                  : '按单机 BOM 分层 —— 同一批公司换「装在一台机器上的位置」来排：感知 → 末端执行 → 关节核心件 → 关节总成 → 控制与算力 → 整机 → 场景。'}
                {' '}每个盒子是一个环节，盒内挂该环节的公司（圆点=证据等级，点名字看个股）。
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-1 rounded border border-border p-0.5">
              <button
                type="button"
                onClick={() => setView('tier')}
                className={cn(
                  'flex items-center gap-1 rounded px-2 py-1 text-[11px]',
                  view === 'tier' ? 'bg-accent/10 text-accent' : 'text-muted hover:text-foreground',
                )}
              >
                <Layers3 className="h-3.5 w-3.5" />
                三层全景
              </button>
              <button
                type="button"
                onClick={() => setView('bom')}
                className={cn(
                  'flex items-center gap-1 rounded px-2 py-1 text-[11px]',
                  view === 'bom' ? 'bg-accent/10 text-accent' : 'text-muted hover:text-foreground',
                )}
              >
                <Rows3 className="h-3.5 w-3.5" />
                单机 BOM
              </button>
            </div>
          </div>

          {/* 环节索引：快速切到要研究的环节 */}
          <div className="flex flex-wrap gap-1">
            {(['up', 'mid', 'down'] as const).map((tier) =>
              nodesByTier[tier].map((n) => {
                const active = n.node_id === nodeId
                return (
                  <button
                    key={n.node_id}
                    type="button"
                    onClick={() => pickNode(n.node_id, true)}
                    className={cn(
                      'flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] transition',
                      active
                        ? 'border-accent/60 bg-accent/10 text-accent'
                        : 'border-border text-muted hover:border-accent/40 hover:text-foreground',
                    )}
                  >
                    <span className={cn('h-1 w-1 rounded-full', TIER_STYLE[tier].bar)} />
                    {n.name}
                    <span className={cn('tabular-nums', priceColorClass(n.stats.pct_chg_median))}>
                      {pctText(n.stats.pct_chg_median)}
                    </span>
                  </button>
                )
              }),
            )}
          </div>

          {view === 'bom' && board.data ? (
            <BomView
              board={board.data}
              nodeId={nodeId}
              onPick={(id) => pickNode(id, true)}
              onOpenCompany={(c) => setPreview({ symbol: c.symbol, name: c.name })}
            />
          ) : (
            <>
          {TIERS.map((tier, idx) => {
            const nodes = nodesByTier[tier.key]
            if (nodes.length === 0) return null
            const style = TIER_STYLE[tier.key]
            const q = tierQuoted(tier.key)
            const nextTier = TIERS[idx + 1]
            const edgeKey = nextTier ? `${tier.key}>${nextTier.key}` : ''
            const edgeCount = nextTier ? (edgeCounts[edgeKey] ?? 0) : 0
            return (
              <Fragment key={tier.key}>
                <div>
                  <div className="mb-1.5 flex flex-wrap items-baseline gap-2">
                    <span
                      className={cn(
                        'flex h-4 w-4 items-center justify-center rounded text-[10px] font-semibold text-background',
                        style.bar,
                      )}
                    >
                      {tier.num}
                    </span>
                    <h3 className={cn('text-[13px] font-medium', style.text)}>{tier.label}</h3>
                    <span className="text-[11px] text-muted">{tier.hint}</span>
                    <span className="ml-auto text-[10px] text-muted">
                      {q.nodes} 个环节 · {q.companies} 条标的{q.nodes > 3 ? ' · 左右滑动' : ''}
                    </span>
                  </div>
                  <div className={cn('flex gap-1 overflow-x-auto border-l-2 pb-1 pl-2', style.rail)}>
                    {nodes.map((node, i) => (
                      <Fragment key={node.node_id}>
                        {i > 0 && (
                          <div className="flex shrink-0 items-center px-0.5">
                            <ChevronRight className="h-4 w-4 text-muted/40" />
                          </div>
                        )}
                        <NodeBox
                          node={node}
                          active={node.node_id === nodeId}
                          onPick={() => pickNode(node.node_id, true)}
                          onOpenCompany={(c) => setPreview({ symbol: c.symbol, name: c.name })}
                        />
                      </Fragment>
                    ))}
                  </div>
                </div>

                {nextTier && (
                  <div className="flex flex-col items-center gap-0.5 py-0.5 text-[10px] text-muted">
                    <div className="h-2.5 w-px bg-border" />
                    <ArrowDown className={cn('h-3.5 w-3.5', TIER_STYLE[nextTier.key].text)} />
                    <span>
                      {tier.flow} · {edgeCount} 条供应关系
                    </span>
                  </div>
                )}
              </Fragment>
            )
          })}
            </>
          )}
        </section>

        {/* 公司池 */}
        <section ref={poolRef} className="scroll-mt-2 rounded-lg border border-border bg-panel">
          <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
            <span className="text-xs font-medium">
              {activeNode ? `${activeNode.name} · 公司池` : '全部公司池'}
            </span>
            <span className="text-[11px] text-muted">共 {total} 条</span>
            {nodeId && (
              <button
                type="button"
                onClick={() => {
                  setNodeId(null)
                  setPage(1)
                }}
                className="rounded border border-border px-1.5 py-0.5 text-[10px] text-muted hover:text-foreground"
              >
                清除环节筛选
              </button>
            )}
            <div className="ml-auto flex items-center gap-1">
              {(['solid', 'pending', 'concept'] as const).map((level) => (
                <button
                  key={level}
                  type="button"
                  onClick={() => {
                    setEvidence((cur) => (cur === level ? undefined : level))
                    setPage(1)
                  }}
                  className={cn(
                    'rounded border px-1.5 py-0.5 text-[10px]',
                    evidence === level ? EVIDENCE_CLASS[level] : 'border-border text-muted hover:text-foreground',
                  )}
                >
                  {EVIDENCE_TEXT[level]}
                </button>
              ))}
              <span className="mx-1 h-3 w-px bg-border" />
              {SORTS.map((s) => (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => {
                    setSort(s.key)
                    setPage(1)
                  }}
                  className={cn(
                    'rounded border px-1.5 py-0.5 text-[10px]',
                    sort === s.key ? 'border-accent/60 bg-accent/10 text-accent' : 'border-border text-muted hover:text-foreground',
                  )}
                >
                  {s.label}
                </button>
              ))}
            </div>
          </div>

          {activeNode && (activeNode.moat || activeNode.substitution || activeNode.verify) && (
            <div className="grid gap-2 border-b border-border bg-surface/30 px-3 py-2 text-[11px] md:grid-cols-3">
              <div>
                <div className="mb-0.5 flex items-center gap-1 text-[10px] text-muted">
                  卡点
                  {board.data?.chain.draft_fields?.includes('moat') && (
                    <span className="rounded border border-amber-500/40 px-1 text-[9px] text-amber-500">待校</span>
                  )}
                </div>
                <p className="leading-relaxed text-foreground/85">{activeNode.moat ?? '—'}</p>
              </div>
              <div>
                <div className="mb-0.5 flex items-center gap-1 text-[10px] text-muted">
                  替代阶段
                  {activeNode.substitution && (
                    <span
                      className={cn(
                        'rounded border px-1 text-[9px]',
                        SUBSTITUTION_CLASS[activeNode.substitution.stage] ?? 'border-border text-muted',
                      )}
                    >
                      {SUBSTITUTION_TEXT[activeNode.substitution.stage] ?? activeNode.substitution.stage}
                    </span>
                  )}
                </div>
                <p className="leading-relaxed text-foreground/85">{activeNode.substitution?.note ?? '—'}</p>
              </div>
              <div>
                <div className="mb-0.5 flex items-center gap-1 text-[10px] text-muted">
                  怎么验证
                  {board.data?.chain.draft_fields?.includes('verify') && (
                    <span className="rounded border border-amber-500/40 px-1 text-[9px] text-amber-500">待校</span>
                  )}
                </div>
                <p className="leading-relaxed text-foreground/85">{activeNode.verify ?? '—'}</p>
              </div>
            </div>
          )}

          {list.isLoading ? (
            <div className="py-10 text-center text-xs text-muted">加载中…</div>
          ) : (
            <CompanyTable rows={list.data?.items ?? []} onOpen={(row) => setPreview({ symbol: row.symbol, name: row.name })} />
          )}

          <div className="flex items-center justify-between border-t border-border px-3 py-2 text-[11px] text-muted">
            <span>
              第 {page}/{maxPage} 页
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="rounded border border-border px-2 py-0.5 disabled:opacity-40"
              >
                上一页
              </button>
              <button
                type="button"
                disabled={page >= maxPage}
                onClick={() => setPage((p) => Math.min(maxPage, p + 1))}
                className="rounded border border-border px-2 py-0.5 disabled:opacity-40"
              >
                下一页
              </button>
            </div>
          </div>
        </section>

        <p className="pb-2 text-[10px] leading-relaxed text-muted">
          {board.data?.disclaimer ??
            '环节划分为人工维护的研究框架，证据等级来自公开披露的主营构成；不构成投资建议。'}
        </p>
      </div>

      <StockPreviewDialog
        symbol={preview?.symbol ?? null}
        name={preview?.name}
        onClose={() => setPreview(null)}
      />
    </div>
  )
}
