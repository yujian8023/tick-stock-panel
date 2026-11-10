import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Save } from 'lucide-react'
import { api, type TSignalPrefsState } from '@/lib/api'
import { toast } from '@/components/Toast'

const STYLE_OPTIONS: { value: TSignalPrefsState['t_signal_style']; label: string; hint: string }[] = [
  { value: 'conservative', label: '保守', hint: '阈值 ×1.2，右侧确认开，信号更少更稳' },
  { value: 'standard', label: '标准', hint: '阈值 ×1.0，右侧确认开（默认）' },
  { value: 'aggressive', label: '激进', hint: '阈值 ×0.8，关闭右侧确认，到位即触发' },
]

export function SettingsTradingPanel({ highlight: _ }: { highlight?: string } = {}) {
  const qc = useQueryClient()
  const { data: prefs } = useQuery({
    queryKey: ['t-signals-prefs'],
    queryFn: api.tSignalsPrefs,
    staleTime: 30_000,
  })

  const [style, setStyle] = useState<TSignalPrefsState['t_signal_style']>('standard')
  const [basePct, setBasePct] = useState(2.0)
  const [rightConfirm, setRightConfirm] = useState(true)
  const [cooldownMin, setCooldownMin] = useState(15)
  const [maxPerDay, setMaxPerDay] = useState(8)
  const [openFilter, setOpenFilter] = useState(true)
  const [tailFilter, setTailFilter] = useState(true)

  // 后端数据到位后回填本地草稿
  useEffect(() => {
    if (!prefs) return
    setStyle(prefs.t_signal_style ?? 'standard')
    setBasePct(prefs.t_signal_base_pct ?? 2.0)
    setRightConfirm(prefs.t_signal_right_confirm ?? true)
    setCooldownMin(prefs.t_signal_cooldown_min ?? 15)
    setMaxPerDay(prefs.t_signal_max_per_day ?? 8)
    setOpenFilter(prefs.t_signal_open_filter ?? true)
    setTailFilter(prefs.t_signal_tail_filter ?? true)
  }, [prefs])

  const save = useMutation({
    mutationFn: () =>
      api.updateTSignalsPrefs({
        t_signal_style: style,
        t_signal_base_pct: basePct,
        // 激进风格强制关闭右侧确认 (与 UI 禁用一致)
        t_signal_right_confirm: style === 'aggressive' ? false : rightConfirm,
        t_signal_cooldown_min: cooldownMin,
        t_signal_max_per_day: maxPerDay,
        t_signal_open_filter: openFilter,
        t_signal_tail_filter: tailFilter,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['t-signals-prefs'] })
      qc.invalidateQueries({ queryKey: ['t-signals'] })
      toast('做T参数已保存', 'success')
    },
    onError: () => toast('保存失败，请重试', 'error'),
  })

  const num = (v: string, d: number) => {
    const n = Number(v)
    return Number.isFinite(n) ? n : d
  }

  const currentStyle = STYLE_OPTIONS.find((s) => s.value === style)

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-medium text-foreground">做T分时信号 (A档)</h2>
          <p className="text-xs text-muted mt-1">
            分时图叠加做T买卖点提示：B红买点 / S蓝卖点。动态阈值 = 基准 × 波动系数 × 大盘系数 × 竞价系数 × 量比系数
          </p>
        </div>
        <button
          onClick={() => save.mutate()}
          disabled={save.isPending}
          className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-btn bg-accent/90 text-white text-xs font-medium hover:bg-accent transition-colors duration-150 disabled:opacity-60"
        >
          <Save className="h-3.5 w-3.5" />
          {save.isPending ? '保存中…' : '保存'}
        </button>
      </div>

      {/* 风格预设 */}
      <div className="rounded-card bg-elevated/60 p-4 space-y-2.5">
        <div className="text-xs font-medium text-secondary">风格预设</div>
        <div className="grid grid-cols-3 gap-2">
          {STYLE_OPTIONS.map((opt) => (
            <button
              key={opt.value}
              onClick={() => setStyle(opt.value)}
              className={`rounded-btn border px-3 py-2 text-xs text-left transition-colors duration-150 ${
                style === opt.value
                  ? 'border-accent bg-accent/10 text-foreground'
                  : 'border-border text-secondary hover:border-accent/50'
              }`}
            >
              <div className="font-medium">{opt.label}</div>
              <div className="text-[11px] text-muted mt-0.5">{opt.hint}</div>
            </button>
          ))}
        </div>
        {currentStyle && <div className="text-[11px] text-muted">{currentStyle.hint}</div>}
      </div>

      {/* 右侧确认 */}
      <div className="rounded-card bg-elevated/60 p-4 space-y-2.5">
        <div className="text-xs font-medium text-secondary">右侧确认</div>
        <label className="flex items-center justify-between cursor-pointer">
          <div>
            <div className="text-xs text-foreground">买T跌破低吸区 → 站回均价才触发；卖T升破高抛区 → 回落跌破均价才触发</div>
            <div className="text-[11px] text-muted mt-0.5">激进风格会自动关闭右侧确认</div>
          </div>
          <input
            type="checkbox"
            checked={rightConfirm}
            disabled={style === 'aggressive'}
            onChange={(e) => setRightConfirm(e.target.checked)}
            className="h-4 w-4 accent-[#4C8DFF] disabled:opacity-50"
          />
        </label>
      </div>

      {/* 基础参数 */}
      <div className="rounded-card bg-elevated/60 p-4 space-y-3">
        <div className="text-xs font-medium text-secondary">基础参数</div>
        <div className="grid grid-cols-3 gap-3">
          <div>
            <div className="text-[11px] text-muted mb-1">基准阈值 (%)</div>
            <input
              type="number"
              step={0.1}
              min={0.5}
              max={8}
              value={basePct}
              onChange={(e) => setBasePct(num(e.target.value, 2.0))}
              className="w-full rounded-btn bg-elevated border border-border px-2.5 py-1.5 text-xs text-foreground focus:border-accent outline-none"
            />
          </div>
          <div>
            <div className="text-[11px] text-muted mb-1">同方向冷却 (分钟)</div>
            <input
              type="number"
              step={1}
              min={0}
              max={240}
              value={cooldownMin}
              onChange={(e) => setCooldownMin(num(e.target.value, 15))}
              className="w-full rounded-btn bg-elevated border border-border px-2.5 py-1.5 text-xs text-foreground focus:border-accent outline-none"
            />
          </div>
          <div>
            <div className="text-[11px] text-muted mb-1">单日信号上限</div>
            <input
              type="number"
              step={1}
              min={1}
              max={30}
              value={maxPerDay}
              onChange={(e) => setMaxPerDay(num(e.target.value, 8))}
              className="w-full rounded-btn bg-elevated border border-border px-2.5 py-1.5 text-xs text-foreground focus:border-accent outline-none"
            />
          </div>
        </div>
      </div>

      {/* 防误判过滤 */}
      <div className="rounded-card bg-elevated/60 p-4 space-y-2.5">
        <div className="text-xs font-medium text-secondary">防误判过滤</div>
        <label className="flex items-center justify-between cursor-pointer py-1">
          <span className="text-xs text-foreground">开盘 09:30-09:35 不触发</span>
          <input
            type="checkbox"
            checked={openFilter}
            onChange={(e) => setOpenFilter(e.target.checked)}
            className="h-4 w-4 accent-[#4C8DFF]"
          />
        </label>
        <label className="flex items-center justify-between cursor-pointer py-1">
          <span className="text-xs text-foreground">尾盘 14:45 后不触发新信号</span>
          <input
            type="checkbox"
            checked={tailFilter}
            onChange={(e) => setTailFilter(e.target.checked)}
            className="h-4 w-4 accent-[#4C8DFF]"
          />
        </label>
        <div className="text-[11px] text-muted pt-1">免费用户不限制信号数；ST / 退市股不产生做T信号</div>
      </div>
    </div>
  )
}
