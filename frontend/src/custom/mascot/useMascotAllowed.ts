/**
 * 桌宠可显示判定 —— 只在大屏 + 精确指针设备上出现。
 *
 * 依据: 96px 是角色可读下限, 再窄的视口里桌宠会压住图表; 触屏设备拖拽体验也差。
 * 阈值取 1200×700, 并要求 (any-pointer: fine), 用 any- 是因为部分触屏笔记本
 * 的主指针会被上报为 coarse, 用 any- 才不会误伤。
 */
import { useEffect, useState } from 'react'

const MIN_WIDTH = 1200
const MIN_HEIGHT = 700

function allowedNow(): boolean {
  if (typeof window === 'undefined') return false
  if (window.innerWidth < MIN_WIDTH || window.innerHeight < MIN_HEIGHT) return false
  return window.matchMedia('(any-pointer: fine)').matches
}

export function useMascotAllowed(): boolean {
  const [allowed, setAllowed] = useState(allowedNow)

  useEffect(() => {
    let frame = 0
    const recompute = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(() => setAllowed(allowedNow()))
    }
    window.addEventListener('resize', recompute)
    const mq = window.matchMedia('(any-pointer: fine)')
    mq.addEventListener('change', recompute)
    return () => {
      cancelAnimationFrame(frame)
      window.removeEventListener('resize', recompute)
      mq.removeEventListener('change', recompute)
    }
  }, [])

  return allowed
}
