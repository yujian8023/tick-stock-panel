import { AlertTriangle } from 'lucide-react'
import type { DataQualityDayPublic } from '@/lib/api'

/**
 * 数据覆盖提示：当日台账不完整（partial / failed）时在页面顶部提示。
 *
 * - `keys` 为空表示页面依赖全部数据集；否则只看这些 key，避免别的数据集
 *   的缺口在本页造成误报。
 * - 只有确实存在非 ok/skipped 的数据集才渲染，纯 note 不弹条。
 */
export function CoverageNotice({
  quality,
  keys,
  hint,
  className = '',
}: {
  quality?: DataQualityDayPublic
  keys?: string[]
  /** 补充说明，例如“空值/0 不代表真实无涨停” */
  hint: string
  className?: string
}) {
  if (!quality || !quality.exists) return null
  const relevant = keys?.length
    ? quality.datasets.filter(d => keys.includes(d.key))
    : quality.datasets
  const issues = relevant.filter(d => d.status !== 'ok' && d.status !== 'skipped')
  if (issues.length === 0) return null
  const failed = issues.some(d => d.status === 'failed')
  const title = failed
    ? '当日数据抓取失败'
    : quality.stale
      ? '当日抓取失败，展示上次确认数据'
      : '当日数据覆盖不完整'
  return (
    <div
      className={`rounded-md border px-3 py-2 text-[11px] ${failed
        ? 'border-danger/25 bg-danger/8 text-danger'
        : 'border-warn/25 bg-warn/8 text-warn'} ${className}`}
      role="status"
    >
      <div className="flex items-center gap-1.5 font-medium">
        <AlertTriangle className="h-3.5 w-3.5" />
        {title}
      </div>
      <div className="mt-0.5 text-secondary">
        {issues.map(i => `${i.label}${i.missing_count ? `缺${i.missing_count}` : i.status}`).join(' · ')}
        {' · '}{hint}
      </div>
    </div>
  )
}
