import { useState } from 'react'
import { Link } from 'react-router-dom'
import { motion, AnimatePresence } from 'framer-motion'
import { CalendarDays, TrendingUp, FileText, Wallet, Activity, Sparkles, AlertTriangle, Loader2, ChartPie, Users, Network } from 'lucide-react'
import {
  useFinancialMetrics,
  useFinancialIncome,
  useFinancialBalanceSheet,
  useFinancialCashFlow,
  useFinancialShares,
  useFinancialSharesBackfill,
  useFinancialHolders,
  useFinancialHoldersBackfill,
  useFinancialRedflags,
} from '@/lib/useFinancials'
import { useIsAdmin } from '@/lib/useSharedQueries'
import { fmtPrice, fmtBigNum, fmtDate } from '@/lib/format'
import { Skeleton } from '@/components/data/Skeleton'
import { startAnalysis, findLatestHistoryReport, openHistoryReport } from '@/lib/aiReportStore'
import { toast } from '@/components/Toast'

interface Props {
  symbol: string
  name: string
}

type TabKey = 'metrics' | 'income' | 'balance_sheet' | 'cash_flow' | 'shares' | 'holders'

const TABS: { key: TabKey; label: string; icon: typeof TrendingUp }[] = [
  { key: 'metrics', label: '核心指标', icon: TrendingUp },
  { key: 'income', label: '利润表', icon: FileText },
  { key: 'balance_sheet', label: '资产负债表', icon: Wallet },
  { key: 'cash_flow', label: '现金流量表', icon: Activity },
  { key: 'shares', label: '股本', icon: ChartPie },
  { key: 'holders', label: '十大股东', icon: Users },
]

// 字段定义:键 → (中文名, 格式化类型)
// pct=百分点(存的是 12.3 表示 12.3%); amount=金额(元,转亿/万亿); perShare=每股; num=普通数值(保留2位)
type FmtType = 'pct' | 'amount' | 'perShare' | 'num' | 'text' | 'date' | 'share'
type FieldDef = { label: string; fmt: FmtType; group?: string; get?: (row: any) => any }

const FIELD_DEFS: Record<TabKey, FieldDef[]> = {
  holders: [],
  metrics: [
    { label: '基本每股收益 EPS', fmt: 'perShare', key: 'eps_basic' } as any,
    { label: '稀释每股收益 EPS', fmt: 'perShare', key: 'eps_diluted' } as any,
    { label: '每股净资产 BPS', fmt: 'perShare', key: 'bps' } as any,
    { label: '每股经营现金流', fmt: 'perShare', key: 'ocfps' } as any,
    { label: '净资产收益率 ROE', fmt: 'pct', key: 'roe' } as any,
    { label: '稀释 ROE', fmt: 'pct', key: 'roe_diluted' } as any,
    { label: '总资产收益率 ROA', fmt: 'pct', key: 'roa' } as any,
    { label: '销售毛利率', fmt: 'pct', key: 'gross_margin' } as any,
    { label: '销售净利率', fmt: 'pct', key: 'net_margin' } as any,
    { label: '资产负债率', fmt: 'pct', key: 'debt_to_asset_ratio' } as any,
    { label: '营业收入同比增长', fmt: 'pct', key: 'revenue_yoy' } as any,
    { label: '净利润同比增长', fmt: 'pct', key: 'net_income_yoy' } as any,
    { label: '经营现金/营收', fmt: 'pct', key: 'operating_cash_to_revenue' } as any,
    { label: '存货周转率', fmt: 'num', key: 'inventory_turnover' } as any,
  ],
  income: [
    { label: '营业收入', fmt: 'amount', key: 'revenue' } as any,
    { label: '营业成本', fmt: 'amount', key: 'operating_cost' } as any,
    { label: '营业利润', fmt: 'amount', key: 'operating_profit' } as any,
    { label: '销售费用', fmt: 'amount', key: 'selling_expense' } as any,
    { label: '管理费用', fmt: 'amount', key: 'admin_expense' } as any,
    { label: '研发费用', fmt: 'amount', key: 'rd_expense' } as any,
    { label: '财务费用', fmt: 'amount', key: 'financial_expense' } as any,
    { label: '营业外收入', fmt: 'amount', key: 'non_operating_income' } as any,
    { label: '营业外支出', fmt: 'amount', key: 'non_operating_expense' } as any,
    { label: '利润总额', fmt: 'amount', key: 'total_profit' } as any,
    { label: '所得税', fmt: 'amount', key: 'income_tax' } as any,
    { label: '净利润', fmt: 'amount', key: 'net_income' } as any,
    { label: '归母净利润', fmt: 'amount', key: 'net_income_attributable' } as any,
    { label: '扣非净利润', fmt: 'amount', key: 'net_income_deducted' } as any,
    { label: '基本每股收益', fmt: 'perShare', key: 'basic_eps' } as any,
    { label: '稀释每股收益', fmt: 'perShare', key: 'diluted_eps' } as any,
  ],
  balance_sheet: [
    { label: '资产总计', fmt: 'amount', key: 'total_assets' } as any,
    { label: '流动资产合计', fmt: 'amount', key: 'total_current_assets' } as any,
    { label: '非流动资产合计', fmt: 'amount', key: 'total_non_current_assets' } as any,
    { label: '货币资金', fmt: 'amount', key: 'cash_and_equivalents' } as any,
    { label: '应收账款', fmt: 'amount', key: 'accounts_receivable' } as any,
    { label: '存货', fmt: 'amount', key: 'inventory' } as any,
    { label: '固定资产', fmt: 'amount', key: 'fixed_assets' } as any,
    { label: '无形资产', fmt: 'amount', key: 'intangible_assets' } as any,
    { label: '商誉', fmt: 'amount', key: 'goodwill' } as any,
    { label: '负债合计', fmt: 'amount', key: 'total_liabilities' } as any,
    { label: '流动负债合计', fmt: 'amount', key: 'total_current_liabilities' } as any,
    { label: '非流动负债合计', fmt: 'amount', key: 'total_non_current_liabilities' } as any,
    { label: '短期借款', fmt: 'amount', key: 'short_term_borrowing' } as any,
    { label: '长期借款', fmt: 'amount', key: 'long_term_borrowing' } as any,
    { label: '应付账款', fmt: 'amount', key: 'accounts_payable' } as any,
    { label: '所有者权益合计', fmt: 'amount', key: 'total_equity' } as any,
    { label: '归母所有者权益', fmt: 'amount', key: 'equity_attributable' } as any,
    { label: '未分配利润', fmt: 'amount', key: 'retained_earnings' } as any,
    { label: '少数股东权益', fmt: 'amount', key: 'minority_interest' } as any,
  ],
  cash_flow: [
    { label: '经营活动现金流净额', fmt: 'amount', key: 'net_operating_cash_flow' } as any,
    { label: '投资活动现金流净额', fmt: 'amount', key: 'net_investing_cash_flow' } as any,
    { label: '筹资活动现金流净额', fmt: 'amount', key: 'net_financing_cash_flow' } as any,
    { label: '固定资产/无形资产投资', fmt: 'amount', key: 'capex' } as any,
    { label: '现金及等价物净增加额', fmt: 'amount', key: 'net_cash_change' } as any,
  ],
  shares: [
    { label: '总股本', fmt: 'amount', key: 'total_shares' } as any,
    { label: '流通股本', fmt: 'amount', key: 'float_shares' } as any,
    { label: '限售股本', fmt: 'amount', key: 'limited_shares' } as any,
    {
      label: '流通占比',
      fmt: 'pct',
      key: 'float_ratio',
      get: (row: any) =>
        row?.total_shares > 0 && row?.float_shares != null
          ? (row.float_shares / row.total_shares) * 100
          : null,
    } as any,
    { label: '总股本变动', fmt: 'amount', key: 'total_shares_change' } as any,
    { label: '流通股本变动', fmt: 'amount', key: 'float_shares_change' } as any,
    { label: '变动原因', fmt: 'text', key: 'change_reason' } as any,
    { label: '公告日期', fmt: 'date', key: 'announce_date' } as any,
    { label: '上市日期', fmt: 'date', key: 'listing_date' } as any,
  ],
}

type ShareCol = { key: string; label: string; fmt: FmtType; align?: 'right'; get?: (row: any) => any; title?: (row: any) => string }

const SHARE_COLS: ShareCol[] = [
  {
    key: 'period_end',
    label: '报告期',
    fmt: 'date',
    title: (row: any) => (row?.listing_date ? `股份上市日：${row.listing_date}` : ''),
  },
  { key: 'total_shares', label: '总股本', fmt: 'share', align: 'right' },
  { key: 'float_shares', label: '流通股本', fmt: 'share', align: 'right' },
  { key: 'limited_shares', label: '限售股本', fmt: 'share', align: 'right' },
  {
    key: 'float_ratio',
    label: '流通占比',
    fmt: 'pct',
    align: 'right',
    get: (row: any) =>
      row?.total_shares > 0 && row?.float_shares != null
        ? (row.float_shares / row.total_shares) * 100
        : null,
  },
  { key: 'float_shares_change', label: '流通变动', fmt: 'share', align: 'right' },
  { key: 'total_shares_change', label: '总股本变动', fmt: 'share', align: 'right' },
  { key: 'change_reason', label: '变动原因', fmt: 'text' },
  { key: 'announce_date', label: '公告日期', fmt: 'date' },
]

function fmtHolderChange(row: any): string {
  const text = row?.change_text
  if (text == null || text === '') return '—'
  const n = Number(text)
  if (Number.isFinite(n)) return `${n > 0 ? '+' : ''}${formatValue(n, 'share')}`
  return String(text)
}

function formatValue(v: any, fmt: FmtType): string {
  if (v == null || v === '') return '—'
  switch (fmt) {
    case 'share': {
      const n = Number(v)
      if (Number.isNaN(n)) return '—'
      const abs = Math.abs(n)
      if (abs >= 1e8) return `${(n / 1e8).toFixed(2)}亿股`
      if (abs >= 1e4) return `${(n / 1e4).toFixed(2)}万股`
      return `${Math.round(n)}股`
    }
    case 'text':
      return String(v)
    case 'date':
      return fmtDate(String(v).slice(0, 10))

    case 'pct':
      // 存储的是百分点(12.3 表示 12.3%),直接保留2位 + %
      return `${v.toFixed(2)}%`
    case 'amount':
      // 金额(元)→ 亿/万亿;保留负号
      return fmtBigNum(v)
    case 'perShare':
      return fmtPrice(v, 2)
    case 'num':
    default:
      return Number.isNaN(v) ? '—' : v.toFixed(2)
  }
}

export function StockFinancialDetail({ symbol, name }: Props) {
  const [tab, setTab] = useState<TabKey>('metrics')
  // AI 分析:点击时检查历史,若已有同标的报告则二次确认
  const [checking, setChecking] = useState(false)
  const [confirmReport, setConfirmReport] = useState<{ id: string; created_at: string; focus: string } | null>(null)

  const handleAiClick = async () => {
    if (checking) return
    setChecking(true)
    try {
      const latest = await findLatestHistoryReport(symbol)
      if (latest) {
        // 有历史报告 → 弹二次确认
        setConfirmReport({ id: latest.id, created_at: latest.created_at, focus: latest.focus })
      } else {
        // 无历史 → 直接分析
        await doAnalysis()
      }
    } catch {
      // 查询失败不阻塞,直接分析
      await doAnalysis()
    } finally {
      setChecking(false)
    }
  }

  const doAnalysis = async () => {
    const r = await startAnalysis(symbol, name)
    if (r.error) toast(r.error, 'error')
  }

  const metrics = useFinancialMetrics(symbol)
  const income = useFinancialIncome(symbol)
  const balance = useFinancialBalanceSheet(symbol)
  const cashFlow = useFinancialCashFlow(symbol)
  const shares = useFinancialShares(symbol)
  const redflags = useFinancialRedflags(symbol)
  const isAdmin = useIsAdmin()
  const backfillShares = useFinancialSharesBackfill()
  const [holderBoard, setHolderBoard] = useState<'total' | 'float'>('total')
  const [holderExpanded, setHolderExpanded] = useState(false)
  const holders = useFinancialHolders(symbol, holderBoard)
  const backfillHolders = useFinancialHoldersBackfill()
  const [showFlags, setShowFlags] = useState(false)

  const queryMap = {
    metrics: metrics,
    income: income,
    balance_sheet: balance,
    cash_flow: cashFlow,
    shares: shares,
    holders: holders,
  } as const

  const current = queryMap[tab]
  // 按 period_end 降序(最新在前);同步默认 latest_only,通常只有1期
  const allRows = (current.data?.data ?? []).slice().sort((a, b) =>
    (b.period_end ?? '').localeCompare(a.period_end ?? '')
  )
  // 股本为「变动事件」序列, 可能上百期; 只渲染最近 24 期避免页面过长
  const SHARE_ROWS_LIMIT = 24
  const rows = tab === 'shares' ? allRows.slice(0, SHARE_ROWS_LIMIT) : allRows
  const fieldDefs = FIELD_DEFS[tab]

  // 股东数据已按 period_end desc / rank asc 排序
  const holderRows = holders.data?.data ?? []
  const holderPeriods = Array.from(new Set(holderRows.map(r => r.period_end)))
  const holderVisiblePeriods = holderExpanded ? holderPeriods : holderPeriods.slice(0, 1)

  // 头部报告期信息取最新一期(优先用当前 tab,兜底用 metrics)
  const latestPeriod = rows[0]?.period_end ?? metrics.data?.data?.[0]?.period_end ?? null
  const latestAnnounce = tab === 'holders'
    ? (holderRows[0]?.notice_date ?? null)
    : (rows[0]?.announce_date ?? metrics.data?.data?.[0]?.announce_date ?? null)

  // 规则预筛结果: 只做风险提示, 不用"造假"字样
  const rf = redflags.data
  const rfTone =
    rf?.level === 'high'
      ? 'border-red-400/30 bg-red-400/10 text-red-300 hover:bg-red-400/20'
      : rf?.level === 'medium'
        ? 'border-amber-400/30 bg-amber-400/10 text-amber-300 hover:bg-amber-400/20'
        : rf?.level === 'loss'
          ? 'border-border bg-elevated text-muted hover:bg-elevated/70'
          : 'border-emerald-400/30 bg-emerald-400/10 text-emerald-300 hover:bg-emerald-400/20'
  const rfLabel = !rf
    ? ''
    : rf.level === 'loss'
      ? '财务质量 · 亏损标的'
      : `财务质量 ${rf.score} · ${rf.level === 'high' ? '高风险' : rf.level === 'medium' ? '中风险' : '低风险'}`

  return (
    <div className="rounded-card border border-border bg-surface overflow-hidden">
      {/* 头部:标的 + 报告期 */}
      <div className="px-5 py-4 border-b border-border flex items-center gap-3 flex-wrap">
        <div className="flex items-baseline gap-2 min-w-0">
          <span className="text-lg font-semibold text-foreground">{name}</span>
          <span className="text-xs font-mono text-muted">{symbol}</span>
        </div>
        <div className="flex items-center gap-2 ml-auto">
          {rf && rf.level !== 'unknown' && (
            <button
              onClick={() => setShowFlags(v => !v)}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-btn text-[11px] font-medium border transition-all shrink-0 ${rfTone}`}
              title={`规则预筛 ${rf.as_of ?? ''}，点击查看疑点明细（${rf.flags.length} 条）`}
            >
              <AlertTriangle className="h-3 w-3" />
              {rfLabel}
              {rf.flags.length > 0 && <span className="opacity-80">· {rf.flags.length} 疑点</span>}
            </button>
          )}
          <button
            onClick={handleAiClick}
            disabled={checking}
            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-btn text-[11px] font-medium border border-purple-400/30 bg-purple-400/10 text-purple-300 hover:bg-purple-400/20 hover:border-purple-400/40 transition-all shrink-0 disabled:opacity-50"
            title="AI 财务分析"
          >
            {checking ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
            AI 财务分析
          </button>
          {latestPeriod && (
            <div className="flex items-center gap-1.5 text-xs text-secondary">
              <CalendarDays className="h-3.5 w-3.5" />
              <span>报告期 <span className="font-mono">{latestPeriod}</span></span>
              {latestAnnounce && (
                <span className="text-muted">· 披露 {fmtDate(latestAnnounce)}</span>
              )}
            </div>
          )}
        </div>
      </div>

      {showFlags && rf && (
        <div className="px-5 py-3 border-b border-border bg-elevated/30">
          <div className="flex items-center justify-between mb-2">
            <span className="text-xs text-secondary">
              财务质量预筛 · 报告期 <span className="font-mono">{rf.as_of ?? '—'}</span>
            </span>
            <span className="text-[11px] text-muted">{rf.flags.length} 条疑点</span>
          </div>
          {rf.flags.length === 0 ? (
            <p className="text-xs text-muted">规则未命中疑点。</p>
          ) : (
            <ul className="space-y-2">
              {rf.flags.map(f => (
                <li key={f.id} className="text-xs">
                  <div className="flex items-center gap-1.5 flex-wrap">
                    <span
                      className={`inline-block h-1.5 w-1.5 rounded-full ${
                        f.level === 'high' ? 'bg-red-400' : f.level === 'medium' ? 'bg-amber-400' : 'bg-blue-400'
                      }`}
                    />
                    <span className="font-medium text-foreground">{f.name}</span>
                    <span className="text-muted">{f.id} · {f.threshold}</span>
                  </div>
                  <p className="text-secondary mt-0.5 pl-3">{f.evidence}</p>
                  <p className="text-muted pl-3">{f.basis}</p>
                </li>
              ))}
            </ul>
          )}
          {rf.data_gaps.length > 0 && (
            <p className="text-[11px] text-muted mt-2">数据缺口：{rf.data_gaps.join('；')}</p>
          )}
          <p className="text-[10px] text-muted mt-2">{rf.disclaimer}</p>
        </div>
      )}

      {/* 标签页 */}
      <div className="flex items-center gap-1 px-3 pt-2 border-b border-border/60 overflow-x-auto">
        {TABS.map(t => {
          const Icon = t.icon
          const isActive = tab === t.key
          return (
            <button
              key={t.key}
              onClick={() => setTab(t.key)}
              className={`inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium border-b-2 -mb-px transition-colors ${
                isActive
                  ? 'border-accent text-accent'
                  : 'border-transparent text-muted hover:text-secondary'
              }`}
            >
              <Icon className="h-3.5 w-3.5" />
              {t.label}
            </button>
          )
        })}
      </div>

      {/* 表格内容 */}
      <div className="p-4">
        {current.isLoading ? (
          <div className="space-y-2">
            {Array.from({ length: 6 }).map((_, i) => (
              <div key={i} className="flex justify-between">
                <Skeleton w="w-32" h="h-4" />
                <Skeleton w="w-20" h="h-4" />
              </div>
            ))}
          </div>
        ) : rows.length === 0 ? (
          tab === 'holders' ? (
            <div className="py-10 text-center text-xs text-muted">
              {isAdmin === true ? (
                <>
                  <p className="mb-3 text-secondary">暂无股东数据。可从免费源按需补齐该股的十大股东与十大流通股东历史。</p>
                  <button
                    onClick={() =>
                      backfillHolders.mutate({ symbol }, {
                        onSuccess: r => {
                          if (r.ok) toast(r.cached ? `已命中缓存（${r.rows ?? 0} 条）` : `已补齐 ${r.periods ?? 0} 期 / ${r.rows ?? 0} 条股东记录`, 'success')
                          else toast(r.reason ?? '补齐失败', 'error')
                        },
                        onError: () => toast('补齐失败，请稍后重试', 'error'),
                      })
                    }
                    disabled={backfillHolders.isPending}
                    className="inline-flex items-center gap-1.5 rounded-btn bg-accent/90 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-accent transition-colors disabled:opacity-60"
                  >
                    {backfillHolders.isPending && <Loader2 className="h-3 w-3 animate-spin" />}
                    {backfillHolders.isPending ? '正在补齐…' : '补齐十大股东（免费源）'}
                  </button>
                  <p className="mt-2 text-[10px] text-muted">来源：东方财富 F10 十大股东 / 十大流通股东 · 单只约 0.3 秒 · 7 天内不重复请求</p>
                </>
              ) : (
                <p>暂无股东数据 · 股东历史由管理员统一维护</p>
              )}
            </div>
          ) : tab === 'shares' ? (
            <div className="py-10 text-center text-xs text-muted">
              {isAdmin === true ? (
                <>
                  <p className="mb-3 text-secondary">暂无股本数据。可从免费源按需补齐该股的股本变动历史。</p>
                  <button
                    onClick={() =>
                      backfillShares.mutate({ symbol }, {
                        onSuccess: r => {
                          if (r.ok) toast(r.cached ? `已命中缓存（${r.rows ?? 0} 条）` : `已补齐 ${r.rows ?? 0} 条股本记录`, 'success')
                          else toast(r.reason ?? '补齐失败', 'error')
                        },
                        onError: () => toast('补齐失败，请稍后重试', 'error'),
                      })
                    }
                    disabled={backfillShares.isPending}
                    className="inline-flex items-center gap-1.5 rounded-btn bg-accent/90 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-accent transition-colors disabled:opacity-60"
                  >
                    {backfillShares.isPending && <Loader2 className="h-3 w-3 animate-spin" />}
                    {backfillShares.isPending ? '正在补齐…' : '补齐股本历史（免费源）'}
                  </button>
                  <p className="mt-2 text-[10px] text-muted">来源：东方财富 F10 股本结构 · 单只约 0.2 秒 · 7 天内不重复请求</p>
                </>
              ) : (
                <p>暂无股本数据 · 股本历史由管理员统一维护</p>
              )}
            </div>
          ) : (
            <div className="py-10 text-center text-xs text-muted">
              暂无{TABS.find(t => t.key === tab)?.label}数据 — 可点击顶部「全部同步」拉取
            </div>
          )
        ) : (
          <div className="space-y-5">
            {tab === 'holders' ? (
              <div className="space-y-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="inline-flex overflow-hidden rounded-btn border border-border">
                    {(['total', 'float'] as const).map(b => (
                      <button
                        key={b}
                        onClick={() => { setHolderBoard(b); setHolderExpanded(false) }}
                        className={`px-2.5 py-1 text-[11px] font-medium transition-colors ${
                          holderBoard === b ? 'bg-accent/15 text-accent' : 'text-muted hover:text-secondary'
                        }`}
                      >
                        {b === 'total' ? '十大股东' : '十大流通股东'}
                      </button>
                    ))}
                  </div>
                  <span className="text-[11px] text-muted">
                    共 {holderPeriods.length} 期 · {holderBoard === 'total' ? '占比为占总股本' : '占比为占流通股本'}
                  </span>
                  <Link
                    to={`/equity-link?symbol=${encodeURIComponent(symbol)}`}
                    className="inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-[11px] text-secondary transition-colors hover:border-accent/40 hover:text-accent"
                    title="按实控人 / 十大股东查看跨公司关系网"
                  >
                    <Network className="h-3 w-3" />
                    股权关联
                  </Link>
                  {holderPeriods.length > 1 && (
                    <button
                      onClick={() => setHolderExpanded(v => !v)}
                      className="text-[11px] text-accent hover:underline"
                    >
                      {holderExpanded ? '收起历史' : `展开历史 ${holderPeriods.length} 期`}
                    </button>
                  )}
                  <span className="ml-auto text-[11px] text-muted">东方财富 F10</span>
                </div>
                {holderVisiblePeriods.map(p => {
                  const items = holderRows.filter(r => r.period_end === p)
                  return (
                    <div key={p} className="space-y-1">
                      <div className="text-[11px] text-muted flex items-center gap-1.5">
                        <CalendarDays className="h-3 w-3" />
                        报告期 <span className="font-mono text-secondary">{p}</span>
                        {items[0]?.notice_date && <span>· 公告 {fmtDate(items[0].notice_date)}</span>}
                      </div>
                      <div className="overflow-x-auto pr-10">
                        <table className="w-full text-xs">
                          <thead>
                            <tr className="border-b border-border text-muted">
                              <th className="py-1.5 px-1.5 text-[11px] font-medium text-right whitespace-nowrap">排名</th>
                              <th className="py-1.5 px-1.5 text-[11px] font-medium text-left whitespace-nowrap">股东名称</th>
                              <th className="py-1.5 px-1.5 text-[11px] font-medium text-right whitespace-nowrap">持股数</th>
                              <th className="py-1.5 px-1.5 text-[11px] font-medium text-right whitespace-nowrap">占比</th>
                              <th className="py-1.5 px-1.5 text-[11px] font-medium text-right whitespace-nowrap">较上期</th>
                              <th className="py-1.5 px-1.5 text-[11px] font-medium text-left whitespace-nowrap">类型</th>
                              <th className="py-1.5 px-1.5 text-[11px] font-medium text-right whitespace-nowrap">持仓市值</th>
                            </tr>
                          </thead>
                          <tbody>
                            {items.map((r, i) => (
                              <tr key={`${r.period_end}-${r.rank}-${i}`} className="border-b border-border/40">
                                <td className="py-1.5 px-1.5 text-[11px] text-right font-mono text-muted">{r.rank}</td>
                                <td className="py-1.5 px-1.5 text-[11px] max-w-[260px]">
                                  <div className="truncate text-foreground" title={r.holder_name}>{r.holder_name}</div>
                                </td>
                                <td className="py-1.5 px-1.5 text-[11px] text-right font-mono tabular-nums">{formatValue(r.shares, 'share')}</td>
                                <td className="py-1.5 px-1.5 text-[11px] text-right font-mono tabular-nums">{formatValue(r.ratio, 'pct')}</td>
                                <td className="py-1.5 px-1.5 text-[11px] text-right font-mono tabular-nums">{fmtHolderChange(r)}</td>
                                <td className="py-1.5 px-1.5 text-[11px] text-left text-secondary">{r.holder_type || '—'}</td>
                                <td className="py-1.5 px-1.5 text-[11px] text-right font-mono tabular-nums">{r.market_cap ? fmtBigNum(r.market_cap) : '—'}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )
                })}
              </div>
            ) : tab === 'shares' ? (
              <div className="space-y-2">
                <div className="text-[11px] text-muted flex flex-wrap items-center gap-x-2">
                  <span>共 {allRows.length} 期股本变动，显示最近 {rows.length} 期</span>
                  <span>· 悬停报告期可查看该次变动股份的上市日</span>
                  <span>· 数据源 东方财富 F10</span>
                </div>
                <div className="overflow-x-auto pr-10">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-border text-muted">
                        {SHARE_COLS.map(c => (
                          <th key={c.key} className={`py-1.5 px-1.5 text-[11px] font-medium whitespace-nowrap ${c.align === 'right' ? 'text-right' : 'text-left'}`}>
                            {c.label}
                          </th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map((row, ri) => (
                        <tr key={row.period_end ?? ri} className="border-b border-border/40">
                          {SHARE_COLS.map(c => (
                            <td
                              key={c.key}
                              title={c.title ? c.title(row) : undefined}
                              className={`py-1.5 px-1.5 text-[11px] whitespace-nowrap ${c.align === 'right' ? 'text-right font-mono tabular-nums' : 'text-left font-mono'}`}
                            >
                              {formatValue(c.get ? c.get(row) : row[c.key], c.fmt)}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : rows.map((row, ri) => (
              <div key={row.period_end ?? ri}>
                {rows.length > 1 && (
                  <div className="text-[11px] text-muted mb-2 flex items-center gap-1.5">
                    <CalendarDays className="h-3 w-3" />
                    报告期 <span className="font-mono text-secondary">{row.period_end}</span>
                  </div>
                )}
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-8 gap-y-0">
                  {fieldDefs.map((def: any) => {
                    const val = def.get ? def.get(row) : row[def.key]
                    return (
                      <div
                        key={def.key}
                        className="flex items-baseline justify-between gap-3 py-2 border-b border-border/40"
                      >
                        <span className="text-xs text-secondary shrink-0">{def.label}</span>
                        <span className="text-sm font-mono tabular-nums text-foreground text-right">
                          {formatValue(val, def.fmt)}
                        </span>
                      </div>
                    )
                  })}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* AI 分析二次确认:已有该标的历史报告 */}
      <AnimatePresence>
        {confirmReport && (
          <div className="fixed inset-0 z-[70] flex items-center justify-center">
            <motion.div
              initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}
              transition={{ duration: 0.15 }}
              className="absolute inset-0 bg-black/50 backdrop-blur-sm"
              onClick={() => setConfirmReport(null)}
            />
            <motion.div
              initial={{ opacity: 0, scale: 0.95, y: 12 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.97, y: 8 }}
              transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
              className="relative w-[90vw] max-w-[400px] rounded-card border border-border bg-base shadow-2xl p-6"
            >
              <div className="flex items-start gap-3">
                <div className="shrink-0 h-10 w-10 rounded-full bg-purple-400/12 flex items-center justify-center">
                  <AlertTriangle className="h-5 w-5 text-purple-300" />
                </div>
                <div className="min-w-0 flex-1">
                  <h3 className="text-sm font-semibold text-foreground mb-1.5">该个股已有分析报告</h3>
                  <p className="text-xs text-secondary leading-relaxed">
                    <span className="font-medium text-foreground">{name}</span>
                    <span className="font-mono text-muted"> {symbol}</span> 在
                    <span className="text-purple-300 font-medium"> {fmtReportTime(confirmReport.created_at)} </span>
                    已生成过 AI 财务分析报告。
                  </p>
                  <p className="mt-2 text-[11px] text-muted">
                    您可以查看历史报告,或基于最新数据重新生成一份。
                  </p>
                </div>
              </div>
              <div className="flex items-center justify-end gap-2 mt-5">
                <button
                  onClick={() => setConfirmReport(null)}
                  className="px-3 py-1.5 rounded-btn bg-elevated text-secondary hover:bg-elevated/80 text-xs transition-colors"
                >
                  取消
                </button>
                <button
                  onClick={() => { if (confirmReport) openHistoryReport(confirmReport.id); setConfirmReport(null) }}
                  className="px-3 py-1.5 rounded-btn border border-border text-secondary hover:text-foreground text-xs font-medium transition-colors"
                >
                  查看历史报告
                </button>
                <button
                  onClick={() => { doAnalysis(); setConfirmReport(null) }}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-btn bg-gradient-to-r from-purple-500/80 to-fuchsia-500/80 text-white text-xs font-medium hover:from-purple-500 hover:to-fuchsia-500 transition-all"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  重新分析
                </button>
              </div>
            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </div>
  )
}

// 历史报告时间友好显示
function fmtReportTime(iso: string): string {
  try {
    const t = new Date(iso).getTime()
    const diff = Date.now() - t
    if (diff < 60_000) return '刚刚'
    if (diff < 3600_000) return `${Math.floor(diff / 60_000)} 分钟前`
    if (diff < 86400_000) return `${Math.floor(diff / 3600_000)} 小时前`
    if (diff < 7 * 86400_000) return `${Math.floor(diff / 86400_000)} 天前`
    return new Date(iso).toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
  } catch { return '' }
}
