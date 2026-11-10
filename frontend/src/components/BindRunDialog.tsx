import { useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { motion, AnimatePresence } from 'framer-motion'
import { Loader2, X, Link2, CalendarClock, Check } from 'lucide-react'
import { api, type PaperAccountSummary } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { useDialogBackdrop } from '@/lib/useDialogBackdrop'

const FREQUENCIES = [
  { value: 'daily', label: '日频', desc: '每个交易日收盘后按最新信号调仓' },
  { value: 'weekly', label: '周频', desc: '每周首个交易日调仓' },
  { value: 'monthly', label: '月频', desc: '每月首个交易日调仓' },
] as const

/** 把某次回测 (策略 + 参数快照 + 频率) 绑定到模拟盘账户。
 *  绑定后每日收盘按快照重放信号、次日开盘成交, 与回测参数完全一致。 */
export function BindRunDialog({ runId, strategyName, onClose }: {
  runId: string
  strategyName?: string | null
  onClose: () => void
}) {
  const qc = useQueryClient()
  const backdrop = useDialogBackdrop(onClose)
  const [account, setAccount] = useState('')
  const [frequency, setFrequency] = useState('daily')
  const [submitting, setSubmitting] = useState(false)
  const [done, setDone] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const { data: accData, isLoading: accLoading } = useQuery({
    queryKey: QK.paperAccounts,
    queryFn: api.paperAccounts,
  })
  const accounts: PaperAccountSummary[] = accData?.accounts ?? []

  const submit = async () => {
    if (!account) return
    setSubmitting(true)
    setErrorMsg(null)
    try {
      await api.paperBoundRunSet({ run_id: runId, frequency }, account)
      setDone(true)
      qc.invalidateQueries({ queryKey: QK.paperAccounts })
    } catch (e) {
      setErrorMsg(String((e as Error).message || e))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <AnimatePresence>
      <div className="fixed inset-0 z-50 flex items-center justify-center">
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          className="absolute inset-0 bg-black/60 backdrop-blur-sm"
          {...backdrop}
        />
        <motion.div
          initial={{ opacity: 0, scale: 0.95, y: 12 }}
          animate={{ opacity: 1, scale: 1, y: 0 }}
          exit={{ opacity: 0, scale: 0.97, y: 8 }}
          transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
          className="relative w-[480px] max-h-[90vh] flex flex-col rounded-card border border-border bg-base shadow-2xl overflow-hidden"
        >
          <div className="flex items-center justify-between px-5 py-3 border-b border-border shrink-0">
            <div className="flex items-center gap-2">
              <Link2 className="h-4 w-4 text-accent" />
              <span className="text-sm font-medium text-foreground">绑定到模拟盘</span>
            </div>
            <button onClick={onClose} className="p-1 rounded text-secondary hover:text-foreground transition-colors">
              <X className="h-4 w-4" />
            </button>
          </div>

          {done ? (
            <div className="p-6 flex flex-col items-center gap-3 text-center">
              <span className="inline-flex h-10 w-10 items-center justify-center rounded-full bg-accent/15 text-accent">
                <Check className="h-5 w-5" />
              </span>
              <div className="text-sm font-medium text-foreground">绑定成功</div>
              <div className="text-xs text-secondary leading-relaxed">
                模拟盘将从下一个交易日开始按此回测的参数快照自动调仓
                （收盘后生成信号 → 次日开盘成交）。
              </div>
              <button
                onClick={onClose}
                className="mt-2 inline-flex h-8 items-center gap-1.5 rounded-btn bg-accent/15 px-3 text-xs font-medium text-accent hover:bg-accent/25 transition-colors"
              >
                完成
              </button>
            </div>
          ) : (
            <>
              <div className="px-5 py-3 space-y-4 overflow-y-auto">
                <div className="rounded-btn bg-accent/8 border border-accent/20 px-3 py-2 text-[11px] text-secondary leading-relaxed">
                  回测 <span className="text-foreground font-medium">{strategyName ?? runId}</span>
                  <span className="text-muted"> · {runId}</span><br />
                  绑定后模拟盘锁定本次回测的策略 + 参数快照, 按所选频率在实时行情上向前模拟, 不与其它账户/规则串扰。
                </div>

                <div className="space-y-1.5">
                  <div className="text-[11px] text-secondary font-medium">目标账户</div>
                  {accLoading ? (
                    <div className="flex items-center gap-2 text-xs text-muted py-1">
                      <Loader2 className="h-3.5 w-3.5 animate-spin" /> 加载账户…
                    </div>
                  ) : (
                    <select
                      value={account}
                      onChange={e => setAccount(e.target.value)}
                      className="w-full h-9 rounded-btn border border-border bg-surface px-2.5 text-xs text-foreground outline-none focus:border-accent/50"
                    >
                      <option value="">选择模拟盘账户…</option>
                      {accounts.map(a => (
                        <option key={a.id} value={a.id}>
                          {a.name || a.id}（{a.id}）
                        </option>
                      ))}
                    </select>
                  )}
                </div>

                <div className="space-y-1.5">
                  <div className="flex items-center gap-1.5 text-[11px] text-secondary font-medium">
                    <CalendarClock className="h-3.5 w-3.5" /> 调仓频率
                  </div>
                  <div className="grid grid-cols-3 gap-2">
                    {FREQUENCIES.map(f => (
                      <button
                        key={f.value}
                        type="button"
                        onClick={() => setFrequency(f.value)}
                        title={f.desc}
                        className={`rounded-btn border px-2 py-2 text-left transition-colors ${
                          frequency === f.value
                            ? 'border-accent/60 bg-accent/10 text-foreground'
                            : 'border-border bg-surface/60 text-secondary hover:border-accent/30'
                        }`}
                      >
                        <div className="text-xs font-medium">{f.label}</div>
                        <div className="mt-0.5 text-[10px] leading-snug text-muted">{f.desc}</div>
                      </button>
                    ))}
                  </div>
                </div>

                {errorMsg && (
                  <div className="rounded-btn border border-error/40 bg-error/10 px-3 py-2 text-[11px] text-error/90">
                    {errorMsg}
                  </div>
                )}
              </div>

              <div className="px-5 py-3 border-t border-border flex items-center justify-end gap-2 shrink-0">
                <button
                  onClick={onClose}
                  className="inline-flex h-8 items-center rounded-btn border border-border bg-surface px-3 text-xs text-secondary hover:text-foreground transition-colors"
                >
                  取消
                </button>
                <button
                  onClick={submit}
                  disabled={!account || submitting}
                  className="inline-flex h-8 items-center gap-1.5 rounded-btn bg-accent/15 px-3 text-xs font-medium text-accent hover:bg-accent/25 disabled:opacity-50 transition-colors"
                >
                  {submitting ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Link2 className="h-3.5 w-3.5" />}
                  {submitting ? '绑定中…' : '确认绑定'}
                </button>
              </div>
            </>
          )}
        </motion.div>
      </div>
    </AnimatePresence>
  )
}
