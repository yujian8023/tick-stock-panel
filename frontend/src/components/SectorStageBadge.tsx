import { cn } from '@/lib/cn'
import type { SectorLifecycleEvent, SectorLifecycleRow, SectorStage } from '@/lib/api'

/**
 * 概念/行业生命周期（P0-2）展示件：阶段徽标 + 事件时间线 + 阶段筛选。
 *
 * 口径见 backend/app/services/sector_lifecycle.py：
 * 板块日线由当日成分股等权合成，事件按固定优先级链识别，
 * 阶段 = 「近期是否被点燃 + 当前强弱」。纯统计，不构成投资建议。
 */

const STAGE_TONE: Record<SectorStage, { text: string; chip: string; dot: string }> = {
  seed: { text: 'text-muted', chip: 'bg-elevated/70 text-muted border-border', dot: 'bg-muted' },
  ignite: { text: 'text-amber-400', chip: 'bg-amber-400/10 text-amber-400 border-amber-400/30', dot: 'bg-amber-400' },
  accel: { text: 'text-orange-400', chip: 'bg-orange-400/10 text-orange-400 border-orange-400/30', dot: 'bg-orange-400' },
  climax: { text: 'text-rose-400', chip: 'bg-rose-400/12 text-rose-400 border-rose-400/35', dot: 'bg-rose-400' },
  ebb: { text: 'text-sky-400', chip: 'bg-sky-400/10 text-sky-400 border-sky-400/30', dot: 'bg-sky-400' },
}

export const STAGE_FILTERS: { key: SectorStage; label: string }[] = [
  { key: 'seed', label: '蓄势' },
  { key: 'ignite', label: '启动' },
  { key: 'accel', label: '加速' },
  { key: 'climax', label: '高潮' },
  { key: 'ebb', label: '退潮' },
]

export function SectorStageBadge({
  row,
  compact = false,
  className,
}: {
  row?: SectorLifecycleRow | null
  compact?: boolean
  className?: string
}) {
  if (!row) return null
  const tone = STAGE_TONE[row.stage] ?? STAGE_TONE.seed
  return (
    <span
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded border font-medium',
        compact ? 'px-1.5 py-0.5 text-[10px]' : 'px-2 py-0.5 text-[11px]',
        tone.chip,
        className,
      )}
      title={`${
        row.stage_label
      }${row.days_in_stage ? ` · 第 ${row.days_in_stage + 1} 天` : ''}${
        row.metrics.r5 != null ? ` · 近5日 ${row.metrics.r5.toFixed(1)}%` : ''
      }`}
    >
      <span className={cn('h-1.5 w-1.5 rounded-full', tone.dot)} />
      {row.stage_label}
      {!compact && row.metrics.r5 != null && (
        <span className="font-mono text-[10px] opacity-80">{row.metrics.r5.toFixed(1)}%</span>
      )}
    </span>
  )
}

const EVENT_TONE: Record<string, string> = {
  climax: 'text-rose-400 border-rose-400/40 bg-rose-400/10',
  accel: 'text-orange-400 border-orange-400/40 bg-orange-400/10',
  ignite: 'text-amber-400 border-amber-400/40 bg-amber-400/10',
  break: 'text-sky-400 border-sky-400/40 bg-sky-400/10',
  ebb: 'text-sky-400 border-sky-400/40 bg-sky-400/10',
  pull: 'text-sky-400 border-sky-400/40 bg-sky-400/10',
  gap: 'text-violet-400 border-violet-400/40 bg-violet-400/10',
  stall: 'text-yellow-400 border-yellow-400/40 bg-yellow-400/10',
  high: 'text-emerald-400 border-emerald-400/40 bg-emerald-400/10',
}

export function SectorEventTimeline({
  events,
  className,
}: {
  events?: SectorLifecycleEvent[] | null
  className?: string
}) {
  if (!events?.length) {
    return <span className="text-[10.5px] text-muted">近 20 日无阶段事件</span>
  }
  return (
    <div className={cn('flex flex-wrap items-center gap-1', className)}>
      {events.map((e, i) => (
        <span
          key={`${e.date}-${e.type}-${i}`}
          className={cn(
            'inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px]',
            EVENT_TONE[e.type] ?? 'text-muted border-border bg-elevated/60',
          )}
          title={`${e.date} ${e.label}`}
        >
          <span className="font-mono opacity-80">{e.date.slice(5)}</span>
          {e.label}
        </span>
      ))}
    </div>
  )
}

export function StageFilterChips({
  value,
  onChange,
  stats,
  className,
}: {
  value: SectorStage | 'all'
  onChange: (v: SectorStage | 'all') => void
  stats?: Record<string, number>
  className?: string
}) {
  const total = stats ? Object.values(stats).reduce((a, b) => a + b, 0) : null
  return (
    <div className={cn('flex flex-wrap items-center gap-1', className)}>
      <button
        type="button"
        onClick={() => onChange('all')}
        className={cn(
          'rounded border px-2 py-0.5 text-[10.5px] transition-colors',
          value === 'all'
            ? 'border-accent/40 bg-accent/10 text-accent'
            : 'border-border bg-elevated/50 text-muted hover:text-foreground',
        )}
      >
        全部{total != null ? ` ${total}` : ''}
      </button>
      {STAGE_FILTERS.map(s => {
        const tone = STAGE_TONE[s.key]
        const n = stats?.[s.label]
        return (
          <button
            key={s.key}
            type="button"
            onClick={() => onChange(value === s.key ? 'all' : s.key)}
            className={cn(
              'rounded border px-2 py-0.5 text-[10.5px] transition-colors',
              value === s.key
                ? tone.chip
                : 'border-border bg-elevated/50 text-muted hover:text-foreground',
            )}
          >
            {s.label}
            {n != null ? <span className="ml-1 font-mono opacity-70">{n}</span> : null}
          </button>
        )
      })}
    </div>
  )
}
