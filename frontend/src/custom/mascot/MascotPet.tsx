/**
 * 桌宠宿主 —— 三态(展开 / 收拢 / 贴边只露呆毛) + 拖拽 + 位置持久化。
 *
 * 拖拽期间直接改 DOM style(不 setState), 避免每帧重建 SVG; 松手才落盘。
 * 位置先写 localStorage 秒开; 跨设备同步在接入 preferences 后补上(P3/P4)。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Logo } from '@/components/Logo'
import { toggleAssistant, useAssistantStore } from '@/custom/assistant/store'
import { Mascot } from './Mascot'
import { useMascotAllowed } from './useMascotAllowed'
import {
  EDGE_DELAY,
  MASCOT_POS_KEY,
  PET_DIMS,
  clampCenter,
  defaultPetState,
  edgeCenterX,
  edgeSideOf,
  parsePetState,
  pushInwardX,
  serializePetState,
  type MascotPetMode,
  type MascotPetSide,
  type MascotPetState,
} from './pet-geometry'

const DRAG_THRESHOLD = 8

function viewport() {
  return { w: window.innerWidth, h: window.innerHeight }
}

function readLocalState(): MascotPetState {
  if (typeof window === 'undefined') return { x: 0, y: 0, mode: 'compact', side: 'right' }
  try {
    return parsePetState(window.localStorage.getItem(MASCOT_POS_KEY), viewport())
  } catch {
    return defaultPetState(viewport())
  }
}

export function MascotPet() {
  const allowed = useMascotAllowed()
  const assistant = useAssistantStore()
  const [state, setState] = useState<MascotPetState>(readLocalState)
  const [dragging, setDragging] = useState(false)
  const boxRef = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<{ dx: number; dy: number; moved: boolean; startX: number; startY: number } | null>(null)
  const edgeTimer = useRef<number | null>(null)

  const { w, h } = PET_DIMS[state.mode]

  const clearEdgeTimer = useCallback(() => {
    if (edgeTimer.current !== null) {
      window.clearTimeout(edgeTimer.current)
      edgeTimer.current = null
    }
  }, [])

  useEffect(() => clearEdgeTimer, [clearEdgeTimer])

  /** 视口变化时把位置拉回可视区 */
  useEffect(() => {
    const onResize = () => {
      setState(prev => {
        const p = clampCenter(prev.x, prev.y, prev.mode, viewport())
        return p.x === prev.x && p.y === prev.y ? prev : { ...prev, ...p }
      })
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  /** 位置/形态变化后 300ms 落盘 */
  useEffect(() => {
    const timer = window.setTimeout(() => {
      try {
        window.localStorage.setItem(MASCOT_POS_KEY, serializePetState(state))
      } catch {
        // 隐私模式写不进去, 不影响使用
      }
    }, 300)
    return () => window.clearTimeout(timer)
  }, [state])

  const switchMode = useCallback(
    (mode: MascotPetMode) => {
      clearEdgeTimer()
      setState(prev => {
        const p = clampCenter(prev.x, prev.y, mode, viewport())
        return { ...prev, ...p, mode }
      })
    },
    [clearEdgeTimer],
  )

  const expandFromEdge = useCallback(
    (side: MascotPetSide) => {
      clearEdgeTimer()
      setState(prev => ({ ...prev, x: pushInwardX(prev.x, side, viewport()), mode: 'expanded' }))
    },
    [clearEdgeTimer],
  )

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return
    try {
      boxRef.current?.setPointerCapture(e.pointerId)
    } catch {
      // 合成事件或部分浏览器不支持捕获, 拖拽逻辑不依赖它
    }
    dragRef.current = {
      dx: e.clientX - state.x,
      dy: e.clientY - state.y,
      moved: false,
      startX: e.clientX,
      startY: e.clientY,
    }
  }

  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current
    const el = boxRef.current
    if (!d || !el) return
    if (!d.moved && Math.hypot(e.clientX - d.startX, e.clientY - d.startY) < DRAG_THRESHOLD) return
    if (!d.moved) {
      d.moved = true
      setDragging(true)
      clearEdgeTimer()
    }
    el.style.left = `${e.clientX - d.dx - w / 2}px`
    el.style.top = `${e.clientY - d.dy - h / 2}px`
  }

  const onPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    const d = dragRef.current
    dragRef.current = null
    if (!d) return
    try {
      boxRef.current?.releasePointerCapture(e.pointerId)
    } catch {
      // 同上
    }

    if (!d.moved) {
      if (state.mode === 'compact') switchMode('expanded')
      else toggleAssistant()
      return
    }

    setDragging(false)
    const p = clampCenter(e.clientX - d.dx, e.clientY - d.dy, state.mode, viewport())
    setState(prev => ({ ...prev, ...p }))

    if (state.mode === 'edge') return
    const side = edgeSideOf(p.x, state.mode, viewport())
    if (!side) return

    setState(prev => ({ ...prev, side }))
    clearEdgeTimer()
    edgeTimer.current = window.setTimeout(() => {
      setState(prev => ({ ...prev, x: edgeCenterX(side, viewport()), mode: 'edge', side }))
      edgeTimer.current = null
    }, EDGE_DELAY)
  }

  const style: React.CSSProperties = useMemo(
    () => ({
      left: state.x - w / 2,
      top: state.y - h / 2,
      width: w,
      height: h,
      transition: dragging ? 'none' : 'left 240ms ease, top 240ms ease, width 240ms ease, height 240ms ease',
    }),
    [state.x, state.y, w, h, dragging],
  )

  if (!allowed) return null

  return (
    <div
      ref={boxRef}
      style={style}
      className="fixed z-50 select-none"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onPointerEnter={() => {
        if (state.mode === 'edge') expandFromEdge(state.side)
      }}
      data-mode={state.mode}
      role="group"
      aria-label="蜡烛仔"
    >
      {state.mode === 'expanded' && (
        <div className="group relative h-full w-full">
          <Mascot pose={assistant.sending ? 'loading' : 'idle'} expr={assistant.sending ? 'focus' : 'wink'} size={w} />
          <button
            type="button"
            aria-label="收起蜡烛仔"
            title="收起"
            onClick={() => switchMode('compact')}
            className="absolute -right-1 -top-1 flex h-5 w-5 items-center justify-center rounded-full border border-border bg-elevated text-[11px] leading-none text-foreground/60 opacity-0 transition-opacity hover:text-foreground group-hover:opacity-100"
          >
            －
          </button>
        </div>
      )}

      {state.mode === 'compact' && (
        <button
          type="button"
          aria-label="展开蜡烛仔"
          title="展开"
          onClick={() => switchMode('expanded')}
          className="flex h-full w-full items-center justify-center rounded-full border border-border bg-elevated/90 shadow-lg backdrop-blur transition-transform hover:scale-105"
        >
          <Logo size={26} />
        </button>
      )}

      {state.mode === 'edge' && (
        <div className="h-full w-full overflow-hidden" aria-label="蜡烛仔(移入展开)">
          {/* 呆毛在 400×420 坐标系里位于 x≈195–232, 100px 下约 48–58; 整体左移 40 让它落进 26px 窄条 */}
          <div style={{ position: 'absolute', left: -40, top: -3, width: 100, height: 105 }}>
            <Mascot pose="idle" expr="wink" size={100} />
          </div>
        </div>
      )}
    </div>
  )
}
