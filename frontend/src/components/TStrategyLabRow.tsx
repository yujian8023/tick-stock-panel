import { useQuery } from '@tanstack/react-query'
import { FlaskConical, Info } from 'lucide-react'
import { api, type TStrategyLabItem } from '@/lib/api'
import { cn } from '@/lib/cn'

/**
 * 做T策略族回测推荐（P1-1）。
 *
 * 16 套策略在「底仓 + T 仓」约束下逐日回放（A 股 T+1：先卖后买），
 * 输出该票所属画像桶内历史最优的 2 套，附日均净收益 / 胜率 / 轮次 / 最大回撤。
 * 覆盖度取决于本地分钟分区（内置免费源仅近 5 交易日），日期数不足时标「低置信」。
 */

const BUCKET_LABEL: Record<string, string> = {
  low_vol: '低波动',
  mean_revert: '均值回归',
  trend: '单边趋势',
  mixed: '混合',
}

function bpsText(v: number): string {
  const sign = v > 0 ? '+' : ''
  return `${sign}${v.toFixed(1)}bp`
}

function Row({ item, rank }: { item: TStrategyLabItem; rank: number }) {
  const good = item.avg_pnl_bps > 0
  return (
    <span className="flex items-center gap-1.5 whitespace-nowrap" title={`${item.name}：${item.days} 日 ${item.rounds} 轮`}>
      <span className="text-muted">#{rank}</span>
      <span className="text-foreground/90">{item.name}</span>
      <span className={cn('font-mono', good ? 'text-emerald-500' : 'text-muted-foreground')}>
        {bpsText(item.avg_pnl_bps)}
      </span>
      <span className="text-[10px] text-muted">
        胜率 {(item.win_rate * 100).toFixed(0)}% · {item.rounds} 轮
        {item.max_dd_pct < 0 && ` · 回撤 ${(item.max_dd_pct * 100).toFixed(2)}%`}
      </span>
    </span>
  )
}

export function TStrategyLabRow({ symbol, className }: { symbol: string; className?: string }) {
  const { data } = useQuery({
    queryKey: ['t-strategy-lab', symbol],
    queryFn: () => api.intradayTStrategyLab(symbol),
    staleTime: 10 * 60 * 1000,
    retry: false,
  })

  const sym = data?.symbol
  if (!data?.ok || !sym?.available || !sym.top?.length) return null

  const cov = data.coverage
  const low = cov?.low_confidence
  const bucket = sym.bucket ? (BUCKET_LABEL[sym.bucket] ?? sym.bucket) : '—'

  return (
    <div
      className={cn(
        'mb-2 rounded-btn border border-border bg-surface/80 px-2.5 py-1.5 text-[11px] leading-relaxed',
        className,
      )}
    >
      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
        <span className="flex items-center gap-1 text-muted">
          <FlaskConical className="h-3 w-3" />
          做T策略回测
        </span>
        <span className="rounded border border-border bg-elevated/60 px-1.5 py-0.5 text-[10px]">
          {bucket}
        </span>
        {sym.top.map((t, i) => (
          <Row key={t.strategy} item={t} rank={i + 1} />
        ))}
        <span className="ml-auto flex items-center gap-1 text-[10px] text-muted">
          {low && <Info className="h-3 w-3 text-warning" />}
          {cov ? `${cov.dates} 日 × ${cov.symbols} 票` : '样本不足'}
          {low && <span className="text-warning">低置信</span>}
        </span>
      </div>
      {low && (
        <div className="mt-0.5 text-[10.5px] text-muted">
          分钟样本仅 {cov?.dates} 个交易日（免费源上限 5 日），收益差值为相对排序参考，不构成投资建议。
        </div>
      )}
    </div>
  )
}
