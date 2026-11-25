/**
 * 蜡烛仔 P0 预览宿主 —— 仅在 URL 带 `?mascot=1` 时挂载。
 *
 * 用于 P0/P1 验收: 逐一切换 6 姿态 / 9 表情 / 3 呆毛 / 釉面, 核对矢量与动画。
 * P2 起由真正的桌宠 MascotPet 接管, 本文件保留为开发期工具(不影响线上)。
 */
import { useEffect, useState } from 'react'
import { Mascot, MASCOT_MIN_SIZE } from './Mascot'
import type { MascotAntenna, MascotExpr, MascotFinish, MascotPose } from './mascot-svg'

const POSES: MascotPose[] = ['idle', 'wave', 'hips', 'magnifier', 'cheer', 'loading']
const EXPRS: MascotExpr[] = ['wink', 'squint', 'laugh', 'focus', 'surprise', 'worry', 'sleepy', 'cool', 'bashful']
const ANTENNAS: MascotAntenna[] = ['ball', 'taper', 'double']

function enabled(): boolean {
  if (typeof window === 'undefined') return false
  return new URLSearchParams(window.location.search).get('mascot') === '1'
}

export function MascotPreview() {
  const [on, setOn] = useState(false)
  const [pose, setPose] = useState<MascotPose>('wave')
  const [expr, setExpr] = useState<MascotExpr>('wink')
  const [antenna, setAntenna] = useState<MascotAntenna>('ball')
  const [finish, setFinish] = useState<MascotFinish>('glossy')
  const [size, setSize] = useState(120)

  useEffect(() => {
    setOn(enabled())
  }, [])

  if (!on) return null

  return (
    <div className="fixed right-6 bottom-24 z-50 flex flex-col items-end gap-2">
      <div className="rounded-lg border border-border bg-elevated/90 p-2 text-[11px] shadow-lg backdrop-blur">
        <div className="mb-1 flex flex-wrap gap-1">
          {POSES.map(p => (
            <button
              key={p}
              type="button"
              onClick={() => setPose(p)}
              className={`rounded px-1.5 py-0.5 ${pose === p ? 'bg-[#D8392E] text-white' : 'bg-surface text-foreground/70 hover:text-foreground'}`}
            >
              {p}
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-1">
          <select
            value={expr}
            onChange={e => setExpr(e.target.value as MascotExpr)}
            className="rounded bg-surface px-1 py-0.5 text-foreground"
            aria-label="表情"
          >
            {EXPRS.map(e => (
              <option key={e} value={e}>
                {e}
              </option>
            ))}
          </select>
          {ANTENNAS.map(a => (
            <button
              key={a}
              type="button"
              onClick={() => setAntenna(a)}
              className={`rounded px-1.5 py-0.5 ${antenna === a ? 'bg-[#D8392E] text-white' : 'bg-surface text-foreground/70'}`}
            >
              {a}
            </button>
          ))}
          <button
            type="button"
            onClick={() => setFinish(finish === 'glossy' ? 'matte' : 'glossy')}
            className="rounded bg-surface px-1.5 py-0.5 text-foreground/70"
          >
            {finish}
          </button>
          {[96, 120, 168].map(s => (
            <button
              key={s}
              type="button"
              onClick={() => setSize(s)}
              className={`rounded px-1.5 py-0.5 ${size === s ? 'bg-[#D8392E] text-white' : 'bg-surface text-foreground/70'}`}
            >
              {s}
            </button>
          ))}
        </div>
      </div>
      <Mascot pose={pose} expr={expr} antenna={antenna} finish={finish} size={size} />
      <span className="text-[10px] text-foreground/40">
        {pose} · {expr} · {Math.max(MASCOT_MIN_SIZE, size)}px
      </span>
    </div>
  )
}
