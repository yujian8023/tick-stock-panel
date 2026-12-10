import { useEffect, useMemo, useRef } from 'react'
import * as echarts from 'echarts'
import type { MinuteKlineRow } from '@/lib/api'
import { useChartTheme } from '@/lib/theme'

interface Props {
  rows: MinuteKlineRow[]
  /** 前收盘：决定涨跌幅轴与红绿判定；缺省时用第一根开盘价 */
  prevClose: number | null
  height?: number
}

function fmtVol(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  if (v >= 1e8) return `${(v / 1e8).toFixed(2)}亿`
  if (v >= 1e4) return `${(v / 1e4).toFixed(1)}万`
  return v.toFixed(0)
}

function fmtAmt(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  if (v >= 1e8) return `${(v / 1e8).toFixed(2)}亿`
  if (v >= 1e4) return `${(v / 1e4).toFixed(0)}万`
  return v.toFixed(0)
}

/** 转债分时：价格为「元/张」，amount 为元、volume 为张，均价按累计额/累计张数算。
 *  项目通用 EChartsIntraday 按股票口径把 volume 当手（×100）折算，转债会被算成 1/100，
 *  所以这里单独实现，避免污染股票分时。 */
export function BondIntradayChart({ rows, prevClose, height = 440 }: Props) {
  const ct = useChartTheme()
  const elRef = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<echarts.ECharts | null>(null)
  const roRef = useRef<ResizeObserver | null>(null)

  const summary = useMemo(() => {
    if (!rows.length) return null
    let high = -Infinity
    let low = Infinity
    let vol = 0
    let amt = 0
    for (const r of rows) {
      high = Math.max(high, r.high)
      low = Math.min(low, r.low)
      vol += r.volume
      amt += r.amount ?? 0
    }
    const first = rows[0]
    const last = rows[rows.length - 1]
    const pc = prevClose ?? first.open ?? first.close
    return {
      date: last.datetime.slice(0, 10),
      open: first.open ?? first.close,
      high,
      low,
      close: last.close,
      avg: vol > 0 ? amt / vol : null,
      pct: pc ? (last.close - pc) / pc * 100 : null,
      vol,
      amt: amt > 0 ? amt : null,
    }
  }, [rows, prevClose])

  const option = useMemo(() => {
    if (!rows.length) return null as echarts.EChartsOption | null
    const pc = prevClose ?? rows[0].open ?? rows[0].close
    const times = rows.map(r => r.datetime.slice(11, 16))
    const closes = rows.map(r => r.close)
    const vols = rows.map(r => r.volume)
    const barColors = rows.map(r => (r.close >= pc ? 'rgba(240,68,56,0.65)' : 'rgba(18,183,106,0.65)'))

    // 均价：累计额 / 累计张数；缺 amount 时退回累计 close×volume
    const avgs: number[] = []
    let cumAmt = 0
    let cumVol = 0
    for (const r of rows) {
      cumVol += r.volume
      cumAmt += r.amount ?? r.close * r.volume
      avgs.push(cumVol > 0 ? cumAmt / cumVol : r.close)
    }

    let maxDiff = 0
    for (const v of [...closes, ...rows.map(r => r.high), ...rows.map(r => r.low), ...avgs]) {
      if (!Number.isFinite(v) || v <= 0) continue
      maxDiff = Math.max(maxDiff, Math.abs(v - pc))
    }
    maxDiff = Math.max(maxDiff * 1.15, pc * 0.002)
    const yMin = pc - maxDiff
    const yMax = pc + maxDiff

    return {
      animation: false,
      backgroundColor: 'transparent',
      grid: [
        { left: 58, right: 58, top: 16, height: '58%' },
        { left: 58, right: 58, top: '76%', height: '16%' },
      ],
      axisPointer: { link: [{ xAxisIndex: 'all' }], label: { backgroundColor: ct.crosshairLabelBg } },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross', label: { backgroundColor: ct.crosshairLabelBg } },
        backgroundColor: ct.tooltipBg,
        borderColor: ct.tooltipBorder,
        textStyle: { color: ct.tooltipText, fontSize: 11 },
        formatter: (params: any) => {
          const arr = Array.isArray(params) ? params : [params]
          const i = arr[0]?.dataIndex ?? -1
          if (i < 0 || i >= rows.length) return ''
          const r = rows[i]
          const pct = pc ? (r.close - pc) / pc * 100 : null
          return [
            `${times[i]}`,
            `价格 ${r.close.toFixed(3)}${pct == null ? '' : `（${pct >= 0 ? '+' : ''}${pct.toFixed(2)}%）`}`,
            `均价 ${avgs[i].toFixed(3)}`,
            `量 ${fmtVol(r.volume)}张`,
            r.amount ? `额 ${fmtAmt(r.amount)}` : '',
          ].filter(Boolean).join('<br/>')
        },
      },
      xAxis: [
        {
          type: 'category', gridIndex: 0, data: times, boundaryGap: false,
          axisLine: { lineStyle: { color: ct.grid } },
          axisTick: { show: false },
          axisLabel: { color: ct.text, fontSize: 10, hideOverlap: true },
          splitLine: { show: false },
        },
        {
          type: 'category', gridIndex: 1, data: times, boundaryGap: false,
          axisLine: { show: false }, axisLabel: { show: false }, axisTick: { show: false },
        },
      ],
      yAxis: [
        {
          type: 'value', gridIndex: 0, scale: true, min: yMin, max: yMax, splitNumber: 4,
          axisLine: { show: false }, axisTick: { show: false },
          axisLabel: { color: ct.text, fontSize: 10, formatter: (v: number) => v.toFixed(2) },
          splitLine: { lineStyle: { color: ct.grid } },
        },
        {
          type: 'value', gridIndex: 0, position: 'right', min: yMin, max: yMax, splitNumber: 4,
          axisLine: { show: false }, axisTick: { show: false },
          axisLabel: {
            color: ct.text, fontSize: 10,
            formatter: (v: number) => (pc ? `${((v / pc - 1) * 100).toFixed(2)}%` : ''),
          },
          splitLine: { show: false },
        },
        {
          type: 'value', gridIndex: 1,
          axisLine: { show: false }, axisTick: { show: false },
          axisLabel: { show: false }, splitLine: { show: false },
        },
      ],
      series: [
        {
          name: '价格', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: closes,
          showSymbol: false, smooth: false,
          lineStyle: { width: 1.3, color: '#3B82F6' },
          areaStyle: { color: 'rgba(59,130,246,0.18)' },
        },
        {
          name: '均价', type: 'line', xAxisIndex: 0, yAxisIndex: 0, data: avgs,
          showSymbol: false, smooth: false,
          lineStyle: { width: 1, color: '#F59E0B' },
        },
        {
          name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 2, data: vols,
          itemStyle: { color: (p: any) => barColors[p.dataIndex] ?? 'rgba(120,120,120,0.5)' },
          barMaxWidth: 6,
        },
      ],
    }
  }, [rows, prevClose, ct])

  useEffect(() => {
    const el = elRef.current
    if (!el) return
    const chart = echarts.init(el, undefined, { renderer: 'canvas' })
    chartRef.current = chart
    roRef.current = new ResizeObserver(() => chart.resize())
    roRef.current.observe(el)
    return () => {
      roRef.current?.disconnect()
      roRef.current = null
      chart.dispose()
      chartRef.current = null
    }
  }, [])

  useEffect(() => {
    if (!option) { chartRef.current?.clear(); return }
    chartRef.current?.setOption(option, true)
  }, [option])

  return (
    <div className="flex flex-col gap-1">
      {summary && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded border border-border/50 bg-base/40 px-3 py-1.5 text-[11px]">
          <span className="font-mono text-muted">{summary.date}</span>
          <span className="text-muted">开 <b className="font-mono font-normal text-foreground">{summary.open.toFixed(3)}</b></span>
          <span className="text-muted">高 <b className="font-mono font-normal text-foreground">{summary.high.toFixed(3)}</b></span>
          <span className="text-muted">低 <b className="font-mono font-normal text-foreground">{summary.low.toFixed(3)}</b></span>
          <span className="text-muted">收 <b className={`font-mono font-normal ${(summary.pct ?? 0) >= 0 ? 'text-danger' : 'text-bear'}`}>{summary.close.toFixed(3)}</b></span>
          <span className={`font-mono ${(summary.pct ?? 0) >= 0 ? 'text-danger' : 'text-bear'}`}>
            {summary.pct == null ? '—' : `${summary.pct >= 0 ? '+' : ''}${summary.pct.toFixed(2)}%`}
          </span>
          {summary.avg != null && <span className="text-muted">均价 <b className="font-mono font-normal text-foreground">{summary.avg.toFixed(3)}</b></span>}
          <span className="ml-auto text-muted">量 {fmtVol(summary.vol)}张 · 额 {fmtAmt(summary.amt)}</span>
        </div>
      )}
      <div ref={elRef} style={{ height }} className="w-full" />
    </div>
  )
}
