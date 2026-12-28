import { useEffect, useMemo, useRef } from 'react'
import * as echarts from 'echarts'
import type { ECharts } from 'echarts'
import type { KlineRow } from '@/lib/api'
import { useChartTheme } from '@/lib/theme'
import type { HitMarker } from './topbotHits'

const TOP_COLOR = '#e11d48'
const BOT_COLOR = '#0284c7'
const CANDLE_UP = '#C74040'
const CANDLE_DOWN = '#2D9B65'
/** 默认只展示最近约一年的交易日，时间轴仍覆盖传入的全部近5年数据。 */
const DEFAULT_VISIBLE_BARS = 250

function pctText(v: number | null | undefined) {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v >= 0 ? '+' : ''}${v.toFixed(2)}%`
}

/** 上证指数日 K + 顶底击中峰值标记。 */
export function TopBotIndexChart({
  rows,
  markers,
  metricNames,
}: {
  rows: KlineRow[]
  markers: HitMarker[]
  metricNames: Record<string, string>
}) {
  const ref = useRef<HTMLDivElement | null>(null)
  const chartRef = useRef<ECharts | null>(null)
  const ct = useChartTheme()

  const option = useMemo(() => {
    const dates = rows.map(r => r.date)
    const visibleBars = Math.min(DEFAULT_VISIBLE_BARS, dates.length)
    const defaultStart = dates.length > visibleBars
      ? Math.round(((dates.length - visibleBars) / dates.length) * 1000000) / 10000
      : 0
    const candles = rows.map(r => [
      Number(r.open), Number(r.close), Number(r.low), Number(r.high),
    ])
    const volumes = rows.map(r => ({
      value: Number(r.volume ?? 0),
      itemStyle: { color: Number(r.close) >= Number(r.open) ? 'rgba(199,64,64,0.55)' : 'rgba(45,155,101,0.55)' },
    }))
    const rowByDate = new Map(rows.map(r => [r.date, r]))

    const markPointData = markers.flatMap(m => {
      const row = rowByDate.get(m.date)
      if (!row) return []
      const isTop = m.side === 'top'
      return [{
        coord: [m.date, isTop ? Number(row.high) : Number(row.low)],
        value: m.count,
        symbol: 'triangle',
        symbolSize: 8,
        symbolRotate: isTop ? 0 : 180,
        itemStyle: { color: isTop ? TOP_COLOR : BOT_COLOR },
        label: {
          show: true,
          position: isTop ? 'top' : 'bottom',
          distance: 3,
          formatter: `${isTop ? '顶' : '底'}${m.count}`,
          color: isTop ? TOP_COLOR : BOT_COLOR,
          fontSize: 9,
          fontWeight: 600,
        },
      }]
    })

    return {
      animation: false,
      backgroundColor: 'transparent',
      grid: [
        { left: 46, right: 12, top: 12, height: 170 },
        { left: 46, right: 12, top: 198, height: 36 },
      ],
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      dataZoom: [
        {
          type: 'inside',
          xAxisIndex: [0, 1],
          start: defaultStart,
          end: 100,
          minValueSpan: 20,
          zoomOnMouseWheel: true,
          moveOnMouseMove: true,
          moveOnMouseWheel: false,
        },
        {
          type: 'slider',
          xAxisIndex: [0, 1],
          bottom: 6,
          height: 20,
          start: defaultStart,
          end: 100,
          minValueSpan: 20,
          brushSelect: false,
          showDetail: false,
          handleSize: '150%',
          moveHandleSize: 10,
          borderColor: ct.border,
          backgroundColor: 'transparent',
          fillerColor: 'rgba(148,163,184,0.16)',
          handleStyle: { color: ct.text, borderColor: ct.border },
          moveHandleStyle: { color: ct.text },
          textStyle: { color: ct.text, fontSize: 9 },
          dataBackground: {
            lineStyle: { color: ct.border },
            areaStyle: { color: 'rgba(148,163,184,0.10)' },
          },
          selectedDataBackground: {
            lineStyle: { color: '#f59e0b' },
            areaStyle: { color: 'rgba(245,158,11,0.18)' },
          },
        },
      ],
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        backgroundColor: ct.tooltipBg,
        borderColor: ct.tooltipBorder,
        textStyle: { color: ct.tooltipText, fontSize: 11 },
        extraCssText: 'max-width:360px;white-space:normal;',
        formatter: (params: any) => {
          const list = Array.isArray(params) ? params : [params]
          const p = list.find((x: any) => x.seriesType === 'candlestick')
          if (!p) return ''
          const row = rowByDate.get(String(p.axisValue))
          if (!row) return ''
          const lines = [
            `<div style="font-weight:600;margin-bottom:3px">${row.date}${row.is_realtime ? ' · 实时' : ''}</div>`,
            `开 ${Number(row.open).toFixed(2)}　高 ${Number(row.high).toFixed(2)}`,
            `低 ${Number(row.low).toFixed(2)}　收 ${Number(row.close).toFixed(2)}`,
            `涨跌 ${pctText(row.change_pct)}`,
          ]
          const hits = markers.filter(m => m.date === row.date)
          if (hits.length) {
            lines.push(
              `<div style="margin-top:3px;color:${TOP_COLOR}">击中：` +
              hits.map(m => `${m.side === 'top' ? '顶' : '底'}${m.count}（${m.keys.map(k => metricNames[k] ?? k).join('、')}）`).join('；') +
              '</div>',
            )
          }
          return lines.join('<br/>')
        },
      },
      xAxis: [
        {
          type: 'category',
          data: dates,
          boundaryGap: true,
          axisLine: { lineStyle: { color: ct.border } },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: false },
        },
        {
          type: 'category',
          gridIndex: 1,
          data: dates,
          boundaryGap: true,
          axisLine: { lineStyle: { color: ct.border } },
          axisTick: { show: false },
          axisLabel: {
            color: ct.text,
            fontSize: 9,
            formatter: (v: string) => v.slice(5),
            hideOverlap: true,
          },
          splitLine: { show: false },
        },
      ],
      yAxis: [
        {
          scale: true,
          splitNumber: 3,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { color: ct.text, fontSize: 9, formatter: (v: number) => Number(v).toFixed(0) },
          splitLine: { lineStyle: { color: ct.grid } },
        },
        {
          gridIndex: 1,
          scale: true,
          axisLine: { show: false },
          axisTick: { show: false },
          axisLabel: { show: false },
          splitLine: { show: false },
        },
      ],
      series: [
        {
          name: '日K',
          type: 'candlestick',
          data: candles,
          itemStyle: {
            color: CANDLE_UP,
            color0: CANDLE_DOWN,
            borderColor: CANDLE_UP,
            borderColor0: CANDLE_DOWN,
          },
          markPoint: markPointData.length ? { data: markPointData, animation: false } : undefined,
        },
        {
          name: '成交量',
          type: 'bar',
          xAxisIndex: 1,
          yAxisIndex: 1,
          data: volumes,
          barWidth: '55%',
        },
      ],
    }
  }, [rows, markers, metricNames, ct])

  const optionRef = useRef(option)
  optionRef.current = option

  useEffect(() => {
    const el = ref.current
    if (!el) return
    const chart: ECharts = echarts.init(el)
    chartRef.current = chart
    chart.setOption(optionRef.current, true)
    const ro = new ResizeObserver(() => chart.resize())
    ro.observe(el)
    return () => {
      ro.disconnect()
      chartRef.current = null
      chart.dispose()
    }
  }, [])

  // 实时行情每秒更新时只更新数据，保留用户拖动后的时间轴视窗。
  useEffect(() => {
    const chart = chartRef.current
    if (!chart) return
    const prev = chart.getOption() as { dataZoom?: Array<{ start?: number; end?: number }> }
    const zoom = Array.isArray(prev.dataZoom)
      ? prev.dataZoom
          .filter(z => typeof z.start === 'number' && typeof z.end === 'number')
          .map(z => ({ start: z.start, end: z.end }))
      : []
    chart.setOption(option, { notMerge: true, lazyUpdate: true })
    if (zoom.length) chart.setOption({ dataZoom: zoom }, { lazyUpdate: true })
  }, [option])

  return (
    <div
      ref={ref}
      className="h-[292px] w-full"
      role="img"
      aria-label={`上证指数近5年日K线与顶底击中标记，默认显示最近1年，可拖动底部时间轴缩放${rows.length && rows[rows.length - 1]?.is_realtime ? '，当日为实时数据' : ''}`}
    />
  )
}
