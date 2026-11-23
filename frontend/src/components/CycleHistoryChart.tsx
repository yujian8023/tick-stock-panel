/**
 * 周期历史分布图 — 每日各阶段股票数的堆叠面积图。
 *
 * 数据: GET /api/cycle/history?days=120 → 每日快照按 stage 计数。
 * 用途: 看六阶段的存量迁移（如退潮扩张、主升收缩、磨底堆积），
 *       阶段判定口径与表格同源（cycle_stage 引擎）。
 */
import { useEffect, useRef } from 'react'
import * as echarts from 'echarts'
import type { EChartsOption } from 'echarts'
import { useChartTheme } from '@/lib/theme'
import type { CycleHistoryPoint, CycleStageMeta } from '@/lib/api'

export function CycleHistoryChart({
  data,
  stages,
  height = 240,
}: {
  data: CycleHistoryPoint[]
  stages: CycleStageMeta[]
  height?: number
}) {
  const elRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<echarts.ECharts | null>(null)
  const ct = useChartTheme()

  // 初始化 + 尺寸自适应（一次）
  useEffect(() => {
    const el = elRef.current
    if (!el) return
    const chart = echarts.init(el, undefined, { renderer: 'canvas' })
    chartRef.current = chart
    const ro = new ResizeObserver(() => chart.resize())
    ro.observe(el)
    return () => {
      ro.disconnect()
      chart.dispose()
      chartRef.current = null
    }
  }, [])

  // 数据 / 主题变化时重建 option
  useEffect(() => {
    const chart = chartRef.current
    if (!chart || data.length === 0) return
    const dates = data.map(d => d.date)
    const series = stages
      // 阶段顺序固定: 1 酝酿 → 6 磨底（堆叠自下而上按牛熊迁移, 视觉上"底部"为酝酿/磨底）
      .slice()
      .sort((a, b) => a.id - b.id)
      .map(s => ({
        name: s.name,
        type: 'line' as const,
        stack: 'stage',
        smooth: false,
        symbol: 'none',
        lineStyle: { width: 1, color: s.color },
        itemStyle: { color: s.color },
        areaStyle: { color: s.color, opacity: 0.55 },
        emphasis: { focus: 'series' as const },
        data: data.map(d => d.stages[String(s.id)] ?? 0),
      }))

    const option: EChartsOption = {
      animation: false,
      grid: { left: 42, right: 12, top: 8, bottom: 22 },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'line', lineStyle: { color: ct.crosshair, width: 1 } },
        backgroundColor: ct.tooltipBg,
        borderColor: ct.tooltipBorder,
        textStyle: { color: ct.tooltipText, fontSize: 11 },
        formatter: (params: unknown) => {
          const list = (Array.isArray(params) ? params : [params]) as {
            axisValue?: string
            seriesName?: string
            value?: number
            marker?: string
            dataIndex?: number
          }[]
          const total = list.reduce((a, p) => a + (Number(p.value) || 0), 0)
          const pt = data[list[0]?.dataIndex ?? 0]
          // 阶段为 null 的标的不进堆叠(历史不足 120 日), 单列「数据不足」保证与页面 total 对齐
          const missing = pt ? Math.max(0, pt.total - total) : 0
          const rows = list
            .filter(p => (Number(p.value) || 0) > 0)
            .map(
              p =>
                `<div style="display:flex;justify-content:space-between;gap:16px;line-height:1.5">` +
                `<span>${p.marker ?? ''}${p.seriesName}</span><b>${p.value}</b></div>`,
            )
            .join('')
          const missingRow =
            missing > 0
              ? `<div style="display:flex;justify-content:space-between;gap:16px;line-height:1.5;opacity:.65">` +
                `<span>数据不足</span><b>${missing}</b></div>`
              : ''
          return (
            `<div style="font-size:11px;margin-bottom:3px;color:${ct.textStrong}">${list[0]?.axisValue ?? ''}</div>` +
            rows +
            missingRow +
            `<div style="margin-top:3px;padding-top:3px;border-top:1px solid ${ct.tooltipBorder};display:flex;justify-content:space-between;gap:16px">` +
            `<span>覆盖标的</span><b>${pt?.total ?? total}</b></div>`
          )
        },
      },
      xAxis: {
        type: 'category',
        data: dates,
        boundaryGap: false,
        axisLine: { lineStyle: { color: ct.border } },
        axisTick: { show: false },
        axisLabel: {
          color: ct.text,
          fontSize: 10,
          // 日期短显: 06-01
          formatter: (v: string) => v.slice(5),
        },
      },
      yAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: ct.grid } },
        axisLabel: { color: ct.text, fontSize: 10 },
        axisLine: { show: false },
        axisTick: { show: false },
      },
      dataZoom: [{ type: 'inside', minValueSpan: 12 }],
      series,
    }
    chart.setOption(option, true)
  }, [data, stages, ct])

  return (
    <div>
      {/* 图例（阶段色 + 名称, 顺序与堆叠一致） */}
      <div className="mb-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-secondary">
        {stages
          .slice()
          .sort((a, b) => a.id - b.id)
          .map(s => (
            <span key={s.id} className="flex items-center gap-1">
              <span className="h-2 w-2 rounded-sm" style={{ background: s.color }} />
              {s.name}
            </span>
          ))}
        <span className="ml-auto text-[9px] text-muted">堆叠高度 = 全市场股票数 · 滚轮可缩放</span>
      </div>
      <div ref={elRef} style={{ height }} />
    </div>
  )
}
