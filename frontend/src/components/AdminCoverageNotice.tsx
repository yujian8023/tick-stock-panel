import { useQuery } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { cnToday } from '@/lib/format'
import { QK } from '@/lib/queryKeys'
import { useIsAdmin } from '@/lib/useSharedQueries'
import { CoverageNotice } from './CoverageNotice'

/**
 * 管理员专用覆盖提示：只有 role=admin 才请求台账并渲染。
 * 面向普通用户先不暴露数据缺口细节，避免把内部质量问题变成用户侧噪音。
 *
 * `day` 传页面正在展示的交易日；缺省用北京时间当日。
 */
export function AdminCoverageNotice({
  day,
  keys,
  hint,
  className = '',
}: {
  day?: string | null
  keys?: string[]
  hint: string
  className?: string
}) {
  const isAdmin = useIsAdmin()
  const date = day || cnToday()
  const quality = useQuery({
    queryKey: QK.dataQualityDay(date),
    queryFn: () => api.dataQualityDay(date),
    enabled: isAdmin === true && !!date,
    staleTime: 60_000,
  })

  if (isAdmin !== true) return null
  return <CoverageNotice quality={quality.data} keys={keys} hint={hint} className={className} />
}
