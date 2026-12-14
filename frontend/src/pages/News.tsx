import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { RefreshCw, ExternalLink, Search, Radio, Newspaper, FileText } from 'lucide-react'
import { PageHeader } from '@/components/PageHeader'
import { EmptyState } from '@/components/EmptyState'
import { ErrorState } from '@/components/ErrorState'
import { api, type NewsItem, type NewsPayload } from '@/lib/api'
import { setPageContext } from '@/custom/assistant/store'

type Tab = 'flash' | 'stock'

/** 来源配色: 快讯源用固定色区分, 个股/公告复用中性色 */
const SOURCE_TONE: Record<string, string> = {
  东财7x24: 'text-accent border-accent/40 bg-accent/10',
  财联社: 'text-rose-400 border-rose-400/40 bg-rose-400/10',
  新浪7x24: 'text-sky-400 border-sky-400/40 bg-sky-400/10',
  同花顺: 'text-amber-400 border-amber-400/40 bg-amber-400/10',
  东财公告: 'text-emerald-400 border-emerald-400/40 bg-emerald-400/10',
}

function toneOf(source: string) {
  return SOURCE_TONE[source] || 'text-secondary border-border bg-elevated'
}

/** '2026-11-17 22:05:08' -> '11-17 22:05' */
function shortTime(t: string) {
  if (!t) return ''
  return t.length >= 16 ? `${t.slice(5, 10)} ${t.slice(11, 16)}` : t
}

function SourceChips({ payload }: { payload?: NewsPayload }) {
  if (!payload?.sources?.length) return null
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
      {payload.sources.map((s) => (
        <span key={s.name} className="inline-flex items-center gap-1.5">
          <span
            className={`inline-block h-1.5 w-1.5 rounded-full ${s.ok ? 'bg-emerald-500' : 'bg-rose-500'}`}
          />
          {s.name}
          <span className="text-secondary">
            {s.ok ? `${s.count} 条 · ${s.elapsed_ms}ms` : s.error || '不可用'}
          </span>
        </span>
      ))}
    </div>
  )
}

function NewsRow({ item }: { item: NewsItem }) {
  const important = item.level === 'A' || item.level === 'B'
  const body = (
    <>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span
              className={`shrink-0 rounded border px-1.5 py-0.5 text-[11px] leading-4 ${toneOf(item.source)}`}
            >
              {item.source}
            </span>
            {important && (
              <span className="shrink-0 rounded border border-rose-400/40 bg-rose-400/10 px-1.5 py-0.5 text-[11px] leading-4 text-rose-400">
                重点
              </span>
            )}
            <span
              className="text-sm leading-5 text-foreground"
              style={{
                display: '-webkit-box',
                WebkitLineClamp: 2,
                WebkitBoxOrient: 'vertical',
                overflow: 'hidden',
              }}
            >
              {item.title}
            </span>
          </div>
          {item.kind !== 'announcement' && item.content && item.content !== item.title && (
            <p
              className="mt-1 text-[13px] leading-5 text-secondary"
              style={{
                display: '-webkit-box',
                WebkitLineClamp: 2,
                WebkitBoxOrient: 'vertical',
                overflow: 'hidden',
              }}
            >
              {item.content}
            </p>
          )}
          {item.kind !== 'announcement' && !!item.symbols?.length && (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {item.symbols.map((s) => (
                <span
                  key={`${s.symbol}-${s.name}`}
                  className="rounded border border-border bg-elevated px-1.5 py-0.5 text-[11px] text-secondary"
                >
                  {s.name ? `${s.name} ${s.symbol}` : s.symbol}
                </span>
              ))}
            </div>
          )}
        </div>
        <div className="shrink-0 text-right">
          <div className="font-mono text-xs text-muted">{shortTime(item.time)}</div>
          {item.url && <ExternalLink className="ml-auto mt-1 h-3.5 w-3.5 text-muted" />}
        </div>
      </div>
    </>
  )
  if (item.url) {
    return (
      <a
        href={item.url}
        target="_blank"
        rel="noreferrer"
        className="block px-4 py-2.5 transition-colors hover:bg-elevated/60"
      >
        {body}
      </a>
    )
  }
  return <div className="px-4 py-2.5">{body}</div>
}

function NewsList({ payload, loading, error, onRetry }: {
  payload?: NewsPayload
  loading?: boolean
  error?: unknown
  onRetry?: () => void
}) {
  if (error) {
    return <ErrorState hint="公开资讯接口无 SLA，可稍后重试" retrying={loading} onRetry={onRetry} />
  }
  if (!payload) {
    return <div className="px-4 py-16 text-center text-sm text-muted">加载中…</div>
  }
  if (!payload.items?.length) {
    return <EmptyState title="暂无内容" hint="该时段没有抓到数据，或对应源暂时不可用" />
  }
  return (
    <div className="divide-y divide-border">
      {payload.items.map((it) => (
        <NewsRow key={it.id} item={it} />
      ))}
    </div>
  )
}

export function News() {
  const [tab, setTab] = useState<Tab>('flash')
  const [limit, setLimit] = useState(60)
  const [input, setInput] = useState('')
  const [symbol, setSymbol] = useState('')

  const flashQ = useQuery({
    queryKey: ['news-flash', limit],
    queryFn: () => api.newsFlash({ limit }),
    staleTime: 30_000,
    refetchOnWindowFocus: false,
    enabled: tab === 'flash',
  })

  const stockQ = useQuery({
    queryKey: ['news-stock', symbol],
    queryFn: () => api.newsStock(symbol, 20),
    staleTime: 60_000,
    enabled: tab === 'stock' && !!symbol,
  })

  const annQ = useQuery({
    queryKey: ['news-ann', symbol],
    queryFn: () => api.newsAnnouncements(symbol, 20),
    staleTime: 300_000,
    enabled: tab === 'stock' && !!symbol,
  })

  const submit = () => {
    const v = input.trim()
    if (!v) return
    setSymbol(v)
  }

  // 给 AI 助手提供当前分区、查询标的与各列表规模；正文仍由工具现查，避免上下文膨胀。
  const flashSucceeded = flashQ.data?.sources?.filter((s) => s.ok).length ?? 0
  useEffect(() => {
    setPageContext({
      page: '消息面',
      route: '/news',
      page_data: {
        tab,
        limit,
        symbol: symbol || null,
        flash_count: flashQ.data?.items?.length ?? 0,
        flash_sources_ok: flashSucceeded,
        flash_sources_total: flashQ.data?.sources?.length ?? 0,
        stock_news_count: stockQ.data?.items?.length ?? 0,
        announcement_count: annQ.data?.items?.length ?? 0,
        fetched_at: flashQ.data?.fetched_at || stockQ.data?.fetched_at || annQ.data?.fetched_at || null,
      },
    }, '/news')
  }, [tab, limit, symbol, flashQ.data?.items?.length, flashSucceeded, flashQ.data?.sources?.length, stockQ.data?.items?.length, annQ.data?.items?.length, flashQ.data?.fetched_at, stockQ.data?.fetched_at, annQ.data?.fetched_at])

  return (
    <div className="flex h-full flex-col">
      <PageHeader
        title="消息面"
        subtitle="市场快讯 / 个股新闻 / 公告 · 公开源聚合，缓存 30 秒"
        right={
          <div className="flex items-center gap-2">
            <div className="flex overflow-hidden rounded border border-border">
              <button
                onClick={() => setTab('flash')}
                className={`px-3 py-1.5 text-xs ${tab === 'flash' ? 'bg-accent text-white' : 'bg-surface text-secondary hover:bg-elevated'}`}
              >
                市场快讯
              </button>
              <button
                onClick={() => setTab('stock')}
                className={`px-3 py-1.5 text-xs ${tab === 'stock' ? 'bg-accent text-white' : 'bg-surface text-secondary hover:bg-elevated'}`}
              >
                个股查询
              </button>
            </div>
            {tab === 'flash' && (
              <button
                onClick={() => flashQ.refetch()}
                disabled={flashQ.isFetching}
                className="inline-flex items-center gap-1 rounded border border-border bg-surface px-2.5 py-1.5 text-xs text-secondary hover:bg-elevated disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${flashQ.isFetching ? 'animate-spin' : ''}`} />
                刷新
              </button>
            )}
          </div>
        }
      />

      {tab === 'flash' && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="flex items-center justify-between gap-4 border-b border-border px-5 py-2">
            <SourceChips payload={flashQ.data} />
            <div className="flex items-center gap-2 text-xs text-muted">
              <span>条数</span>
              {[30, 60, 120].map((n) => (
                <button
                  key={n}
                  onClick={() => setLimit(n)}
                  className={`rounded px-2 py-0.5 ${limit === n ? 'bg-accent text-white' : 'hover:bg-elevated'}`}
                >
                  {n}
                </button>
              ))}
              <span className="ml-2 inline-flex items-center gap-1">
                <Radio className="h-3.5 w-3.5" />
                {flashQ.data?.fetched_at?.slice(11, 19) || '—'} 抓取
              </span>
            </div>
          </div>
          <div className="min-h-0 flex-1 overflow-auto px-3 py-3">
            <div className="rounded-lg border border-border bg-surface">
              <NewsList
                payload={flashQ.data}
                loading={flashQ.isFetching}
                error={flashQ.error}
                onRetry={() => flashQ.refetch()}
              />
            </div>
          </div>
        </div>
      )}

      {tab === 'stock' && (
        <div className="flex min-h-0 flex-1 flex-col">
          <div className="flex items-center gap-2 border-b border-border px-5 py-2.5">
            <div className="flex items-center gap-1.5 rounded border border-border bg-surface px-2.5 py-1.5">
              <Search className="h-3.5 w-3.5 text-muted" />
              <input
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') submit()
                }}
                placeholder="代码或名称，如 600881 / 600881.SH"
                className="w-52 bg-transparent text-sm text-foreground outline-none placeholder:text-muted"
              />
            </div>
            <button
              onClick={submit}
              className="rounded bg-accent px-3 py-1.5 text-xs text-white hover:opacity-90"
            >
              查询
            </button>
            <span className="text-xs text-muted">当前: {symbol}</span>
          </div>

          {!symbol ? (
            <div className="flex min-h-0 flex-1 items-center justify-center">
              <EmptyState
                icon={Newspaper}
                title="输入股票代码查询"
                hint="会同时拉取东财个股新闻与交易所披露口径的公告，两个口径分开列出"
              />
            </div>
          ) : (
            <div className="min-h-0 flex-1 overflow-auto px-3 py-3">
              <div className="grid gap-3 lg:grid-cols-2">
                <div className="flex flex-col rounded-lg border border-border bg-surface">
                  <div className="flex items-center justify-between border-b border-border px-4 py-2">
                    <span className="inline-flex items-center gap-1.5 text-sm text-foreground">
                      <Newspaper className="h-4 w-4 text-muted" />
                      个股新闻
                    </span>
                    <SourceChips payload={stockQ.data} />
                  </div>
                  <NewsList
                    payload={stockQ.data}
                    loading={stockQ.isFetching}
                    error={stockQ.error}
                    onRetry={() => stockQ.refetch()}
                  />
                </div>
                <div className="flex flex-col rounded-lg border border-border bg-surface">
                  <div className="flex items-center justify-between border-b border-border px-4 py-2">
                    <span className="inline-flex items-center gap-1.5 text-sm text-foreground">
                      <FileText className="h-4 w-4 text-muted" />
                      公告
                    </span>
                    <SourceChips payload={annQ.data} />
                  </div>
                  <NewsList
                    payload={annQ.data}
                    loading={annQ.isFetching}
                    error={annQ.error}
                    onRetry={() => annQ.refetch()}
                  />
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
