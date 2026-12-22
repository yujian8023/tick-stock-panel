/**
 * 可转债打新助手（转债上市前）
 *
 * 数据：后端 /api/convertible-bond/ipo（集思录 webapi/cb/pre 快照）
 * 结构：阶段漏斗 + 待发列表 + 个券抽屉（流程时间线 + 抢权测算器）
 *
 * 口径提醒（与后端一致，勿改）：
 * - 列表与发行流程仍是待发全流程（预案/股东大会/受理都保留）；
 * - 价格生命周期从「上市委通过」起算：过会次一交易日正股开盘价作为最早买入基准；
 * - 上市后默认不显示（含已上市=开 或 点“已上市”漏斗卡才返回），数据从生命周期库还原；
 * - 「百元含权」是每 100 元正股市值对应的配售额，不是百分比；
 * - 「配售 10 张所需股数」直接用集思录 apply10，不要用 1000/每股配售额 反推；
 * - 「现价比转股价」<100% 表示转债上市初始转股价值不足 100 元，抢权端大概率负期望。
 */
import { useEffect, useMemo, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import {
  AlertTriangle,
  ChevronRight,
  Info,
  Loader2,
  RefreshCw,
  Search,
  X,
} from 'lucide-react'
import { api, type CbIpoRow, type CbParcelCalc, type CbLifecycle } from '@/lib/api'
import { useIsAdmin } from '@/lib/useSharedQueries'
import { StockPreviewDialog } from '@/components/StockPreviewDialog'
import { toNavItems } from '@/lib/listNav'
import { withExchange } from '@/lib/symbols'
import { setPageContext } from '@/custom/assistant/store'

const cardCls =
  'rounded-card border border-border bg-surface/80 shadow-[0_1px_2px_hsl(var(--border)/0.4)] backdrop-blur-sm'


const STAGE_STYLE: Record<string, string> = {
  '10': 'bg-foreground/5 text-muted',
  '20': 'bg-sky-500/10 text-sky-600 dark:text-sky-400',
  '50': 'bg-violet-500/10 text-violet-600 dark:text-violet-400',
  '80': 'bg-amber-500/10 text-amber-600 dark:text-amber-400',
  '90': 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400',
  N: 'bg-rose-500/10 text-rose-600 dark:text-rose-400',
  // 已上市：历史口径，默认不出现，仅“含已上市”时展示
  L: 'bg-foreground/5 text-muted',
}

type SortField = 'stage' | 'score' | 'cb_amount' | 'pma_rt' | 'amount' | 'record_dt' | 'lucky_draw_rt'

const SORT_LABELS: Record<SortField, string> = {
  stage: '发行进程',
  score: '综合评分',
  cb_amount: '百元含权',
  pma_rt: '现价比转股价',
  amount: '发行规模',
  record_dt: '股权登记日',
  lucky_draw_rt: '中签率',
}

// 发行流程权重：越大越接近发行（N=发行公告·申购排最前）；已上市排在最后
const STAGE_WEIGHT: Record<string, number> = { '10': 1, '20': 2, '50': 3, '80': 4, '90': 5, N: 6, L: 0 }

const fmt = (v: number | null | undefined, d = 2) =>
  v == null || Number.isNaN(v) ? '—' : v.toFixed(d)

const fmtPct = (v: number | null | undefined, d = 2) =>
  v == null || Number.isNaN(v) ? '—' : `${v.toFixed(d)}%`

function pmaCls(v: number | null | undefined) {
  if (v == null) return 'text-muted'
  if (v >= 100) return 'text-accent'
  if (v < 90) return 'text-danger'
  return 'text-foreground'
}

function scoreCls(v: number) {
  if (v >= 70) return 'bg-emerald-500'
  if (v >= 55) return 'bg-amber-500'
  return 'bg-foreground/40'
}

/** 排序/兜底：未到同意注册不给总分，用抢权分排队，避免整列变成 0。 */
const effScore = (r: CbIpoRow) => r.score ?? r.score_base

const TREND_META: Record<string, { icon: string; cls: string; label: string }> = {
  up: { icon: '↑', cls: 'text-accent', label: '上行' },
  flat: { icon: '→', cls: 'text-muted', label: '震荡' },
  down: { icon: '↓', cls: 'text-warning', label: '偏弱' },
  bearish: { icon: '↓↓', cls: 'text-danger', label: '下跌趋势' },
  unknown: { icon: '·', cls: 'text-muted', label: '样本不足' },
}

function TrendTag({ flag, withLabel = false }: { flag?: string | null; withLabel?: boolean }) {
  const m = TREND_META[flag || 'unknown'] ?? TREND_META.unknown
  return (
    <span className={`inline-flex items-center gap-0.5 text-[11px] ${m.cls}`} title={m.label}>
      {m.icon}
      {withLabel && <span>{m.label}</span>}
    </span>
  )
}

export function ConvertibleBondIpo() {
  const [stage, setStage] = useState('all')
  // 上市后默认不显示：只有「含已上市」或点“已上市”漏斗卡时才请求已上市券
  const [includeListed, setIncludeListed] = useState(false)
  const [q, setQ] = useState('')
  const [dq, setDq] = useState('')
  const [sortField, setSortField] = useState<SortField>('stage')
  const [asc, setAsc] = useState(false)
  const [selected, setSelected] = useState<CbIpoRow | null>(null)
  // 点正股名/代码 → 日K·分时预览；点行内其他位置 → 生命周期抽屉。全站统一交互，勿改成整行开弹窗。
  const [previewSymbol, setPreviewSymbol] = useState<string | null>(null)
  const [previewName, setPreviewName] = useState('')
  const [refreshing, setRefreshing] = useState(false)

  useEffect(() => {
    const t = setTimeout(() => setDq(q.trim()), 300)
    return () => clearTimeout(t)
  }, [q])

  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: ['cb-ipo', includeListed],
    queryFn: () => api.cbIpo({ includeListed }),
    staleTime: 5 * 60 * 1000,
  })

  // 数据源/登录态/降级细节属运维信息，只展示给管理员；普通用户只保留中性可用性提示
  const isAdmin = useIsAdmin()

  const rows = useMemo(() => {
    const all = data?.rows ?? []
    const qq = dq.toUpperCase()
    const filtered = all.filter(r => {
      if (stage !== 'all' && r.stage !== stage) return false
      if (!qq) return true
      return (
        r.display_name.toUpperCase().includes(qq) ||
        r.stock_id.toUpperCase().includes(qq) ||
        r.bond_id.toUpperCase().includes(qq) ||
        r.bond_nm.toUpperCase().includes(qq)
      )
    })
    const keyOf = (r: CbIpoRow): number => {
      switch (sortField) {
        case 'stage':
          // 先按发行进程倒序（N 最前），同阶段内按综合评分降序（未给分时用抢权分兜底）
          return (STAGE_WEIGHT[r.stage] ?? 0) * 100 + effScore(r)
        case 'cb_amount':
          return r.cb_amount ?? -Infinity
        case 'pma_rt':
          return r.pma_rt ?? -Infinity
        case 'amount':
          return r.amount ?? -Infinity
        case 'lucky_draw_rt':
          return r.lucky_draw_rt ?? -Infinity
        case 'record_dt':
          return r.record_dt ? Date.parse(r.record_dt) : -Infinity
        default:
          return effScore(r)
      }
    }
    return [...filtered].sort((a, b) => (asc ? keyOf(a) - keyOf(b) : keyOf(b) - keyOf(a)))
  }, [data, stage, dq, sortField, asc])

  const summary = data?.summary
  const stages = summary?.stages ?? []

  /** 漏斗点选：已上市是“默认隐藏”的档，点它自动放开已上市请求。 */
  const pickStage = (key: string) => {
    const next = stage === key ? 'all' : key
    setStage(next)
    setIncludeListed(next === 'L')
  }

  /** “含已上市”开关：关掉时若正停在已上市档，退回全部。 */
  const toggleListed = () => {
    setIncludeListed(v => {
      const next = !v
      if (!next && stage === 'L') setStage('all')
      return next
    })
  }

  // 给 AI 助手提供当前阶段、搜索词、排序与打开抽屉的券；不传全量行，避免上下文过大。
  useEffect(() => {
    setPageContext({
      page: '可转债打新助手',
      route: '/convertible-bond/ipo',
      page_data: {
        stage,
        include_listed: includeListed,
        query: dq,
        sort: `${sortField}:${asc ? 'asc' : 'desc'}`,
        visible_count: rows.length,
        selected_bond: selected
          ? `${selected.display_name || selected.bond_nm}(${selected.bond_id || selected.stock_id})`
          : null,
        selected_stock: selected ? `${selected.stock_nm}(${selected.stock_id})` : null,
        fetched_at: data?.fetched_at ?? null,
      },
    }, '/convertible-bond/ipo')
  }, [stage, includeListed, dq, sortField, asc, rows.length, selected, data?.fetched_at])

  // 申购提醒只在申购当天出现：不做提前预告、不做盘后补发。
  // 申购日以生命周期落库值为准（源接口当天失败也不影响），回落到行上的 apply_date。
  const today = new Date().toLocaleDateString('sv-SE')
  const applyDayOf = (r: CbIpoRow) => r.lifecycle?.apply_date ?? r.apply_date
  const todayPicks = useMemo(
    () => (data?.rows ?? []).filter(r => applyDayOf(r) === today),
    [data, today],
  )

  const openPreview = (r: CbIpoRow) => {
    setPreviewName(r.stock_nm || r.display_name)
    setPreviewSymbol(withExchange(r.stock_id))
  }

  // 切股范围取当前筛选命中的全部标的（与 Screener/Cycle 一致）
  const previewNavList = useMemo(
    () => toNavItems(rows.map(r => ({ symbol: withExchange(r.stock_id), name: r.stock_nm || r.display_name }))),
    [rows],
  )

  const onRefresh = async () => {
    setRefreshing(true)
    try {
      await api.cbIpoRefresh()
      await refetch()
    } finally {
      setRefreshing(false)
    }
  }

  return (
    <div className="mx-auto w-full max-w-[1400px] px-4 py-5">
      <header className="mb-4 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-[20px] font-semibold text-foreground">可转债打新助手</h1>
            <span className="rounded-full bg-accent/10 px-2 py-0.5 text-[11px] text-accent">上市前</span>
          </div>
          <p className="mt-1 text-[12px] text-muted">
            待发转债全流程 + 抢权配售测算
            {isAdmin === true && (
              <>
                {' · 数据源'}
                <span
                  className={`ml-1.5 rounded px-1.5 py-0.5 text-[11px] ${
                    data?.partial ? 'bg-warning/10 text-warning' : 'bg-accent/10 text-accent'
                  }`}
                >
                  {data?.partial ? '备用源 东财+同花顺' : '集思录待发页'}
                </span>
                {data?.auth === 'cookie' ? ' · 登录态' : ''}
              </>
            )}
            {' · 收盘快照，日更'}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[11px] text-muted">
            {data?.fetched_at ? `快照 ${data.fetched_at.slice(0, 16).replace('T', ' ')}` : '尚未取数'}
            {summary
              ? ` · 共 ${summary.total} 只 · 申购中 ${summary.applying} 只${
                  summary.listed ? ` · 已上市 ${summary.listed} 只` : ''
                }`
              : ''}
          </span>
          <button
            onClick={onRefresh}
            disabled={refreshing}
            className="inline-flex h-8 items-center gap-1.5 rounded-btn border border-border px-3 text-xs text-foreground transition-colors hover:bg-elevated disabled:opacity-50"
          >
            {refreshing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            刷新
          </button>
        </div>
      </header>

      {data?.partial && (
        <div className="mb-3 flex items-start gap-2 rounded-card border border-warning/40 bg-warning/10 px-3 py-2 text-[12px] text-warning">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            {isAdmin === true
              ? data.coverage_note ||
                '集思录不可用，当前为备用源（东财 + 同花顺）：只覆盖已公告发行的转债，早期阶段数据缺失。'
              : '部分待发数据暂未更新，当前列表可能不完整，请以交易所发行公告为准。'}
          </span>
        </div>
      )}

      {((data?.stale && !data?.partial) || isError) && (
        <div className="mb-3 flex items-start gap-2 rounded-card border border-warning/40 bg-warning/10 px-3 py-2 text-[12px] text-warning">
          <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>
            {isError
              ? '待发数据请求失败，展示的可能是上一次缓存；请稍后重试或检查数据源连通性。'
              : '上游暂不可用，当前为最近一次成功快照，数据可能已滞后。'}
            {isAdmin === true && data?.error ? `（${data.error}）` : ''}
          </span>
        </div>
      )}

      {data?.disclaimer && (
        <div className="mb-4 flex items-start gap-2 rounded-card border border-border bg-elevated/40 px-3 py-2 text-[12px] text-secondary">
          <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted" />
          <span>{data.disclaimer}</span>
        </div>
      )}

      {/* 阶段漏斗 */}
      <div className="mb-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4">
        {stages.map(s => {
          const active = stage === s.key
          return (
            <button
              key={s.key}
              onClick={() => pickStage(s.key)}
              className={`${cardCls} group relative flex items-center justify-between px-3 py-2.5 text-left transition-colors ${
                active ? 'border-accent/60 bg-accent/5' : 'hover:bg-elevated/60'
              }`}
            >
              <div>
                <div className="text-[11px] text-muted">{s.label}</div>
                <div className="mt-0.5 text-[18px] font-semibold leading-5 text-foreground">{s.count}</div>
              </div>
              <ChevronRight
                className={`h-3.5 w-3.5 ${active ? 'text-accent' : 'text-muted opacity-0 group-hover:opacity-100'}`}
              />
            </button>
          )
        })}
      </div>

      {/* 工具条 */}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <div className="relative">
          <Search className="pointer-events-none absolute left-2 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted" />
          <input
            value={q}
            onChange={e => setQ(e.target.value)}
            placeholder="正股 / 转债代码或名称"
            className="h-8 w-[220px] rounded-btn border border-border bg-base pl-7 pr-7 text-xs text-foreground outline-none focus:border-accent"
          />
          {q && (
            <button
              onClick={() => setQ('')}
              className="absolute right-1.5 top-1/2 -translate-y-1/2 text-muted hover:text-foreground"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        <select
          value={sortField}
          onChange={e => setSortField(e.target.value as SortField)}
          className="h-8 rounded-btn border border-border bg-base px-2 text-xs text-foreground outline-none focus:border-accent"
        >
          {(Object.keys(SORT_LABELS) as SortField[]).map(k => (
            <option key={k} value={k}>
              按{SORT_LABELS[k]}排序
            </option>
          ))}
        </select>
        <button
          onClick={() => setAsc(v => !v)}
          className="h-8 rounded-btn border border-border px-2.5 text-xs text-foreground hover:bg-elevated"
        >
          {asc ? '升序 ↑' : '降序 ↓'}
        </button>
        <button
          onClick={toggleListed}
          title="上市后默认不显示；打开后列出已上市券（含上市首日转债涨幅与配售收益）"
          className={`h-8 rounded-btn border px-2.5 text-xs transition-colors ${
            includeListed
              ? 'border-accent/40 bg-accent/5 text-accent'
              : 'border-border text-muted hover:bg-elevated hover:text-foreground'
          }`}
        >
          {includeListed ? '含已上市 ✓' : '含已上市'}
        </button>
        {stage !== 'all' && (
          <button
            onClick={() => {
              setStage('all')
              setIncludeListed(false)
            }}
            className="h-8 rounded-btn border border-accent/40 bg-accent/5 px-2.5 text-xs text-accent"
          >
            已筛：{stages.find(s => s.key === stage)?.label ?? stage} · 清除
          </button>
        )}
        <span className="ml-auto text-[11px] text-muted">当前 {rows.length} 只</span>
      </div>

      {/* 今日申购提醒：只在申购日当天显示 */}
      {todayPicks.length > 0 && (
        <div className="mb-3 rounded-card border border-rose-500/30 bg-rose-500/5 px-3 py-2">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[12px]">
            <span className="font-medium text-rose-500">今日申购 · {today}</span>
            <span className="text-muted">{todayPicks.length} 只，申购时段一般 9:15–15:00，需在券商端下单</span>
            {todayPicks.map(r => (
              <button
                key={r.row_key}
                onClick={() => setSelected(r)}
                className="rounded-btn border border-rose-500/30 px-2 py-0.5 text-foreground hover:bg-elevated"
              >
                {r.stock_nm || r.display_name}
                {r.bond_nm ? ` · ${r.bond_nm}` : ''} · 申购码 {r.apply_cd ?? '—'}
              </button>
            ))}
          </div>
        </div>
      )}

      <p className="mb-2 text-[11px] text-muted">
        点<strong className="font-medium text-foreground">正股名 / 正股代码</strong> → 日K·分时预览；
        点行内其他位置 → 生命周期抽屉。
      </p>

      {/* 列表 */}
      <div className={`${cardCls} overflow-hidden`}>
        {isLoading ? (
          <div className="flex h-40 items-center justify-center gap-2 text-xs text-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> 正在取待发转债数据…
          </div>
        ) : rows.length === 0 ? (
          <div className="flex h-40 flex-col items-center justify-center gap-1 text-xs text-muted">
            <span>没有符合条件的待发转债</span>
            {(stage !== 'all' || dq) && (
              <button
                onClick={() => {
                  setStage('all')
                  setIncludeListed(false)
                  setQ('')
                }}
                className="text-accent hover:underline"
              >
                清除筛选
              </button>
            )}
          </div>
        ) : (
          <div className="max-h-[62vh] overflow-auto">
            <table className="w-full min-w-[1080px] border-collapse text-left text-[12px]">
              <thead className="sticky top-0 z-10 bg-surface/95 text-[11px] text-muted backdrop-blur">
                <tr className="border-b border-border">
                  <th className="px-3 py-2 font-medium">正股 / 转债</th>
                  <th className="px-3 py-2 font-medium">阶段</th>
                  <th className="px-3 py-2 text-right font-medium">规模(亿) / 评级</th>
                  <th className="px-3 py-2 text-right font-medium">转股价 / 正股价</th>
                  <th className="px-3 py-2 text-right font-medium">现价比转股价</th>
                  <th className="px-3 py-2 text-right font-medium">百元含权</th>
                  <th className="px-3 py-2 text-right font-medium">配售10张需股数</th>
                  <th className="px-3 py-2 text-right font-medium">股权登记日</th>
                  <th className="px-3 py-2 text-right font-medium">股东配售率</th>
                  <th className="px-3 py-2 text-right font-medium">中签率 / 单账户</th>
                  <th className="px-3 py-2 text-right font-medium">包销</th>
                  <th className="px-3 py-2 text-right font-medium">评分 / 走势</th>
                </tr>
              </thead>
              <tbody>
                {rows.map(r => (
                  <tr
                    key={r.row_key}
                    onClick={() => setSelected(r)}
                    className={`cursor-pointer border-b border-border/60 transition-colors last:border-0 hover:bg-elevated/50 ${
                      applyDayOf(r) === today ? 'bg-rose-500/5' : ''
                    }`}
                  >
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-2">
                        <button
                          onClick={e => {
                            e.stopPropagation()
                            openPreview(r)
                          }}
                          className="font-medium text-foreground underline-offset-2 hover:text-accent hover:underline"
                          title="打开日K / 分时预览"
                        >
                          {r.stock_nm || r.display_name}
                        </button>
                        {r.bond_id && <span className="text-[11px] text-muted">{r.bond_id}</span>}
                      </div>
                      <div className="mt-0.5 text-[11px] text-muted">
                        <button
                          onClick={e => {
                            e.stopPropagation()
                            openPreview(r)
                          }}
                          className="tabular-nums underline-offset-2 hover:text-accent hover:underline"
                          title="打开日K / 分时预览"
                        >
                          {r.stock_id}
                        </button>
                        {r.bond_nm ? ` · ${r.bond_nm}` : ' · 转债待定'}
                      </div>
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={`inline-flex rounded-full px-2 py-0.5 text-[11px] ${
                          STAGE_STYLE[r.stage] ?? 'bg-foreground/5 text-muted'
                        }`}
                      >
                        {r.stage_label}
                      </span>
                      {r.stage === 'L' ? (
                        <div className="mt-0.5 text-[11px] text-muted">
                          上市 {r.list_date ?? '—'}
                          {r.lifecycle?.returns?.cb_ret != null && (
                            <span
                              className={`ml-1.5 tabular-nums ${
                                r.lifecycle.returns.cb_ret >= 0 ? 'text-accent' : 'text-danger'
                              }`}
                            >
                              · 转债 {r.lifecycle.returns.cb_ret >= 0 ? '+' : ''}
                              {(r.lifecycle.returns.cb_ret * 100).toFixed(1)}%
                            </span>
                          )}
                        </div>
                      ) : (
                        r.apply_date && (
                          <div className="mt-0.5 text-[11px] text-rose-500">申购 {r.apply_date}</div>
                        )
                      )}
                    </td>
                    <td className="px-3 py-2 text-right">
                      <div className="text-foreground">{fmt(r.amount, 2)}</div>
                      <div className="text-[11px] text-muted">{r.rating || '—'}</div>
                    </td>
                    <td className="px-3 py-2 text-right">
                      <div className="text-foreground">{fmt(r.convert_price, 3)}</div>
                      <div className="text-[11px] text-muted">{fmt(r.stock_price, 2)}</div>
                    </td>
                    <td className={`px-3 py-2 text-right font-medium ${pmaCls(r.pma_rt)}`}>
                      {fmtPct(r.pma_rt)}
                    </td>
                    <td className="px-3 py-2 text-right text-foreground">{fmt(r.cb_amount, 2)}</td>
                    <td className="px-3 py-2 text-right text-foreground">{r.apply10 ?? '—'}</td>
                    <td className="px-3 py-2 text-right text-foreground">{r.record_dt ?? '—'}</td>
                    <td className="px-3 py-2 text-right text-foreground">{fmtPct(r.ration_rt)}</td>
                    <td className="px-3 py-2 text-right">
                      <div className="text-foreground">{fmtPct(r.lucky_draw_rt, 4)}</div>
                      <div className="text-[11px] text-muted">{fmt(r.single_draw, 4)} 手</div>
                    </td>
                    <td
                      className={`px-3 py-2 text-right ${(r.underwriter_rt ?? 0) >= 5 ? 'text-danger' : 'text-foreground'}`}
                    >
                      {fmtPct(r.underwriter_rt)}
                    </td>
                    <td className="px-3 py-2">
                      {r.score == null ? (
                        <div className="text-right text-[11px] leading-4 text-muted">
                          —
                          <div className="text-[10px]">{r.stage === '90' || r.stage === 'N' ? '走势分待补' : '待同意注册'}</div>
                        </div>
                      ) : (
                        <div className="flex items-center justify-end gap-2">
                          <div className="h-1.5 w-12 overflow-hidden rounded-full bg-border">
                            <div
                              className={`h-full ${scoreCls(r.score)}`}
                              style={{ width: `${Math.min(100, r.score)}%` }}
                            />
                          </div>
                          <span className="w-8 text-right tabular-nums text-foreground">{r.score.toFixed(0)}</span>
                          <TrendTag flag={r.trend_flag} />
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <p className="mt-2 text-[11px] leading-4 text-muted">
        「百元含权」= 每 100 元正股市值对应的配售额（元），越高单位正股锁定的配售额度越大；
        「配售 10 张需股数」按股权登记日收盘价口径。
        <br />
        评分 = 抢权 60（含权 / 现价比转股价 / 评级 / 规模）+ 正股走势 40（5/10/20 日均线排列 + 近 5 日动能）。
        只有进入「同意注册」之后才给分，配售日冻结；此前显示「—」，排序按抢权分兜底。
        空头排列且 5 日跌幅超 3% 判「下跌趋势」，总分封顶 60。
      </p>

      {selected && <DetailDrawer row={selected} onClose={() => setSelected(null)} />}

      {/* 日K·分时预览：由第一列正股名/代码触发，与全站列表页同一组件 */}
      <StockPreviewDialog
        symbol={previewSymbol}
        name={previewName}
        onClose={() => setPreviewSymbol(null)}
        navList={previewNavList}
        onNavigate={(sym, n) => {
          setPreviewSymbol(sym)
          setPreviewName(n ?? '')
        }}
      />
    </div>
  )
}

function DetailDrawer({ row, onClose }: { row: CbIpoRow; onClose: () => void }) {
  const [shares, setShares] = useState<number>(row.apply10 ? row.apply10 * 10 : 0)
  const [cbGain, setCbGain] = useState(20)
  const [stockMove, setStockMove] = useState(-3)
  const [calc, setCalc] = useState<CbParcelCalc | null>(null)
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState<string | null>(null)

  const run = async () => {
    if (!row.apply10 || !row.stock_price || shares <= 0) {
      setErr('该券缺少 apply10 或正股价格，无法测算')
      return
    }
    setBusy(true)
    setErr(null)
    try {
      const r = await api.cbIpoCalc({
        apply10: row.apply10,
        shares,
        stock_price: row.stock_price,
        cb_gain_pct: cbGain,
        stock_move_pct: stockMove,
      })
      setCalc(r)
    } catch (e) {
      setErr(e instanceof Error ? e.message : '测算失败')
    } finally {
      setBusy(false)
    }
  }

  const fields: Array<[string, string]> = [
    ['发行规模', `${fmt(row.amount, 2)} 亿`],
    ['评级', row.rating || '—'],
    ['预计转股价', fmt(row.convert_price, 3)],
    ['20 日均价', fmt(row.ma20_price, 3)],
    ['正股价', fmt(row.stock_price, 2)],
    ['现价比转股价', fmtPct(row.pma_rt)],
    ['正股 PB', fmt(row.pb, 2)],
    ['百元含权', fmt(row.cb_amount, 2)],
    ['每股配售', `${fmt(row.per_share, 3)} 元`],
    ['配售 10 张需股数', `${row.apply10 ?? '—'} 股`],
    ['股权登记日', row.record_dt ?? '—'],
    ['登记日正股价', fmt(row.record_price, 3)],
    ['股东配售率', fmtPct(row.ration_rt)],
    ['网上规模', `${fmt(row.online_amount, 2)} 亿`],
    ['中签率', fmtPct(row.lucky_draw_rt, 4)],
    ['单账户顶格中签', `${fmt(row.single_draw, 4)} 手`],
    ['申购户数', `${fmt(row.valid_apply, 2)} 万户`],
    ['包销比例', fmtPct(row.underwriter_rt)],
    ['申购日', row.apply_date ?? '—'],
    ['申购 / 配售代码', `${row.apply_cd ?? '—'} / ${row.ration_cd ?? '—'}`],
  ]

  return (
    <div className="fixed inset-0 z-40 flex justify-end">
      <div className="absolute inset-0 bg-black/30" onClick={onClose} />
      <aside className="relative h-full w-full max-w-[460px] overflow-y-auto border-l border-border bg-surface p-4 shadow-xl">
        <div className="mb-3 flex items-start justify-between gap-2">
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-[16px] font-semibold text-foreground">{row.stock_nm}</h2>
              <span
                className={`rounded-full px-2 py-0.5 text-[11px] ${
                  STAGE_STYLE[row.stage] ?? 'bg-foreground/5 text-muted'
                }`}
              >
                {row.stage_label}
              </span>
            </div>
            <p className="mt-1 text-[11px] text-muted">
              {row.stock_id}
              {row.bond_id ? ` · ${row.bond_nm}（${row.bond_id}）` : ' · 转债代码待定'}
              {row.score == null
                ? (row.stage === '90' || row.stage === 'N' ? ' · 走势分待补（正股日线不足 21 根）' : ' · 评分待同意注册')
                : ` · 评分 ${row.score.toFixed(1)}（抢权 ${row.score_base.toFixed(1)} + 走势 ${row.trend_score?.toFixed(1) ?? '—'}）`}
            </p>
          </div>
          <button onClick={onClose} className="rounded-btn p-1 text-muted hover:bg-elevated hover:text-foreground">
            <X className="h-4 w-4" />
          </button>
        </div>

        {(row.good_flags.length > 0 || row.risk_flags.length > 0) && (
          <div className="mb-3 flex flex-wrap gap-1.5">
            {row.good_flags.map(f => (
              <span key={f} className="rounded-full bg-accent/10 px-2 py-0.5 text-[11px] text-accent">
                {f}
              </span>
            ))}
            {row.risk_flags.map(f => (
              <span key={f} className="rounded-full bg-danger/10 px-2 py-0.5 text-[11px] text-danger">
                {f}
              </span>
            ))}
          </div>
        )}

        <div className="mb-4 grid grid-cols-2 gap-x-3 gap-y-2 text-[12px]">
          {fields.map(([k, v]) => (
            <div key={k} className="flex items-baseline justify-between gap-2 border-b border-border/40 pb-1">
              <span className="text-muted">{k}</span>
              <span className="text-right tabular-nums text-foreground">{v}</span>
            </div>
          ))}
        </div>

        {row.progress_full.length > 0 && (
          <div className="mb-4">
            <div className="mb-1.5 text-[12px] font-medium text-foreground">发行流程</div>
            <ol className="ml-1 border-l border-border pl-3">
              {row.progress_full.map(s => (
                <li key={`${s.date}-${s.label}`} className="relative py-1 text-[11px]">
                  <span className="absolute -left-[15px] top-2.5 h-1.5 w-1.5 rounded-full bg-accent/60" />
                  <span className="text-muted">{s.date}</span>
                  <span className="ml-2 text-foreground">{s.label}</span>
                </li>
              ))}
            </ol>
          </div>
        )}

        {row.lifecycle && <LifecycleBlock lc={row.lifecycle} />}

        <div className="rounded-card border border-border bg-elevated/40 p-3">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-[12px] font-medium text-foreground">抢权配售测算</span>
            <span className="text-[11px] text-muted">线性近似，不含费用</span>
          </div>
          <div className="grid grid-cols-3 gap-2">
            <label className="text-[11px] text-muted">
              买入股数
              <input
                type="number"
                value={shares}
                onChange={e => setShares(Number(e.target.value))}
                className="mt-1 h-7 w-full rounded-btn border border-border bg-base px-2 text-[12px] text-foreground outline-none focus:border-accent"
              />
            </label>
            <label className="text-[11px] text-muted">
              转债预期涨幅 %
              <input
                type="number"
                value={cbGain}
                onChange={e => setCbGain(Number(e.target.value))}
                className="mt-1 h-7 w-full rounded-btn border border-border bg-base px-2 text-[12px] text-foreground outline-none focus:border-accent"
              />
            </label>
            <label className="text-[11px] text-muted">
              正股区间涨跌 %
              <input
                type="number"
                value={stockMove}
                onChange={e => setStockMove(Number(e.target.value))}
                className="mt-1 h-7 w-full rounded-btn border border-border bg-base px-2 text-[12px] text-foreground outline-none focus:border-accent"
              />
            </label>
          </div>
          <button
            onClick={run}
            disabled={busy}
            className="mt-2 inline-flex h-7 items-center gap-1.5 rounded-btn bg-accent px-3 text-[12px] font-medium text-white disabled:opacity-50"
          >
            {busy && <Loader2 className="h-3 w-3 animate-spin" />} 测算
          </button>

          {err && <div className="mt-2 text-[11px] text-danger">{err}</div>}

          {calc && (
            <div className="mt-3 grid grid-cols-2 gap-x-3 gap-y-1 text-[12px]">
              <span className="text-muted">配售张数</span>
              <span className="text-right tabular-nums text-foreground">{calc.bonds} 张</span>
              <span className="text-muted">配售市值</span>
              <span className="text-right tabular-nums text-foreground">{calc.parcel_value} 元</span>
              <span className="text-muted">转债端收益</span>
              <span className={`text-right tabular-nums ${calc.bond_pnl >= 0 ? 'text-accent' : 'text-danger'}`}>
                {calc.bond_pnl} 元
              </span>
              <span className="text-muted">正股端盈亏</span>
              <span className={`text-right tabular-nums ${calc.stock_pnl >= 0 ? 'text-accent' : 'text-danger'}`}>
                {calc.stock_pnl} 元
              </span>
              <span className="text-muted">合计</span>
              <span className={`text-right font-medium tabular-nums ${calc.net_pnl >= 0 ? 'text-accent' : 'text-danger'}`}>
                {calc.net_pnl} 元
              </span>
              <span className="text-muted">盈亏平衡所需转债涨幅</span>
              <span className="text-right tabular-nums text-foreground">
                {calc.breakeven_cb_gain_pct == null ? '—' : `${calc.breakeven_cb_gain_pct}%`}
              </span>
            </div>
          )}
          <div className="mt-2 text-[10px] leading-4 text-muted">
            配售张数按 floor(股数/apply10)*10 近似；未计佣金、印花税、缴款占用与卖出滑点。
          </div>
        </div>
      </aside>
    </div>
  )
}

const LIFE_STATUS: Record<string, { label: string; cls: string }> = {
  pending: { label: '待上会', cls: 'bg-foreground/5 text-muted' },
  passed: { label: '上市委通过 · 跟踪中', cls: 'bg-amber-500/10 text-amber-600 dark:text-amber-400' },
  tracking: { label: '同意注册 · 跟踪中', cls: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' },
  record_captured: { label: '已采样登记日', cls: 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400' },
  applied: { label: '已申购 · 评分冻结', cls: 'bg-amber-500/10 text-amber-600 dark:text-amber-400' },
  listed: { label: '已上市 · 流程结束', cls: 'bg-accent/10 text-accent' },
  aborted: { label: '已终止', cls: 'bg-danger/10 text-danger' },
}

const retPct = (v: number | null | undefined) => (v == null ? '—' : `${(v * 100).toFixed(2)}%`)
const retCls = (v: number | null | undefined) => (v == null ? 'text-muted' : v >= 0 ? 'text-accent' : 'text-danger')

/** 价格生命周期：上市委通过起算 → 同意注册 → 登记日/配售日采样并冻结 → 上市日结束。 */
function LifecycleBlock({ lc }: { lc: CbLifecycle }) {
  const st = LIFE_STATUS[lc.status] ?? LIFE_STATUS.pending
  const samples: Array<[string, string | null, number | null, string]> = [
    ['上市委通过', lc.pass_dt, lc.pass_next_open, '次日开盘'],
    ['同意注册', lc.agree_dt, lc.agree_next_open, '次日开盘'],
    ['股权登记日', lc.record_dt, lc.record_open, '当日开盘'],
    ['配售日（申购）', lc.apply_date, lc.apply_open, '当日开盘'],
    // 未采到转债上市开盘价时，list_date 可能是上游给的预计上市日，标签要区分开
    ['上市日' + (lc.list_date && lc.list_open_cb == null ? '（预计）' : ''), lc.list_date, lc.list_open_cb, '转债开盘'],
  ]
  const r = lc.returns

  const stockRows: Array<[string, number | null]> = r
    ? [
        ['正股 上市委通过次日买 → 配售日卖', r.stock_ret_pass_to_apply],
        ['正股 同意注册次日买 → 配售日卖', r.stock_ret_agree_to_apply],
        ['正股 登记日买 → 配售日卖', r.stock_ret_record_to_apply],
      ]
    : []

  return (
    <div className="mb-4 rounded-card border border-border bg-elevated/30 p-3">
      <div className="mb-2 flex items-center justify-between">
        <span className="text-[12px] font-medium text-foreground">生命周期</span>
        <span className={`rounded-full px-2 py-0.5 text-[11px] ${st.cls}`}>{st.label}</span>
      </div>

      <div className="flex flex-col gap-1 text-[11px]">
        {samples.map(([label, date, open, hint]) => (
          <div key={label} className="flex items-baseline justify-between gap-2 border-b border-border/40 pb-1">
            <span className="text-muted">{label}</span>
            <span className="text-right tabular-nums text-foreground">
              {date ?? '—'}
              <span className="ml-2 text-[10px] text-muted">{hint}</span>
              <span className="ml-1 font-medium">{fmt(open, 2)}</span>
            </span>
          </div>
        ))}
      </div>

      {lc.trend_frozen_at && (
        <div className="mt-1.5 text-[11px] text-muted">
          评分冻结于 {lc.trend_frozen_at}（形态截至 {lc.trend_asof ?? '—'}）
          {lc.score != null && <span className="ml-1 text-foreground">总分 {lc.score.toFixed(1)}</span>}
        </div>
      )}

      {r && (
        <div className="mt-2 flex flex-col gap-1 text-[11px]">
          <div className="text-[10px] text-muted">正股收益</div>
          {stockRows.map(x => (
            <div key={x[0]} className="flex items-baseline justify-between gap-2">
              <span className="text-muted">{x[0]}</span>
              <span className={`tabular-nums ${retCls(x[1])}`}>{retPct(x[1])}</span>
            </div>
          ))}
          <div className="mt-1 text-[10px] text-muted">配售收益</div>
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-muted">可转债配售 → 上市日卖</span>
            <span className={`tabular-nums ${retCls(r.cb_ret)}`}>{retPct(r.cb_ret)}</span>
          </div>
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-muted">每 100 元正股配债收益</span>
            <span className={`tabular-nums ${retCls(r.alloc_ret)}`}>
              {r.alloc_ret == null ? '—' : `${r.alloc_ret.toFixed(2)} 元`}
            </span>
          </div>
        </div>
      )}

      <p className="mt-1.5 text-[10px] leading-4 text-muted">
        正股按开盘价成交、取前复权日线，除权日不会假跌，但历史价会随最新除权重算；可转债按面值 100 配售、上市日开盘卖出。
        每 100 元正股配债收益 = 百元含权 × 可转债收益，不含费用与滑点；缺任一价格即显示「—」，不计打新中签收益。
      </p>
    </div>
  )
}
