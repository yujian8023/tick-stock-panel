import { useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Layers3, RefreshCw } from 'lucide-react'
import { PageHeader } from '@/components/PageHeader'
import { StockPreviewDialog } from '@/components/StockPreviewDialog'
import {
  api,
  type IndustryChainCompanyRow,
  type IndustryChainEvidence,
  type IndustryChainNodeRow,
} from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'
import { fmtBigNum, priceColorClass } from '@/lib/format'

const CHAIN_ID = 'embodied'
const PAGE_SIZE = 30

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

const TIERS = [
  { key: 'up' as const, label: '上游 · 核心零部件', hint: '零部件决定性能与成本，国产化在验证' },
  { key: 'mid' as const, label: '中游 · 本体与系统', hint: '整机、运动控制与具身大模型' },
  { key: 'down' as const, label: '下游 · 应用场景', hint: '工业、物流、服务与特种作业' },
]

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

function NodeCard({
  node,
  active,
  onClick,
}: {
  node: IndustryChainNodeRow
  active: boolean
  onClick: () => void
}) {
  const stat = node.stats
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        'flex flex-col gap-2 rounded-lg border border-border bg-panel p-3 text-left transition hover:border-accent/50',
        active && 'border-accent/70 ring-1 ring-accent/40',
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <span className="text-sm font-medium">{node.name}</span>
        <span className="shrink-0 rounded border border-border px-1.5 py-0.5 text-[10px] text-muted">
          {LOCAL_TEXT[node.localization] ?? node.localization}
        </span>
      </div>
      <p className="line-clamp-2 text-[11px] leading-snug text-muted">{node.positioning}</p>
      <div className="grid grid-cols-3 gap-1 text-center">
        <div>
          <div className={cn('text-sm font-semibold tabular-nums', priceColorClass(stat.pct_chg_median))}>
            {pctText(stat.pct_chg_median)}
          </div>
          <div className="text-[10px] text-muted">今日中位</div>
        </div>
        <div>
          <div className={cn('text-sm font-semibold tabular-nums', priceColorClass(stat.pct_20d_median))}>
            {pctText(stat.pct_20d_median)}
          </div>
          <div className="text-[10px] text-muted">20日中位</div>
        </div>
        <div>
          <div className="text-sm font-semibold tabular-nums text-foreground">
            {stat.quoted_count}/{node.company_count}
          </div>
          <div className="text-[10px] text-muted">有行情/总数</div>
        </div>
      </div>
      <div className="flex items-center gap-2 text-[10px] text-muted">
        <span className="flex items-center gap-1">
          <span className="inline-block h-1.5 w-1.5 rounded-full bg-bull/70" />
          真料 {node.evidence_counts.solid}
        </span>
        <span>待验 {node.evidence_counts.pending}</span>
        <span>概念 {node.evidence_counts.concept}</span>
        {node.evidence_counts.reference > 0 && <span>参考 {node.evidence_counts.reference}</span>}
        {node.leaders.length > 0 && (
          <span className="ml-auto truncate">龙头 {node.leaders.slice(0, 2).join('、')}</span>
        )}
      </div>
    </button>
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
              <td className="max-w-[260px] truncate py-1.5 text-[11px] text-muted" title={row.evidence_ref}>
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

export function IndustryChainEmbodied() {
  const [nodeId, setNodeId] = useState<string | null>(null)
  const [evidence, setEvidence] = useState<IndustryChainEvidence | undefined>(undefined)
  const [sort, setSort] = useState<'pct_chg' | 'pct_20d' | 'amount'>('pct_chg')
  const [page, setPage] = useState(1)
  const [preview, setPreview] = useState<{ symbol: string; name: string } | null>(null)

  const board = useQuery({
    queryKey: QK.industryChainBoard(CHAIN_ID),
    queryFn: () => api.industryChainBoard(CHAIN_ID),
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
    queryKey: QK.industryChainCompanies(CHAIN_ID, JSON.stringify(params)),
    queryFn: () => api.industryChainCompanies(params, CHAIN_ID),
    staleTime: 30_000,
  })

  const summary = board.data?.summary
  const total = list.data?.total ?? 0
  const maxPage = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const activeNode = board.data?.nodes.find((n) => n.node_id === nodeId)

  const pickNode = (id: string) => {
    setNodeId((cur) => (cur === id ? null : id))
    setPage(1)
  }

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="产业链研究"
        subtitle={
          board.data
            ? `具身智能 · 人工主数据 v${board.data.chain.version} · 数据日 ${board.data.as_of ?? '无行情'} · ${summary?.company_count ?? 0} 个标的`
            : '具身智能产业链 · 加载中'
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

        {summary && (
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
            <span className="flex items-center gap-1 text-foreground">
              <Layers3 className="h-3.5 w-3.5" />
              {summary.node_count} 个环节
            </span>
            <span>标的 {summary.record_count} 条 / 去重 {summary.company_count}</span>
            <span>上市 {summary.listed_count}</span>
            <span className="text-bull">
              真料 {summary.solid_count}（{Math.round(summary.solid_ratio * 100)}%）
            </span>
            <span>待验 {summary.evidence_counts.pending}</span>
            <span>概念 {summary.evidence_counts.concept}</span>
            <span>参考 {summary.evidence_counts.reference}</span>
          </div>
        )}

        {board.data?.warning.map((w) => (
          <div key={w} className="rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-500">
            {w}
          </div>
        ))}

        {(board.data?.nodes ?? []).length > 0 &&
          TIERS.map((tier) => {
            const nodes = board.data!.nodes.filter((n) => n.tier === tier.key)
            if (nodes.length === 0) return null
            return (
              <section key={tier.key} className="space-y-2">
                <div className="flex items-baseline gap-2">
                  <h2 className="text-xs font-medium text-foreground">{tier.label}</h2>
                  <span className="text-[10px] text-muted">{tier.hint}</span>
                </div>
                <div className="grid grid-cols-2 gap-3 xl:grid-cols-3 2xl:grid-cols-4">
                  {nodes.map((node) => (
                    <NodeCard
                      key={node.node_id}
                      node={node}
                      active={node.node_id === nodeId}
                      onClick={() => pickNode(node.node_id)}
                    />
                  ))}
                </div>
              </section>
            )
          })}

        <section className="rounded-lg border border-border bg-panel">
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
