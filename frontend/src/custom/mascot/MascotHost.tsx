/**
 * 插槽宿主 —— 决定当前挂哪一版蜡烛仔。
 *
 * `?mascot=1`        → 真桌宠(三态 + 拖拽)
 * `?mascot=preview`  → 姿态/表情切换台(开发期核对矢量用)
 * 其余               → 什么都不渲染(等 P3 替换 44px 悬浮球后改为默认常驻)
 */
import { MascotPet } from './MascotPet'
import { MascotPreview } from './MascotPreview'

function mode(): 'pet' | 'preview' | 'off' {
  if (typeof window === 'undefined') return 'off'
  const flag = new URLSearchParams(window.location.search).get('mascot')
  if (flag === 'preview') return 'preview'
  if (flag === '1') return 'pet'
  return 'off'
}

export function MascotHost() {
  const m = mode()
  if (m === 'preview') return <MascotPreview />
  if (m === 'pet') return <MascotPet />
  return null
}
