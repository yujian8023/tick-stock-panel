import { Fragment, useMemo, useState } from 'react'
import { useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowDown, ArrowRight, ChevronRight, ClipboardCheck, Filter, Layers3, RefreshCw, Rows3, X } from 'lucide-react'
import { PageHeader } from '@/components/PageHeader'
import { StockPreviewDialog } from '@/components/StockPreviewDialog'
import {
  api,
  type IndustryChainAuditBucket,
  type IndustryChainBoard,
  type IndustryChainBands,
  type IndustryChainBodyPart,
  type IndustryChainCompanyBrief,
  type IndustryChainCompanyRow,
  type IndustryChainEvidence,
  type IndustryChainNodeRow,
  type IndustryChainSangaoTier,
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

const TIER_STYLE: Record<string, { label: string; text: string; bar: string; rail: string }> = {
  up: { label: '核心零部件与底座', text: 'text-sky-400', bar: 'bg-sky-500/80', rail: 'border-sky-500/25' },
  mid: { label: '系统与集成', text: 'text-violet-400', bar: 'bg-violet-500/80', rail: 'border-violet-500/25' },
  down: { label: '应用与运营', text: 'text-emerald-400', bar: 'bg-emerald-500/80', rail: 'border-emerald-500/25' },
}

const SANGAO_TEXT: Record<IndustryChainSangaoTier, string> = {
  true3: '真三高',
  quasi2: '准三高',
  single1: '单项',
  fail0: '不及格',
  none: '无财务',
}

const SANGAO_CLASS: Record<IndustryChainSangaoTier, string> = {
  true3: 'border-bull/50 bg-bull/10 text-bull',
  quasi2: 'border-amber-500/40 bg-amber-500/10 text-amber-500',
  single1: 'border-sky-500/40 bg-sky-500/10 text-sky-400',
  fail0: 'border-border bg-surface text-muted',
  none: 'border-dashed border-border/70 text-muted/70',
}

const SANGAO_DOT: Record<IndustryChainSangaoTier, string> = {
  true3: 'bg-bull',
  quasi2: 'bg-amber-500',
  single1: 'bg-sky-500',
  fail0: 'bg-muted-foreground/50',
  none: 'bg-border',
}

const SANGAO_INK: Record<IndustryChainSangaoTier, string> = {
  true3: 'text-bull',
  quasi2: 'text-amber-500',
  single1: 'text-sky-400',
  fail0: 'text-muted-foreground',
  none: 'text-border',
}

const PENDING_REASON_TEXT: Record<string, string> = {
  no_disclosure: 'F10 缺主营',
  low_share: '占比<15%',
  generic: '无本环节业务',
  data_error: '占比异常',
  dimension_missing: '无产品拆分',
  moved: '待复核',
}

const SCOPE_TEXT: Record<string, string> = {
  na: '不适用',
  partial: '仅参考',
}

const SORTS = [
  { key: 'sangao' as const, label: '三高' },
  { key: 'gross_margin' as const, label: '毛利' },
  { key: 'revenue_yoy' as const, label: '增速' },
]

const QUOTE_SORTS = [
  { key: 'pct_chg' as const, label: '今日' },
  { key: 'pct_20d' as const, label: '20日' },
  { key: 'amount' as const, label: '成交额' },
]

type SortKey = (typeof SORTS)[number]['key'] | (typeof QUOTE_SORTS)[number]['key']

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

type NoQuoteCompany = { market?: string | null; model_group?: string | null }

// 无行情不等于未上市：港股/美股/日韩台欧标的只是本系统没有 A 股行情。
// 只有大模型节点里的基础模型实验室才是真正未上市，单独标注；其他 UNLISTED 可能是已退市/被收购。
function noQuoteLabel(c: NoQuoteCompany) {
  if (c.model_group === 'frontier_cn' || c.model_group === 'frontier_global') return '未上市/参考'
  if (c.market && c.market !== 'A' && c.market !== 'UNLISTED') return '境外上市/参考'
  return '无行情/参考'
}

function noQuoteTitle(c: NoQuoteCompany) {
  if (c.model_group === 'frontier_cn' || c.model_group === 'frontier_global') {
    return '未上市，无行情，仅作产业参考'
  }
  if (c.market && c.market !== 'A' && c.market !== 'UNLISTED') {
    return '境外上市，本系统无 A 股行情，仅作产业参考'
  }
  return '无行情（未上市/已退市），仅作产业参考'
}

function CompanyBriefRow({
  company,
  onOpen,
  grouped = false,
}: {
  company: IndustryChainCompanyBrief
  onOpen: (c: IndustryChainCompanyBrief) => void
  grouped?: boolean
}) {
  const clickable = company.has_quote !== false
  const title = [
    `${company.name} ${company.symbol}`,
    company.model_name,
    ROLE_TEXT[company.role] ?? company.role,
    EVIDENCE_HINT[company.evidence],
    clickable ? '' : noQuoteTitle(company),
  ].filter(Boolean).join(' · ')
  return (
    <button
      type="button"
      disabled={!clickable}
      onClick={() => onOpen(company)}
      title={title}
      className={cn(
        'flex w-full items-center gap-1.5 overflow-hidden rounded px-1 py-[3px] text-left text-[11px]',
        clickable ? 'hover:bg-surface' : 'cursor-default opacity-80',
      )}
    >
      <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', EVIDENCE_DOT[company.evidence])} />
      <span className="min-w-0 flex-1 truncate text-foreground/90">{company.name}</span>
      {company.role === 'leader' && (
        <span className="shrink-0 rounded border border-accent/40 px-1 text-[9px] leading-4 text-accent">龙头</span>
      )}
      {!grouped || company.evidence !== 'reference' ? (
        <span className="shrink-0 text-[9px] text-muted">{EVIDENCE_TEXT[company.evidence]}</span>
      ) : null}
    </button>
  )
}

function NodeBox({
  node,
  active,
  onPick,
  onShowPool,
  onOpenCompany,
}: {
  node: IndustryChainNodeRow
  active: boolean
  onPick: () => void
  onShowPool: () => void
  onOpenCompany: (c: IndustryChainCompanyBrief) => void
}) {
  const counts = node.evidence_counts
  const scope = node.sangao_scope ?? 'full'
  const scopeNa = scope === 'na'
  const hasGroups = Boolean(node.top_groups?.length)
  const memberCount = Math.max(node.company_count - (counts.reference ?? 0), 0)
  return (
    <div
      className={cn(
        'flex shrink-0 flex-col rounded-lg border bg-panel p-2.5 transition',
        hasGroups ? 'w-[360px]' : 'w-[252px]',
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
          <div className={cn('text-xs font-semibold tabular-nums', scopeNa ? 'text-muted/50' : 'text-bull')}>
            {scopeNa ? '—' : node.sangao.tiers.true3}
          </div>
          <div className="text-[9px] text-muted">真三高</div>
        </div>
        <div>
          <div className={cn('text-xs font-semibold tabular-nums', scopeNa ? 'text-muted/50' : 'text-amber-500')}>
            {scopeNa ? '—' : node.sangao.tiers.quasi2}
          </div>
          <div className="text-[9px] text-muted">准三高</div>
        </div>
        <div>
          <div className="text-xs font-semibold tabular-nums text-foreground">
            {node.sangao.with_financials}/{Math.max(node.company_count - (counts.reference ?? 0), 0)}
          </div>
          <div className="text-[9px] text-muted">有财务 · A 股</div>
        </div>
      </div>

      {scope !== 'full' && node.sangao_note && (
        <div className="mt-1 flex items-start gap-1 text-[9px] leading-snug text-muted/70">
          <span className="shrink-0 rounded border border-border/70 px-1 leading-4">{SCOPE_TEXT[scope] ?? scope}</span>
          <span className="min-w-0">{node.sangao_note}</span>
        </div>
      )}

      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10px] text-muted">
        {EVIDENCE_ORDER.filter((k) => counts[k] > 0).map((k) => (
          <span key={k} className="flex items-center gap-1">
            <span className={cn('h-1.5 w-1.5 rounded-full', EVIDENCE_DOT[k])} />
            {EVIDENCE_TEXT[k]} {counts[k]}
          </span>
        ))}
      </div>

      {hasGroups ? (
        <div className={cn(
          'mt-1.5 grid grid-cols-2 gap-x-2 gap-y-1.5 border-t border-border/60 pt-1.5',
          (node.top_groups?.length ?? 0) % 2 === 1 && '[&>*:last-child]:col-span-2',
        )}>
          {node.top_groups?.map((group) => (
            <div key={group.key} className="min-w-0 rounded bg-surface/40 px-1 py-0.5">
              <div className="flex items-center gap-1 text-[9px] leading-4 text-muted">
                <span className="truncate">{group.label}</span>
                <span className="ml-auto tabular-nums">{group.count}</span>
              </div>
              {group.items.map((c) => (
                <CompanyBriefRow key={c.symbol} company={c} onOpen={onOpenCompany} grouped />
              ))}
              {group.count > group.items.length && (
                <div className="px-1 text-[9px] leading-4 text-muted/60">
                  另有 {group.count - group.items.length} 家，见公司池
                </div>
              )}
            </div>
          ))}
        </div>
      ) : (
        <div className="mt-1.5 min-h-[98px] space-y-px border-t border-border/60 pt-1.5">
          {node.top_companies.map((c) => (
            <CompanyBriefRow key={c.symbol} company={c} onOpen={onOpenCompany} />
          ))}
        </div>
      )}

      <button
        type="button"
        onClick={onShowPool}
        className="mt-1.5 flex items-center justify-between border-t border-border/60 pt-1.5 text-[10px] text-muted hover:text-accent"
      >
        <span>
          共 {hasGroups ? node.company_count : memberCount} 家 · 看公司池
          {hasGroups ? (
            <span className="ml-1 text-muted/60">（成员 {memberCount} · 参考 {counts.reference ?? 0}）</span>
          ) : (
            (counts.reference ?? 0) > 0 && (
              <span className="ml-1 text-muted/60">（另海外参考 {counts.reference}）</span>
            )
          )}
        </span>
        <ArrowRight className="h-3 w-3" />
      </button>
    </div>
  )
}

function PoolDrawer({
  open,
  onClose,
  activeNode,
  draftFields,
  rows,
  loading,
  total,
  page,
  maxPage,
  onPage,
  evidence,
  onEvidence,
  sort,
  onSort,
  showQuote,
  onShowQuote,
  group,
  onGroup,
  includeRef,
  onIncludeRef,
  onOpenCompany,
  onClearNode,
}: {
  open: boolean
  onClose: () => void
  activeNode?: IndustryChainNodeRow
  draftFields?: string[]
  rows: IndustryChainCompanyRow[]
  loading: boolean
  total: number
  page: number
  maxPage: number
  onPage: (next: number) => void
  evidence?: IndustryChainEvidence
  onEvidence: (level: IndustryChainEvidence) => void
  sort: SortKey
  onSort: (key: SortKey) => void
  showQuote: boolean
  onShowQuote: () => void
  group: 'node' | 'symbol'
  onGroup: (next: 'node' | 'symbol') => void
  includeRef: boolean
  onIncludeRef: (next: boolean) => void
  onOpenCompany: (c: { symbol: string; name: string; has_quote?: boolean }) => void
  onClearNode: () => void
}) {
  const [showCaliber, setShowCaliber] = useState(false)
  const [collapsed, setCollapsed] = useState(false)
  if (!open) return null
  const hasCaliber = Boolean(activeNode && (activeNode.moat || activeNode.substitution || activeNode.verify))
  if (collapsed) {
    return (
      <button
        type="button"
        onClick={() => setCollapsed(false)}
        title="展开公司池"
        aria-label="展开公司池"
        className="fixed right-3 top-14 z-30 flex w-11 flex-col items-center gap-1.5 rounded-xl border border-border bg-surface px-1 py-2 shadow-2xl transition hover:border-accent/60 hover:bg-accent/5"
      >
        <ChevronRight className="h-3.5 w-3.5 rotate-180 text-muted" />
        <span
          className="mt-0.5 text-[10px] leading-none tracking-[0.08em] text-muted"
          style={{ writingMode: 'vertical-rl' }}
        >
          公司池
        </span>
        <span className="text-[11px] font-semibold leading-none text-accent tabular-nums">{total}</span>
        {activeNode && (
          <span
            className="mt-1 max-h-[180px] overflow-hidden text-[10px] leading-relaxed text-muted/80"
            style={{ writingMode: 'vertical-rl' }}
          >
            {activeNode.name}
          </span>
        )}
      </button>
    )
  }
  return (
    <aside className="fixed bottom-3 right-3 top-14 z-30 flex w-[452px] flex-col overflow-hidden rounded-xl border border-border bg-surface shadow-2xl">
      <div className="flex items-center gap-2 border-b border-border px-3 py-2">
        <Layers3 className="h-3.5 w-3.5 text-accent" />
        <span className="truncate text-xs font-medium">
          {activeNode ? `${activeNode.name} · 公司池` : '全部公司池'}
        </span>
        <span className="shrink-0 text-[11px] text-muted">共 {total} 条</span>
        {activeNode && (
          <button
            type="button"
            onClick={onClearNode}
            className="shrink-0 rounded border border-border px-1.5 py-0.5 text-[10px] text-muted hover:text-foreground"
          >
            看全链
          </button>
        )}
        <button
          type="button"
          onClick={() => setCollapsed(true)}
          className="ml-auto shrink-0 rounded border border-border p-0.5 text-muted hover:text-foreground"
          aria-label="收起公司池"
          title="收起为窄条，方便看全页表格"
        >
          <ChevronRight className="h-3 w-3" />
        </button>
        <button
          type="button"
          onClick={onClose}
          className="shrink-0 rounded border border-border p-0.5 text-muted hover:text-foreground"
          aria-label="关闭公司池"
        >
          <X className="h-3 w-3" />
        </button>
      </div>

      <div className="flex flex-wrap items-center gap-1 border-b border-border px-3 py-1.5">
        {(['solid', 'pending', 'concept'] as const).map((level) => (
          <button
            key={level}
            type="button"
            onClick={() => onEvidence(level)}
            className={cn(
              'rounded border px-1.5 py-0.5 text-[10px]',
              evidence === level ? EVIDENCE_CLASS[level] : 'border-border text-muted hover:text-foreground',
            )}
          >
            {EVIDENCE_TEXT[level]}
          </button>
        ))}
        <span className="mx-0.5 h-3 w-px bg-border" />
        {[...SORTS, ...(showQuote ? QUOTE_SORTS : [])].map((s) => (
          <button
            key={s.key}
            type="button"
            onClick={() => onSort(s.key)}
            className={cn(
              'rounded border px-1.5 py-0.5 text-[10px]',
              sort === s.key ? 'border-accent/60 bg-accent/10 text-accent' : 'border-border text-muted hover:text-foreground',
            )}
          >
            {s.label}
          </button>
        ))}
        <button
          type="button"
          onClick={onShowQuote}
          className={cn(
            'rounded border px-1.5 py-0.5 text-[10px]',
            showQuote ? 'border-border text-muted' : 'border-border/60 text-muted/70 hover:text-foreground',
          )}
          title="产业研究默认不按涨跌组织，需要对照价格时再打开"
        >
          {showQuote ? '隐藏行情' : '显示行情'}
        </button>
        <button
          type="button"
          onClick={() => onGroup(group === 'symbol' ? 'node' : 'symbol')}
          title="把同一只股票在多个环节的归属合并成一行，行数按去重标的计"
          className={cn(
            'rounded border px-1.5 py-0.5 text-[10px]',
            group === 'symbol'
              ? 'border-accent/60 bg-accent/10 text-accent'
              : 'border-border text-muted hover:text-foreground',
          )}
        >
          按标的合并
        </button>
        <button
          type="button"
          onClick={() => onIncludeRef(!includeRef)}
          title="海外/未上市标的只做位置参考、无行情无财务，默认不混进 A 股口径"
          className={cn(
            'rounded border px-1.5 py-0.5 text-[10px]',
            includeRef
              ? 'border-accent/60 bg-accent/10 text-accent'
              : 'border-border/60 text-muted/70 hover:text-foreground',
          )}
        >
          {includeRef ? '含海外' : '仅 A 股'}
        </button>
        {hasCaliber && (
          <button
            type="button"
            onClick={() => setShowCaliber((v) => !v)}
            className="ml-auto rounded border border-border px-1.5 py-0.5 text-[10px] text-muted hover:text-foreground"
          >
            研究口径 {showCaliber ? '▲' : '▼'}
          </button>
        )}
      </div>

      {showCaliber && activeNode && (
        <div className="space-y-1.5 border-b border-border bg-base/40 px-3 py-2 text-[10px] leading-relaxed">
          <div>
            <span className="mr-1 text-muted">卡点</span>
            {draftFields?.includes('moat') && <span className="mr-1 text-amber-500">待校</span>}
            <span className="text-foreground/85">{activeNode.moat ?? '—'}</span>
          </div>
          <div>
            <span className="mr-1 text-muted">替代阶段</span>
            {activeNode.substitution && (
              <span
                className={cn(
                  'mr-1 rounded border px-1 text-[9px]',
                  SUBSTITUTION_CLASS[activeNode.substitution.stage] ?? 'border-border text-muted',
                )}
              >
                {SUBSTITUTION_TEXT[activeNode.substitution.stage] ?? activeNode.substitution.stage}
              </span>
            )}
            <span className="text-foreground/85">{activeNode.substitution?.note ?? '—'}</span>
          </div>
          <div>
            <span className="mr-1 text-muted">怎么验证</span>
            {draftFields?.includes('verify') && <span className="mr-1 text-amber-500">待校</span>}
            <span className="text-foreground/85">{activeNode.verify ?? '—'}</span>
          </div>
        </div>
      )}

      {loading ? (
        <div className="flex-1 py-10 text-center text-xs text-muted">加载中…</div>
      ) : (
        <CompanyTable
          rows={rows}
          showQuote={showQuote}
          compact
          showNode={!activeNode}
          onOpen={(row) => onOpenCompany({ symbol: row.symbol, name: row.name })}
        />
      )}

      <div className="flex items-center justify-between border-t border-border px-3 py-1.5 text-[11px] text-muted">
        <span>
          第 {page}/{maxPage} 页
        </span>
        <div className="flex gap-2">
          <button
            type="button"
            disabled={page <= 1}
            onClick={() => onPage(Math.max(1, page - 1))}
            className="rounded border border-border px-2 py-0.5 disabled:opacity-40"
          >
            上一页
          </button>
          <button
            type="button"
            disabled={page >= maxPage}
            onClick={() => onPage(Math.min(maxPage, page + 1))}
            className="rounded border border-border px-2 py-0.5 disabled:opacity-40"
          >
            下一页
          </button>
        </div>
      </div>
    </aside>
  )
}

function CompanyTable({
  rows,
  onOpen,
  showQuote,
  showNode = true,
  compact = false,
}: {
  rows: IndustryChainCompanyRow[]
  onOpen: (row: IndustryChainCompanyRow) => void
  showQuote: boolean
  showNode?: boolean
  compact?: boolean
}) {
  return (
    <div className={cn('overflow-auto', compact ? 'flex-1' : 'max-h-[320px]')}>
      <table
        className={cn(
          'w-full border-collapse text-xs',
          compact ? 'min-w-[430px]' : 'min-w-[860px]',
          // 首列留内间距，避免抽屉里文字贴边
          '[&>thead>tr>th:first-child]:pl-3 [&>tbody>tr>td:first-child]:pl-3',
          '[&>thead>tr>th:last-child]:pr-3 [&>tbody>tr>td:last-child]:pr-3',
        )}
      >
        <thead>
          <tr className="sticky top-0 z-10 border-b border-border bg-surface text-left text-[11px] text-muted [&>th]:whitespace-nowrap">
            <th className="py-1.5 pr-2 font-normal">名称 / 代码</th>
            {showNode && <th className="py-1.5 pr-2 font-normal">环节</th>}
            <th className="py-1.5 pr-2 font-normal">角色</th>
            <th className="py-1.5 pr-2 font-normal">证据</th>
            <th className="py-1.5 pr-2 font-normal">三高</th>
            {showQuote && (
              <>
                <th className="py-1.5 pr-2 text-right font-normal">收盘</th>
                <th className="py-1.5 pr-2 text-right font-normal">今日</th>
                <th className="py-1.5 pr-2 text-right font-normal">5日</th>
                <th className="py-1.5 pr-2 text-right font-normal">20日</th>
                <th className="py-1.5 pr-2 text-right font-normal">20日均额</th>
              </>
            )}
            {!compact && <th className="py-1.5 font-normal">证据来源</th>}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const sg = row.sangao
            const sgTitle = sg
              ? [
                  `毛利 ${sg.metrics.gross_margin ?? '—'}%`,
                  `净利 ${sg.metrics.net_margin ?? '—'}%`,
                  `增速 ${sg.metrics.revenue_yoy ?? '—'}%`,
                  sg.period ? `报告期 ${sg.period}` : '',
                  sg.gaps.length ? `缺口：${sg.gaps.join('、')}` : '',
                ]
                  .filter(Boolean)
                  .join(' · ')
              : undefined
            return (
              <tr
                key={`${row.symbol}-${row.node_id}-${row.node_count ?? 1}`}
                className="border-b border-border/50 hover:bg-surface/60 [&>td]:whitespace-nowrap"
              >
                <td className="py-1.5 pr-2">
                  <button
                    type="button"
                    disabled={row.has_quote === false}
                    className={cn(
                      'text-left',
                      row.has_quote === false ? 'cursor-default text-foreground/80' : 'text-accent hover:underline',
                    )}
                    onClick={() => onOpen(row)}
                    title={row.has_quote === false ? noQuoteTitle(row) : `${row.name} ${row.symbol}`}
                  >
                    {row.name}
                  </button>
                  <span className="ml-2 text-[11px] text-muted">{row.symbol}</span>
                  {row.has_quote === false && (
                    <span className="ml-1.5 rounded border border-border/70 px-1 py-0.5 text-[9px] leading-none text-muted">
                      {noQuoteLabel(row)}
                    </span>
                  )}
                  {(row.node_count ?? 1) > 1 && (
                    <span className="ml-1.5 rounded bg-accent/10 px-1 py-0.5 text-[9px] leading-none text-accent">
                      {row.node_count} 环节
                    </span>
                  )}
                </td>
                {showNode && (
                  <td className="py-1.5 pr-2 text-muted">
                    {row.nodes && row.nodes.length > 1 ? (
                      <span className="flex flex-wrap items-center gap-1">
                        {row.nodes.slice(0, 2).map((m) => (
                          <span key={m.node_id} className="rounded border border-border/70 px-1 text-[10px] leading-tight">
                            {m.node_name}
                          </span>
                        ))}
                        {row.nodes.length > 2 && (
                          <span
                            className="text-[10px]"
                            title={row.nodes.map((m) => m.node_name ?? '').join(' / ')}
                          >
                            +{row.nodes.length - 2}
                          </span>
                        )}
                      </span>
                    ) : (
                      row.node_name
                    )}
                  </td>
                )}
                <td className="py-1.5 pr-2">
                  <span className={cn('text-[11px]', row.role === 'leader' ? 'text-foreground' : 'text-muted')}>
                    {ROLE_TEXT[row.role] ?? row.role}
                  </span>
                </td>
                <td className="py-1.5 pr-2">
                  <EvidenceBadge level={row.evidence} />
                  {row.evidence_mixed && (
                    <span
                      className="ml-1 text-[9px] text-amber-500"
                      title={row.nodes?.map((m) => `${m.node_name}：${EVIDENCE_TEXT[m.evidence]}`).join('\n')}
                    >
                      多档
                    </span>
                  )}
                  {row.evidence === 'pending' && row.pending_reason && PENDING_REASON_TEXT[row.pending_reason] && (
                    <span
                      className="ml-1 text-[9px] text-muted/70"
                      title={`待验原因：${PENDING_REASON_TEXT[row.pending_reason]}｜${row.evidence_ref ?? ''}`}
                    >
                      {PENDING_REASON_TEXT[row.pending_reason]}
                    </span>
                  )}
                </td>
                <td className="py-1.5 pr-2">
                  <span
                    className={cn(
                      'rounded border px-1 py-0.5 text-[10px]',
                      SANGAO_CLASS[(sg?.tier ?? 'none') as IndustryChainSangaoTier],
                    )}
                    title={sgTitle}
                  >
                    {sg?.label ?? '无财务'}
                  </span>
                </td>
                {showQuote && (
                  <>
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
                  </>
                )}
                {!compact && (
                  <td className="max-w-[300px] truncate py-1.5 text-[11px] text-muted" title={row.evidence_ref}>
                    {row.evidence_ref}
                  </td>
                )}
              </tr>
            )
          })}
          {rows.length === 0 && (
            <tr>
              <td colSpan={(showNode ? 1 : 0) + (compact ? 4 : 5) + (showQuote ? 5 : 0)} className="py-8 text-center text-muted">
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
  onShowPool,
  onOpenCompany,
}: {
  board: IndustryChainBoard
  nodeId: string | null
  onPick: (id: string) => void
  onShowPool: (id: string) => void
  onOpenCompany: (c: { symbol: string; name: string; has_quote?: boolean }) => void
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
                      onShowPool={() => onShowPool(node.node_id)}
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

function SangaoTable({
  nodes,
  onPick,
}: {
  nodes: IndustryChainNodeRow[]
  onPick: (id: string) => void
}) {
  const rows = [...nodes].sort(
    (a, b) =>
      b.sangao.tiers.true3 - a.sangao.tiers.true3 ||
      b.sangao.tiers.quasi2 - a.sangao.tiers.quasi2 ||
      b.sangao.with_financials - a.sangao.with_financials,
  )
  return (
    <section className="rounded-lg border border-border bg-panel">
      <div className="flex flex-wrap items-baseline gap-2 border-b border-border px-3 py-2">
        <span className="text-xs font-medium text-foreground">环节三高排序</span>
        <span className="text-[10px] text-muted">
          毛利 ≥50% · 净利 ≥25% · 营收增速 ≥20%（最新报告期）；只统计有财务数据的标的
        </span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[620px] border-collapse text-[11px]">
          <thead>
            <tr className="border-b border-border text-left text-[10px] text-muted [&>th]:whitespace-nowrap">
              <th className="py-1.5 pl-3 pr-2 font-normal">环节</th>
              <th className="py-1.5 pr-2 text-right font-normal">真三高</th>
              <th className="py-1.5 pr-2 text-right font-normal">准三高</th>
              <th className="py-1.5 pr-2 text-right font-normal">毛利过线</th>
              <th className="py-1.5 pr-2 text-right font-normal">净利过线</th>
              <th className="py-1.5 pr-2 text-right font-normal">增速过线</th>
              <th className="py-1.5 pr-3 text-right font-normal">有财务 / 全部</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((node) => (
              <tr key={node.node_id} className="border-b border-border/40 hover:bg-surface/60">
                <td className="py-1.5 pl-3 pr-2">
                  <button
                    type="button"
                    className="text-accent hover:underline"
                    onClick={() => onPick(node.node_id)}
                  >
                    {node.name}
                  </button>
                  {node.sangao_scope === 'na' && (
                    <span
                      className="ml-1.5 rounded border border-border/70 px-1 text-[9px] leading-4 text-muted/70"
                      title={node.sangao_note ?? undefined}
                    >
                      不适用
                    </span>
                  )}
                  {node.sangao_scope === 'partial' && (
                    <span
                      className="ml-1.5 rounded border border-border/70 px-1 text-[9px] leading-4 text-muted/70"
                      title={node.sangao_note ?? undefined}
                    >
                      仅参考
                    </span>
                  )}
                </td>
                <td className="py-1.5 pr-2 text-right tabular-nums">
                  {node.sangao_scope === 'na' ? (
                    <span className="text-muted/40">—</span>
                  ) : node.sangao.tiers.true3 > 0 ? (
                    <span className="text-bull">{node.sangao.tiers.true3}</span>
                  ) : (
                    <span className="text-muted/60">0</span>
                  )}
                </td>
                <td className="py-1.5 pr-2 text-right tabular-nums text-amber-500">
                  {node.sangao_scope === 'na' ? (
                    <span className="text-muted/40">—</span>
                  ) : (
                    node.sangao.tiers.quasi2 || <span className="text-muted/60">0</span>
                  )}
                </td>
                <td className="py-1.5 pr-2 text-right tabular-nums text-muted">{node.sangao.pass_counts.gross_margin}</td>
                <td className="py-1.5 pr-2 text-right tabular-nums text-muted">{node.sangao.pass_counts.net_margin}</td>
                <td className="py-1.5 pr-2 text-right tabular-nums text-muted">{node.sangao.pass_counts.revenue_yoy}</td>
                <td className="py-1.5 pr-3 text-right tabular-nums text-muted">
                  {node.sangao.with_financials} / {node.company_count}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function BodyView({
  board,
  nodeId,
  onPick,
}: {
  board: IndustryChainBoard
  nodeId: string | null
  onPick: (id: string) => void
}) {
  const byId = new Map(board.nodes.map((n) => [n.node_id, n]))
  const parts: IndustryChainBodyPart[] = board.body_parts ?? []
  if (parts.length === 0) {
    return <p className="px-1 py-3 text-[11px] text-muted">主数据还没有配置部位映射。</p>
  }
  return (
    <div className="grid gap-3 md:grid-cols-[320px_1fr]">
      <div className="mx-auto w-full max-w-[320px]">
        <div className="relative aspect-[2/3] overflow-hidden rounded-lg border border-border bg-black">
          <img
            src="/embodied/body.png"
            alt="人形机器人部位示意"
            className="h-full w-full object-cover"
            draggable={false}
          />
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-16 bg-gradient-to-t from-black/70 to-transparent" />
          {parts.map((p) => {
            const active = p.node_ids.some((id) => id === nodeId)
            return (
              <button
                key={p.no}
                type="button"
                onClick={() => onPick(p.node_ids[0])}
                title={`${p.no}. ${p.name} —— ${p.hint}`}
                style={{ left: `${p.x}%`, top: `${p.y}%` }}
                className={cn(
                  'absolute flex h-6 w-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border text-[10px] font-semibold tabular-nums backdrop-blur transition',
                  active
                    ? 'border-accent bg-accent text-background shadow-[0_0_0_4px_rgba(59,130,246,0.28)]'
                    : 'border-sky-300/70 bg-black/70 text-sky-200 hover:scale-110 hover:border-sky-200 hover:text-white',
                )}
              >
                {p.no}
                {active && (
                  <span className="pointer-events-none absolute left-1/2 top-full mt-1 -translate-x-1/2 whitespace-nowrap rounded bg-accent px-1 py-0.5 text-[9px] font-normal text-background">
                    {p.name}
                  </span>
                )}
              </button>
            )
          })}
          <span className="pointer-events-none absolute bottom-1 left-2 text-[9px] text-white/35">
            人形机器人示意 · 点位对应右侧编号
          </span>
        </div>
      </div>
      <div className="grid gap-1.5 sm:grid-cols-2">
        {parts.map((p) => {
          const nodes = p.node_ids.map((id) => byId.get(id)).filter((n): n is IndustryChainNodeRow => Boolean(n))
          const companies = nodes.reduce((acc, n) => acc + n.company_count, 0)
          const true3 = nodes.reduce((acc, n) => acc + n.sangao.tiers.true3, 0)
          const active = p.node_ids.some((id) => id === nodeId)
          return (
            <button
              key={p.no}
              type="button"
              onClick={() => onPick(p.node_ids[0])}
              className={cn(
                'rounded border px-2 py-1.5 text-left transition',
                active ? 'border-accent/60 bg-accent/10' : 'border-border hover:border-accent/40',
              )}
            >
              <div className="flex items-baseline gap-1.5">
                <span
                  className={cn(
                    'flex h-4 w-4 shrink-0 items-center justify-center rounded-full text-[9px] font-semibold',
                    active ? 'bg-accent text-background' : 'bg-surface text-muted',
                  )}
                >
                  {p.no}
                </span>
                <span className="text-[11px] font-medium text-foreground">{p.name}</span>
                <span className="ml-auto text-[10px] tabular-nums text-muted">{companies} 条</span>
                {true3 > 0 && <span className="text-[10px] text-bull">真三高 {true3}</span>}
              </div>
              <p className="mt-0.5 line-clamp-2 text-[10px] leading-relaxed text-muted">{p.hint}</p>
              <div className="mt-1 flex flex-wrap gap-1">
                {nodes.map((n) => (
                  <span key={n.node_id} className="rounded bg-surface px-1 text-[10px] text-muted">
                    {n.name}
                  </span>
                ))}
              </div>
            </button>
          )
        })}
      </div>
    </div>
  )
}

const BAND_STYLE: Record<string, { text: string; rail: string; chip: string }> = {
  l1: { text: 'text-sky-300', rail: 'border-sky-500/25', chip: 'border-sky-500/25 bg-sky-500/[0.06]' },
  l2: { text: 'text-violet-300', rail: 'border-violet-500/25', chip: 'border-violet-500/25 bg-violet-500/[0.06]' },
  l3: { text: 'text-foreground/80', rail: 'border-border', chip: 'border-border bg-surface' },
  l4: { text: 'text-amber-300', rail: 'border-amber-500/25', chip: 'border-amber-500/25 bg-amber-500/[0.06]' },
  l5: { text: 'text-muted', rail: 'border-border/70', chip: 'border-border/70 bg-surface/60' },
}

function BandView({ bands, onPick }: { bands: IndustryChainBands; onPick: (nodeId: string) => void }) {
  return (
    <div className="space-y-2 pb-1">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 rounded border border-border bg-surface/50 px-2.5 py-1.5 text-[10px] leading-relaxed">
        <span className="rounded bg-accent/10 px-1 py-0.5 text-accent">怎么读</span>
        <span className="text-foreground/80">
          {bands.caliber ?? '箭头指环节在产业总价值量中的占比迁移方向，不是股价方向，也不含仓位建议。'}
        </span>
        {bands.updated_at && <span className="ml-auto shrink-0 text-muted">数据日 {bands.updated_at}</span>}
      </div>

      {bands.levels.map((lv) => {
        const st = BAND_STYLE[lv.key] ?? BAND_STYLE.l3
        return (
          <section key={lv.key} className={cn('rounded border bg-surface/40 px-2.5 py-2', st.rail)}>
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              <span className={cn('text-[15px] font-semibold leading-none', st.text)}>{lv.mark}</span>
              <h3 className="text-[13px] font-medium text-foreground">{lv.name}</h3>
              <span className="text-[11px] text-muted">{lv.summary}</span>
              <span className="ml-auto shrink-0 text-[10px] text-muted/70">
                {lv.items.length} 段{lv.items.length > 3 ? ' · 左右滑动' : ''}
              </span>
            </div>
            <div className={cn('mt-1.5 flex gap-1.5 overflow-x-auto border-l-2 pb-1 pl-2', st.rail)}>
              {lv.items.map((it) => (
                <div
                  key={`${lv.key}-${it.name}`}
                  className={cn(
                    'shrink-0 rounded border px-2 py-1.5',
                    lv.items.length <= 2 ? 'w-[300px]' : 'w-[212px]',
                    st.chip,
                  )}
                >
                  <div className="flex items-center gap-1">
                    <span className="truncate text-[11px] font-medium text-foreground/90">{it.name}</span>
                    {it.node_id && (
                      <button
                        type="button"
                        onClick={() => onPick(it.node_id!)}
                        className="ml-auto shrink-0 text-[10px] text-accent hover:underline"
                      >
                        公司池
                      </button>
                    )}
                  </div>
                  {it.note && (
                    <p className="mt-0.5 line-clamp-2 text-[10px] leading-snug text-muted" title={it.note}>
                      {it.note}
                    </p>
                  )}
                  {it.basis && (
                    <p className="mt-1 line-clamp-1 text-[10px] leading-snug text-muted/70" title={it.basis}>
                      依据：{it.basis}
                    </p>
                  )}
                </div>
              ))}
            </div>
            {lv.why_not_higher && (
              <p className="mt-1 flex items-start gap-1.5 border-t border-dashed border-border/70 pt-1 text-[10px] leading-relaxed">
                <span className="shrink-0 text-amber-500/90">为什么不是更高一档</span>
                <span className="text-foreground/70">{lv.why_not_higher}</span>
              </p>
            )}
          </section>
        )
      })}

      <p className="text-[10px] leading-relaxed text-muted">
        档位是研究口径的相对排序，依据是公开披露的主营构成与环节位置，不构成投资建议。
      </p>
    </div>
  )
}

function BubbleView({
  rows,
  onOpen,
}: {
  rows: IndustryChainCompanyRow[]
  onOpen: (c: { symbol: string; name: string }) => void
}) {
  const W = 720
  const H = 320
  const pad = { l: 46, r: 16, t: 14, b: 30 }
  const points = rows.filter(
    (r) => r.sangao && r.sangao.tier !== 'none' && r.sangao.metrics.net_margin != null && r.moat_score != null,
  )
  const yMin = -10
  const yMax = 70
  const sx = (v: number) => pad.l + (W - pad.l - pad.r) * (Math.min(100, Math.max(0, v)) / 100)
  const sy = (v: number) =>
    H - pad.b - (H - pad.t - pad.b) * ((Math.min(yMax, Math.max(yMin, v)) - yMin) / (yMax - yMin))
  const radius = (g: number | null) => Math.min(14, 4 + Math.sqrt(Math.max(0, g ?? 0)) * 1.6)
  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-3 text-[10px] text-muted">
        {(['true3', 'quasi2', 'single1', 'fail0'] as IndustryChainSangaoTier[]).map((t) => (
          <span key={t} className="flex items-center gap-1">
            <span className={cn('h-2 w-2 rounded-full', SANGAO_DOT[t])} />
            {SANGAO_TEXT[t]}
          </span>
        ))}
        <span className="ml-auto">横轴=壁垒分 · 纵轴=净利率 · 气泡=营收增速 · 点开看公司</span>
      </div>
      <div className="overflow-x-auto">
        <svg viewBox={`0 0 ${W} ${H}`} className="h-[320px] w-[720px]">
          <g className="text-muted/40" stroke="currentColor" strokeWidth="0.8">
            {[0, 25, 50, 75, 100].map((x) => (
              <line key={`x${x}`} x1={sx(x)} y1={pad.t} x2={sx(x)} y2={H - pad.b} />
            ))}
            {[0, 25, 50].map((y) => (
              <line key={`y${y}`} x1={pad.l} y1={sy(y)} x2={W - pad.r} y2={sy(y)} />
            ))}
          </g>
          <g className="text-muted" fill="currentColor" fontSize="9">
            {[0, 25, 50, 75, 100].map((x) => (
              <text key={`tx${x}`} x={sx(x)} y={H - pad.b + 12} textAnchor="middle">
                {x}
              </text>
            ))}
            {[0, 25, 50].map((y) => (
              <text key={`ty${y}`} x={pad.l - 6} y={sy(y) + 3} textAnchor="end">
                {y}%
              </text>
            ))}
            <text x={pad.l} y={pad.t - 2}>
              净利率
            </text>
            <text x={W - pad.r} y={H - 4} textAnchor="end">
              壁垒分
            </text>
          </g>
          <line
            x1={pad.l}
            y1={sy(25)}
            x2={W - pad.r}
            y2={sy(25)}
            stroke="currentColor"
            strokeDasharray="3 3"
            className="text-amber-500/60"
          />
          {points.map((r) => {
            const tier = (r.sangao?.tier ?? 'none') as IndustryChainSangaoTier
            return (
              <g
                key={`${r.symbol}-${r.node_id}`}
                className={cn('cursor-pointer', SANGAO_INK[tier])}
                onClick={() => onOpen({ symbol: r.symbol, name: r.name })}
              >
                <circle
                  cx={sx(r.moat_score ?? 0)}
                  cy={sy(r.sangao?.metrics.net_margin ?? 0)}
                  r={radius(r.sangao?.metrics.revenue_yoy ?? null)}
                  fill="currentColor"
                  fillOpacity={0.5}
                  stroke="currentColor"
                  strokeWidth="1"
                >
                  <title>{`${r.name} · ${r.node_name} · ${SANGAO_TEXT[tier]} · 毛利 ${r.sangao?.metrics.gross_margin ?? '—'}% 净利 ${r.sangao?.metrics.net_margin ?? '—'}% 增速 ${r.sangao?.metrics.revenue_yoy ?? '—'}%`}</title>
                </circle>
              </g>
            )
          })}
        </svg>
      </div>
      <p className="text-[10px] text-muted">
        共 {points.length} 家可画（有财务且有壁垒分）；无财务或无行情的标的不入图，见公司池。
      </p>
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
  onOpenCompany: (c: { symbol: string; name: string; has_quote?: boolean }) => void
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
  const [sort, setSort] = useState<SortKey>('sangao')
  const [page, setPage] = useState(1)
  const [preview, setPreview] = useState<{ symbol: string; name: string } | null>(null)
  const openCompany = (c: { symbol: string; name: string; has_quote?: boolean }) => {
    // 未上市/海外参考没有行情与财务，点开只会是空个股弹窗；只保留产业参考。
    if (c.has_quote === false) return
    setPreview({ symbol: c.symbol, name: c.name })
  }
  const [view, setView] = useState<'tier' | 'band' | 'bom' | 'body' | 'bubble'>('tier')
  const [showQuote, setShowQuote] = useState(false)
  const [auditKey, setAuditKey] = useState<string | null>(null)
  const [poolOpen, setPoolOpen] = useState(false)
  const [group, setGroup] = useState<'node' | 'symbol'>('node')
  // 海外/未上市只做位置参考，默认不进公司池，避免把 A 股口径的真料率与三高比例稀释
  const [includeRef, setIncludeRef] = useState(false)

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
      group,
      include_reference: includeRef ? undefined : false,
    }),
    [nodeId, evidence, sort, page, group, includeRef],
  )

  const list = useQuery({
    queryKey: QK.industryChainCompanies(chainId, JSON.stringify(params)),
    queryFn: () => api.industryChainCompanies(params, chainId),
    staleTime: 30_000,
  })

  const bubbleParams = useMemo(() => ({ sort: 'sangao' as const, order: 'desc' as const, size: 200, page: 1 }), [])
  const allList = useQuery({
    queryKey: QK.industryChainCompanies(chainId, JSON.stringify(bubbleParams)),
    queryFn: () => api.industryChainCompanies(bubbleParams, chainId),
    enabled: view === 'bubble',
    staleTime: 60_000,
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

  // 分层标题/说明随链走：链数据给了 tiers 就用链的，否则回退具身默认文案
  const tiers = useMemo<typeof TIERS>(() => {
    const custom = board.data?.chain?.tiers
    if (!custom?.length) return TIERS
    return TIERS.map((t) => {
      const c = custom.find((x) => x.key === t.key)
      return c ? { ...t, label: c.label || t.label, hint: c.hint || t.hint, flow: c.flow ?? t.flow } : t
    })
  }, [board.data])

  const tierCounts = useMemo(
    () => ({ up: nodesByTier.up.length, mid: nodesByTier.mid.length, down: nodesByTier.down.length }),
    [nodesByTier],
  )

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

  // 只切高亮，页面完全不动
  const toggleNode = (id: string) => {
    setNodeId((cur) => (cur === id ? null : id))
    setPage(1)
  }

  // 要看名单：筛到该环节并在右侧抽屉里展开，不改变页面滚动位置
  const openPool = (id?: string | null) => {
    if (id !== undefined) {
      setNodeId(id)
      setPage(1)
      // 大模型节点一半以上是未上市/海外参考，默认把它们一起展开，避免「24 家」点进去只剩 5 家；
      // 普通节点仍回到「仅 A 股」，与卡片上的「共 N 家」口径一致
      const target = id ? board.data?.nodes.find((n) => n.node_id === id) : undefined
      if (target) setIncludeRef(Boolean(target.top_groups?.length))
    }
    setPoolOpen(true)
  }

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="产业研究"
        subtitle={
          board.data
            ? `${board.data.chain.name} · 人工主数据 v${board.data.chain.version} · 主数据日 ${board.data.chain.updated_at} · 行情 ${board.data.as_of ?? '无行情'} · ${summary?.company_count ?? 0} 个标的`
            : '产业研究 · 加载中'
        }
        right={
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => openPool()}
              className={cn(
                'flex items-center gap-1 rounded border px-2 py-1 text-xs',
                poolOpen ? 'border-accent/60 bg-accent/10 text-accent' : 'border-border text-muted hover:text-foreground',
              )}
            >
              <Rows3 className="h-3.5 w-3.5" />
              公司池 {total}
            </button>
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
          </div>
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
            <span title="只统计 A 股与港股；美股、日韩台欧上市标的仅作参考，不计入">
              A/港股上市 {summary?.listed_count ?? 0}
            </span>
            <span className="text-bull">
              真料 {summary?.solid_count ?? 0}（{Math.round((summary?.solid_ratio ?? 0) * 100)}%）
            </span>
            <span>待验 {summary?.evidence_counts.pending ?? 0}</span>
            <span>概念 {summary?.evidence_counts.concept ?? 0}</span>
            <span>参考 {summary?.evidence_counts.reference ?? 0}</span>
            {summary?.sangao && (
              <>
                <span className="h-3 w-px bg-border" />
                <span className="text-bull">真三高 {summary.sangao.tiers.true3}</span>
                <span className="text-amber-500">准三高 {summary.sangao.tiers.quasi2}</span>
                <span>
                  有财务 {summary.sangao.with_financials}/{summary.listed_count}
                </span>
              </>
            )}
            <span className="ml-auto hidden text-[11px] sm:inline">
              {tierCounts.up} 类上游 → {tierCounts.mid} 类中游 → {tierCounts.down} 类下游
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
                主营构成，看得到对应业务才升真料。三高只按最新报告期的毛利/净利/增速三项事实分档（≥50% /
                ≥25% / ≥20%），不做预测；行情默认收起，需要对照价格时再打开。
              </p>
            </div>
            <div>
              <div className="mb-1 text-xs font-medium text-foreground">已知缺口</div>
              <p>
                参考级 {summary?.evidence_counts.reference ?? 0} 条无行情，固定排在表格末段；待验
                {' '}
                {summary?.evidence_counts.pending ?? 0} 条等公司公告补占比。季度更新放
                {' '}
                <code className="rounded bg-surface px-1 text-[10px]">DATA_DIR/industry_chains/{chainId}.json</code>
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
            onOpenCompany={openCompany}
          />
        )}

        {/* 全景链路 */}
        <section className="space-y-3 rounded-lg border border-border bg-panel/40 p-3">
          <div className="flex flex-wrap items-start gap-2">
            <div className="min-w-0 flex-1">
              <h2 className="text-sm font-medium text-foreground">
                {board.data?.chain.name ?? '产业链'}
                {view === 'tier'
                  ? '全景链路'
                  : view === 'band'
                    ? '权重迁移带'
                    : view === 'bom'
                      ? '单机 BOM'
                      : view === 'body'
                        ? '身体部位'
                        : '公司三高坐标'}
              </h2>
              <p className="mt-0.5 text-[11px] leading-relaxed text-muted">
                {view === 'tier'
                  ? `按价值流向分层 —— ${tiers.map(t => t.label).join(' → ')}。同层为并行环节，箭头只表示跨层供给方向。`
                  : view === 'band'
                    ? '按「在产业总价值量里的占比迁移方向」分五档 —— 同一批环节换个问题排：这一段是在变重，还是只是规模变大？每档写清为什么不是更高一档。'
                    : view === 'bom'
                    ? '按单机 BOM 分层 —— 同一批公司换「装在一台机器上的位置」来排：感知 → 末端执行 → 关节核心件 → 关节总成 → 控制与算力 → 整机 → 场景。'
                    : view === 'body'
                      ? '按身体部位看 —— 10 个部位对应到环节，回答「这台机器身上哪一块用了谁的东西」；点任一部位切到它的公司池。'
                      : '公司三高坐标 —— 横轴壁垒分（证据 + 替代阶段 + 龙头标记），纵轴净利率，气泡是营收增速；看谁在高壁垒高利润区。'}
                {view === 'tier' || view === 'bom' ? ' 每个盒子是一个环节，盒内挂该环节的公司（圆点=证据等级，点名字看个股）。' : ''}
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-1 rounded border border-border p-0.5">
              {(
                [
                  { key: 'tier' as const, label: '三层全景', icon: <Layers3 className="h-3.5 w-3.5" /> },
                  { key: 'band' as const, label: '权重迁移带', icon: <span className="text-[10px]">⇅</span> },
                  { key: 'bom' as const, label: '单机 BOM', icon: <Rows3 className="h-3.5 w-3.5" /> },
                  { key: 'body' as const, label: '部位图', icon: <span className="text-[10px]">🦿</span> },
                  { key: 'bubble' as const, label: '三高气泡', icon: <span className="text-[10px]">🎯</span> },
                ].filter((item) => item.key === 'bubble' || (board.data?.chain.views ?? ['tier']).includes(item.key))
              ).map((item) => (
                <button
                  key={item.key}
                  type="button"
                  onClick={() => setView(item.key)}
                  className={cn(
                    'flex items-center gap-1 rounded px-2 py-1 text-[11px]',
                    view === item.key ? 'bg-accent/10 text-accent' : 'text-muted hover:text-foreground',
                  )}
                >
                  {item.icon}
                  {item.label}
                </button>
              ))}
            </div>
          </div>

          {/* 环节索引：快速切到要研究的环节（band 视图不需要） */}
          <div className={cn('flex flex-wrap gap-1', view === 'band' && 'hidden')}>
            {(['up', 'mid', 'down'] as const).map((tier) =>
              nodesByTier[tier].map((n) => {
                const active = n.node_id === nodeId
                return (
                  <button
                    key={n.node_id}
                    type="button"
                    onClick={() => openPool(n.node_id)}
                    className={cn(
                      'flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] transition',
                      active
                        ? 'border-accent/60 bg-accent/10 text-accent'
                        : 'border-border text-muted hover:border-accent/40 hover:text-foreground',
                    )}
                  >
                    <span className={cn('h-1 w-1 rounded-full', TIER_STYLE[tier].bar)} />
                    {n.name}
                    {n.sangao.tiers.true3 > 0 ? (
                      <span className="text-bull">真三高 {n.sangao.tiers.true3}</span>
                    ) : (
                      <span className="text-muted/70">{n.company_count} 家</span>
                    )}
                  </button>
                )
              }),
            )}
          </div>

          {/* 选中环节后的筛选回执：不跳页也能确认筛了谁、多少条；想看明细再点右下角 */}
          {activeNode && (
            <div className="flex flex-wrap items-center gap-2 rounded border border-accent/30 bg-accent/5 px-2 py-1 text-[11px]">
              <Filter className="h-3 w-3 text-accent" />
              <span className="text-foreground">已筛 {activeNode.name}</span>
              <span className="text-muted">
                {total} 条 · 真三高 {activeNode.sangao.tiers.true3} · 准三高 {activeNode.sangao.tiers.quasi2}
              </span>
              <button
                type="button"
                onClick={() => toggleNode(activeNode.node_id)}
                className="flex items-center gap-0.5 rounded border border-border px-1 text-[10px] text-muted hover:text-foreground"
              >
                <X className="h-2.5 w-2.5" />
                取消
              </button>
              {!poolOpen && (
                <button
                  type="button"
                  onClick={() => openPool()}
                  className="ml-auto flex items-center gap-0.5 text-accent hover:underline"
                >
                  看名单
                  <ArrowRight className="h-3 w-3" />
                </button>
              )}
            </div>
          )}

          {view === 'bom' && board.data ? (
            <BomView
              board={board.data}
              nodeId={nodeId}
              onPick={(id) => openPool(id)}
              onShowPool={(id) => openPool(id)}
              onOpenCompany={openCompany}
            />
          ) : view === 'body' && board.data ? (
            <BodyView board={board.data} nodeId={nodeId} onPick={(id) => openPool(id)} />
          ) : view === 'band' && board.data?.chain.bands ? (
            <BandView bands={board.data.chain.bands} onPick={(id) => openPool(id)} />
          ) : view === 'bubble' ? (
            <BubbleView
              rows={allList.data?.items ?? []}
              onOpen={openCompany}
            />
          ) : (
            <>
          {tiers.map((tier, idx) => {
            const nodes = nodesByTier[tier.key]
            if (nodes.length === 0) return null
            const style = TIER_STYLE[tier.key]
            const q = tierQuoted(tier.key)
            const nextTier = tiers[idx + 1]
            const edgeKey = nextTier ? `${tier.key}>${nextTier.key}` : ''
            const edgeCount = nextTier ? (edgeCounts[edgeKey] ?? 0) : 0
            // 层间无直连时（如芯片直供整机），改报该层到下游的跨层边数，避免显示「0 条」像断链
            const directDown =
              nextTier && nextTier.key !== 'down' ? (edgeCounts[`${tier.key}>down`] ?? 0) : 0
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
                          onPick={() => toggleNode(node.node_id)}
                          onShowPool={() => openPool(node.node_id)}
                          onOpenCompany={openCompany}
                        />
                      </Fragment>
                    ))}
                  </div>
                </div>

                {nextTier && (edgeCount > 0 || directDown > 0) && (
                  <div className="flex flex-col items-center gap-0.5 py-0.5 text-[10px] text-muted">
                    <div className="h-2.5 w-px bg-border" />
                    <ArrowDown className={cn('h-3.5 w-3.5', TIER_STYLE[nextTier.key].text)} />
                    <span>
                      {edgeCount > 0
                        ? `${tier.flow} · ${edgeCount} 条供应关系`
                        : `部分跨层直供下游 · ${directDown} 条供应关系`}
                    </span>
                  </div>
                )}
              </Fragment>
            )
          })}
            </>
          )}
        </section>

        {board.data && view !== 'bubble' && (
          <SangaoTable nodes={board.data.nodes} onPick={(id) => openPool(id)} />
        )}


        <p className="pb-2 text-[10px] leading-relaxed text-muted">
          {board.data?.disclaimer ??
            '环节划分为人工维护的研究框架，证据等级来自公开披露的主营构成；不构成投资建议。'}
        </p>
      </div>

      <PoolDrawer
        open={poolOpen}
        onClose={() => setPoolOpen(false)}
        activeNode={activeNode}
        draftFields={board.data?.chain.draft_fields}
        rows={list.data?.items ?? []}
        loading={list.isLoading}
        total={total}
        page={page}
        maxPage={maxPage}
        onPage={setPage}
        evidence={evidence}
        onEvidence={(level) => {
          setEvidence((cur) => (cur === level ? undefined : level))
          setPage(1)
        }}
        sort={sort}
        onSort={(key) => {
          setSort(key)
          setPage(1)
        }}
        showQuote={showQuote}
        onShowQuote={() => {
          setShowQuote((v) => {
            const next = !v
            if (!next && (sort === 'pct_chg' || sort === 'pct_20d' || sort === 'amount')) setSort('sangao')
            return next
          })
        }}
        group={group}
        includeRef={includeRef}
        onIncludeRef={setIncludeRef}
        onGroup={(next) => {
          setGroup(next)
          setPage(1)
        }}
        onOpenCompany={openCompany}
        onClearNode={() => {
          setNodeId(null)
          setPage(1)
        }}
      />

      <StockPreviewDialog
        symbol={preview?.symbol ?? null}
        name={preview?.name}
        onClose={() => setPreview(null)}
      />
    </div>
  )
}
