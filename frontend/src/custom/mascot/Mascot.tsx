/**
 * 蜡烛仔渲染组件 —— 纯展示, 无状态。
 *
 * 尺寸纪律: 96px 是可读下限(五官在 ≤64px 会糊成一团), 低于此值直接钳制,
 * 需要小图标请用 components/Logo.tsx 的扁平标记, 不要缩小角色。
 */
import { useMemo } from 'react'
import { cn } from '@/lib/cn'
import {
  renderMascotSVG,
  type MascotAntenna,
  type MascotExpr,
  type MascotFinish,
  type MascotPose,
} from './mascot-svg'
import styles from './mascot.module.css'

/** 角色可读下限: 96px */
export const MASCOT_MIN_SIZE = 96

export interface MascotProps {
  pose?: MascotPose
  expr?: MascotExpr
  antenna?: MascotAntenna
  finish?: MascotFinish
  /** 点亮烛火(呆毛顶端火苗), 不得出现在价格/K线/榜单旁 */
  candleLit?: boolean
  size?: number
  /** 关闭全部动画(减少动态偏好时由调用方传入 false) */
  animate?: boolean
  className?: string
  title?: string
}

export function Mascot({
  pose = 'idle',
  expr = 'wink',
  antenna = 'ball',
  finish = 'glossy',
  candleLit = false,
  size = 120,
  animate = true,
  className,
  title = '蜡烛仔',
}: MascotProps) {
  const px = Math.max(MASCOT_MIN_SIZE, Math.round(size))

  const svg = useMemo(
    () => renderMascotSVG(expr, pose, finish, false, antenna, candleLit),
    [expr, pose, finish, antenna, candleLit],
  )

  return (
    <div
      role="img"
      aria-label={title}
      data-pose={pose}
      data-animate={animate ? 'on' : 'off'}
      className={cn(styles.root, animate && styles.animated, className)}
      style={{ width: px, height: Math.round(px * 1.05) }}
      dangerouslySetInnerHTML={{ __html: svg }}
    />
  )
}
