// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MascotPet } from './MascotPet'
import {
  EDGE_BAND,
  PET_DIMS,
  clampCenter,
  defaultPetState,
  edgeCenterX,
  edgeSideOf,
  parsePetState,
} from './pet-geometry'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const VP = { w: 1440, h: 900 }

describe('pet-geometry', () => {
  it('把中心点钳在视口内, 并保留边距', () => {
    const p = clampCenter(-500, 5000, 'expanded', VP)
    expect(p.x).toBeGreaterThanOrEqual(PET_DIMS.expanded.w / 2)
    expect(p.y).toBeLessThanOrEqual(VP.h - PET_DIMS.expanded.h / 2)
  })

  it('视口极小时不产生负区间 (仍返回合法点)', () => {
    const p = clampCenter(10, 10, 'expanded', { w: 200, h: 150 })
    expect(Number.isFinite(p.x)).toBe(true)
    expect(Number.isFinite(p.y)).toBe(true)
  })

  it('默认位落在右下角, 且离右边留 24px', () => {
    const s = defaultPetState(VP)
    expect(s.mode).toBe('expanded')
    expect(Math.round(s.x)).toBe(1440 - 24 - PET_DIMS.expanded.w / 2)
  })

  it('本地缓存损坏或缺失时回退默认位', () => {
    expect(parsePetState(null, VP)).toEqual(defaultPetState(VP))
    expect(parsePetState('{oops', VP)).toEqual(defaultPetState(VP))
    expect(parsePetState('{"x":"a","y":2}', VP)).toEqual(defaultPetState(VP))
  })

  it('把越界的历史坐标拉回视口, 并保留形态', () => {
    const s = parsePetState(JSON.stringify({ x: -900, y: -900, mode: 'compact', side: 'left' }), VP)
    expect(s.mode).toBe('compact')
    expect(s.side).toBe('left')
    expect(s.x).toBe(PET_DIMS.compact.w / 2 + 16)
  })

  it('40px 内才判定贴边, 否则不收回', () => {
    expect(edgeSideOf(PET_DIMS.expanded.w / 2 + 16 + EDGE_BAND - 1, 'expanded', VP)).toBe('left')
    expect(edgeSideOf(720, 'expanded', VP)).toBeNull()
    expect(edgeSideOf(VP.w - 10, 'expanded', VP)).toBe('right')
  })

  it('贴边定位只留 2px 缝', () => {
    expect(edgeCenterX('right', VP)).toBe(VP.w - PET_DIMS.edge.w / 2 - 2)
    expect(edgeCenterX('left', VP)).toBe(PET_DIMS.edge.w / 2 + 2)
  })
})

describe('MascotPet 渲染与三态', () => {
  let root: Root
  let host: HTMLDivElement

  beforeEach(() => {
    Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true })
    Object.defineProperty(window, 'innerHeight', { value: 900, configurable: true })
    // jsdom 没有 matchMedia: 直接声明"精确指针可用"
    window.matchMedia = vi.fn().mockImplementation((q: string) => ({
      matches: q.includes('any-pointer: fine'),
      media: q,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })) as unknown as typeof window.matchMedia
    window.localStorage.clear()
    host = document.createElement('div')
    document.body.appendChild(host)
    root = createRoot(host)
  })

  afterEach(() => {
    act(() => root.unmount())
    host.remove()
  })

  it('默认展开, 点收起变 44px, 点图标再展开', async () => {
    await act(async () => {
      root.render(<MascotPet />)
    })
    expect(host.querySelector('[data-mode="expanded"]')).not.toBeNull()

    const collapse = host.querySelector('button[aria-label="收起蜡烛仔"]') as HTMLButtonElement
    await act(async () => collapse.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(host.querySelector('[data-mode="compact"]')).not.toBeNull()

    const expand = host.querySelector('button[aria-label="展开蜡烛仔"]') as HTMLButtonElement
    await act(async () => expand.dispatchEvent(new MouseEvent('click', { bubbles: true })))
    expect(host.querySelector('[data-mode="expanded"]')).not.toBeNull()
  })

  it('拖拽 260px 后位置跟着走, 且 300ms 后落盘', async () => {
    await act(async () => {
      root.render(<MascotPet />)
    })
    const box = host.querySelector('[data-mode="expanded"]') as HTMLDivElement
    const startX = Math.round(1440 - 24 - PET_DIMS.expanded.w / 2)
    const startY = Math.round(900 - 152 - PET_DIMS.expanded.h / 2)

    await act(async () => {
      box.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: startX, clientY: startY }))
      box.dispatchEvent(new MouseEvent('pointermove', { bubbles: true, clientX: startX - 260, clientY: startY }))
      box.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, clientX: startX - 260, clientY: startY }))
    })

    expect(Math.round(parseFloat(box.style.left))).toBe(startX - 260 - PET_DIMS.expanded.w / 2)
    await new Promise(r => setTimeout(r, 400))
    const saved = JSON.parse(window.localStorage.getItem('mascot.pos.v1') ?? '{}') as { x?: number }
    expect(saved.x).toBeCloseTo(startX - 260, 0)
  })

  it('窄视口下不挂载', async () => {
    Object.defineProperty(window, 'innerWidth', { value: 900, configurable: true })
    await act(async () => {
      root.render(<MascotPet />)
    })
    expect(host.querySelector('[data-mode]')).toBeNull()
  })
})
