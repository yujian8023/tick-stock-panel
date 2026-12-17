import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ArrowRight, Layers3 } from 'lucide-react'
import { PageHeader } from '@/components/PageHeader'
import { api, type IndustryChainEvidenceCounts } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'

const EVIDENCE_TEXT: Record<keyof IndustryChainEvidenceCounts, string> = {
  solid: '真料',
  pending: '待验',
  concept: '概念',
  reference: '参考',
}

const EVIDENCE_BAR: Record<keyof IndustryChainEvidenceCounts, string> = {
  solid: 'bg-bull',
  pending: 'bg-amber-500',
  concept: 'bg-muted-foreground/50',
  reference: 'bg-border',
}

const STATUS_TEXT: Record<string, string> = {
  ready_for_service: '可研究',
  draft: '草稿',
  planned: '规划中',
}

// 已确认要研究、但主数据还没接进来的链（只做占位，不编数据）
const PLANNED = [
  { chain_id: 'ai_compute', name: 'AI 算力', note: '算力芯片、存储、先进封装、PCB、光模块、电源、液冷、设备材料、大模型' },
  { chain_id: 'power', name: '全球电力', note: '发电、输配电、用电、储能，AI 数据中心自建电源是主线' },
  { chain_id: 'biotech', name: '生物 / 脑机', note: 'AI 药研、基因与 RNA、神经设备、长寿' },
]

function EvidenceBar({ counts }: { counts: IndustryChainEvidenceCounts }) {
  const total = Object.values(counts).reduce((a, b) => a + b, 0) || 1
  return (
    <div className="flex h-1.5 w-full overflow-hidden rounded bg-surface">
      {(Object.keys(counts) as (keyof IndustryChainEvidenceCounts)[]).map((k) =>
        counts[k] > 0 ? (
          <div key={k} className={cn(EVIDENCE_BAR[k])} style={{ width: `${(counts[k] / total) * 100}%` }} />
        ) : null,
      )}
    </div>
  )
}

export function IndustryChainList() {
  const chains = useQuery({
    queryKey: QK.industryChainChains(),
    queryFn: () => api.industryChainChains(),
    staleTime: 120_000,
  })

  return (
    <div className="flex h-full flex-col">
      <PageHeader title="产业研究" subtitle="一条链一个工作台：环节人工定义、公司挂证据、行情自动刷新" />
      <div className="flex-1 space-y-4 overflow-auto px-5 py-4">
        <section className="space-y-2">
          <h2 className="text-sm font-medium">已接入</h2>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {chains.data?.items.map((c) => (
              <Link
                key={c.chain_id}
                to={`/industry-chain/${c.chain_id}`}
                className="group rounded-lg border border-border bg-panel p-3 transition hover:border-accent/50"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <Layers3 className="h-3.5 w-3.5 text-muted" />
                      <span className="truncate text-sm font-medium">{c.name}</span>
                    </div>
                    <div className="mt-0.5 text-[10px] text-muted">
                      {c.chain_id} · v{c.version ?? '—'} · 数据日 {c.updated_at ?? '—'}
                    </div>
                  </div>
                  <span className="shrink-0 rounded border border-border px-1.5 py-0.5 text-[10px] text-muted">
                    {STATUS_TEXT[c.status ?? ''] ?? c.status ?? '—'}
                  </span>
                </div>

                <div className="mt-2 grid grid-cols-3 gap-1 text-center text-[11px]">
                  <div>
                    <div className="font-medium tabular-nums">{c.node_count}</div>
                    <div className="text-[9px] text-muted">环节</div>
                  </div>
                  <div>
                    <div className="font-medium tabular-nums">{c.company_count}</div>
                    <div className="text-[9px] text-muted">去重标的</div>
                  </div>
                  <div>
                    <div className="font-medium tabular-nums">
                      {c.quoted_count}/{c.record_count}
                    </div>
                    <div className="text-[9px] text-muted">有行情/记录</div>
                  </div>
                </div>

                <div className="mt-2">
                  <EvidenceBar counts={c.evidence_counts} />
                  <div className="mt-1 flex flex-wrap items-center gap-x-2 text-[10px] text-muted">
                    {(Object.keys(c.evidence_counts) as (keyof IndustryChainEvidenceCounts)[]).map((k) => (
                      <span key={k}>
                        {EVIDENCE_TEXT[k]} {c.evidence_counts[k]}
                      </span>
                    ))}
                    <span className="ml-auto text-bull">真料 {Math.round(c.solid_ratio * 100)}%</span>
                  </div>
                </div>

                <div className="mt-2 flex items-center gap-1 text-[10px] text-muted group-hover:text-accent">
                  进入看板
                  <ArrowRight className="h-3 w-3" />
                </div>
              </Link>
            ))}
            {chains.isLoading && <div className="text-xs text-muted">加载中…</div>}
            {chains.isError && <div className="text-xs text-bear">链库加载失败</div>}
          </div>
        </section>

        <section className="space-y-2">
          <h2 className="text-sm font-medium">规划中</h2>
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
            {PLANNED.filter((p) => !(chains.data?.items ?? []).some((c) => c.chain_id === p.chain_id)).map((p) => (
              <div key={p.name} className="rounded-lg border border-dashed border-border bg-panel/40 p-3">
                <div className="flex items-center justify-between">
                  <span className="text-sm text-foreground/80">{p.name}</span>
                  <span className="rounded border border-border px-1.5 py-0.5 text-[10px] text-muted">规划中</span>
                </div>
                <p className="mt-1 text-[11px] leading-relaxed text-muted">{p.note}</p>
              </div>
            ))}
          </div>
          <p className="text-[10px] leading-relaxed text-muted">
            规划中的链只在主数据接入后才出现公司池；结构说明见 docs/industry-chain-module-ia.md。
          </p>
        </section>
      </div>
    </div>
  )
}
