/**
 * 桌宠几何与持久化 —— 纯函数, 不碰 DOM, 便于单测。
 * 坐标一律用"中心点", 三种形态共用同一中心, 切换形态不跳位。
 */

export type MascotPetMode = 'expanded' | 'compact' | 'edge'
export type MascotPetSide = 'left' | 'right'

export interface Viewport {
  w: number
  h: number
}

export interface MascotPetState {
  x: number
  y: number
  mode: MascotPetMode
  side: MascotPetSide
}

export const MASCOT_POS_KEY = 'mascot.pos.v1'
export const PET_MARGIN = 16
/** 松手后距边界小于该值视为贴边 */
export const EDGE_BAND = 40
/** 贴边后多久收回 */
export const EDGE_DELAY = 2000
export const EDGE_SLIVER = 2

export const PET_DIMS: Record<MascotPetMode, { w: number; h: number }> = {
  expanded: { w: 112, h: 118 },
  compact: { w: 44, h: 44 },
  edge: { w: 26, h: 32 },
}

export function clampCenter(x: number, y: number, mode: MascotPetMode, vp: Viewport): { x: number; y: number } {
  const { w, h } = PET_DIMS[mode]
  const minX = PET_MARGIN + w / 2
  const minY = PET_MARGIN + h / 2
  const maxX = Math.max(minX, vp.w - PET_MARGIN - w / 2)
  const maxY = Math.max(minY, vp.h - PET_MARGIN - h / 2)
  return {
    x: Math.min(maxX, Math.max(minX, x)),
    y: Math.min(maxY, Math.max(minY, y)),
  }
}

export function defaultPetState(vp: Viewport): MascotPetState {
  const { w, h } = PET_DIMS.expanded
  const p = clampCenter(vp.w - w / 2 - 24, vp.h - h / 2 - 152, 'expanded', vp)
  return { ...p, mode: 'expanded', side: 'right' }
}

/** 距左右边界 40px 内 → 返回贴哪一边; 否则 null */
export function edgeSideOf(x: number, mode: MascotPetMode, vp: Viewport): MascotPetSide | null {
  const half = PET_DIMS[mode].w / 2
  if (x < half + PET_MARGIN + EDGE_BAND) return 'left'
  if (x > vp.w - half - PET_MARGIN - EDGE_BAND) return 'right'
  return null
}

/** 贴边态的中心 x: 只留一条极窄的缝 */
export function edgeCenterX(side: MascotPetSide, vp: Viewport): number {
  const half = PET_DIMS.edge.w / 2
  return side === 'left' ? half + EDGE_SLIVER : vp.w - half - EDGE_SLIVER
}

/** 展开时若原本贴着边, 往里挪, 免得展开后被裁 */
export function pushInwardX(x: number, side: MascotPetSide, vp: Viewport): number {
  const push = 64
  return clampCenter(side === 'left' ? x + push : x - push, 0, 'expanded', vp).x
}

export function serializePetState(state: MascotPetState): string {
  return JSON.stringify(state)
}

/** 解析本地缓存; 任何异常或字段不合法都回退默认位 */
export function parsePetState(raw: string | null, vp: Viewport): MascotPetState {
  if (!raw) return defaultPetState(vp)
  try {
    const parsed = JSON.parse(raw) as Partial<MascotPetState>
    if (typeof parsed.x !== 'number' || typeof parsed.y !== 'number' || !Number.isFinite(parsed.x) || !Number.isFinite(parsed.y)) {
      return defaultPetState(vp)
    }
    const mode: MascotPetMode =
      parsed.mode === 'compact' || parsed.mode === 'edge' ? parsed.mode : 'expanded'
    const side: MascotPetSide = parsed.side === 'left' ? 'left' : 'right'
    const p = clampCenter(parsed.x, parsed.y, mode, vp)
    return { ...p, mode, side }
  } catch {
    return defaultPetState(vp)
  }
}
