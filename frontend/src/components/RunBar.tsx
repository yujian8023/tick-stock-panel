/** 季度标签转序号，用于把持有/同持区间条按季度数切段 */
function qOrd(q: string): number {
  const m = /^(\d{4})Q([1-4])$/.exec(q)
  return m ? Number(m[1]) * 4 + Number(m[2]) : 0
}

const qOf = (ord: number) => `${Math.floor((ord - 1) / 4)}Q${((ord - 1) % 4) + 1}`

export type Run = { start: string; end: string; len: number }

/**
 * 区间条：把若干连续季度段画成一条按季度数分配宽度的细条。
 * 实色 = 段内，底色 = 缺口；跨度跨年时下方补年份刻度，悬停任一段显示该段起止。
 */
export function RunBar({
  runs,
  span,
  width = 76,
  label = '持有',
  className = '',
}: {
  runs?: Run[]
  span?: { start: string; end: string } | null
  width?: number
  /** tooltip 里的动词：抽屉用「同持」，股东页用「持有」 */
  label?: string
  className?: string
}) {
  if (!runs?.length || !span) return null
  const from = qOrd(span.start)
  const to = qOrd(span.end)
  if (!from || to < from) return null

  const on = new Set<number>()
  for (const r of runs) {
    for (let i = qOrd(r.start); i <= qOrd(r.end); i += 1) on.add(i)
  }
  const segs: { len: number; on: boolean; from: number }[] = []
  for (let i = from; i <= to; i += 1) {
    const cur = on.has(i)
    const last = segs[segs.length - 1]
    if (last && last.on === cur) last.len += 1
    else segs.push({ len: 1, on: cur, from: i })
  }

  const total = to - from + 1
  const tip =
    `${label} ${runs.reduce((n, r) => n + r.len, 0)} 期，跨 ${total} 个季度：` +
    runs.map(r => `${r.start}–${r.end}（${r.len} 期）`).join(' · ')

  // 年份刻度：跨度 ≥6 个季度才画，起/止各一个；≥10 个季度补中间年
  const y0 = Math.floor((from - 1) / 4)
  const y1 = Math.floor((to - 1) / 4)
  const years: string[] = []
  if (total >= 6 && y1 > y0) {
    years.push(String(y0))
    if (y1 - y0 >= 2 && total >= 10) {
      // 中间刻度按「条的中点季度」取年，而不是首末年号的平均，避免和实际位置错位
      const midQ = Math.floor((from + to) / 2)
      years.push(String(Math.floor((midQ - 1) / 4)))
    }
    years.push(String(y1))
  }

  return (
    <div className={className} title={tip}>
      <div
        className="flex h-1 overflow-hidden rounded-[2px] bg-elevated"
        style={{ width }}
      >
        {segs.map((s, i) => (
          <span
            key={i}
            className={s.on ? 'bg-accent/80' : ''}
            style={{ flexGrow: s.len, flexBasis: 0 }}
            title={
              s.on
                ? `${qOf(s.from)}–${qOf(s.from + s.len - 1)}（${s.len} 期）`
                : `${qOf(s.from)}–${qOf(s.from + s.len - 1)} 未在册`
            }
          />
        ))}
      </div>
      {years.length > 0 && (
        <div
          className="mt-[2px] flex justify-between text-[8px] leading-none text-muted/70"
          style={{ width }}
        >
          {years.map((y, i) => (
            <span key={`${y}-${i}`}>{y}</span>
          ))}
        </div>
      )}
    </div>
  )
}
