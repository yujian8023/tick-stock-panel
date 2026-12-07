/**
 * 上证指数 · 四度空间（Market Profile / TPO）轮廓。
 *
 * 后端按 30 分钟 K 线把每个价格桶记 1 个 TPO，取最近 N 个完整交易日合成；
 * 本组件只负责画横向轮廓、POC/价值区与当前价位置，不做任何行情推断。
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import * as echarts from 'echarts'
import { Loader2, RefreshCw } from 'lucide-react'
import { api, type IndexMarketProfileBin } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { useChartTheme, useTheme } from '@/lib/theme'

const RANGES = [
  { days: 1, label: '当日' },
  { days: 5, label: '5日' },
  { days: 10, label: '10日' },
  { days: 20, label: '20日' },
]

const fmt = (v: number | null | undefined, digits = 2) =>
  v == null || Number.isNaN(Number(v)) ? '—' : Number(v).toLocaleString('zh-CN', {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })

function nearestLabel(bins: IndexMarketProfileBin[], price: number) {
  if (!bins.length) return ''
  let best = bins[0]
  for (const b of bins) {
    if (Math.abs(b.mid - price) < Math.abs(best.mid - price)) best = b
  }
  return best.mid.toFixed(0)
}

export function IndexMarketProfilePanel({ livePrice }: { livePrice?: number | null }) {
  const [days, setDays] = useState(20)
  const theme = useChartTheme()
  const themeName = useTheme()
  const ref = useRef<HTMLDivElement>(null)
  const instRef = useRef<echarts.EChartsType | null>(null)

  const q = useQuery({
    queryKey: QK.indexMarketProfile('000001.SH', days),
    queryFn: () => api.indexMarketProfile('000001.SH', days),
    staleTime: 5 * 60_000,
  })
  const data = q.data

  const current = livePrice ?? data?.last_close ?? null
  const position = useMemo(() => {
    if (current == null || data?.vah == null || data?.val == null) return null
    if (current > data.vah) return 'above'
    if (current < data.val) return 'below'
    return 'inside'
  }, [current, data?.vah, data?.val])

  const option = useMemo<echarts.EChartsOption | null>(() => {
    const bins = data?.bins ?? []
    if (!bins.length) return null
    const labels = bins.map((b) => b.mid.toFixed(0))
    const outside =
      themeName === 'dark' ? 'rgba(148,163,184,0.26)' : 'rgba(100,116,139,0.22)'
    const markLines: any[] = []
    if (data?.vah != null) {
      markLines.push({
        yAxis: nearestLabel(bins, data.vah),
        lineStyle: { color: '#3b82f6', type: 'dashed', width: 1, opacity: 0.7 },
        label: { formatter: 'VAH', fontSize: 9, color: '#3b82f6', position: 'insideEndTop' },
      })
    }
    if (data?.val != null) {
      markLines.push({
        yAxis: nearestLabel(bins, data.val),
        lineStyle: { color: '#3b82f6', type: 'dashed', width: 1, opacity: 0.7 },
        label: { formatter: 'VAL', fontSize: 9, color: '#3b82f6', position: 'insideEndBottom' },
      })
    }
    if (current != null) {
      markLines.push({
        yAxis: nearestLabel(bins, current),
        lineStyle: { color: '#f59e0b', type: 'solid', width: 1.2 },
        label: { formatter: '现价', fontSize: 9, color: '#f59e0b', position: 'insideEndTop' },
      })
    }
    return {
      animation: false,
      grid: { left: 58, right: 16, top: 10, bottom: 22 },
      tooltip: {
        trigger: 'item',
        backgroundColor: theme.tooltipBg,
        borderColor: theme.tooltipBorder,
        textStyle: { color: theme.tooltipText, fontSize: 11 },
        formatter: (p: any) => {
          const b = bins[p.dataIndex]
          if (!b) return ''
          const pct = data?.total_tpo ? ((b.tpo / data.total_tpo) * 100).toFixed(1) : '0'
          return `${fmt(b.price_low, 0)} – ${fmt(b.price_high, 0)}<br/>TPO ${b.tpo}（${pct}%）${b.is_poc ? '<br/>POC 价值中枢' : b.in_va ? '<br/>价值区内' : ''}`
        },
      },
      xAxis: {
        type: 'value',
        axisLabel: { color: theme.text, fontSize: 10 },
        splitLine: { lineStyle: { color: theme.grid } },
      },
      yAxis: {
        type: 'category',
        data: labels,
        axisLabel: { color: theme.text, fontSize: 9, interval: Math.max(0, Math.floor(labels.length / 12) - 1) },
        axisLine: { lineStyle: { color: theme.border } },
        axisTick: { show: false },
      },
      series: [
        {
          type: 'bar',
          barWidth: '82%',
          data: bins.map((b) => ({
            value: b.tpo,
            itemStyle: {
              color: b.is_poc ? '#e11d48' : b.in_va ? '#3b82f6' : outside,
              borderRadius: [0, 2, 2, 0],
            },
          })),
          markLine: {
            silent: true,
            symbol: 'none',
            data: markLines,
          },
        },
      ],
    }
  }, [data, current, theme, themeName])

  useEffect(() => {
    if (!ref.current) return
    if (!instRef.current) {
      instRef.current = echarts.init(ref.current, undefined, { renderer: 'canvas' })
    }
    if (option) {
      instRef.current.setOption(option, { notMerge: true })
      instRef.current.resize()
    }
  }, [option])

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const ro = new ResizeObserver(() => instRef.current?.resize())
    ro.observe(el)
    return () => {
      ro.disconnect()
      instRef.current?.dispose()
      instRef.current = null
    }
  }, [])

  const posBadge =
    position === 'above'
      ? { text: '价值区上方', cls: 'border-rose-500/30 bg-rose-500/10 text-rose-500' }
      : position === 'below'
        ? { text: '价值区下方', cls: 'border-sky-500/30 bg-sky-500/10 text-sky-500' }
        : position === 'inside'
          ? { text: '价值区内', cls: 'border-border bg-base/60 text-secondary' }
          : null

  return (
    <section id="index-market-profile" className="mt-3 scroll-mt-3 rounded-card border border-border bg-surface p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-semibold text-foreground">上证指数 · 四度空间</h3>
            <span className="rounded-btn border border-border px-1.5 py-0.5 text-[10px] text-muted">
              TPO
            </span>
            {q.isFetching && <Loader2 className="h-3 w-3 animate-spin text-muted" />}
          </div>
          <p className="mt-0.5 text-[10px] text-muted">
            30 分钟价格区间累计 · 价值区覆盖 70% TPO · POC 为最密集价位
          </p>
        </div>
        <div className="flex items-center gap-1">
          {RANGES.map((r) => (
            <button
              key={r.days}
              type="button"
              onClick={() => setDays(r.days)}
              className={`rounded-btn border px-2 py-1 text-[10px] transition-colors ${
                days === r.days
                  ? 'border-accent/50 bg-accent/15 text-accent'
                  : 'border-border bg-base text-muted hover:text-foreground'
              }`}
            >
              {r.label}
            </button>
          ))}
          <button
            type="button"
            onClick={() => q.refetch()}
            disabled={q.isFetching}
            className="ml-1 rounded-btn border border-border p-1 text-muted hover:text-foreground disabled:opacity-50"
            aria-label="刷新四度空间"
          >
            <RefreshCw className="h-3 w-3" />
          </button>
        </div>
      </div>

      <div className="mt-2 flex flex-wrap gap-3">
        {/* 图表容器必须常驻：切换周期时 loading 分支若把它卸载，ECharts 会继续画在旧节点上 */}
        <div className="relative min-w-[20rem] flex-1">
          <div ref={ref} className="h-[280px] w-full" />
          {q.isLoading && (
            <div className="absolute inset-0 flex items-center justify-center gap-2 rounded-btn bg-surface/80 text-xs text-muted backdrop-blur-[1px]">
              <Loader2 className="h-4 w-4 animate-spin" />
              计算 TPO 轮廓…
            </div>
          )}
          {q.isError && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 rounded-btn bg-surface/80 text-xs text-muted backdrop-blur-[1px]">
              <span>四度空间加载失败</span>
              <button type="button" onClick={() => q.refetch()} className="text-accent hover:underline">
                重试
              </button>
            </div>
          )}
          {!q.isLoading && !q.isError && data && data.bins.length === 0 && (
            <div className="absolute inset-0 flex items-center justify-center rounded-btn bg-surface/80 text-xs text-muted backdrop-blur-[1px]">
              {data.bins_note ?? '暂无完整交易日样本'}
            </div>
          )}
        </div>

        {data && data.bins.length > 0 && (
          <div className="grid w-full shrink-0 grid-cols-2 gap-2 sm:w-[16rem]">
            <div className="col-span-2 rounded-btn border border-border bg-base/50 px-2.5 py-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[10px] text-muted">现价</span>
                {posBadge && (
                  <span className={`rounded-btn border px-1.5 py-0.5 text-[9px] ${posBadge.cls}`}>
                    {posBadge.text}
                  </span>
                )}
              </div>
              <div className="mt-0.5 text-lg font-semibold tabular-nums text-foreground">
                {fmt(current)}
              </div>
              <div className="text-[10px] text-muted">
                样本收盘 {fmt(data.last_close)} · 截至 {data.as_of ?? '—'}
              </div>
            </div>
            <div className="rounded-btn border border-border bg-base/50 px-2.5 py-2">
              <div className="text-[10px] text-muted">POC 价值中枢</div>
              <div className="mt-0.5 text-sm font-semibold tabular-nums text-rose-500">
                {fmt(data.poc)}
              </div>
            </div>
            <div className="rounded-btn border border-border bg-base/50 px-2.5 py-2">
              <div className="text-[10px] text-muted">价值区宽度</div>
              <div className="mt-0.5 text-sm font-semibold tabular-nums text-foreground">
                {data.poc && data.vah != null && data.val != null
                  ? `${(((data.vah - data.val) / data.poc) * 100).toFixed(1)}%`
                  : '—'}
              </div>
            </div>
            <div className="rounded-btn border border-border bg-base/50 px-2.5 py-2">
              <div className="text-[10px] text-muted">价值区上沿 VAH</div>
              <div className="mt-0.5 text-sm font-semibold tabular-nums text-sky-500">
                {fmt(data.vah)}
              </div>
            </div>
            <div className="rounded-btn border border-border bg-base/50 px-2.5 py-2">
              <div className="text-[10px] text-muted">价值区下沿 VAL</div>
              <div className="mt-0.5 text-sm font-semibold tabular-nums text-sky-500">
                {fmt(data.val)}
              </div>
            </div>
            <div className="col-span-2 rounded-btn border border-border bg-base/50 px-2.5 py-2">
              <div className="flex items-center justify-between text-[10px] text-muted">
                <span>
                  样本 {data.session_count ?? '—'} 个交易日 · {data.bar_count ?? '—'} 根
                </span>
                <span>
                  {data.start ?? '—'} → {data.as_of ?? '—'}
                </span>
              </div>
              <div className="mt-1 text-[10px] leading-relaxed text-muted">
                {data.source === 'daily_approx'
                  ? data.bins_note ?? '30 分钟源不可用，当前为日线近似轮廓。'
                  : '价格在价值区内偏震荡，离开上/下沿说明市场在寻找新的价值平衡。'}
              </div>
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
