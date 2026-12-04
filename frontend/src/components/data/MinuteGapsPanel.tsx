import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, AlertTriangle, CheckCircle2, Loader2, RefreshCw, Wrench } from 'lucide-react'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { SectionTitle } from '@/components/data/SectionTitle'

const RANGES = [5, 10, 20] as const
const ISSUE_LIMIT = 40

function kindLabel(kind: string) {
  return kind === 'missing' ? '整日缺失' : '根数不足'
}

export function MinuteGapsPanel() {
  const [days, setDays] = useState<number>(10)
  const qc = useQueryClient()
  const gaps = useQuery({
    queryKey: QK.minuteGaps(days),
    queryFn: () => api.minuteGaps(days),
    staleTime: 60_000,
  })
  const fill = useMutation({
    mutationFn: () => api.minuteGapFill({ days }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: QK.minuteGaps(days) })
    },
  })
  const fillResult = fill.data

  const report = gaps.data
  const issues = report?.issues ?? []
  const shown = issues.slice(0, ISSUE_LIMIT)
  const badDays = useMemo(
    () => (report?.summary ?? []).filter(d => d.missing > 0 || d.short > 0).length,
    [report],
  )

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <SectionTitle icon={Activity}>分钟K完整性</SectionTitle>
        <div className="flex items-center gap-1.5">
          {RANGES.map(r => (
            <button
              key={r}
              type="button"
              onClick={() => setDays(r)}
              className={`rounded-md border px-2 py-1 text-[10px] transition-colors ${
                days === r
                  ? 'border-accent/50 bg-accent/10 text-accent'
                  : 'border-border bg-elevated/40 text-muted hover:text-foreground'
              }`}
            >
              近 {r} 天
            </button>
          ))}
          <button
            type="button"
            disabled={fill.isPending}
            onClick={() => fill.mutate()}
            className="inline-flex items-center gap-1.5 rounded-md border border-accent/40 bg-accent/10 px-2.5 py-1.5 text-[11px] text-accent transition-colors hover:bg-accent/15 disabled:opacity-50"
            title="用免费源回填近 3 天缺口（每天 16:45 也会自动跑一次）"
          >
            {fill.isPending
              ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
              : <Wrench className="h-3.5 w-3.5" />}
            {fill.isPending ? '补缺中…' : '立即补缺'}
          </button>
          <button
            type="button"
            disabled={gaps.isFetching}
            onClick={() => gaps.refetch()}
            className="inline-flex items-center gap-1.5 rounded-md border border-border bg-elevated/40 px-2.5 py-1.5 text-[11px] text-secondary transition-colors hover:text-foreground disabled:opacity-50"
            title="重新扫描本地分钟分区"
          >
            {gaps.isFetching
              ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
              : <RefreshCw className="h-3.5 w-3.5" />}
            重新体检
          </button>
        </div>
      </div>
      <p className="mt-1 text-[11px] text-muted">
        基准 240 根（09:31–11:30 + 13:01–15:00），少于 216 根记为“根数不足”；当天按已开盘分钟折算；停牌不计缺口。
      </p>
      <p className="mt-0.5 text-[10px] text-muted/80">
        只体检近窗口内有分钟数据的标的，避免把“分钟 K 本就只预热部分标的”误报成全市场缺失。
      </p>

      {fillResult && (
        <div className={`mt-2 rounded-md border px-2.5 py-1.5 text-[10px] ${
          fillResult.status === 'ok' && fillResult.failed === 0
            ? 'border-bear/30 bg-bear/10 text-bear'
            : 'border-warn/30 bg-warn/10 text-warn'
        }`}>
          补缺完成：计划 {fillResult.planned} 条（{fillResult.symbols} 只），落盘 {fillResult.filled} 条 / {fillResult.bars} 根
          {' · '}口径不符 {fillResult.basis_mismatch} 条
          {' · '}无源 {fillResult.skipped_no_source} 条
          {' · '}失败 {fillResult.failed} 条
          {' · '}剩余缺口 {fillResult.remaining_issues ?? '—'} 条
          {' · '}耗时 {fillResult.elapsed_s}s
        </div>
      )}
      {fill.isError && (
        <div className="mt-2 rounded-md border border-danger/30 bg-danger/10 px-2.5 py-1.5 text-[10px] text-danger">
          补缺失败：{String(fill.error)}
        </div>
      )}

      <div className="mt-3 rounded-card border border-border overflow-hidden">
        {gaps.isLoading ? (
          <div className="px-4 py-8 text-center text-xs text-muted">
            <Loader2 className="mx-auto mb-2 h-4 w-4 animate-spin" />扫描分钟分区…
          </div>
        ) : gaps.isError ? (
          <div className="px-4 py-6 text-xs text-danger">读取失败：{String(gaps.error)}</div>
        ) : !report || report.summary.length === 0 ? (
          <div className="px-4 py-8 text-center text-xs text-muted">
            窗口内没有分钟数据分区。先在“分钟同步”里拉一次，再回来看缺口。
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-3 border-b border-border bg-elevated/20 px-3 py-2 text-[10px] text-muted">
              <span>扫描 {report.days_scanned} 天</span>
              <span className={badDays > 0 ? 'text-warn' : 'text-bear'}>
                异常 {badDays} 天
              </span>
              <span>问题 {report.total_issues} 条{report.truncated ? '（仅展示前 40）' : ''}</span>
            </div>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[640px] border-collapse text-xs">
                <thead>
                  <tr className="border-b border-border bg-elevated/30 text-muted">
                    <th className="px-3 py-2 text-left font-medium">日期</th>
                    <th className="px-2 py-2 text-right font-medium">预期根数</th>
                    <th className="px-2 py-2 text-right font-medium">体检标的</th>
                    <th className="px-2 py-2 text-right font-medium">整日缺失</th>
                    <th className="px-2 py-2 text-right font-medium">根数不足</th>
                    <th className="px-2 py-2 text-right font-medium">覆盖率</th>
                    <th className="px-3 py-2 text-right font-medium">中位根数</th>
                  </tr>
                </thead>
                <tbody>
                  {report.summary.map(d => {
                    const bad = d.missing > 0 || d.short > 0
                    return (
                      <tr key={d.date} className="border-b border-border/60 last:border-0">
                        <td className="px-3 py-1.5">
                          <span className="inline-flex items-center gap-1.5">
                            {bad
                              ? <AlertTriangle className="h-3 w-3 text-warn" />
                              : <CheckCircle2 className="h-3 w-3 text-bear" />}
                            {d.date}
                          </span>
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-secondary">{d.expected_bars}</td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-secondary">{d.universe}</td>
                        <td className={`px-2 py-1.5 text-right tabular-nums ${d.missing > 0 ? 'text-danger' : 'text-muted'}`}>
                          {d.missing}
                        </td>
                        <td className={`px-2 py-1.5 text-right tabular-nums ${d.short > 0 ? 'text-warn' : 'text-muted'}`}>
                          {d.short}
                        </td>
                        <td className="px-2 py-1.5 text-right tabular-nums text-secondary">
                          {d.coverage_pct == null ? '—' : `${d.coverage_pct}%`}
                        </td>
                        <td className="px-3 py-1.5 text-right tabular-nums text-secondary">{d.median_bars}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
            {shown.length > 0 && (
              <div className="border-t border-border px-3 py-2">
                <div className="mb-1.5 text-[10px] text-muted">问题明细</div>
                <div className="flex flex-wrap gap-1.5">
                  {shown.map(i => (
                    <span
                      key={`${i.date}-${i.symbol}`}
                      className={`inline-flex items-center gap-1 rounded border px-1.5 py-0.5 text-[10px] tabular-nums ${
                        i.kind === 'missing'
                          ? 'border-danger/30 bg-danger/10 text-danger'
                          : 'border-warn/30 bg-warn/10 text-warn'
                      }`}
                      title={`${i.date} ${i.symbol} · ${kindLabel(i.kind)} · ${i.bars}/${i.expected} 根`}
                    >
                      {i.date.slice(5)} {i.symbol} · {i.bars}/{i.expected}
                    </span>
                  ))}
                </div>
                {report.total_issues > shown.length && (
                  <div className="mt-1.5 text-[10px] text-muted">
                    还有 {report.total_issues - shown.length} 条未展示，可用接口按天拉取完整清单。
                  </div>
                )}
              </div>
            )}
          </>
        )}
      </div>
      <p className="mt-1.5 text-[10px] text-muted/80">
        修复：点「立即补缺」用免费源回填近 3 天缺口（每天 16:45 也会自动跑一次）；也可在下方「分钟同步」按标的重拉，重拉后重新体检即可看到覆盖恢复。
      </p>
    </div>
  )
}
