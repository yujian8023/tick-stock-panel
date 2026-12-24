import { useState } from 'react'
import { ChevronDown, Clock, Info } from 'lucide-react'
import type { MarketMetricItem } from '@/lib/api'
import { SIGNAL_TRIGGERS } from './marketSignalTriggers'
import { TopBotIndexPanel } from './TopBotIndexPanel'
import { inBand } from './topbotHits'

const cardCls =
  'rounded-card border border-border bg-surface/80 shadow-[0_1px_2px_hsl(var(--border)/0.4)] backdrop-blur-sm'

const BOT_COLOR = '#0284c7'
const TOP_COLOR = '#e11d48'

function HitHalf({
  label,
  color,
  hitKeys,
  total,
  names,
}: {
  label: string
  color: string
  hitKeys: string[]
  total: number
  names: string[]
}) {
  const hit = hitKeys.length
  return (
    <div
      className="min-w-[10.5rem]"
      title={hit > 0 ? `命中：${names.join('、')}` : '当前没有指标落在极端档'}
    >
      <div className="flex items-baseline justify-between gap-3">
        <span className="text-[11px] text-muted">{label}</span>
        <span className="text-lg font-semibold tabular-nums leading-none" style={{ color }}>
          {hit}
          <span className="text-xs font-normal text-muted"> / {total}</span>
        </span>
      </div>
      <div className="mt-2 flex gap-1" aria-hidden>
        {Array.from({ length: total }).map((_, i) => (
          <span
            key={i}
            className="h-1.5 w-5 rounded-full transition-colors"
            style={{ background: i < hit ? color : 'hsl(var(--border))' }}
          />
        ))}
      </div>
    </div>
  )
}

/** 熊底 / 牛顶 击中情况：分母只算「判定达到门槛」的指标，读数进该侧最优档算一次击中 */
export function TopBotHitStrip({
  metrics,
  updatedAt,
}: {
  metrics: MarketMetricItem[]
  updatedAt?: string | null
}) {
  const [showIndex, setShowIndex] = useState(false)
  const byKey = new Map(metrics.map((m) => [m.key, m]))
  // 只统计仍在页面上的指标：已下架指标保留在静态配置里，但不应再占分母
  const sidesOf = (side: 'top' | 'bot') =>
    Object.keys(SIGNAL_TRIGGERS).filter((k) => byKey.has(k) && SIGNAL_TRIGGERS[k][side])

  const judge = (side: 'top' | 'bot') => {
    const keys = sidesOf(side)
    const hits = keys.filter((k) => {
      const m = byKey.get(k)
      const t = SIGNAL_TRIGGERS[k][side]
      if (!m || !t) return false
      // 分项口径（如年量能倍数）用原始值判档；缺省仍用取整后的 5 年分位
      const v = t.source
        ? m.variant_values?.[t.source]
        : m.pct_roll == null ? null : Math.round(m.pct_roll)
      if (v == null) return false
      return inBand(v, t)
    })
    return { total: keys.length, hit: hits, names: hits.map((k) => byKey.get(k)?.name ?? k) }
  }

  const bot = judge('bot')
  const top = judge('top')
  const explain = `分母只算判定达标的指标（底 ${bot.total} 个 / 顶 ${top.total} 个）；当前读数落在任一达标档内算一次击中`

  return (
    <div className={`${cardCls} px-4 py-3`}>
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
        <div className="flex items-center gap-1.5">
          <span className="text-xs font-medium text-secondary">顶底命中</span>
          <span className="inline-flex cursor-help text-muted/70" title={explain}>
            <Info className="h-3.5 w-3.5" aria-label={explain} />
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {updatedAt && (
            <div className="flex items-center gap-1 text-[10px] tabular-nums text-muted">
              <Clock className="h-3 w-3 shrink-0" />
              <span>更新 {updatedAt}</span>
            </div>
          )}
          <button
            type="button"
            onClick={() => setShowIndex((v) => !v)}
            aria-expanded={showIndex}
            aria-controls="topbot-index-panel"
            className="inline-flex items-center gap-1 rounded-full border border-border px-2.5 py-1 text-[10px] text-secondary transition-colors hover:bg-base hover:text-foreground"
          >
            <span>{showIndex ? '收起' : '上证指数'}</span>
            <ChevronDown
              className={`h-3 w-3 transition-transform ${showIndex ? 'rotate-180' : ''}`}
            />
          </button>
        </div>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-7 gap-y-3">
        <HitHalf
          label="熊底击中"
          color={BOT_COLOR}
          hitKeys={bot.hit}
          total={bot.total}
          names={bot.names}
        />

        <div className="hidden h-10 w-px bg-border sm:block" />

        <HitHalf
          label="牛顶击中"
          color={TOP_COLOR}
          hitKeys={top.hit}
          total={top.total}
          names={top.names}
        />
      </div>

      {showIndex && (
        <div id="topbot-index-panel" className="mt-3 border-t border-border/70 pt-3">
          <TopBotIndexPanel metrics={metrics} />
        </div>
      )}
    </div>
  )
}
