/**
 * 插槽宿主 —— 桌面端常驻桌宠, 手机/窄屏不渲染。
 *
 * 默认         → 真桌宠(三态 + 拖拽 + 点开 AI 面板), 已接管 44px 悬浮球
 * `?mascot=preview` → 姿态/表情切换台(开发期核对矢量用)
 * `?mascot=0`  → 强制关闭, 便于排查
 */
import { MascotPet } from './MascotPet'
import { MascotPreview } from './MascotPreview'

function mode(): 'pet' | 'preview' | 'off' {
  if (typeof window === 'undefined') return 'off'
  const flag = new URLSearchParams(window.location.search).get('mascot')
  if (flag === 'preview') return 'preview'
  if (flag === '0') return 'off'
  return 'pet'
}

export function MascotHost() {
  const m = mode()
  if (m === 'preview') return <MascotPreview />
  if (m === 'pet') return <MascotPet />
  return null
}
