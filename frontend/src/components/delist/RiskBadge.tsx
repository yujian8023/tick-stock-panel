import { cn } from '@/lib/cn'
import type { DelistRiskLevel } from '@/lib/api'

export const RISK_META: Record<DelistRiskLevel, { label: string; cls: string; dot: string }> = {
  triggered: { label: '已触发', cls: 'border-danger/30 bg-danger/10 text-danger', dot: 'bg-danger' },
  high: { label: '高危', cls: 'border-warning/30 bg-warning/10 text-warning', dot: 'bg-warning' },
  watch: { label: '预警', cls: 'border-amber-400/30 bg-amber-400/10 text-amber-400', dot: 'bg-amber-400' },
  observe: { label: '观察', cls: 'border-border bg-elevated text-secondary', dot: 'bg-muted' },
  none: { label: '正常', cls: 'border-border/70 bg-base text-muted', dot: 'bg-muted/60' },
}

export function RiskBadge({
  level,
  label,
  className,
}: {
  level: DelistRiskLevel
  label?: string
  className?: string
}) {
  const meta = RISK_META[level] ?? RISK_META.none
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[10px] font-medium whitespace-nowrap',
        meta.cls,
        className,
      )}
    >
      <span className={cn('h-1.5 w-1.5 rounded-full', meta.dot)} />
      {label ?? meta.label}
    </span>
  )
}
