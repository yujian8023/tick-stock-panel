// 后端 API 客户端 — 全项目统一入口
//
// Dev: Vite 按启动脚本解析出的 BACKEND_HOST/BACKEND_PORT 代理 /api
// Prod:同源(FastAPI 托管前端 dist)

import { toast } from '@/components/Toast'

const BASE = ''

type RequestOptions = RequestInit & {
  /** 为 true 时不弹错误 toast（由调用方自行汇总提示，如多图串行队列） */
  quiet?: boolean
  /** 请求超时毫秒数; null 关闭。默认 30s — 后端依赖 polars, 偶发挂起时无超时
   *  会占满浏览器同源连接池, 拖垮整页所有请求 (表现为全部排队"已停止")。 */
  timeoutMs?: number | null
}

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/**
 * 把浏览器 fetch 抛出的裸网络错误文案翻译成可操作的提示。
 * 各浏览器文案不同: Chrome "Failed to fetch" / Safari "network error" / "Load failed"。
 * 典型根因: 后端等 AI 首包期间流式连接被代理/网关按空闲超时切断, 或 AI 服务繁忙。
 */
export function friendlyStreamError(message: string | undefined | null): string {
  if (!message) return ''
  if (/failed to fetch|network error|load failed|networkerror/i.test(message)) {
    return '网络连接中断: 通常是 AI 服务繁忙, 或代理/网关超时切断了长连接, 请重试'
  }
  return message
}

const DEFAULT_REQUEST_TIMEOUT_MS = 30_000
/** 同步计算型接口 (回测/筛选等) 的放宽超时: 合法耗时可能远超轮询类接口。 */
const COMPUTE_REQUEST_TIMEOUT_MS = 300_000
/** 扩展数据拉取类长请求: 跟随后端配置的单次超时 (timeoutSeconds, 默认 30s) + 10s 解析/写盘缓冲。
 *  浏览器端 fetch 默认 30s abort 会先于后端超时触发, 大响应接口 (如全量集合竞价
 *  /day, 后端超时 120s) 必须把这层同步放宽。 */
const extPullTimeoutMs = (timeoutSeconds?: number) => (timeoutSeconds ?? 30) * 1000 + 10_000

async function request<T>(path: string, init?: RequestOptions): Promise<T> {
  const { quiet, timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS, ...fetchInit } = init ?? {}
  const isFormData = fetchInit.body instanceof FormData
  const headers: Record<string, string> = {}
  if (!isFormData) headers['Content-Type'] = 'application/json'
  // 合并调用方传入的 headers (此前会被整体覆盖丢弃)
  Object.assign(headers, fetchInit.headers as Record<string, string> | undefined)
  // 自带 signal 的调用方 (上传/串行队列) 由其自行控制中止; 其余走默认超时。
  const ctl = timeoutMs == null || fetchInit.signal ? undefined : new AbortController()
  const timeoutSeconds = Math.round((timeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS) / 1000)
  let timer: number | undefined
  if (ctl && timeoutMs != null) timer = window.setTimeout(() => ctl.abort(), timeoutMs)
  let res: Response
  try {
    res = await fetch(`${BASE}${path}`, {
      ...fetchInit,
      headers,
      ...(ctl ? { signal: ctl.signal } : {}),
    })
  } catch (err) {
    if (ctl && err instanceof DOMException && err.name === 'AbortError') {
      const msg = `请求超时（${timeoutSeconds}s）· ${path.split('?')[0]}`
      if (!quiet) toast(msg, 'error')
      throw new ApiError(msg, 0)
    }
    throw err
  } finally {
    if (timer !== undefined) window.clearTimeout(timer)
  }
  if (!res.ok) {
    let detail = ''
    try {
      const j = JSON.parse(await res.text())
      const raw = j.detail ?? j.message ?? ''
      if (Array.isArray(raw)) {
        // FastAPI 422 校验错误: [{type, loc, msg, input}, ...] → 取 msg 拼接
        detail = raw.map((e: any) => e?.msg || String(e)).join('; ')
      } else if (typeof raw === 'string') {
        detail = raw
      } else if (raw && typeof raw === 'object') {
        detail = JSON.stringify(raw)
      }
    } catch { /* ignore */ }
    const msg = detail || `${res.status} ${res.statusText}`
    // 401 (未登录/会话过期) 不弹 toast — 由全局认证拦截器统一跳登录页, 避免刷屏
    if (res.status !== 401 && !quiet) toast(msg, 'error')
    throw new ApiError(msg, res.status)
  }
  return res.json() as Promise<T>
}

// ===== Capabilities =====
export interface CapabilityLimits {
  rpm: number | null
  batch: number | null
  subscribe: number | null
}

export interface CapabilitiesResponse {
  label: string
  capabilities: Record<string, CapabilityLimits>
}

// ===== Financials =====
export interface FinancialStatus {
  available: boolean
  tables: Record<string, { rows: number; symbols: number }>
  last_sync: Record<string, string>
  /** 服务端是否正在同步(手动触发)——驱动"同步中"UI 并防重复点击 */
  syncing?: boolean
}

export interface FinancialMetricRecord {
  symbol?: string
  period_end: string
  announce_date?: string | null
  eps_basic?: number | null
  eps_diluted?: number | null
  bps?: number | null
  ocfps?: number | null
  roe?: number | null
  roe_diluted?: number | null
  roa?: number | null
  gross_margin?: number | null
  net_margin?: number | null
  debt_to_asset_ratio?: number | null
  revenue_yoy?: number | null
  net_income_yoy?: number | null
  operating_cash_to_revenue?: number | null
  inventory_turnover?: number | null
  [key: string]: any
}

export interface FinancialIncomeRecord {
  symbol?: string
  period_end: string
  announce_date?: string | null
  revenue?: number | null
  operating_cost?: number | null
  operating_profit?: number | null
  total_profit?: number | null
  net_income?: number | null
  net_income_attributable?: number | null
  basic_eps?: number | null
  diluted_eps?: number | null
  [key: string]: any
}

export interface FinancialBalanceSheetRecord {
  symbol?: string
  period_end: string
  announce_date?: string | null
  total_assets?: number | null
  total_current_assets?: number | null
  cash_and_equivalents?: number | null
  total_liabilities?: number | null
  total_equity?: number | null
  equity_attributable?: number | null
  [key: string]: any
}

export interface FinancialCashFlowRecord {
  symbol?: string
  period_end: string
  announce_date?: string | null
  net_operating_cash_flow?: number | null
  net_investing_cash_flow?: number | null
  net_financing_cash_flow?: number | null
  capex?: number | null
  net_cash_change?: number | null
  [key: string]: any
}

export interface FinancialSharesRecord {
  symbol?: string
  period_end: string
  announce_date?: string | null
  total_shares?: number | null
  float_shares?: number | null
  [key: string]: any
}

export interface FinancialHolderRecord {
  symbol?: string
  board: 'total' | 'float'
  period_end: string
  rank: number
  holder_name: string
  holder_type?: string | null
  shares?: number | null
  ratio?: number | null
  change_text?: string | null
  change_ratio?: number | null
  market_cap?: number | null
  notice_date?: string | null
  [key: string]: any
}

/** 财务质量红旗预筛结果 */
export type RedflagLevel = 'low' | 'medium' | 'high' | 'loss' | 'unknown'

export interface FinancialRedflag {
  id: string
  name: string
  level: 'high' | 'medium' | 'low'
  value: number | null
  threshold: string
  period: string | null
  evidence: string
  basis: string
}

export interface FinancialRedflags {
  symbol: string
  as_of: string | null
  score: number | null
  level: RedflagLevel
  flags: FinancialRedflag[]
  data_gaps: string[]
  disclaimer: string
}

/** AI 财务分析历史报告 */
export interface AiFinancialReport {
  id: string
  symbol: string
  name: string
  focus: string
  content: string
  periods?: number
  summary?: string
  created_at: string
}

// ===== 个股分析 =====
export type LevelType = 'sr' | 'pivot' | 'extreme' | 'boll' | 'keltner_s' | 'keltner_m' | 'keltner_l' | 'atr_stop' | 'gap' | 'fib' | 'round'

export interface PriceLevel {
  value: number
  label: string
  type: LevelType
  side: 'resistance' | 'support' | 'neutral'
  strength?: 'strong' | 'medium' | 'weak'
  /** 档位(仅 pivot 有):0=P, 1=R1/S1, 2=R2/S2, 3=R3/S3。前端按"显示到第几档"过滤。 */
  rank?: number
}

/** 带状曲线指标(布林带/Keltner/ATR)的每日时间序列,与 dates 对齐。 */
export interface LevelSeries {
  boll?: { upper: (number | null)[]; lower: (number | null)[]; mid?: (number | null)[] }
  keltner_s?: { upper: (number | null)[]; lower: (number | null)[] }
  keltner_m?: { upper: (number | null)[]; lower: (number | null)[] }
  keltner_l?: { upper: (number | null)[]; lower: (number | null)[] }
  atr?: { stop_loss: (number | null)[]; take_profit: (number | null)[] }
}

export interface StockLevels {
  levels: Record<LevelType, PriceLevel[]>
  close: number | null
  summary: string
  symbol: string
  /** dates 与 series 对齐;前端按自身 rows 的日期映射,缺失填 null */
  dates?: string[]
  series?: LevelSeries
}

export interface AiStockReport {
  id: string
  symbol: string
  name: string
  focus: string
  content: string
  summary?: string
  close?: number | null
  levels?: Record<LevelType, PriceLevel[]>
  created_at: string
}

// ===== Kline =====
export interface MinuteKlineRow {
  datetime: string
  /** 分钟开盘价; 部分数据源(stock-sdk 历史日)无真实分钟 open, 为 null */
  open: number | null
  high: number
  low: number
  close: number
  volume: number
  amount: number | null
}

export interface MinuteKlineSession {
  date: string
  prev_close: number | null
  rows: MinuteKlineRow[]
}

// ===== 做T分时信号 (A档) =====
export interface TSignalRow {
  time: string
  side: 'buy' | 'sell'
  price: number
  reason: string
  coefficients: Record<string, number | string>
}

export interface TSignalCoefficients {
  style?: string
  base_pct?: number
  volatility_coef?: number
  market_coef?: number
  auction_coef_buy?: number
  auction_coef_sell?: number
  volume_ratio_coef?: number
  buy_threshold_pct?: number
  sell_threshold_pct?: number
}

export interface TSignalDataStatus {
  /** 本次计算用到的分钟K条数 */
  minute_bars: number
  /** 最后一根分钟K日期时间（YYYY-MM-DD HH:MM:SS，中国时区） */
  last_bar_at?: string | null
  /** 同上，仅 HH:MM */
  last_bar_time?: string | null
  /** 是否盘中实时拉取（false = 读本地分区，可能滞后） */
  live_fetch: boolean
  /** 无数据原因：st_or_delisted / no_minute_data / repo_unavailable */
  stale_reason?: string | null
  /** 行情服务是否开启 */
  quote_enabled: boolean
  quote_running?: boolean
  /** 行情源模式，如 tickflow / plugin / none */
  quote_mode?: string | null
  /** 距今最后一次成功取数的时间（毫秒） */
  quote_age_ms?: number | null
  /** 当前是否连续竞价时段 */
  is_trading_hours: boolean
  market_phase?: string | null
}

export interface TFitStrategy {
  id: string
  name: string
  fit: number
}

export interface TFitProfile {
  symbol: string
  date: string
  days: number
  insufficient?: boolean
  reason?: string
  score?: number
  grade?: 'good' | 'fair' | 'poor'
  verdict?: string
  profile?: 'mean_revert' | 'trend' | 'mixed'
  profile_label?: string
  metrics?: {
    ac1: number
    er: number
    vol_bps: number
    avg_range_pct: number
    days: number
    bars: number
  }
  score_parts?: Record<string, number>
  data_as_of?: string | null
  stale_days?: number
  suggest?: { grid_pct: number; threshold_pct: number }
  strategies?: TFitStrategy[]
  notes?: string[]
  disclaimer?: string
  /** 样本不足且已触发后台补齐时返回 (打开即补齐); 不触发时缺省 */
  backfill?: {
    status: 'queued' | 'cooldown' | 'busy' | 'unsupported'
    message: string
  }
}

export type TStrategyBucket = 'low_vol' | 'mean_revert' | 'trend' | 'mixed'

export interface TStrategyLabItem {
  strategy: string
  name: string
  family: 'revert' | 'momentum'
  days: number
  rounds: number
  win_rate: number
  avg_pnl_bps: number
  avg_cost: number
  max_dd_pct: number
}

export interface TStrategyLabResponse {
  ok: boolean
  reason?: string
  asset_type?: 'stock' | 'etf'
  coverage?: {
    symbols: number
    dates: number
    dates_covered: string[]
    days_per_symbol: Record<string, number>
    low_confidence: boolean
  }
  constraints?: { base_notional: number; step_notional: number; max_rounds: number; t1: boolean }
  cost?: Record<string, number>
  buckets?: Record<string, { symbols: string[]; symbol_days: number; profile_avg: Record<string, number> }>
  matrix?: Record<
    string,
    Record<string, TStrategyLabItem & { signals: number; blocked_t1: number; dates: number; confidence: string }>
  >
  symbol?: {
    symbol: string
    available: boolean
    reason?: string
    bucket?: TStrategyBucket
    profile?: Record<string, number>
    top?: TStrategyLabItem[]
    peer?: Record<string, unknown>
  }
}

export type SectorStage = 'seed' | 'ignite' | 'accel' | 'climax' | 'ebb'

export interface SectorLifecycleEvent {
  date: string
  type: string
  label: string
}

export interface SectorLifecycleRow {
  sector: string
  stage: SectorStage
  stage_label: string
  days_in_stage: number
  date: string
  metrics: {
    avg_pct: number | null
    r3: number | null
    r5: number | null
    vol_ratio: number | null
    limit_ups: number
    count: number
    amount: number | null
    ma20_gap_pct: number | null
  }
  events: SectorLifecycleEvent[]
}

export interface SectorLifecycle {
  date: string
  kind: 'concept' | 'industry'
  rows: SectorLifecycleRow[]
  stats: Record<string, number>
  note?: string
  total?: number
}

export interface TSignalResponse {
  symbol: string
  date: string
  signals: TSignalRow[]
  coefficients: TSignalCoefficients
  fit?: TFitProfile
  data_status?: TSignalDataStatus
}

export interface TSignalPrefsState {
  t_signal_style: 'conservative' | 'standard' | 'aggressive'
  t_signal_base_pct: number
  t_signal_right_confirm: boolean
  t_signal_cooldown_min: number
  t_signal_max_per_day: number
  t_signal_open_filter: boolean
  t_signal_tail_filter: boolean
}

export interface PriceLimitInfo {
  rate: number
  limit_up: number | null
  limit_down: number | null
  /** 注册制新股上市初期无涨跌幅窗口内为 true: 不画涨跌停带, y 轴按实际数据自适应 */
  no_limit?: boolean
  source: 'rule' | 'instrument'
}

export interface KlineRow {
  symbol?: string
  date: string
  open: number
  high: number
  low: number
  close: number
  volume?: number
  change_pct?: number
  ma5?: number | null
  ma20?: number | null
  ma60?: number | null
  macd_dif?: number | null
  macd_dea?: number | null
  macd_hist?: number | null
  rsi_14?: number | null
  vol_ratio_5d?: number | null
  [key: string]: any
}

export interface KlineDailyResponse {
  symbol: string
  name?: string
  stock_info?: { name?: string; total_shares?: number; float_shares?: number; ext?: Record<string, unknown> }
  rows: KlineRow[]
  source?: string
}

export interface KlineDailyLatestResponse {
  symbol: string
  row: KlineRow | null
  source: 'live' | 'none'
}

// ===== 缠论 (阶段3) =====
export interface ChanFx { dt: string; type: string; price: number }
export interface ChanBi { a_dt: string; a_price: number; b_dt: string; b_price: number; direction: string }
export interface ChanZs { start: string; end: string; zg: number; zd: number }
export interface ChanSeriesResponse {
  symbol: string
  end_date: string
  dates: string[]
  fx: ChanFx[]
  /** 兼容字段：confirmed + pending 的并集 */
  bi: ChanBi[]
  zs: ChanZs[]
  /** 已确认结构（来自只增不改的确认库，画实线） */
  confirmed?: { bi: ChanBi[]; zs: ChanZs[] }
  /** 进行中结构（确认锚点之后，画虚线） */
  pending?: { bi: ChanBi[]; zs: ChanZs[] }
 /** 该标的是否已有确认记录；false 时全量按已确认展示 */
  confirmed_available?: boolean
  /** 确认库最后一笔终点，pending 的起点 */
  anchor_dt?: string | null
  /** pending 首笔与锚点之间是否断裂（重绘导致） */
  gap?: boolean
  snapshot?: Record<string, unknown> | null
}

// ===== Watchlist =====
export interface WatchlistEntry {
  symbol: string
  added_at: string
  note?: string
  name?: string | null
  /** 所属分组 id 列表 (同一标的可属于多个分组; 空数组=未分组) */
  group_ids?: string[]
}

export type WatchlistGroupColor =
  | 'sky'
  | 'blue'
  | 'indigo'
  | 'violet'
  | 'fuchsia'
  | 'rose'
  | 'orange'
  | 'amber'
  | 'lime'
  | 'emerald'
  | 'teal'
  | 'cyan'

export interface WatchlistGroup {
  id: string
  name: string
  color: WatchlistGroupColor
}

export interface WatchlistImportCandidate {
  code: string
  symbol: string | null
  name: string | null
  matched: boolean
  already_in_watchlist: boolean
}

export interface WatchlistImportResult {
  provider: string
  codes: string[]
  candidates: WatchlistImportCandidate[]
  matched_count: number
  unmatched_count: number
}

export interface Quote {
  symbol: string
  price?: number
  pct?: number
  close?: number
  change_pct?: number
  [key: string]: any
}

export interface IndexInstrument {
  symbol: string
  name?: string | null
  code?: string | null
  asset_type?: 'index'
  [key: string]: any
}

export interface IndexQuote {
  symbol: string
  name?: string | null
  last_price?: number | null
  close?: number | null
  prev_close?: number | null
  change_pct?: number | null
  change_amount?: number | null
  open?: number | null
  high?: number | null
  low?: number | null
  volume?: number | null
  amount?: number | null
  timestamp?: number | null
  [key: string]: any
}

export interface IndexMarketProfileBin {
  price_low: number
  price_high: number
  mid: number
  tpo: number
  in_va: boolean
  is_poc: boolean
}

export interface IndexMarketProfile {
  symbol: string
  days: number
  source: '30m' | 'daily_approx' | 'none' | string
  bin_size?: number
  poc?: number
  vah?: number
  val?: number
  last_close?: number
  position?: 'above' | 'inside' | 'below'
  total_tpo?: number
  value_area_pct?: number
  session_count?: number
  bar_count?: number
  as_of?: string
  start?: string
  bins: IndexMarketProfileBin[]
  bins_note?: string
}

// ===== Screener =====
export interface ScreenerStrategy {
  id: string
  name: string
  description: string
  source?: string
  /** 支持的周期, 如 ['1d'] / ['1m'] (分钟策略) */
  timeframes?: string[]
}

export interface StrategyLoadError {
  file: string
  error: string
}

export interface ScreenerResult {
  as_of: string
  strategy: string | null
  rows: any[]
  total: number
  elapsed_ms: number
}

export interface ScreenerResultSummary {
  total: number
  as_of: string
  /** 渐进式 run_all 写入的计算时间戳 (Unix ms); 监控实时叠加等来源无此字段 */
  computed_at?: number | null
}

export interface ScreenerCachedSummary {
  as_of: string | null
  results: Record<string, ScreenerResultSummary>
  today_ever_counts: Record<string, number>
  updated_at: number | null
}

/** run_all 渐进式返回: 快策略已算完, 慢策略后台继续算 */
export interface ScreenerRunAllSummary {
  as_of: string | null
  results: Record<string, ScreenerResultSummary>
  /** 尚未算完的策略 (后台继续, 逐个写入缓存) */
  pending?: string[]
  /** 全部算完时为 true */
  complete?: boolean
  /** 后台执行出错时的错误信息 (部分结果仍会返回) */
  error?: string | null
  /** 本次执行起点 (Unix ms, 后端时钟), 用于判断缓存结果是否属于本轮 */
  started_at?: number | null
}

export interface ScreenerCachedResult {
  result: ScreenerResult | null
  today_ever_rows: Record<string, any> | null
  strategy_ids_by_symbol: Record<string, string[]>
  updated_at: number | null
}

export interface MarketSnapshotRow {
  symbol: string
  name?: string | null
  close?: number | null
  change_pct?: number | null
  amount?: number | null
  volume?: number | null
  turnover_rate?: number | null
  vol_ratio_5d?: number | null
  total_shares?: number | null
  float_shares?: number | null
  market_cap?: number | null
  float_market_cap?: number | null
  consecutive_limit_ups?: number | null
  [key: string]: any
}

export interface OverviewDimensionRankItem {
  name: string
  count: number
  avg_pct: number
  up_count: number
  down_count: number
  amount: number
  /** 该维度组首个命中的扩展字段 "configId.field" (成分股弹窗直连; 无扩展源时缺失) */
  source_field?: string | null
  leader?: {
    symbol?: string | null
    name?: string | null
    change_pct?: number | null
  } | null
}

export interface OverviewMarket {
  as_of: string | null
  quote_status: {
    enabled?: boolean
    running?: boolean
    quote_age_ms?: number | null
    is_trading_hours?: boolean
    [key: string]: any
  }
  indices: IndexQuote[]
  breadth: {
    total: number
    up: number
    down: number
    flat: number
    up_pct: number
    down_pct: number
    avg_pct?: number | null
    median_pct?: number | null
    strong_up?: number
    strong_down?: number
  }
  amount: { total: number; avg: number }
  boards: { board: string; count: number; up: number; down: number; up_pct: number; amount: number }[]
  limit: { limit_up: number; broken: number; failed: number; limit_down: number; max_boards: number; seal_rate?: number; tiers: { boards: number; count: number; stocks?: { symbol: string; name?: string; amount?: number }[] }[]; sealed_ready?: boolean; fake_up?: number; fake_down?: number }
  distribution: { label: string; count: number; pct: number }[]
  trend: { above_ma5: number; above_ma20: number; above_ma60: number; above_ma5_pct: number; above_ma20_pct: number; above_ma60_pct: number; new_high: number; new_low: number }
  activity: { avg_turnover: number; high_turnover: number; high_vol_ratio: number; vol_ratio: number }
  radar: { key: string; label: string; value: number }[]
  emotion: { score: number; label: string }
  top_gainers: MarketSnapshotRow[]
  top_losers: MarketSnapshotRow[]
  turnover_leaders: MarketSnapshotRow[]
  active_leaders: MarketSnapshotRow[]
  concept_rank: { leading: OverviewDimensionRankItem[]; lagging: OverviewDimensionRankItem[] }
  industry_rank: { leading: OverviewDimensionRankItem[]; lagging: OverviewDimensionRankItem[] }
}

// ===== 概念涨幅轮动矩阵 =====
// dates: 日期字符串列表(最新在最前); columns: {日期: [[概念名, 涨幅小数], ...]} 每列各自降序
export interface RpsRotationData {
  dates: string[]
  columns: Record<string, [string, number][]>
  concept_count: number
}

// ===== 市场环境(Regime) =====
export type RegimeState = 'strong' | 'lean_strong' | 'range' | 'lean_weak' | 'weak'

export const REGIME_STATE_LABELS: Record<RegimeState, string> = {
  strong: '强势',
  lean_strong: '偏强',
  range: '震荡',
  lean_weak: '偏弱',
  weak: '弱势',
}

export const REGIME_STATE_COLORS: Record<RegimeState, string> = {
  strong: '#ef4444',      // 红(强)
  lean_strong: '#f97316', // 橙
  range: '#6b7280',       // 灰
  lean_weak: '#3b82f6',   // 蓝
  weak: '#10b981',        // 绿(弱)
}

export interface RegimeRow {
  date: string
  state: RegimeState
  score: number
  // 本行计算时间(YYYY-MM-DD HH:MM:SS, 重算后才有; 旧数据为 null)
  computed_at?: string | null
  limit_up: number
  limit_down: number
  broken_limit: number
  max_consecutive: number
  seal_rate: number
  up_count: number
  down_count: number
  up_ratio: number
  index_pct: number
  above_ma20_pct: number
  total_amount: number
  avg_turnover: number
  // 4 个子维度分(0-100, 重算后才有; 旧数据可能缺) — 综合分的加权来源
  avg_pct?: number
  median_pct?: number
  strong_up_pct?: number
  strong_down_pct?: number
  profit_score?: number
  speculation_score?: number
  resilience_score?: number
  trend_score?: number
  // 情绪周期阶段与梯队指标(重算后才有; 旧数据可能缺)
  phase?: MarketPhase | null
  first_board?: number | null
  ge2_count?: number | null
  ge3_count?: number | null
  ge5_count?: number | null
  ladder_completeness?: number | null
  promo_rate?: number | null
  promo_pool?: number | null
}

export interface RegimeHistory {
  rows: RegimeRow[]
  total: number
}

export interface RegimeStateItem {
  state: RegimeState
  label: string
  count: number
  pct: number
}

export interface RegimeStates {
  distribution: RegimeStateItem[]
  days: number
}

export interface RegimeCoverage {
  rows: number
  earliest_date: string | null
  latest_date: string | null
}

// ── 市场指标库（分类卡墙 + 展开详情）──
export type MetricSignalLevel = 'hot' | 'warm' | 'neutral' | 'cool' | 'cold'

export interface MarketMetricItem {
  key: string
  name: string
  desc: string
  unit: string
  digits: number
  heat: number
  value: number
  pct_roll: number | null
  pct_all: number | null
  heat_pct: number | null
  signal: string
  signal_level: MetricSignalLevel
  p10: number | null
  p50: number | null
  p90: number | null
  samples: number
  spark: number[]
  since: string
  /** 该指标自身最新有效值的日期（各指标尾部日期可能不同，部分数据盘后才更新） */
  as_of?: string | null
  /** 合并到本卡的副指标（不再单独占卡），如 60日波动、ETF成交额/广度 */
  extras?: { label: string; text: string }[]
  /** 归一化分项的最新值，key 对应 variants（如 amount_ratio250） */
  variant_values?: Record<string, number>
}

export interface MarketMetricCategory {
  key: string
  name: string
  desc: string
  metrics: MarketMetricItem[]
}

export interface MarketMetricsReadout {
  heat: number
  cold: number
  level: MetricSignalLevel
  signal: string
  dominant: 'hot' | 'cold' | 'neutral'
  count: number
}

export interface MarketMetricsOverview {
  as_of: string | null
  /** 指标宽表写入时刻 "YYYY-MM-DD HH:MM"（本地时间），用于标注读数更新时间 */
  updated_at?: string | null
  categories: MarketMetricCategory[]
  readout: MarketMetricsReadout | null
  coverage: { rows: number; start: string; end: string } | null
}

/** 逐日顶底命中原料：pcts 为各指标当日 5 年滚动分位，variants 为分项原始值。 */
export interface MarketTopBotHistory {
  as_of: string | null
  days: number
  rows: {
    date: string
    pcts: Record<string, number | null>
    variants?: Record<string, number | null>
  }[]
}

export interface MarketMetricSeriesStats {
  value: number
  pct_roll: number | null
  pct_all: number | null
  p10: number | null
  p50: number | null
  p90: number | null
  signal: string
  signal_level: MetricSignalLevel
  heat: number
}

export interface MarketMetricSeries {
  metric: string
  found: boolean
  name?: string
  unit?: string
  desc?: string
  digits?: number
  rows: { date: string; value: number }[]
  overlay?: { name: string; rows: { date: string; value: number }[] } | null
  overlays?: { name: string; rows: { date: string; value: number }[] }[] | null
  /** 日期→文字注解，如图表悬停时展示当日前5行业名单 */
  annotations?: { date: string; text: string }[] | null
  /** 同量纲同轴对照序列（共用左轴，如 MA60 偏离 vs MA250 偏离） */
  compare?: {
    name: string
    unit?: string
    axis?: 'left'
    rows: { date: string; value: number }[]
  } | null
  /** 归一化视图（如全A成交额的近5年分位 / 年量能倍数），抽屉内可切换 */
  variants?: {
    key: string
    name: string
    unit: string
    /** 固定在图上标注的参考水平线（如分位 20/80、倍数 1.0） */
    bands?: number[]
    rows: { date: string; value: number }[]
  }[]
  /** 该指标自身最新有效值的日期 */
  as_of?: string | null
  /** 与对照指数的同期相关性（20 日变化），仅部分指标返回 */
  correlation?: MetricCorrelation | null
  stats: MarketMetricSeriesStats | null
}

export interface MetricCorrelation {
  /** 六序列共同窗口（科创综指有数据后） */
  window: { start: string; end: string; n: number }
  /** 近 500 个交易日窗口 */
  recent: { days: number; start: string; end: string; n: number }
  vars: { key: string; name: string; short: string }[]
  /** 行/列顺序与 vars 一致，20 日变化的 pearson r */
  matrix: number[][]
  items: {
    name: string
    short: string
    /** 2019 年底前（各指数自有历史，科创为 null） */
    pre2020: number | null
    /** 2020 年起共同窗口 */
    window2020: number | null
    /** 近 500 日 */
    recent500: number | null
  }[]
}

// ── 市场阶段(情绪周期) 与 主线 ──
export type MarketPhase = 'ice' | 'ignite' | 'rally' | 'climax' | 'ebb' | 'repair'

export const MARKET_PHASE_LABELS: Record<MarketPhase, string> = {
  ice: '冰点',
  ignite: '启动',
  rally: '主升',
  climax: '高潮',
  ebb: '退潮',
  repair: '修复',
}

export const MARKET_PHASE_COLORS: Record<MarketPhase, string> = {
  ice: '#38bdf8',     // 天蓝(冻结)
  ignite: '#f59e0b',  // 琥珀(升温)
  rally: '#ef4444',   // 红(主升)
  climax: '#d946ef',  // 品红(极端)
  ebb: '#14b8a6',     // 青(退潮)
  repair: '#94a3b8',  // 灰(修复)
}

export const MARKET_PHASE_ORDER: MarketPhase[] = ['ice', 'ignite', 'rally', 'climax', 'ebb', 'repair']

export interface MainlineMemberStat {
  member: string
  top5_days: number
  score_sum: number
  max_boards: number
  leader_symbol: string
}

export interface PhaseSegment {
  phase: MarketPhase
  label: string
  start: string
  end: string
  days: number
  avg_height: number
  avg_first_board: number
  avg_ge2: number
  avg_promo: number | null
  avg_seal_rate: number
  top_mainlines: MainlineMemberStat[]
}

export interface PhaseSegments {
  segments: PhaseSegment[]
  total: number
}

export interface MainlineRow {
  date: string
  kind: string
  member: string
  limit_up_count: number
  ge2_count: number
  max_boards: number
  boards_sum: number
  rungs_filled: number
  leader_symbol: string
  score: number
  rank: number
}

export interface MainlineLeader {
  member: string
  top1_days: number
  avg_score: number
  max_boards: number
}

export interface MainlineFilter {
  min_members: number
  max_members: number
  blacklist: string[]
  exclude_st: boolean
}

export interface MainlineResult {
  rows: MainlineRow[]
  leaders: MainlineLeader[]
  membership_note: string
  filter: MainlineFilter
}

// ===== 大盘复盘 =====
export interface AiReviewReport {
  id: string
  as_of: string
  focus?: string
  content: string
  summary?: string
  emotion_score?: number | null
  emotion_label?: string
  created_at: string
}

// ===== 龙虎榜 (fuyao 专有, 复盘页) =====
export interface DragonTigerStockItem {
  thscode: string
  ticker?: string | null
  name?: string | null
  change?: number | null      // 当日涨跌幅 (小数制)
  net_value?: number | null   // 龙虎榜净买入 (元)
  net_rate?: number | null    // 净买占比 (小数制)
  buy_value?: number | null   // 买入额 (元)
  sell_value?: number | null  // 卖出额 (元)
  hot_rank?: number | null    // 同花顺人气排名 (小=靠前)
  range_days?: number | null  // 1=当日榜 3=3日榜
  hot_money_net_value?: number | null
  hot_money_item_net_value?: number | null  // 游资榜 rows 专用: 该席位在该股的净买入
  org_net_value?: number | null
  org_net_rate?: number | null
  org_buy_num?: number | null
  org_sell_num?: number | null
  concept_list?: { name?: string }[] | null
}

export interface DragonTigerHotMoney {
  name?: string | null
  buying?: number | null                    // 席位合计净买入 (元)
  rows?: DragonTigerStockItem[] | null      // 关联股票 (字段同 stock item)
}

export interface DragonTigerPayload {
  state: 'ok' | 'fallback_prev' | 'source_unavailable' | 'no_data'
  requested_date?: string | null
  trade_date?: string | null
  message?: string
  all?: { trade_date?: string | null; stock_count?: number | null; count?: number | null; stock_items?: DragonTigerStockItem[] }
  org?: { trade_date?: string | null; stock_count?: number | null; count?: number | null; stock_items?: DragonTigerStockItem[] }
  hot_money?: { trade_date?: string | null; count?: number | null; hot_money_items?: DragonTigerHotMoney[] }
}

// ===== 盘前风向标 (fuyao 专有, 复盘页) =====
export interface AuctionBenchmarkItem {
  thscode: string
  ticker?: string | null
  name?: string | null
  auction_pct?: number | null   // 竞价涨跌幅 (百分数原值, 如 9.97 = +9.97%)
  tags?: string[]               // 同花顺概念标签
  day0_oc?: number | null       // 当日开盘买→收盘卖 (小数制, 服务端由本地日K enrich)
  day0_pct?: number | null      // 当日全天涨跌幅 (小数制)
  d1_pct?: number | null        // 次日收盘→收盘 (小数制; 最新交易日无次日为 null)
}

export interface AuctionBenchmarkPayload {
  state: 'ok' | 'fallback_prev' | 'source_unavailable' | 'no_data'
  requested_date?: string | null
  trade_date?: string | null
  count?: number
  message?: string
  items?: AuctionBenchmarkItem[]
  /** 自定义竞价策略元信息; 缺省表示同花顺原生名单 */
  strategy?: AuctionStrategyMeta | null
  recomputed?: boolean
  note?: string
}

// ===== 竞价异动策略 =====
export interface AuctionStrategyMeta {
  id: number | null
  name: string
  is_system: boolean
}

export interface AuctionStrategyRules {
  gap_pct_min: number              // 开盘涨幅下限 %
  intensity_pct_min: number        // 竞价强度下限 % (竞价量/昨日全天量)
  intensity_pct_max: number | null // 上限 %, null=不限
  exclude_st: boolean              // 排除 ST / 退市
  min_listed_days: number | null   // 上市交易日数下限
  boards: string[]                 // main/star/gem/bj, 空=不限
  prev_day_limit_up: boolean       // 昨日涨停
  prev_day_first_board: boolean    // 昨日首板
  top_n: number
}

export interface AuctionStrategy {
  id: number
  owner_id: number
  name: string
  description: string
  rules: AuctionStrategyRules
  is_system: boolean
  enabled: boolean
  updated_at: number
}

export interface AuctionStrategyListPayload {
  items: AuctionStrategy[]
  defaults: AuctionStrategyRules
  boards: Record<string, string>
}

export interface AuctionPrefs {
  scan_strategy_id: number
  windvane_strategy_id: number | null
}

export interface AuctionScanItem {
  symbol: string
  name: string
  open: number
  prev_close: number
  gap_pct: number
  intensity_pct: number
  volume_hands: number
  board?: string
}

export interface AuctionScanPayload {
  state: 'ok' | 'no_data' | 'source_unavailable' | 'window_closed' | 'source_not_ready'
  date?: string | null
  count?: number
  scanned?: number
  message?: string
  items?: AuctionScanItem[]
  /** 本次结果所用策略 (included in scan payload) */
  strategy?: AuctionStrategyMeta | null
  rules?: AuctionStrategyRules
  recomputed?: boolean
  note?: string
}

// ===== Strategy Engine =====
export interface StrategyParamDef {
  id: string
  label: string
  type: 'float' | 'int' | 'select' | 'bool' | 'string'
  default: number | string | boolean
  min?: number
  max?: number
  step?: number
  options?: string[]
}

export interface CompositeChildInfo {
  id: string
  name: string
  source: string
  weight: number
}

export interface StrategyDetail {
  id: string
  name: string
  description: string
  tags: string[]
  source: 'builtin' | 'custom' | 'ai' | 'composite'
  research_only?: boolean
  execution_backend: 'polars_expr' | 'matrix_native' | 'python_history_legacy' | 'composite' | 'minute_filter'
  asset_types: string[]
  timeframes: string[]
  version: string
  basic_filter: Record<string, any>
  params: StrategyParamDef[]
  params_defaults: Record<string, any>
  scoring: Record<string, number>
  scoring_directions: Record<string, ScoringDirection>
  entry_signals: string[]
  exit_signals: string[]
  minute_exit_trigger_supported_signals: string[]
  stop_loss: number | null
  take_profit: number | null
  trailing_stop: number | null
  trailing_take_profit_activate: number | null
  trailing_take_profit_drawdown: number | null
  max_hold_days: number | null
  display_limit?: number
  order_by: string
  descending: boolean
  limit: number
  // 叠加策略(composite)专属: 子策略列表与合并模式。非 composite 时为 null。
  composite_children?: CompositeChildInfo[] | null
}

export type ScoringDirection = 'high' | 'low'

export interface StrategyBuildResult {
  code: string
  meta: Record<string, any>
  valid: boolean
  error: string | null
}

export type StrategyBuildStreamEvent =
  | { type: 'meta'; strategy_id?: string; step?: number }
  | { type: 'delta'; content: string }
  | ({ type: 'result' } & StrategyBuildResult)
  | { type: 'error'; message: string }
  | { type: 'ping' }

export interface StrategyCodeSaveResult {
  ok: boolean
  strategy_id: string
  source: 'ai' | 'custom' | 'composite'
  path: string
  meta: Record<string, any>
  research_only?: boolean
}

/** AI 迭代每一轮的回测证据 (stats 为比率, 0.15 = 15%) */
export interface AiIterateRound {
  round: number
  stats: Record<string, number> | null
  change_summary: string
}

export interface AiIterateResult {
  draft_strategy_id: string
  rounds: AiIterateRound[]
  final_code: string
  final_meta: Record<string, any>
}

// ===== Custom Signals (自定义信号) =====
export interface CustomSignalCondition {
  left: string     // 字段名
  op: string       // > >= < <= == !=
  right: string    // "field:xxx" 或数字字符串
  leftDays?: number   // 左字段取几日前 (0=当日, 默认)
  rightDays?: number  // 右字段取几日前 (仅 right 为字段时有意义)
}

export interface CustomSignal {
  id: string
  name: string
  kind: 'entry' | 'exit' | 'both'
  conditions: CustomSignalCondition[]
  enabled: boolean
}

export interface CustomSignalFieldGroup {
  key: string
  label: string
  fields: { key: string; label: string }[]
}

export interface CustomSignalOptions {
  fields: { key: string; label: string }[]
  groups?: CustomSignalFieldGroup[]
  maxDays?: number
  operators: string[]
  /** string 扩展字段 (概念/行业归属): 这些字段用 stringOperators + 字符串右值 */
  stringFields?: string[]
  stringOperators?: string[]
  kinds: { key: string; label: string }[]
}

export interface CustomSignalAIGenerateResult {
  name: string
  conditions: CustomSignalCondition[]
}

// ===== Monitor (监控规则 + 触发记录) =====
export interface MonitorCondition {
  field: string
  op: string              // truth | > >= < <= == !=
  value?: number | null   // op 非 truth 时必填
}

export type StrategyNotifyEvent = 'buy_signal' | 'sell_signal' | 'pool_entry' | 'pool_exit'

export type SectorKind = 'index' | 'concept' | 'industry'

export interface SectorMonitorTarget {
  key: string
  kind: SectorKind
  name: string
  symbol?: string
  source_id?: string
  field?: string
  source_field?: string
  value?: string
  level?: number | null
  available: boolean
  member_count: number
}

export interface AbnormalWindowInfo {
  /** 实时偏离值 (小数) */
  value: number
  /** 该窗口阈值 (小数) — 后端已按偏离方向取对应侧 (严重异动负向更严) */
  threshold: number
  /** 接近度 |value|/threshold */
  closeness: number
}

export type AbnormalStatus = 'triggered' | 'edge' | 'watch'

export interface AbnormalRow {
  symbol: string
  name: string | null
  board: string
  st: boolean
  close: number | null
  rt_pct: number | null
  windows: Record<string, AbnormalWindowInfo>
  max_closeness: number
  status: AbnormalStatus
}

export interface AbnormalOverview {
  asof: number
  cache_date: string | null
  bench_rt_pct: number
  includes_today: boolean
  rules: Array<{
    board: string
    st: boolean
    /** 各窗口双侧阈值 {up: 正向, down: 负向} (小数) */
    thresholds: Record<string, { up: number; down: number }>
    note: string
  }>
  counts: { triggered: number; edge: number; watch: number }
  rows: AbnormalRow[]
}

// ===== 盘中异动 (enriched 当日信号聚合, 异动监控「盘中」tab) =====
export type IntradaySignalKey = 'limit_up' | 'broken' | 'recovery' | 'limit_down'
  | 'new_high' | 'new_low' | 'volume_surge'

export interface AbnormalIntradayRow {
  symbol: string
  name?: string | null
  close?: number | null
  change_pct?: number | null      // 今日涨跌幅 (小数制)
  amplitude?: number | null       // 日振幅 (小数制)
  vol_ratio_5d?: number | null    // 5日量比
  turnover_rate?: number | null   // 换手率 (百分数原值)
  consecutive_limit_ups?: number | null
  signals: IntradaySignalKey[]    // 命中信号 (按优先级排序)
}

export interface AbnormalIntradayPayload {
  cache_date?: string | null
  counts?: Partial<Record<IntradaySignalKey, number>>
  rows?: AbnormalIntradayRow[]
}

export interface MonitorRule {
  id: string
  name: string
  enabled: boolean
  type: 'strategy' | 'signal' | 'price' | 'market' | 'ladder' | 'sector' | 'abnormal' | 'volume_delta' | 'date'
  asset_type?: 'stock' | 'etf' | 'index'
  scope: 'symbols' | 'all' | 'sector' | 'watchlist_group'
  symbols: string[]
  /** scope=watchlist_group 时绑定的自选分组 id (成员动态解析, 增删自选自动生效) */
  group_id?: string | null
  sector?: string | null
  sector_kind?: SectorKind | null
  sector_targets?: SectorMonitorTarget[]
  sector_trigger?: 'change_pct' | 'momentum'
  threshold_pct?: number
  window_minutes?: 1 | 3 | 5 | 10 | 15
  /** abnormal 专属: 关注窗口 (any=全部) */
  abnormal_window?: 'any' | '3d' | '10d' | '30d'
  strategy_id?: string | null
  direction: 'entry' | 'exit' | 'both' | 'up' | 'down'
  notify_events?: StrategyNotifyEvent[]
  score_min?: number | null
  score_max?: number | null
  conditions: MonitorCondition[]
  logic: 'and' | 'or'
  cooldown_seconds: number
  severity: 'info' | 'warn' | 'critical'
  message: string
  webhook_url?: string
  webhook_enabled?: boolean  // 兼容老规则, 已由 webhook_channels 取代
  webhook_channels?: string[]  // 合法值: feishu | wecom | custom | email
  created_at?: string
  runtime_warning?: string
  // ladder 专属: 封单监控; volume_delta 复用 metric 表示阈值口径 (volume=手数, amount=金额)
  metric?: 'sealed_vol' | 'sealed_amount' | 'volume' | 'amount'
  threshold?: number                        // 封单 <= 此值时报警
  // volume_delta 专属 (轮询放量): 相邻两次全市场快照的成交量增量(手)
  threshold_volume?: number                 // 单轮增量 >= 此值时报警
  threshold_amount?: number                 // metric=amount 时: 单轮增量 >= 此值(元)时报警
  basic_filter?: VDBasicFilter             // 基础过滤 (与策略 basic_filter 语义对齐)
  // date 类型 (日期提醒): 纯日历窗口, 无行情 conditions
  remind_date?: string | null   // YYYY-MM-DD
  lead_days?: number            // 提前 N 天进入提醒窗口
  lot_id?: string               // 由「持仓提醒」页生成的规则, 托管在批次页 (监控中心只读)
}

// 批次登记 (薄批次, 页面名"持仓提醒") — 只作监控规则生成的载体, 不做任何会计
export interface Lot {
  id: string
  symbol: string
  qty: number
  cost_price: number
  buy_date?: string | null
  target_pct: number
  stop_pct: number
  remind_date?: string | null
  lead_days: number
  created_at?: string
}

// ===== Paper (虚拟账户/模拟盘) =====
/** 多账户: 追加 ?account= 查询参数 (缺省账户由后端 default 兜底)。 */
function accUrl(base: string, account?: string): string {
  if (!account) return base
  return `${base}${base.includes('?') ? '&' : '?'}account=${encodeURIComponent(account)}`
}

export interface PaperAccount {
  id: string
  name?: string
  initial_cash: number
  cash: number
  commission_pct: number
  stamp_tax_pct: number
  slippage_bps: number
  queue_limit_orders?: boolean
  status: 'active' | 'frozen'
  created_at: string
}

export interface PaperAccountSummary {
  id: string
  name: string
  status: 'active' | 'frozen'
  initial_cash?: number
  cash?: number
  latest_nav?: number | null
  created_at?: string
}

/** 多账户横向对比行 (GET /api/paper/compare): 概览 + 回合统计 + 定版净值
 *  holdings_count 起的对比字段为后端加法扩展, 旧响应可能缺失 → 可选 */
export interface PaperCompareRow {
  account: string
  name: string
  status: 'active' | 'frozen'
  initial_cash: number
  fees: { commission_pct: number; stamp_tax_pct: number; slippage_bps: number }
  total: number
  cash: number
  market_value: number
  total_pnl: number
  pnl_pct: number | null
  rounds: number
  win_rate: number
  profit_loss_ratio: number | null
  avg_holding_days: number
  realized_pnl: number
  max_drawdown: number | null
  nav: Array<{ date: string; nav: number }>
  /** 对比展示字段 (后端增量, 旧响应可缺) */
  holdings_count?: number
  created_at?: string | null
  last_nav_date?: string | null
  /** 最近两个定版净值的涨跌 (百分数值, 1.5 = +1.5%) */
  day_change_pct?: number | null
  auto_rules?: Array<{ name: string; match_kind: string; match_id: string; side: 'buy' | 'sell'; enabled: boolean }>
  auto_enabled?: number
}

/** 对比批量创建的单个来源 (POST /api/paper/arena/batch_create) */
export interface PaperArenaSource {
  name?: string
  match_kind: 'strategy' | 'rule'
  match_id: string
  side?: 'buy' | 'sell'
  size_mode?: 'fixed_amount' | 'pct_equity'
  size_value?: number
  order_type?: 'market' | 'next_open' | 'close'
  cooldown_days?: number
}

export interface PaperHolding {
  symbol: string
  asset_type: string
  qty: number
  avg_cost: number
  last_price: number
  market_value: number
  pnl: number
  pnl_pct: number
  available_qty: number
}

export interface PaperNavItem {
  date: string
  cash: number
  mv: number
  nav: number
  benchmark_close?: number
}

export interface PaperOverview {
  initialized: boolean
  account_id?: string
  account_name?: string
  status?: 'active' | 'frozen'
  queue_limit_orders?: boolean
  cash?: number
  market_value?: number
  total?: number
  total_pnl?: number
  initial_cash?: number
  estimating?: boolean
  holdings?: PaperHolding[]
  fees?: { commission_pct: number; stamp_tax_pct: number; slippage_bps: number }
}

export interface PaperOrder {
  id: string
  symbol: string
  asset_type: string
  side: 'buy' | 'sell'
  qty: number
  order_type: 'market' | 'next_open' | 'close'
  status: 'pending' | 'filled' | 'cancelled' | 'expired'
  ref_price?: number | null
  postponed: number
  source: string
  created_at: string
  filled_at?: string | null
  fill_price?: number | null
  fees?: number | null
  reason?: string | null
}

export interface PaperAutoRule {
  id: string
  name: string
  match_kind: 'strategy' | 'rule'
  match_id: string
  side: 'buy' | 'sell'
  size_mode: 'fixed_amount' | 'pct_equity'
  size_value: number
  order_type: 'market' | 'next_open' | 'close'
  cooldown_days: number
  enabled: boolean
  created_at: string
}

export interface PaperFill {
  seq: number
  ts: string
  date: string
  order_id: string | null
  symbol: string
  asset_type: string
  side: 'buy' | 'sell' | 'corp_action'
  qty?: number
  price?: number
  fee?: number
  kind?: 'fill' | 'corp_action'
  factor?: number
  qty_before?: number
  cost_before?: number
}

export interface VDBasicFilter {
  price_min?: number | null                 // 股价下限 (元)
  price_max?: number | null                 // 股价上限 (元)
  market_cap_min?: number | null            // 总市值下限 (元)
  float_cap_min?: number | null             // 流通市值下限 (元)
  float_cap_max?: number | null             // 流通市值上限 (元)
  amount_min?: number | null                // 当日成交额下限 (元)
  exclude_st?: boolean                      // 剔除 ST
}

export interface MonitorRuleOptions {
  threshold_fields: { key: string; label: string }[]
  builtin_signals: { key: string; label: string }[]
  custom_signals: { key: string; label: string }[]
  operators: string[]
  types: { key: string; label: string }[]
  scopes: { key: string; label: string }[]
  logics: { key: string; label: string }[]
  severities: { key: string; label: string }[]
  directions: { key: string; label: string }[]
  intraday_signal_support: {
    available: boolean
    source: string | null
    max_symbols: number
    reason: string
  }
  sector_targets: Record<SectorKind, SectorMonitorTarget[]>
}

export interface AlertEvent {
  ts: number
  rule_id?: string
  rule_name?: string
  source: string
  type: string
  symbol?: string
  name?: string | null
  message: string
  price?: number | null
  change_pct?: number | null
  signals?: string[]
  severity?: string
  strategy_id?: string
  conditions?: MonitorCondition[]
  logic?: 'and' | 'or'
  sector_kind?: SectorKind
  sector_key?: string
  sector_name?: string
  sector_source_field?: string
  sector_value?: string
  sector_level?: number | null
  window_change_pct?: number | null
  coverage_ratio?: number
  valid_count?: number
  total_count?: number
  up_count?: number
  down_count?: number
  leader?: { symbol?: string; name?: string; change_pct?: number } | null
  /** 异动边缘告警 (source=abnormal) 附加字段 */
  abnormal_window?: string
  abnormal_value?: number
  abnormal_threshold?: number
  abnormal_closeness?: number
  /** ext 富化字段 (行业/概念等), 键为 "{configId}__{fieldName}" */
  [key: string]: unknown
}

/** 生成监控规则 id (时间戳 + 随机后缀), 用户无需手动填写。 */
export function genRuleId(): string {
  const ts = Date.now().toString(36)
  const rand = Math.random().toString(36).slice(2, 6)
  return `mr_${ts}_${rand}`
}

// ===== Limit Ladder =====
export interface LimitLadderStock {
  symbol: string
  name?: string | null
  close?: number | null
  change_pct?: number | null
  consecutive_limit_ups?: number | null
  consecutive_limit_downs?: number | null
  status?: 'limit_up' | 'broken' | 'failed' | 'limit_down' | 'recovery' | null
  /** 五档 sealed: real=真封板, fake=假涨停(已归炸板), pending=待确认, null=降级/无能力 */
  sealed_status?: 'real' | 'fake' | 'pending' | null
  /** 封单量(买一/卖一量), 仅真封板有值 */
  sealed_vol?: number | null
  /** 最终状态为涨跌停且当天开高低收四价相同 */
  is_one_word?: boolean
  /** 流通市值(亿), 按不复权收盘价 × 流通股本 */
  float_mv_yi?: number | null
  /** 市值口径: float=流通市值; null=缺少股本 */
  mv_basis?: 'float' | null
  /** 成交额(亿) */
  amount_yi?: number | null
  /** 换手率(%) */
  turnover_rate?: number | null
  /** 当前封单额(亿), fuyao 特色数据 */
  seal_money_yi?: number | null
  /** 封单/流通市值(%), 跨市值可比 */
  seal_ratio_pct?: number | null
  /** 峰值封单额(亿) */
  peak_seal_yi?: number | null
  /** 首封时间 HH:MM */
  first_seal?: string | null
  /** 末封时间 HH:MM (仅炸板池) */
  last_seal?: string | null
  /** 开板次数, null=未知(不能当 0) */
  open_times?: number | null
  /** 涨停原因 */
  limit_reason?: string | null
  /** fuyao 池归属: limit_up | limit_break */
  fuyao_pool?: 'limit_up' | 'limit_break' | null
}

/** 情绪指标分位块: value 是当日 live 值, p10/p50/p90 来自历史分布 */
export interface LimitLadderSentimentMetric {
  value: number | null
  pct: number | null
  p10: number | null
  p50: number | null
  p90: number | null
}

export interface LimitLadderSentiment {
  as_of: string
  /** closed=盘后定版/历史日; intraday=盘中 */
  mode: 'closed' | 'intraday'
  live: {
    limit_up: number
    broken: number
    failed: number
    seal_rate: number | null
    height: number | null
    height_st: number | null
    promo: null | {
      pool: number
      ok: number
      rate: number | null
      min_pool: number
      by_tier: { from: number; to: number; pool: number; ok: number; rate: number | null }[]
    }
    premium: null | {
      pool: number
      close_median: number | null
      close_avg: number | null
      win_rate: number | null
      open_avg: number | null
      open_win_rate: number | null
    }
  }
  history: null | {
    source: string
    as_of: string
    stale: boolean
    limit_up: LimitLadderSentimentMetric
    seal_rate: LimitLadderSentimentMetric
    max_consecutive: LimitLadderSentimentMetric
    promo: LimitLadderSentimentMetric
  }
  phase: null | {
    key: string
    label: string
    days: number
    promo_rate: number | null
    seal_rate: number | null
    first_board: number | null
    ge2_count: number | null
    as_of: string
    smoothed: boolean
  }
  notes?: string[]
}

export interface LimitLadderTier {
  boards: number
  count: number
  stocks: LimitLadderStock[]
}

export interface LimitLadderResult {
  as_of: string
  tiers: LimitLadderTier[]
  /** 双方向涨跌停计数(修正后, 不论当前 direction) */
  counts?: { up: number; down: number }
  /** 双方向涨跌停原始计数(修正前, 供弹窗对比) */
  counts_raw?: { up: number; down: number }
  /** sealed 数据是否就绪(false→前端显示降级标识) */
  sealed_ready?: boolean
  /** sealed 数据 age(秒), null=盘后定版或无数据 */
  sealed_age?: number | null
  /** sealed 修正统计: real=真封板, fake=假涨停(归炸板), pending=待确认 */
  sealed_counts?: { real: number; fake: number; pending: number }
  /** 涨停侧 sealed 明细 */
  sealed_counts_up?: { real: number; fake: number; pending: number }
  /** 跌停侧 sealed 明细 */
  sealed_counts_down?: { real: number; fake: number; pending: number }
  /** 打板情绪块 (仅涨停方向) */
  sentiment?: LimitLadderSentiment | null
}

// ===== Backtest =====
export interface BacktestResult {
  run_id: string
  config: any
  stats: Record<string, any>
  equity_curve: { date: string; value: number }[]
  trades: any[]
  per_symbol_stats: { symbol: string; total_return: number }[]
}

// ===== Factor Backtest =====
export interface FactorColumn {
  id: string
  label: string
  group: string
  desc: string
}

// ===== Factor Library (注册表, P1) =====
export type FactorKind = 'base' | 'virtual' | 'composite' | 'custom'
export type FactorStability = 'stable' | 'experimental' | 'deprecated'

export interface FactorLibraryItem {
  id: string
  label: string
  group: string
  kind: FactorKind
  version: number
  formula: string
  direction: 'high' | 'low' | 'none'
  unit: string
  warmup_bars: number
  pit: boolean
  asset_types: string[]
  stability: FactorStability
  scale_free: boolean
  dependencies: string[]
}

export interface FactorDslError {
  code: string
  message: string
  position: { offset: number; line: number }
  detail?: Record<string, unknown>
}

export interface FactorValidateResponse {
  ok: boolean
  errors: FactorDslError[]
  dependencies: string[]
  referenced_factors: string[]
  warmup_bars: number
  cross_sectional: boolean
}

export interface FactorTrialResponse {
  ok: boolean
  n_dates: number
  null_ratio: number | null
  ic_mean: number | null
  ic_std: number | null
  ir: number | null
  ic_win_rate: number | null
  t_newey_west?: number | null
  ic_series: { date: string; ic: number; n_symbols: number }[]
  message?: string
}

export interface GroupStat {
  group: number
  label: string
  total_return: number
  annual_return: number
  max_drawdown: number
  sharpe: number
  win_rate: number
}

/** 回测候选 (candidates): 回测报告的持久化标量摘要; metrics 单位为小数 (0.052 = 5.2%) */
export interface BacktestCandidate {
  id: string
  kind: 'factor' | 'strategy'
  name: string
  source_id: string
  metrics: Partial<{
    total_return: number
    annual_return: number
    max_drawdown: number
    sharpe: number
    sortino: number
    win_rate: number
    n_trades: number
    profit_factor: number
    avg_return: number
    median_return: number
  }>
  data_as_of: string | null
  status: 'pending' | 'validated' | 'rejected'
  created_at: string
}

export interface FactorBacktestResult {
  run_id: string
  config: Record<string, any>
  ic_mean: number | null
  ic_std: number | null
  ir: number | null
  ic_win_rate: number | null
  ic_series: { date: string; ic: number }[]
  group_stats: GroupStat[]
  group_nav: Record<string, any>[]
  long_short_stats: Record<string, any>
  long_short_nav: { date: string; value: number }[]
  elapsed_ms: number
  n_symbols: number
  n_dates: number
  error: string | null
}

export interface FactorBatchItem {
  factor_name: string
  label: string
  group: string
  ic_mean: number | null
  ir: number | null
  ic_win_rate: number | null
  long_short_return: number | null
  long_short_max_drawdown: number | null
  n_symbols: number
  n_dates: number
  elapsed_ms: number
  error: string | null
  // metrics_v2 (P3): NW HAC t 值与 BH-FDR q 值; 样本不足为 null (前端降级经验规则)
  t_naive?: number | null
  t_newey_west?: number | null
  nw_lag?: number | null
  p_value?: number | null
  q_value?: number | null
}

export interface FactorBatchResult {
  run_id: string
  config: Record<string, any>
  results: FactorBatchItem[]
  elapsed_ms: number
  n_symbols: number
  n_dates: number
  error: string | null
}

// ===== Factor / strategy mining =====
export type MiningBudgetProfile = 'exploratory' | 'balanced' | 'strict'
export type MiningRunStatus =
  | 'queued'
  | 'running'
  | 'cancelling'
  | 'succeeded'
  | 'succeeded_with_budget_exhausted'
  | 'failed'
  | 'cancelled'
  | 'interrupted'
  | 'skipped_prerequisite'

export interface MiningAvailability {
  asset_type: 'stock' | 'etf'
  budget_profile: MiningBudgetProfile
  trading_bars: number
  required_bars: number
  outer_folds: number
  required_outer_folds: number
  eligible: boolean
  available_start: string | null
  available_end: string | null
  effective_start: string | null
  effective_end: string | null
  suggested_start: string | null
}

export interface MiningRequestV1 {
  factor_names: string[]
  strategy_ids?: string[]
  symbols?: string[] | null
  asset_type?: 'stock' | 'etf'
  start?: string | null
  end?: string | null
  budget_profile?: MiningBudgetProfile
  commission_pct?: number
  stamp_tax_pct?: number
  slippage_bps?: number
  correlation_threshold?: number
  max_combination_factors?: number
  beam_width?: number
  max_finalists?: number
  force?: boolean
}

export interface MiningRunProgress {
  phase: string
  label?: string
  done?: number
  total?: number
  percent?: number
  elapsed_ms?: number
  message?: string
}

export interface MiningRun {
  run_id: string
  signature: string
  status: MiningRunStatus
  request: MiningRequestV1 & { auto?: boolean; auto_screening?: AutoScreening }
  source?: 'manual' | 'scheduled' | 'auto'
  created_at: string
  updated_at: string
  started_at?: string | null
  finished_at?: string | null
  data_as_of?: string | null
  progress?: MiningRunProgress | null
  error?: string | null
  reused?: boolean
  summary?: MiningResultSummary | null
}

// 自动挖掘 L1 筛选摘要 (后端 app/services/auto_mining.py 产出结构)
export interface AutoScreening {
  profile: MiningBudgetProfile
  gate: { min_abs_ic: number; min_abs_ir: number; min_abs_t: number; max_q: number }
  screen_window: { start: string; end: string }
  n_total: number
  n_qualified: number
  pool: string[]
  pool_truncated: boolean
  qualified: Array<{ factor_name: string; label: string; group: string; ic: number | null; ir: number | null; t: number | null; q: number | null; direction: 1 | -1 }>
  failed: Array<{ factor_name: string; label: string; group: string; ic: number | null; ir: number | null; t: number | null; q: number | null; reason: string }>
  reason_counts: Record<string, number>
  elapsed_ms: number
}

export interface MiningAutoStartPayload {
  asset_type?: 'stock' | 'etf'
  start?: string | null
  end?: string | null
  budget_profile?: MiningBudgetProfile
  correlation_threshold?: number
  force?: boolean
}

export interface MiningAutoStartResponse {
  started: boolean
  reason?: string
  run?: MiningRun
  screening?: AutoScreening
}

export interface MiningResultSummary {
  factor_count: number
  selected_factor_count: number
  candidate_count: number
  valid_fold_count: number
  skipped_fold_count: number
  confidence: 'low' | 'standard' | 'high'
  budget_exhausted?: boolean
  elapsed_ms?: number
  peak_rss_bytes?: number
}

export interface MiningFactorRow {
  factor_name: string
  label?: string
  direction: 1 | -1
  score: number | null
  ic_mean: number | null
  ir: number | null
  coverage: number | null
  turnover: number | null
  spread_return?: number | null
  spread_sharpe?: number | null
  selected: boolean
  excluded_reason?: string | null
}

export interface MiningRegimeRow {
  state: 'overall' | 'strong' | 'range' | 'weak' | string
  label: string
  n_dates: number
  total_return: number | null
  sharpe: number | null
  max_drawdown: number | null
}

export interface MiningFoldRow {
  fold: number
  label?: string
  train_start?: string
  train_end?: string
  test_start?: string
  test_end?: string
  selected_factors?: string[]
  total_return: number | null
  sharpe: number | null
  max_drawdown?: number | null
  n_trades?: number | null
  skipped?: boolean
  reason?: string | null
  evaluation_kind?: 'selected' | 'cross' | 'benchmark' | null
}

export interface MiningCandidateGate {
  qualified: boolean
  reasons: string[]
}

export interface MiningCandidateRow {
  signature: string
  name: string
  kind: 'factor_combination' | 'existing_strategy'
  factor_names?: string[]
  strategy_id?: string | null
  regime_state?: string | null
  score: number | null
  oos_return: number | null
  oos_sharpe: number | null
  oos_max_drawdown: number | null
  oos_positive_fold_ratio: number | null
  oos_n_trades: number | null
  confidence: 'low' | 'standard' | 'high'
  valid_folds?: number | null
  skipped_folds?: number | null
  promoted_candidate_id?: string | null
  published_strategy_id?: string | null
  gate?: MiningCandidateGate | null
  folds?: MiningFoldRow[]
}

export interface MiningTelemetry {
  elapsed_ms?: number
  peak_rss_bytes?: number
  panel_scans?: number
  matrix_bytes?: number
  cache_hits?: number
  fold_reuses?: number
  serialized_result_bytes?: number
  phase_ms?: Record<string, number>
}

export interface MiningRequestSummary {
  asset_type: string
  budget_profile: string
  start: string | null
  end: string | null
  factor_count: number
  strategy_count: number
  commission_pct: number | null
  stamp_tax_pct: number | null
  slippage_bps: number | null
  correlation_threshold: number | null
}

export interface MiningResult {
  run_id: string
  methodology_version: string
  algorithm_version: string
  data_as_of: string | null
  summary: MiningResultSummary
  request_summary?: MiningRequestSummary | null
  factors: MiningFactorRow[]
  correlation: {
    labels: string[]
    matrix: (number | null)[][]
    pair_counts?: (number | null)[][]
    threshold: number
  }
  regimes: MiningRegimeRow[]
  candidates: MiningCandidateRow[]
  folds: MiningFoldRow[]
  telemetry: MiningTelemetry
}

export interface MiningEvent {
  id: number
  type: string
  timestamp?: string
  payload?: Record<string, unknown>
  message?: string
}

export interface MiningScheduleConfig {
  mining_schedule_enabled: boolean
  mining_schedule_weekday: number
  mining_budget_profile: Exclude<MiningBudgetProfile, 'exploratory'>
}

export type ResearchCandidateKind = 'factor' | 'strategy'
export type ResearchCandidateStatus = 'pending' | 'validated' | 'rejected'

export interface ResearchCandidate {
  id: string
  kind: ResearchCandidateKind
  name: string
  source_id: string
  config: Record<string, unknown>
  metrics: Record<string, number | string | boolean | null>
  data_as_of: string | null
  status: ResearchCandidateStatus
  created_at: string
  updated_at: string
}

export interface ResearchCandidateCreate {
  kind: ResearchCandidateKind
  name: string
  source_id: string
  config: Record<string, unknown>
  metrics: Record<string, number | string | boolean | null>
  data_as_of?: string | null
  status?: ResearchCandidateStatus
}

// ===== Strategy Backtest =====
export interface StrategyBacktestTrade {
  symbol: string
  name?: string
  entry_date: string
  exit_date: string
  entry_price: number
  exit_price: number
  pnl_pct: number
  duration: number
  exit_reason: string
  shares?: number
  lots?: number
  position_pct?: number
  entry_value?: number
  exit_value?: number
  pnl_amount?: number
  entry_score?: number | null
  entry_signal_date?: string | null
  exit_signal_date?: string | null
  blocked_exit_days?: number
  entry_signal_id?: string | null
  exit_signal_id?: string | null
}

export interface StrategyBacktestResult {
  run_id: string
  config: Record<string, any>
  stats: Record<string, any>
  equity_curve: { date: string; value: number; cash?: number; positions?: number; exposure?: number }[]
  drawdown_curve: { date: string; value: number }[]
  benchmark_curve?: { date: string; value: number; close?: number; name?: string; symbol?: string }[]
  trades: StrategyBacktestTrade[]
  /** v1 因子归因: 入场信号日因子值快照 × 成交盈亏 (胜/败单均值对比); 无评分因子或分钟路径时为 null */
  factor_attribution?: {
    factors: { factor: string; win_mean: number | null; lose_mean: number | null; win_n: number; lose_n: number }[]
    n_win: number
    n_lose: number
  } | null
  per_symbol_stats: {
    symbol: string
    n_trades: number
    total_return: number
    win_rate: number
    best: number
    worst: number
  }[]
  strategy_info: {
    id: string
    name: string
    description: string
    entry_signals: string[]
    exit_signals: string[]
    stop_loss: number | null
    take_profit: number | null
    trailing_stop: number | null
    trailing_take_profit_activate: number | null
    trailing_take_profit_drawdown: number | null
    score_min: number | null
    score_max: number | null
    max_hold_days: number | null
    source: string
    execution_backend?: string
    // 叠加策略回测: 子策略构成与权重归因
    composite_children?: { id: string; weight: number }[]
  }
  elapsed_ms: number
  error: string | null
}

// ===== Settings =====

/** 端点发现清单 —— 对应 tickflow.org/endpoints.json */
export interface EndpointItem {
  id: string
  url: string
  label: string
  region?: string
  description?: string
  premium?: boolean
}

export interface EndpointManifest {
  version?: number
  description?: string
  healthPath?: string
  /** 每端点测试轮数,用于 /health 多轮探测取中位数 */
  testRounds?: number
  endpoints: EndpointItem[]
  /** 数据来源:remote=远程拉取 / fallback=内置回退列表 */
  source?: 'remote' | 'fallback'
}

export interface AiProfile {
  id: string
  name: string
  provider: 'openai_compat' | 'openai' | 'codex_cli'
  base_url: string
  model: string
  api_key_masked: string
  has_key: boolean
  reasoning_effort: string
  codex_model: string
  codex_command: string
  codex_reasoning_effort: string
  max_output_tokens: number | null
  context_window: number | null
  active: boolean
  updated_at?: string
}

export interface AiProfilesState {
  profiles: AiProfile[]
  active_id: string
  migrated_legacy: boolean
  max_profiles: number
}

export interface AiProfileInput {
  name: string
  provider: string
  base_url?: string
  api_key?: string
  model?: string
  reasoning_effort?: string
  codex_command?: string
  codex_reasoning_effort?: string
  max_output_tokens?: number
  context_window?: number
  activate?: boolean
}

export interface SettingsState {
  mode: 'none' | 'free' | 'api_key'
  tickflow_api_key_masked: string
  has_tickflow_key: boolean
  tier_label: string
  current_endpoint: string
  probe_log: string[]
  missing_caps: string[]
  extras_caps: string[]
  // 首次使用引导
  onboarding_completed: boolean
  // AI 配置
  ai_provider: string
  ai_base_url: string
  ai_api_key_masked: string
  has_ai_key: boolean
  ai_configured?: boolean
  ai_model: string
  ai_openai_model?: string
  ai_reasoning_effort?: string
  ai_codex_model?: string
  ai_codex_command?: string
  ai_codex_reasoning_effort?: string
  ai_user_agent: string
  ai_max_output_tokens?: number
  ai_context_window?: number
  ai_round_checkpoint?: number
}

/** 保存 TickFlow Key 的响应(先探后存) */
export interface SaveTickflowKeyResult {
  ok: boolean
  /** ok=false 且 key 无效时的原因标识,前端据此提示「Key 无效」 */
  reason?: 'invalid'
  error?: string
  mode?: 'none' | 'free' | 'api_key'
  tier_label?: string
  current_endpoint?: string
  tickflow_api_key_masked?: string
  capabilities_count?: number
}

export interface DataSourceItem {
  name: string
  display_name: string
  datasets: string[]
  path?: string | null
}

/** 内置可选插件数据源 (plugins/ 目录, 需手动装依赖) */
export interface PluginDataSourceItem {
  name: string
  display_name: string
  datasets: string[]
  runtime: string          // node | python | none
  available: boolean       // 依赖是否已安装
  status: string           // 可用性原因 (供 UI 显示)
  description: string
  install_hint: string     // 未装依赖时显示的安装命令
  homepage?: string        // 插件官网/申请地址 (manifest 可选声明)
  api_key_env?: string     // 声明后设置页提供 Key 输入框 (先探后存)
  api_key_masked?: string  // 当前生效 Key 的脱敏串 (secrets.json 优先, .env 兜底; 与 TickFlow Key 同一展示契约)
}

/** 数据源路由偏好字段 (每个能力一个, 与后端能力注册表一一对应) */
export type ProviderField =
  | 'daily_data_provider'
  | 'adj_factor_provider'
  | 'minute_data_provider'
  | 'full_minute_data_provider'
  | 'depth5_data_provider'
  | 'realtime_data_provider'
  | 'financial_data_provider'

/** 能力路由矩阵中的一个候选源 (candidates 只含当前确实可提供该能力的源) */
export interface CapabilityCandidate {
  name: string
  display: string
  kind: 'builtin' | 'plugin' | 'custom'
  available: boolean
  status: string
  note?: string | null
}

/** 一个能力 (标准化数据集) 的路由视图 */
export interface CapabilityRoute {
  id: string
  label: string
  desc: string
  field: ProviderField | null                    // null = 不可路由能力 (仅 TickFlow 提供)
  default: string
  tf_tier: string                                  // TickFlow 所需最低订阅档位
  tf_available: boolean                            // 当前 TickFlow 档位是否提供该能力
  usable: boolean                                  // 生效源当前能否真正提供 (各页能力门控的统一判定)
  current: string                                  // 原始偏好值
  current_display: string
  effective: string                                // 当前生效源 (独立路由, current 即生效)
  effective_display: string
  candidates: CapabilityCandidate[]                // 当前可用候选 (按当前 TickFlow 档位过滤)
  pending: CapabilityCandidate[]                   // 声明了该能力但未就绪的源 (置灰提示)
}

export interface CapabilityMatrix {
  tickflow_tier?: string                           // TickFlow 当前档位基础名 (none/free/...)
  capabilities: CapabilityRoute[]
}

export interface DataSourceLoadError {
  name?: string
  path: string
  errors: string[]
}

export interface DataSourcesResponse {
  builtin: DataSourceItem[]
  plugins: PluginDataSourceItem[]
  custom: DataSourceItem[]
  errors: DataSourceLoadError[]
  config_dir: string
}

export interface DataSourceTestResult {
  provider: string
  dataset: string
  rows: number
  columns: string[]
  preview: Record<string, unknown>[]
}

/** 插件 Key 保存结果 (先探后存: 无效 Key 返回 ok=false 且不落盘) */
export interface PluginKeyResult {
  ok: boolean
  reason?: string
  error?: string
  api_key_masked?: string
  plugin_available?: boolean
  plugin?: PluginDataSourceItem | null
}

export interface DatasetConfig {
  url: string
  method: string
  batch?: number | null
  rpm?: number | null
  response_path: string
  field_map: Record<string, string>
  transforms?: Record<string, string>
  symbols_param?: string
  start_param?: string
  end_param?: string
  asset_type_param?: string | null
  freq_param?: string | null
  timeout?: number | null
}

export interface AuthConfig {
  type: string
  token_env?: string | null
  header?: string
  param?: string
}

/** 多用户账号体系用户信息（后端 /api/accounts 返回，不含任何密码字段） */
export interface AccountUser {
  id: number
  email: string
  role: 'admin' | 'pro' | 'free'
  is_active: boolean
  email_verified: boolean
  subscription_expires_at: number | null
  created_at: number
  last_active_at: number
  is_admin: boolean
  quotas: {
    ai_daily: { limit: number; used: number; unlimited: boolean }
    backtest_monthly: { limit: number; used: number; unlimited: boolean }
  }
}

/** 邀请码（内测注册闸门，一码一人） */
export interface InviteCodeRow {
  id: number
  code: string
  note: string
  /** 每个码可用次数：1=一码一人，0=不限次 */
  max_uses: number
  used_count: number
  disabled: boolean
  created_at: number
  created_by: string
  status: 'available' | 'used' | 'disabled'
  uses: { email: string; used_at: number }[]
}

export interface InviteCodeStats {
  total: number
  available: number
  used: number
  disabled: number
}

/** 管理员运营看板聚合（/api/admin/ops/summary, P2-1） */
export interface AdminOpsSummary {
  generated_at: number
  total_users: number
  new_users: { today: number; week: number; month: number }
  role_counts: { admin: number; pro: number; free: number }
  pro_ratio: number
  active: { d1: number; d7: number; d30: number }
  active_7d: number
  quota_usage: {
    ai_daily_used: number
    ai_daily_limit: number
    backtest_monthly_used: number
    backtest_monthly_limit: number
    users_with_quota: number
  }
  expiring_30d: { id: number; email: string; expires_at: number }[]
  overdue_pro: { id: number; email: string; expires_at: number }[]
  silent_users: {
    id: number
    email: string
    created_at: number
    last_active_at: number
    days_since_active: number | null
  }[]
  feature_usage: {
    paper: number
    backtest: number
    monitor: number
    ai: number
    custom_signal: number
  }
  invite_funnel: {
    generated: number
    available: number
    used: number
    registered_users: number
    activated_7d: number
  }
  daily: { date: string; new_users: number; logins: number }[]
  freshness: { latest_bar_date: string | null; lag_days: number | null; lag_trading_days: number | null }
}

export interface CustomSourceConfig {
  name: string
  display_name: string
  auth: AuthConfig
  datasets: Record<string, DatasetConfig>
}

export interface WecomBotStatus {
  enabled: boolean
  running: boolean
  connected: boolean
  bot_id_configured: boolean
  secret_configured: boolean
  last_error: string
}

/** API Token 记录 (管理视图, 不含哈希) */
export interface ApiTokenRecord {
  id: string
  name: string
  scopes: string[]
  created_at: string
  last_used_at?: string | null
  revoked: boolean
}

export interface Preferences {
  realtime_quotes_enabled: boolean
  watchlist_groups_in_nav: boolean
  minute_sync_enabled: boolean
  minute_sync_days: number
  minute_sync_segment_days: number
  minute_refresh_enabled: boolean
  minute_refresh_interval: number
  daily_data_provider?: string
  adj_factor_provider?: string
  minute_data_provider?: string
  /** 全量分钟 (盘中全市场分钟落盘) 生效源; 默认 tickflow (需 Expert 档) */
  full_minute_data_provider?: string
  /** 分钟源 1 分钟历史深度(交易日); null/缺省 = 深历史 (如 tickflow)。分时档位据此收窄 */
  minute_history_days?: number | null
  depth5_data_provider?: string
  realtime_data_provider?: string
  financial_data_provider?: string
  data_source_job_timeout_s: number
  data_source_long_job_timeout_s: number
  minute_batch_compress: boolean
  daily_batch_compress: boolean
  realtime_pull_stock?: boolean
  realtime_pull_etf?: boolean
  pipeline_pull_a_share: boolean
  pipeline_pull_etf: boolean
  pipeline_pull_index: boolean
  pipeline_regime_enabled: boolean
  regime_batch_days: number
  regime_warmup_days: number
  pipeline_index_symbols: string
  pipeline_schedule: { hour: number; minute: number }
  instruments_schedule: { hour: number; minute: number }
  enriched_batch_size: number
  index_daily_batch_size: number
  limit_ladder_monitor_enabled: boolean
  depth_polling_interval: number
  depth_finalize_time: { hour: number; minute: number }
  review_schedule: { enabled: boolean; hour: number; minute: number }
  review_push_channels: string[]
  review_push_mode?: 'auto' | 'manual'
  sse_refresh_pages: Record<string, boolean>
  strategy_monitor_enabled: boolean
  strategy_monitor_ids: string[]
  system_notify_enabled: boolean
  feishu_webhook_url?: string
  feishu_webhook_secret?: string
  wecom_webhook_url?: string
  custom_webhook_url?: string
  custom_webhook_secret_set?: boolean
  email_smtp_config?: EmailSmtpConfig
  email_smtp_password_set?: boolean
  wecom_bot_id?: string
  wecom_bot_secret?: string
  wecom_bot_enabled?: boolean
  webhook_enabled_default?: boolean
  webhook_default_channels?: string[]
  nav_order: string[]
  nav_hidden: string[]
  /** 看板自定义布局; null/缺省 = 未自定义(前端内置默认布局) */
  dashboard_layout: { v: number; items: Array<{ i: string; t: string; x: number; y: number; w: number; h: number; p?: Record<string, string> }> } | null
  screener_auto_run: boolean
  minute_intraday_refresh: boolean
  minute_intraday_refresh_interval: number
  monitor_ext_fields: { concept: MonitorExtFieldItem | null; industry: MonitorExtFieldItem | null }
}

export interface EmailSmtpConfig {
  host: string
  port: number
  security: 'ssl' | 'starttls' | 'none'
  username: string
  from_address: string
  to_addresses: string[]
}

/** 监控中心 ext 字段单项配置 (行业/概念标签的来源 + 显示裁剪) */
export interface MonitorExtFieldItem {
  /** "configId.fieldName" */
  field: string
  /** 显示前N个标签, 0=不限制 */
  maxTags?: number
  /** 隐藏的位置 (0-based), 如 [0] 表示隐藏第一个 */
  hiddenIndices?: number[]
}
export interface StrategyAlertEvent {
  source: 'strategy' | 'depth'
  type: string
  strategy_id?: string
  symbol?: string
  name?: string | null
  message: string
  price?: number | null
  change_pct?: number | null
  signals?: string[]
  /** ext 富化字段 (行业/概念等), 键为 "{configId}__{fieldName}" */
  [key: string]: unknown
}

// ===== 板块切换 (盘中轮动, 全量分钟聚合) =====
export interface SectorRotationPoint {
  time: string
  rotation: number
  leader: string
  leader_pct: number | null
  market_pct: number | null
  /** 该桶上穿 0 轴 (转强) 的板块数 */
  cross_up?: number
  /** 该桶下穿 0 轴 (转弱) 的板块数 */
  cross_down?: number
}

/** 0 轴穿越事件 (涨跌切换): dir=up 转强 / down 转弱 */
export interface SectorCrossEvent {
  time: string
  name: string
  dir: 'up' | 'down'
  pct: number | null
}

export interface SectorRotationSector {
  name: string
  pct_now: number | null
  pct_prev: number | null
  rank_now: number | null
  rank_prev: number | null
  rank_change: number | null
  flow: number | null
  score: number | null
  n_members: number
  n_members_with_bars: number
}

export interface SectorRotation {
  status: 'ok' | 'no_data' | 'empty'
  reason?: string
  date?: string
  kind?: 'concept' | 'industry'
  basis?: string
  flow_field?: string | null
  flow_available?: boolean
  bucket_minutes?: number
  member_count?: number
  /** 内置属性板块排除名单 (供前端编辑器预填/恢复默认) */
  default_exclude_sectors?: string[]
  /** 自动活跃榜成员数上限 */
  max_auto_members?: number
  as_of?: string
  timeline: SectorRotationPoint[]
  /** 0 轴穿越事件 (全市场板块, 最新在前, 封顶 120 条) */
  cross_events?: SectorCrossEvent[]
  sectors: SectorRotationSector[]
  /** 热度板块 × 分钟桶涨幅矩阵 (行序同 sectors, 供热力图按分钟轮动展示) */
  series?: {
    buckets: string[]
    /** 展示板块名 (活跃榜 TopN 或自定义监控清单, 涨幅走势线模式共用) */
    sectors: string[]
    /** matrix[行][列] = 该板块该桶涨幅; 无行情为 null */
    matrix: (number | null)[][]
  }
  /** 全部板块清单按活跃度降序 (近 30 分钟成分股成交额合计; 量额缺失为 null 排后; 永不剔除) */
  universe?: SectorRotationUniverseItem[]
}

export interface SectorRotationUniverseItem {
  name: string
  pct_now: number | null
  activity: number | null
  n_members: number
  n_members_with_bars: number
  /** 被自动活跃榜过滤 (排除名单/成员数超限); 仅影响自动选取, 仍可手动加入自定义 */
  excluded?: boolean
}


// ===== 个股周期阶段 =====
export interface CycleStageMeta {
  id: number
  name: string
  color: string
  desc: string
  action: string
  count?: number
  high_conf?: number
}

export interface CycleRow {
  symbol: string
  name: string | null
  date: string
  close: number | null
  stage: number | null
  stage_name: string
  stage_conf: string | null
  stage_score: number | null
  stage_gap: number | null
  days_in_stage: number | null
  pos250: number | null
  vol_ratio20: number | null
  turnover_rank60: number | null
  atr_pct: number | null
  ret5: number | null
  ret20: number | null
  ma20: number | null
  ma60: number | null
  ma120: number | null
  cap_yi: number | null
  cap_group: string | null
  breakout: boolean | null
  breakout_signal: boolean | null
  signal_grade: string | null
}

export interface CycleScan {
  date: string
  total: number
  returned: number
  rows: CycleRow[]
}

export interface CycleSummary {
  date: string
  total: number
  stages: CycleStageMeta[]
  breakout: {
    total: number
    signal: number
    candidate: number
    by_grade: { name: string; count: number }[]
    by_cap: { name: string; count: number }[]
  } | null
  cap_groups: { name: string; count: number }[]
}

export interface CycleStock {
  symbol: string
  name: string | null
  current: CycleRow
  series: Pick<
    CycleRow,
    'date' | 'close' | 'stage' | 'stage_name' | 'stage_score' | 'stage_conf' | 'days_in_stage' | 'pos250' | 'vol_ratio20'
  >[]
  stage_meta: CycleStageMeta[]
}

/** 历史快照聚合: 某日各阶段股票数 */
export interface CycleHistoryPoint {
  date: string
  total: number
  /** key = 阶段 id (1-6), value = 当日该阶段股票数 */
  stages: Record<string, number>
}

export interface CycleHistory {
  /** 实际有快照的交易日数 */
  days: number
  series: CycleHistoryPoint[]
}

// ===== API surface =====
export interface TReplayBar { time: string; price: number; avg: number | null; vol: number }
export interface TReplayTrade {
  time: string
  action: 'buy' | 'sell' | 'blocked' | string
  leg?: 'open' | 'close' | 'signal' | string
  label: string
  detail?: string
  price: number
  qty: number
  amount?: number
  fee?: number
  cash?: number
  realized?: number
  round_pnl?: number | null
  position?: number | null
}
export interface TReplaySummary {
  base_shares?: number
  base_notional?: number
  rounds?: number
  wins?: number
  win_rate?: number | null
  trades?: number
  signals?: number
  blocked_t1?: number
  realized?: number
  open_mark?: number
  net_pnl?: number
  fees?: number
  gross?: number
  net_bp?: number
  gross_bp?: number
  max_dd_pct?: number
  overnight_shares?: number
  last_price?: number
}
export interface TReplayResponse {
  symbol: string
  date: string
  mode: string
  strategy_id: string | null
  available: boolean
  reason?: string
  bars: TReplayBar[]
  signals: { time: string; side: 'buy' | 'sell'; price: number; reason?: string }[]
  signal_meta?: { strategy?: string; name?: string; family?: string; base_pct_used?: number; auto_tuned?: boolean }
  trades: TReplayTrade[]
  summary: TReplaySummary
  strategies?: { id: string; name: string }[]
  coverage?: { dates: string[]; universe: string[] }
  cost?: Record<string, number>
}

// ===== 可转债打新助手（上市前） =====
export type CbStage = { key: string; label: string; count: number }

export type CbProgressStep = { date: string; label: string }

export type CbLifecycleStatus =
  | 'pending'
  /** 已过上市委、还没同意注册：价格生命周期已开始 */
  | 'passed'
  | 'tracking'
  | 'record_captured'
  | 'applied'
  | 'listed'
  | 'aborted'

export type CbLifecycleReturns = {
  /** 正股：上市委通过次日开盘买 → 配售日开盘卖（价格生命周期起点） */
  stock_ret_pass_to_apply: number | null
  /** 正股：同意注册次日开盘买 → 配售日开盘卖 */
  stock_ret_agree_to_apply: number | null
  /** 正股：股权登记日开盘买 → 配售日开盘卖 */
  stock_ret_record_to_apply: number | null
  /** 可转债：配售（面值 100）→ 上市日开盘卖 */
  cb_ret: number | null
  /** 每 100 元正股配债收益（元）= 百元含权 × cb_ret */
  alloc_ret: number | null
  adjusted: boolean
}

/** 价格生命周期：上市委通过起算，评分仍只在「同意注册」后开始，配售日冻结，上市日结束。 */
export type CbLifecycle = {
  status: CbLifecycleStatus
  /** 上市委通过日 */
  pass_dt: string | null
  /** 上市委通过次一交易日正股开盘价 */
  pass_next_open: number | null
  agree_dt: string | null
  record_dt: string | null
  apply_date: string | null
  list_date: string | null
  /** 同意注册次一个交易日开盘、登记日开盘、配售日开盘；正股不跟踪到上市 */
  agree_next_open: number | null
  record_open: number | null
  apply_open: number | null
  list_open_stock: number | null
  list_open_cb: number | null
  trend_score: number | null
  trend_flag: string | null
  trend_asof: string | null
  trend_frozen_at: string | null
  score: number | null
  returns: CbLifecycleReturns | null
}

export type CbIpoRow = {
  row_key: string
  bond_id: string
  bond_nm: string
  display_name: string
  stock_id: string
  stock_nm: string
  cb_type: string
  rating: string
  amount: number | null
  stock_price: number | null
  convert_price: number | null
  ma20_price: number | null
  pma_rt: number | null
  pb: number | null
  cb_amount: number | null
  apply10: number | null
  per_share: number | null
  record_dt: string | null
  record_price: number | null
  ration_rt: number | null
  online_amount: number | null
  lucky_draw_rt: number | null
  single_draw: number | null
  valid_apply: number | null
  underwriter_rt: number | null
  apply_date: string | null
  apply_cd: string | null
  ration_cd: string | null
  /** 上市日：已上市行才有（来源站上市后移出待发池，由生命周期库补） */
  list_date?: string | null
  /** 上市首日转债开盘价 */
  list_price?: number | null
  progress: string
  progress_dt: string | null
  progress_text: string
  progress_full: CbProgressStep[]
  stage: string
  stage_label: string
  /** 总分：抢权 60 + 走势 40；未到「同意注册」为 null（前端显示「—」）。 */
  score: number | null
  /** 抢权分（60 分制），始终可算，用于排序兜底。 */
  score_base: number
  trend_score: number | null
  trend_flag: 'up' | 'flat' | 'down' | 'bearish' | 'unknown' | string
  trend_asof: string | null
  lifecycle?: CbLifecycle
  good_flags: string[]
  risk_flags: string[]
}

export type CbIpoResponse = {
  fetched_at: string | null
  stale: boolean
  source: string
  /** 主源抓取时的登录态：cookie / anonymous / anonymous_after_cookie_fail */
  auth?: string
  /** true = 已降级到备用源（东财+同花顺），只覆盖已公告发行阶段 */
  partial?: boolean
  coverage_note?: string | null
  summary: {
    total: number
    applying: number
    /** 已上市（默认不进列表，仅作为可筛选入口） */
    listed?: number
    stages: CbStage[]
    avg_score: number | null
    scored?: number
  }
  /** 本次返回是否含已上市 */
  include_listed?: boolean
  count: number
  sort: string
  order: 'asc' | 'desc'
  rows: CbIpoRow[]
  disclaimer: string
  error?: string | null
}

export type CbParcelCalc = {
  apply10: number
  shares: number
  lots: number
  bonds: number
  parcel_value: number
  stock_cost: number
  bond_pnl: number
  stock_pnl: number
  net_pnl: number
  breakeven_cb_gain_pct: number | null
  assumptions: string[]
}

export type CbHealth = {
  ok: boolean
  count: number | null
  fetched_at: string | null
  age_seconds: number | null
  stale: boolean
  source?: string | null
  auth?: string | null
  partial?: boolean
  cookie_configured?: boolean
  last_error: string | null
}


export type CbDualLowRow = {
  rank: number
  code: string
  name: string | null
  stock_code: string | null
  stock_name: string | null
  price: number | null
  stock_price: number | null
  convert_price: number | null
  convert_value: number | null
  premium_rt: number | null
  dblow: number | null
  amount_est: number | null
  rating: string | null
  curr_iss_amt: number | null
  convert_dt: string | null
  maturity_dt: string | null
  redeem_dt: string | null
  adjust_count_days: number | null
  stale: boolean
}

export type CbDualLowResponse = {
  trade_date: string | null
  count: number
  pool_count: number
  n: number
  rows: CbDualLowRow[]
  market_temp: {
    total: number
    price_median: number | null
    premium_median: number | null
    discount_count: number
    low_premium_count: number
  } | null
  excluded: Record<string, number>
  filters: Record<string, unknown>
  note: string
  error?: string
}

export type CbEventTier = 'risk' | 'watch' | 'opportunity'
export type CbEventType = 'redeem' | 'downward_actual' | 'downward_proposal' | 'put'

export type CbEventItem = {
  code: string
  name: string
  stock_code: string
  event_type: CbEventType
  event_label: string
  tier: CbEventTier
  tier_label: string
  event_date: string
  notice_date: string
  status: string
  title: string
  summary: string
  action: string
  evidence: string
  metric_label: string | null
  metric_value: string | null
  change_pct: number | null
  announcement_id: string | null
  source_url: string | null
}

export type CbEventsResponse = {
  generated_at: string
  window: { start: string; end: string; days: number }
  count: number
  stats: {
    total: number
    risk: number
    watch: number
    opportunity: number
    by_type: Record<CbEventType, number>
  }
  tier: 'all' | CbEventTier
  event_type: 'all' | CbEventType
  items: CbEventItem[]
}

/** P4-1a 可转债条款风险提醒设置；默认关闭，只推强赎/下修实施。 */
export type CbAlertSettings = {
  enabled: boolean
  types: Array<'redeem' | 'downward_actual'>
  max_per_run: number
  window_days: number
  seen_count: number
  enabled_at: string | null
  last_run_at: string | null
}

export type CbKlineRow = {
  date: string
  open: number
  high: number
  low: number
  close: number
  volume: number | null
}

export type CbKlineResponse = {
  code: string
  count: number
  rows: CbKlineRow[]
}

export type CbIntradayResponse = {
  code: string
  date: string | null
  prev_close: number | null
  rows: MinuteKlineRow[]
  scale?: number
  note?: string
}

export type CbBacktestMetrics = {
  total_return: number
  annual_return: number
  max_drawdown: number
  sharpe: number | null
  volatility?: number | null
  calmar?: number | null
  avg_turnover: number | null
  avg_hold_ratio?: number | null
  rebalance_count: number
  win_rate?: number | null
  best_period?: number | null
  worst_period?: number | null
  cost_total?: number | null
  final_nav?: number | null
  bench_total_return: number | null
  excess_return?: number | null
  initial_capital?: number | null
  final_value?: number | null
  sh_total_return?: number | null
  excess_vs_sh?: number | null
  mdd_start?: string | null
  mdd_trough?: string | null
  mdd_recover_days?: number | null
  yearly: Record<string, number>
  monthly?: Record<string, Record<string, number>>
}

export type CbBacktestHolding = {
  date: string
  codes: string[]
  names: string[]
  turnover: number
  kept: number
  period_ret?: number
  buys: { code: string; name: string }[]
  sells: { code: string; name: string }[]
  items?: { code: string; name: string; entry: number | null; exit: number | null; ret: number | null }[]
}

export type CbBacktestParams = {
  n?: number
  rebalance?: 'weekly' | 'biweekly' | 'monthly'
  fee?: number
  conv_scale?: number
  start?: string
  end?: string
  min_rating?: string
  price_min?: number
  price_max?: number
  min_scale?: number
  buffer?: number
  initial_capital?: number
  sensitivity?: boolean
}

export type CbBacktestResult = {
  run_id?: string
  params: Record<string, unknown>
  metrics: CbBacktestMetrics
  equity: { date: string; nav: number; bench: number | null; sh?: number | null; value?: number | null }[]
  holdings: CbBacktestHolding[]
  note: string
  error?: string
  elapsed_s?: number
}

// ---- 股权关联 (P2, 读 data/equity/graph.sqlite) ----
export type EquityLayer =
  | 'controller'
  | 'controller_gov'
  | 'controller_stake'
  | 'group'
  | 'soe_group'
  | 'holder'
  | 'shareholder_listed'
  | 'holder_fin'
export type EquityNodeType = 'person' | 'channel' | 'qfii' | 'product' | 'gov' | 'industrial'

export interface EquityPeer {
  peer: string
  name: string | null
  industry: string | null
  layer: EquityLayer
  layer_label: string
  evidence: string
  weight: number
  /** 共同股东层：两侧同持的报告期数（其他层为 0/null） */
  hold_periods?: number | null
  /** 1 = 两侧首次进入相差 ≤1 个报告期（同步建仓） */
  sync_flag?: number | null
  /** 共同持有的起始报告期（两侧较晚的首次进入日），形如 2022-12-31 */
  since_period?: string | null
  /** 共同股东/资管层的股东 node_key：路径抽屉直接按 key 打开，不再靠名称反查 */
  via_key?: string | null
  /** 同持期数里最长的一段连续季度；小于 hold_periods 说明中间有断档 */
  run_periods?: number | null
  /** 近 8 期里对端股票被这名共同股东持有的季度（与抽屉 leg.timeline 同口径） */
  timeline?: string[]
  /** 近 8 期里两侧同时被这名股东持有的季度（timeline 的子集） */
  co_timeline?: string[]
  /** 全历史：这名股东在对端股票上的连续在册段（与抽屉 leg.own_runs 同口径） */
  own_runs?: { start: string; end: string; len: number }[]
  own_span?: { start: string; end: string } | null
  /** 全历史：两侧同时在册的连续段（own_runs 的子集） */
  co_runs?: { start: string; end: string; len: number }[]
  co_span?: { start: string; end: string } | null
}

export interface EquityHolder {
  holder_name: string
  node_type: EquityNodeType
  node_type_label: string
  identity?: string
  identity_label?: string
  subtype?: string
  subtype_label?: string
  ownership?: string
  ownership_label?: string
  ratio: number | null
  shares: number | null
  rank: number
  board: 'total' | 'float'
  node_key: string | null
  /** 上一期占比（%），无上期数据时为 null */
  prev_ratio?: number | null
  /** 较上期：新进 / 增持 / 减持 / 持平，无上期数据时为 null */
  chg_status?: string | null
}

export interface EquityController {
  controller_name: string
  controller_ratio: number | null
  layer: EquityLayer
  layer_label: string
  group_size: number
  node_key: string
}

export interface EquityLinkage {
  ok: boolean
  symbol: string
  name: string | null
  industry: string | null
  period_end: string | null
  /** 近 8 个报告期标签，旧到新；共同股东行的小时间轴据此对齐 */
  recent_periods?: string[]
  controller: EquityController[]
  peers: EquityPeer[]
  peer_total: number
  /** 未筛选的关联标的总数（筛选条「全部」计数） */
  peer_total_all?: number
  strong_total: number
  /** 去重后每层各有多少只（不受当前筛选影响） */
  peer_layers?: Partial<Record<EquityLayer, number>>
  filters?: { layers: EquityLayer[]; min_weight: number }
  holders: EquityHolder[]
}

export interface EquityHolderProfile {
  node_key: string
  display_name: string
  node_type: EquityNodeType
  node_type_label: string
  identity?: string
  identity_label?: string
  subtype?: string
  subtype_label?: string
  ownership?: string
  ownership_label?: string
  confidence?: string
  stocks: number
  total_ratio: number
}

export interface EquityHolderHolding {
  symbol: string
  name: string | null
  industry: string | null
  ratio: number | null
  shares: number | null
  rank: number | null
  period_end: string | null
  boards: ('total' | 'float')[]
  /** 该股东连续出现在前十大名单的报告期数（全历史） */
  periods?: number | null
  /** 首次进入前十大的报告期 */
  first_period?: string | null
  /** 出现过的季度标签，如 ["2025Q4","2026Q1"] */
  timeline?: string[]
  /** 全历史持有区间（连续段），用于「连续持有」下方的区间条 */
  runs?: { start: string; end: string; len: number }[]
  /** 持有区间整体跨度：首个到最后一个在册季度 */
  span?: { start: string; end: string } | null
}

export interface EquityHolderDetail {
  ok: boolean
  holder: EquityHolderProfile
  holdings: EquityHolderHolding[]
  holding_total: number
  sum_ratio: number
  max_ratio: number | null
  /** 最近一期已不在名单里的股票（清仓/退出前十大） */
  exits?: {
    symbol: string
    name: string | null
    industry: string | null
    periods: number
    last_period: string
    timeline?: string[]
    runs?: { start: string; end: string; len: number }[]
    span?: { start: string; end: string } | null
  }[]
  exit_total?: number
  /** 最近 8 个季度标签，时间轴列的坐标轴 */
  recent_periods?: string[]
}

export interface EquityHolderPathLeg {
  symbol: string
  name: string | null
  industry: string | null
  ratio: number | null
  rank: number | null
  periods: number
  /** 与本股同时上榜的季度数（交集） */
  co_periods?: number
  /** 交集里最长连续段 */
  co_run?: number | null
  first_period: string | null
  last_period: string | null
  /** 最新报告期仍在名单里 */
  still_held: boolean
  /** 是否就是起点股票 */
  is_subject: boolean
  /** 与起点首次进入相差 ≤1 个报告期 */
  sync: boolean
  /** 首次进入报告期与起点的间隔（期数），未知为 null */
  first_delta: number | null
  /** 与起点同一期退出 */
  exit_sync: boolean
  /** 近 8 个报告期里该股东在册的季度标签（如 2025Q1），与股东页时间轴同口径 */
  timeline?: string[]
  /** 近 8 期里与本股同持的季度标签（timeline 的子集） */
  co_timeline?: string[]
  /** 全历史同持区间（连续段），用于抽屉里的区间条 */
  co_runs?: { start: string; end: string; len: number }[]
  /** 同持区间整体跨度：首个到最后一个同持季度 */
  co_span?: { start: string; end: string } | null
  /** 全历史在册区间：该股东自己在这只股票上的连续持有段（不要求本股同期在册） */
  own_runs?: { start: string; end: string; len: number }[]
  /** 在册区间整体跨度 */
  own_span?: { start: string; end: string } | null
}

export interface EquityHolderPath {
  ok: boolean
  symbol: string
  holder: EquityHolderProfile
  subject: {
    symbol: string
    name: string | null
    industry: string | null
    ratio: number | null
    rank: number | null
    periods?: number | null
    first_period?: string | null
    last_period?: string | null
    still_held: boolean
  }
  legs: EquityHolderPathLeg[]
  summary: { total: number; still_held: number; sync: number; exited: number }
  period_end: string | null
  /** 近 8 个报告期标签，旧到新 */
  recent_periods?: string[]
}

export interface EquityGroup {
  controller_name: string
  layer: EquityLayer
  layer_label: string
  members: number
  stocks: { symbol: string; name: string | null; industry: string | null }[]
}

export interface EquityStats {
  ok: boolean
  period_end: string | null
  pairs: number
  by_layer: Partial<Record<EquityLayer, number>>
  strong_pairs: number
  stocks_with_peers: number
  stocks_with_controller: number
  groups: number
  nodes: number
  built_at: string | null
  controllers: Record<string, unknown>
}

export const api = {
  health: () => request<{ status: string; version: string; mode: string }>('/health'),
  // ===== 可转债打新助手（上市前） =====
  cbIpo: (
    params: {
      stage?: string
      q?: string
      sort?: string
      order?: 'asc' | 'desc'
      refresh?: boolean
      includeListed?: boolean
    } = {},
  ) => {
    const qs = new URLSearchParams()
    if (params.stage && params.stage !== 'all') qs.set('stage', params.stage)
    if (params.q) qs.set('q', params.q)
    if (params.sort) qs.set('sort', params.sort)
    if (params.order) qs.set('order', params.order)
    if (params.refresh) qs.set('refresh', 'true')
    if (params.includeListed) qs.set('include_listed', 'true')
    const s = qs.toString()
    return request<CbIpoResponse>(`/api/convertible-bond/ipo${s ? `?${s}` : ''}`)
  },
  cbIpoSummary: () =>
    request<{
      fetched_at: string | null
      stale: boolean
      summary: CbIpoResponse['summary']
      disclaimer: string
    }>('/api/convertible-bond/ipo/summary'),
  cbIpoCalc: (params: {
    apply10: number
    shares: number
    stock_price: number
    cb_gain_pct?: number
    stock_move_pct?: number
  }) => {
    const qs = new URLSearchParams({
      apply10: String(params.apply10),
      shares: String(params.shares),
      stock_price: String(params.stock_price),
    })
    if (params.cb_gain_pct != null) qs.set('cb_gain_pct', String(params.cb_gain_pct))
    if (params.stock_move_pct != null) qs.set('stock_move_pct', String(params.stock_move_pct))
    return request<CbParcelCalc>(`/api/convertible-bond/ipo/calc?${qs.toString()}`)
  },
  cbIpoRefresh: () =>
    request<{
      ok: boolean
      fetched_at: string | null
      stale: boolean
      total: number | null
      error: string | null
    }>('/api/convertible-bond/ipo/refresh', { method: 'POST' }),
  cbHealth: () => request<CbHealth>('/api/convertible-bond/health'),
  cbDualLow: (params: {
    n?: number
    min_rating?: string
    price_min?: number
    price_max?: number
    min_scale?: number
    min_amount?: number
    exclude_redeem?: boolean
    exclude_not_convertible?: boolean
    refresh?: boolean
  } = {}) => {
    const qs = new URLSearchParams()
    if (params.n != null) qs.set('n', String(params.n))
    if (params.min_rating) qs.set('min_rating', params.min_rating)
    if (params.price_min != null) qs.set('price_min', String(params.price_min))
    if (params.price_max != null) qs.set('price_max', String(params.price_max))
    if (params.min_scale != null) qs.set('min_scale', String(params.min_scale))
    if (params.min_amount != null) qs.set('min_amount', String(params.min_amount))
    if (params.exclude_redeem != null) qs.set('exclude_redeem', String(params.exclude_redeem))
    if (params.exclude_not_convertible != null) qs.set('exclude_not_convertible', String(params.exclude_not_convertible))
    if (params.refresh) qs.set('refresh', 'true')
    const q = qs.toString()
    return request<CbDualLowResponse>(`/api/convertible-bond/dual-low${q ? `?${q}` : ''}`)
  },
  cbDualLowBacktest: (params: CbBacktestParams = {}) => {
    const qs = new URLSearchParams()
    if (params.n != null) qs.set('n', String(params.n))
    if (params.rebalance) qs.set('rebalance', params.rebalance)
    if (params.fee != null) qs.set('fee', String(params.fee))
    if (params.conv_scale != null) qs.set('conv_scale', String(params.conv_scale))
    if (params.start) qs.set('start', params.start)
    if (params.end) qs.set('end', params.end)
    if (params.min_rating) qs.set('min_rating', params.min_rating)
    if (params.price_min != null) qs.set('price_min', String(params.price_min))
    if (params.price_max != null) qs.set('price_max', String(params.price_max))
    if (params.min_scale != null) qs.set('min_scale', String(params.min_scale))
    if (params.buffer != null) qs.set('buffer', String(params.buffer))
    if (params.initial_capital != null) qs.set('initial_capital', String(params.initial_capital))
    if (params.sensitivity) qs.set('sensitivity', 'true')
    const q = qs.toString()
    return request<CbBacktestResult | { window: string; scales: Record<string, CbBacktestMetrics> }>(`/api/convertible-bond/dual-low/backtest${q ? `?${q}` : ''}`)
  },
  cbEvents: (params: {
    days?: number
    tier?: 'all' | CbEventTier
    type?: 'all' | CbEventType
  } = {}) => {
    const qs = new URLSearchParams()
    if (params.days != null) qs.set('days', String(params.days))
    if (params.tier && params.tier !== 'all') qs.set('tier', params.tier)
    if (params.type && params.type !== 'all') qs.set('type', params.type)
    const q = qs.toString()
    return request<CbEventsResponse>(`/api/convertible-bond/events${q ? `?${q}` : ''}`)
  },
  cbAlertSettings: () =>
    request<CbAlertSettings>('/api/convertible-bond/alert-settings'),
  updateCbAlertSettings: (enabled: boolean) =>
    request<CbAlertSettings>('/api/convertible-bond/alert-settings', {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  cbKline: (code: string, days = 400) =>
    request<CbKlineResponse>(`/api/convertible-bond/kline?code=${encodeURIComponent(code)}&days=${days}`),
  cbIntraday: (code: string, scale = 5) =>
    request<CbIntradayResponse>(`/api/convertible-bond/intraday?code=${encodeURIComponent(code)}&scale=${scale}`),
  // ===== 个股周期阶段 =====
  cycleStages: () =>
    request<{ stages: CycleStageMeta[]; backtest: Record<string, unknown> }>('/api/cycle/stages'),
  cycleSummary: () => request<CycleSummary>('/api/cycle/summary'),
  cycleScan: (params: {
    q?: string | null
    stage?: number | null
    cap_group?: string | null
    conf?: string | null
    signal_only?: boolean
    grade?: string | null
    limit?: number
    order_by?: string
  } = {}) => {
    const q = new URLSearchParams()
    if (params.q) q.set('q', params.q)
    if (params.stage != null) q.set('stage', String(params.stage))
    if (params.cap_group) q.set('cap_group', params.cap_group)
    if (params.conf) q.set('conf', params.conf)
    if (params.signal_only) q.set('signal_only', 'true')
    if (params.grade) q.set('grade', params.grade)
    if (params.limit) q.set('limit', String(params.limit))
    if (params.order_by) q.set('order_by', params.order_by)
    const qs = q.toString()
    return request<CycleScan>(`/api/cycle/scan${qs ? `?${qs}` : ''}`)
  },
  cycleStock: (symbol: string, days = 180) =>
    request<CycleStock>(`/api/cycle/stock/${encodeURIComponent(symbol)}?days=${days}`),
  cycleRefresh: () =>
    request<{ ok: boolean; message: string }>('/api/cycle/scan/run', { method: 'POST', timeoutMs: COMPUTE_REQUEST_TIMEOUT_MS }),
  cycleScanStatus: () =>
    request<{ running: boolean; last: Record<string, unknown> | null; error: string | null }>('/api/cycle/scan/status'),
  /** 每日各阶段股票数(历史快照聚合) */
  cycleHistory: (days = 120) =>
    request<CycleHistory>(`/api/cycle/history?days=${days}`),

  // ===== 消息面 (快讯/个股新闻/公告) =====
  newsFlash: (params?: { limit?: number; sources?: string }) => {
    const q = new URLSearchParams()
    if (params?.limit) q.set('limit', String(params.limit))
    if (params?.sources) q.set('sources', params.sources)
    const qs = q.toString()
    return request<NewsPayload>(`/api/news/flash${qs ? `?${qs}` : ''}`)
  },
  newsStock: (symbol: string, limit = 20) =>
    request<NewsPayload>(`/api/news/stock?symbol=${encodeURIComponent(symbol)}&limit=${limit}`),
  newsAnnouncements: (symbol: string, limit = 20) =>
    request<NewsPayload>(`/api/news/announcements?symbol=${encodeURIComponent(symbol)}&limit=${limit}`),

  // ===== Auth (访问认证) =====
  authStatus: () =>
    request<{ configured: boolean; authenticated: boolean }>('/api/auth/status'),
  authSetup: (password: string) =>
    request<{ ok: boolean }>('/api/auth/setup', {
      method: 'POST',
      body: JSON.stringify({ password }),
    }),
  authLogin: (password: string) =>
    request<{ ok: boolean }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ password }),
    }),
  authLogout: () =>
    request<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  authChangePassword: (oldPassword: string, newPassword: string) =>
    request<{ ok: boolean }>('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
    }),

  // ===== Accounts (多用户账号体系: 邮箱注册 + 三级权限) =====
  accountStatus: () =>
    request<{ initialized: boolean; authenticated: boolean; user: AccountUser | null }>('/api/accounts/status'),
  /** 注册：不直接发放会话，返回 need_verify；验证码由后端一并发出 */
  accountRegister: (email: string, password: string, inviteCode?: string) =>
    request<{ user: AccountUser; need_verify: boolean; sent: boolean; dev_code?: string | null }>(
      '/api/accounts/register',
      {
        method: 'POST',
        body: JSON.stringify({ email, password, invite_code: inviteCode || undefined }),
      },
    ),
  accountLogin: (email: string, password: string) =>
    request<{ user: AccountUser }>('/api/accounts/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
    }),
  accountLogout: () =>
    request<{ ok: boolean }>('/api/accounts/logout', { method: 'POST' }),
  accountMe: () =>
    request<{ user: AccountUser }>('/api/accounts/me'),
  accountChangePassword: (oldPassword: string, newPassword: string) =>
    request<{ ok: boolean }>('/api/accounts/change-password', {
      method: 'POST',
      body: JSON.stringify({ old_password: oldPassword, new_password: newPassword }),
    }),
  /** 发送邮箱验证码（需登录）。SMTP 未配置时返回 dev_code（开发模式） */
  /** 发送邮箱验证码（已登录；未登录可传 email 重发）。SMTP 未配置时返回 dev_code */
  accountSendVerify: (email?: string) =>
    request<{ ok: boolean; already_verified?: boolean; sent?: boolean; dev_code?: string }>(
      '/api/accounts/send-verify',
      { method: 'POST', body: JSON.stringify(email ? { email } : {}) },
    ),
  /** 提交邮箱验证码：已登录直接验证；未登录带 email，成功后后端补发会话 */
  accountVerifyEmail: (code: string, email?: string) =>
    request<{ ok: boolean; already_verified?: boolean }>('/api/accounts/verify-email', {
      method: 'POST',
      body: JSON.stringify(email ? { code, email } : { code }),
    }),
  /** 忘记密码：向已验证邮箱发送重置验证码（统一返回 ok 防枚举） */
  accountForgotPassword: (email: string) =>
    request<{ ok: boolean; dev_code?: string | null }>('/api/accounts/forgot-password', {
      method: 'POST',
      body: JSON.stringify({ email }),
    }),
  /** 验证码 + 新密码完成重置 */
  accountResetPassword: (email: string, code: string, newPassword: string) =>
    request<{ ok: boolean }>('/api/accounts/reset-password', {
      method: 'POST',
      body: JSON.stringify({ email, code, new_password: newPassword }),
    }),

  // ===== Admin (管理员用户管理) =====
  adminListUsers: () =>
    request<{ users: AccountUser[] }>('/api/admin/users'),
  adminUpdateUser: (id: number, patch: { role?: 'admin' | 'pro' | 'free'; is_active?: boolean }) =>
    request<{ user: AccountUser }>(`/api/admin/users/${id}`, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    }),
  adminGrantPro: (id: number, days: number) =>
    request<{ user: AccountUser }>(`/api/admin/users/${id}/grant-pro`, {
      method: 'POST',
      body: JSON.stringify({ days }),
    }),
  // ===== Admin 邀请码 =====
  adminListInviteCodes: () =>
    request<{
      codes: InviteCodeRow[]
      stats: InviteCodeStats
      legacy_code: string | null
    }>('/api/admin/invite-codes'),
  adminCreateInviteCodes: (count: number, note: string, maxUses: number) =>
    request<{ codes: InviteCodeRow[]; stats: InviteCodeStats }>('/api/admin/invite-codes', {
      method: 'POST',
      body: JSON.stringify({ count, note, max_uses: maxUses }),
    }),
  adminUpdateInviteCode: (id: number, disabled: boolean) =>
    request<{ ok: boolean; stats: InviteCodeStats }>(`/api/admin/invite-codes/${id}`, {
      method: 'PATCH',
      body: JSON.stringify({ disabled }),
    }),
  adminDisableLegacyInviteCode: () =>
    request<{ ok: boolean; removed_file: boolean; env_configured: boolean }>(
      '/api/admin/invite-codes/legacy',
      { method: 'DELETE' },
    ),
  // ===== Admin 配额默认额度 =====
  adminQuotaDefaults: () =>
    request<{ defaults: Record<string, { ai_daily: number; backtest_monthly: number }> }>(
      '/api/admin/quota-defaults',
    ),
  adminSetQuotaDefaults: (body: { role: string; ai_daily: number; backtest_monthly: number }) =>
    request<{ ok: boolean; defaults: Record<string, { ai_daily: number; backtest_monthly: number }> }>(
      '/api/admin/quota-defaults',
      { method: 'PUT', body: JSON.stringify(body) },
    ),
  // ===== Admin 运营看板 (P2-1) =====
  adminOpsSummary: () => request<AdminOpsSummary>('/api/admin/ops/summary'),

  settings: () => request<SettingsState>('/api/settings'),
  saveTickflowKey: (api_key: string) =>
    request<SaveTickflowKeyResult>('/api/settings/tickflow-key', {
      method: 'POST',
      body: JSON.stringify({ api_key }),
    }),
  clearTickflowKey: () =>
    request<any>('/api/settings/tickflow-key', { method: 'DELETE' }),

  /** 标记首次使用向导完成（持久化到后端 preferences） */
  completeOnboarding: () =>
    request<{ ok: boolean; onboarding_completed: boolean }>(
      '/api/settings/onboarding/complete', { method: 'POST' },
    ),

  // ===== 做T分时信号 (A档) 参数 =====
  tSignalsPrefs: () => request<TSignalPrefsState>('/api/settings/preferences/t-signals'),
  updateTSignalsPrefs: (body: Partial<TSignalPrefsState>) =>
    request<TSignalPrefsState>('/api/settings/preferences/t-signals', {
      method: 'PUT',
      body: JSON.stringify(body),
    }),

  /** 保存 AI 配置 */
  saveAiSettings: (ai: { provider?: string; base_url?: string; api_key?: string; model?: string; reasoning_effort?: string; codex_command?: string; codex_reasoning_effort?: string; user_agent?: string; max_output_tokens?: number; context_window?: number; round_checkpoint?: number }) =>
    request<{ ok: boolean; ai_provider?: string; ai_model?: string; ai_openai_model?: string; ai_reasoning_effort?: string; ai_codex_model?: string; ai_codex_command?: string; ai_codex_reasoning_effort?: string; ai_configured?: boolean; ai_max_output_tokens?: number; ai_context_window?: number; ai_round_checkpoint?: number }>('/api/settings/ai', {
      method: 'POST',
      body: JSON.stringify(ai),
    }),

  /** 一键清空 AI 配置(保留自定义 UA) */
  clearAiSettings: () =>
    request<{ ok: boolean }>('/api/settings/ai', { method: 'DELETE' }),

  /** 赞助商(RunningHub)模型列表(后端代理, 规避其网关按 Origin 过滤) */
  sponsorModels: () =>
    request<{ models: string[] }>('/api/settings/ai/sponsor-models'),

  // ===== AI 模型库 (管理员可保存多个模型并切换) =====
  aiProfiles: () => request<AiProfilesState>('/api/settings/ai/profiles'),
  createAiProfile: (body: AiProfileInput) =>
    request<{ profile: AiProfile; active_id: string }>('/api/settings/ai/profiles', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateAiProfile: (id: string, body: AiProfileInput) =>
    request<{ profile: AiProfile; active_id: string }>(`/api/settings/ai/profiles/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),
  deleteAiProfile: (id: string) =>
    request<{ active_id: string; deleted: string }>(`/api/settings/ai/profiles/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),
  activateAiProfile: (id: string) =>
    request<{ active_id: string; profile: AiProfile }>(`/api/settings/ai/profiles/${encodeURIComponent(id)}/activate`, {
      method: 'POST',
    }),

  // ===== API Token 管理 (开放层; 仅 UI 会话可达) =====
  apiTokensList: () =>
    request<{ tokens: ApiTokenRecord[] }>('/api/settings/api-tokens'),

  /** 创建 Token — 明文只在本次响应出现一次 */
  apiTokenCreate: (name: string, scopes: string[]) =>
    request<{ token: ApiTokenRecord; plaintext: string }>('/api/settings/api-tokens', {
      method: 'POST',
      body: JSON.stringify({ name, scopes }),
    }),

  apiTokenRevoke: (id: string) =>
    request<{ status: string; id: string }>(`/api/settings/api-tokens/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),

  preferences: () => request<Preferences>('/api/settings/preferences'),
  dataSources: () => request<DataSourcesResponse>('/api/settings/data-sources'),
  capabilityMatrix: () => request<CapabilityMatrix>('/api/settings/capability-matrix'),
  dataSource: (name: string) => request<CustomSourceConfig>(`/api/settings/data-sources/${encodeURIComponent(name)}`),
  saveDataSource: (config: CustomSourceConfig) =>
    request<DataSourcesResponse>('/api/settings/data-sources', {
      method: 'POST',
      body: JSON.stringify(config),
    }),
  deleteDataSource: (name: string) =>
    request<DataSourcesResponse>(`/api/settings/data-sources/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  reloadDataSources: () => request<DataSourcesResponse>('/api/settings/data-sources/reload', { method: 'POST' }),
  installPlugin: (name: string) => {
    // npm install 可能耗时较长, 用 6 分钟超时
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 360_000)
    return request<DataSourcesResponse & { install_ok: boolean; install_message: string }>(
      `/api/settings/plugins/${encodeURIComponent(name)}/install`,
      { method: 'POST', signal: controller.signal },
    ).finally(() => clearTimeout(timer))
  },
  uninstallPlugin: (name: string) =>
    request<DataSourcesResponse & { uninstall_ok: boolean; uninstall_message: string }>(
      `/api/settings/plugins/${encodeURIComponent(name)}/install`,
      { method: 'DELETE' },
    ),
  savePluginKey: (plugin: string, apiKey: string) => {
    // 先探后存: 后端会用候选 Key 实探一次, 探测超时 10s + 余量
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), 30_000)
    return request<PluginKeyResult>('/api/settings/plugin-key', {
      method: 'POST',
      body: JSON.stringify({ plugin, api_key: apiKey }),
      signal: controller.signal,
    }).finally(() => clearTimeout(timer))
  },
  clearPluginKey: (plugin: string) =>
    request<PluginKeyResult>(`/api/settings/plugin-key/${encodeURIComponent(plugin)}`, { method: 'DELETE' }),
  testDataSource: (
    provider: string,
    dataset: string,
    symbols?: string[],
    config?: CustomSourceConfig,
  ) =>
    request<DataSourceTestResult>('/api/settings/data-sources/test', {
      method: 'POST',
      body: JSON.stringify({ provider, dataset, symbols, config }),
    }),
  updateDataProviders: (cfg: Partial<Pick<Preferences, ProviderField>>) =>
    request<Pick<Preferences, ProviderField>>(
      '/api/settings/preferences/data-providers',
      { method: 'PUT', body: JSON.stringify(cfg) },
    ),
  updateDataSourceJobTimeouts: (dataSourceJobTimeoutS: number, dataSourceLongJobTimeoutS: number) =>
    request<Pick<Preferences, 'data_source_job_timeout_s' | 'data_source_long_job_timeout_s'>>(
      '/api/settings/preferences/data-source-job-timeouts',
      {
        method: 'PUT',
        body: JSON.stringify({
          data_source_job_timeout_s: dataSourceJobTimeoutS,
          data_source_long_job_timeout_s: dataSourceLongJobTimeoutS,
        }),

      },
    ),

  /** 分时批量响应 gzip 压缩开关 (网络设置) — 逐请求即时生效 */
  updateMinuteBatchCompress: (enabled: boolean) =>
    request<Pick<Preferences, 'minute_batch_compress'>>('/api/settings/preferences/minute-batch-compress', {
      method: 'PUT',
      body: JSON.stringify({ minute_batch_compress: enabled }),
    }),

  /** 日K批量响应 gzip 压缩开关 (与分时独立) — 逐请求即时生效 */
  updateDailyBatchCompress: (enabled: boolean) =>
    request<Pick<Preferences, 'daily_batch_compress'>>('/api/settings/preferences/daily-batch-compress', {
      method: 'PUT',
      body: JSON.stringify({ daily_batch_compress: enabled }),
    }),
  updateMinuteSync: (enabled: boolean, days: number, segmentDays?: number) =>
    request<Preferences>('/api/settings/preferences/minute-sync', {
      method: 'PUT',
      body: JSON.stringify({
        minute_sync_enabled: enabled,
        minute_sync_days: days,
        ...(segmentDays != null ? { minute_sync_segment_days: segmentDays } : {}),
      }),
    }),

  /** 全量分钟 (盘中全市场分钟落盘) 服务状态 (按能力路由: TickFlow Expert 或声明 full_minute 的插件/自定义源) */
  minuteRefreshStatus: () =>
    request<{
      available: boolean
      enabled?: boolean
      running?: boolean
      /** 读侧 freshness: 本地分区正被服务持续写入 (前端据此切本地读/解除截断) */
      healthy?: boolean
      provider?: string
      provider_effective?: string
      repair_only?: boolean
      interval_seconds?: number
      capability_ok?: boolean
      in_trading_hours?: boolean
      gate_reason?: string | null
      rounds?: number
      last_round_at?: number | null
      last_round_ms?: number | null
      last_rows?: number
      last_symbols?: number
      last_requests?: number
      next_round_at?: number | null
      last_error?: string | null
    }>('/api/settings/minute-refresh/status'),
  updatePipelinePullTypes: (cfg: Partial<Pick<Preferences, 'pipeline_pull_a_share' | 'pipeline_pull_etf' | 'pipeline_pull_index'>>) =>
    request<{
      pipeline_pull_a_share: boolean
      pipeline_pull_etf: boolean
      pipeline_pull_index: boolean
    }>('/api/settings/preferences/pipeline-pull-types', {
      method: 'PUT',
      body: JSON.stringify(cfg),
    }),
  updatePipelineRegimeEnabled: (enabled: boolean) =>
    request<{ pipeline_regime_enabled: boolean }>('/api/settings/preferences/pipeline-regime-enabled', {
      method: 'PUT',
      body: JSON.stringify({ pipeline_regime_enabled: enabled }),
    }),
  updateRegimeBatchParams: (params: { batch_days?: number; warmup_days?: number }) =>
    request<{ regime_batch_days: number; regime_warmup_days: number }>('/api/settings/preferences/regime-batch-params', {
      method: 'PUT',
      body: JSON.stringify(params),
    }),
  updatePipelineIndexSymbols: (symbols: string) =>
    request<{ pipeline_index_symbols: string }>('/api/settings/preferences/pipeline-index-symbols', {
      method: 'PUT',
      body: JSON.stringify({ symbols }),
    }),
  updateRealtimeQuotes: (enabled: boolean) =>
    request<{ realtime_quotes_enabled: boolean; realtime_allowed?: boolean; mode?: string; error?: string }>('/api/settings/preferences/realtime-quotes', {
      method: 'PUT',
      body: JSON.stringify({ realtime_quotes_enabled: enabled }),
    }),
  updateRealtimeQuoteScope: (cfg: Partial<Pick<Preferences, 'realtime_pull_stock' | 'realtime_pull_etf'>>) =>
    request<Partial<Preferences>>('/api/settings/preferences/realtime-quote-scope', {
      method: 'PUT',
      body: JSON.stringify(cfg),
    }),
  updateWatchlistGroupsInNav: (enabled: boolean) =>
    request<{ watchlist_groups_in_nav: boolean }>('/api/settings/preferences/watchlist-groups-in-nav', {
      method: 'PUT',
      body: JSON.stringify({ watchlist_groups_in_nav: enabled }),
    }),
  quoteStatus: () =>
    request<{
      enabled: boolean
      running: boolean
      paused?: boolean
      mode?: 'none' | 'watchlist' | 'full_market'
      realtime_allowed?: boolean
      interval_s: number
      symbol_count: number
      watchlist_symbol_count?: number
      index_symbol_count?: number
      etf_symbol_count?: number
      quote_age_ms: number | null
      is_trading_hours: boolean
      is_polling_window?: boolean
      market_phase?: string
      final_sync_done?: boolean
      final_sync_failed?: string | null
      last_fetch_ms: number | null
    }>('/api/intraday/status'),
  quoteInterval: () =>
    request<{ interval: number; min_interval: number; max_interval: number }>(
      '/api/settings/preferences/quote-interval',
    ),
  updateQuoteInterval: (interval: number) =>
    request<{ interval: number; min_interval: number; max_interval: number }>(
      '/api/settings/preferences/quote-interval',
      { method: 'PUT', body: JSON.stringify({ interval }) },
    ),
  intradayRefresh: () => request<{ status: string }>('/api/intraday/refresh', { method: 'POST' }),
  indexQuotes: (symbols?: string[]) =>
    request<{ rows: IndexQuote[]; count: number; source?: string }>(
      `/api/intraday/indices${symbols?.length ? `?symbols=${encodeURIComponent(symbols.join(','))}` : ''}`,
    ),
  updateRealtimeMonitorConfig: (cfg: {
    sse_refresh_pages?: Record<string, boolean>
    strategy_monitor_enabled?: boolean
    strategy_monitor_ids?: string[]
    screener_auto_run?: boolean
    minute_intraday_refresh?: boolean
    minute_intraday_refresh_interval?: number
    monitor_ext_fields?: { concept: MonitorExtFieldItem | null; industry: MonitorExtFieldItem | null }
  }) =>
    request<{
      sse_refresh_pages: Record<string, boolean>
      strategy_monitor_enabled: boolean
      strategy_monitor_ids: string[]
      screener_auto_run: boolean
      minute_intraday_refresh: boolean
      minute_intraday_refresh_interval: number
      monitor_ext_fields: { concept: MonitorExtFieldItem | null; industry: MonitorExtFieldItem | null }
    }>('/api/settings/preferences/realtime-monitor', {
      method: 'PUT',
      body: JSON.stringify(cfg),
    }),
  updateSystemNotify: (enabled: boolean) =>
    request<{ system_notify_enabled: boolean }>('/api/settings/preferences/system-notify', {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  updateFeishuWebhook: (url: string, secret: string = '') =>
    request<{ feishu_webhook_url: string; feishu_webhook_secret: string }>('/api/settings/preferences/feishu-webhook', {
      method: 'PUT',
      body: JSON.stringify({ url, secret }),
    }),
  updateWecomWebhook: (url: string) =>
    request<{ wecom_webhook_url: string }>('/api/settings/preferences/wecom-webhook', {
      method: 'PUT',
      body: JSON.stringify({ url }),
    }),
  updateCustomWebhook: (url: string, secret?: string) =>
    request<{ custom_webhook_url: string; custom_webhook_secret_set: boolean }>('/api/settings/preferences/custom-webhook', {
      method: 'PUT',
      body: JSON.stringify({ url, ...(secret !== undefined ? { secret } : {}) }),
    }),
  updateEmailSmtp: (config: EmailSmtpConfig, password?: string) =>
    request<{ email_smtp_config: EmailSmtpConfig; email_smtp_password_set: boolean }>('/api/settings/preferences/email-smtp', {
      method: 'PUT',
      body: JSON.stringify({ ...config, ...(password !== undefined ? { password } : {}) }),
    }),
  sendTestWebhook: (channel: 'feishu' | 'wecom' | 'custom' | 'email') =>
    request<{ ok: boolean; detail: string }>('/api/settings/preferences/webhook-test', {
      method: 'POST',
      body: JSON.stringify({ channel }),
    }),
  updateWecomBot: (botId: string, secret: string, enabled: boolean = true) =>
    request<{
      wecom_bot_id: string
      wecom_bot_secret: string
      wecom_bot_enabled: boolean
      wecom_bot_status: WecomBotStatus
    }>('/api/settings/preferences/wecom-bot', {
      method: 'PUT',
      body: JSON.stringify({ bot_id: botId, secret, enabled }),
    }),
  toggleWecomBot: (enabled: boolean) =>
    request<{ wecom_bot_enabled: boolean; wecom_bot_status: WecomBotStatus }>('/api/settings/preferences/wecom-bot-toggle', {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  updateWebhookDefault: (enabled: boolean) =>
    request<{ webhook_enabled_default: boolean }>('/api/settings/preferences/webhook-enabled-default', {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  updateWebhookDefaultChannels: (channels: string[]) =>
    request<{ webhook_default_channels: string[] }>('/api/settings/preferences/webhook-default-channels', {
      method: 'PUT',
      body: JSON.stringify({ channels }),
    }),
  updatePipelineSchedule: (hour: number, minute: number) =>
    request<{ hour: number; minute: number }>('/api/settings/preferences/pipeline-schedule', {
      method: 'PUT',
      body: JSON.stringify({ hour, minute }),
    }),
  updateReviewSchedule: (enabled: boolean, hour: number, minute: number) =>
    request<{ enabled: boolean; hour: number; minute: number }>('/api/settings/preferences/review-schedule', {
      method: 'PUT',
      body: JSON.stringify({ enabled, hour, minute }),
    }),
  updateReviewPush: (channels: string[], mode?: 'auto' | 'manual') =>
    request<{ review_push_channels: string[]; review_push_mode: 'auto' | 'manual' }>('/api/settings/preferences/review-push', {
      method: 'PUT',
      body: JSON.stringify({ channels, mode: mode ?? null }),
    }),
  updateDepthPollingInterval: (interval: number) =>
    request<{ depth_polling_interval: number }>('/api/settings/preferences/depth-polling-interval', {
      method: 'PUT',
      body: JSON.stringify({ interval }),
    }),
  updateLimitLadderMonitor: (enabled: boolean) =>
    request<{ limit_ladder_monitor_enabled: boolean }>('/api/settings/preferences/limit-ladder-monitor', {
      method: 'PUT',
      body: JSON.stringify({ enabled }),
    }),
  runLimitLadderFix: () =>
    request<{ ok: boolean; count: number; msg: string }>('/api/settings/preferences/limit-ladder-monitor/run', {
      method: 'POST',
    }),
  updateDepthFinalizeTime: (hour: number, minute: number) =>
    request<{ hour: number; minute: number }>('/api/settings/preferences/depth-finalize-time', {
      method: 'PUT',
      body: JSON.stringify({ hour, minute }),
    }),
  saveNavOrder: (nav_order: string[]) =>
    request<{ nav_order: string[] }>('/api/settings/preferences/nav-order', {
      method: 'PUT',
      body: JSON.stringify({ nav_order }),
    }),
  saveNavHidden: (nav_hidden: string[]) =>
    request<{ nav_hidden: string[] }>('/api/settings/preferences/nav-hidden', {
      method: 'PUT',
      body: JSON.stringify({ nav_hidden }),
    }),
  /** 保存看板自定义布局; layout=null 恢复默认布局 */
  saveDashboardLayout: (layout: Preferences['dashboard_layout']) =>
    request<{ dashboard_layout: Preferences['dashboard_layout'] }>('/api/settings/preferences/dashboard-layout', {
      method: 'PUT',
      body: JSON.stringify({ layout }),
    }),
  updateInstrumentsSchedule: (hour: number, minute: number) =>
    request<{ hour: number; minute: number }>('/api/settings/preferences/instruments-schedule', {
      method: 'PUT',
      body: JSON.stringify({ hour, minute }),
    }),
  updateEnrichedBatchSize: (size: number) =>
    request<{ enriched_batch_size: number }>('/api/settings/preferences/enriched-batch-size', {
      method: 'PUT',
      body: JSON.stringify({ size }),
    }),
  updateIndexDailyBatchSize: (size: number) =>
    request<{ index_daily_batch_size: number }>('/api/settings/preferences/index-daily-batch-size', {
      method: 'PUT',
      body: JSON.stringify({ size }),
    }),

  // 自选列表列配置
  watchlistColumns: () =>
    request<{ columns: any[] | null }>('/api/settings/preferences/watchlist-columns'),
  updateWatchlistColumns: (columns: any[]) =>
    request<{ columns: any[] }>('/api/settings/preferences/watchlist-columns', {
      method: 'PUT',
      body: JSON.stringify({ columns }),
    }),

  // 策略结果列表列配置
  screenerResultColumns: () =>
    request<{ columns: any[] | null }>('/api/settings/preferences/screener-result-columns'),
  updateScreenerResultColumns: (columns: any[]) =>
    request<{ columns: any[] }>('/api/settings/preferences/screener-result-columns', {
      method: 'PUT',
      body: JSON.stringify({ columns }),
    }),

  capabilities: () => request<CapabilitiesResponse>('/api/capabilities'),
  version: () => request<{ version: string }>('/api/data/version'),
  redetectCapabilities: () =>
    request<CapabilitiesResponse>('/api/capabilities/redetect', { method: 'POST' }),

  klineDaily: (symbol: string, days = 120, dateRange?: { start: string; end: string }, extColumns?: string) =>
    request<KlineDailyResponse>(
      (dateRange
        ? `/api/kline/daily?symbol=${encodeURIComponent(symbol)}&start_date=${dateRange.start}&end_date=${dateRange.end}`
        : `/api/kline/daily?symbol=${encodeURIComponent(symbol)}&days=${days}`)
      + (extColumns ? `&ext_columns=${encodeURIComponent(extColumns)}` : ''),
    ),
  /** 缠论逐日结构序列(分型/笔/中枢) —— 阶段3 个股 K 线叠加 */
  chanSeries: (symbol: string, days = 150) =>
    request<ChanSeriesResponse>(
      `/api/chan/series?symbol=${encodeURIComponent(symbol)}&days=${days}`,
    ),
  klineDailyLatest: (symbol: string) =>
    request<KlineDailyLatestResponse>(
      `/api/kline/daily/latest?symbol=${encodeURIComponent(symbol)}`,
    ),
  klineDailyBatch: (symbols: string[], days = 12) =>
    request<{ data: Record<string, KlineRow[]> }>('/api/kline/daily-batch', {
      method: 'POST',
      body: JSON.stringify({ symbols, days }),
    }),
  klineMinuteBatch: (symbols: string[], date?: string, preferLocal?: boolean, since?: string) =>
    request<{ data: Record<string, MinuteKlineRow[]>; full_minute_local?: boolean; incremental?: boolean }>('/api/kline/minute-batch', {
      method: 'POST',
      body: JSON.stringify({ symbols, date, ...(preferLocal ? { prefer_local: true } : {}), ...(since ? { since } : {}) }),
    }),
  instrumentSearch: (q: string, limit = 20, assetTypes?: string) =>
    request<{ results: { symbol: string; name: string; code: string; asset_type?: string }[] }>(
      `/api/kline/instruments/search?q=${encodeURIComponent(q)}&limit=${limit}${assetTypes ? `&asset_types=${encodeURIComponent(assetTypes)}` : ''}`,
    ),

  /** 批量查股票名称 (传入 symbol 列表, 返回 {symbol: name}) */
  instrumentNames: (symbols: string[]) =>
    request<{ names: Record<string, string> }>('/api/kline/instruments/names', {
      method: 'POST',
      body: JSON.stringify(symbols),
    }),
  klineMinute: (symbol: string, date?: string, live?: boolean) =>
    request<{
      symbol: string
      name?: string
      stock_info?: { name?: string; total_shares?: number; float_shares?: number }
      date: string | null
      rows: MinuteKlineRow[]
      source?: 'local' | 'live' | 'free' | 'none'
      /** 免费兜底源的实际分辨率（1 / 5 分钟），0 表示没用到免费源 */
      granularity?: number
      asset_type?: 'stock' | 'etf' | 'index'
      price_limit?: PriceLimitInfo | null
      prev_close?: number | null
    }>(
      `/api/kline/minute?symbol=${encodeURIComponent(symbol)}${date ? `&date=${date}` : ''}${live ? '&live=1' : ''}`,
    ),
  klineMinuteRange: (symbol: string, days = 10) =>
    request<{
      symbol: string
      name?: string
      asset_type: 'stock' | 'etf' | 'index'
      requested_days: number
      sessions: MinuteKlineSession[]
      source: 'local' | 'free' | 'mixed' | 'none'
      granularity?: number
    }>(
      `/api/kline/minute-range?symbol=${encodeURIComponent(symbol)}&days=${days}`,
    ),
  intradayTSignals: (symbol: string, date?: string) =>
    request<TSignalResponse>(
      `/api/intraday/t-signals?symbol=${encodeURIComponent(symbol)}${date ? `&date=${date}` : ''}`,
    ),
  intradayTFit: (symbol: string, date?: string, autoBackfill = true) =>
    request<TFitProfile>(
      `/api/intraday/t-fit?symbol=${encodeURIComponent(symbol)}${date ? `&trade_date=${date}` : ''}`
        + (autoBackfill ? '' : '&auto_backfill=false'),
    ),
  intradayTStrategyLab: (symbol?: string, assetType: 'stock' | 'etf' = 'stock') =>
    request<TStrategyLabResponse>(
      `/api/intraday/t-strategy-lab?asset_type=${assetType}${symbol ? `&symbol=${encodeURIComponent(symbol)}` : ''}`,
    ),
  intradayTReplay: (symbol: string, opts: {
    date?: string
    mode?: 'a_grade' | 'strategy'
    strategyId?: string
    basePct?: number
  } = {}) => {
    const qs = new URLSearchParams({ symbol })
    if (opts.date) qs.set('trade_date', opts.date)
    if (opts.mode) qs.set('mode', opts.mode)
    if (opts.strategyId) qs.set('strategy_id', opts.strategyId)
    if (opts.basePct != null) qs.set('base_pct', String(opts.basePct))
    return request<TReplayResponse>(`/api/intraday/t-replay?${qs.toString()}`)
  },
  sectorLifecycle: (kind: 'concept' | 'industry', asOf?: string, source?: 'ths' | 'em') =>
    request<SectorLifecycle>(
      `/api/sector-lifecycle?kind=${kind}${asOf ? `&as_of=${asOf}` : ''}${
        source ? `&source=${source}` : ''
      }`,
    ),
  indexList: (q: string, limit = 60) =>
    request<{ rows: { symbol: string; name: string }[]; count: number; total: number }>(
      `/api/index/list?q=${encodeURIComponent(q)}&limit=${limit}`,
    ),
  indexDaily: (symbol: string, days = 120, dateRange?: { start: string; end: string }) =>
    request<{
      symbol: string
      name?: string
      index_info?: IndexInstrument
      rows: KlineRow[]
      source?: string
    }>(
      dateRange
        ? `/api/index/daily?symbol=${encodeURIComponent(symbol)}&start_date=${dateRange.start}&end_date=${dateRange.end}`
        : `/api/index/daily?symbol=${encodeURIComponent(symbol)}&days=${days}`,
    ),
  indexMinute: (symbol: string, date?: string) =>
    request<{
      symbol: string
      name?: string
      date: string | null
      rows: MinuteKlineRow[]
      source?: string
    }>(
      `/api/index/minute?symbol=${encodeURIComponent(symbol)}${date ? `&date=${date}` : ''}`,
    ),
  indexMarketProfile: (symbol = '000001.SH', days = 20) =>
    request<IndexMarketProfile>(
      `/api/index/market-profile?symbol=${encodeURIComponent(symbol)}&days=${days}`,
    ),
  syncIndexInstruments: () =>
    request<{ status: string; count: number }>('/api/index/sync_instruments', { method: 'POST' }),
  syncIndexDaily: (days = 365) =>
    request<{ status: string; index_count: number; rows_written: number }>(
      `/api/index/sync_daily?days=${days}`,
      { method: 'POST' },
    ),
  syncSymbol: (symbol: string, days = 250) =>
    request<{ symbol: string; rows_written: number }>(
      `/api/kline/sync?symbol=${encodeURIComponent(symbol)}&days=${days}`,
      { method: 'POST' },
    ),
  syncMinute: (days?: number, extend?: boolean) =>
    request<{ status: string; job_id: string }>('/api/kline/sync_minute', {
      method: 'POST',
      body: JSON.stringify({ ...(days ? { days } : {}), ...(extend ? { extend: true } : {}) }),
    }),
  syncMinuteSingle: (symbol: string, days?: number) =>
    request<{
      status: string; symbol: string; rows: number
      /** false = 无落库权限，仅免费源只读返回 */
      persisted?: boolean
      source?: string
      granularity?: number
    }>('/api/kline/sync_minute_single', {
      method: 'POST',
      body: JSON.stringify({ symbol, ...(days != null ? { days } : {}) }),
    }),
  clearMinute: () =>
    request<{ status: string; removed: number }>('/api/kline/clear_minute', {
      method: 'POST',
      body: JSON.stringify({ confirm: true }),
    }),
  extendHistory: (value: number, unit: 'day' | 'month' | 'year') =>
    request<{ status: string; job_id: string }>('/api/kline/extend_history', {
      method: 'POST',
      body: JSON.stringify({ value, unit }),
    }),
  repairDaily: (startDate: string) =>
    request<{ status: string; job_id: string }>('/api/kline/repair_daily', {
      method: 'POST',
      body: JSON.stringify({ start_date: startDate }),
    }),
  rebuildEnriched: () =>
    request<{ status: string; job_id: string }>('/api/kline/rebuild_enriched', {
      method: 'POST',
    }),

  watchlistList: () => request<{ symbols: WatchlistEntry[] }>('/api/watchlist'),
  watchlistAdd: (symbol: string, note = '', groupId?: string | null) =>
    request<{ symbols: WatchlistEntry[] }>('/api/watchlist', {
      method: 'POST',
      body: JSON.stringify({ symbol, note, group_id: groupId ?? null }),
    }),
  watchlistBatchAdd: (symbols: string[], note = '', groupId?: string | null, groupIds?: string[]) =>
    request<{ symbols: WatchlistEntry[]; added: number }>('/api/watchlist/batch', {
      method: 'POST',
      body: JSON.stringify({
        symbols,
        note,
        group_id: groupId ?? null,
        group_ids: groupIds?.length ? groupIds : null,
      }),
    }),
  watchlistGroups: () =>
    request<{ groups: WatchlistGroup[] }>('/api/watchlist/groups'),
  watchlistGroupCreate: (name: string, color: WatchlistGroupColor) =>
    request<{ groups: WatchlistGroup[]; group: WatchlistGroup }>('/api/watchlist/groups', {
      method: 'POST',
      body: JSON.stringify({ name, color }),
    }),
  watchlistGroupRename: (groupId: string, name: string, color: WatchlistGroupColor) =>
    request<{ groups: WatchlistGroup[] }>(
      `/api/watchlist/groups/${encodeURIComponent(groupId)}`,
      { method: 'PUT', body: JSON.stringify({ name, color }) },
    ),
  watchlistGroupReorder: (orderedIds: string[]) =>
    request<{ groups: WatchlistGroup[] }>('/api/watchlist/groups/reorder', {
      method: 'PUT',
      body: JSON.stringify({ ordered_ids: orderedIds }),
    }),
  watchlistGroupDelete: (groupId: string) =>
    request<{ groups: WatchlistGroup[]; symbols: WatchlistEntry[] }>(
      `/api/watchlist/groups/${encodeURIComponent(groupId)}`,
      { method: 'DELETE' },
    ),
  watchlistGroupClear: (groupId: string) =>
    request<{ symbols: WatchlistEntry[] }>(
      `/api/watchlist/groups/${encodeURIComponent(groupId)}/clear`,
      { method: 'POST' },
    ),
  watchlistSetGroup: (symbol: string, groupId: string | null) =>
    request<{ symbols: WatchlistEntry[] }>(
      `/api/watchlist/${encodeURIComponent(symbol)}/group`,
      { method: 'PUT', body: JSON.stringify({ group_id: groupId }) },
    ),
  watchlistGroupAddMember: (groupId: string, symbol: string) =>
    request<{ symbols: WatchlistEntry[] }>(
      `/api/watchlist/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(symbol)}`,
      { method: 'POST' },
    ),
  watchlistGroupRemoveMember: (groupId: string, symbol: string) =>
    request<{ symbols: WatchlistEntry[] }>(
      `/api/watchlist/groups/${encodeURIComponent(groupId)}/members/${encodeURIComponent(symbol)}`,
      { method: 'DELETE' },
    ),
  watchlistOcrStatus: () =>
    request<{ provider: string; available: boolean }>('/api/watchlist/ocr-status'),
  watchlistImportImage: (file: File, signal?: AbortSignal, quiet = false) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<WatchlistImportResult>('/api/watchlist/import-image', {
      method: 'POST',
      body: fd,
      signal,
      quiet,
    })
  },
  watchlistImportCsv: (file: File, signal?: AbortSignal, quiet = false) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<WatchlistImportResult>('/api/watchlist/import-csv', {
      method: 'POST',
      body: fd,
      signal,
      quiet,
    })
  },
  watchlistImportCodes: (text: string, signal?: AbortSignal) =>
    request<WatchlistImportResult>('/api/watchlist/import-codes', {
      method: 'POST',
      body: JSON.stringify({ text }),
      signal,
    }),
  watchlistRemove: (symbol: string) =>
    request<{ symbols: WatchlistEntry[] }>(
      `/api/watchlist/${encodeURIComponent(symbol)}`,
      { method: 'DELETE' },
    ),
  watchlistMoveToTop: (symbol: string) =>
    request<{ symbols: WatchlistEntry[] }>(
      `/api/watchlist/${encodeURIComponent(symbol)}/top`,
      { method: 'POST' },
    ),
  watchlistClear: () =>
    request<{ removed: number }>('/api/watchlist', { method: 'DELETE' }),
  watchlistQuotes: () => request<{ quotes: Quote[] }>('/api/watchlist/quotes'),
  watchlistEnriched: (extColumns?: string) =>
    request<{ rows: any[]; as_of: string | null; elapsed_ms: number }>(
      extColumns
        ? `/api/watchlist/enriched?ext_columns=${encodeURIComponent(extColumns)}`
        : '/api/watchlist/enriched',
    ),

  // timeframe='all' 时不传参数 → 后端不过滤周期, 返回日线+分钟合并列表
  screenerStrategies: async (assetType?: 'stock' | 'etf' | 'index', timeframe: '1d' | '1m' | 'all' = '1d') => {
    const data = await request<{ strategies: StrategyDetail[]; load_errors?: StrategyLoadError[] }>(
      `/api/strategies?${assetType ? `asset_type=${assetType}&` : ''}${timeframe !== 'all' ? `timeframe=${timeframe}` : ''}`,
    )
    return { presets: data.strategies, load_errors: data.load_errors }
  },
  screenerRunPreset: (strategy_id: string, pool?: string[], asOf?: string, extColumns?: string, assetType: 'stock' | 'etf' = 'stock', timeframe: '1d' | '1m' = '1d') =>
    request<ScreenerResult>('/api/screener/run_preset', {
      method: 'POST',
      timeoutMs: COMPUTE_REQUEST_TIMEOUT_MS,
      body: JSON.stringify({ strategy_id, pool, as_of: asOf ?? null, ext_columns: extColumns || null, asset_type: assetType, timeframe }),
    }),
  screenerRunCustom: (conditions: string[], orderBy?: string, limit = 30, pool?: string[], extColumns?: string, assetType: 'stock' | 'etf' = 'stock') =>
    request<ScreenerResult>('/api/screener/run', {
      method: 'POST',
      timeoutMs: COMPUTE_REQUEST_TIMEOUT_MS,
      body: JSON.stringify({ conditions, order_by: orderBy, limit, pool, ext_columns: extColumns || null, asset_type: assetType }),
    }),
  screenerRunAll: (asOf?: string, strategyIds?: string[], assetType: 'stock' | 'etf' = 'stock', timeframe: '1d' | '1m' = '1d') =>
    request<ScreenerRunAllSummary>(
      '/api/screener/run_all', { method: 'POST', timeoutMs: COMPUTE_REQUEST_TIMEOUT_MS, body: JSON.stringify({ as_of: asOf ?? null, strategy_ids: strategyIds ?? null, asset_type: assetType, timeframe, summary_only: true }) },
    ),
  screenerCachedSummary: () =>
    request<ScreenerCachedSummary>('/api/screener/cached-summary'),
  screenerCachedResult: (strategyId: string, extColumns?: string) =>
    request<ScreenerCachedResult>(
      extColumns
        ? `/api/screener/cached-result/${encodeURIComponent(strategyId)}?ext_columns=${encodeURIComponent(extColumns)}`
        : `/api/screener/cached-result/${encodeURIComponent(strategyId)}`,
    ),
  screenerCached: (extColumns?: string) =>
    request<{ as_of: string | null; results: Record<string, { total: number; as_of: string; rows: any[] }>; today_ever_matched: Record<string, string[]> | null; today_ever_rows: Record<string, Record<string, any>> | null; updated_at: number | null }>(
      extColumns
        ? `/api/screener/cached?ext_columns=${encodeURIComponent(extColumns)}`
        : '/api/screener/cached',
    ),
  marketSnapshot: () =>
    request<{ as_of: string | null; rows: MarketSnapshotRow[] }>('/api/screener/market-snapshot'),
  overviewMarket: (asOf?: string) => request<OverviewMarket>(`/api/overview/market${asOf ? `?as_of=${asOf}` : ''}`),

  // 概念涨幅轮动矩阵: 每列(日期)各自把所有概念按当天涨幅从高到低排序
  rpsRotation: (days: number, kind?: 'concept' | 'industry', level?: number) =>
    request<RpsRotationData>(`/api/rps/rotation?days=${days}${kind ? `&kind=${kind}` : ''}${level ? `&level=${level}` : ''}`),

  // 市场环境(Regime)
  regimeHistory: (start?: string, end?: string, limit?: number) => {
    const params = new URLSearchParams()
    if (start) params.set('start', start)
    if (end) params.set('end', end)
    if (limit) params.set('limit', String(limit))
    const qs = params.toString()
    return request<RegimeHistory>(`/api/regime/history${qs ? `?${qs}` : ''}`)
  },
  regimeLatest: () => request<{ row: RegimeRow | null }>('/api/regime/latest'),
  regimeStates: (days = 60) => request<RegimeStates>(`/api/regime/states?days=${days}`),
  regimeCoverage: () => request<RegimeCoverage>('/api/regime/coverage'),

  // 市场指标库
  marketMetricsCatalog: () => request<{ categories: MarketMetricCategory[] }>('/api/market-metrics/catalog'),
  marketMetricsOverview: () => request<MarketMetricsOverview>('/api/market-metrics/overview'),
  marketMetricsSeries: (metric: string, start?: string, end?: string) => {
    const params = new URLSearchParams({ metric })
    if (start) params.set('start', start)
    if (end) params.set('end', end)
    return request<MarketMetricSeries>(`/api/market-metrics/series?${params.toString()}`)
  },
  marketMetricsTopbotHistory: (days = 250) =>
    request<MarketTopBotHistory>(`/api/market-metrics/topbot-history?days=${days}`),
  regimeRecompute: (start?: string, end?: string) => {
    const params = new URLSearchParams()
    if (start) params.set('start', start)
    if (end) params.set('end', end)
    const qs = params.toString()
    // 补算需扫 enriched 全市场数据, 大区间耗时超过默认超时, 放宽到 5 分钟
    return request<{ ok: boolean; computed: number; phase_days?: number; mainline_rows?: number }>(`/api/regime/recompute${qs ? `?${qs}` : ''}`, { method: 'POST', timeoutMs: 300_000 })
  },
  regimePhases: (start?: string, end?: string) => {
    const params = new URLSearchParams()
    if (start) params.set('start', start)
    if (end) params.set('end', end)
    const qs = params.toString()
    return request<PhaseSegments>(`/api/regime/phases${qs ? `?${qs}` : ''}`)
  },
  regimeMainline: (start?: string, end?: string, top = 10, kind: 'concept' | 'industry' = 'concept') => {
    const params = new URLSearchParams({ top: String(top), kind })
    if (start) params.set('start', start)
    if (end) params.set('end', end)
    return request<MainlineResult>(`/api/regime/mainline?${params.toString()}`)
  },
  regimeMainlineRecompute: () =>
    request<{ ok: boolean; rows: number }>('/api/regime/mainline/recompute', { method: 'POST' }),
  mainlineFilterUpdate: (payload: { min_members?: number; max_members?: number; blacklist?: string[]; exclude_st?: boolean }) =>
    request<MainlineFilter>('/api/settings/preferences/mainline-filter', {
      method: 'PUT',
      body: JSON.stringify(payload),
    }),

  limitLadder: (asOf?: string, extColumns?: string, direction?: 'up' | 'down') => {
    const params = new URLSearchParams()
    if (asOf) params.set('as_of', asOf)
    if (extColumns) params.set('ext_columns', extColumns)
    if (direction === 'down') params.set('direction', 'down')
    const qs = params.toString()
    return request<LimitLadderResult>(
      `/api/screener/limit-ladder${qs ? `?${qs}` : ''}`,
    )
  },

  backtestStatus: () => request<{ available: boolean }>('/api/backtest/status'),

  /** 策略/因子候选 (回测报告的持久化摘要, 模拟盘对比用) */
  backtestCandidates: () =>
    request<{ items: BacktestCandidate[] }>('/api/backtest/candidates'),

  backtestRun: (payload: {
    symbols: string[]
    entries: string[]
    exits: string[]
    start?: string
    end?: string
    stop_loss_pct?: number
    max_hold_days?: number
    matching?: 'close_t' | 'open_t+1'
    asset_type?: 'stock' | 'etf' | 'index'
  }) =>
    request<BacktestResult>('/api/backtest/run', {
      method: 'POST',
      timeoutMs: COMPUTE_REQUEST_TIMEOUT_MS,
      body: JSON.stringify(payload),
    }),

  factorColumns: () =>
    request<{ columns: FactorColumn[] }>('/api/backtest/factor/columns'),

  factorLibrary: (assetType?: 'stock' | 'etf') =>
    request<{ factors: FactorLibraryItem[] }>(
      `/api/factors${assetType ? `?asset_type=${assetType}` : ''}`,
    ),

  factorValidate: (formula: string) =>
    request<FactorValidateResponse>('/api/factors/validate', {
      method: 'POST',
      body: JSON.stringify({ formula }),
    }),

  factorTrial: (payload: { formula: string; asset_type?: 'stock' | 'etf'; days?: number }) =>
    request<FactorTrialResponse>('/api/factors/trial', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  factorCustomCreate: (payload: {
    id?: string
    label: string
    group?: string
    formula: string
    description?: string
    direction?: 'high' | 'low' | 'none'
  }) =>
    request<{ ok: boolean; id: string; version: number }>('/api/factors/custom', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  factorCustomUpdate: (factorId: string, payload: {
    label: string
    group?: string
    formula: string
    description?: string
    direction?: 'high' | 'low' | 'none'
  }) =>
    request<{ ok: boolean; id: string; version: number; status: string }>(
      `/api/factors/custom/${encodeURIComponent(factorId)}/update`,
      { method: 'POST', body: JSON.stringify(payload) },
    ),

  factorCompositeCreate: (payload: {
    id?: string
    label: string
    group?: string
    members: Record<string, number>
    description?: string
    direction?: 'high' | 'low' | 'none'
  }) =>
    request<{ ok: boolean; id: string; version: number }>('/api/factors/composite', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  factorDelete: (factorId: string, force = false) =>
    request<{ ok: boolean; id: string; removed_references?: string[] }>(
      `/api/factors/custom/${encodeURIComponent(factorId)}${force ? '?force=true' : ''}`,
      { method: 'DELETE', quiet: true },
    ),

  factorSetStatus: (factorId: string, status: 'draft' | 'active' | 'watch' | 'retired') =>
    request<{ ok: boolean; id: string; status: string }>(
      `/api/factors/custom/${encodeURIComponent(factorId)}/status`,
      { method: 'POST', body: JSON.stringify({ status }) },
    ),

  factorSetGroup: (factorId: string, group: string) =>
    request<{ ok: boolean; id: string; group: string }>(
      `/api/factors/custom/${encodeURIComponent(factorId)}/group`,
      { method: 'POST', body: JSON.stringify({ group }) },
    ),

  factorRun: (payload: {
    factor_name: string
    symbols?: string[] | null
    start?: string | null
    end?: string | null
    n_groups?: number
    rebalance?: 'daily' | 'weekly' | 'monthly'
    weight?: 'equal' | 'factor_weight'
    fees_pct?: number
    slippage_bps?: number
    asset_type?: 'stock' | 'etf' | 'index'
  }) =>
    request<FactorBacktestResult>('/api/backtest/factor/run', {
      method: 'POST',
      timeoutMs: COMPUTE_REQUEST_TIMEOUT_MS,
      body: JSON.stringify(payload),
    }),

  factorBatch: (payload: {
    factor_names: string[]
    symbols?: string[] | null
    start?: string | null
    end?: string | null
    n_groups?: number
    rebalance?: 'daily' | 'weekly' | 'monthly'
    weight?: 'equal' | 'factor_weight'
    fees_pct?: number
    slippage_bps?: number
    asset_type?: 'stock' | 'etf' | 'index'
  }) =>
    request<FactorBatchResult>('/api/backtest/factor/batch', {
      method: 'POST',
      timeoutMs: COMPUTE_REQUEST_TIMEOUT_MS,
      body: JSON.stringify(payload),
    }),

  miningRuns: () =>
    request<{ items: MiningRun[] }>('/api/backtest/mining/runs'),

  miningAvailability: (params: {
    assetType: 'stock' | 'etf'
    budgetProfile: MiningBudgetProfile
    start?: string
    end?: string
  }) => {
    const query = new URLSearchParams({
      asset_type: params.assetType,
      budget_profile: params.budgetProfile,
    })
    if (params.start) query.set('start', params.start)
    if (params.end) query.set('end', params.end)
    return request<MiningAvailability>(`/api/backtest/mining/availability?${query}`, {
      quiet: true,
    })
  },

  miningRun: (runId: string) =>
    request<MiningRun>(`/api/backtest/mining/runs/${encodeURIComponent(runId)}`),

  miningAutoStart: (payload: MiningAutoStartPayload) =>
    request<MiningAutoStartResponse>('/api/backtest/mining/auto', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  miningStart: (payload: MiningRequestV1) =>
    request<MiningRun>('/api/backtest/mining/runs', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  miningResult: (runId: string) =>
    request<MiningResult>(`/api/backtest/mining/runs/${encodeURIComponent(runId)}/result`),

  miningCancel: (runId: string) =>
    request<MiningRun>(`/api/backtest/mining/runs/${encodeURIComponent(runId)}/cancel`, {
      method: 'POST',
    }),

  miningPromote: (runId: string, signature: string) =>
    request<ResearchCandidate>(
      `/api/backtest/mining/runs/${encodeURIComponent(runId)}/candidates/${encodeURIComponent(signature)}/promote`,
      { method: 'POST' },
    ),

  miningPublish: (runId: string, signature: string) =>
    request<{ ok: boolean; strategy_id: string }>(
      `/api/backtest/mining/runs/${encodeURIComponent(runId)}/candidates/${encodeURIComponent(signature)}/publish`,
      { method: 'POST' },
    ),

  miningConfig: () =>
    request<MiningScheduleConfig>('/api/backtest/mining/config'),

  updateMiningConfig: (payload: Partial<MiningScheduleConfig>) =>
    request<MiningScheduleConfig>('/api/backtest/mining/config', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  researchCandidates: () =>
    request<{ items: ResearchCandidate[] }>('/api/backtest/candidates'),

  researchCandidateCreate: (payload: ResearchCandidateCreate) =>
    request<ResearchCandidate>('/api/backtest/candidates', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  researchCandidateUpdate: (
    id: string,
    payload: { name?: string; status?: ResearchCandidateStatus },
  ) =>
    request<ResearchCandidate>(`/api/backtest/candidates/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  researchCandidateDelete: (id: string) =>
    request<{ ok: boolean }>(`/api/backtest/candidates/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    }),

  strategyBacktestRun: (payload: {
    strategy_id: string
    symbols?: string[] | null
    start?: string | null
    end?: string | null
    params?: Record<string, any> | null
    overrides?: Record<string, any> | null
    matching?: 'close_t' | 'open_t+1'
    entry_fill?: 'close_t' | 'open_t+1' | null
    exit_fill?: 'close_t' | 'open_t+1' | 'signal_next_minute' | null
    fees_pct?: number
    commission_pct?: number
    stamp_tax_pct?: number
    slippage_bps?: number
    max_positions?: number
    initial_capital?: number
    position_sizing?: 'equal' | 'score_weight'
    asset_type?: 'stock' | 'etf' | 'index'
    minute_fill?: boolean
  }) =>
    request<StrategyBacktestResult>('/api/backtest/strategy/run', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  pipelineRun: () => request<{ job_id: string; reused: boolean }>(
    '/api/pipeline/run', { method: 'POST' },
  ),
  pipelineJob: (id: string) => request<PipelineJob>(`/api/pipeline/jobs/${id}`),
  /** 手动停止一个 running/pending 的同步任务 (协作式: 当前分块完成后线程自行退出) */
  pipelineJobCancel: (id: string) =>
    request<{ cancelled: string }>(`/api/pipeline/jobs/${id}/cancel`, { method: 'POST' }),
  pipelineJobs: (limit = 20) =>
    request<{ active_id: string | null; jobs: PipelineJobSummary[] }>(
      `/api/pipeline/jobs?limit=${limit}`,
    ),

  dataStatus: () => request<DataStatus>('/api/data/status'),
  dataQuality: (days = 10) =>
    request<DataQualityOverview>(`/api/data/quality?days=${days}`),
  minuteGaps: (days = 10, scope: 'covered' | 'all' = 'covered') =>
    request<MinuteGapReport>(`/api/kline/minute-gaps?days=${days}&scope=${scope}`),
  minuteGapFill: (body?: { days?: number; max_symbols?: number; dry_run?: boolean }) =>
    request<MinuteGapFillResult>('/api/kline/minute-gap-fill', {
      method: 'POST',
      body: JSON.stringify(body ?? {}),
      timeoutMs: 900_000,
    }),
  dataQualityDay: (day: string) =>
    request<DataQualityDayPublic>(`/api/data/quality/day/${day}`),
  scanDataQuality: (days = 10) =>
    request<DataQualityOverview>(`/api/data/quality/scan?days=${days}`, {
      method: 'POST',
    }),
  dataClear: () => request<{ deleted_files: number }>('/api/data/clear', { method: 'POST' }),
  refreshCache: () => request<{ ok: boolean }>('/api/data/refresh-cache', { method: 'POST' }),
  enrichedSchema: (table: string) => request<EnrichedField[]>(`/api/data/schema/${table}`),

  testEndpoint: (url: string, rounds?: number) =>
    request<{
      ok: boolean
      url: string
      rounds: number
      success: number
      median_ms: number | null
      min_ms?: number | null
      max_ms?: number | null
      /** 兼容旧字段,等于 median_ms */
      latency_ms?: number | null
      error?: string
    }>(
      '/api/settings/test_endpoint', {
        method: 'POST',
        body: JSON.stringify({ url, rounds }),
      },
    ),

  // 端点发现 —— 后端代理拉取 tickflow.org/endpoints.json(前端无法跨域直连)
  listEndpoints: () =>
    request<EndpointManifest>('/api/settings/endpoints'),

  switchEndpoint: (url: string) =>
    request<{ ok: boolean; current_endpoint: string; error?: string }>(
      '/api/settings/switch_endpoint', {
        method: 'POST',
        body: JSON.stringify({ url }),
      },
    ),

  // ===== 扩展数据 =====
  extDataList: () =>
    request<{ items: ExtDataConfig[] }>('/api/ext-data'),

  extDataRows: (id: string, opts?: { date?: string; limit?: number; columns?: string[] }) => {
    const qs = new URLSearchParams()
    if (opts?.date) qs.set('date', opts.date)
    if (opts?.limit) qs.set('limit', String(opts.limit))
    if (opts?.columns?.length) qs.set('columns', opts.columns.join(','))
    const suffix = qs.toString()
    return request<ExtDataRowsResult>(`/api/ext-data/${encodeURIComponent(id)}/rows${suffix ? `?${suffix}` : ''}`)
  },

  dimensionMembers: (id: string, opts: { field: string; value: string; date?: string; limit?: number }) => {
    const qs = new URLSearchParams({ field: opts.field, value: opts.value })
    if (opts.date) qs.set('date', opts.date)
    if (opts.limit) qs.set('limit', String(opts.limit))
    return request<DimensionMembersResult>(`/api/ext-data/${encodeURIComponent(id)}/dimension-members?${qs.toString()}`)
  },

  // ===== 板块切换 (盘中轮动) =====
  sectorRotation: (params: { kind: 'concept' | 'industry'; flow?: string; top?: number; bucket?: number; seriesNames?: string[]; autoRows?: number; excludeSectors?: string[]; sortBy?: 'activity' | 'score' | 'pct' | 'rank_change' | 'momentum' | 'flow' }) => {
    const query = new URLSearchParams({ kind: params.kind })
    if (params.flow) query.set('flow', params.flow)
    if (params.top != null) query.set('top', String(params.top))
    if (params.bucket != null) query.set('bucket', String(params.bucket))
    if (params.seriesNames?.length) query.set('series_names', JSON.stringify(params.seriesNames))
    // autoRows/excludeSectors/sortBy 仅自动模式生效; excludeSectors 传空数组 = 清空名称过滤
    if (params.autoRows != null) query.set('auto_rows', String(params.autoRows))
    if (params.excludeSectors != null) query.set('exclude_sectors', JSON.stringify(params.excludeSectors))
    if (params.sortBy) query.set('sort_by', params.sortBy)
    return request<SectorRotation>(`/api/sector-rotation?${query}`)
  },

  dimensionIntraday: (id: string, opts: { field: string; value: string; date?: string }) => {
    const qs = new URLSearchParams({ field: opts.field, value: opts.value })
    if (opts.date) qs.set('date', opts.date)
    return request<DimensionIntradayResult>(`/api/ext-data/${encodeURIComponent(id)}/dimension-intraday?${qs.toString()}`)
  },

  analysisMenus: () =>
    request<{ items: AnalysisMenu[] }>('/api/analysis-menus'),

  analysisMenu: (id: string) =>
    request<AnalysisMenu>(`/api/analysis-menus/${encodeURIComponent(id)}`),

  analysisMenuSave: (id: string, body: Omit<AnalysisMenu, 'id' | 'created_at' | 'updated_at' | 'builtin'>) =>
    request<AnalysisMenu>(`/api/analysis-menus/${encodeURIComponent(id)}`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  analysisMenuReorder: (ids: string[]) =>
    request<{ items: AnalysisMenu[] }>('/api/analysis-menus/reorder', {
      method: 'POST',
      body: JSON.stringify({ ids }),
    }),

  analysisMenuDelete: (id: string) =>
    request<{ status: string }>(`/api/analysis-menus/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  extDataCreate: (body: { id: string; label: string; mode: 'snapshot' | 'timeseries'; fields: { name: string; dtype: string; label: string }[]; description?: string; symbol_map?: Record<string, string>; code_map?: Record<string, string>; market_level?: boolean }) =>
    request<ExtDataConfig>('/api/ext-data', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  extDataUpdate: (id: string, body: { label?: string; fields?: { name: string; dtype: string; label: string }[]; description?: string; symbol_map?: Record<string, string>; code_map?: Record<string, string>; market_level?: boolean }) =>
    request<ExtDataConfig>(`/api/ext-data/${id}`, {
      method: 'PUT',
      body: JSON.stringify(body),
    }),

  /** 字段取值枚举 (filter 配套): 去重 + 计数, 按出现次数降序 */
  extDataValues: (id: string, field: string, opts?: { date?: string; start_date?: string; end_date?: string; limit?: number }) => {
    const qs = new URLSearchParams({ field })
    if (opts?.date) qs.set('date', opts.date)
    if (opts?.start_date) qs.set('start_date', opts.start_date)
    if (opts?.end_date) qs.set('end_date', opts.end_date)
    if (opts?.limit) qs.set('limit', String(opts.limit))
    return request<{ id: string; field: string; date: string | null; total: number; distinct: number; values: { value: string | number | null; count: number }[] }>(
      `/api/ext-data/${id}/values?${qs.toString()}`,
    )
  },

  extDataDelete: (id: string) =>
    request<{ status: string }>(`/api/ext-data/${id}`, { method: 'DELETE' }),

  extDataUpload: (id: string, file: File, snapshotDate?: string) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<{ status: string; rows: number; date: string }>(
      `/api/ext-data/${id}/upload${snapshotDate ? `?snapshot_date=${snapshotDate}` : ''}`,
      { method: 'POST', body: fd },
    )
  },

  extDataIngest: (id: string, body: { date?: string; rows: Record<string, unknown>[] }) =>
    request<{ status: string; rows: number; date: string }>(
      `/api/ext-data/${id}/ingest`,
      { method: 'POST', body: JSON.stringify(body) },
    ),

  extDataSchemaAll: () =>
    request<{ items: { id: string; label: string; mode: string; columns: { name: string; type: string; label: string }[] }[] }>('/api/ext-data/schema-all'),

  extDataPullConfig: (id: string, body: {
    url: string; method?: string; headers?: Record<string, string>; body?: string;
    response_path?: string; field_map?: Record<string, string>;
    schedule_minutes?: number; enabled?: boolean;
    time_window_start?: string | null; time_window_end?: string | null;
    date_param?: string | null;
    time_field?: string | null;
    auth?: ExtPullAuth;
    timeout_seconds?: number;
    page_param?: string | null;
    page_size_param?: string | null;
    page_size?: number;
    page_start?: number;
    max_pages?: number;
  }) =>
    request<{ status: string; pull: PullConfig }>(
      `/api/ext-data/${id}/pull`,
      { method: 'PUT', body: JSON.stringify(body) },
    ),

  /** 查询拉取接口 API Key 状态 (脱敏, 不返回明文) */
  extDataApiKey: (id: string) =>
    request<{ key_set: boolean; masked_key: string }>(
      `/api/ext-data/${encodeURIComponent(id)}/api-key`,
    ),

  /** 设置 (或空串清除) 拉取接口的 API Key */
  extDataApiKeySet: (id: string, key: string) =>
    request<{ status: string; key_set: boolean; masked_key: string }>(
      `/api/ext-data/${encodeURIComponent(id)}/api-key`,
      { method: 'PUT', body: JSON.stringify({ key }) },
    ),

  extDataPullTest: (id: string, timeoutSeconds?: number) =>
    request<{ status: string; total_rows: number; preview: Record<string, unknown>[]; has_symbol: boolean }>(
      `/api/ext-data/${id}/pull/test`,
      { method: 'POST', timeoutMs: extPullTimeoutMs(timeoutSeconds) },
    ),

  extDataPullRun: (id: string, timeoutSeconds?: number) =>
    request<{ status: string; rows: number; date: string }>(
      `/api/ext-data/${id}/pull/run`,
      { method: 'POST', timeoutMs: extPullTimeoutMs(timeoutSeconds) },
    ),

  /** 历史回补: 按本地交易日逐日拉取写入 timeseries 分区 (需 pull.date_param)。
   *  timeoutMs 由调用方按 天数×单日超时 估算传入 (服务端逐日串行, 总耗时随天数线性)。 */
  extDataBackfill: (id: string, start: string, end: string, timeoutMs?: number) =>
    request<ExtDataBackfillResult>(
      `/api/ext-data/${encodeURIComponent(id)}/backfill?start=${start}&end=${end}`,
      { method: 'POST', timeoutMs: timeoutMs ?? 600_000 },
    ),

  // 内置预设 (概念/行业) 手动获取数据: 走结构转换, 保证 schema 一致
  extDataPresetFetch: (id: string) =>
    request<{ status: string; rows: number }>(
      `/api/ext-data/presets/${id}/fetch`,
      { method: 'POST' },
    ),

  extDataDetectFields: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<{ fields: { name: string; dtype: string; label: string }[]; rows: number; symbol_candidates: string[]; code_candidates: string[] }>(
      '/api/ext-data/detect-fields',
      { method: 'POST', body: fd },
    )
  },

  extDataDetectUrl: (body: ExtDataDetectUrlRequest) =>
    request<ExtDataDetectUrlResult>('/api/ext-data/detect-url', {
      method: 'POST',
      body: JSON.stringify(body),
      timeoutMs: extPullTimeoutMs(body.timeout_seconds),
    }),

  extDataFixSymbol: (id: string) =>
    request<{ status: string; fixed_files: number }>(
      `/api/ext-data/${id}/fix-symbol`,
      { method: 'POST' },
    ),

  // ===== Financials =====
  financialStatus: () =>
    request<FinancialStatus>('/api/financials/status'),

  financialMetrics: (symbol?: string) =>
    request<{ data: FinancialMetricRecord[] }>(
      `/api/financials/metrics${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ''}`,
    ),

  financialIncome: (symbol?: string) =>
    request<{ data: FinancialIncomeRecord[] }>(
      `/api/financials/income${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ''}`,
    ),

  financialBalanceSheet: (symbol?: string) =>
    request<{ data: FinancialBalanceSheetRecord[] }>(
      `/api/financials/balance-sheet${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ''}`,
    ),

  financialCashFlow: (symbol?: string) =>
    request<{ data: FinancialCashFlowRecord[] }>(
      `/api/financials/cash-flow${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ''}`,
    ),

  financialShares: (symbol?: string) =>
    request<{ data: FinancialSharesRecord[] }>(
      `/api/financials/shares${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ''}`,
    ),

  /** 按需补齐单只标的股本历史(免费源, 仅管理员) */
  financialSharesBackfill: (symbol: string, force = false) =>
    request<{
      ok: boolean
      symbol: string
      rows?: number
      total_rows?: number
      cached?: boolean
      reason?: string
    }>(`/api/financials/shares/backfill?symbol=${encodeURIComponent(symbol)}${force ? '&force=true' : ''}`, {
      method: 'POST',
    }),

  financialHolders: (symbol?: string, board?: 'total' | 'float') => {
    const params = new URLSearchParams()
    if (symbol) params.set('symbol', symbol)
    if (board) params.set('board', board)
    const qs = params.toString()
    return request<{ data: FinancialHolderRecord[] }>(
      `/api/financials/holders${qs ? `?${qs}` : ''}`,
    )
  },

  /** 按需补齐单只标的十大股东/十大流通股东(免费源, 仅管理员) */
  financialHoldersBackfill: (symbol: string, force = false) =>
    request<{
      ok: boolean
      symbol: string
      rows?: number
      periods?: number
      total_rows?: number
      cached?: boolean
      reason?: string
    }>(`/api/financials/holders/backfill?symbol=${encodeURIComponent(symbol)}${force ? '&force=true' : ''}`, {
      method: 'POST',
    }),

  // ---- 股权关联 ----
  equityLinkage: (
    symbol: string,
    limit = 40,
    opts: { layers?: EquityLayer[]; minWeight?: number; includeFin?: boolean } = {},
  ) => {
    const params = new URLSearchParams({ symbol, limit: String(limit) })
    if (opts.layers?.length) params.set('layers', opts.layers.join(','))
    if (opts.minWeight) params.set('min_weight', String(opts.minWeight))
    if (opts.includeFin) params.set('include_fin', '1')
    return request<EquityLinkage>(`/api/equity/linkage?${params.toString()}`)
  },

  equityGroups: (q = '', minMembers = 2, limit = 60) => {
    const params = new URLSearchParams({ min_members: String(minMembers), limit: String(limit) })
    if (q.trim()) params.set('q', q.trim())
    return request<{ ok: boolean; total: number; groups: EquityGroup[] }>(
      `/api/equity/groups?${params.toString()}`,
    )
  },

  equityStats: () => request<EquityStats>('/api/equity/stats'),
  equitySymbols: () => request<{ ok: boolean; total: number; symbols: string[] }>('/api/equity/symbols'),

  equityHolder: (params: { key?: string; name?: string; limit?: number }) => {
    const q = new URLSearchParams()
    if (params.key) q.set('key', params.key)
    if (params.name) q.set('name', params.name)
    if (params.limit) q.set('limit', String(params.limit))
    return request<EquityHolderDetail>(`/api/equity/holder?${q.toString()}`)
  },

  equityHolderSearch: (q: string, limit = 20) =>
    request<{ ok: boolean; total: number; holders: EquityHolderProfile[] }>(
      `/api/equity/holders?q=${encodeURIComponent(q)}&limit=${limit}`,
    ),

  /** 一条共同股东关系的路径（本股 ← 股东 → 名下其他股票） */
  equityHolderPath: (params: { symbol: string; key?: string; name?: string; limit?: number }) => {
    const q = new URLSearchParams({ symbol: params.symbol })
    if (params.key) q.set('key', params.key)
    if (params.name) q.set('name', params.name)
    if (params.limit) q.set('limit', String(params.limit))
    return request<EquityHolderPath>(`/api/equity/holder-path?${q.toString()}`)
  },

  /** 财务质量红旗预筛(纯规则计算, 不调用 LLM) */
  financialRedflags: (symbol: string) =>
    request<FinancialRedflags>(
      `/api/financials/redflags?symbol=${encodeURIComponent(symbol)}`,
    ),

  /** 触发财务数据同步(后台异步执行,接口立即返回 started 状态) */
  financialSync: (table: string) =>
    request<{ status: string; synced: { started: boolean; reason?: string } }>(
      `/api/financials/sync/${table}`, { method: 'POST' },
    ),

  /** AI 分析报告 CRUD */
  financialReportsList: () =>
    request<{ reports: AiFinancialReport[] }>('/api/financials/reports'),

  financialReportSave: (r: {
    symbol: string; name?: string; focus?: string; content: string
    periods?: number; summary?: string
  }) =>
    request<{ ok: boolean; report: AiFinancialReport }>('/api/financials/reports', {
      method: 'POST', body: JSON.stringify(r),
    }),

  financialReportDelete: (reportId: string) =>
    request<{ ok: boolean }>(`/api/financials/reports/${encodeURIComponent(reportId)}`, { method: 'DELETE' }),

  /**
   * AI 财务分析 — 流式调用。
   *
   * 返回一个可逐行读取的 async generator,每行是 JSON:
   *   {type:"meta",symbol,summary,periods}
   *   {type:"delta",content:"..."}    ← 文本片段,逐个累加
   *   {type:"error",message:"..."}
   *   {type:"done"}
   *
   * 用 ReadableStream 解析(而非 SSE EventSource),支持 POST body 且更简单。
   */
  async *financialAnalyzeStream(symbol: string, focus?: string): AsyncGenerator<{
    type: 'meta' | 'delta' | 'error' | 'done' | 'ping'
    symbol?: string
    summary?: string
    periods?: number
    content?: string
    message?: string
  }> {
    const res = await fetch('/api/financials/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol, focus: focus ?? '' }),
    })
    if (!res.ok) {
      let detail = ''
      try { const j = JSON.parse(await res.text()); detail = j.detail ?? j.message ?? '' } catch { /* ignore */ }
      const msg = detail || `${res.status} ${res.statusText}`
      toast(msg, 'error')
      throw new Error(msg)
    }
    if (!res.body) throw new Error('响应无 body')

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      // 按行分割(保留最后不完整的行在 buf)
      const lines = buf.split('\n')
      buf = lines.pop() ?? ''
      for (const line of lines) {
        const s = line.trim()
        if (!s) continue
        try {
          yield JSON.parse(s)
        } catch {
          // 忽略无法解析的行
        }
      }
    }
    // 处理残余
    if (buf.trim()) {
      try { yield JSON.parse(buf.trim()) } catch { /* ignore */ }
    }
  },

  // ===== 个股分析 =====
  stockAnalysisLevels: (symbol: string, days = 120) =>
    request<StockLevels>(`/api/stock-analysis/levels?symbol=${encodeURIComponent(symbol)}&days=${days}`),

  stockAnalysisReportsList: () =>
    request<{ reports: AiStockReport[] }>('/api/stock-analysis/reports'),

  stockAnalysisReportSave: (r: {
    symbol: string; name?: string; focus?: string; content: string
    summary?: string; close?: number | null
    levels?: Record<LevelType, PriceLevel[]>
  }) =>
    request<{ ok: boolean; report: AiStockReport }>('/api/stock-analysis/reports', {
      method: 'POST', body: JSON.stringify(r),
    }),

  stockAnalysisReportDelete: (reportId: string) =>
    request<{ ok: boolean }>(`/api/stock-analysis/reports/${encodeURIComponent(reportId)}`, { method: 'DELETE' }),

  /**
   * AI 个股四维分析 — 流式调用(NDJSON,与财务分析同协议)。
   * meta 里额外带 levels(关键价位)供图表回放。
   */
  async *stockAnalyzeStream(symbol: string, focus?: string): AsyncGenerator<{
    type: 'meta' | 'delta' | 'error' | 'done' | 'ping'
    symbol?: string
    summary?: string
    levels?: Record<LevelType, PriceLevel[]>
    close?: number | null
    content?: string
    message?: string
  }> {
    const res = await fetch('/api/stock-analysis/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ symbol, focus: focus ?? '' }),
    })
    if (!res.ok) {
      let detail = ''
      try { const j = JSON.parse(await res.text()); detail = j.detail ?? j.message ?? '' } catch { /* ignore */ }
      const msg = detail || `${res.status} ${res.statusText}`
      toast(msg, 'error')
      throw new Error(msg)
    }
    if (!res.body) throw new Error('响应无 body')

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const lines = buf.split('\n')
      buf = lines.pop() ?? ''
      for (const line of lines) {
        const s = line.trim()
        if (!s) continue
        try { yield JSON.parse(s) } catch { /* ignore */ }
      }
    }
    if (buf.trim()) {
      try { yield JSON.parse(buf.trim()) } catch { /* ignore */ }
    }
  },

  // ===== 大盘复盘 =====
  reviewReportsList: () =>
    request<{ reports: AiReviewReport[] }>('/api/market-recap/reports'),

  /** 龙虎榜三榜 (fuyao 专有; 历史日按服务端缓存, 当日未发布自动回退上一期) */
  dragonTiger: (date?: string) =>
    request<DragonTigerPayload>(
      `/api/market-recap/dragon-tiger${date ? `?date=${encodeURIComponent(date)}` : ''}`,
    ),

  /** 盘前风向标 (fuyao 专有; 同花顺竞价筛选名单, 含当日/次日真实收益) */
  auctionBenchmark: (date?: string, strategyId?: number | null) => {
    const qs = new URLSearchParams()
    if (date) qs.set('date', date)
    if (strategyId != null) qs.set('strategy_id', String(strategyId))
    const q = qs.toString()
    return request<AuctionBenchmarkPayload>(`/api/market-recap/auction-benchmark${q ? `?${q}` : ''}`)
  },

  auctionScan: (date?: string, strategyId?: number | null) => {
    const qs = new URLSearchParams()
    if (date) qs.set('date', date)
    if (strategyId != null) qs.set('strategy_id', String(strategyId))
    const q = qs.toString()
    return request<AuctionScanPayload>(`/api/market-recap/auction-scan${q ? `?${q}` : ''}`)
  },

  auctionScanRun: () =>
    request<AuctionScanPayload>(`/api/market-recap/auction-scan/run`, { method: 'POST' }),

  // ===== 竞价异动策略 (账号私有, 系统内置只读) =====
  auctionStrategies: () => request<AuctionStrategyListPayload>('/api/auction/strategies'),

  auctionStrategyCreate: (payload: { name: string; description?: string; rules: Partial<AuctionStrategyRules> }) =>
    request<AuctionStrategy>('/api/auction/strategies', { method: 'POST', body: JSON.stringify(payload) }),

  auctionStrategyUpdate: (id: number, patch: { name?: string; description?: string; rules?: Partial<AuctionStrategyRules> }) =>
    request<AuctionStrategy>(`/api/auction/strategies/${id}`, { method: 'PUT', body: JSON.stringify(patch) }),

  auctionStrategyDelete: (id: number) =>
    request<{ ok: boolean }>(`/api/auction/strategies/${id}`, { method: 'DELETE' }),

  auctionStrategyAiDraft: (description: string) =>
    request<{ name: string; description: string; rules: AuctionStrategyRules }>(
      '/api/auction/strategies/ai-draft',
      { method: 'POST', body: JSON.stringify({ description }) },
    ),

  auctionPrefs: () => request<AuctionPrefs>('/api/auction/prefs'),

  auctionSetPrefs: (payload: AuctionPrefs) =>
    request<AuctionPrefs>('/api/auction/prefs', { method: 'PUT', body: JSON.stringify(payload) }),

  reviewReportSave: (r: {
    as_of: string; focus?: string; content: string
    summary?: string; emotion_score?: number | null; emotion_label?: string
    push?: boolean
  }) =>
    request<{ ok: boolean; report: AiReviewReport }>('/api/market-recap/reports', {
      method: 'POST', body: JSON.stringify(r),
    }),

  reviewReportDelete: (reportId: string) =>
    request<{ ok: boolean }>(`/api/market-recap/reports/${encodeURIComponent(reportId)}`, { method: 'DELETE' }),

  /**
   * AI 大盘复盘 — 流式调用(NDJSON,与个股/财务分析同协议)。
   * meta 里带 as_of / emotion_score / emotion_label / summary,供前端先渲染信号灯。
   */
  async *reviewStream(asOf?: string, focus?: string): AsyncGenerator<{
    type: 'meta' | 'delta' | 'error' | 'done' | 'ping'
    as_of?: string
    emotion_score?: number
    emotion_label?: string
    summary?: string
    content?: string
    message?: string
  }> {
    const res = await fetch('/api/market-recap/analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ as_of: asOf ?? null, focus: focus ?? '' }),
    })
    if (!res.ok) {
      let detail = ''
      try { const j = JSON.parse(await res.text()); detail = j.detail ?? j.message ?? '' } catch { /* ignore */ }
      const msg = detail || `${res.status} ${res.statusText}`
      toast(msg, 'error')
      throw new Error(msg)
    }
    if (!res.body) throw new Error('响应无 body')

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const lines = buf.split('\n')
      buf = lines.pop() ?? ''
      for (const line of lines) {
        const s = line.trim()
        if (!s) continue
        try { yield JSON.parse(s) } catch { /* ignore */ }
      }
    }
    if (buf.trim()) {
      try { yield JSON.parse(buf.trim()) } catch { /* ignore */ }
    }
  },

  /** AI 概念轮动分析 — 流式 NDJSON。 */
  async *rotationAnalyzeStream(days: number, focus?: string, kind?: 'concept' | 'industry', level?: number): AsyncGenerator<{
    type: 'meta' | 'delta' | 'error' | 'done' | 'ping'
    days?: number
    summary?: string
    content?: string
    message?: string
  }> {
    const res = await fetch('/api/rps/rotation-analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ days, focus: focus ?? '', kind: kind ?? 'concept', level: level ?? null }),
    })
    if (!res.ok) {
      let detail = ''
      try { const j = JSON.parse(await res.text()); detail = j.detail ?? j.message ?? '' } catch { /* ignore */ }
      const msg = detail || `${res.status} ${res.statusText}`
      toast(msg, 'error')
      throw new Error(msg)
    }
    if (!res.body) throw new Error('响应无 body')

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const lines = buf.split('\n')
      buf = lines.pop() ?? ''
      for (const line of lines) {
        const s = line.trim()
        if (!s) continue
        try { yield JSON.parse(s) } catch { /* ignore */ }
      }
    }
    if (buf.trim()) {
      try { yield JSON.parse(buf.trim()) } catch { /* ignore */ }
    }
  },

  // ===== Strategy Engine =====
  strategyList: (assetType?: 'stock' | 'etf', timeframe: '1d' | '1m' | 'all' = '1d', includeResearch = false) => {
    const params = new URLSearchParams()
    if (assetType) params.set('asset_type', assetType)
    if (timeframe && timeframe !== 'all') params.set('timeframe', timeframe)
    if (includeResearch) params.set('include_research', 'true')
    const qs = params.toString()
    return request<{ strategies: StrategyDetail[]; load_errors?: StrategyLoadError[] }>(
      `/api/strategies${qs ? `?${qs}` : ''}`,
    )
  },

  strategyGet: (id: string) =>
    request<StrategyDetail>(`/api/strategies/${id}`),

  /** 发布 research_only 的 AI 草稿策略(翻转为公开) */
  strategyPublish: (strategyId: string) =>
    request<{ ok: boolean; strategy_id: string }>(`/api/strategies/${encodeURIComponent(strategyId)}/publish`, { method: 'POST' }),

  strategyRun: (strategyId: string, params?: Record<string, any>, asOf?: string, pool?: string[]) =>
    request<ScreenerResult>('/api/strategies/run', {
      method: 'POST',
      body: JSON.stringify({ strategy_id: strategyId, params, as_of: asOf ?? null, pool }),
    }),

  strategyRunAll: (asOf?: string) =>
    request<{ as_of: string | null; results: Record<string, { total: number; as_of: string }> }>(
      '/api/strategies/run-all',
      { method: 'POST', body: JSON.stringify({ as_of: asOf ?? null }) },
    ),

  strategySaveConfig: (strategyId: string, overrides: Record<string, any>) =>
    request<{ ok: boolean }>('/api/strategies/config', {
      method: 'POST',
      body: JSON.stringify({ strategy_id: strategyId, overrides }),
    }),

  strategyPatchConfig: (strategyId: string, overrides: Record<string, any>) =>
    request<{ ok: boolean }>('/api/strategies/config', {
      method: 'PATCH',
      body: JSON.stringify({ strategy_id: strategyId, overrides }),
    }),

  strategyResetConfig: (strategyId: string) =>
    request<{ ok: boolean }>(`/api/strategies/config/${strategyId}`, { method: 'DELETE' }),

  /** 删除自定义策略（内置策略不可删除） */
  strategyDelete: (strategyId: string) =>
    request<{ ok: boolean }>(`/api/strategies/${strategyId}`, { method: 'DELETE' }),

  strategyReload: () =>
    request<{ ok: boolean; count: number }>('/api/strategies/reload', { method: 'POST' }),

  // ===== Custom Signals (自定义信号) =====
  customSignalsList: () =>
    request<{ signals: CustomSignal[] }>('/api/custom-signals'),

  customSignalsOptions: () =>
    request<CustomSignalOptions>('/api/custom-signals/options'),

  customSignalSave: (signal: CustomSignal) =>
    request<{ ok: boolean; signal: CustomSignal }>('/api/custom-signals', {
      method: 'POST',
      body: JSON.stringify(signal),
    }),

  customSignalDelete: (id: string) =>
    request<{ ok: boolean }>(`/api/custom-signals/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  customSignalsAiGenerate: (description: string) =>
    request<CustomSignalAIGenerateResult>('/api/custom-signals/ai/generate', {
      method: 'POST',
      body: JSON.stringify({ description }),
    }),

  // ===== Abnormal Moves (异动监控: 竞价/盘中/偏移) =====
  abnormalOverview: (minCloseness = 0.5, limit = 200) =>
    request<AbnormalOverview>(
      `/api/abnormal/overview?min_closeness=${minCloseness}&limit=${limit}`,
    ),

  /** 盘中异动: enriched 当日信号命中行 (涨停/炸板/翘板/跌停/新高/新低/放量) */
  abnormalIntraday: (limit = 500) =>
    request<AbnormalIntradayPayload>(`/api/abnormal/intraday?limit=${limit}`),

  // ===== Monitor Rules (监控规则) =====
  monitorRulesList: () =>
    request<{ rules: MonitorRule[] }>('/api/monitor-rules'),

  monitorRuleOptions: () =>
    request<MonitorRuleOptions>('/api/monitor-rules/options'),

  monitorRuleSave: (rule: MonitorRule) =>
    request<{ ok: boolean; rule: MonitorRule }>('/api/monitor-rules', {
      method: 'POST',
      body: JSON.stringify(rule),
    }),

  monitorRuleDelete: (id: string) =>
    request<{ ok: boolean }>(`/api/monitor-rules/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  // ===== Lots (批次登记, 页面名"持仓提醒"; 保存/删除自动同步监控规则) =====
  lotsList: () =>
    request<{ lots: Lot[] }>('/api/lots'),

  lotSave: (lot: Lot) =>
    request<{ ok: boolean; lot: Lot }>('/api/lots', {
      method: 'POST',
      body: JSON.stringify(lot),
    }),

  lotDelete: (id: string) =>
    request<{ ok: boolean }>(`/api/lots/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  // ===== Paper (虚拟账户/模拟盘: 虚拟资金 + 真实行情价格模拟撮合, 多账户) =====
  paperAccounts: () =>
    request<{ accounts: PaperAccountSummary[] }>('/api/paper/accounts'),

  paperOverview: (account?: string) =>
    request<PaperOverview>(accUrl('/api/paper/overview', account)),

  paperCreateAccount: (body: { initial_cash: number; account_id?: string; name?: string; commission_pct?: number; stamp_tax_pct?: number; slippage_bps?: number; queue_limit_orders?: boolean }) =>
    request<{ account: PaperAccount }>('/api/paper/account', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  paperAccountDelete: (account?: string) =>
    request<{ ok: boolean }>(accUrl('/api/paper/account', account), { method: 'DELETE' }),

  paperSettings: (body: { queue_limit_orders?: boolean; commission_pct?: number; stamp_tax_pct?: number; slippage_bps?: number }, account?: string) =>
    request<{ account: PaperAccount }>(accUrl('/api/paper/settings', account), {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  paperOrderCreate: (body: { symbol: string; side: 'buy' | 'sell'; qty?: number; amount?: number; order_type: 'market' | 'next_open' | 'close'; ref_price?: number }, account?: string) =>
    request<{ order: PaperOrder }>(accUrl('/api/paper/orders', account), {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  paperOrders: (status?: string, account?: string) => {
    const p = new URLSearchParams()
    if (status) p.set('status', status)
    if (account) p.set('account', account)
    const q = p.toString()
    return request<{ orders: PaperOrder[] }>(`/api/paper/orders${q ? `?${q}` : ''}`)
  },

  paperOrderCancel: (id: string, account?: string) =>
    request<{ order: PaperOrder }>(accUrl(`/api/paper/orders/${encodeURIComponent(id)}`, account), { method: 'DELETE' }),

  paperTrades: (account?: string) =>
    request<{ fills: PaperFill[] }>(accUrl('/api/paper/trades', account)),

  paperNav: (account?: string) =>
    request<{ nav: Array<{ date: string; cash: number; mv: number; nav: number }> }>(accUrl('/api/paper/nav', account)),

  paperStats: (account?: string) =>
    request<{ rounds: number; win_rate: number; profit_loss_ratio: number | null; avg_holding_days: number; realized_pnl: number; max_drawdown: number | null }>(accUrl('/api/paper/stats', account)),

  paperCompare: () =>
    request<{ accounts: PaperCompareRow[] }>('/api/paper/compare'),

  paperFreeze: (frozen: boolean, account?: string) =>
    request<{ account: PaperAccount }>(accUrl('/api/paper/freeze?frozen=' + frozen, account), { method: 'POST' }),

  paperAutoRules: (account?: string) =>
    request<{ rules: PaperAutoRule[] }>(accUrl('/api/paper/auto_rules', account)),

  paperAutoRuleCreate: (body: Omit<PaperAutoRule, 'id' | 'created_at'>, account?: string) =>
    request<{ rule: PaperAutoRule }>(accUrl('/api/paper/auto_rules', account), {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  paperAutoRuleSetEnabled: (id: string, enabled: boolean, account?: string) =>
    request<{ rule: PaperAutoRule }>(accUrl(`/api/paper/auto_rules/${encodeURIComponent(id)}/enabled?enabled=${enabled}`, account), { method: 'POST' }),

  paperAutoRuleDelete: (id: string, account?: string) =>
    request<{ ok: boolean }>(accUrl(`/api/paper/auto_rules/${encodeURIComponent(id)}`, account), { method: 'DELETE' }),

  /** 绑定回测实例 (V4): 模拟盘按回测参数快照向前实盘模拟 */
  paperBacktestRuns: () =>
    request<{ runs: Array<{ run_id: string; strategy_id: string | null; strategy_name?: string | null; frequency?: string; created_at?: string; stats?: Record<string, unknown> }> }>('/api/paper/backtest-runs'),

  paperBoundRun: (account?: string) =>
    request<{ bound: { run_id: string; strategy_id: string | null; strategy_name?: string | null; frequency: string; bound_at?: string; last_rebalance_date?: string | null } | null }>(accUrl('/api/paper/bound-run', account)),

  paperBoundRunSet: (body: { run_id: string; frequency: string }, account?: string) =>
    request<{ bound: { run_id: string; frequency: string } }>(accUrl('/api/paper/bound-run', account), {
      method: 'PUT',
      body: JSON.stringify(body),
    }),

  paperBoundRunUnset: (account?: string) =>
    request<{ ok: boolean }>(accUrl('/api/paper/bound-run', account), { method: 'DELETE' }),

  /** 对比批量创建: 同本金/同费率一次开 N 个账户, 各绑一条自动跟单规则 */
  paperArenaCreate: (body: { initial_cash: number; sources: PaperArenaSource[]; name_prefix?: string; commission_pct?: number; stamp_tax_pct?: number; slippage_bps?: number }) =>
    request<{ created: Array<{ account: string; name: string; rule_id: string }> }>('/api/paper/arena/batch_create', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  /** 模拟触发 ladder 封单监控 (Dev 调试, 不落盘不推送) */
  monitorRuleTestLadder: () =>
    request<{
      ok: boolean
      as_of: string
      sealed_count: number
      triggered: Array<{
        rule_id: string; rule_name: string; symbol: string; name?: string
        type: string; message: string; severity: string
        sealed_value: number; sealed_metric: string
        current_sealed_vol?: number; current_sealed_amount?: number
      }>
      not_triggered: Array<{
        rule_id: string; rule_name: string; symbol: string
        metric: string; threshold: number; current_value: number | null
        current_sealed_vol?: number; current_sealed_amount?: number | null
        reason: string
      }>
    }>('/api/monitor-rules/test-ladder', { method: 'POST' }),

  /** 真实触发 ladder 预警 (落盘+飞书+SSE), Dev 调试用 */
  monitorRuleTriggerLadder: () =>
    request<{
      ok: boolean
      triggered: number
      events: Array<{ symbol: string; name: string; message: string }>
    }>('/api/monitor-rules/trigger-ladder', { method: 'POST' }),

  /** 生成演示监控规则 (Dev 页用) */
  monitorRuleSeed: () =>
    request<{ ok: boolean; generated: number }>('/api/monitor-rules/seed', { method: 'POST' }),

  // ===== Alerts (触发记录) =====
  alertsList: (params?: { days?: number; limit?: number; source?: string; type?: string; extColumns?: string }) => {
    const qs = new URLSearchParams()
    if (params?.days) qs.set('days', String(params.days))
    if (params?.limit) qs.set('limit', String(params.limit))
    if (params?.source) qs.set('source', params.source)
    if (params?.type) qs.set('type', params.type)
    if (params?.extColumns) qs.set('ext_columns', params.extColumns)
    const s = qs.toString()
    return request<{ alerts: AlertEvent[]; total: number }>(`/api/alerts${s ? `?${s}` : ''}`)
  },

  alertsClear: () =>
    request<{ ok: boolean; cleared: number }>('/api/alerts', { method: 'DELETE' }),

  alertDelete: (ts: number) =>
    request<{ ok: boolean }>(`/api/alerts/${ts}`, { method: 'DELETE' }),

  /** 批量删除: ts 集合多选 或 rule_id 按规则清空 (P2-3) */
  alertsBatchDelete: (body: { ts_list?: number[]; rule_id?: string }) =>
    request<{ ok: boolean; deleted: number }>('/api/alerts/batch-delete', {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  /** 生成演示触发记录 (Dev 页用) */
  alertSeed: (count = 12, recent = true) =>
    request<{ ok: boolean; generated: number }>(`/api/alerts/seed?count=${count}&recent=${recent}`, { method: 'POST' }),

  /** 检查 AI 配置状态 */
  strategyAiStatus: () =>
    request<{ configured: boolean; has_key: boolean; has_model: boolean; provider?: string }>('/api/strategies/ai/status'),

  /** 测试 AI 连通性 */
  strategyAiTest: () =>
    request<{ ok: boolean; error?: string; model?: string; response?: string; usage?: { prompt: number; completion: number } }>(
      '/api/strategies/ai/test',
      { method: 'POST' },
    ),

  /** 获取策略源文件内容 */
  strategyGetSource: (id: string) =>
    request<{ code: string; source: string }>(`/api/strategies/${id}/source`),
  strategyBuild: (step: number, payload: Record<string, any>) =>
    request<StrategyBuildResult>(
      '/api/strategies/build',
      { method: 'POST', body: JSON.stringify({ step, ...payload }) },
    ),

  async *strategyBuildStream(step: number, payload: Record<string, any>): AsyncGenerator<StrategyBuildStreamEvent> {
    const res = await fetch('/api/strategies/build/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ step, ...payload }),
    })
    if (!res.ok) {
      let detail = ''
      try { const j = JSON.parse(await res.text()); detail = j.detail ?? j.message ?? '' } catch { /* ignore */ }
      const msg = detail || `${res.status} ${res.statusText}`
      toast(msg, 'error')
      throw new Error(msg)
    }
    if (!res.body) throw new Error('响应无 body')

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += decoder.decode(value, { stream: true })
      const lines = buf.split('\n')
      buf = lines.pop() ?? ''
      for (const line of lines) {
        const s = line.trim()
        if (!s) continue
        try { yield JSON.parse(s) } catch { /* ignore */ }
      }
    }
    if (buf.trim()) {
      try { yield JSON.parse(buf.trim()) } catch { /* ignore */ }
    }
  },

  strategyValidateCode: (payload: { code: string; strategy_id?: string; name?: string; description?: string }) =>
    request<StrategyBuildResult>('/api/strategies/code/validate', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  strategySaveCodeV2: (payload: {
    strategy_id: string
    code: string
    target_source: 'ai' | 'custom'
    mode: 'create' | 'update'
    name?: string
    description?: string
  }) =>
    request<StrategyCodeSaveResult>('/api/strategies/code/save', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  /** 创建/更新叠加策略(composite): 声明式引用多个子策略 */
  strategySaveComposite: (payload: {
    strategy_id: string
    name: string
    description?: string
    children: { strategy_id: string; weight: number }[]
    merge_mode: 'union' | 'intersect'
    min_confirm?: number
    mode: 'create' | 'update'
  }) =>
    request<StrategyCodeSaveResult>('/api/strategies/composite/save', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  /** 保存 AI 生成的策略文件 */
  strategySaveCode: (strategyId: string, code: string, meta?: { name?: string; description?: string }) =>
    request<{ ok: boolean; path: string }>('/api/strategies/ai/save', {
      method: 'POST',
      body: JSON.stringify({ strategy_id: strategyId, code, name: meta?.name ?? '', description: meta?.description ?? '' }),
    }),

  /** AI 迭代: 生成 v1 → 跑回测 → 诊断 → 修改 的有界闭环, 草稿已落盘 data/strategies/ai/ */
  strategyAiIterate: (payload: {
    name?: string
    description?: string
    direction?: string
    rules?: string
    execution_backend?: 'polars_expr' | 'matrix_native'
    max_rounds?: number
  }) =>
    request<AiIterateResult>('/api/strategies/ai/iterate', {
      method: 'POST',
      timeoutMs: null,
      body: JSON.stringify(payload),
    }),

  // ===== 产业研究（多链：链库 / 看板 / 公司池 / 口径审计）=====
  industryChainChains: () => request<{ items: IndustryChainCard[] }>('/api/industry-chain/chains'),
  industryChainAudit: (chainId = 'embodied') =>
    request<IndustryChainAudit>(`/api/industry-chain/${chainId}/audit`),
  industryChainBoard: (chainId = 'embodied') =>
    request<IndustryChainBoard>(`/api/industry-chain/${chainId}/board`),
  industryChainCompanies: (
    params: {
      node_id?: string
      tier?: 'up' | 'mid' | 'down'
      evidence?: IndustryChainEvidence
      role?: IndustryChainRole
      q?: string
      sort?:
        | 'pct_chg'
        | 'pct_5d'
        | 'pct_20d'
        | 'pct_60d'
        | 'amount'
        | 'symbol'
        | 'sangao'
        | 'gross_margin'
        | 'net_margin'
        | 'revenue_yoy'
      order?: 'asc' | 'desc'
      page?: number
      size?: number
      group?: 'node' | 'symbol'
      include_reference?: boolean
    },
    chainId = 'embodied',
  ) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    return request<IndustryChainCompaniesPage>(`/api/industry-chain/${chainId}/companies?${qs.toString()}`)
  },
  industryChainCompany: (symbol: string, chainId = 'embodied') =>
    request<IndustryChainCompanyDetail>(`/api/industry-chain/${chainId}/company/${encodeURIComponent(symbol)}`),

  // ===== 退市监控 =====
  delistSummary: () => request<DelistSummary>('/api/delist/summary'),

  delistMonitor: (params: {
    level?: DelistRiskLevel | 'all' | 'flagged'
    status?: 'normal' | 'delisting' | 'all'
    near?: 'price' | 'mv'
    board?: DelistBoard | ''
    rule?: string
    st?: boolean | null
    q?: string
    sort?: 'risk' | 'price_gap' | 'mv_gap' | 'price_days' | 'mv_days' | 'mv' | 'revenue' | 'name'
    order?: 'asc' | 'desc'
    page?: number
    pageSize?: number
  } = {}) => {
    const qs = new URLSearchParams()
    if (params.level) qs.set('level', params.level)
    if (params.status) qs.set('status', params.status)
    if (params.near) qs.set('near', params.near)
    if (params.board) qs.set('board', params.board)
    if (params.rule) qs.set('rule', params.rule)
    if (params.st !== undefined && params.st !== null) qs.set('st', String(params.st))
    if (params.q) qs.set('q', params.q)
    if (params.sort) qs.set('sort', params.sort)
    if (params.order) qs.set('order', params.order)
    if (params.page) qs.set('page', String(params.page))
    if (params.pageSize) qs.set('page_size', String(params.pageSize))
    return request<DelistMonitorResponse>(`/api/delist/monitor?${qs.toString()}`)
  },

  delistDetail: (symbol: string) =>
    request<DelistDetail>(`/api/delist/detail?symbol=${encodeURIComponent(symbol)}`),

  delistCases: (params: { year?: number | null; board?: DelistBoard | '' } = {}) => {
    const qs = new URLSearchParams()
    if (params.year) qs.set('year', String(params.year))
    if (params.board) qs.set('board', params.board)
    return request<{ ok: boolean; total: number; items: DelistCase[] }>(
      `/api/delist/cases?${qs.toString()}`,
    )
  },

  delistRebuild: () =>
    request<{ ok: boolean; as_of: string; universe: number; counts: DelistCounts }>(
      '/api/delist/rebuild',
      { method: 'POST', timeoutMs: COMPUTE_REQUEST_TIMEOUT_MS },
    ),
}

// ===== 退市监控类型 =====

export type DelistRiskLevel = 'triggered' | 'high' | 'watch' | 'observe' | 'none'
export type DelistBoard = 'main' | 'gem' | 'star' | 'bj'

export interface DelistCounts {
  triggered: number
  high: number
  watch: number
  observe: number
  none: number
}

export interface DelistSummary {
  ok: boolean
  as_of: string | null
  built_at: string | null
  universe: number
  counts: DelistCounts
  flagged: number
  price_locked: number
  delisting: number
  near_price: number
  near_mv: number
  gaps: string[]
}

export interface DelistRow {
  symbol: string
  name: string
  board: DelistBoard
  listing_date: string | null
  delist_status: 'normal' | 'delisting'
  close: number | null
  prev_close: number | null
  pct_chg: number | null
  volume: number | null
  amount: number | null
  total_shares: number | null
  total_mv: number | null
  mv_line: number | null
  price_line: number | null
  price_days_below_1: number
  price_locked: boolean
  price_lock_max: number | null
  price_limit_pct: number | null
  mv_days_below_line: number
  price_days_remaining: number
  mv_days_remaining: number
  price_gap_pct: number | null
  mv_gap_pct: number | null
  volume_120d: number | null
  volume_120d_complete: boolean
  fy_period: string | null
  revenue_fy: number | null
  np_fy: number | null
  combo_fy: boolean
  combo_fy_prev: boolean
  ttm_period: string | null
  revenue_ttm: number | null
  np_ttm: number | null
  combo_ttm: boolean
  equity_fy: number | null
  equity_fy_prev: number | null
  equity_latest: number | null
  equity_period: string | null
  st: boolean
  st_type: string
  exempt_financial: boolean
  halted: boolean
  risk_level: DelistRiskLevel
  risk_label: string
  risk_rank: number
  rule_hits: string[]
  risk_tags: string[]
  data_gaps: string[]
  as_of: string
}

export interface DelistMonitorResponse {
  ok: boolean
  as_of: string | null
  built_at: string | null
  counts: DelistCounts
  total: number
  page: number
  page_size: number
  items: DelistRow[]
  gaps: string[]
}

export interface DelistRule {
  id: string
  name: string
  status: string
  actual: unknown
  threshold: unknown
  gap: number | null
  period: string | null
  note: string
}

export interface DelistHistoryItem {
  date: string
  close: number | null
  volume: number | null
  total_mv: number | null
}

export interface DelistFinanceRow {
  pe: string
  announce_date?: string | null
  revenue?: number | null
  total_profit?: number | null
  net_income?: number | null
  net_income_attributable?: number | null
  total_equity?: number | null
  total_assets?: number | null
  total_liabilities?: number | null
}

export interface DelistDetail {
  ok: boolean
  item: DelistRow
  history: DelistHistoryItem[]
  income: DelistFinanceRow[]
  balance_sheet: DelistFinanceRow[]
  rules: DelistRule[]
  gaps: string[]
}

export interface DelistCase {
  symbol: string
  name: string
  board: DelistBoard
  listing_date: string | null
  delist_date: string | null
  reason_code: string | null
  reason_label: string
  reason_desc: string
  reason_type: 'risk' | 'non_risk' | null
  reason_tags: string[]
  reason_source: string | null
  announcement_title: string | null
  announcement_url: string | null
  notice_date: string | null
}

// ===== 产业研究类型 =====

export type IndustryChainEvidence = 'solid' | 'pending' | 'concept' | 'reference'
export type IndustryChainRole = 'leader' | 'member' | 'related' | 'reference'

export interface IndustryChainEvidenceCounts {
  solid: number
  pending: number
  concept: number
  reference: number
}

export interface IndustryChainNodeStats {
  pct_chg_median: number | null
  pct_20d_median: number | null
  amount_sum: number | null
  up_count: number
  down_count: number
  quoted_count: number
}

export type IndustryChainSangaoTier = 'true3' | 'quasi2' | 'single1' | 'fail0' | 'none'

export interface IndustryChainSangao {
  tier: IndustryChainSangaoTier
  label: string
  pass_count: number
  passes: Partial<Record<'gross_margin' | 'net_margin' | 'revenue_yoy', boolean>>
  gaps: string[]
  period: string | null
  metrics: {
    gross_margin: number | null
    net_margin: number | null
    revenue_yoy: number | null
  }
}

export interface IndustryChainSangaoSummary {
  tiers: Record<IndustryChainSangaoTier, number>
  pass_counts: { gross_margin: number; net_margin: number; revenue_yoy: number }
  with_financials: number
}

export interface IndustryChainBodyPart {
  no: number
  name: string
  hint: string
  node_ids: string[]
  x: number
  y: number
}

export interface IndustryChainCard {
  chain_id: string
  name: string
  version: string | null
  status: string | null
  chain_tier: 'main' | 'future'
  views: string[]
  updated_at: string | null
  node_count: number
  company_count: number
  record_count: number
  quoted_count: number
  evidence_counts: IndustryChainEvidenceCounts
  solid_ratio: number
}

export interface IndustryChainBomLayer {
  no: number
  name: string
  note: string
  node_ids: string[]
}

export interface IndustryChainCompanyBrief {
  symbol: string
  name: string
  role: IndustryChainRole
  evidence: IndustryChainEvidence
  has_quote: boolean
  market?: string
  model_group?: string | null
  model_name?: string | null
  region?: string | null
  sangao?: IndustryChainSangaoTier
  sangao_label?: string
}

export interface IndustryChainTopGroup {
  key: string
  label: string
  count: number
  items: IndustryChainCompanyBrief[]
}

export interface IndustryChainNodeRow {
  node_id: string
  name: string
  tier: 'up' | 'mid' | 'down'
  level: number
  order: number
  positioning: string
  localization: 'full' | 'partial' | 'overseas' | 'early'
  moat_score: number
  moat?: string | null
  substitution?: { stage: 'done' | 'partial' | 'early' | 'blocked'; note: string } | null
  verify?: string | null
  bom_layer?: { no: number; name: string } | null
  company_count: number
  evidence_counts: IndustryChainEvidenceCounts
  leaders: string[]
  top_companies: IndustryChainCompanyBrief[]
  /** 模型节点按 model_group 分组后的卡片数据；非模型节点为空 */
  top_groups?: IndustryChainTopGroup[]
  stats: IndustryChainNodeStats
  sangao: IndustryChainSangaoSummary
  /** 三高阈值对本环节的适用性：na=结构性不适用（封测/铜连接/模型需求侧），partial=只作参考 */
  sangao_scope?: 'full' | 'partial' | 'na'
  sangao_note?: string | null
}

export interface IndustryChainBoard {
  chain: {
    chain_id: string
    name: string
    version: string
    status: string
    updated_at: string
    chain_tier: 'main' | 'future'
    views: string[]
    draft_fields: string[]
    /** 分层文案由链数据提供，缺省时前端回退具身文案 */
    tiers?: { key: string; label: string; hint?: string; flow?: string }[]
    /** 权重迁移带：按「在产业总价值量中的占比迁移方向」分档，不是股价方向 */
    bands?: IndustryChainBands | null
  }
  as_of: string | null
  summary: {
    node_count: number
    record_count: number
    company_count: number
    listed_count: number
    solid_count: number
    solid_ratio: number
    evidence_counts: IndustryChainEvidenceCounts
    sangao: IndustryChainSangaoSummary
  }
  sangao_thresholds: { gross_margin: number; net_margin: number; revenue_yoy: number }
  nodes: IndustryChainNodeRow[]
  edges: { src: string; dst: string; relation: string }[]
  bom_layers: IndustryChainBomLayer[]
  body_parts: IndustryChainBodyPart[]
  warning: string[]
  disclaimer: string
}

export interface IndustryChainAuditBucket {
  key: 'pending_no_business' | 'no_quote' | 'concept_only' | 'stale_report'
  label: string
  hint: string
  count: number
  items: {
    symbol: string
    name: string
    node_id: string
    node_name: string | null
    evidence: IndustryChainEvidence
    evidence_ref: string | null
    report_date: string | null
    market: string
  }[]
}

export interface IndustryChainAudit {
  chain_id: string
  as_of: string
  record_count: number
  buckets: IndustryChainAuditBucket[]
}

export interface IndustryChainBandItem {
  name: string
  node_id?: string | null
  note?: string
  basis?: string
}

export interface IndustryChainBandLevel {
  key: string
  mark: string
  name: string
  summary?: string
  why_not_higher?: string
  items: IndustryChainBandItem[]
}

export interface IndustryChainBands {
  updated_at?: string
  caliber?: string
  levels: IndustryChainBandLevel[]
}

export interface IndustryChainNodeMembership {
  node_id: string
  node_name: string | null
  tier: string
  role: IndustryChainRole
  evidence: IndustryChainEvidence
  evidence_ref: string
  model_group?: string | null
  model_name?: string | null
  region?: string | null
}

export interface IndustryChainCompanyRow {
  symbol: string
  name: string
  node_id: string
  node_name: string | null
  tier: string
  role: IndustryChainRole
  evidence: IndustryChainEvidence
  evidence_ref: string
  report_date: string | null
  market: string
  has_quote: boolean
  /** 模型节点专用：分组、模型名、地区；非模型节点为空 */
  model_group?: string | null
  model_name?: string | null
  region?: string | null
  /** 待验原因：no_disclosure/low_share/generic/data_error/moved */
  pending_reason?: string | null
  moat_score: number | null
  trade_date: string | null
  close: number | null
  pct_chg: number | null
  pct_5d: number | null
  pct_20d: number | null
  pct_60d: number | null
  amount: number | null
  amount_avg20: number | null
  sangao?: IndustryChainSangao
  /** group=symbol 时返回：该标的的全部环节归属 */
  nodes?: IndustryChainNodeMembership[]
  node_count?: number
  /** 聚合行证据档位不一致（已按最弱档展示） */
  evidence_mixed?: boolean
}

export interface IndustryChainCompaniesPage {
  total: number
  page: number
  size: number
  sort: string
  order: 'asc' | 'desc'
  group?: 'node' | 'symbol'
  items: IndustryChainCompanyRow[]
}

export interface IndustryChainCompanyDetail {
  symbol: string
  name: string
  market: string
  has_quote: boolean
  memberships: {
    node_id: string
    node_name: string | null
    tier: string
    role: IndustryChainRole
    evidence: IndustryChainEvidence
    evidence_ref: string
    report_date: string | null
  }[]
  trade_date: string | null
  close: number | null
  pct_chg: number | null
  pct_5d: number | null
  pct_20d: number | null
  pct_60d: number | null
  amount: number | null
  amount_avg20: number | null
  disclaimer: string
}

// ===== Pipeline =====
export interface PipelineJob {
  id: string
  status: 'pending' | 'running' | 'succeeded' | 'failed'
  stage: string
  progress: number          // 0-100 整体进度
  stage_pct: number         // 0-100 当前阶段内进度
  log: { ts: string; stage: string; msg: string }[]
  started_at: string | null
  finished_at: string | null
  duration_s: number | null
  result: {
    universe_size: number
    daily_days: number
    adj_factor_symbols: number
    enriched_days: number
    index_count?: number
    index_daily_rows?: number
    minute_rows: number
    skipped_stages?: string[]
  } | null
  error: string | null
}

export type PipelineJobSummary = Omit<PipelineJob, 'log'>

// ===== Data status =====
interface TableStats {
  rows: number
  earliest_date: string | null
  latest_date: string | null
  symbols_covered: number
  trading_days: number
}

interface InstrumentsStats {
  rows: number
  symbols_covered: number
  latest_as_of: string | null
  named: number
}

export interface DataStatus {
  daily: TableStats | null
  enriched: TableStats | null
  index_daily: TableStats | null
  index_enriched: TableStats | null
  index_instruments: InstrumentsStats | null
  etf_daily: TableStats | null
  etf_enriched: TableStats | null
  etf_instruments: InstrumentsStats | null
  minute: TableStats | null
  adj_factor: TableStats | null
  instruments: InstrumentsStats | null
  financials: { rows: number; tables: Record<string, { rows: number; symbols: number }> } | null
  storage: {
    daily_files: number
    daily_size_mb: number
    enriched_files: number
    enriched_size_mb: number
    index_daily_files?: number
    index_daily_size_mb?: number
    index_enriched_files?: number
    index_enriched_size_mb?: number
    index_instruments_files?: number
    index_instruments_size_mb?: number
    etf_daily_files?: number
    etf_daily_size_mb?: number
    etf_enriched_files?: number
    etf_enriched_size_mb?: number
    etf_instruments_files?: number
    etf_instruments_size_mb?: number
    etf_adj_factor_files?: number
    etf_adj_factor_size_mb?: number
    minute_files: number
    minute_size_mb: number
    adj_factor_files: number
    adj_factor_size_mb: number
    instruments_files: number
    instruments_size_mb: number
    financials_files?: number
    financials_size_mb?: number
    ext_data_files?: number
    ext_data_size_mb?: number
    total_size_mb: number
  }
  next_pipeline_run: string | null
  next_instruments_run: string | null
  last_pipeline_run: string | null
  last_instruments_run: string | null
  checked_at: string
  indicators_ready?: boolean
}

export interface EnrichedField {
  name: string
  type: string
  desc: string
}

// ===== 分钟K缺口体检 =====
export type MinuteGapKind = 'short' | 'missing'

export interface MinuteGapIssue {
  date: string
  symbol: string
  bars: number
  expected: number
  kind: MinuteGapKind
}

export interface MinuteGapDay {
  date: string
  expected_bars: number
  universe: number
  covered: number
  missing: number
  short: number
  coverage_pct: number | null
  median_bars: number
  min_bars: number
}

export interface MinuteGapReport {
  days_scanned: number
  total_issues: number
  summary: MinuteGapDay[]
  issues: MinuteGapIssue[]
  truncated: boolean
}

export interface MinuteGapFillResult {
  status: string
  dry_run: boolean
  days: number
  scanned_issues: number
  planned: number
  truncated: boolean
  symbols: number
  filled: number
  bars: number
  skipped_no_source: number
  basis_mismatch: number
  basis_unverified: number
  failed: number
  elapsed_s: number
  remaining_issues: number | null
  error?: string
}

// ===== 数据质量台账 =====
export type DataQualityStatus = 'ok' | 'partial' | 'failed' | 'empty' | 'unknown' | 'skipped'

export interface DataQualityRetry {
  status: 'pending' | 'exhausted' | 'not_needed' | string
  attempts: number
  next_retry_at: string | null
  last_attempt_at?: string | null
  last_error?: string | null
}

export interface DataQualityEntry {
  key: string
  label: string
  status: DataQualityStatus
  expected_count: number
  actual_count: number
  missing_count: number
  missing_symbols: string[]
  missing_truncated: boolean
  extra_count: number
  extra_symbols?: string[]
  source: string
  updated_at?: string | null
  fetched_at: string
  raw_path: string | null
  raw_size: number | null
  raw_sha256: string | null
  note: string
  stage_error?: string | null
  stale?: boolean
  last_ok_at?: string | null
  last_attempt?: {
    status: string
    at: string
    note?: string
    source?: string | null
  } | null
  retry?: DataQualityRetry
}

export interface DataQualityDay {
  date: string
  manifest_exists: boolean
  datasets: Record<string, DataQualityEntry | undefined>
  note: string
}

export interface DataQualityPendingRetry {
  date: string
  dataset: string
  label: string
  status: DataQualityStatus
  attempts: number
  next_retry_at: string | null
  last_error: string | null
  missing_count: number
}

export interface DataQualityOverview {
  ok?: boolean
  window_days: number
  generated_at: string
  dataset_order: { key: string; label: string }[]
  summary: Record<string, number> & {
    ok: number
    partial: number
    failed: number
    empty: number
    unknown: number
    skipped: number
    pending_retry: number
  }
  days: DataQualityDay[]
  pending_retries: DataQualityPendingRetry[]
}

export interface DataQualityDayPublic {
  date: string
  exists: boolean
  overall: 'ok' | 'partial' | 'failed' | 'empty' | 'unknown'
  stale: boolean
  datasets: {
    key: string
    label: string
    status: DataQualityStatus
    missing_count: number
    note: string
  }[]
  note: string
}

// ===== 扩展数据 =====
export interface ExtDataField {
  name: string
  dtype: string
  label: string
}

/** 拉取接口鉴权方式; Key 本体存 secrets_store, 不出现在配置里 */
export interface ExtPullAuth {
  type: 'none' | 'bearer' | 'header' | 'query'
  header?: string
  param?: string
}

export interface PullConfig {
  url: string
  method: string
  headers?: Record<string, string>
  body?: string | null
  response_path: string
  field_map?: Record<string, string>
  schedule_minutes: number
  enabled: boolean
  last_run?: string | null
  last_status?: string | null
  last_message?: string | null
  last_rows?: number | null
  next_run?: string | null
  time_window_start?: string | null
  time_window_end?: string | null
  /** 接口按日查询的参数名 (如 "date"): 配置后支持历史回补 */
  date_param?: string | null
  /** 日期参数值的格式: iso=YYYY-MM-DD / compact=YYYYMMDD / ts_s=unix秒 / ts_ms=unix毫秒 (该交易日北京 00:00) */
  date_format?: string
  /** 日内序列表时间列名 (如 "ts"): 配置后同 symbol 允许多行 (按 symbol+时间列去重), 用于集合竞价等多盘数据 */
  time_field?: string | null
  auth?: ExtPullAuth | null
  /** 单次拉取请求超时 (秒), 默认 30 */
  timeout_seconds?: number
  /** 分页协议 (仅 GET): 页码参数名 (如 "page"), 配置后按页循环拉取 */
  page_param?: string | null
  /** 每页条数参数名 (如 "pageSize"), 配合 page_size 一起发送 */
  page_size_param?: string | null
  /** 每页条数值 (>0 且配置 page_size_param 才发送); 也用于短页判停 */
  page_size?: number
  /** 起始页码 (有的接口从 0 计数), 默认 1 */
  page_start?: number
  /** 分页安全上限, 默认 20 (防接口永远返回数据拖死循环) */
  max_pages?: number
}

export interface ExtDataBackfillResult {
  status: string
  total_days: number
  fetched: number
  skipped_existing: number
  empty: number
  failed: { date: string; reason: string }[]
  rows_written: number
}

export interface ExtDataDetectUrlRequest {
  url: string
  method?: string
  headers?: Record<string, string>
  body?: string
  response_path?: string
  field_map?: Record<string, string>
  /** 探测超时 (秒), 默认 30 */
  timeout_seconds?: number
}

export interface ExtDataDetectUrlResult {
  status: string
  total_rows: number
  response_path: string
  response_path_candidates: string[]
  fields: ExtDataField[]
  symbol_candidates: string[]
  code_candidates: string[]
  preview: Record<string, unknown>[]
}

export interface ExtDataConfig {
  id: string
  label: string
  mode: 'snapshot' | 'timeseries'
  fields: ExtDataField[]
  description?: string
  symbol_map?: Record<string, string>
  code_map?: Record<string, string>
  created_at: string
  updated_at: string
  latest_sync_date?: string | null
  date_range?: string[] | null
  pull?: PullConfig | null
}

export interface ExtDataRowsResult {
  id: string
  label: string
  mode: 'snapshot' | 'timeseries'
  date: string | null
  total: number
  limit: number
  fields: ExtDataField[]
  rows: Record<string, any>[]
}

export interface DimensionMembersResult {
  id: string
  label: string
  date: string | null
  field: string
  value: string
  total: number
  limit: number
  rows: Record<string, any>[]
}

export interface DimensionIntradayPoint {
  time: string
  sector: number | null
  market: number | null
}

export interface DimensionIntradayResult {
  status: 'ok' | 'no_data' | 'empty'
  reason?: string | null
  date?: string | null
  basis?: 'prev_close' | 'first_close' | 'mixed' | null
  member_count?: number
  members_with_minute?: number
  points: DimensionIntradayPoint[]
}

export interface AnalysisColumn {
  field: string
  label?: string
  type?: 'string' | 'number' | 'percent' | 'amount' | 'date'
  width?: number | null
  sortable?: boolean
  precision?: number | null
  format?: string | null
  aggregate?: 'count' | 'avg' | 'sum' | 'min' | 'max' | null
  visible?: boolean
}

export interface AnalysisMenu {
  id: string
  label: string
  icon: string
  data_source: string
  template: 'dimension_rank' | 'ranking' | 'table'
  dimension_field?: string | null
  rank_field?: string | null
  group_columns: AnalysisColumn[]
  detail_columns: AnalysisColumn[]
  default_sort?: { field: string; order: 'asc' | 'desc' } | null
  visible: boolean
  order: number
  created_at?: string | null
  updated_at?: string | null
  builtin?: boolean
}

// ===== 消息面类型 =====
export interface NewsSymbolRef {
  symbol: string
  name: string
}

export interface NewsItem {
  id: string
  /** 'YYYY-MM-DD HH:MM:SS' */
  time: string
  title: string
  content: string
  source: string
  kind: 'flash' | 'news' | 'announcement'
  url: string
  /** 财联社电报等级: A/B 为重点, C 为普通; 其它源为空 */
  level: string
  symbols: NewsSymbolRef[]
}

export interface NewsSourceStatus {
  name: string
  ok: boolean
  count: number
  elapsed_ms: number
  error: string
}

export interface NewsPayload {
  items: NewsItem[]
  sources: NewsSourceStatus[]
  fetched_at: string
  error?: string
}
