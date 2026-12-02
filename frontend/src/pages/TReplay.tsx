/**
 * P1-2 分时回放剧场 — 分时图逐笔播放 + 成交日志。
 *
 * 数据: GET /api/intraday/t-replay?symbol&trade_date&mode&strategy_id
 * 口径: mode=strategy 复用 P1-1 矩阵 replay_day（底仓 10 万 / T 仓 2 万 / 最多 3 轮 /
 *       先卖后买），数字与弹窗「做T策略回测」同源；mode=a_grade 用 A 档信号 + 真实账户
 *       模拟（允许先买后卖，收盘净卖出强制回补=尾盘平T）。
 * 只读: 不触发实时拉取，仅读本地分钟分区。
 */
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import * as echarts from 'echarts'
import type { EChartsOption } from 'echarts'
import { Loader2, Pause, Play, RotateCcw, Info, UserCog } from 'lucide-react'
import { api, type TReplayTrade } from '@/lib/api'
import { PageHeader } from '@/components/PageHeader'
import { useChartTheme } from '@/lib/theme'
import { cn } from '@/lib/cn'

const SPEEDS = [1, 2, 4, 8] as const
const TICK_MS = 900

function fmt(v: number | null | undefined, digits = 2): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return v.toFixed(digits)
}
function fmtInt(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return Math.round(v).toLocaleString('zh-CN')
}
function bp(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return '—'
  return `${v > 0 ? '+' : ''}${v.toFixed(2)}bp`
}

function tradeTone(t: TReplayTrade): string {
  if (t.action === 'blocked') return 'text-muted border-border'
  if (t.label.includes('止盈')) return 'text-up border-up/40'
  if (t.label.includes('止损') || t.label.includes('尾盘平T')) return 'text-down border-down/40'
  if (t.action === 'buy') return 'text-up border-up/40'
  return 'text-down border-down/40'
}

function TradeRow({ t }: { t: TReplayTrade }) {
  const pnl = t.round_pnl
  return (
    <div className="border-b border-border/60 px-2.5 py-2 text-[11px] last:border-b-0">
      <div className="flex items-center gap-1.5">
        <span className="font-mono text-muted">{t.time}</span>
        <span className={cn('rounded border px-1 py-px text-[10px]', tradeTone(t))}>{t.label}</span>
        {t.qty ? <span className="ml-auto font-mono text-foreground/90">{fmt(t.price, 3)}</span> : null}
      </div>
      {t.qty ? (
        <div className="mt-1 flex flex-wrap gap-x-2 gap-y-0.5 text-[10px] text-muted">
          <span>数量 {fmtInt(t.qty)}</span>
          <span>金额 {fmtInt(t.amount)}</span>
          <span>费用 {fmt(t.fee)}</span>
          {t.position != null ? <span>持仓 {fmtInt(t.position)}</span> : null}
          {t.realized != null ? <span>已实现 {fmtInt(t.realized)}</span> : null}
          {pnl != null ? (
            <span className={pnl >= 0 ? 'text-up' : 'text-down'}>
              本轮 {pnl > 0 ? '+' : ''}{fmtInt(pnl)}
            </span>
          ) : null}
        </div>
      ) : (
        <div className="mt-0.5 text-[10px] text-muted">{t.detail}</div>
      )}
    </div>
  )
}

function ReplayChart({
  bars, trades, signals, cursor,
}: {
  bars: { time: string; price: number; avg: number | null; vol: number }[]
  trades: TReplayTrade[]
  signals: { time: string; side: 'buy' | 'sell'; price: number; reason?: string }[]
  cursor: number
}) {
  const elRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<echarts.ECharts | null>(null)
  const ct = useChartTheme()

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

  useEffect(() => {
    const chart = chartRef.current
    if (!chart || bars.length === 0) return
    const idx = Math.max(0, Math.min(cursor, bars.length - 1))
    const allTimes = bars.map(b => b.time)
    const sliced = bars.map((b, i) => (i <= idx ? b.price : null))
    const slicedAvg = bars.map((b, i) => (i <= idx ? b.avg : null))
    const timeIdx = new Map<string, number>()
    bars.forEach((b, i) => { if (!timeIdx.has(b.time)) timeIdx.set(b.time, i) })

    const tradePoints = trades
      .filter(t => t.qty > 0 && (timeIdx.get(t.time) ?? 1e9) <= idx)
      .map(t => ({
        name: t.label,
        coord: [t.time, t.price],
        value: t.label,
        symbol: 'triangle',
        symbolRotate: t.action === 'buy' ? 0 : 180,
        symbolSize: 9,
        itemStyle: { color: t.action === 'buy' ? ('#ef4444') : ('#22c55e') },
        label: { show: true, position: 'top', fontSize: 9, formatter: t.label },
      }))

    const signalPoints = signals
      .filter(s => (timeIdx.get(s.time) ?? 1e9) <= idx)
      .map(s => ({
        name: s.side === 'buy' ? '买' : '卖',
        coord: [s.time, s.price],
        value: s.side === 'buy' ? '买' : '卖',
        symbol: 'circle',
        symbolSize: 5,
        itemStyle: { color: s.side === 'buy' ? '#ef4444' : '#22c55e', opacity: 0.55 },
        label: { show: false },
      }))

    const option: EChartsOption = {
      animation: false,
      grid: { left: 8, right: 56, top: 16, bottom: 26, containLabel: true },
      xAxis: {
        type: 'category',
        data: allTimes,
        axisLabel: { fontSize: 10, color: ct.text, interval: Math.max(0, Math.floor(allTimes.length / 8)) },
        axisLine: { lineStyle: { color: ct.border } },
        axisTick: { show: false },
      },
      yAxis: {
        scale: true,
        position: 'right',
        axisLabel: { fontSize: 10, color: ct.text },
        splitLine: { lineStyle: { color: ct.grid } },
      },
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        confine: true,
        backgroundColor: ct.tooltipBg,
        borderColor: ct.tooltipBorder,
        textStyle: { color: ct.tooltipText, fontSize: 11 },
      },
      series: [
        {
          name: '全日底稿',
          type: 'line',
          data: bars.map(b => b.price),
          showSymbol: false,
          z: 1,
          lineStyle: { width: 0.8, color: 'rgba(160,160,170,0.22)' },
        },
        {
          name: '价格',
          type: 'line',
          data: sliced,
          showSymbol: false,
          z: 3,
          lineStyle: { width: 1.6, color: '#38bdf8' },
          areaStyle: { opacity: 0.1, color: '#38bdf8' },
          markPoint: { data: [...signalPoints, ...tradePoints] as never },
        },
        {
          name: '均价',
          type: 'line',
          data: slicedAvg,
          z: 2,
          showSymbol: false,
          lineStyle: { width: 1, type: 'dashed', color: '#f59e0b' },
        },
        {
          name: '游标',
          type: 'line',
          data: [],
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { color: ct.border, width: 1, type: 'solid' },
            label: { show: false },
            data: [{ xAxis: bars[idx].time }],
          },
        },
      ],
    }
    chart.setOption(option, true)
  }, [bars, trades, signals, cursor, ct])

  return <div ref={elRef} className="h-[420px] w-full" />
}

/** 无权限提示（回放剧场仅管理员可见） */
function Denied({ navigate }: { navigate: (p: string) => void }) {
  return (
    <div className="grid min-h-[50vh] place-items-center">
      <div className="flex max-w-sm flex-col items-center gap-3 text-center">
        <div className="grid h-12 w-12 place-items-center rounded-full bg-danger/10 text-danger">
          <UserCog className="h-6 w-6" />
        </div>
        <div className="text-sm font-medium text-foreground">无管理员权限</div>
        <p className="text-xs text-muted">分时回放剧场当前仅对管理员开放，后续验证稳定后再对内测用户开放。</p>
        <button
          onClick={() => navigate('/')}
          className="inline-flex h-8 items-center rounded-btn bg-accent px-3 text-xs font-medium text-white transition-colors hover:bg-accent/90"
        >
          返回看板
        </button>
      </div>
    </div>
  )
}

export function TReplay() {
  const navigate = useNavigate()
  const meQuery = useQuery({
    queryKey: ['account-me'],
    queryFn: () => api.accountMe().then(r => r.user),
    retry: false,
    staleTime: 60_000,
  })
  const [symbol, setSymbol] = useState('002121.SZ')
  const [day, setDay] = useState<string | undefined>(undefined)
  const [mode, setMode] = useState<'a_grade' | 'strategy'>('strategy')
  const [strategyId, setStrategyId] = useState('boll')
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1)
  const [playing, setPlaying] = useState(false)
  const [cursor, setCursor] = useState(0)
  const logRef = useRef<HTMLDivElement>(null)

  const isAllowed = meQuery.data?.role === 'admin'
  const q = useQuery({
    queryKey: ['t-replay', symbol, day, mode, strategyId],
    queryFn: () => api.intradayTReplay(symbol, { date: day, mode, strategyId }),
    staleTime: 60_000,
    retry: false,
    enabled: isAllowed,
  })

  const data = q.data
  const bars = data?.bars ?? []
  const barTimes = useMemo(() => {
    const m = new Map<string, number>()
    bars.forEach((b, i) => { if (!m.has(b.time)) m.set(b.time, i) })
    return m
  }, [bars])

  // 切换数据源后重置播放头
  useEffect(() => {
    setCursor(0)
    setPlaying(false)
  }, [symbol, day, mode, strategyId])

  // 倍速播放
  useEffect(() => {
    if (!playing || bars.length === 0) return
    const id = window.setInterval(() => {
      setCursor(c => {
        if (c >= bars.length - 1) {
          setPlaying(false)
          return c
        }
        return c + 1
      })
    }, TICK_MS / speed)
    return () => window.clearInterval(id)
  }, [playing, speed, bars.length])

  const revealed = useMemo(() => {
    if (bars.length === 0) return []
    return (data?.trades ?? []).filter(t => (barTimes.get(t.time) ?? 1e9) <= cursor)
  }, [data, cursor, barTimes])

  useEffect(() => {
    const el = logRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [revealed.length])

  const s = data?.summary ?? {}
  const dates = data?.coverage?.dates ?? []
  const universe = data?.coverage?.universe ?? []
  const strategies = data?.strategies ?? []
  const pctUsed = data?.signal_meta?.base_pct_used

  if (meQuery.isLoading) {
    return (
      <div className="grid min-h-[50vh] place-items-center">
        <Loader2 className="h-5 w-5 animate-spin text-muted" />
      </div>
    )
  }
  if (!isAllowed) return <Denied navigate={navigate} />


  return (
    <div className="mx-auto flex w-full max-w-[1400px] flex-col gap-4 p-4 md:p-6">
      <PageHeader
        title="分时回放剧场"
        subtitle="逐笔回放做T信号与成交，图上标记与右侧日志共用同一份信号"
        right={
          <div className="flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 text-[11px] text-muted">
            <Info className="h-3.5 w-3.5" />
            {mode === 'strategy' ? (
              <span>矩阵口径：底仓 10 万 / T 仓 2 万 / 最多 3 轮</span>
            ) : (
              <span>账户口径：允许先买后卖，阈值 {pctUsed != null ? `${pctUsed}%` : '—'}</span>
            )}
          </div>
        }
      />

      {/* 控制条 */}
      <div className="flex flex-wrap items-center gap-2 rounded-card border border-border bg-surface p-2.5">
        <label className="flex items-center gap-1.5 text-[11px] text-muted">
          标的
          <select
            value={symbol}
            onChange={e => { setSymbol(e.target.value); setDay(undefined) }}
            className="rounded border border-border bg-elevated px-2 py-1 font-mono text-[11px] text-foreground"
          >
            {universe.length === 0 && <option value={symbol}>{symbol}</option>}
            {universe.map(x => <option key={x} value={x}>{x}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1.5 text-[11px] text-muted">
          交易日
          <select
            value={day ?? ''}
            onChange={e => setDay(e.target.value || undefined)}
            className="rounded border border-border bg-elevated px-2 py-1 text-[11px] text-foreground"
          >
            <option value="">最近分区</option>
            {dates.map(x => <option key={x} value={x}>{x}</option>)}
          </select>
        </label>
        <div className="flex overflow-hidden rounded-md border border-border">
          {([['strategy', '策略族'], ['a_grade', 'A档信号']] as const).map(([k, label]) => (
            <button
              key={k}
              onClick={() => setMode(k)}
              className={cn(
                'px-2.5 py-1 text-[11px] transition-colors',
                mode === k ? 'bg-accent text-accent-foreground' : 'bg-surface text-muted hover:text-foreground',
              )}
            >
              {label}
            </button>
          ))}
        </div>
        {mode === 'strategy' && (
          <select
            value={strategyId}
            onChange={e => setStrategyId(e.target.value)}
            className="rounded border border-border bg-elevated px-2 py-1 text-[11px] text-foreground"
          >
            {strategies.map(x => <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>
        )}

        <div className="ml-auto flex items-center gap-1.5">
          <button
            onClick={() => {
              if (cursor >= bars.length - 1) setCursor(0)
              setPlaying(p => !p)
            }}
            disabled={bars.length === 0}
            className="flex items-center gap-1 rounded-md border border-border bg-elevated px-2.5 py-1 text-[11px] text-foreground transition-colors hover:bg-hover disabled:opacity-40"
          >
            {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            {playing ? '暂停' : '播放'}
          </button>
          <button
            onClick={() => { setPlaying(false); setCursor(0) }}
            className="rounded-md border border-border bg-elevated p-1.5 text-muted transition-colors hover:text-foreground"
            title="回到开盘"
          >
            <RotateCcw className="h-3.5 w-3.5" />
          </button>
          <div className="flex overflow-hidden rounded-md border border-border">
            {SPEEDS.map(x => (
              <button
                key={x}
                onClick={() => setSpeed(x)}
                className={cn(
                  'px-2 py-1 text-[10px] transition-colors',
                  speed === x ? 'bg-accent text-accent-foreground' : 'bg-surface text-muted hover:text-foreground',
                )}
              >
                {x}x
              </button>
            ))}
          </div>
          <span className="w-16 text-right font-mono text-[10px] text-muted">
            {bars.length ? `${bars[Math.min(cursor, bars.length - 1)].time} / ${bars[bars.length - 1].time}` : '—'}
          </span>
        </div>
      </div>

      {bars.length > 0 && (
        <input
          type="range"
          min={0}
          max={Math.max(0, bars.length - 1)}
          value={Math.min(cursor, bars.length - 1)}
          onChange={e => { setPlaying(false); setCursor(Number(e.target.value)) }}
          className="w-full accent-accent"
        />
      )}

      {/* 主区：图 + 日志 */}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="relative rounded-card border border-border bg-surface p-3">
          {q.isLoading && (
            <div className="grid h-[420px] place-items-center text-xs text-muted">
              <span className="flex items-center gap-2"><Loader2 className="h-4 w-4 animate-spin" />加载分钟数据…</span>
            </div>
          )}
          {!q.isLoading && (!data?.available || bars.length === 0) && (
            <div className="grid h-[420px] place-items-center px-6 text-center text-xs text-muted">
              {data?.reason === 'no_minute_data'
                ? '该标的当日没有本地分钟分区（免费源只回补近 5 个交易日，不做跨日回退）。'
                : q.error
                  ? '加载失败，请稍后重试。'
                  : '暂无可回放数据。'}
            </div>
          )}
          {!q.isLoading && bars.length > 0 && (
            <ReplayChart bars={bars} trades={data?.trades ?? []} signals={data?.signals ?? []} cursor={cursor} />
          )}
        </div>

        <div className="flex flex-col gap-2">
          {/* 汇总 */}
          <div className="grid grid-cols-2 gap-2">
            {[
              ['做T净收益', bp(s.net_bp), (s.net_bp ?? 0) >= 0],
              ['收益额', `${fmtInt(s.net_pnl)} 元`, (s.net_pnl ?? 0) >= 0],
              ['轮次', `${s.rounds ?? 0} 轮`, true],
              ['胜率', s.win_rate != null ? `${s.win_rate}%` : '—', true],
              ['费用', `${fmt(s.fees)} 元`, false],
              ['回撤', s.max_dd_pct != null ? `${s.max_dd_pct}%` : '—', false],
            ].map(([k, v, good]) => (
              <div key={String(k)} className="rounded-card border border-border bg-surface p-2">
                <div className="text-[10px] text-muted">{k}</div>
                <div className={cn('font-mono text-sm', good ? 'text-foreground' : 'text-muted')}>{v}</div>
              </div>
            ))}
          </div>

          <div className="flex items-center justify-between px-1 text-[10px] text-muted">
            <span>
              信号 {data?.signals.length ?? 0}
              {s.blocked_t1 ? ` · T+1 阻断 ${s.blocked_t1}` : ''}
            </span>
            <span>已回放 {revealed.length}/{data?.trades.length ?? 0} 笔</span>
          </div>

          {/* 成交日志 */}
          <div className="flex min-h-[300px] flex-1 flex-col overflow-hidden rounded-card border border-border bg-surface">
            <div className="border-b border-border px-2.5 py-1.5 text-[11px] font-medium text-foreground/90">
              成交日志
            </div>
            <div ref={logRef} className="max-h-[520px] flex-1 overflow-y-auto">
              {revealed.length === 0 ? (
                <div className="grid h-24 place-items-center text-[11px] text-muted">播放到信号时逐笔出现</div>
              ) : (
                revealed.map((t, i) => <TradeRow key={`${t.time}-${i}`} t={t} />)
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
