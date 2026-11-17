/**
 * 竞价异动策略编辑弹窗 — 左侧策略列表, 右侧条件表单。
 *
 * - 系统内置策略只读 (可套用参数后另存为新策略);
 * - 自建策略可编辑/删除;
 * - 条件字段与后端 auction_strategy.normalize_rules 一一对应。
 */
import { useMemo, useState } from 'react'
import { ChevronDown, ChevronRight, Plus, Sparkles, X } from 'lucide-react'
import { Modal } from '@/components/Modal'
import { toast } from '@/components/Toast'
import { api, type AuctionStrategy, type AuctionStrategyRules } from '@/lib/api'
import { cn } from '@/lib/cn'

interface Props {
  strategies: AuctionStrategy[]
  defaults: AuctionStrategyRules
  boards: Record<string, string>
  onClose: () => void
  onSaved: () => void
}

interface FormState {
  name: string
  description: string
  rules: AuctionStrategyRules
}

const BOARD_ORDER = ['main', 'star', 'gem', 'bj']

function toForm(s: AuctionStrategy): FormState {
  return { name: s.name, description: s.description, rules: { ...s.rules, boards: [...(s.rules.boards ?? [])] } }
}

function numOrNull(v: string): number | null {
  const t = v.trim()
  if (t === '') return null
  const n = Number(t)
  return Number.isFinite(n) ? n : null
}

export function AuctionStrategyDialog({ strategies, defaults, boards, onClose, onSaved }: Props) {
  const firstEditable = useMemo(() => strategies.find(s => !s.is_system), [strategies])
  const [selectedId, setSelectedId] = useState<number | 'new'>(firstEditable?.id ?? 'new')
  const [form, setForm] = useState<FormState>(() => {
    if (firstEditable) return toForm(firstEditable)
    return { name: '', description: '', rules: { ...defaults, boards: [...(defaults.boards ?? [])] } }
  })
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiBusy, setAiBusy] = useState(false)
  const [helpOpen, setHelpOpen] = useState(false)

  const current = selectedId === 'new' ? null : strategies.find(s => s.id === selectedId) ?? null
  const readonly = !!current?.is_system

  const pick = (s: AuctionStrategy) => {
    setSelectedId(s.id)
    setForm(toForm(s))
    setErr('')
  }

  const startNew = () => {
    setSelectedId('new')
    setForm({ name: '', description: '', rules: { ...defaults, boards: [...(defaults.boards ?? [])] } })
    setErr('')
  }

  const patchRule = <K extends keyof AuctionStrategyRules>(key: K, value: AuctionStrategyRules[K]) => {
    setForm(f => ({ ...f, rules: { ...f.rules, [key]: value } }))
  }

  const toggleBoard = (b: string) => {
    setForm(f => {
      const cur = f.rules.boards ?? []
      const next = cur.includes(b) ? cur.filter(x => x !== b) : [...cur, b]
      return { ...f, rules: { ...f.rules, boards: next } }
    })
  }

  const generate = async () => {
    const desc = aiPrompt.trim()
    if (!desc) {
      setErr('先写一句策略思路，例如「主板昨日首板、高开 5% 以上、竞价量占昨日 8~15%」')
      return
    }
    setErr('')
    setAiBusy(true)
    try {
      const draft = await api.auctionStrategyAiDraft(desc)
      setForm({
        name: draft.name,
        description: draft.description,
        rules: { ...draft.rules, boards: [...(draft.rules.boards ?? [])] },
      })
      // 内置策略只读: 把 AI 结果落到「新建」, 避免回填后字段不可编辑
      if (readonly) {
        setSelectedId('new')
        toast('AI 结果已放入「新建策略」，确认后点「创建策略」', 'success')
      } else {
        toast('AI 已生成条件，可微调后保存', 'success')
      }
    } catch (e) {
      setErr((e as Error)?.message?.slice(0, 160) || 'AI 生成失败')
    } finally {
      setAiBusy(false)
    }
  }

  const save = async () => {
    setErr('')
    if (!form.name.trim()) { setErr('请填写策略名称'); return }
    if (readonly) { setErr('系统内置策略不可修改, 可「另存为新策略」'); return }
    setBusy(true)
    try {
      const payload = { name: form.name.trim(), description: form.description.trim(), rules: form.rules }
      if (selectedId === 'new') {
        const created = await api.auctionStrategyCreate(payload)
        toast(`策略「${created.name}」已创建`, 'success')
      } else {
        const updated = await api.auctionStrategyUpdate(selectedId, payload)
        toast(`策略「${updated.name}」已保存`, 'success')
      }
      onSaved()
      onClose()
    } catch (e) {
      setErr((e as Error)?.message?.slice(0, 120) || '保存失败')
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    if (selectedId === 'new' || !current) return
    if (!window.confirm(`确定删除策略「${current.name}」？`)) return
    setBusy(true)
    try {
      await api.auctionStrategyDelete(current.id)
      toast('策略已删除', 'success')
      onSaved()
      onClose()
    } catch (e) {
      setErr((e as Error)?.message?.slice(0, 120) || '删除失败')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Modal onClose={onClose} labelledBy="auction-strategy-title" panelClassName="w-[820px] max-w-[94vw] bg-surface border border-border rounded-card overflow-hidden">
      <div className="flex items-center justify-between border-b border-border px-4 py-3">
        <div>
          <h2 id="auction-strategy-title" className="text-sm font-semibold text-foreground">竞价异动策略</h2>
          <p className="mt-0.5 text-[10px] text-muted">自定义竞价条件, 保存后用于「盘前风向标」; 全市场竞价扫描口径固定, 不受影响</p>
        </div>
        <div className="flex items-center gap-2">
          <button
            onClick={startNew}
            className="inline-flex h-7 items-center gap-1 rounded-btn border border-border px-2.5 text-[11px] text-foreground hover:bg-elevated"
          >
            <Plus className="h-3 w-3" /> 新建
          </button>
          <button onClick={onClose} className="rounded-btn p-1.5 text-muted hover:bg-elevated hover:text-foreground" aria-label="关闭">
            <X className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="flex max-h-[70vh] min-h-[420px]">
        {/* 列表 */}
        <div className="w-56 shrink-0 overflow-y-auto border-r border-border bg-base/40">
          {strategies.map(s => (
            <button
              key={s.id}
              onClick={() => pick(s)}
              className={cn(
                'block w-full border-b border-border/50 px-3 py-2 text-left transition-colors hover:bg-elevated/60',
                selectedId === s.id && 'bg-elevated',
              )}
            >
              <span className="flex items-center gap-1.5">
                <span className="truncate text-[11px] font-medium text-foreground">{s.name}</span>
                {s.is_system && (
                  <span className="shrink-0 rounded border border-border px-1 text-[8px] leading-tight text-muted">内置</span>
                )}
              </span>
              <span className="mt-0.5 block truncate text-[9px] text-muted">{s.description || '—'}</span>
            </button>
          ))}
          {selectedId === 'new' && (
            <div className="border-b border-border/50 bg-elevated px-3 py-2">
              <span className="text-[11px] font-medium text-foreground">新建策略</span>
              <span className="mt-0.5 block text-[9px] text-muted">未保存</span>
            </div>
          )}
        </div>

        {/* 表单 */}
        <div className="min-w-0 flex-1 overflow-y-auto px-4 py-3">
          {readonly && (
            <p className="mb-3 rounded-btn border border-warning/30 bg-warning/10 px-2.5 py-1.5 text-[10px] text-warning">
              系统内置策略只读。改参数后点「另存为新策略」即可复制一份自己的。
            </p>
          )}

          <div className="mb-3 rounded-btn border border-accent/30 bg-accent/[0.06] p-2.5">
            <div className="flex items-center gap-1.5 text-[10px] font-medium text-accent">
              <Sparkles className="h-3 w-3" /> AI 生成策略
            </div>
            <div className="mt-1.5 flex gap-2">
              <textarea
                value={aiPrompt}
                onChange={e => setAiPrompt(e.target.value)}
                rows={2}
                maxLength={500}
                placeholder="一句话描述，例如：竞价量占昨日 8~15%，主板昨日首板、高开超 5%，上市不足 5 天不要"
                className="min-w-0 flex-1 resize-none rounded-btn border border-border bg-base px-2 py-1.5 text-[11px] leading-snug text-foreground outline-none placeholder:text-muted/70 focus:border-accent"
              />
              <button
                type="button"
                onClick={generate}
                disabled={aiBusy || busy}
                className="h-[52px] shrink-0 rounded-btn bg-accent px-3 text-[11px] font-medium text-white disabled:opacity-50"
              >
                {aiBusy ? '生成中…' : 'AI 生成'}
              </button>
            </div>
            <p className="mt-1 text-[9px] text-muted">生成只回填下方表单、不会直接保存；可再手动微调后点保存。</p>

            <button
              type="button"
              onClick={() => setHelpOpen(v => !v)}
              className="mt-1.5 flex items-center gap-1 text-[9px] text-muted transition-colors hover:text-foreground"
            >
              {helpOpen
                ? <ChevronDown className="h-2.5 w-2.5 shrink-0" />
                : <ChevronRight className="h-2.5 w-2.5 shrink-0" />}
              可用的 9 个条件 — 流通市值、换手率、封单额等暂不支持
            </button>

            {helpOpen && (
              <div className="mt-1.5 rounded-btn border border-border/70 bg-base/60 px-2 py-1.5">
                <ul className="grid grid-cols-2 gap-x-3 gap-y-1 text-[9px] leading-snug text-muted">
                  {[
                    ['开盘涨幅 ≥', '竞价相对昨收的涨幅(%)'],
                    ['竞价强度 ≥', '竞价量 / 昨日全天量(%)'],
                    ['竞价强度 ≤', '上限, 留空 = 不限'],
                    ['排除 ST / 退市', '简称过滤'],
                    ['上市交易日 ≥', '近似: 最近 N+1 日都有日K'],
                    ['板块', '主板 / 科创 / 创业 / 北交'],
                    ['昨日涨停', '上一交易日收盘涨停'],
                    ['昨日首板', '昨涨停且前日未涨停'],
                    ['命中条数上限', '按竞价强度降序截取'],
                  ].map(([k, v]) => (
                    <li key={k} className="min-w-0">
                      <span className="text-foreground/80">{k}</span>
                      <span className="ml-1 text-muted/85">{v}</span>
                    </li>
                  ))}
                </ul>
                <p className="mt-1.5 border-t border-border/60 pt-1 text-[9px] text-muted/85">
                  这些也是竞价唯一能算的量: 竞价只有开盘价和竞价成交量, 其余指标要等 9:30 之后才有。
                </p>
              </div>
            )}
          </div>

          <div className="grid grid-cols-2 gap-3">
            <label className="col-span-2 block">
              <span className="text-[10px] text-muted">策略名称</span>
              <input
                value={form.name}
                onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
                disabled={readonly}
                placeholder="如: 追涨猫"
                className="mt-1 h-8 w-full rounded-btn border border-border bg-base px-2 text-[11px] text-foreground outline-none focus:border-accent disabled:opacity-60"
              />
            </label>
            <label className="col-span-2 block">
              <span className="text-[10px] text-muted">说明 (可选)</span>
              <input
                value={form.description}
                onChange={e => setForm(f => ({ ...f, description: e.target.value }))}
                disabled={readonly}
                placeholder="一句话描述这套条件的打法"
                className="mt-1 h-8 w-full rounded-btn border border-border bg-base px-2 text-[11px] text-foreground outline-none focus:border-accent disabled:opacity-60"
              />
            </label>

            <Field label="开盘涨幅 ≥ (%)" hint="竞价高开幅度下限">
              <input
                type="number" step="0.1"
                value={form.rules.gap_pct_min}
                onChange={e => patchRule('gap_pct_min', Number(e.target.value))}
                disabled={readonly}
                className="h-8 w-full rounded-btn border border-border bg-base px-2 text-[11px] text-foreground outline-none focus:border-accent disabled:opacity-60"
              />
            </Field>

            <Field label="命中条数上限" hint="按竞价强度降序截取">
              <input
                type="number" step="1"
                value={form.rules.top_n}
                onChange={e => patchRule('top_n', Number(e.target.value))}
                disabled={readonly}
                className="h-8 w-full rounded-btn border border-border bg-base px-2 text-[11px] text-foreground outline-none focus:border-accent disabled:opacity-60"
              />
            </Field>

            <Field label="竞价强度 ≥ (%)" hint="竞价量 / 昨日全天成交量">
              <input
                type="number" step="0.1"
                value={form.rules.intensity_pct_min}
                onChange={e => patchRule('intensity_pct_min', Number(e.target.value))}
                disabled={readonly}
                className="h-8 w-full rounded-btn border border-border bg-base px-2 text-[11px] text-foreground outline-none focus:border-accent disabled:opacity-60"
              />
            </Field>

            <Field label="竞价强度 ≤ (%)" hint="留空 = 不限">
              <input
                type="number" step="0.1"
                value={form.rules.intensity_pct_max ?? ''}
                onChange={e => patchRule('intensity_pct_max', numOrNull(e.target.value))}
                disabled={readonly}
                placeholder="不限"
                className="h-8 w-full rounded-btn border border-border bg-base px-2 text-[11px] text-foreground outline-none focus:border-accent disabled:opacity-60"
              />
            </Field>

            <Field label="上市交易日 ≥" hint="近似: 最近 N+1 个交易日都有日K; 留空 = 不限">
              <input
                type="number" step="1"
                value={form.rules.min_listed_days ?? ''}
                onChange={e => patchRule('min_listed_days', numOrNull(e.target.value))}
                disabled={readonly}
                placeholder="不限"
                className="h-8 w-full rounded-btn border border-border bg-base px-2 text-[11px] text-foreground outline-none focus:border-accent disabled:opacity-60"
              />
            </Field>

            <div className="col-span-2">
              <span className="text-[10px] text-muted">板块 (不选 = 全部)</span>
              <div className="mt-1 flex flex-wrap gap-1.5">
                {BOARD_ORDER.map(b => {
                  const on = (form.rules.boards ?? []).includes(b)
                  return (
                    <button
                      key={b}
                      type="button"
                      onClick={() => !readonly && toggleBoard(b)}
                      className={cn(
                        'h-7 rounded-btn border px-2.5 text-[11px] transition-colors',
                        on ? 'border-accent/50 bg-accent/15 text-accent' : 'border-border text-muted hover:bg-elevated',
                        readonly && 'cursor-not-allowed opacity-60',
                      )}
                    >
                      {boards[b] ?? b}
                    </button>
                  )
                })}
              </div>
            </div>

            <div className="col-span-2 flex flex-wrap gap-4 pt-1">
              <Check label="排除 ST / 退市" checked={form.rules.exclude_st} disabled={readonly}
                onChange={v => patchRule('exclude_st', v)} />
              <Check label="昨日涨停" checked={form.rules.prev_day_limit_up} disabled={readonly}
                onChange={v => patchRule('prev_day_limit_up', v)} />
              <Check label="昨日首板" checked={form.rules.prev_day_first_board} disabled={readonly}
                onChange={v => patchRule('prev_day_first_board', v)} />
            </div>
          </div>

          {err && <p className="mt-3 text-[10px] text-danger">{err}</p>}

          <div className="mt-4 flex items-center gap-2">
            {!readonly && (
              <button
                onClick={save}
                disabled={busy}
                className="h-8 rounded-btn bg-accent px-3.5 text-[11px] font-medium text-white hover:bg-accent/90 disabled:opacity-60"
              >
                {busy ? '保存中…' : selectedId === 'new' ? '创建策略' : '保存修改'}
              </button>
            )}
            {readonly && (
              <button
                onClick={() => {
                  setForm(f => ({ ...f, name: `${f.name} 副本` }))
                  setSelectedId('new')
                  setErr('')
                }}
                className="h-8 rounded-btn border border-border px-3.5 text-[11px] text-foreground hover:bg-elevated"
              >
                另存为新策略
              </button>
            )}
            {current && !current.is_system && (
              <button
                onClick={remove}
                disabled={busy}
                className="h-8 rounded-btn border border-danger/30 px-3 text-[11px] text-danger hover:bg-danger/10 disabled:opacity-60"
              >
                删除
              </button>
            )}
            <span className="ml-auto text-[9px] text-muted">保存后立即对盘前风向标生效</span>
          </div>
        </div>
      </div>
    </Modal>
  )
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="text-[10px] text-muted">{label}</span>
      {children}
      {hint && <span className="mt-0.5 block text-[9px] text-muted/70">{hint}</span>}
    </label>
  )
}

function Check({ label, checked, disabled, onChange }: {
  label: string; checked: boolean; disabled?: boolean; onChange: (v: boolean) => void
}) {
  return (
    <label className={cn('flex items-center gap-1.5 text-[11px] text-foreground', disabled && 'opacity-60')}>
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={e => onChange(e.target.checked)}
        className="h-3.5 w-3.5 accent-accent"
      />
      {label}
    </label>
  )
}
