import { Activity, Info, Loader2 } from 'lucide-react'
import type { TFitProfile } from '@/lib/api'
import { cn } from '@/lib/cn'

/**
 * 做T适配度画像 (P0-1)。
 *
 * 近 5 个交易日分钟特征 → 该股适不适合做T、属于哪一类标的、建议的策略方向。
 * 全部为统计结论，不构成投资建议；样本不足时降级为一行提示。
 */

const GRADE_TONE = {
  good: {
    text: 'text-emerald-500',
    chip: 'bg-emerald-500/10 text-emerald-500 border-emerald-500/30',
    bar: 'bg-emerald-500',
  },
  fair: {
    text: 'text-warning',
    chip: 'bg-warning/10 text-warning border-warning/30',
    bar: 'bg-warning',
  },
  poor: {
    text: 'text-muted-foreground',
    chip: 'bg-elevated text-muted border-border',
    bar: 'bg-muted-foreground',
  },
} as const

const REASON_TEXT: Record<string, string> = {
  no_minute_data: '近 5 日分钟K 未落库，补齐分钟数据后即可生成画像',
  not_enough_days: '有效交易日不足 3 天，暂不做适配画像',
  repo_unavailable: '数据服务未就绪',
}

function Metric({
  label,
  value,
  hint,
}: {
  label: string
  value: string
  hint: string
}) {
  return (
    <span className="whitespace-nowrap" title={hint}>
      <span className="text-muted">{label} </span>
      <span className="font-mono text-foreground/85">{value}</span>
    </span>
  )
}

/**
 * 补齐期轮询间隔: 只在"样本不足且已排队补分钟K"时返回 12s, 最多 10 次(约 2 分钟),
 * 补够一次后自动停; 用于打开即补齐的"补齐后自动出现"。
 */
export function tFitPollMs(
  fit?: TFitProfile | null,
  updateCount = 0,
): number | false {
  if (!fit?.insufficient) return false
  const st = fit.backfill?.status
  if (st !== 'queued' && st !== 'cooldown' && st !== 'busy') return false
  return updateCount < 10 ? 12_000 : false
}

export function TFitBadge({ fit, className }: { fit?: TFitProfile | null; className?: string }) {
  if (!fit) return null

  if (fit.insufficient) {
    // 打开即补齐: 后端在该票样本不足时自动排一次分钟补齐, 前端按 backfill 状态
    // 区分"排队/补齐中"、"数据源不支持"和"补齐也没补够"，并配合轮询自动刷新。
    const bf = fit.backfill
    const syncing =
      bf?.status === 'queued' || bf?.status === 'cooldown' || bf?.status === 'busy'
    const text = syncing
      ? '正在补齐近 5 日分钟K，补齐后自动生成'
      : bf?.status === 'unsupported'
        ? bf.message
        : REASON_TEXT[fit.reason ?? ''] ?? '分钟样本不足'
    return (
      <div
        className={cn(
          'flex items-center gap-1.5 rounded-btn border border-border bg-elevated/40 px-2.5 py-1.5 text-[11px] text-muted',
          className,
        )}
      >
        {syncing ? (
          <Loader2 className="h-3 w-3 shrink-0 animate-spin text-primary" />
        ) : (
          <Info className="h-3 w-3 shrink-0" />
        )}
        <span>做T画像：{text}</span>
      </div>
    )
  }

  const tone = GRADE_TONE[(fit.grade ?? 'fair') as keyof typeof GRADE_TONE]
  const m = fit.metrics
  const score = fit.score ?? 0

  return (
    <div
      className={cn(
        'rounded-btn border border-border bg-surface/80 px-2.5 py-1.5 text-[11px] leading-relaxed',
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
        <span className="flex items-center gap-1 text-muted">
          <Activity className="h-3 w-3" />
          做T适配
        </span>

        <span className={cn('font-mono text-sm font-semibold', tone.text)}>{score.toFixed(0)}</span>
        <span className={cn('rounded border px-1.5 py-0.5 text-[10px] font-medium', tone.chip)}>
          {fit.verdict}
        </span>
        <span className="text-foreground/80">{fit.profile_label}</span>

        {m && (
          <span className="flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[10.5px]">
            <Metric
              label="ac1"
              value={m.ac1.toFixed(2)}
              hint="1 分钟收益的一阶自相关：越负越偏均值回归"
            />
            <Metric
              label="趋势效率"
              value={m.er.toFixed(2)}
              hint="Kaufman ER：越接近 1 越单边，做逆势T越危险"
            />
            <Metric
              label="分钟波动"
              value={`${m.vol_bps.toFixed(1)}bp`}
              hint="分钟收益标准差；<2bp 价差可能覆盖不了双边成本"
            />
            <Metric
              label="日均振幅"
              value={`${m.avg_range_pct.toFixed(1)}%`}
              hint="近 5 个交易日平均振幅"
            />
            <span className="text-muted">
              {m.days} 日 / {m.bars} 根
              {fit.data_as_of && ` · 截至 ${fit.data_as_of.slice(5)}`}
            </span>
          </span>
        )}

        <span className="ml-auto h-1 w-16 shrink-0 overflow-hidden rounded-full bg-border/60">
          <span className={cn('block h-full rounded-full', tone.bar)} style={{ width: `${score}%` }} />
        </span>
      </div>

      {(fit.strategies?.length ?? 0) > 0 && (
        <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[10.5px]">
          <span className="text-muted">建议方向</span>
          {fit.strategies!.map((s) => (
            <span key={s.id} className="rounded border border-border bg-elevated/60 px-1.5 py-0.5">
              {s.name}
            </span>
          ))}
          {fit.suggest && (
            <span className="text-muted">
              低吸/高抛阈值参考 <span className="font-mono text-foreground/80">{fit.suggest.threshold_pct}%</span>
              {fit.profile === 'mean_revert' && (
                <>
                {' · 网格间距 '}
                <span className="font-mono text-foreground/80">{fit.suggest.grid_pct}%</span>
                </>
              )}
            </span>
          )}
        </div>
      )}

      {(fit.notes?.length ?? 0) > 0 && (
        <div className="mt-0.5 text-[10.5px] text-muted">{fit.notes!.join('；')}</div>
      )}
    </div>
  )
}
