import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, AlertTriangle, CheckCircle2, Clock3, HelpCircle, Loader2, MinusCircle, RefreshCw, XCircle } from 'lucide-react'
import { api, type DataQualityDay, type DataQualityEntry, type DataQualityStatus } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { SectionTitle } from '@/components/data/SectionTitle'

const FALLBACK_DATASETS = [
  { key: 'stock_daily', label: '股票日K' },
  { key: 'stock_enriched', label: '股票指标' },
  { key: 'index_daily', label: '指数日K' },
  { key: 'index_enriched', label: '指数指标' },
  { key: 'etf_daily', label: 'ETF日K' },
  { key: 'etf_enriched', label: 'ETF指标' },
]

const STATUS_META: Record<DataQualityStatus, {
  label: string
  dot: string
  text: string
  bg: string
  icon: typeof CheckCircle2
}> = {
  ok:       { label: '完整',   dot: 'bg-bear',           text: 'text-bear',          bg: 'bg-bear/10 border-bear/25',          icon: CheckCircle2 },
  partial:  { label: '不完整', dot: 'bg-warn',           text: 'text-warn',          bg: 'bg-warn/10 border-warn/25',          icon: AlertTriangle },
  failed:   { label: '失败',   dot: 'bg-danger',         text: 'text-danger',        bg: 'bg-danger/10 border-danger/25',      icon: XCircle },
  empty:    { label: '空',     dot: 'bg-muted',          text: 'text-muted',         bg: 'bg-muted/10 border-border',          icon: MinusCircle },
  unknown:  { label: '未知',   dot: 'bg-muted',          text: 'text-muted',         bg: 'bg-muted/10 border-border',          icon: HelpCircle },
  skipped:  { label: '未启用', dot: 'bg-muted',          text: 'text-muted',         bg: 'bg-muted/10 border-border',          icon: MinusCircle },
}

function fmtDate(date: string) {
  const d = new Date(`${date}T00:00:00`)
  if (Number.isNaN(d.getTime())) return date
  const week = ['日', '一', '二', '三', '四', '五', '六'][d.getDay()]
  return `${date.slice(5)} 周${week}`
}

function fmtTime(iso: string | null | undefined) {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  return d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function fmtSize(bytes: number | null | undefined) {
  if (bytes == null) return '—'
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`
}

function StatusPill({ status, size = 'sm' }: { status: DataQualityStatus; size?: 'sm' | 'md' }) {
  const meta = STATUS_META[status] ?? STATUS_META.unknown
  const Icon = meta.icon
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border ${meta.bg} ${meta.text} ${
      size === 'md' ? 'px-2.5 py-1 text-xs' : 'px-1.5 py-0.5 text-[10px]'
    }`}>
      <Icon className={size === 'md' ? 'h-3.5 w-3.5' : 'h-3 w-3'} />
      {meta.label}
    </span>
  )
}

function Cell({ entry, onClick, selected }: {
  entry: DataQualityEntry | undefined
  onClick: () => void
  selected: boolean
}) {
  const status = entry?.status ?? 'unknown'
  const meta = STATUS_META[status] ?? STATUS_META.unknown
  const missing = entry?.missing_count ?? 0
  return (
    <button
      type="button"
      onClick={onClick}
      className={`w-full rounded-md border px-1.5 py-1.5 text-left transition-colors hover:border-accent/40 ${
        selected ? 'border-accent/60 bg-accent/8' : 'border-transparent'
      }`}
      title={entry?.note || '点击查看明细'}
    >
      <span className="flex items-center gap-1">
        <span className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} />
        <span className={`text-[10px] font-medium ${meta.text}`}>{meta.label}</span>
        {entry?.stale && <span className="text-[9px] text-warn">旧</span>}
      </span>
      <span className="mt-0.5 block font-mono text-[10px] text-muted">
        {entry ? `${entry.actual_count}/${entry.expected_count}` : '—'}
        {missing > 0 && <span className="text-warn"> · 缺{missing}</span>}
      </span>
      <span className="mt-0.5 block font-mono text-[9px] text-muted/80">
        {entry?.updated_at ? `更新 ${fmtTime(entry.updated_at)}` : '更新 —'}
      </span>
    </button>
  )
}

function Detail({ day, datasetKey, entry, isRunning, onRetry }: {
  day: DataQualityDay
  datasetKey: string
  entry: DataQualityEntry | undefined
  isRunning: boolean
  onRetry: (date: string) => void
}) {
  const datasetLabel = entry?.label ?? FALLBACK_DATASETS.find(d => d.key === datasetKey)?.label ?? datasetKey
  const status = entry?.status ?? 'unknown'
  const retry = entry?.retry
  const canRetry = !!entry && (status === 'failed' || status === 'partial' || !!entry.stale)

  if (!entry) {
    return (
      <div className="rounded-card border border-border bg-elevated/30 p-4 text-xs text-muted">
        {day.date} · {datasetLabel}：尚未生成质量台账。点右上角“重新扫描”可回填最近交易日。
      </div>
    )
  }

  return (
    <div className="rounded-card border border-border bg-elevated/30 p-4 space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium text-foreground">{day.date} · {datasetLabel}</span>
            <StatusPill status={status} size="md" />
            {entry.stale && <span className="text-[11px] text-warn">本次抓取失败，展示上次确认数据</span>}
          </div>
          <div className="mt-1 text-[11px] text-muted">
            来源 <span className="font-mono text-secondary">{entry.source || '—'}</span>
            {' · '}数据更新 {fmtTime(entry.updated_at)}
            {' · '}台账记录 {fmtTime(entry.fetched_at)}
            {entry.last_ok_at && entry.last_ok_at !== entry.fetched_at && (
              <span> · 上次确认 {fmtTime(entry.last_ok_at)}</span>
            )}
          </div>
        </div>
        <button
          type="button"
          disabled={isRunning || !canRetry}
          onClick={() => onRetry(day.date)}
          className="inline-flex items-center gap-1.5 rounded-md border border-accent/30 bg-accent/10 px-2.5 py-1.5 text-xs text-accent transition-colors hover:bg-accent/15 disabled:cursor-not-allowed disabled:opacity-40"
          title={canRetry ? '从该日起补拉并重算指标' : '当前状态无需重试'}
        >
          <RefreshCw className="h-3.5 w-3.5" />
          立即重试该日
        </button>
      </div>

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {[
          ['应有', entry.expected_count],
          ['实际', entry.actual_count],
          ['缺失', entry.missing_count],
          ['多出', entry.extra_count],
        ].map(([label, value]) => (
          <div key={label} className="rounded-md border border-border/70 bg-background/40 px-2.5 py-2">
            <div className="text-[10px] uppercase tracking-wider text-muted">{label}</div>
            <div className={`mt-0.5 font-mono text-sm ${label === '缺失' && Number(value) > 0 ? 'text-warn' : 'text-foreground'}`}>
              {value as number}
            </div>
          </div>
        ))}
      </div>

      {entry.note && (
        <div className="text-[11px] text-secondary">
          <span className="text-muted">说明：</span>{entry.note}
        </div>
      )}
      {entry.stage_error && (
        <div className="rounded-md border border-danger/20 bg-danger/8 px-2.5 py-1.5 text-[11px] text-danger">
          阶段错误：{entry.stage_error}
        </div>
      )}

      <div className="space-y-1.5">
        <div className="flex flex-wrap items-center justify-between gap-1 text-[11px]">
          <span className="text-muted">缺失标的{entry.missing_truncated ? `（仅展示前 ${entry.missing_symbols.length} 只）` : ''}</span>
          <span className="font-mono text-muted">raw: {entry.raw_path ?? '—'} · {fmtSize(entry.raw_size)}</span>
        </div>
        {entry.missing_symbols.length ? (
          <div className="flex max-h-24 flex-wrap gap-1 overflow-y-auto rounded-md border border-border/60 bg-background/40 p-2">
            {entry.missing_symbols.map(sym => (
              <span key={sym} className="rounded bg-warn/10 px-1.5 py-0.5 font-mono text-[10px] text-warn">{sym}</span>
            ))}
          </div>
        ) : (
          <div className="text-[11px] text-muted">无缺失标的。</div>
        )}
        {entry.missing_truncated && (
          <div className="text-[10px] text-muted">缺失清单已截断，完整缺口可由同日分区与预期池复算。</div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-border/60 pt-2 text-[11px] text-muted">
        <span>
          重试：<span className={retry?.status === 'pending' ? 'text-warn' : retry?.status === 'exhausted' ? 'text-danger' : 'text-secondary'}>
            {retry?.status === 'pending' ? '待重试' : retry?.status === 'exhausted' ? '已耗尽' : '无需'}
          </span>
          {retry?.attempts ? ` · 连续 ${retry.attempts}/${3} 次` : ''}
          {retry?.next_retry_at ? ` · 下次 ${fmtTime(retry.next_retry_at)}` : ''}
        </span>
        {entry.raw_sha256 && (
          <span className="font-mono">sha256: {entry.raw_sha256.slice(0, 12)}…</span>
        )}
      </div>
    </div>
  )
}

export function DataHealthPanel({ isRunning, onRetry }: {
  isRunning: boolean
  onRetry: (date: string) => void
}) {
  const qc = useQueryClient()
  const [selected, setSelected] = useState<{ date: string; key: string } | null>(null)

  const quality = useQuery({
    queryKey: QK.dataQuality,
    queryFn: () => api.dataQuality(10),
    refetchInterval: isRunning ? 5_000 : 30_000,
    staleTime: 15_000,
  })

  const scan = useMutation({
    mutationFn: () => api.scanDataQuality(10),
    onSuccess: (data) => {
      qc.setQueryData(QK.dataQuality, data)
      qc.invalidateQueries({ queryKey: QK.dataQuality })
    },
  })

  const datasets = quality.data?.dataset_order?.length ? quality.data.dataset_order : FALLBACK_DATASETS
  const days = quality.data?.days ?? []
  const summary = quality.data?.summary
  const pending = quality.data?.pending_retries ?? []

  const selectedEntry = useMemo(() => {
    if (!selected) return undefined
    const day = days.find(d => d.date === selected.date)
    return day?.datasets?.[selected.key]
  }, [days, selected])

  const selectedDay = selected ? days.find(d => d.date === selected.date) : undefined

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SectionTitle icon={Activity}>数据健康</SectionTitle>
        <div className="flex items-center gap-2">
          {summary && (
            <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted">
              <span className="inline-flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-bear" />完整 {summary.ok}</span>
              <span className="inline-flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-warn" />不完整 {summary.partial}</span>
              <span className="inline-flex items-center gap-1"><span className="h-1.5 w-1.5 rounded-full bg-danger" />失败 {summary.failed}</span>
              {summary.pending_retry > 0 && <span className="text-warn">待重试 {summary.pending_retry}</span>}
            </div>
          )}
          <button
            type="button"
            disabled={scan.isPending}
            onClick={() => scan.mutate()}
            className="inline-flex items-center gap-1.5 rounded-md border border-border bg-elevated/40 px-2.5 py-1.5 text-[11px] text-secondary transition-colors hover:text-foreground disabled:opacity-50"
            title="按当前分区回填最近 10 个交易日的 manifest，不触发拉取"
          >
            {scan.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
            重新扫描
          </button>
        </div>
      </div>
      <p className="mt-1 text-[11px] text-muted">
        最近 10 个交易日 · 盘后管道自动写入 · 失败/空返回不会覆盖已确认的完整日
      </p>
      <p className="mt-0.5 text-[10px] text-muted/80">
        日期为数据所属交易日；单元格下方是各数据集分区实际落盘时间，按管道阶段分别更新，可能不同。
      </p>

      <div className="mt-3 rounded-card border border-border overflow-hidden">
        {quality.isLoading ? (
          <div className="px-4 py-8 text-center text-xs text-muted">
            <Loader2 className="mx-auto mb-2 h-4 w-4 animate-spin" />读取质量台账…
          </div>
        ) : quality.isError ? (
          <div className="px-4 py-6 text-xs text-danger">读取失败：{String(quality.error)}</div>
        ) : days.length === 0 ? (
          <div className="px-4 py-8 text-center text-xs text-muted">
            暂无质量台账。点“重新扫描”按最近分区回填，或先跑一次盘后同步。
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[760px] border-collapse text-xs">
              <thead>
                <tr className="border-b border-border bg-elevated/30 text-muted">
                  <th className="px-3 py-2 text-left font-medium">日期</th>
                  {datasets.map(ds => (
                    <th key={ds.key} className="px-1 py-2 text-center font-medium">{ds.label}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {days.map(day => (
                  <tr key={day.date} className="border-b border-border/50 last:border-0 hover:bg-elevated/20">
                    <td className="px-3 py-1.5 align-top">
                      <div className="font-mono text-[11px] text-foreground">{fmtDate(day.date)}</div>
                      {!day.manifest_exists && <div className="text-[9px] text-muted">无台账</div>}
                    </td>
                    {datasets.map(ds => {
                      const entry = day.datasets?.[ds.key]
                      const sel = selected?.date === day.date && selected?.key === ds.key
                      return (
                        <td key={ds.key} className="px-0.5 py-1 align-top">
                          <Cell
                            entry={entry}
                            selected={sel}
                            onClick={() => setSelected(sel ? null : { date: day.date, key: ds.key })}
                          />
                        </td>
                      )
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {selectedDay && (
        <div className="mt-3">
          <Detail
            day={selectedDay}
            datasetKey={selected!.key}
            entry={selectedEntry}
            isRunning={isRunning || scan.isPending}
            onRetry={onRetry}
          />
        </div>
      )}

      {pending.length > 0 && (
        <div className="mt-3 rounded-card border border-warn/20 bg-warn/5 p-3">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-warn">
            <Clock3 className="h-3.5 w-3.5" /> 缺口重试队列 · {pending.length}
          </div>
          <div className="mt-2 space-y-1">
            {pending.slice(0, 5).map(item => (
              <button
                key={`${item.date}-${item.dataset}`}
                type="button"
                onClick={() => setSelected({ date: item.date, key: item.dataset })}
                className="flex w-full flex-wrap items-center gap-x-2 gap-y-0.5 rounded px-1.5 py-1 text-left text-[10px] text-secondary hover:bg-warn/10"
              >
                <span className="font-mono text-foreground">{item.date}</span>
                <span>{item.label}</span>
                <span className={item.status === 'failed' ? 'text-danger' : 'text-warn'}>{item.status}</span>
                <span className="text-muted">连续 {item.attempts}/3 次</span>
                {item.missing_count > 0 && <span className="text-warn">缺 {item.missing_count}</span>}
                {item.last_error && <span className="min-w-0 truncate text-muted">{item.last_error}</span>}
              </button>
            ))}
          </div>
          <div className="mt-1.5 text-[10px] text-muted">
            下次盘后管道会把最近 5 天内到期的缺口并入拉取起点；更早的缺口请用上方“立即重试该日”。
          </div>
        </div>
      )}

      {scan.isError && (
        <div className="mt-2 text-[11px] text-danger">扫描失败：{String(scan.error)}</div>
      )}
    </div>
  )
}
