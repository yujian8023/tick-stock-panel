import { Database, Heart } from 'lucide-react'

/** 平台依赖的数据提供方；顺序按接入权重，不表示排名。 */
export const DATA_SOURCES = [
  'fuyao（扶摇）',
  '东方财富',
  'TickFlow',
  '新浪财经',
  '同花顺',
] as const

const SOURCE_TEXT = `${DATA_SOURCES.join(' · ')} 等`

/**
 * 数据源致谢：公开首页页脚用 `landing`（深色营销底），登录后看板底部用 `app`（主题色）。
 * 只做文字署名，不放外链，避免把第三方站点当成产品入口。
 */
export function DataSourceThanks({
  variant = 'app',
  className = '',
}: {
  variant?: 'app' | 'landing'
  className?: string
}) {
  if (variant === 'landing') {
    return (
      <div className={`flex flex-wrap items-baseline gap-x-2 gap-y-1 text-[11px] leading-6 ${className}`}>
        <span className="inline-flex items-center gap-1 text-[#8E8899]">
          <Heart className="h-3 w-3" />
          数据支持
        </span>
        <span className="text-[#7E7888]">{SOURCE_TEXT}</span>
        <span className="text-[#5F5A68]">感谢以上数据源长期提供数据与接口支持</span>
      </div>
    )
  }
  return (
    <div
      className={`mt-2 flex flex-wrap items-center gap-x-1.5 gap-y-0.5 border-t border-border/40 px-2 pb-2 pt-2 text-[10px] leading-5 text-muted/70 ${className}`}
    >
      <Database className="h-3 w-3 shrink-0" />
      <span>数据支持 {SOURCE_TEXT}</span>
      <span className="inline-flex items-center gap-0.5">
        谨致感谢
        <Heart className="h-2.5 w-2.5" />
      </span>
    </div>
  )
}
