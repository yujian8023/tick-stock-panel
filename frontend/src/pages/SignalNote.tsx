import { useState } from 'react'
import { Info } from 'lucide-react'
import { SIGNAL_BANDS, type SignalBand } from './marketSignalBands'
import { SIGNAL_NOTES, type SignalVerdict } from './marketSignalNotes'

const cardCls =
  'rounded-card border border-border bg-surface/80 shadow-[0_1px_2px_hsl(var(--border)/0.4)] backdrop-blur-sm'

/** 基线：无条件情况下，任意一天在 ±30 日内碰到顶/底的概率各约 6% */
const BASE = 6
/** 判定门槛：该档概率达到基线的 1.8 倍，才算「能判」 */
const MULT = 1.8
const HIT = BASE * MULT

const VERDICT_STYLE: Record<SignalVerdict, { color: string; bg: string }> = {
  双向可辨: { color: '#047857', bg: 'rgba(16,185,129,0.12)' },
  仅能判顶: { color: '#b45309', bg: 'rgba(245,158,11,0.12)' },
  仅能判底: { color: '#0369a1', bg: 'rgba(14,165,233,0.12)' },
  判不出: { color: 'hsl(var(--muted-foreground))', bg: 'hsl(var(--border)/0.5)' },
  样本不足: { color: 'hsl(var(--muted-foreground))', bg: 'hsl(var(--border)/0.5)' },
}

function VerdictBadge({ verdict }: { verdict: SignalVerdict }) {
  const s = VERDICT_STYLE[verdict]
  return (
    <span
      className="rounded px-1.5 py-0.5 text-[10px] font-semibold"
      style={{ color: s.color, background: s.bg }}
    >
      {verdict}
    </span>
  )
}

function BandTable({ bands }: { bands: SignalBand[] }) {
  return (
    <div>
      <div className="mb-1 flex items-baseline justify-between">
        <span className="text-[10px] text-muted">按 5 年滚动分位分档 · 未来 30 日内出现真转折的概率</span>
        <span className="text-[10px] text-muted">门槛 {HIT.toFixed(1)}% = 基线 {BASE}% × {MULT}</span>
      </div>
      <div className="grid grid-cols-4 gap-1 text-[10px]">
        <div className="px-1.5 text-muted">档位 / 天数</div>
        <div className="px-1.5 text-muted">见顶概率 · 覆盖</div>
        <div className="px-1.5 text-muted">见底概率 · 覆盖</div>
        <div className="px-1.5 text-muted">一年收益</div>
        {bands.map((b) => {
          const topHit = b.top >= HIT
          const botHit = b.bot >= HIT
          return (
            <div key={b.label} className="contents">
              <div className="rounded-btn border border-border bg-base/60 px-1.5 py-1 tabular-nums text-foreground/80">
                {b.label}
                <span className="ml-1 text-muted">{b.n}</span>
              </div>
              <div
                className={`rounded-btn border px-1.5 py-1 tabular-nums ${topHit ? '' : 'border-border bg-base/60'}`}
                style={topHit ? { borderColor: '#e11d48', background: 'rgba(225,29,72,0.08)' } : undefined}
              >
                <span className={topHit ? 'font-semibold' : ''} style={{ color: topHit ? '#e11d48' : undefined }}>
                  {b.top.toFixed(1)}%
                </span>
                <span className="ml-1 text-muted">{b.topCnt}顶</span>
              </div>
              <div
                className={`rounded-btn border px-1.5 py-1 tabular-nums ${botHit ? '' : 'border-border bg-base/60'}`}
                style={botHit ? { borderColor: '#0284c7', background: 'rgba(2,132,199,0.08)' } : undefined}
              >
                <span className={botHit ? 'font-semibold' : ''} style={{ color: botHit ? '#0284c7' : undefined }}>
                  {b.bot.toFixed(1)}%
                </span>
                <span className="ml-1 text-muted">{b.botCnt}底</span>
              </div>
              <div className="rounded-btn border border-border bg-base/60 px-1.5 py-1 tabular-nums text-foreground/80">
                {b.fwd == null ? '—' : `${b.fwd > 0 ? '+' : ''}${b.fwd.toFixed(1)}%`}
              </div>
            </div>
          )
        })}
      </div>
    </div>
  )
}

type Props = { metricKey: string }

/** 单个指标卡内的顶底识别结论；属于汇总卡成员的指标只给一行提示 */
export function SignalNote({ metricKey }: Props) {
  const [open, setOpen] = useState(false)
  const cardKey = Object.keys(SIGNAL_NOTES).find((k) => SIGNAL_NOTES[k].keys.includes(metricKey))
  if (!cardKey) return null
  const note = SIGNAL_NOTES[cardKey]
  const bands = SIGNAL_BANDS[metricKey]
  const isGroup = note.keys.length > 1

  if (isGroup) {
    return (
      <div className="mx-2 mt-3 rounded-btn border border-border bg-surface/70 px-3 py-2">
        <div className="flex items-center gap-1.5 text-[11px] text-secondary">
          <Info className="h-3.5 w-3.5 text-muted" />
          顶底识别：
          <VerdictBadge verdict={note.verdict} />
          <span className="text-muted">
            {note.verdict === '判不出'
              ? '不能可靠区分顶底，汇总见页末'
              : '样本区间内无 30% 级转折，无法评估，汇总见页末'}
          </span>
        </div>
      </div>
    )
  }

  return (
    <div className="mx-2 mt-3 rounded-btn border border-border bg-surface/70 px-3 py-2">
      <div className="flex items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-[11px] font-medium text-foreground">
          <Info className="h-3.5 w-3.5 shrink-0 text-accent" />
          顶底识别
          <VerdictBadge verdict={note.verdict} />
          <span className="truncate font-normal tabular-nums text-muted">{note.scope}</span>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="shrink-0 text-[10px] text-accent hover:underline"
        >
          {open ? '收起' : '展开细节'}
        </button>
      </div>

      <p className="mt-1.5 text-[11px] leading-relaxed text-secondary">
        <span className="font-medium text-foreground">{note.headline}</span> {note.detail}
      </p>

      <div className="mt-2 grid grid-cols-3 gap-2">
        {note.kpis.map((it) => (
          <div key={it.k} className="rounded-btn border border-border bg-base/60 px-2 py-1.5">
            <div className="text-[10px] text-muted">{it.k}</div>
            <div className="mt-0.5 text-[11px] font-semibold tabular-nums text-foreground">{it.v}</div>
          </div>
        ))}
      </div>

      {open && (
        <div className="mt-2 space-y-2 border-t border-border pt-2 text-[11px] leading-relaxed text-secondary">
          {bands && bands.length > 0 && <BandTable bands={bands} />}
          <ul className="list-disc space-y-1 pl-4">
            {note.findings.map((f) => (
              <li key={f.label}>
                <span className="text-foreground/80">{f.label}</span>
                {f.text}
              </li>
            ))}
          </ul>
          <p className="text-[10px] text-muted">{note.method}</p>
        </div>
      )}
    </div>
  )
}

/** 页末汇总卡：判不出 9 个 / 样本不足 7 个 */
export function SignalSummaryCard({ cardKey }: { cardKey: string }) {
  const [open, setOpen] = useState(false)
  const note = SIGNAL_NOTES[cardKey]
  if (!note) return null
  return (
    <div className={cardCls + ' px-4 py-3'}>
      <div className="flex items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5 text-xs font-semibold text-foreground">
          <Info className="h-4 w-4 text-accent" />
          {note.verdict === '判不出' ? '识别不了顶底的指标' : '样本不足、暂无法评估的指标'}
          <span className="font-normal text-[10px] text-muted">{note.keys.length} 个</span>
        </div>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="shrink-0 text-[10px] text-accent hover:underline"
        >
          {open ? '收起' : '展开细节'}
        </button>
      </div>
      <p className="mt-1.5 text-[11px] leading-relaxed text-secondary">
        <span className="font-medium text-foreground">{note.headline}</span> {note.detail}
      </p>
      {open && (
        <div className="mt-2 space-y-2 border-t border-border pt-2 text-[11px] leading-relaxed text-secondary">
          <div className="flex flex-wrap gap-1">
            {note.keys.map((k) => (
              <span
                key={k}
                className="rounded border border-border bg-base/60 px-1.5 py-0.5 font-mono text-[10px] text-foreground/70"
              >
                {k}
              </span>
            ))}
          </div>
          <ul className="list-disc space-y-1 pl-4">
            {note.findings.map((f) => (
              <li key={f.label}>
                <span className="text-foreground/80">{f.label}</span>
                {f.text}
              </li>
            ))}
          </ul>
          <p className="text-[10px] text-muted">{note.method}</p>
        </div>
      )}
    </div>
  )
}
