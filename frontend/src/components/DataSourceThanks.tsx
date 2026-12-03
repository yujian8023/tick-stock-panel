import { Heart } from 'lucide-react'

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
 * 数据源致谢：只用在未登录的宣传页页脚（深色营销底）。
 * 只做文字署名，不放外链，避免把第三方站点当成产品入口。
 */
export function DataSourceThanks({ className = '' }: { className?: string }) {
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
