import { useMemo } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ExternalLink, Loader2, RefreshCw } from 'lucide-react'
import { api, type KlineRow } from '@/lib/api'
import { QK } from '@/lib/queryKeys'

const SYMBOL = '000001.SH'
const DAYS = 500
const WINDOW = 250
const LINE_COLOR = '#f59e0b'

function fmt(v: number | null | undefined, digits = 2) {
  if (v == null || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}

function fmtPct(v: number | null | undefined) {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`
}

function Stat({
  label,
  value,
  sub,
  subTone = 'muted',
}: {
  label: string
  value: string
  sub: string
  subTone?: 'up' | 'down' | 'muted'
}) {
  const tone =
    subTone === 'up' ? 'text-rose-500' : subTone === 'down' ? 'text-sky-600' : 'text-muted'
  return (
    <div className="min-w-0">
      <div className="text-[10px] text-muted">{label}</div>
      <div className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">{value}</div>
      <div className={`mt-0.5 text-[10px] tabular-nums ${tone}`}>{sub}</div>
    </div>
  )
}

/** 近一年收盘走势，纯 SVG，避免在指标卡墙里再挂一个 ECharts 实例 */
function IndexLine({ rows }: { rows: KlineRow[] }) {
  const closes = rows
    .map(r => Number(r.close))
    .filter(v => Number.isFinite(v))
    .slice(-WINDOW)

  if (closes.length < 2) return null

  const w = 1000
  const h = 150
  const min = Math.min(...closes)
  const max = Math.max(...closes)
  const span = max - min || 1
  const points = closes.map((v, i) => {
    const x = (i / (closes.length - 1)) * w
    const y = h - ((v - min) / span) * h
    return `${x.toFixed(2)},${y.toFixed(2)}`
  })
  const line = `M${points.join(' L')}`
  const area = `${line} L${w},${h} L0,${h} Z`

  return (
    <svg
      viewBox={`0 0 ${w} ${h}`}
      preserveAspectRatio="none"
      className="h-[120px] w-full sm:h-[150px]"
      role="img"
      aria-label="上证指数近250个交易日收盘走势"
    >
      <defs>
        <linearGradient id="topbot-sh-index-fill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={LINE_COLOR} stopOpacity="0.22" />
          <stop offset="100%" stopColor={LINE_COLOR} stopOpacity="0" />
        </linearGradient>
      </defs>
      {[0.25, 0.5, 0.75].map(p => (
        <line
          key={p}
          x1="0"
          x2={w}
          y1={h * p}
          y2={h * p}
          stroke="currentColor"
          strokeDasharray="2 5"
          className="text-border"
          vectorEffect="non-scaling-stroke"
        />
      ))}
      <path d={area} fill="url(#topbot-sh-index-fill)" />
      <path
        d={line}
        fill="none"
        stroke={LINE_COLOR}
        strokeWidth="1.6"
        strokeLinejoin="round"
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  )
}

/** 顶底命中条右侧展开区：上证指数当前位置与近一年走势 */
export function TopBotIndexPanel() {
  const { data, isLoading, isError, refetch } = useQuery({
    queryKey: QK.indexDailyLast(SYMBOL, DAYS),
    queryFn: () => api.indexDaily(SYMBOL, DAYS),
    staleTime: 5 * 60 * 1000,
    retry: 1,
  })

  const rows = useMemo(() => {
    const raw = data?.rows ?? []
    return [...raw]
      .filter(r => r?.date != null && Number.isFinite(Number(r.close)))
      .sort((a, b) => String(a.date).localeCompare(String(b.date)))
      .slice(-WINDOW)
  }, [data])

  const stats = useMemo(() => {
    if (rows.length < 2) return null
    const last = rows[rows.length - 1]
    const prev = rows[rows.length - 2]
    const close = Number(last.close)
    const prevClose = Number(prev.close)
    const changePct =
      last.change_pct != null && Number.isFinite(Number(last.change_pct))
        ? Number(last.change_pct)
        : prevClose > 0
          ? (close / prevClose - 1) * 100
          : null

    const win = rows.slice(-WINDOW)
    const closes = win.map(r => Number(r.close)).filter(v => Number.isFinite(v))
    const high250 = closes.length ? Math.max(...closes) : null
    const low250 = closes.length ? Math.min(...closes) : null
    const ma250 = closes.length
      ? closes.reduce((sum, v) => sum + v, 0) / closes.length
      : null

    return {
      close,
      changePct,
      high250,
      low250,
      ma250,
      fromHigh: high250 ? (close / high250 - 1) * 100 : null,
      fromLow: low250 ? (close / low250 - 1) * 100 : null,
      maDev: ma250 ? (close / ma250 - 1) * 100 : null,
      asOf: String(last.date).slice(0, 10),
      firstDate: String(rows[0].date).slice(0, 10),
      lastDate: String(last.date).slice(0, 10),
      count: rows.length,
    }
  }, [rows])

  if (isLoading) {
    return (
      <div className="flex items-center gap-2 py-4 text-xs text-muted">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        加载上证指数…
      </div>
    )
  }

  if (isError || !stats) {
    return (
      <div className="flex flex-wrap items-center gap-2 py-4 text-xs text-muted">
        <span>上证指数暂不可用。</span>
        <button
          type="button"
          onClick={() => void refetch()}
          className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-1 text-[10px] text-secondary hover:bg-base"
        >
          <RefreshCw className="h-3 w-3" />
          重试
        </button>
      </div>
    )
  }

  const changeTone = stats.changePct == null ? 'muted' : stats.changePct >= 0 ? 'up' : 'down'

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-[11px] font-medium text-secondary">
            <span className="h-1.5 w-1.5 rounded-full bg-amber-500" />
            上证指数
            <span className="font-normal text-muted">000001.SH</span>
          </div>
          <div className="mt-1 flex flex-wrap items-baseline gap-x-2 gap-y-1">
            <span className="text-xl font-semibold tabular-nums leading-none text-foreground">
              {fmt(stats.close)}
            </span>
            <span
              className={`text-xs font-medium tabular-nums ${
                changeTone === 'up'
                  ? 'text-rose-500'
                  : changeTone === 'down'
                    ? 'text-sky-600'
                    : 'text-muted'
              }`}
            >
              {fmtPct(stats.changePct)}
            </span>
            <span className="text-[10px] tabular-nums text-muted">截至 {stats.asOf}</span>
          </div>
        </div>

        <Link
          to={`/indices?symbol=${SYMBOL}`}
          className="inline-flex items-center gap-1 rounded-full border border-border px-2.5 py-1 text-[10px] text-secondary transition-colors hover:bg-base hover:text-foreground"
        >
          打开指数页
          <ExternalLink className="h-3 w-3" />
        </Link>
      </div>

      <div className="grid grid-cols-2 gap-x-5 gap-y-3 sm:grid-cols-4">
        <Stat label="250日高" value={fmt(stats.high250)} sub={`距高 ${fmtPct(stats.fromHigh)}`} subTone="down" />
        <Stat label="250日低" value={fmt(stats.low250)} sub={`距低 ${fmtPct(stats.fromLow)}`} />
        <Stat label="年线 MA250" value={fmt(stats.ma250)} sub={`偏离 ${fmtPct(stats.maDev)}`} subTone={stats.maDev != null && stats.maDev < 0 ? 'down' : 'up'} />
        <div className="min-w-0">
          <div className="text-[10px] text-muted">区间</div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">
            {stats.firstDate.slice(2)} ~ {stats.lastDate.slice(2)}
          </div>
          <div className="mt-0.5 text-[10px] tabular-nums text-muted">近 {stats.count} 个交易日</div>
        </div>
      </div>

      <IndexLine rows={rows} />
      <div className="flex items-center justify-between text-[10px] tabular-nums text-muted">
        <span>{stats.firstDate}</span>
        <span>收盘走势</span>
        <span>{stats.lastDate}</span>
      </div>
    </div>
  )
}
