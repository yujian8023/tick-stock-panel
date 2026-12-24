import { useEffect, useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Filter,
  Loader2,
  RefreshCw,
  Search,
  ShieldAlert,
  X,
} from 'lucide-react'
import { Link } from 'react-router-dom'
import { PageHeader } from '@/components/PageHeader'
import { DelistDetailDrawer } from '@/components/delist/DelistDetailDrawer'
import { RiskBadge } from '@/components/delist/RiskBadge'
import { api, type DelistBoard, type DelistRiskLevel, type DelistRow } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'
import { cnDateTimeFromUtc, fmtBigNum, fmtDate, fmtPct, fmtPrice } from '@/lib/format'

type LevelFilter = DelistRiskLevel | 'flagged' | 'all'
type StatusFilter = 'normal' | 'delisting' | 'all'
type NearFilter = '' | 'price' | 'mv'
type RuleFilter = '' | 'T' | 'F'
type StFilter = '' | 'only' | 'exclude'
type SortKey = 'risk' | 'price_gap' | 'mv_gap' | 'price_days' | 'mv_days' | 'mv' | 'revenue' | 'name'
type Tab = 'monitor' | 'cases'

const PAGE_SIZE = 50

const BOARD_OPTIONS: Array<{ value: DelistBoard | ''; label: string }> = [
  { value: '', label: '全部板块' },
  { value: 'main', label: '主板' },
  { value: 'gem', label: '创业板' },
  { value: 'star', label: '科创板' },
  { value: 'bj', label: '北交所' },
]

const LEVEL_OPTIONS: Array<{ value: LevelFilter; label: string; tone?: string }> = [
  { value: 'flagged', label: '风险池' },
  { value: 'triggered', label: '已触发', tone: 'text-danger' },
  { value: 'high', label: '高危', tone: 'text-warning' },
  { value: 'watch', label: '预警', tone: 'text-amber-400' },
  { value: 'observe', label: '观察', tone: 'text-secondary' },
  { value: 'all', label: '全部' },
]

const RULE_OPTIONS: Array<{ value: RuleFilter; label: string }> = [
  { value: '', label: '全部规则' },
  { value: 'T', label: '交易类' },
  { value: 'F', label: '财务类' },
]

const SORT_OPTIONS: Array<{ value: SortKey; label: string }> = [
  { value: 'risk', label: '风险优先' },
  { value: 'price_days', label: '面值天数' },
  { value: 'mv_days', label: '市值天数' },
  { value: 'price_gap', label: '距 1 元' },
  { value: 'mv_gap', label: '距市值线' },
  { value: 'mv', label: '总市值' },
  { value: 'revenue', label: '营收 TTM' },
  { value: 'name', label: '名称' },
]

const SORT_ORDER: Record<SortKey, 'asc' | 'desc'> = {
  risk: 'desc',
  price_days: 'desc',
  mv_days: 'desc',
  price_gap: 'asc',
  mv_gap: 'asc',
  mv: 'desc',
  revenue: 'desc',
  name: 'asc',
}

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: 'normal', label: '正常交易' },
  { value: 'delisting', label: '退市整理期' },
  { value: 'all', label: '全部状态' },
]

const BOARD_LABEL: Record<string, string> = {
  main: '主板',
  gem: '创业板',
  star: '科创板',
  bj: '北交所',
}

function Card({
  label,
  value,
  hint,
  tone,
  active,
  onClick,
}: {
  label: string
  value: number | string
  hint: string
  tone: string
  active?: boolean
  onClick?: () => void
}) {
  const cls = cn(
    'rounded-lg border bg-surface px-3 py-2.5 text-left transition-colors',
    active ? 'border-accent/60 ring-1 ring-accent/20' : 'border-border',
    onClick && 'hover:bg-elevated/50',
  )
  const body = (
    <>
      <div className="text-[10px] text-muted">{label}</div>
      <div className={cn('mt-0.5 text-xl font-semibold tabular-nums', tone)}>{value}</div>
      <div className="mt-0.5 truncate text-[10px] text-muted">{hint}</div>
    </>
  )
  if (onClick) {
    return (
      <button type="button" onClick={onClick} className={cls}>
        {body}
      </button>
    )
  }
  return <div className={cls}>{body}</div>
}

function RuleTags({ row }: { row: DelistRow }) {
  const tags = [...(row.rule_hits ?? []), ...(row.risk_tags ?? [])]
  if (tags.length === 0) return <span className="text-muted">—</span>
  return (
    <div className="flex flex-wrap gap-1">
      {tags.slice(0, 4).map((t, i) => (
        <span
          key={`${t}-${i}`}
          className={cn(
            'rounded border px-1 py-0.5 text-[10px]',
            row.rule_hits?.includes(t)
              ? 'border-accent/25 bg-accent/8 text-accent'
              : 'border-border bg-base text-secondary',
          )}
        >
          {t}
        </span>
      ))}
      {tags.length > 4 && <span className="text-[10px] text-muted">+{tags.length - 4}</span>}
    </div>
  )
}

function RiskTable({ rows, onOpen }: { rows: DelistRow[]; onOpen: (row: DelistRow) => void }) {
  return (
    <div className="min-h-0 flex-1 overflow-auto rounded-md border border-border">
      <table className="w-full min-w-[820px] border-collapse text-left text-xs">
        <thead className="sticky top-0 z-10 bg-elevated text-[10px] text-muted">
          <tr>
            <th className="px-3 py-2 font-normal">标的</th>
            <th className="px-2 py-2 font-normal">等级</th>
            <th className="px-2 py-2 text-right font-normal">最新价</th>
            <th className="px-2 py-2 text-right font-normal">面值连续</th>
            <th className="px-2 py-2 text-right font-normal">总市值</th>
            <th className="px-2 py-2 text-right font-normal">营收 TTM</th>
            <th className="px-2 py-2 font-normal">命中 / 标签</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(row => (
            <tr
              key={row.symbol}
              onClick={() => onOpen(row)}
              className="cursor-pointer border-t border-border/60 transition-colors hover:bg-elevated/35"
            >
              <td className="max-w-[190px] px-3 py-2">
                <button
                  type="button"
                  onClick={e => { e.stopPropagation(); onOpen(row) }}
                  className="block max-w-full truncate text-left font-medium text-foreground hover:text-accent"
                  title={`${row.name} ${row.symbol}`}
                >
                  {row.name || row.symbol}
                </button>
                <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-muted">
                  <span className="font-mono">{row.symbol}</span>
                  <span>{BOARD_LABEL[row.board] ?? row.board}</span>
                  {row.delist_status === 'delisting' && <span className="text-warning">退市整理</span>}
                  {row.halted && <span className="text-warning">停牌</span>}
                </div>
              </td>
              <td className="px-2 py-2">
                <RiskBadge
                  level={row.risk_level}
                  label={row.delist_status === 'delisting' ? '退市整理' : undefined}
                />
              </td>
              <td className="px-2 py-2 text-right tabular-nums">
                <div className={cn('font-medium', (row.close ?? 1) < 1 ? 'text-danger' : 'text-foreground')}>
                  {fmtPrice(row.close)}
                </div>
                <div className={cn('text-[10px]', (row.pct_chg ?? 0) < 0 ? 'text-bear' : 'text-bull')}>
                  {fmtPct(row.pct_chg)}
                </div>
              </td>
              <td className="px-2 py-2 text-right tabular-nums">
                <div className={cn('font-medium', row.price_days_below_1 > 0 ? 'text-danger' : 'text-secondary')}>
                  {row.price_days_below_1} 日
                </div>
                <div className="text-[10px] text-muted">
                  {row.price_days_below_1 >= 20
                    ? '已满 20 日'
                    : row.price_locked
                      ? `已锁定 · 上限 ${fmtPrice(row.price_lock_max)}`
                      : `剩 ${row.price_days_remaining} 日`}
                </div>
              </td>
              <td className="px-2 py-2 text-right tabular-nums">
                <div className="font-medium text-foreground">{fmtBigNum(row.total_mv)}</div>
                <div className={cn('text-[10px]', (row.mv_gap_pct ?? 0) < 0 ? 'text-danger' : 'text-muted')}>
                  红线 {fmtBigNum(row.mv_line)}
                </div>
              </td>
              <td className="px-2 py-2 text-right tabular-nums">
                <div className="text-foreground">{fmtBigNum(row.revenue_ttm)}</div>
                <div className="text-[10px] text-muted">{row.ttm_period || '—'}</div>
              </td>
              <td className="max-w-[260px] px-2 py-2">
                <RuleTags row={row} />
              </td>
            </tr>
          ))}
          {rows.length === 0 && (
            <tr>
              <td colSpan={7} className="px-4 py-12 text-center text-muted">
                当前筛选下没有标的
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

function CaseTable({
  rows,
}: {
  rows: Array<{
    symbol: string
    name: string
    board: string
    listing_date: string | null
    delist_date: string | null
    reason_code: string | null
    reason_label: string
    reason_desc: string
    reason_type: 'risk' | 'non_risk' | null
    announcement_title: string | null
    announcement_url: string | null
    notice_date: string | null
  }>
}) {
  return (
    <div className="min-h-0 flex-1 overflow-auto rounded-md border border-border">
      <table className="w-full min-w-[900px] border-collapse text-left text-xs">
        <thead className="sticky top-0 z-10 bg-elevated text-[10px] text-muted">
          <tr>
            <th className="px-3 py-2 font-normal">标的</th>
            <th className="px-2 py-2 font-normal">板块</th>
            <th className="px-2 py-2 font-normal">退市原因</th>
            <th className="px-2 py-2 font-normal">上市日期</th>
            <th className="px-2 py-2 font-normal">退市日期</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(row => {
            const risk = row.reason_type === 'risk' && row.reason_code !== 'other'
            return (
              <tr key={row.symbol} className="border-t border-border/60 align-top hover:bg-elevated/35">
                <td className="px-3 py-2">
                  <div className="font-medium text-foreground">{row.name || row.symbol}</div>
                  <div className="font-mono text-[10px] text-muted">{row.symbol}</div>
                </td>
                <td className="px-2 py-2 text-secondary">{BOARD_LABEL[row.board] ?? row.board}</td>
                <td className="px-2 py-2">
                  <span
                    className={cn(
                      'inline-flex rounded border px-1.5 py-0.5 text-[10px] font-medium',
                      risk
                        ? 'border-danger/30 bg-danger/10 text-danger'
                        : row.reason_code
                          ? 'border-border bg-elevated text-secondary'
                          : 'border-border text-muted',
                    )}
                  >
                    {row.reason_label}
                  </span>
                  <div className="mt-1 text-[10px] text-muted">{row.reason_desc}</div>
                  {row.announcement_url && (
                    <a
                      href={row.announcement_url}
                      target="_blank"
                      rel="noreferrer"
                      className="mt-0.5 inline-block max-w-[300px] truncate text-[10px] text-accent hover:underline"
                      title={row.announcement_title ?? '终止上市公告'}
                    >
                      {row.notice_date ? `${row.notice_date} · ` : ''}公告依据
                    </a>
                  )}
                </td>
                <td className="px-2 py-2 text-secondary">{fmtDate(row.listing_date)}</td>
                <td className="px-2 py-2 text-secondary">{fmtDate(row.delist_date)}</td>
              </tr>
            )
          })}
          {rows.length === 0 && (
            <tr>
              <td colSpan={5} className="px-4 py-12 text-center text-muted">该年份/板块暂无退市案例</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

export function DelistMonitor() {
  const qc = useQueryClient()
  const [tab, setTab] = useState<Tab>('monitor')
  const [level, setLevel] = useState<LevelFilter>('flagged')
  const [status, setStatus] = useState<StatusFilter>('normal')
  const [near, setNear] = useState<NearFilter>('')
  const [board, setBoard] = useState<DelistBoard | ''>('')
  const [rule, setRule] = useState<RuleFilter>('')
  const [st, setSt] = useState<StFilter>('')
  const [query, setQuery] = useState('')
  const [qInput, setQInput] = useState('')
  const [sort, setSort] = useState<SortKey>('risk')
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState<{ symbol: string; name?: string } | null>(null)
  const [caseYear, setCaseYear] = useState<number>(new Date().getFullYear())
  const [caseBoard, setCaseBoard] = useState<DelistBoard | ''>('')

  const summaryQ = useQuery({
    queryKey: QK.delistSummary,
    queryFn: api.delistSummary,
    staleTime: 60_000,
  })
  const summary = summaryQ.data

  const monitorParams = useMemo(() => ({
    level,
    status,
    near: near || undefined,
    board,
    rule,
    st: st === '' ? null : st === 'only',
    q: query,
    sort,
    order: SORT_ORDER[sort],
    page,
    pageSize: PAGE_SIZE,
  }), [level, status, near, board, rule, st, query, sort, page])

  const monitorQ = useQuery({
    queryKey: QK.delistMonitor(JSON.stringify(monitorParams)),
    queryFn: () => api.delistMonitor(monitorParams),
    enabled: tab === 'monitor',
    placeholderData: prev => prev,
    staleTime: 30_000,
  })

  const caseParams = useMemo(() => ({ year: caseYear, board: caseBoard }), [caseYear, caseBoard])
  const casesQ = useQuery({
    queryKey: QK.delistCases(JSON.stringify(caseParams)),
    queryFn: () => api.delistCases(caseParams),
    enabled: tab === 'cases',
    staleTime: 5 * 60_000,
  })

  const resetPage = () => setPage(1)

  const changeStatus = (next: StatusFilter) => {
    setStatus(next)
    setNear('')
    if (next === 'delisting') setLevel('all')
    else if (level === 'all') setLevel('flagged')
    resetPage()
  }

  const toggleNear = (next: Exclude<NearFilter, ''>) => {
    const turningOn = near !== next
    setNear(turningOn ? next : '')
    setStatus('normal')
    setLevel(turningOn ? 'all' : 'flagged')
    resetPage()
  }

  // 输入即筛选：保留 350ms 防抖，避免每敲一个字都打一次接口。
  useEffect(() => {
    const timer = window.setTimeout(() => {
      const next = qInput.trim()
      setQuery(prev => (prev === next ? prev : next))
      setPage(1)
    }, 350)
    return () => window.clearTimeout(timer)
  }, [qInput])
  const totalPages = Math.max(1, Math.ceil((monitorQ.data?.total ?? 0) / PAGE_SIZE))
  const builtAt = summary?.built_at ? cnDateTimeFromUtc(summary.built_at).slice(0, 16) : ''
  const isRefreshing = summaryQ.isFetching || monitorQ.isFetching || casesQ.isFetching

  const refresh = () => {
    qc.invalidateQueries({ queryKey: QK.delistSummary })
    qc.invalidateQueries({ queryKey: ['delist-monitor'] })
    qc.invalidateQueries({ queryKey: ['delist-cases'] })
    qc.invalidateQueries({ queryKey: ['delist-detail'] })
  }

  return (
    <div className="flex h-full min-h-0 flex-col">
      <PageHeader
        title="退市监控"
        subtitle="交易类 + 财务类量化预筛 · 按规则、证据和剩余交易日排雷"
        titleExtra={
          <span className="inline-flex items-center gap-1 rounded-full border border-danger/25 bg-danger/10 px-2 py-0.5 text-[10px] text-danger">
            <ShieldAlert className="h-3 w-3" />
            A 股
          </span>
        }
        right={
          <div className="flex items-center gap-2">
            <span className="hidden text-[10px] text-muted sm:inline">
              {summary?.as_of ? `数据截至 ${summary.as_of}` : '快照加载中'}
            </span>
            <button
              type="button"
              onClick={refresh}
              disabled={isRefreshing}
              className="inline-flex h-7 items-center gap-1 rounded border border-border bg-base px-2 text-[11px] text-secondary transition-colors hover:text-foreground disabled:opacity-50"
              title="刷新当前快照与列表"
            >
              <RefreshCw className={cn('h-3 w-3', isRefreshing && 'animate-spin')} />
              刷新
            </button>
          </div>
        }
      />

      <div className="flex shrink-0 items-center gap-2 px-5 pt-3">
        <div className="inline-flex items-center rounded-full border border-border/50 bg-base/70 p-0.5">
          {([
            ['monitor', '风险监控'],
            ['cases', '已退市案例'],
          ] as Array<[Tab, string]>).map(([k, label]) => (
            <button
              key={k}
              type="button"
              onClick={() => setTab(k)}
              className={cn(
                'rounded-full px-3.5 py-1.5 text-xs transition-colors',
                tab === k ? 'bg-accent/15 font-medium text-accent' : 'text-secondary hover:text-foreground',
              )}
            >
              {label}
            </button>
          ))}
        </div>
        <span className="min-w-0 truncate text-[10px] text-muted">
          {tab === 'monitor'
            ? '首版覆盖面值、市值、成交量展示、年报财务组合、净资产；剩余交易日涨停也回不到 1 元即判面值锁定'
            : '历史退市样本库，用于复盘规则提前量与误报'}
        </span>
      </div>

      <div className="flex min-h-0 flex-1 flex-col gap-3 px-5 pb-4 pt-3">
        {tab === 'monitor' && (
          <>
            <div className="grid shrink-0 grid-cols-2 gap-2 lg:grid-cols-5">
              <Card
                label="已触发"
                value={summary?.counts.triggered ?? '—'}
                hint={summary?.price_locked ? `已满足条件；含面值锁定 ${summary.price_locked} 只` : '已满足终止上市量化条件'}
                tone="text-danger"
                active={level === 'triggered' && !near}
                onClick={() => { setNear(''); setLevel('triggered'); resetPage() }}
              />
              <Card
                label="高危"
                value={summary?.counts.high ?? '—'}
                hint="距触发 ≤5 日或单年财务触线"
                tone="text-warning"
                active={level === 'high' && !near}
                onClick={() => { setNear(''); setLevel('high'); resetPage() }}
              />
              <Card
                label="1 元临界"
                value={summary?.near_price ?? '—'}
                hint="收盘价低于 1.2 元"
                tone="text-amber-400"
                active={near === 'price'}
                onClick={() => toggleNear('price')}
              />
              <Card
                label="市值临界"
                value={summary?.near_mv ?? '—'}
                hint="总市值低于红线 120%"
                tone="text-sky-400"
                active={near === 'mv'}
                onClick={() => toggleNear('mv')}
              />
              <Card
                label="风险池"
                value={summary?.flagged ?? '—'}
                hint={`全市场 ${summary?.universe ?? '—'} 只${summary?.delisting ? ` · 整理期 ${summary.delisting}` : ''}`}
                tone="text-foreground"
                active={level === 'flagged' && !near && status === 'normal'}
                onClick={() => { setNear(''); setStatus('normal'); setLevel('flagged'); resetPage() }}
              />
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <div className="inline-flex flex-wrap items-center gap-0.5 rounded-md border border-border bg-base p-0.5">
                {LEVEL_OPTIONS.map(o => (
                  <button
                    key={o.value}
                    type="button"
                    onClick={() => { setLevel(o.value); setNear(''); resetPage() }}
                    className={cn(
                      'rounded px-2 py-1 text-[10px] transition-colors',
                      level === o.value ? 'bg-elevated font-medium text-foreground' : 'text-secondary hover:text-foreground',
                      o.tone,
                    )}
                  >
                    {o.label}
                  </button>
                ))}
              </div>

              <label className="relative inline-flex items-center">
                <Filter className="pointer-events-none absolute left-2 h-3 w-3 text-muted" />
                <select
                  value={board}
                  onChange={e => { setBoard(e.target.value as DelistBoard | ''); resetPage() }}
                  className="h-7 appearance-none rounded border border-border bg-base pl-7 pr-6 text-[11px] text-secondary outline-none focus:border-accent/60"
                >
                  {BOARD_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
                </select>
                <ChevronDown className="pointer-events-none absolute right-1.5 h-3 w-3 text-muted" />
              </label>

              <select
                value={rule}
                onChange={e => { setRule(e.target.value as RuleFilter); resetPage() }}
                className="h-7 appearance-none rounded border border-border bg-base px-2 text-[11px] text-secondary outline-none focus:border-accent/60"
                aria-label="规则类型"
              >
                {RULE_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>

              <select
                value={st}
                onChange={e => { setSt(e.target.value as StFilter); resetPage() }}
                className="h-7 appearance-none rounded border border-border bg-base px-2 text-[11px] text-secondary outline-none focus:border-accent/60"
                aria-label="ST 状态"
              >
                <option value="">全部 ST</option>
                <option value="only">只看 ST</option>
                <option value="exclude">排除 ST</option>
              </select>

              <select
                value={status}
                onChange={e => changeStatus(e.target.value as StatusFilter)}
                className="h-7 appearance-none rounded border border-border bg-base px-2 text-[11px] text-secondary outline-none focus:border-accent/60"
                aria-label="交易状态"
              >
                {STATUS_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>

              <div className="relative inline-flex items-center">
                <Search className="pointer-events-none absolute left-2 h-3 w-3 text-muted" />
                <input
                  value={qInput}
                  onChange={e => setQInput(e.target.value)}
                  onKeyDown={e => {
                    if (e.key === 'Enter') { setQuery(qInput.trim()); resetPage() }
                  }}
                  placeholder="代码 / 名称"
                  className="h-7 w-36 rounded border border-border bg-base pl-7 pr-6 text-[11px] text-foreground outline-none placeholder:text-muted focus:border-accent/60"
                />
                {qInput && (
                  <button
                    type="button"
                    onClick={() => { setQInput(''); setQuery(''); resetPage() }}
                    className="absolute right-1.5 text-muted hover:text-foreground"
                    aria-label="清空搜索"
                  >
                    <X className="h-3 w-3" />
                  </button>
                )}
              </div>

              <select
                value={sort}
                onChange={e => { setSort(e.target.value as SortKey); resetPage() }}
                className="h-7 appearance-none rounded border border-border bg-base px-2 text-[11px] text-secondary outline-none focus:border-accent/60"
                aria-label="排序"
                title={`排序方向：${SORT_ORDER[sort] === 'asc' ? '升序' : '降序'}`}
              >
                {SORT_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
              <span className="text-[10px] text-muted" aria-hidden="true">
                {SORT_ORDER[sort] === 'asc' ? '↑' : '↓'}
              </span>

              {(level !== 'flagged' || status !== 'normal' || near || board || rule || st || query) && (
                <button
                  type="button"
                  onClick={() => {
                    setLevel('flagged'); setStatus('normal'); setNear('')
                    setBoard(''); setRule(''); setSt(''); setQuery(''); setQInput(''); resetPage()
                  }}
                  className="h-7 rounded border border-border px-2 text-[10px] text-muted hover:text-foreground"
                >
                  重置筛选
                </button>
              )}
            </div>

            {monitorQ.isError && (
              <div className="rounded-md border border-danger/30 bg-danger/10 px-3 py-2 text-xs text-danger">
                列表加载失败：{(monitorQ.error as Error)?.message || '请先重建快照'}
              </div>
            )}
            {monitorQ.isLoading ? (
              <div className="grid flex-1 place-items-center text-secondary"><Loader2 className="h-5 w-5 animate-spin" /></div>
            ) : (
              <RiskTable rows={monitorQ.data?.items ?? []} onOpen={setSelected} />
            )}

            <div className="flex shrink-0 items-center justify-between text-[10px] text-muted">
              <span>
                共 {monitorQ.data?.total ?? 0} 条 · 第 {monitorQ.data?.page ?? page} / {totalPages} 页
                {builtAt && <span className="ml-2 hidden sm:inline">快照构建 {builtAt}</span>}
              </span>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage(p => Math.max(1, p - 1))}
                  className="grid h-6 w-6 place-items-center rounded border border-border disabled:opacity-40"
                  aria-label="上一页"
                >
                  <ChevronLeft className="h-3 w-3" />
                </button>
                <button
                  type="button"
                  disabled={page >= totalPages}
                  onClick={() => setPage(p => Math.min(totalPages, p + 1))}
                  className="grid h-6 w-6 place-items-center rounded border border-border disabled:opacity-40"
                  aria-label="下一页"
                >
                  <ChevronRight className="h-3 w-3" />
                </button>
              </div>
            </div>

            <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 rounded-md border border-warning/25 bg-warning/10 px-3 py-1.5 text-[10px] text-secondary lg:max-w-[calc(100%_-_11rem)]">
              <span className="inline-flex items-center gap-1 font-medium text-warning">
                <AlertTriangle className="h-3 w-3" />
                口径说明
              </span>
              <span>单年财务触线只判高危（*ST），连续两年才判已触发；净资产两年为负但最新季转正标“待核”。</span>
              <span>停牌不抵消已满 20 日；成交量 120 日累计仅展示。</span>
              <span>退市整理期按简称末尾“退”识别，单独统计，不计入前瞻风险池。</span>
            </div>
          </>
        )}

        {tab === 'cases' && (
          <>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <select
                value={caseYear}
                onChange={e => setCaseYear(Number(e.target.value))}
                className="h-7 rounded border border-border bg-base px-2 text-[11px] text-secondary"
                aria-label="退市年份"
              >
                {[2026, 2025, 2024, 2023, 2022, 2021, 2020].map(y => <option key={y} value={y}>{y} 年</option>)}
              </select>
              <select
                value={caseBoard}
                onChange={e => setCaseBoard(e.target.value as DelistBoard | '')}
                className="h-7 rounded border border-border bg-base px-2 text-[11px] text-secondary"
                aria-label="案例板块"
              >
                {BOARD_OPTIONS.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
              </select>
              <span className="text-[10px] text-muted">
                共 {casesQ.data?.total ?? 0} 只 · 按退市年份与板块筛选
              </span>
            </div>
            {casesQ.isLoading ? (
              <div className="grid flex-1 place-items-center text-secondary"><Loader2 className="h-5 w-5 animate-spin" /></div>
            ) : (
              <CaseTable rows={casesQ.data?.items ?? []} />
            )}
            <div className="shrink-0 rounded-md border border-border bg-base px-3 py-2 text-[10px] leading-relaxed text-muted">
              退市原因来自交易所/公司终止上市公告，2020 年起自动分类；公告未复述原因的少数样本归为“其他/未识别”。分类只作检索标签，最终以交易所公告为准。
            </div>
          </>
        )}
      </div>

      <footer className="shrink-0 border-t border-border px-5 pr-20 py-1.5 text-[10px] text-muted">
        数据来源：本地日线 + 利润表/资产负债表 + 总股本；仅做量化预筛，不构成退市结论或投资建议。
        <Link to="/data" className="ml-2 text-accent hover:underline">查看数据覆盖</Link>
      </footer>

      {selected && (
        <DelistDetailDrawer
          symbol={selected.symbol}
          name={selected.name}
          onClose={() => setSelected(null)}
        />
      )}
    </div>
  )
}
