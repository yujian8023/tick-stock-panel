import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Eye, EyeOff, ExternalLink, Settings, Bell } from 'lucide-react'
import { Link } from 'react-router-dom'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { usePreferences } from '@/lib/useSharedQueries'

interface NavEntry {
  id: string
  label: string
  type: 'builtin' | 'analysis'
  visible: boolean
  group: string
}

// 与 Layout 侧边栏分组保持一致 — 菜单按场景分类固定展示
const NAV_GROUP_ORDER = ['总览', '行情分析', '量化策略', '盯盘监控', '系统管理'] as const

const BUILTIN_PAGES: NavEntry[] = [
  { id: '/', label: '看板', type: 'builtin', visible: true, group: '总览' },
  { id: '/regime', label: '市场环境', type: 'builtin', visible: true, group: '总览' },
  { id: '/indices', label: '指数', type: 'builtin', visible: true, group: '总览' },
  { id: '/review', label: '复盘', type: 'builtin', visible: true, group: '总览' },
  { id: '/stock-analysis', label: '个股分析', type: 'builtin', visible: true, group: '行情分析' },
  { id: '/concept-analysis', label: '概念分析', type: 'builtin', visible: true, group: '行情分析' },
  { id: '/industry-analysis', label: '行业分析', type: 'builtin', visible: true, group: '行情分析' },
  { id: '/financials', label: '财务分析', type: 'builtin', visible: true, group: '行情分析' },
  { id: '/equity-link', label: '股权关联', type: 'builtin', visible: true, group: '行情分析' },
  { id: '/delist-monitor', label: '退市监控', type: 'builtin', visible: true, group: '行情分析' },
  { id: '/limit-ladder', label: '连板梯队', type: 'builtin', visible: true, group: '行情分析' },
  { id: '/screener', label: '策略', type: 'builtin', visible: true, group: '量化策略' },
  { id: '/factors', label: '因子', type: 'builtin', visible: true, group: '量化策略' },
  { id: '/backtest', label: '回测', type: 'builtin', visible: true, group: '量化策略' },
  { id: '/signals', label: '信号库', type: 'builtin', visible: true, group: '量化策略' },
  { id: '/paper', label: '模拟盘', type: 'builtin', visible: true, group: '量化策略' },
  { id: '/watchlist', label: '自选', type: 'builtin', visible: true, group: '盯盘监控' },
  { id: '/monitor', label: '监控中心', type: 'builtin', visible: true, group: '盯盘监控' },
  { id: '/abnormal', label: '异动监控', type: 'builtin', visible: true, group: '盯盘监控' },
  { id: '/lots', label: '持仓提醒', type: 'builtin', visible: true, group: '盯盘监控' },
  { id: '/data', label: '数据', type: 'builtin', visible: true, group: '系统管理' },
]

// ── 架构归属标注 (docs/open-platform-plan.md §2 核心域/扩展域边界) ──
// 核心 = 页面承载核心域能力 (数据底座/订阅锚点/策略回测/环境生产);
// 扩展 = 核心数据的消费页, 二开可用「扩展页面」平行实现替换 UI 而不伤核心。
// 与「类型」列的区别: 类型标注页面来源 (内置/自定义), 归属标注架构分层。
type ArchKind = 'core' | 'ext'
const ARCH_CLASS: Record<string, { kind: ArchKind; reason: string }> = {
  '/':               { kind: 'core', reason: '总览页 — 聚合核心数据的多维视图' },
  '/watchlist':      { kind: 'core', reason: '订阅锚点 — 监控/提醒/看板的数据范围基准' },
  '/screener':       { kind: 'core', reason: '策略引擎 — 选股/评分/信号定义' },
  '/factors':        { kind: 'core', reason: '因子平台 — 因子检验与回测联动' },
  '/backtest':       { kind: 'core', reason: '回测引擎 — 矩阵回测与优化' },
  '/regime':         { kind: 'core', reason: '环境数据生产 — 回测/挖掘/归因共用的市场状态口径' },
  '/indices':        { kind: 'core', reason: '行情数据底座 — 指数日K/分时出口' },
  '/data':           { kind: 'core', reason: '数据底座 — 同步管道与数据源路由' },
  '/stock-analysis': { kind: 'ext', reason: '个股分析视图 — 消费核心数据, 可由扩展页面替换' },
  '/limit-ladder':   { kind: 'ext', reason: '连板梯队视图 — 消费核心数据, 可由扩展页面替换' },
  '/concept-analysis': { kind: 'ext', reason: '概念分析视图 — 消费核心数据, 可由扩展页面替换' },
  '/industry-analysis': { kind: 'ext', reason: '行业分析视图 — 消费核心数据, 可由扩展页面替换' },
  '/financials':     { kind: 'ext', reason: '财务分析视图 — 消费核心数据, 可由扩展页面替换' },
  '/monitor':        { kind: 'ext', reason: '监控消费页 (规则引擎与推送管道属核心), 页面可替换' },
  '/abnormal':       { kind: 'ext', reason: '异动监控视图 — 消费核心数据, 可由扩展页面替换' },
  '/delist-monitor': { kind: 'ext', reason: '退市监控视图 — 规则快照与财务数据消费页, 可由扩展页面替换' },
  '/lots':           { kind: 'ext', reason: '持仓提醒视图 — 消费核心数据, 可由扩展页面替换' },
  '/paper':          { kind: 'ext', reason: '模拟盘 — 官方插件化拆分候选 (V3)' },
  '/signals':        { kind: 'ext', reason: '信号库视图 — 消费核心数据, 可由扩展页面替换' },
  '/review':         { kind: 'ext', reason: '大盘复盘视图 — 消费核心数据, 可由扩展页面替换' },
}
/** 自定义分析页天然属于扩展域 */
const archOf = (entry: NavEntry): { kind: ArchKind; reason: string } =>
  ARCH_CLASS[entry.id] ?? { kind: 'ext', reason: '自定义分析页 — 扩展域' }

// ── Menu row (无拖拽 — 菜单按分组固定展示, 仅控制显示/隐藏) ──

function MenuRow({ entry, hidden, onToggleHidden, badgeEnabled, onToggleBadge }: {
  entry: NavEntry
  hidden: boolean
  onToggleHidden: (id: string) => void
  badgeEnabled?: boolean
  onToggleBadge?: (id: string) => void
}) {
  return (
    <div
      className={`grid grid-cols-[1fr_4.5rem_3rem_3rem_3rem] items-center border-b border-border/70 px-4 py-3 last:border-b-0 ${
        hidden ? 'opacity-50' : ''
      }`}
    >
      <div className="min-w-0 flex items-center gap-2">
        <span className={`truncate text-sm font-medium ${!hidden ? 'text-foreground' : 'text-muted line-through'}`}>
          {entry.label}
        </span>
        {(() => {
          const arch = archOf(entry)
          return (
            <span
              title={arch.reason}
              className={`shrink-0 cursor-help rounded px-1 py-px text-[9px] leading-4 ${
                arch.kind === 'core'
                  ? 'bg-accent/10 text-accent'
                  : 'border border-border text-muted'
              }`}
            >
              {arch.kind === 'core' ? '核心' : '扩展'}
            </span>
          )
        })()}
        {hidden && (
          <span className="rounded bg-elevated px-1.5 py-0.5 text-[10px] text-muted shrink-0">已隐藏</span>
        )}
        <span className="truncate text-[11px] text-muted font-mono">{entry.id}</span>
      </div>
      <div>
        <span className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] ${
          entry.type === 'analysis' ? 'bg-accent/10 text-accent' : 'bg-elevated text-muted'
        }`}>
          {entry.type === 'builtin' ? '内置' : '扩展'}
        </span>
      </div>
      <div className="flex justify-center">
        <button
          onClick={() => onToggleHidden(entry.id)}
          className={`rounded p-1 transition-colors ${
            hidden
              ? 'text-muted hover:text-accent hover:bg-accent/10'
              : 'text-accent hover:bg-accent/10'
          }`}
          title={hidden ? '显示' : '隐藏'}
        >
          {hidden ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
        </button>
      </div>
      <div className="flex justify-center">
        {entry.type === 'builtin' ? (
          <Link
            to={entry.id}
            className="rounded p-1 text-muted hover:text-accent hover:bg-accent/10 transition-colors"
            title="打开页面"
          >
            <ExternalLink className="h-3.5 w-3.5" />
          </Link>
        ) : (
          <Link
            to={`/settings?tab=ext-pages`}
            className="rounded p-1 text-muted hover:text-accent hover:bg-accent/10 transition-colors"
            title="编辑扩展页面"
          >
            <Settings className="h-3.5 w-3.5" />
          </Link>
        )}
      </div>
      {/* 第 5 列: 徽标开关 (仅监控中心) */}
      <div className="flex justify-center">
        {onToggleBadge && (
          <button
            onClick={() => onToggleBadge(entry.id)}
            className={`rounded p-1 transition-colors ${
              badgeEnabled
                ? 'text-accent hover:bg-accent/10'
                : 'text-muted hover:text-accent hover:bg-accent/10'
            }`}
            title={badgeEnabled ? '关闭数字提示' : '开启数字提示'}
          >
            <Bell className="h-3.5 w-3.5" />
          </button>
        )}
      </div>
    </div>
  )
}

// ── Main panel ──

export function SettingsMenuSettingsPanel() {
  const qc = useQueryClient()
  const { data: prefs } = usePreferences()
  const menus = useQuery({ queryKey: QK.analysisMenus, queryFn: api.analysisMenus })

  const analysisEntries: NavEntry[] = (menus.data?.items ?? []).map(m => ({
    id: m.id,
    label: m.label,
    type: 'analysis' as const,
    visible: m.visible,
    group: '行情分析', // 与 Layout 一致: 自定义分析页归入行情分析组
  }))

  // 菜单按分组固定展示 (整体拖拽排序已由分组取代; nav_hidden 仍生效)
  const groups = useMemo(() => {
    const all = [...BUILTIN_PAGES, ...analysisEntries]
    return NAV_GROUP_ORDER
      .map(g => ({ group: g, entries: all.filter(e => e.group === g) }))
      .filter(g => g.entries.length > 0)
  }, [analysisEntries])

  const hiddenSet = useMemo(() => new Set(prefs?.nav_hidden ?? []), [prefs?.nav_hidden])

  const saveNavHidden = useMutation({
    mutationFn: (hidden: string[]) => api.saveNavHidden(hidden),
    onSuccess: () => qc.invalidateQueries({ queryKey: QK.preferences }),
  })

  const toggleHidden = (id: string) => {
    const next = new Set(hiddenSet)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    saveNavHidden.mutate([...next])
  }

  // 监控中心徽标开关 (localStorage)
  const [badgeEnabled, setBadgeEnabled] = useState(() => {
    try { return localStorage.getItem('monitor_badge_enabled') !== '0' } catch { return true }
  })
  const toggleBadge = (id: string) => {
    if (id !== '/monitor') return
    const next = !badgeEnabled
    setBadgeEnabled(next)
    try { localStorage.setItem('monitor_badge_enabled', next ? '1' : '0') } catch { /* ignore */ }
  }

  return (
    <div className="max-w-5xl space-y-6">
      <section className="rounded-2xl border border-border bg-surface p-6 bg-[radial-gradient(circle_at_top_right,rgba(59,130,246,0.12),transparent_38%)]">
        <div className="text-[11px] uppercase tracking-[0.2em] text-accent/80">菜单设置</div>
        <h2 className="mt-2 text-2xl font-semibold tracking-tight text-foreground">左侧菜单分类管理</h2>
        <p className="mt-2 max-w-3xl text-sm leading-6 text-secondary">
          菜单已按使用场景分为「总览 / 行情分析 / 量化策略 / 盯盘监控 / 系统管理」五组固定展示，
          点击眼睛图标控制菜单在侧边栏中的显示或隐藏。
        </p>
        <p className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted">
          <span>架构归属 (悬停看原因):</span>
          <span className="inline-flex items-center gap-1">
            <span className="rounded bg-accent/10 px-1 py-px text-[9px] leading-4 text-accent">核心</span>
            页面承载核心域能力 (数据底座 / 订阅锚点 / 策略回测 / 环境生产)
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="rounded border border-border px-1 py-px text-[9px] leading-4 text-muted">扩展</span>
            核心数据的消费页 — 二次开发可用「扩展页面」平行实现替换, 不伤核心
          </span>
        </p>
      </section>

      {groups.map(g => (
        <section key={g.group} className="rounded-card border border-border bg-surface overflow-hidden">
          <div className="flex items-center gap-2 border-b border-border px-4 py-2 text-[11px] font-medium uppercase tracking-wider text-muted">
            <span>{g.group}</span>
            <span className="text-[10px] font-normal normal-case tracking-normal text-muted/60">
              {g.entries.length} 项
            </span>
          </div>
          <div className="grid grid-cols-[1fr_4.5rem_3rem_3rem_3rem] items-center border-b border-border px-4 py-2 text-[11px] text-muted">
            <div>菜单</div>
            <div>类型</div>
            <div className="text-center">显示</div>
            <div className="text-center">设置</div>
            <div className="text-center">数字</div>
          </div>
          {g.entries.map((entry) => (
            <MenuRow
              key={entry.id}
              entry={entry}
              hidden={hiddenSet.has(entry.id)}
              onToggleHidden={toggleHidden}
              badgeEnabled={entry.id === '/monitor' ? badgeEnabled : undefined}
              onToggleBadge={entry.id === '/monitor' ? toggleBadge : undefined}
            />
          ))}
          {menus.isLoading && g.group === '行情分析' && (
            <div className="px-5 py-10 text-center text-sm text-muted">正在加载菜单...</div>
          )}
        </section>
      ))}
    </div>
  )
}
