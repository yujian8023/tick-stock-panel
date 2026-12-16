/**
 * 可转债条款事件中心（P3-2）
 *
 * 四类事件 → 三档：
 *   强赎、下修实际 → 风险提示（退出/不追买）
 *   下修提议、回售 → 观察项（只提示，不生成买入信号）
 *   机会卡 → 当前为空：P3-1 系列没有找到扣成本后稳定的正向边缘
 *
 * 页面只消费后端 /api/convertible-bond/events 的读模型，不在前端重算事件或补造回售价。
 */
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Bell,
  BellOff,
  CalendarDays,
  CheckCircle2,
  ExternalLink,
  Eye,
  Info,
  Loader2,
  RefreshCw,
  Target,
} from 'lucide-react'
import { PageHeader } from '@/components/PageHeader'
import { ErrorState } from '@/components/ErrorState'
import { BondPreviewDialog } from '@/components/BondPreviewDialog'
import { StockPreviewDialog } from '@/components/StockPreviewDialog'
import { api, type CbDualLowRow, type CbEventItem, type CbEventTier, type CbEventType } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { toast } from '@/components/Toast'
import { setPageContext } from '@/custom/assistant/store'

const cardCls =
  'rounded-card border border-border bg-surface/80 shadow-[0_1px_2px_hsl(var(--border)/0.4)] backdrop-blur-sm'

/**
 * 条款事件只带转债代码/名称和正股代码，没有双低快照字段。
 * 预览弹窗仍复用 BondPreviewDialog；快照字段留空，由日 K 提供最新价格。
 */
function toBondPreviewRow(ev: CbEventItem): CbDualLowRow {
  return {
    rank: 0,
    code: ev.code,
    name: ev.name,
    stock_code: ev.stock_code || null,
    stock_name: null,
    price: null,
    stock_price: null,
    convert_price: null,
    convert_value: null,
    premium_rt: null,
    dblow: null,
    amount_est: null,
    rating: null,
    curr_iss_amt: null,
    convert_dt: null,
    maturity_dt: null,
    redeem_dt: null,
    adjust_count_days: null,
    stale: false,
  }
}

const TIER_STYLE: Record<CbEventTier, { badge: string; dot: string; bar: string }> = {
  risk: {
    badge: 'bg-danger/10 text-danger border-danger/25',
    dot: 'bg-danger',
    bar: 'bg-danger',
  },
  watch: {
    badge: 'bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/25',
    dot: 'bg-amber-500',
    bar: 'bg-amber-500',
  },
  opportunity: {
    badge: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400 border-emerald-500/25',
    dot: 'bg-emerald-500',
    bar: 'bg-emerald-500',
  },
}

const EVENT_STYLE: Record<CbEventType, string> = {
  redeem: 'bg-danger/10 text-danger',
  downward_actual: 'bg-danger/10 text-danger',
  downward_proposal: 'bg-violet-500/10 text-violet-600 dark:text-violet-400',
  put: 'bg-sky-500/10 text-sky-600 dark:text-sky-400',
}

const TIER_TABS: { key: 'all' | CbEventTier; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'risk', label: '风险提示' },
  { key: 'watch', label: '观察项' },
  { key: 'opportunity', label: '机会卡' },
]

const TYPE_TABS: { key: 'all' | CbEventType; label: string }[] = [
  { key: 'all', label: '全部类型' },
  { key: 'redeem', label: '强赎' },
  { key: 'downward_actual', label: '下修实施' },
  { key: 'downward_proposal', label: '下修提议' },
  { key: 'put', label: '回售' },
]

const WINDOWS = [30, 90, 180]

function fmtDay(day: string | null | undefined) {
  if (!day) return '—'
  return day.slice(0, 10)
}

function fmtGenerated(ts: string | null | undefined) {
  if (!ts) return '—'
  return ts.replace('T', ' ').slice(0, 16)
}

function TierBadge({ tier, label }: { tier: CbEventTier; label: string }) {
  const s = TIER_STYLE[tier]
  return (
    <span className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10.5px] font-medium ${s.badge}`}>
      <span className={`h-1.5 w-1.5 rounded-full ${s.dot}`} />
      {label}
    </span>
  )
}

function StatCard({ label, value, hint, tone }: {
  label: string
  value: number
  hint: string
  tone: CbEventTier | 'total'
}) {
  const color = tone === 'total'
    ? 'text-foreground'
    : tone === 'risk'
      ? 'text-danger'
      : tone === 'watch'
        ? 'text-amber-600 dark:text-amber-400'
        : 'text-emerald-600 dark:text-emerald-400'
  return (
    <div className={`${cardCls} px-3 py-2.5`}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-[11px] text-muted">{label}</span>
        {tone !== 'total' && <span className={`h-1 w-8 rounded-full ${TIER_STYLE[tone].bar}`} />}
      </div>
      <div className={`mt-1 text-[22px] font-semibold tabular-nums ${color}`}>{value}</div>
      <div className="mt-0.5 text-[10px] leading-4 text-muted">{hint}</div>
    </div>
  )
}

function NoOpportunity() {
  return (
    <div className={`${cardCls} mx-auto mt-4 max-w-xl px-5 py-8 text-center`}>
      <Target className="mx-auto h-9 w-9 text-muted" strokeWidth={1.5} />
      <h3 className="mt-3 text-[15px] font-medium text-foreground">当前没有机会卡</h3>
      <p className="mt-2 text-[12px] leading-relaxed text-secondary">
        P3-1b/1d/1e 的事件研究里，四类条款事件扣掉成本后都没有稳定的正向边缘：
        强赎与下修实施是负边缘，下修提议只在 2024 年单年有效，回售正折价只有 8/268 个周期。
        因此这里只保留风险提示和观察项，不把历史噪声包装成买入建议。
      </p>
      <div className="mt-4 flex flex-wrap justify-center gap-2 text-[10.5px] text-muted">
        <span className="rounded border border-border px-2 py-1">强赎退出风险</span>
        <span className="rounded border border-border px-2 py-1">下修后跑输</span>
        <span className="rounded border border-border px-2 py-1">回售折价观察</span>
      </div>
    </div>
  )
}

export function ConvertibleBondEvents() {
  const qc = useQueryClient()
  const [days, setDays] = useState(90)
  const [tier, setTier] = useState<'all' | CbEventTier>('all')
  const [eventType, setEventType] = useState<'all' | CbEventType>('all')
  /** 转债预览目标；与正股预览互斥，同一时间只开一个 */
  const [bondPreview, setBondPreview] = useState<CbDualLowRow | null>(null)
  const [bondPreviewNote, setBondPreviewNote] = useState<string | null>(null)
  const [stockPreview, setStockPreview] = useState<{ symbol: string; name: string } | null>(null)

  const { data, isLoading, isError, isFetching, refetch } = useQuery({
    queryKey: ['cb-events', days, tier, eventType],
    queryFn: () => api.cbEvents({ days, tier, type: eventType }),
    staleTime: 5 * 60 * 1000,
  })

  const alertQuery = useQuery({
    queryKey: QK.cbAlertSettings,
    queryFn: api.cbAlertSettings,
    staleTime: 30_000,
  })
  const toggleAlert = useMutation({
    mutationFn: (enabled: boolean) => api.updateCbAlertSettings(enabled),
    onSuccess: (settings) => {
      qc.setQueryData(QK.cbAlertSettings, settings)
      toast(settings.enabled ? '条款提醒已开启' : '条款提醒已关闭', 'success')
    },
  })
  const alertEnabled = alertQuery.data?.enabled ?? false
  const alertDisabled = alertQuery.isLoading || alertQuery.isError || toggleAlert.isPending

  const stats = data?.stats
  const items: CbEventItem[] = data?.items ?? []

  // 同一转债可能有多条事件；预览左右切换按券去重，保留当前窗口内首次出现的顺序。
  const bondNavList = useMemo(() => {
    const seen = new Set<string>()
    const rows: CbDualLowRow[] = []
    for (const ev of items) {
      if (seen.has(ev.code)) continue
      seen.add(ev.code)
      rows.push(toBondPreviewRow(ev))
    }
    return rows
  }, [items])

  const openBondPreview = (ev: CbEventItem) => {
    const row = bondNavList.find(r => r.code === ev.code)
    if (!row) return
    setStockPreview(null)
    setBondPreview(row)
    setBondPreviewNote(`条款事件 · ${ev.event_label} · ${ev.event_date} · ${ev.status}`)
  }

  useEffect(() => {
    setPageContext({
      page: '可转债条款事件中心',
      route: '/convertible-bond/events',
      page_data: {
        window_days: days,
        tier,
        event_type: eventType,
        total: stats?.total ?? null,
        risk: stats?.risk ?? null,
        watch: stats?.watch ?? null,
        opportunity: stats?.opportunity ?? null,
        visible_count: items.length,
        latest_events: items.slice(0, 5).map(x =>
          `${x.event_date} ${x.tier} ${x.event_label} ${x.name}(${x.code}) ${x.status}`,
        ).join(' | '),
      },
    }, '/convertible-bond/events')
  }, [days, tier, eventType, stats?.total, stats?.risk, stats?.watch, stats?.opportunity, items])

  const headRight = (
    <div className="flex items-center gap-2">
      <button
        type="button"
        onClick={() => toggleAlert.mutate(!alertEnabled)}
        disabled={alertDisabled}
        title={
          alertQuery.isError ? '提醒设置暂不可用'
          : alertEnabled ? '关闭转债条款风险提醒' : '开启后只推强赎和下修实施'
        }
        className={`inline-flex h-7 items-center gap-1 rounded border px-2 text-[11px] transition-colors disabled:opacity-50 ${
          alertEnabled
            ? 'border-accent/40 bg-accent/10 text-accent'
            : 'border-border text-secondary hover:bg-elevated'
        }`}
      >
        {toggleAlert.isPending
          ? <Loader2 className="h-3 w-3 animate-spin" />
          : alertEnabled ? <Bell className="h-3 w-3" /> : <BellOff className="h-3 w-3" />}
        {alertEnabled ? '提醒已开' : '开启提醒'}
      </button>
      <CalendarDays className="h-3.5 w-3.5 text-muted" />
      <select
        value={days}
        onChange={e => setDays(Number(e.target.value))}
        className="h-7 rounded border border-border bg-surface px-2 text-[11px] text-foreground outline-none focus:border-accent"
        aria-label="回看窗口"
      >
        {WINDOWS.map(d => <option key={d} value={d}>近 {d} 天</option>)}
      </select>
      <button
        type="button"
        onClick={() => refetch()}
        disabled={isFetching}
        className="inline-flex h-7 items-center gap-1 rounded border border-border px-2 text-[11px] text-secondary transition-colors hover:bg-elevated disabled:opacity-50"
      >
        <RefreshCw className={`h-3 w-3 ${isFetching ? 'animate-spin' : ''}`} />
        刷新
      </button>
    </div>
  )

  return (
    <>
      <PageHeader
        title="条款事件中心"
        subtitle={`强赎 / 下修 / 回售统一分档 · 窗口 ${fmtDay(data?.window.start)} ~ ${fmtDay(data?.window.end)} · 生成 ${fmtGenerated(data?.generated_at)}`}
        right={headRight}
      />

      <div className="px-4 py-3">
        <div className="mb-3 flex items-start gap-2 rounded-card border border-border bg-elevated/35 px-3 py-2.5 text-[11px] leading-relaxed text-secondary">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-accent" />
          <p>
            <b className="text-foreground">当前只上线风险提示与观察项。</b>
            强赎是退出/停牌风险，下修实施后历史跑输，下修提议和回售只做事件观察；
            机会卡固定为空，避免把负边缘或 2024 单年样本写成买入信号。强赎/回售/下修提议的事件日取窗口内首次提示，最新公告列为最新提示；下修实施按转股价生效日。
            <b className="text-foreground">条款提醒默认关闭</b>，点右上角开启后只推强赎/下修实施。
          </p>
        </div>

        <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
          <StatCard label="全部事件" value={stats?.total ?? 0} hint={`近 ${days} 天，可映射公告`} tone="total" />
          <StatCard label="风险提示" value={stats?.risk ?? 0} hint="强赎 + 下修实施" tone="risk" />
          <StatCard label="观察项" value={stats?.watch ?? 0} hint="下修提议 + 回售" tone="watch" />
          <StatCard label="机会卡" value={stats?.opportunity ?? 0} hint="暂无稳定正边缘" tone="opportunity" />
        </div>

        <div className={`${cardCls} mb-3 p-2.5`}>
          <div className="flex flex-wrap items-center gap-1.5">
            {TIER_TABS.map(t => (
              <button
                key={t.key}
                type="button"
                onClick={() => setTier(t.key)}
                className={`rounded-full border px-2.5 py-1 text-[11px] transition-colors ${
                  tier === t.key
                    ? 'border-accent/40 bg-accent/10 text-accent'
                    : 'border-border text-secondary hover:bg-elevated/60'
                }`}
              >
                {t.label}
                <span className="ml-1 tabular-nums text-muted">
                  {t.key === 'all' ? stats?.total ?? 0 : stats?.[t.key] ?? 0}
                </span>
              </button>
            ))}
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1.5 border-t border-border/50 pt-2">
            {TYPE_TABS.map(t => (
              <button
                key={t.key}
                type="button"
                onClick={() => setEventType(t.key)}
                className={`rounded border px-2 py-0.5 text-[10.5px] transition-colors ${
                  eventType === t.key
                    ? 'border-accent/40 bg-accent/10 text-accent'
                    : 'border-border text-muted hover:bg-elevated/60'
                }`}
              >
                {t.label}
                <span className="ml-1 tabular-nums text-muted">
                  {t.key === 'all' ? stats?.total ?? 0 : stats?.by_type?.[t.key] ?? 0}
                </span>
              </button>
            ))}
          </div>
        </div>

        {isLoading ? (
          <div className="grid place-items-center py-16 text-muted">
            <Loader2 className="h-5 w-5 animate-spin" />
            <span className="mt-2 text-[11px]">加载条款事件…</span>
          </div>
        ) : isError ? (
          <ErrorState
            title="条款事件加载失败"
            hint="本地可转债库或公告表暂不可读，请确认数据管道已更新后重试。"
            retrying={isFetching}
            onRetry={() => refetch()}
          />
        ) : tier === 'opportunity' ? (
          <NoOpportunity />
        ) : items.length === 0 ? (
          <div className={`${cardCls} grid place-items-center px-6 py-14 text-center`}>
            <CheckCircle2 className="h-9 w-9 text-muted" strokeWidth={1.5} />
            <h3 className="mt-3 text-[15px] font-medium text-foreground">这个窗口没有匹配事件</h3>
            <p className="mt-1.5 text-[12px] text-secondary">可以放宽到近 180 天，或把事件类型切回“全部类型”。</p>
          </div>
        ) : (
          <div className={`${cardCls} overflow-hidden`}>
            <div className="flex items-center justify-between border-b border-border/60 px-3 py-2">
              <div className="flex items-center gap-1.5 text-[11px] text-muted">
                <Eye className="h-3.5 w-3.5 text-accent" />
                共 <span className="font-medium text-foreground">{data?.count ?? items.length}</span> 条；按事件日倒序，同日风险优先
              </div>
              <div className="hidden text-[10px] text-muted sm:block">公告链接直达巨潮 PDF</div>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[820px] border-collapse text-left text-[12px]">
                <thead>
                  <tr className="bg-elevated/30 text-[10.5px] text-muted">
                    <th className="px-3 py-2 font-normal whitespace-nowrap">事件日</th>
                    <th className="px-2 py-2 font-normal whitespace-nowrap">档位</th>
                    <th className="px-2 py-2 font-normal whitespace-nowrap">转债</th>
                    <th className="px-2 py-2 font-normal">事件与说明</th>
                    <th className="px-2 py-2 font-normal whitespace-nowrap">关键数据</th>
                    <th className="px-3 py-2 font-normal whitespace-nowrap">最新公告</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((x, i) => (
                    <tr key={`${x.code}-${x.event_type}-${x.event_date}-${x.announcement_id ?? i}`} className="border-t border-border/45 align-top hover:bg-elevated/25">
                      <td className="px-3 py-2.5 whitespace-nowrap tabular-nums">
                        <div className="text-foreground">{fmtDay(x.event_date)}</div>
                        {x.notice_date && x.notice_date !== x.event_date && (
                          <div className="mt-0.5 text-[10px] text-muted">公告 {fmtDay(x.notice_date)}</div>
                        )}
                      </td>
                      <td className="px-2 py-2.5 whitespace-nowrap">
                        <TierBadge tier={x.tier} label={x.tier_label} />
                      </td>
                      <td className="px-2 py-2.5 whitespace-nowrap">
                        <button
                          type="button"
                          onClick={() => openBondPreview(x)}
                          className="group -mx-1 rounded px-1 py-0.5 text-left transition-colors hover:bg-elevated/60"
                          title="打开转债预览（日K / 分时）"
                        >
                          <div className="font-medium text-foreground group-hover:text-accent">{x.name}</div>
                          <div className="mt-0.5 font-mono text-[10.5px] text-muted group-hover:text-accent/80">{x.code}</div>
                        </button>
                      </td>
                      <td className="max-w-[420px] px-2 py-2.5">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${EVENT_STYLE[x.event_type]}`}>{x.event_label}</span>
                          <span className="rounded border border-border px-1.5 py-0.5 text-[10px] text-muted">{x.status}</span>
                        </div>
                        <div className="mt-1 line-clamp-2 text-[11.5px] leading-5 text-foreground" title={x.title}>{x.title}</div>
                        <div className="mt-0.5 line-clamp-2 text-[10.5px] leading-4 text-muted" title={x.summary}>{x.summary}</div>
                        <div className="mt-1 text-[10px] leading-4 text-secondary">
                          <span className="text-muted">动作：</span>{x.action}
                        </div>
                      </td>
                      <td className="px-2 py-2.5 whitespace-nowrap">
                        {x.metric_value ? (
                          <>
                            <div className="text-[10px] text-muted">{x.metric_label}</div>
                            <div className="mt-0.5 font-mono text-[11px] text-foreground">{x.metric_value}</div>
                            {x.change_pct != null && (
                              <div className={`mt-0.5 font-mono text-[10.5px] ${x.change_pct < 0 ? 'text-bear' : 'text-danger'}`}>
                                {x.change_pct > 0 ? '+' : ''}{x.change_pct.toFixed(2)}%
                              </div>
                            )}
                          </>
                        ) : <span className="text-muted">—</span>}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        {x.source_url ? (
                          <a
                            href={x.source_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1 text-[11px] text-accent hover:underline"
                          >
                            查看 <ExternalLink className="h-3 w-3" />
                          </a>
                        ) : <span className="text-[11px] text-muted">—</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}

        <details className={`${cardCls} mt-3 px-3 py-2.5 text-[11px] text-secondary`}>
          <summary className="flex cursor-pointer list-none items-center gap-1.5 text-foreground">
            <AlertTriangle className="h-3.5 w-3.5 text-amber-500" />
            四类事件为什么只做风险/观察？
          </summary>
          <div className="mt-2 space-y-1.5 leading-relaxed">
            <p><b className="text-foreground">强赎（P3-1d-3）：</b>公告后 T+1 买入 10 日 -1.13%（t -2.22），持有到最后交易日 -1.02%；只做退出风险提示。</p>
            <p><b className="text-foreground">下修实施（P3-1d-1）：</b>T+1 买入 10 日 -0.58%（t -2.78）、20 日 -0.64%；下修后不追买，不等于“下修利好”。</p>
            <p><b className="text-foreground">下修提议（P3-1d-2）：</b>10 日 +1.01%，但剔除 2024 后仅 +0.10%，2026 样本外 +0.19%；配对样本还有“事后已知会实施”的选择偏差。</p>
            <p><b className="text-foreground">回售（P3-1d-4 / P3-1e）：</b>公告后 10 日 +0.01%（净 -0.09%）；268 个回售周期只有 8 个正折价且全在 2024，未建模信用风险与申报失败。</p>
            <p className="text-muted">事件表只做信息整理，不构成投资建议；公告原文与申报期以巨潮 PDF 为准。</p>
          </div>
        </details>

        <BondPreviewDialog
          row={bondPreview}
          navList={bondNavList}
          note={bondPreviewNote ?? undefined}
          onClose={() => { setBondPreview(null); setBondPreviewNote(null) }}
          onNavigate={(row) => {
            setBondPreview(row)
            const ev = items.find(i => i.code === row.code)
            setBondPreviewNote(ev ? `条款事件 · ${ev.event_label} · ${ev.event_date} · ${ev.status}` : null)
          }}
          onOpenStock={(symbol, name) => {
            setBondPreview(null)
            setBondPreviewNote(null)
            setStockPreview({ symbol, name: name ?? symbol })
          }}
        />

        <StockPreviewDialog
          symbol={stockPreview?.symbol ?? null}
          name={stockPreview?.name}
          onClose={() => setStockPreview(null)}
        />
      </div>
    </>
  )
}
