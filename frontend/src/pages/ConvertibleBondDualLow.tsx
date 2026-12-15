/**
 * 可转债双低榜单（转债上市后）
 *
 * 数据：后端 /api/convertible-bond/dual-low（集思录 adjust 311 只全量快照）
 * 口径：双低值 = 价格（元）+ 溢价率（百分点），不乘 100；溢价率 = 100 × (价格 / 转股价值 − 1)
 *
 * 三个必须显式告诉用户的事：
 * 1. 双低陷阱：低双低不等于低风险，评级 A 及以下的券一律不进候选池（美锦 127061 是标准案例）；
 * 2. 成交额是 volume×close 估算，只做展示，不进任何信号；
 * 3. 回测已剔除缺转股价的标的；仍用当前值近似历史，退市券缺失会带来存活偏差，结论只作研究。
 */
import { Fragment, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery } from '@tanstack/react-query'
import { AlertTriangle, ArrowDown, ArrowUp, ArrowUpDown, BookOpen, ChevronDown, Info, Loader2, RefreshCw } from 'lucide-react'
import { api, type CbBacktestMetrics, type CbBacktestParams, type CbBacktestResult, type CbDualLowResponse, type CbDualLowRow } from '@/lib/api'
import { useECharts } from '@/pages/backtest/charts/useECharts'
import { useChartTheme } from '@/lib/theme'
import { StockPreviewDialog } from '@/components/StockPreviewDialog'
import { BondPreviewDialog } from '@/components/BondPreviewDialog'
import { setPageContext } from '@/custom/assistant/store'
import type { EChartsOption } from 'echarts'

const cardCls =
  'rounded-card border border-border bg-surface/80 shadow-[0_1px_2px_hsl(var(--border)/0.4)] backdrop-blur-sm'

const fmt = (v: number | null | undefined, d = 2) =>
  v == null || Number.isNaN(v) ? '—' : v.toFixed(d)

const fmtPct = (v: number | null | undefined, d = 2) =>
  v == null || Number.isNaN(v) ? '—' : `${v.toFixed(d)}%`

const fmtMoney = (v: number | null | undefined) => {
  if (v == null || Number.isNaN(v)) return '—'
  if (Math.abs(v) >= 1e8) return `${(v / 1e8).toFixed(2)} 亿`
  if (Math.abs(v) >= 1e4) return `${(v / 1e4).toFixed(2)} 万`
  return `${v.toFixed(0)} 元`
}

const fmtAmount = (v: number | null | undefined) => {
  if (v == null) return '—'
  if (v >= 1e8) return `${(v / 1e8).toFixed(2)}亿`
  if (v >= 1e4) return `${(v / 1e4).toFixed(0)}万`
  return String(Math.round(v))
}

const ratingCls = (r: string | null | undefined) => {
  const s = String(r || '').replace('sti', '').replace('*', '')
  if (s === 'AAA' || s === 'AA+') return 'bg-emerald-500/10 text-emerald-600 dark:text-emerald-400'
  if (s === 'AA') return 'bg-sky-500/10 text-sky-600 dark:text-sky-400'
  if (s === 'AA-') return 'bg-amber-500/10 text-amber-600 dark:text-amber-400'
  return 'bg-danger/10 text-danger'
}

/**
 * 6 位 A 股代码 → 带交易所后缀的 symbol（日K 接口要求 000001.SZ 这种写法）。
 * 北交所 4/8/92 开头；沪市 60/68/90 及 5 开头（B股/ETF）；其余按深市。已带后缀则原样返回。
 */
function toStockSymbol(code: string | null | undefined): string | null {
  if (!code) return null
  if (code.includes('.')) return code
  if (/^(4|8|92)/.test(code)) return `${code}.BJ`
  if (/^(60|68|90|5)/.test(code)) return `${code}.SH`
  return `${code}.SZ`
}

/** 可点排序的数值列 */
type SortKey = 'price' | 'premium_rt' | 'dblow' | 'curr_iss_amt' | 'amount_est'
type SortDir = 'asc' | 'desc'
interface SortState { key: SortKey; dir: SortDir }

/** 首次点击的默认方向：越低越好的列用升序，成交额用降序（越大越活跃） */
const SORT_FIRST: Record<SortKey, SortDir> = {
  price: 'asc',
  premium_rt: 'asc',
  dblow: 'asc',
  curr_iss_amt: 'asc',
  amount_est: 'desc',
}

const SORT_LABEL: Record<SortKey, string> = {
  price: '价格',
  premium_rt: '溢价率',
  dblow: '双低值',
  curr_iss_amt: '剩余规模',
  amount_est: '成交额',
}

/**
 * 可排序表头：点一次按默认方向排 → 再点反向 → 第三次取消回到后端的双低升序。
 * 三态循环的意义：不额外占一行工具栏就能复位，且首点方向符合「越低越好」的直觉。
 */
function SortTh({ label, col, sort, onSort }: {
  label: string
  col: SortKey
  sort: SortState | null
  onSort: (k: SortKey) => void
}) {
  const active = sort?.key === col
  const dir = active ? sort!.dir : null
  const Icon = !active ? ArrowUpDown : dir === 'asc' ? ArrowUp : ArrowDown
  return (
    <th className="px-2 py-2 text-right font-normal">
      <button
        type="button"
        onClick={() => onSort(col)}
        title={active
          ? `当前：${label} ${dir === 'asc' ? '升序' : '降序'}，再点切换，第三次恢复双低排序`
          : `按${label}排序`}
        className={`-mx-1 inline-flex items-center gap-0.5 rounded px-1 transition-colors hover:text-foreground ${active ? 'text-foreground' : 'text-muted'}`}
      >
        <span>{label}</span>
        <Icon className={`h-3 w-3 shrink-0 ${active ? 'text-accent' : 'text-muted/40'}`} />
      </button>
    </th>
  )
}

/**
 * 正股预览目标。
 * 弹窗统一走 StockPreviewDialog（项目标准的个股预览），因为它自带「日K / 分时」切换、
 * 信息条、自选与监控入口 —— 只看日K的单图弹窗满足不了这里的用法。
 * symbol 必须是带交易所后缀的形式（002946.SZ），由 toStockSymbol 转换。
 */
interface StockPreview {
  symbol: string
  name: string
}

/**
 * 策略用法与注意点：默认收起，避免榜单页一打开就被大段说明挡住。
 * 文字只讲本页真实口径（过滤条件、排序、换仓节奏、数据时点），不写泛泛的策略科普。
 */
function StrategyGuide({ n }: { n: number }) {
  const [open, setOpen] = useState(false)
  return (
    <div className={`${cardCls} mb-3`}>
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-3 py-2.5 text-left transition-colors hover:bg-elevated/40"
      >
        <BookOpen className="h-3.5 w-3.5 shrink-0 text-accent" />
        <span className="text-[12px] font-medium text-foreground">双低策略怎么用</span>
        <span className="hidden text-[11px] text-muted sm:inline">
          · 取「价格 + 溢价率」最低的 {n} 只等权，每周换一次
        </span>
        <ChevronDown className={`ml-auto h-3.5 w-3.5 shrink-0 text-muted transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>

      {open && (
        <div className="space-y-3.5 border-t border-border/60 px-3 py-3 text-[11.5px] leading-relaxed text-secondary">
          <section>
            <div className="mb-1.5 font-semibold text-foreground">四步用法</div>
            <ol className="ml-4 list-decimal space-y-1.5">
              <li>
                <b className="text-foreground">选池</b>：页面默认口径已经帮你过滤——评级 ≥ AA−、价格 80~130 元、剩余规模 ≥ 2 亿、
                成交额(估) ≥ 1000 万、排除已公告强赎与未进转股期。剩下的是「跌得动、卖得掉、不至于违约」的池子，
                不是全市场 311 只。
              </li>
              <li>
                <b className="text-foreground">排序取前 {n}</b>：双低值 = 价格（元）+ 溢价率（百分点），越小越便宜。
                N 可以改，N 越大越分散、越接近指数，N 越小越集中、越吃单券风险。改完直接看榜单，不用等刷新。
              </li>
              <li>
                <b className="text-foreground">单券核对</b>：点转债名称打开弹窗，看四件事——转股价值与溢价率是否匹配、
                剩余规模与到期日（越近到期越看信用）、强赎与下修状态、正股走势。榜单排名只说明「便宜」，不说明「安全」。
              </li>
              <li>
                <b className="text-foreground">定期换仓</b>：每周最后一个交易日收盘后刷新一次名单，次日按新名单调仓，
                进出各按 0.1% 计成本（回测同口径）。换得越勤，成本与滑点越吃收益。
              </li>
            </ol>
          </section>

          <section>
            <div className="mb-1.5 font-semibold text-foreground">利润空间从哪来</div>
            <p className="mb-1.5">
              双低赚的是「下有底、上有弹性」的不对称，不是高收益。三类来源按确定性排序：
            </p>
            <ul className="ml-4 list-disc space-y-1.5">
              <li>
                <b className="text-foreground">债底（确定性最高）</b>：105 元上下、剩余 2~3 年的券，按票息与到期赎回价折现，
                债底约 88~92 元，最坏跌 10~15% 到底，且随时间抬升。这是「亏有下限」。
              </li>
              <li>
                <b className="text-foreground">低溢价率买股性</b>：溢价率 10% 以内，正股涨 50% 大致能跟 40~45%；
                溢价率 40% 的券正股涨 50% 可能只涨 15%。溢价越低，正股上涨的参与权越便宜。
              </li>
              <li>
                <b className="text-foreground">条款事件（超额来源）</b>：下修转股价带来 5~15% 的一次性重估，
                强赎博弈是价格向 130 元收敛的脉冲。这两块决定超额，但概率和时点都不确定。
              </li>
            </ul>
            <p className="mt-1.5">
              典型赔率：105 元、溢价率 8% 的券，下跌 10~15% 到债底、正股翻倍时上涨 60~80%，赔率约 4:1~6:1，
              但多数时间窄幅震荡吃票息——高胜率、低赔率。P3-0 修正数据后，2023-08 至 2026-12 的周频回测年化落在
              -0.4% 到 -2.4% 区间，早期 +11.11% 版本因退市券转股价缺失已作废；提高收益只能放宽条件换风险敞口
              （评级放到 AA 以下加信用风险、价格上限放到 140 牺牲债底），不是策略本身变大。
            </p>
            <p className="mt-1.5">
              <b className="text-foreground">什么时候没有空间</b>：价格低是因为快违约、溢价低是因为正股没人要，
              两者同时出现就是双低陷阱——便宜是结果，不是原因。规模 2 亿以下的小券，买卖价差还能吃掉 1~2%。
            </p>
          </section>

          <section>
            <div className="mb-1.5 font-semibold text-foreground">七个注意点</div>
            <ul className="ml-4 list-disc space-y-1.5">
              <li>
                <b className="text-foreground">双低 ≠ 低风险</b>：低价格往往来自信用瑕疵或正股走弱，低溢价往往来自正股弹性差。
                评级 AA− 只是准入门槛，不是安全垫。
              </li>
              <li>
                <b className="text-foreground">强赎是最大杀手</b>：公告强赎后溢价率会被迅速压向 0，价格向转股价值靠拢，
                常见两位数回撤。本页默认排除已公告的券，但公告是每天盘后发的，持有期内要自己盯。
              </li>
              <li>
                <b className="text-foreground">下修要分清状态</b>：转股价下修会抬升转股价值，对双低是利好；
                「下修计数」大不代表坏，但要区分「已经下修」和「满足条件待下修」，后者有博弈也有落空。
              </li>
              <li>
                <b className="text-foreground">回测的转股价是近似值</b>：历史区间用当前转股价折算，退市券又缺历史转股价，
                结果存在存活偏差；请只看方向与参数稳健性，不要把年化当收益承诺。
              </li>
              <li>
                <b className="text-foreground">成交额是估算</b>：按 volume×close 折算，只用于过滤和展示，不是真实成交额，
                小券在弱流动性时段的实际滑点会明显更大。
              </li>
              <li>
                <b className="text-foreground">数据时点</b>：快照 15:20 更新一次，17:30 兜底。盘中打开看到的是上一交易日收盘数据，
                不是实时价。
              </li>
              <li>
                <b className="text-foreground">回测收益温和</b>：这类策略长期年化个位数、回撤可能接近 20%，
                靠的是纪律和分散，不是弹性。别上杠杆，也别把某一段的高收益当常态。
              </li>
            </ul>
          </section>

          <p className="text-[10.5px] text-muted">
            补充两条交易规则：转债 T+0、无涨跌停（上市首日除外），深市盘中有临停；临近到期或规模很小的券，
            报价稀疏、买卖价差大。以上仅为研究工具的使用说明，不构成投资建议。
          </p>
        </div>
      )}
    </div>
  )
}

function TempCard({ label, value, hint, tone }: { label: string; value: string; hint?: string; tone?: 'up' | 'down' }) {  return (
    <div className={`${cardCls} px-3 py-2.5`}>
      <div className="text-[11px] text-muted">{label}</div>
      <div className={`mt-0.5 text-[20px] font-semibold tabular-nums ${tone === 'down' ? 'text-bear' : tone === 'up' ? 'text-bull' : 'text-foreground'}`}>
        {value}
      </div>
      {hint && <div className="mt-0.5 text-[10px] text-muted">{hint}</div>}
    </div>
  )
}

function NavChart({ result }: { result: CbBacktestResult }) {
  const ct = useChartTheme()
  const capital = result.metrics?.initial_capital ?? 1_000_000
  const option = useMemo<EChartsOption | null>(() => {
    if (!result.equity.length) return null
    const dates = result.equity.map(e => e.date)
    return {
      animation: false,
      grid: { left: 52, right: 64, top: 28, bottom: 34 },
      tooltip: {
        trigger: 'axis', label: { backgroundColor: ct.crosshairLabelBg },
        axisPointer: { type: 'line', lineStyle: { color: ct.border } },
      },
      xAxis: {
        type: 'category', data: dates, boundaryGap: false,
        axisLabel: { color: ct.text, fontSize: 10, interval: Math.floor(dates.length / 6) },
        axisLine: { lineStyle: { color: ct.border } },
      },
      yAxis: [
        {
          type: 'value', scale: true,
          axisLabel: { color: ct.text, fontSize: 10, formatter: (v: number) => v.toFixed(0) },
          splitLine: { lineStyle: { color: ct.border, opacity: 0.4 } },
        },
        {
          type: 'value', scale: true,
          axisLabel: { color: ct.text, fontSize: 10, formatter: (v: number) => fmtAmount(v) },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: '上证指数', type: 'line', showSymbol: false, smooth: false, yAxisIndex: 0,
          data: result.equity.map(e => e.sh ?? null),
          lineStyle: { width: 1.2, color: '#f59e0b' },
          tooltip: { valueFormatter: (v: unknown) => (typeof v === 'number' ? v.toFixed(2) : '—') },
        },
        {
          name: '双低组合', type: 'line', showSymbol: false, smooth: false, yAxisIndex: 1,
          data: result.equity.map(e => e.value ?? capital * e.nav),
          lineStyle: { width: 1.6, color: '#3b82f6' },
          tooltip: { valueFormatter: (v: unknown) => fmtMoney(typeof v === 'number' ? v : null) },
        },
        {
          name: '等权基准', type: 'line', showSymbol: false, smooth: false, yAxisIndex: 1,
          data: result.equity.map(e => (e.bench == null ? null : capital * e.bench)),
          lineStyle: { width: 1.2, color: '#64748b', type: 'dashed' },
          tooltip: { valueFormatter: (v: unknown) => fmtMoney(typeof v === 'number' ? v : null) },
        },
      ],
      legend: {
        top: 0, left: 48, itemWidth: 10, itemHeight: 8, itemGap: 14,
        textStyle: { color: ct.text, fontSize: 10 },
        data: ['上证指数', '双低组合', '等权基准'],
      },
    }
  }, [result, ct, capital])
  const ref = useECharts(option, [option])
  return <div ref={ref} className="h-[320px] w-full" />
}

const MONTHS = ['01', '02', '03', '04', '05', '06', '07', '08', '09', '10', '11', '12']

/** 月度收益热力图：行=年，列=12 个月，右侧全年（按月度复利） */
function MonthlyHeatmap({ monthly }: { monthly: Record<string, Record<string, number>> }) {
  const years = Object.keys(monthly).sort()
  const cellCls = (v: number | undefined) => {
    if (v == null) return 'text-muted'
    if (v >= 0.03) return 'bg-bull/25 text-bull'
    if (v >= 0.01) return 'bg-bull/15 text-bull'
    if (v > 0) return 'text-bull'
    if (v <= -0.03) return 'bg-bear/25 text-bear'
    if (v <= -0.01) return 'bg-bear/15 text-bear'
    return 'text-bear'
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[620px] text-[10px]">
        <thead>
          <tr className="text-muted">
            <th className="py-1 text-left font-normal">年份</th>
            {MONTHS.map(m => <th key={m} className="py-1 text-right font-normal">{m}月</th>)}
            <th className="py-1 text-right font-normal">全年</th>
          </tr>
        </thead>
        <tbody>
          {years.map(y => {
            const vals = monthly[y] ?? {}
            const total = Object.values(vals).reduce((acc, v) => acc * (1 + v), 1) - 1
            return (
              <tr key={y} className="border-t border-border/40">
                <td className="py-0.5 pr-1 text-muted">{y}</td>
                {MONTHS.map(m => (
                  <td key={m} className={`px-0.5 py-0.5 text-right tabular-nums ${cellCls(vals[m])}`}>
                    {vals[m] == null ? '—' : (vals[m] * 100).toFixed(1)}
                  </td>
                ))}
                <td className={`px-1 py-0.5 text-right font-medium tabular-nums ${total >= 0 ? 'text-bull' : 'text-bear'}`}>
                  {(total * 100).toFixed(2)}%
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

/** 净值水下曲线：相对历史最高点的回撤（%） */
function DrawdownChart({ equity }: { equity: { date: string; nav: number }[] }) {
  const ct = useChartTheme()
  const option = useMemo<EChartsOption>(() => {
    let peak = 1
    const rows = equity.map(e => {
      peak = Math.max(peak, e.nav)
      return [e.date, Math.round((e.nav / peak - 1) * 10000) / 100] as [string, number]
    })
    return {
      backgroundColor: 'transparent',
      grid: { left: 44, right: 12, top: 8, bottom: 20 },
      xAxis: {
        type: 'category',
        data: rows.map(r => r[0]),
        axisLabel: { color: ct.text, fontSize: 10, hideOverlap: true },
        axisLine: { lineStyle: { color: ct.grid } },
        axisTick: { show: false },
      },
      yAxis: {
        type: 'value',
        max: 0,
        axisLabel: { color: ct.text, fontSize: 10, formatter: '{value}%' },
        splitLine: { lineStyle: { color: ct.grid, opacity: 0.4 } },
      },
      tooltip: {
        trigger: 'axis',
        backgroundColor: ct.tooltipBg,
        borderColor: ct.tooltipBorder,
        textStyle: { color: ct.tooltipText, fontSize: 11 },
        valueFormatter: (v: unknown) => `${Number(v).toFixed(2)}%`,
      },
      series: [{
        type: 'line',
        data: rows.map(r => r[1]),
        showSymbol: false,
        lineStyle: { width: 1, color: '#12b76a' },
        areaStyle: { color: 'rgba(18,183,106,0.18)' },
        name: '回撤',
      }],
    }
  }, [equity, ct])
  const ref = useECharts(option, [option])
  return <div ref={ref} className="h-[150px] w-full" />
}

const REB_LABEL: Record<string, string> = { weekly: '每周', biweekly: '双周', monthly: '每月' }
const inpCls = 'h-6 rounded-btn border border-border bg-base px-1.5 text-foreground'
const selCls = 'h-6 rounded-btn border border-border bg-base px-1 text-foreground'

function BacktestPanel({ n: defaultN }: { n: number }) {
  const [form, setForm] = useState({
    n: defaultN,
    rebalance: 'weekly' as 'weekly' | 'biweekly' | 'monthly',
    feePct: 0.1,
    buffer: 1,
    start: '2023-08-21',
    minRating: 'AA-',
    priceMin: 80,
    priceMax: 130,
    minScale: 2,
    capital: 1_000_000,
  })
  const [result, setResult] = useState<CbBacktestResult | null>(null)
  const [sens, setSens] = useState<Record<string, CbBacktestMetrics> | null>(null)
  /** 展开逐券明细的调仓期（日期字符串） */
  const [expanded, setExpanded] = useState<string | null>(null)
  const set = <K extends keyof typeof form>(k: K, v: (typeof form)[K]) => setForm(f => ({ ...f, [k]: v }))
  const priceInvalid = form.priceMin >= form.priceMax
  const toParams = (extra?: Partial<CbBacktestParams>): CbBacktestParams => ({
    n: form.n,
    rebalance: form.rebalance,
    fee: form.feePct / 100,
    buffer: form.buffer,
    start: form.start,
    min_rating: form.minRating,
    price_min: form.priceMin,
    price_max: form.priceMax,
    min_scale: form.minScale,
    initial_capital: form.capital,
    ...extra,
  })
  const runMut = useMutation({
    mutationFn: (extra?: Partial<CbBacktestParams>) => api.cbDualLowBacktest(toParams(extra)),
    onSuccess: d => {
      if ('scales' in d) setSens(d.scales)
      else { setResult(d as CbBacktestResult); setSens(null) }
    },
  })
  const m = result?.metrics
  const rp = result?.params as
    | { n?: number; rebalance?: string; buffer?: number; fee?: number; start?: string; end?: string; initial_capital?: number }
    | undefined
  /** 表单改过但还没重新跑，避免把旧结果的指标当成新参数的结果 */
  const dirty = !!rp && (
    rp.n !== form.n ||
    rp.rebalance !== form.rebalance ||
    rp.buffer !== form.buffer ||
    Math.abs((rp.initial_capital ?? 1_000_000) - form.capital) > 1 ||
    Math.abs((rp.fee ?? 0.001) - form.feePct / 100) > 1e-9
  )

  const exportCsv = () => {
    if (!result) return
    const q = (v: string | number | null | undefined) => {
      const s = v == null ? '' : String(v)
      return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
    }
    const lines: string[] = ['双低策略回测']
    const kv = (k: string, v: string | number | null | undefined) => lines.push(`${q(k)},${q(v)}`)
    kv('N', rp?.n)
    kv('调仓频率', rp?.rebalance)
    kv('缓冲', `${rp?.buffer ?? 1}xN`)
    kv('双边费率', `${((rp?.fee ?? 0.001) * 100).toFixed(2)}%`)
    kv('区间', `${rp?.start}~${rp?.end}`)
    kv('初始资金', rp?.initial_capital ?? 1_000_000)
    kv('期末权益', m?.final_value == null ? null : m.final_value.toFixed(2))
    kv('累计收益', fmtPct(m?.total_return == null ? null : m.total_return * 100))
    kv('年化', fmtPct(m?.annual_return == null ? null : m.annual_return * 100))
    kv('同期上证', fmtPct(m?.sh_total_return == null ? null : m.sh_total_return * 100))
    kv('超额(vs上证)', fmtPct(m?.excess_vs_sh == null ? null : m.excess_vs_sh * 100))
    kv('超额(vs等权)', fmtPct(m?.excess_return == null ? null : m.excess_return * 100))
    kv('最大回撤', fmtPct(m?.max_drawdown == null ? null : m.max_drawdown * 100))
    kv('回撤区间', `${m?.mdd_start ?? ''}~${m?.mdd_trough ?? ''}`)
    kv('修复天数', m?.mdd_recover_days ?? '未修复')
    kv('夏普', m?.sharpe == null ? null : m.sharpe.toFixed(3))
    kv('卡玛', m?.calmar == null ? null : m.calmar.toFixed(3))
    kv('年化波动', fmtPct(m?.volatility == null ? null : m.volatility * 100))
    kv('周胜率', fmtPct(m?.win_rate == null ? null : m.win_rate * 100))
    kv('平均换手', fmtPct(m?.avg_turnover == null ? null : m.avg_turnover * 100))
    kv('成本累计', fmtPct(m?.cost_total == null ? null : m.cost_total * 100))
    kv('期末净值', m?.final_nav)
    lines.push('', '净值曲线', '日期,净值,等权基准净值,上证点位,组合权益')
    result.equity.forEach(e => lines.push(
      `${e.date},${e.nav},${e.bench ?? ''},${e.sh ?? ''},${e.value == null ? '' : e.value.toFixed(2)}`,
    ))
    lines.push('', '调仓明细', '调仓日,换手%,本期收益%,保留,买入数,卖出数,持仓明细(代码:名称:期间收益%)')
    result.holdings.forEach(h => {
      lines.push([
        h.date,
        (h.turnover * 100).toFixed(2),
        ((h.period_ret ?? 0) * 100).toFixed(2),
        h.kept,
        h.buys.length,
        h.sells.length,
        (h.items ?? []).map(i => `${i.code}:${i.name}:${i.ret == null ? '' : (i.ret * 100).toFixed(2)}`).join(' '),
      ].map(q).join(','))
    })
    const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `cb-dual-low-${result.run_id ?? 'result'}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }

  return (
    <div className="space-y-3">
      <div className={`${cardCls} p-3`}>
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <span className="text-[12px] font-medium text-foreground">回测参数</span>
          <span className="text-[10px] text-muted">改完点「运行回测」，结果不会自动跟着变</span>
          <button
            onClick={() => setForm({
              n: defaultN, rebalance: 'weekly', feePct: 0.1, buffer: 1,
              start: '2023-08-21', minRating: 'AA-', priceMin: 80, priceMax: 130, minScale: 2,
              capital: 1_000_000,
            })}
            className="ml-auto text-[11px] text-muted hover:text-foreground"
          >
            恢复默认
          </button>
        </div>

        <div className="grid grid-cols-2 gap-x-3 gap-y-2 text-[11px] md:grid-cols-4">
          <label className="flex items-center gap-1.5 text-muted">
            持仓只数 N
            <input
              type="number" min={1} max={100} value={form.n}
              onChange={e => set('n', Math.max(1, Math.min(100, Number(e.target.value) || 1)))}
              className={`${inpCls} w-14`}
            />
          </label>
          <label className="flex items-center gap-1.5 text-muted">
            调仓频率
            <select value={form.rebalance} onChange={e => set('rebalance', e.target.value as typeof form.rebalance)} className={selCls}>
              <option value="weekly">每周</option>
              <option value="biweekly">双周</option>
              <option value="monthly">每月</option>
            </select>
          </label>
          <label className="flex items-center gap-1.5 text-muted" title="老持仓跌出前 N×缓冲 名才卖，否则继续持有">
            持仓缓冲
            <select value={form.buffer} onChange={e => set('buffer', Number(e.target.value))} className={selCls}>
              <option value={1}>1×（严格前 N）</option>
              <option value={1.5}>1.5×</option>
              <option value={2}>2×</option>
              <option value={3}>3×</option>
            </select>
          </label>
          <label className="flex items-center gap-1.5 text-muted">
            双边费率
            <input
              type="number" step={0.01} min={0} max={2} value={form.feePct}
              onChange={e => set('feePct', Math.max(0, Math.min(2, Number(e.target.value) || 0)))}
              className={`${inpCls} w-14`}
            />
            %
          </label>
          <label className="flex items-center gap-1.5 text-muted">
            起始日期
            <input type="date" value={form.start} min="2023-08-01" onChange={e => set('start', e.target.value)} className={selCls} />
          </label>
          <label className="flex items-center gap-1.5 text-muted">
            评级 ≥
            <select value={form.minRating} onChange={e => set('minRating', e.target.value)} className={selCls}>
              {['AA-', 'AA', 'AA+', 'AAA'].map(x => <option key={x} value={x}>{x}</option>)}
            </select>
          </label>
          <label className="flex items-center gap-1.5 text-muted">
            价格
            <input
              type="number" value={form.priceMin}
              onChange={e => set('priceMin', Number(e.target.value))}
              className={`${inpCls} w-14`}
            />
            ~
            <input
              type="number" value={form.priceMax}
              onChange={e => set('priceMax', Number(e.target.value))}
              className={`${inpCls} w-14`}
            />
          </label>
          <label className="flex items-center gap-1.5 text-muted">
            剩余规模 ≥
            <input
              type="number" value={form.minScale}
              onChange={e => set('minScale', Number(e.target.value))}
              className={`${inpCls} w-12`}
            />
            亿
          </label>
          <label className="flex items-center gap-1.5 text-muted" title="用于换算期末权益，不影响收益率">
            初始资金
            <input
              type="number" step={10000} min={1000} value={form.capital}
              onChange={e => set('capital', Math.max(1000, Number(e.target.value) || 1000))}
              className={`${inpCls} w-24`}
            />
            元
          </label>
        </div>

        <div className="mt-2.5 flex flex-wrap items-center gap-2">
          <button
            onClick={() => runMut.mutate(undefined)}
            disabled={runMut.isPending || priceInvalid}
            className="inline-flex h-7 items-center gap-1.5 rounded-btn bg-accent px-3 text-[12px] font-medium text-white disabled:opacity-50"
          >
            {runMut.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
            运行回测
          </button>
          <button
            onClick={() => runMut.mutate({ sensitivity: true })}
            disabled={runMut.isPending || priceInvalid}
            className="inline-flex h-7 items-center gap-1.5 rounded-btn border border-border px-3 text-[12px] text-foreground hover:bg-elevated disabled:opacity-50"
          >
            四档敏感性
          </button>
          <span className="text-[10px] text-muted">
            {form.n} 只 · {REB_LABEL[form.rebalance]} · 等权 · 双边 {(form.feePct).toFixed(2)}%
            {form.buffer > 1 ? ` · 缓冲 ${form.buffer}×N` : ''} · 回测不含成交额与强赎过滤
          </span>
          {result?.elapsed_s != null && <span className="text-[10px] text-muted">耗时 {result.elapsed_s}s</span>}
        </div>
        {priceInvalid && <div className="mt-1.5 text-[11px] text-danger">价格下限必须小于上限</div>}
        {runMut.isError && (
          <div className="mt-2 text-[11px] text-danger">回测失败：{String(runMut.error).slice(0, 200)}</div>
        )}
        {result?.error && <div className="mt-2 text-[11px] text-danger">{result.error}</div>}
      </div>

      {m && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-muted">
            <span>
              本次结果：{rp?.n ?? '—'} 只 · {REB_LABEL[rp?.rebalance ?? 'weekly']} · 缓冲 {rp?.buffer ?? 1}×N ·
              双边 {((rp?.fee ?? 0.001) * 100).toFixed(2)}% · 初始 {fmtMoney(rp?.initial_capital ?? 1_000_000)}{' '}
              · {rp?.start ?? '—'} ~ {rp?.end ?? '—'}
              {dirty ? '（与上方参数不一致，点「运行回测」更新）' : ''}
            </span>
            <button
              type="button"
              onClick={exportCsv}
              className="inline-flex h-6 items-center gap-1 rounded-btn border border-border px-2 text-[10px] text-muted hover:text-foreground"
              title="导出指标、净值与全部调仓明细"
            >
              <ArrowDown className="h-3 w-3" />
              导出 CSV
            </button>
          </div>

          <div className="grid grid-cols-2 gap-2 md:grid-cols-3 lg:grid-cols-5">
            <TempCard
              label="累计收益"
              value={fmtPct(m.total_return * 100)}
              tone={m.total_return >= 0 ? 'up' : 'down'}
              hint={`期末 ${fmtMoney(m.final_value)} · 等权 ${fmtPct((m.bench_total_return ?? 0) * 100)}`}
            />
            <TempCard label="年化" value={fmtPct(m.annual_return * 100)} tone={m.annual_return >= 0 ? 'up' : 'down'} />
            <TempCard
              label="超额收益"
              value={fmtPct((m.excess_vs_sh ?? m.excess_return) == null ? null : (m.excess_vs_sh ?? m.excess_return)! * 100)}
              tone={(m.excess_vs_sh ?? m.excess_return ?? 0) >= 0 ? 'up' : 'down'}
              hint={`vs 上证 ${fmtPct((m.sh_total_return ?? 0) * 100)} · 等权超额 ${fmtPct((m.excess_return ?? 0) * 100)}`}
            />
            <TempCard
              label="最大回撤"
              value={fmtPct(m.max_drawdown * 100)}
              tone={m.max_drawdown >= 0 ? 'up' : 'down'}
              hint={m.mdd_trough ? `${m.mdd_start} 峰值 → ${m.mdd_trough} 谷底${m.mdd_recover_days == null ? '（未修复）' : `，${m.mdd_recover_days} 天修复`}` : undefined}
            />
            <TempCard label="夏普" value={m.sharpe == null ? '—' : m.sharpe.toFixed(2)} />
            <TempCard label="卡玛" value={m.calmar == null ? '—' : m.calmar.toFixed(2)} hint="年化 / 回撤" />
            <TempCard label="年化波动" value={m.volatility == null ? '—' : fmtPct(m.volatility * 100)} />
            <TempCard
              label="周胜率"
              value={m.win_rate == null ? '—' : fmtPct(m.win_rate * 100, 0)}
              hint={`最好 ${fmtPct((m.best_period ?? 0) * 100, 1)} / 最差 ${fmtPct((m.worst_period ?? 0) * 100, 1)}`}
            />
            <TempCard
              label="平均换手"
              value={m.avg_turnover == null ? '—' : fmtPct(m.avg_turnover * 100, 1)}
              hint={`${m.rebalance_count} 次调仓`}
            />
            <TempCard
              label="平均保留"
              value={m.avg_hold_ratio == null ? '—' : fmtPct(m.avg_hold_ratio * 100, 0)}
              hint={`成本累计 ${fmtPct((m.cost_total ?? 0) * 100)}`}
            />
          </div>

          <div className={`${cardCls} p-3`}>
            <div className="mb-1 flex items-center justify-between">
              <span className="text-[12px] font-medium text-foreground">
                净值曲线
                <span className="ml-2 text-[10px] font-normal text-muted">左轴上证点位 · 右轴组合资金</span>
              </span>
              <span className="text-[10px] text-muted">{result?.params?.start as string} ~ {result?.params?.end as string}</span>
            </div>
            <NavChart result={result!} />
            {result && result.equity.length > 1 && (
              <div className="mt-2 border-t border-border/40 pt-2">
                <div className="mb-1 text-[10px] text-muted">水下曲线（相对历史最高点的回撤）</div>
                <DrawdownChart equity={result.equity} />
              </div>
            )}
          </div>

          <div className={`${cardCls} p-3`}>
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <span className="text-[12px] font-medium text-foreground">分年度收益</span>
              {m.final_nav != null && (
                <span className="text-[10px] text-muted">
                  {m.final_value != null ? `期末权益 ${fmtMoney(m.final_value)} · ` : ''}期末净值 {m.final_nav.toFixed(4)}
                </span>
              )}
            </div>
            <div className="flex flex-wrap gap-2">
              {Object.entries(m.yearly).map(([y, v]) => (
                <div key={y} className="rounded-btn border border-border px-2.5 py-1 text-[11px]">
                  <span className="text-muted">{y}</span>
                  <span className={`ml-2 tabular-nums ${v >= 0 ? 'text-bull' : 'text-bear'}`}>
                    {fmtPct(v * 100)}
                  </span>
                </div>
              ))}
            </div>
            {m.monthly && Object.keys(m.monthly).length > 0 && (
              <div className="mt-3 border-t border-border/40 pt-2">
                <div className="mb-1 flex items-center justify-between">
                  <span className="text-[11px] font-medium text-foreground">月度收益（%）</span>
                  <span className="text-[10px] text-muted">红=正 · 绿=负 · 空=未交易</span>
                </div>
                <MonthlyHeatmap monthly={m.monthly} />
              </div>
            )}
          </div>

          {result?.holdings?.length > 0 && (
            <div className={`${cardCls} p-3`}>
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <span className="text-[12px] font-medium text-foreground">
                  调仓记录 <span className="text-muted">（全部 {result.holdings.length} 期）</span>
                </span>
                <span className="text-[10px] text-muted">
                  {form.buffer > 1
                    ? `缓冲 ${form.buffer}×N：老持仓跌出前 ${Math.round(form.n * form.buffer)} 名才卖，空位按双低顺序补入`
                    : `严格按双低前 ${form.n} 名换仓`}
                </span>
              </div>
              <div className="max-h-[420px] overflow-y-auto overflow-x-auto">
                <table className="w-full min-w-[560px] text-[11px]">
                  <thead className="sticky top-0 z-10 bg-surface">
                    <tr className="border-b border-border text-muted">
                      <th className="py-1 text-left font-normal">调仓日</th>
                      <th className="py-1 text-right font-normal">换手</th>
                      <th className="py-1 text-right font-normal">本期收益</th>
                      <th className="py-1 text-right font-normal">保留</th>
                      <th className="py-1 text-right font-normal">买入</th>
                      <th className="py-1 text-right font-normal">卖出</th>
                      <th className="py-1 text-right font-normal">明细</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...result.holdings].reverse().map((h, idx) => {
                      const isLast = idx === 0
                      const open = expanded === h.date
                      return (
                        <Fragment key={h.date}>
                          <tr
                            className="cursor-pointer border-b border-border/40 tabular-nums hover:bg-elevated/40"
                            onClick={() => setExpanded(open ? null : h.date)}
                          >
                            <td className="py-1 text-muted">{h.date}</td>
                            <td className="py-1 text-right">{fmtPct(h.turnover * 100, 0)}</td>
                            <td className={`py-1 text-right ${isLast ? 'text-muted' : (h.period_ret ?? 0) >= 0 ? 'text-bull' : 'text-bear'}`}>
                              {isLast ? '持有中' : fmtPct((h.period_ret ?? 0) * 100, 1)}
                            </td>
                            <td className="py-1 text-right text-muted">{h.kept}</td>
                            <td className="py-1 text-right text-bull" title={h.buys.map(b => `${b.name} ${b.code}`).join('、') || '无'}>
                              {h.buys.length}
                            </td>
                            <td className="py-1 text-right text-bear" title={h.sells.map(s => `${s.name} ${s.code}`).join('、') || '无'}>
                              {h.sells.length}
                            </td>
                            <td className="py-1 text-right text-muted">{open ? '收起' : '展开'}</td>
                          </tr>
                          {open && (
                            <tr key={`${h.date}-detail`}>
                              <td colSpan={7} className="border-b border-border/40 bg-base/40 px-2 py-2">
                                <div className="grid grid-cols-2 gap-x-4 gap-y-1 text-[10px] md:grid-cols-4">
                                  {(h.items ?? []).map(it => (
                                    <div key={it.code} className="flex items-baseline justify-between gap-1">
                                      <span className="truncate text-muted">
                                        {it.name}
                                        <span className="ml-1 font-mono">{it.code}</span>
                                      </span>
                                      <span className={`shrink-0 tabular-nums ${isLast ? 'text-muted' : (it.ret ?? 0) >= 0 ? 'text-bull' : 'text-bear'}`}>
                                        {isLast ? '持有中' : it.ret == null ? '—' : fmtPct(it.ret * 100, 1)}
                                      </span>
                                    </div>
                                  ))}
                                </div>
                                <div className="mt-1.5 text-[10px] text-muted">
                                  期间收益 = 下一调仓日收盘 / 本期调仓日收盘 − 1；最后一行尚未结算。
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      )
                    })}
                  </tbody>
                </table>
              </div>
              <div className="mt-1.5 text-[10px] text-muted">
                点任意一行看该期 20 只券的进出价与期间收益；顶部「买入 / 卖出」悬停也可看名单。
              </div>
            </div>
          )}
        </>
      )}

      {sens && (
        <div className={`${cardCls} p-3`}>
          <div className="mb-2 text-[12px] font-medium text-foreground">转股价敏感性（历史转股价只有当前值，靠四档扰动看结论是否稳）</div>
          <table className="w-full text-[11px]">
            <thead>
              <tr className="border-b border-border text-muted">
                <th className="py-1 text-left font-normal">转股价系数</th>
                <th className="py-1 text-right font-normal">年化</th>
                <th className="py-1 text-right font-normal">最大回撤</th>
                <th className="py-1 text-right font-normal">夏普</th>
                <th className="py-1 text-right font-normal">累计</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(sens).map(([k, v]) => (
                <tr key={k} className="border-b border-border/40 tabular-nums">
                  <td className="py-1">×{k}</td>
                  <td className="py-1 text-right">{fmtPct((v.annual_return ?? 0) * 100)}</td>
                  <td className="py-1 text-right text-bear">{fmtPct((v.max_drawdown ?? 0) * 100)}</td>
                  <td className="py-1 text-right">{v.sharpe == null ? '—' : v.sharpe.toFixed(2)}</td>
                  <td className="py-1 text-right">{fmtPct((v.total_return ?? 0) * 100)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {result?.note && <div className="text-[10px] text-muted">{result.note}</div>}
    </div>
  )
}

export function ConvertibleBondDualLow() {
  const [tab, setTab] = useState<'list' | 'backtest'>('list')
  const [n, setN] = useState(20)
  const [minRating, setMinRating] = useState('AA-')
  const [priceMin, setPriceMin] = useState(80)
  const [priceMax, setPriceMax] = useState(130)
  const [minScale, setMinScale] = useState(2)
  const [excludeRedeem, setExcludeRedeem] = useState(true)
  /** 正股日K 弹窗目标；null = 关闭 */
  const [preview, setPreview] = useState<StockPreview | null>(null)
  /** 转债预览弹窗目标；null = 关闭。与个股预览互斥，同一时间只开一个 */
  const [bondPreview, setBondPreview] = useState<CbDualLowRow | null>(null)
  /** 表格排序；null = 后端默认的双低升序 */
  const [sort, setSort] = useState<SortState | null>(null)

  const q = useQuery({
    queryKey: ['cb-dual-low', n, minRating, priceMin, priceMax, minScale, excludeRedeem],
    queryFn: () => api.cbDualLow({
      n, min_rating: minRating, price_min: priceMin, price_max: priceMax,
      min_scale: minScale, exclude_redeem: excludeRedeem,
    }),
  })
  const data: CbDualLowResponse | undefined = q.data
  // 排序作用于「全部通过过滤的券」，再取前 N —— 这样「按价格升序」拿到的是最便宜的 20 只，
  // 而不是在双低前 20 内部重排（后者信息量为零）。
  const sortedRows = useMemo(() => {
    const rows = data?.rows ?? []
    if (!sort) return rows
    const sign = sort.dir === 'asc' ? 1 : -1
    return [...rows].sort((a, b) => {
      const av = a[sort.key]
      const bv = b[sort.key]
      if (av == null && bv == null) return 0
      if (av == null) return 1   // 空值恒排末尾，不随方向翻转
      if (bv == null) return -1
      return (av - bv) * sign
    })
  }, [data, sort])
  const top = useMemo(() => sortedRows.slice(0, n), [sortedRows, n])

  // 给 AI 助手提供当前筛选与选中转债；弹窗选中时同时给出正股，便于直接追问。
  useEffect(() => {
    setPageContext({
      page: '可转债双低榜单',
      route: '/convertible-bond/dual-low',
      page_data: {
        tab,
        n,
        min_rating: minRating,
        price_min: priceMin,
        price_max: priceMax,
        min_scale: minScale,
        exclude_redeem: excludeRedeem,
        sort: sort ? `${sort.key}:${sort.dir}` : 'dblow:asc',
        selected_bond: bondPreview ? `${bondPreview.name ?? ''}(${bondPreview.code})` : null,
        selected_stock: preview ? `${preview.name}(${preview.symbol})` : null,
        trade_date: data?.trade_date ?? null,
      },
    }, '/convertible-bond/dual-low')
  }, [tab, n, minRating, priceMin, priceMax, minScale, excludeRedeem, sort, bondPreview, preview, data?.trade_date])

  // 弹窗内左右切股：用全部候选的正股（按 symbol 去重），而不是仅当前展示的 N 只，
  // 免得切到榜尾就断档。
  const navList = useMemo(() => {
    const map = new Map<string, string>()
    for (const r of data?.rows ?? []) {
      const sym = toStockSymbol(r.stock_code)
      if (sym && !map.has(sym)) map.set(sym, r.stock_name ?? sym)
    }
    return [...map.entries()].map(([symbol, name]) => ({ symbol, name }))
  }, [data])

  const onSort = (key: SortKey) => {
    setSort(prev => {
      if (!prev || prev.key !== key) return { key, dir: SORT_FIRST[key] }
      if (prev.dir === SORT_FIRST[key]) return { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' }
      return null
    })
  }

  return (
    <div className="mx-auto w-full max-w-[1240px] px-3 py-4">
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <div>
          <h1 className="text-[20px] font-semibold text-foreground">双低榜单</h1>
          <p className="mt-0.5 text-[11px] text-muted">
            双低值 = 价格（元）+ 溢价率（百分点）· 快照 {data?.trade_date ?? '—'}
            {data?.market_temp ? ` · 全市场 ${data.market_temp.total} 只` : ''}
          </p>
        </div>
        <div className="ml-auto flex items-center gap-2">
          <div className="flex rounded-btn border border-border p-0.5">
            {(['list', 'backtest'] as const).map(t => (
              <button
                key={t}
                onClick={() => setTab(t)}
                className={`h-6 rounded-btn px-2.5 text-[11px] ${tab === t ? 'bg-accent text-white' : 'text-muted hover:text-foreground'}`}
              >
                {t === 'list' ? '榜单' : '回测'}
              </button>
            ))}
          </div>
          <button
            onClick={() => q.refetch()}
            disabled={q.isFetching}
            className="inline-flex h-7 items-center gap-1 rounded-btn border border-border px-2.5 text-[11px] text-foreground hover:bg-elevated disabled:opacity-50"
          >
            {q.isFetching ? <Loader2 className="h-3 w-3 animate-spin" /> : <RefreshCw className="h-3 w-3" />}
            刷新
          </button>
        </div>
      </div>

      <div className="mb-3 flex items-start gap-2 rounded-btn border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-[11px] text-amber-700 dark:text-amber-400">
        <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
        <span>
          双低陷阱：低双低不等于低风险。评级 A 及以下、剩余规模小于 2 亿的券一律不进候选池——
          美锦转债 127061 曾以 90.85 的双低值排第一，但评级只有 A、规模 35.9 亿，是标准陷阱。
        </span>
      </div>

      <StrategyGuide n={n} />

      {tab === 'list' ? (
        <>
          <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-4">
            <TempCard label="价格中位数" value={fmt(data?.market_temp?.price_median, 3)} hint="全市场" />
            <TempCard label="溢价率中位数" value={fmtPct(data?.market_temp?.premium_median)} hint="全市场" />
            <TempCard label="折价券" value={String(data?.market_temp?.discount_count ?? '—')} hint="溢价率 < 0" />
            <TempCard label="低溢价券" value={String(data?.market_temp?.low_premium_count ?? '—')} hint="溢价率 < 5%" />
          </div>

          <div className={`${cardCls} mb-3 flex flex-wrap items-end gap-2 p-3 text-[11px]`}>
            <label className="text-muted">
              N
              <select
                value={n}
                onChange={e => setN(Number(e.target.value))}
                className="ml-1 h-7 rounded-btn border border-border bg-base px-2 text-foreground"
              >
                {[10, 20, 30, 50].map(x => <option key={x} value={x}>{x}</option>)}
              </select>
            </label>
            <label className="text-muted">
              评级 ≥
              <select
                value={minRating}
                onChange={e => setMinRating(e.target.value)}
                className="ml-1 h-7 rounded-btn border border-border bg-base px-2 text-foreground"
              >
                {['AA-', 'AA', 'AA+', 'AAA'].map(x => <option key={x} value={x}>{x}</option>)}
              </select>
            </label>
            <label className="text-muted">
              价格
              <input
                type="number" value={priceMin} onChange={e => setPriceMin(Number(e.target.value))}
                className="ml-1 h-7 w-16 rounded-btn border border-border bg-base px-2 text-foreground"
              />
              <span className="mx-1">~</span>
              <input
                type="number" value={priceMax} onChange={e => setPriceMax(Number(e.target.value))}
                className="h-7 w-16 rounded-btn border border-border bg-base px-2 text-foreground"
              />
            </label>
            <label className="text-muted">
              剩余规模 ≥
              <input
                type="number" value={minScale} onChange={e => setMinScale(Number(e.target.value))}
                className="ml-1 h-7 w-14 rounded-btn border border-border bg-base px-2 text-foreground"
              />
              亿
            </label>
            <label className="flex items-center gap-1 text-muted">
              <input type="checkbox" checked={excludeRedeem} onChange={e => setExcludeRedeem(e.target.checked)} />
              排除已公告强赎
            </label>
            <span className="ml-auto text-muted">
              通过 {data?.count ?? 0} 只
              {data?.excluded && Object.keys(data.excluded).length > 0
                ? ` · 剔除 ${Object.entries(data.excluded).map(([k, v]) => `${k}${v}`).join(' / ')}`
                : ''}
            </span>
          </div>

          {q.isError && <div className="mb-2 text-[12px] text-danger">加载失败：{String(q.error).slice(0, 200)}</div>}
          {data?.error && <div className="mb-2 text-[12px] text-danger">{data.error}</div>}

          <div className={`${cardCls} overflow-x-auto`}>
            {sort && (
              <div className="flex flex-wrap items-center gap-2 border-b border-border/40 px-2 py-1.5 text-[10px] text-muted">
                <span>
                  已按「{SORT_LABEL[sort.key]}」{sort.dir === 'asc' ? '升序' : '降序'}排列
                  （排序范围：全部 {data?.count ?? 0} 只候选，取前 {n}）
                </span>
                <button
                  type="button"
                  onClick={() => setSort(null)}
                  className="rounded px-1 text-accent hover:underline"
                >
                  恢复双低排序
                </button>
              </div>
            )}
            <table className="w-full min-w-[980px] text-[12px]">
              <thead>
                <tr className="border-b border-border text-[11px] text-muted">
                  <th
                    className="px-2 py-2 text-left font-normal"
                    title="双低排名（后端按双低值升序的名次，不随表格排序变化）"
                  >
                    #
                  </th>
                  <th className="px-2 py-2 text-left font-normal">转债</th>
                  <SortTh label="价格" col="price" sort={sort} onSort={onSort} />
                  <SortTh label="溢价率" col="premium_rt" sort={sort} onSort={onSort} />
                  <SortTh label="双低值" col="dblow" sort={sort} onSort={onSort} />
                  <th className="px-2 py-2 text-left font-normal">评级</th>
                  <SortTh label="剩余规模" col="curr_iss_amt" sort={sort} onSort={onSort} />
                  <SortTh label="成交额(估)" col="amount_est" sort={sort} onSort={onSort} />
                  <th className="px-2 py-2 text-left font-normal">正股</th>
                  <th className="px-2 py-2 text-left font-normal">转股起始日</th>
                </tr>
              </thead>
              <tbody>
                {top.map(r => (
                  <Row
                    key={r.code}
                    r={r}
                    onPreview={s => { setBondPreview(null); setPreview(s) }}
                    onBondPreview={r => { setPreview(null); setBondPreview(r) }}
                  />
                ))}
                {top.length === 0 && !q.isFetching && (
                  <tr><td colSpan={10} className="px-3 py-8 text-center text-muted">无符合条件的券</td></tr>
                )}
              </tbody>
            </table>
          </div>

          <div className="mt-2 flex items-start gap-1 text-[10px] text-muted">
            <Info className="mt-0.5 h-3 w-3 shrink-0" />
            <span>{data?.note}</span>
          </div>
        </>
      ) : (
        <BacktestPanel n={n} />
      )}

      <StockPreviewDialog
        symbol={preview?.symbol ?? null}
        name={preview?.name}
        onClose={() => setPreview(null)}
        navList={navList}
        onNavigate={(symbol, name) => setPreview({ symbol, name: name ?? symbol })}
      />

      <BondPreviewDialog
        row={bondPreview}
        navList={data?.rows ?? []}
        onClose={() => setBondPreview(null)}
        onNavigate={setBondPreview}
        onOpenStock={(symbol, name) => {
          setBondPreview(null)
          setPreview({ symbol, name: name ?? symbol })
        }}
      />
    </div>
  )
}

function Row({ r, onPreview, onBondPreview }: {
  r: CbDualLowRow
  onPreview: (s: StockPreview) => void
  onBondPreview: (r: CbDualLowRow) => void
}) {
  const stockCode = r.stock_code
  const stockName = r.stock_name ?? stockCode ?? ''
  return (
    <tr className="border-b border-border/40 hover:bg-elevated/40">
      <td className="px-2 py-1.5 tabular-nums text-muted">{r.rank}</td>
      <td className="px-2 py-1.5">
        <button
          type="button"
          onClick={() => onBondPreview(r)}
          title="查看转债（日K / 分时 / 条款）"
          className="-mx-1 inline-flex items-baseline gap-1.5 rounded px-1 py-0.5 text-left transition-colors hover:bg-elevated"
        >
          <span className="text-foreground underline decoration-dotted underline-offset-2">{r.name ?? '—'}</span>
          <span className="font-mono text-[10px] text-muted">{r.code}</span>
        </button>
      </td>
      <td className="px-2 py-1.5 text-right tabular-nums text-foreground">{fmt(r.price, 3)}</td>
      <td className={`px-2 py-1.5 text-right tabular-nums ${(r.premium_rt ?? 0) < 5 ? 'text-accent' : 'text-foreground'}`}>
        {fmtPct(r.premium_rt)}
      </td>
      <td className="px-2 py-1.5 text-right font-medium tabular-nums text-foreground">{fmt(r.dblow, 2)}</td>
      <td className="px-2 py-1.5">
        <span className={`rounded-full px-1.5 py-0.5 text-[10px] ${ratingCls(r.rating)}`}>{r.rating ?? '—'}</span>
      </td>
      <td className="px-2 py-1.5 text-right tabular-nums text-muted">{fmt(r.curr_iss_amt, 2)}亿</td>
      <td className="px-2 py-1.5 text-right tabular-nums text-muted">{fmtAmount(r.amount_est)}</td>
      <td className="px-2 py-1.5">
        {stockCode ? (
          <button
            type="button"
            onClick={() => {
              const symbol = toStockSymbol(stockCode)
              if (symbol) onPreview({ symbol, name: stockName })
            }}
            title="查看正股（日K / 分时）"
            className="-mx-1 inline-flex items-baseline gap-1 rounded px-1 py-0.5 text-left text-muted transition-colors hover:bg-elevated hover:text-foreground"
          >
            <span className="underline decoration-dotted underline-offset-2">{r.stock_name ?? '—'}</span>
            <span className="font-mono text-[10px]">{stockCode}</span>
          </button>
        ) : (
          <span className="text-muted">—</span>
        )}
      </td>
      <td className="px-2 py-1.5 text-muted">{r.convert_dt ?? '—'}</td>
    </tr>
  )
}
