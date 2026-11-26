/**
 * 插槽宿主 —— 桌宠目前是"可试、不默认"状态。
 *
 * 默认               → 什么都不渲染(站点保持旧的 44px AI 悬浮球)
 * `?mascot=1`        → 真桌宠(三态 + 拖拽 + 点开 AI 面板), 与悬浮球同时存在仅用于试用
 * `?mascot=preview`  → 姿态/表情切换台(开发期核对矢量用)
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
