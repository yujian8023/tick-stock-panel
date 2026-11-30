/**
 * 用户管理（仅管理员）— 多用户账号体系二开骨架。
 *
 * 功能:
 *   - 用户列表（邮箱 / 角色 / 状态 / 订阅到期 / 配额）
 *   - 角色调整（admin / pro / free）
 *   - 封禁 / 解封
 *   - 开通专业版（指定天数，到期日顺延）
 *
 * 权限: 页面内先校验当前用户角色; 非管理员显示无权限提示。
 * 后端 /api/admin/* 已二次校验角色, 前端提示只是体验兜底。
 */
import { useEffect, useState, type ReactNode } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Activity, AlertTriangle, Ban, CheckCircle2, Copy, Crown, Flame, Loader2, Plus, ShieldOff, SlidersHorizontal, Ticket, TrendingUp, UserPlus, Users, UserCog } from 'lucide-react'
import { api, type AccountUser, type AdminOpsSummary } from '@/lib/api'
import { cn } from '@/lib/cn'
import { PageHeader } from '@/components/PageHeader'
import { Modal } from '@/components/Modal'

const ROLE_LABEL: Record<string, string> = { admin: '管理员', pro: '专业版', free: '免费版' }
const ROLE_CLASS: Record<string, string> = {
  admin: 'bg-purple-500/15 text-purple-400',
  pro: 'bg-amber-500/15 text-amber-400',
  free: 'bg-muted/20 text-muted',
}

function fmtTime(ts: number | null) {
  if (ts == null) return <span className="text-muted/60">—</span>
  const d = new Date(ts * 1000)
  return <span className="font-mono text-secondary">{d.toLocaleDateString('zh-CN')}</span>
}

function QuotaCell({ user }: { user: AccountUser }) {
  const q = user.quotas
  const render = (x: { limit: number; used: number; unlimited: boolean }) =>
    x.unlimited ? <span className="text-accent">不限</span> : <span className="font-mono text-muted">{x.used}/{x.limit}</span>
  return (
    <span className="inline-flex flex-col gap-0.5 text-[11px]">
      <span>AI {render(q.ai_daily)}</span>
      <span>回测 {render(q.backtest_monthly)}</span>
    </span>
  )
}

export function AdminUsers() {
  const qc = useQueryClient()
  const [tab, setTab] = useState<'users' | 'invite' | 'ops'>('users')
  const [quickFilter, setQuickFilter] = useState<'all' | 'active7' | 'silent'>('all')
  const [roleFilter, setRoleFilter] = useState<'all' | 'admin' | 'pro' | 'free'>('all')
  const [grantTarget, setGrantTarget] = useState<{ id: number; email: string } | null>(null)
  const [grantDays, setGrantDays] = useState(30)

  // 当前用户（权限守卫）
  const meQuery = useQuery({
    queryKey: ['account-me'],
    queryFn: () => api.accountMe().then(r => r.user),
    retry: false,
    staleTime: 60_000,
  })
  const usersQuery = useQuery({
    queryKey: ['admin-users', roleFilter],
    queryFn: () => api.adminListUsers().then(r => r.users),
    staleTime: 10_000,
  })
  const opsQuery = useQuery({
    queryKey: ['admin-ops-summary'],
    queryFn: () => api.adminOpsSummary(),
    staleTime: 30_000,
  })

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['admin-users'] })
    qc.invalidateQueries({ queryKey: ['account-me'] })
  }

  const updateMut = useMutation({
    mutationFn: ({ id, patch }: { id: number; patch: { role?: 'admin' | 'pro' | 'free'; is_active?: boolean } }) =>
      api.adminUpdateUser(id, patch),
    onSuccess: invalidate,
  })
  const grantMut = useMutation({
    mutationFn: ({ id, days }: { id: number; days: number }) => api.adminGrantPro(id, days),
    onSuccess: () => { invalidate(); setGrantTarget(null) },
  })

  // 权限守卫: 非管理员 → 无权限提示
  const me = meQuery.data
  if (meQuery.isError && meQuery.error?.message?.includes('401')) {
    return <PermissionDenied />
  }
  if (me && me.role !== 'admin') {
    return <PermissionDenied />
  }
  if (meQuery.isLoading || !me) {
    return (
      <div className="min-h-[50vh] grid place-items-center bg-base">
        <Loader2 className="h-5 w-5 animate-spin text-muted" />
      </div>
    )
  }

  const users = usersQuery.data ?? []

  return (
    <div className="h-full overflow-auto">
      <PageHeader
        title="用户管理"
        subtitle="邮箱账号 · 三级权限（管理员 / 专业版 / 免费）· 订阅与配额 · 运营看板"
        titleExtra={
          <span className="inline-flex items-center gap-1 rounded-full bg-purple-500/10 px-2 py-0.5 text-[10px] text-purple-400">
            <ShieldOff className="h-3 w-3" /> 仅管理员可见
          </span>
        }
      />

      {/* Tab 切换: 用户列表 / 邀请码 / 运营看板 */}
      <div className="mx-4 mb-3 flex items-center gap-1">
        {([
          { k: 'users' as const, label: '用户列表', icon: <Users className="h-3.5 w-3.5" /> },
          { k: 'invite' as const, label: '邀请码', icon: <Ticket className="h-3.5 w-3.5" /> },
          { k: 'ops' as const, label: '运营看板', icon: <Activity className="h-3.5 w-3.5" /> },
        ]).map(t => (
          <button
            key={t.k}
            onClick={() => setTab(t.k)}
            className={cn(
              'inline-flex h-8 items-center gap-1.5 rounded-btn px-3 text-xs font-medium transition-colors cursor-pointer',
              tab === t.k
                ? 'bg-accent/15 text-accent border border-accent/30'
                : 'text-muted border border-transparent hover:bg-surface/60 hover:text-foreground',
            )}
          >
            {t.icon}{t.label}
          </button>
        ))}
      </div>

      {tab === 'invite' ? (
        <InviteCodesPanel />
      ) : tab === 'ops' ? (
        <OpsDashboard
          data={opsQuery.data}
          loading={opsQuery.isLoading}
          refreshing={opsQuery.isFetching}
          onRefresh={() => qc.invalidateQueries({ queryKey: ['admin-ops-summary'] })}
          onDrill={f => { setQuickFilter(f); setTab('users') }}
          onGrant={u => { setGrantTarget(u); setGrantDays(30) }}
        />
      ) : (
      <>
      {/* 配额默认额度（管理员可调, 改完立即对该角色所有账号生效） */}
      <QuotaDefaultsCard />

      {/* 角色筛选 */}
      <div className="mx-4 mb-2 flex items-center justify-end gap-2">
        <select
          value={quickFilter}
          onChange={e => setQuickFilter(e.target.value as typeof quickFilter)}
          title="按活跃度筛选（基于最近访问，非登录时间）"
          className="h-7 rounded-btn border border-border bg-base px-1.5 text-[11px] text-foreground outline-none focus:border-accent/50"
        >
          <option value="all">全部活跃度</option>
          <option value="active7">近 7 天活跃</option>
          <option value="silent">沉默（7 天未访问）</option>
        </select>
        <span className="text-[11px] text-muted">角色筛选</span>
        <select
          value={roleFilter}
          onChange={e => setRoleFilter(e.target.value as typeof roleFilter)}
          className="h-7 rounded-btn border border-border bg-base px-1.5 text-[11px] text-foreground outline-none focus:border-accent/50"
        >
          <option value="all">全部</option>
          <option value="admin">管理员</option>
          <option value="pro">专业版</option>
          <option value="free">免费版</option>
        </select>
      </div>

      <div className="mx-4 mb-4 overflow-x-auto rounded-card border border-border bg-surface/60">
        <table className="w-full text-left text-xs">
          <thead>
            <tr className="border-b border-border text-[11px] uppercase tracking-wide text-muted">
              <th className="px-3 py-2 font-normal">ID</th>
              <th className="px-3 py-2 font-normal">邮箱</th>
              <th className="px-3 py-2 font-normal">角色</th>
              <th className="px-3 py-2 font-normal">状态</th>
              <th className="px-3 py-2 font-normal">专业版到期</th>
              <th className="px-3 py-2 font-normal">最近活跃</th>
              <th className="px-3 py-2 font-normal">注册时间</th>
              <th className="px-3 py-2 font-normal">配额 (AI / 回测)</th>
              <th className="px-3 py-2 font-normal text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            {users.length === 0 && (
              <tr><td colSpan={9} className="px-3 py-8 text-center text-muted">暂无用户</td></tr>
            )}
            {users
              .filter(u => roleFilter === 'all' || u.role === roleFilter)
              .filter(u => {
                if (quickFilter === 'all') return true
                const active = (u.last_active_at || 0) >= Date.now() / 1000 - 7 * 86400
                return quickFilter === 'active7' ? active : !active
              })
              .map(u => (
              <tr key={u.id} className={cn('border-b border-border/60 last:border-0', !u.is_active && 'opacity-50')}>
                <td className="px-3 py-2 font-mono text-muted">{u.id}</td>
                <td className="px-3 py-2">
                  <span className="font-medium text-foreground/90">{u.email}</span>
                </td>
                <td className="px-3 py-2">
                  <span className={cn('rounded px-1.5 py-0.5 text-[10px] font-medium', ROLE_CLASS[u.role] ?? ROLE_CLASS.free)}>
                    {ROLE_LABEL[u.role] ?? u.role}
                  </span>
                </td>
                <td className="px-3 py-2">
                  {u.is_active
                    ? <span className="inline-flex items-center gap-1 text-secondary"><CheckCircle2 className="h-3 w-3" />正常</span>
                    : <span className="inline-flex items-center gap-1 text-warning"><Ban className="h-3 w-3" />封禁</span>}
                </td>
                <td className="px-3 py-2">{fmtTime(u.subscription_expires_at)}</td>
                <td className="px-3 py-2">{fmtTime(u.last_active_at || null)}</td>
                <td className="px-3 py-2">{fmtTime(u.created_at)}</td>
                <td className="px-3 py-2"><QuotaCell user={u} /></td>
                <td className="px-3 py-2">
                  <div className="flex items-center justify-end gap-1">
                    {/* 角色切换 */}
                    <select
                      value={u.role}
                      disabled={u.id === me.id || updateMut.isPending}
                      onChange={e => updateMut.mutate({ id: u.id, patch: { role: e.target.value as 'admin' | 'pro' | 'free' } })}
                      className="h-7 rounded-btn border border-border bg-base px-1.5 text-[11px] text-foreground outline-none focus:border-accent/50 disabled:opacity-40"
                    >
                      <option value="free">免费</option>
                      <option value="pro">专业版</option>
                      <option value="admin">管理员</option>
                    </select>
                    {/* 开通/续费专业版 */}
                    <button
                      onClick={() => { setGrantTarget(u); setGrantDays(30) }}
                      disabled={u.id === me.id || grantMut.isPending}
                      title="开通专业版"
                      className="inline-flex h-7 items-center gap-1 rounded-btn border border-border px-2 text-[11px] text-amber-400 transition-colors hover:border-amber-400/40 hover:bg-amber-500/10 disabled:opacity-40 cursor-pointer"
                    >
                      <Crown className="h-3 w-3" />专业版
                    </button>
                    {/* 封禁/解封 */}
                    <button
                      onClick={() => updateMut.mutate({ id: u.id, patch: { is_active: !u.is_active } })}
                      disabled={u.id === me.id || updateMut.isPending}
                      title={u.is_active ? '封禁用户' : '解封用户'}
                      className={cn(
                        'inline-flex h-7 items-center gap-1 rounded-btn border border-border px-2 text-[11px] transition-colors disabled:opacity-40 cursor-pointer',
                        u.is_active ? 'text-warning hover:border-warning/40 hover:bg-warning/10' : 'text-secondary hover:border-secondary/40 hover:bg-secondary/10',
                      )}
                    >
                      {u.is_active ? <Ban className="h-3 w-3" /> : <CheckCircle2 className="h-3 w-3" />}
                      {u.is_active ? '封禁' : '解封'}
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      </>
      )}

      {/* 开通专业版天数弹窗 */}
      {grantTarget && (
        <Modal onClose={() => setGrantTarget(null)} ariaLabel="开通专业版" panelClassName="w-[92vw] max-w-sm bg-surface border border-border rounded-card shadow-xl">
          <div className="p-5">
            <div className="mb-1 flex items-center gap-2 text-sm font-medium text-foreground">
              <Crown className="h-4 w-4 text-amber-400" />开通专业版
            </div>
            <p className="mb-4 text-[11px] text-muted">
              为 <span className="text-foreground/90">{grantTarget.email}</span> 开通专业版。未到期则顺延，已到期从当前时间起算。
            </p>
            <div className="mb-4 flex items-center gap-2">
              <input
                type="number"
                min={1}
                max={3650}
                value={grantDays}
                onChange={e => setGrantDays(Number(e.target.value) || 30)}
                className="h-9 w-24 rounded-btn border border-border bg-base px-2 text-sm text-foreground outline-none focus:border-accent/50"
              />
              <span className="text-[11px] text-muted">天</span>
            </div>
            <div className="flex justify-end gap-2">
              <button
                onClick={() => setGrantTarget(null)}
                className="inline-flex h-8 items-center rounded-btn border border-border px-3 text-xs text-muted transition-colors hover:text-foreground cursor-pointer"
              >
                取消
              </button>
              <button
                onClick={() => grantMut.mutate({ id: grantTarget.id, days: grantDays })}
                disabled={grantMut.isPending}
                className="inline-flex h-8 items-center gap-1 rounded-btn bg-amber-500 px-3 text-xs font-medium text-white transition-colors hover:bg-amber-500/90 disabled:opacity-50 cursor-pointer"
              >
                {grantMut.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Crown className="h-3.5 w-3.5" />}
                确认开通
              </button>
            </div>
          </div>
        </Modal>
      )}
    </div>
  )
}

/** 运营看板指标卡片 */
function StatCard({ icon, label, value, sub, tone, onClick }: {
  icon: ReactNode; label: string; value: string; sub?: string; tone?: 'accent' | 'amber' | 'green'
  onClick?: () => void
}) {
  const toneCls = {
    accent: 'text-accent',
    amber: 'text-amber-400',
    green: 'text-emerald-400',
  }[tone ?? 'accent']
  return (
    <div
      onClick={onClick}
      className={cn('rounded-card border border-border bg-surface/60 p-3', onClick && 'cursor-pointer transition-colors hover:border-accent/40 hover:bg-accent/5')}
    >
      <div className="mb-1 flex items-center gap-1.5 text-[11px] text-muted">
        <span className={toneCls}>{icon}</span>{label}
      </div>
      <div className={cn('text-xl font-semibold', toneCls)}>{value}</div>
      {sub && <div className="mt-0.5 text-[10px] text-muted/80">{sub}</div>}
    </div>
  )
}

/** 运营看板（P2-1）— 聚合用户/活跃/转化/配额消耗/到期预警 */
function MiniBars({ rows, field, cls, unit }: {
  rows: AdminOpsSummary['daily']
  field: 'new_users' | 'logins'
  cls: string
  unit: string
}) {
  const max = Math.max(1, ...rows.map(r => r[field]))
  const total = rows.reduce((a, r) => a + r[field], 0)
  return (
    <div>
      <div className="mb-1 flex items-center justify-between text-[10px] text-muted">
        <span>{unit}</span>
        <span className="font-mono">30 天合计 {total}</span>
      </div>
      <div className="flex h-14 items-end gap-[2px]">
        {rows.map(r => (
          <div key={r.date} className="group flex-1" title={`${r.date}：${r[field]}`}>
            <div className={cn('w-full rounded-t transition-all', cls)} style={{ height: `${Math.max(2, (r[field] / max) * 56)}px` }} />
          </div>
        ))}
      </div>
      <div className="mt-1 flex justify-between text-[10px] text-muted/60">
        <span>{rows[0]?.date.slice(5) ?? ''}</span>
        <span>{rows[rows.length - 1]?.date.slice(5) ?? ''}</span>
      </div>
    </div>
  )
}

function OpsDashboard({ data, loading, refreshing, onRefresh, onDrill, onGrant }: {
  data?: AdminOpsSummary
  loading: boolean
  refreshing?: boolean
  onRefresh: () => void
  onDrill: (f: 'active7' | 'silent') => void
  onGrant: (u: { id: number; email: string }) => void
}) {
  if (loading || !data) {
    return (
      <div className="mx-4 grid min-h-[30vh] place-items-center rounded-card border border-border bg-surface/30">
        <Loader2 className="h-5 w-5 animate-spin text-muted" />
      </div>
    )
  }
  const { role_counts: rc, new_users: nu, quota_usage: qu, expiring_30d: expiring, overdue_pro: overdue } = data
  const aiPct = qu.ai_daily_limit > 0 ? Math.round((qu.ai_daily_used / qu.ai_daily_limit) * 100) : 0
  const btPct = qu.backtest_monthly_limit > 0 ? Math.round((qu.backtest_monthly_used / qu.backtest_monthly_limit) * 100) : 0
  const funnel = data.invite_funnel
  const features = data.feature_usage
  const fresh = data.freshness
  const fPct = (a: number, b: number) => (b > 0 ? Math.round((a / b) * 100) : 0)

  return (
    <div className="mx-4 mb-4 space-y-3">
      {/* 数据时间 + 刷新 */}
      <div className="flex items-center justify-between rounded-card border border-border bg-surface/40 px-3 py-1.5 text-[11px] text-muted">
        <span>
          数据截至 {new Date(data.generated_at * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })}
          <span className="ml-2 text-muted/60">活跃口径：最近访问（10 分钟节流），非登录时间</span>
        </span>
        <button onClick={onRefresh} disabled={refreshing}
          className="inline-flex h-6 items-center gap-1 rounded-btn border border-border px-2 text-[11px] text-muted transition-colors hover:text-foreground disabled:opacity-50 cursor-pointer">
          {refreshing ? <Loader2 className="h-3 w-3 animate-spin" /> : <TrendingUp className="h-3 w-3" />}刷新
        </button>
      </div>

      {/* 核心指标 */}
      <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
        <StatCard icon={<Users className="h-3.5 w-3.5" />} label="总用户" value={String(data.total_users)}
          sub={`管理员 ${rc.admin} · 专业 ${rc.pro} · 免费 ${rc.free}`} tone="accent" />
        <StatCard icon={<UserPlus className="h-3.5 w-3.5" />} label="新增用户" value={String(nu.month)}
          sub={`今日 ${nu.today} · 本周 ${nu.week} · 本月 ${nu.month}`} tone="green" />
        <StatCard icon={<Flame className="h-3.5 w-3.5" />} label="近 7 天活跃" value={String(data.active.d7)}
          sub={`今日 ${data.active.d1} · 30 天 ${data.active.d30} · 点击查看`} tone="accent"
          onClick={() => onDrill('active7')} />
        <StatCard icon={<TrendingUp className="h-3.5 w-3.5" />} label="专业版转化率"
          value={`${(data.pro_ratio * 100).toFixed(1)}%`} sub="专业版 / (专业版+免费)" tone="amber" />
      </div>

      {/* 30 天趋势 */}
      <div className="rounded-card border border-border bg-surface/60 p-3">
        <div className="mb-2 flex items-center gap-1.5 text-[11px] font-medium text-muted">
          <Activity className="h-3.5 w-3.5 text-accent" />近 30 天趋势
        </div>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <MiniBars rows={data.daily} field="new_users" cls="bg-emerald-400/60" unit="每日新增用户" />
          <MiniBars rows={data.daily} field="logins" cls="bg-accent/60" unit="每日登录用户（新建会话）" />
        </div>
      </div>

      {/* 邀请码漏斗 */}
      <div className="rounded-card border border-border bg-surface/60 p-3">
        <div className="mb-2 flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted">
            <Ticket className="h-3.5 w-3.5 text-accent" />邀请码漏斗（仅统计邀请码库）
          </div>
          <span className="text-[10px] text-muted/60">旧共享码不计入</span>
        </div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {[
            { label: '已生成', v: funnel.generated, sub: `未使用 ${funnel.available}` },
            { label: '已被使用', v: funnel.used, sub: '一码一人' },
            { label: '已注册', v: funnel.registered_users, sub: '码 → 账号' },
            { label: '7 日激活', v: funnel.activated_7d, sub: `激活率 ${fPct(funnel.activated_7d, funnel.registered_users)}%` },
          ].map((x, i) => (
            <div key={x.label} className="rounded-btn border border-border/60 bg-base/40 px-2 py-1.5">
              <div className="text-[10px] text-muted">{i + 1}. {x.label}</div>
              <div className="font-mono text-base text-foreground">{x.v}</div>
              <div className="text-[10px] text-muted/70">{x.sub}</div>
            </div>
          ))}
        </div>
      </div>

      {/* 功能使用 */}
      <div className="rounded-card border border-border bg-surface/60 p-3">
        <div className="mb-2 flex items-center gap-1.5 text-[11px] font-medium text-muted">
          <SlidersHorizontal className="h-3.5 w-3.5 text-accent" />功能使用人数
        </div>
        <div className="grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-5">
          {([
            ['paper', '模拟盘'], ['backtest', '回测'], ['monitor', '监控规则'],
            ['ai', 'AI 报告'], ['custom_signal', '自定义信号'],
          ] as const).map(([k, label]) => (
            <div key={k}>
              <div className="mb-1 flex justify-between text-muted">
                <span>{label}</span>
                <span className="font-mono text-foreground/90">{features[k]}/{data.total_users}</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-muted/20">
                <div className="h-full rounded-full bg-accent/70" style={{ width: `${fPct(features[k], data.total_users)}%` }} />
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* 配额消耗 */}
      <div className="rounded-card border border-border bg-surface/60 p-3">
        <div className="mb-2 flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted">
            <Activity className="h-3.5 w-3.5 text-accent" />配额消耗
          </div>
          <span className="text-[10px] text-muted/60">分母仅含 {qu.users_with_quota} 个有额度用户</span>
        </div>
        <div className="grid grid-cols-2 gap-2 text-[11px]">
          <div>
            <div className="mb-1 flex justify-between text-muted">
              <span>AI 助手（每日）</span>
              <span className="font-mono text-foreground/90">{qu.ai_daily_used} / {qu.ai_daily_limit}</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-muted/20">
              <div className="h-full rounded-full bg-accent/70" style={{ width: `${Math.min(100, aiPct)}%` }} />
            </div>
          </div>
          <div>
            <div className="mb-1 flex justify-between text-muted">
              <span>回测（月度）</span>
              <span className="font-mono text-foreground/90">{qu.backtest_monthly_used} / {qu.backtest_monthly_limit}</span>
            </div>
            <div className="h-1.5 overflow-hidden rounded-full bg-muted/20">
              <div className="h-full rounded-full bg-amber-400/70" style={{ width: `${Math.min(100, btPct)}%` }} />
            </div>
          </div>
        </div>
      </div>

      {/* 沉默用户 */}
      <div className="rounded-card border border-border bg-surface/60 p-3">
        <div className="mb-2 flex items-center justify-between">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-muted">
            <Ban className="h-3.5 w-3.5 text-warning" />沉默用户（注册满 3 天、近 7 天无访问）· {data.silent_users.length}
          </div>
          <button onClick={() => onDrill('silent')}
            className="text-[11px] text-accent hover:underline cursor-pointer">在用户列表查看</button>
        </div>
        {data.silent_users.length === 0 ? (
          <div className="py-2 text-[11px] text-muted/70">没有沉默用户，内测用户都在用。</div>
        ) : (
          <table className="w-full text-left text-[11px]">
            <thead>
              <tr className="border-b border-border/60 text-muted">
                <th className="py-1 font-normal">邮箱</th>
                <th className="py-1 font-normal text-right">注册时间</th>
                <th className="py-1 font-normal text-right">多久没来</th>
              </tr>
            </thead>
            <tbody>
              {data.silent_users.slice(0, 10).map(u => (
                <tr key={u.id} className="border-b border-border/40 last:border-0">
                  <td className="py-1 text-foreground/90">{u.email}</td>
                  <td className="py-1 text-right font-mono text-muted">{new Date(u.created_at * 1000).toLocaleDateString('zh-CN')}</td>
                  <td className="py-1 text-right font-mono text-warning/90">
                    {u.days_since_active == null ? '从未访问' : `${u.days_since_active} 天`}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {data.silent_users.length > 10 && (
          <div className="mt-1 text-[10px] text-muted/60">仅显示前 10 个，共 {data.silent_users.length} 个</div>
        )}
      </div>

      {/* 到期预警 */}
      <div className="rounded-card border border-border bg-surface/60 p-3">
        <div className="mb-2 flex items-center gap-1.5 text-[11px] font-medium text-muted">
          <AlertTriangle className="h-3.5 w-3.5 text-amber-400" />30 天内专业版到期预警（{expiring.length}）
        </div>
        {expiring.length === 0 ? (
          <div className="py-2 text-[11px] text-muted/70">近 30 天无到期专业版用户。</div>
        ) : (
          <table className="w-full text-left text-[11px]">
            <thead>
              <tr className="border-b border-border/60 text-muted">
                <th className="py-1 font-normal">邮箱</th>
                <th className="py-1 font-normal text-right">到期日</th>
                <th className="py-1 font-normal text-right">操作</th>
              </tr>
            </thead>
            <tbody>
              {expiring.map(e => (
                <tr key={e.id} className="border-b border-border/40 last:border-0">
                  <td className="py-1 text-foreground/90">{e.email}</td>
                  <td className="py-1 text-right font-mono text-amber-400/90">{new Date(e.expires_at * 1000).toLocaleDateString('zh-CN')}</td>
                  <td className="py-1 text-right">
                    <button onClick={() => onGrant(e)}
                      className="inline-flex h-6 items-center gap-1 rounded-btn border border-amber-400/30 px-2 text-[10px] text-amber-400 hover:bg-amber-500/10 cursor-pointer">
                      <Crown className="h-3 w-3" />续 30 天
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      {/* 已过期仍为专业版 */}
      {overdue.length > 0 && (
        <div className="rounded-card border border-warning/30 bg-warning/5 p-3">
          <div className="mb-1 flex items-center gap-1.5 text-[11px] font-medium text-warning">
            <AlertTriangle className="h-3.5 w-3.5" />已过期但角色仍是专业版（{overdue.length}）
          </div>
          <div className="text-[11px] text-muted">
            {overdue.map(o => o.email).join('、')}
            <span className="ml-2 text-muted/70">建议续期或在用户列表改为免费版。</span>
          </div>
        </div>
      )}

      {/* 行情时效 */}
      <div className="flex items-center justify-between rounded-card border border-border bg-surface/40 px-3 py-2 text-[11px]">
        <span className="text-muted">行情数据（enriched 日线）</span>
        {fresh.latest_bar_date ? (
          <span className={cn('font-mono', (fresh.lag_trading_days ?? 0) > 1 ? 'text-amber-400' : 'text-emerald-400')}>
            最新 {fresh.latest_bar_date}
            {fresh.lag_trading_days != null && (
              <span className="ml-2 text-muted">
                滞后 {fresh.lag_trading_days} 个交易日
                {fresh.lag_days != null && fresh.lag_days !== fresh.lag_trading_days && `（自然日 ${fresh.lag_days}）`}
              </span>
            )}
          </span>
        ) : (
          <span className="text-muted/70">暂无数据日期</span>
        )}
      </div>
    </div>
  )
}

/** 无权限提示 */
function PermissionDenied() {
  const navigate = useNavigate()
  return (
    <div className="min-h-[50vh] grid place-items-center bg-base">
      <div className="flex max-w-sm flex-col items-center gap-3 text-center">
        <div className="grid h-12 w-12 place-items-center rounded-full bg-danger/10 text-danger">
          <UserCog className="h-6 w-6" />
        </div>
        <div className="text-sm font-medium text-foreground">无管理员权限</div>
        <p className="text-xs text-muted">用户管理仅对管理员开放。如需开通专业版或调整权限，请联系系统管理员。</p>
        <button
          onClick={() => navigate('/')}
          className="inline-flex h-8 items-center rounded-btn bg-accent px-3 text-xs font-medium text-white transition-colors hover:bg-accent/90 cursor-pointer"
        >
          返回看板
        </button>
      </div>
    </div>
  )
}

/** 配额默认额度设置：调整某角色（免费版/专业版）的 AI 每日与回测每月上限 */
function QuotaDefaultsCard() {
  const qc = useQueryClient()
  const [role, setRole] = useState<'free' | 'pro'>('free')
  const [ai, setAi] = useState('')
  const [bt, setBt] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)

  const defaultsQuery = useQuery({
    queryKey: ['admin-quota-defaults'],
    queryFn: () => api.adminQuotaDefaults().then(r => r.defaults),
    staleTime: 30_000,
  })
  const cur = defaultsQuery.data?.[role]

  useEffect(() => {
    if (cur) {
      setAi(String(cur.ai_daily))
      setBt(String(cur.backtest_monthly))
      setMsg(null)
    }
  }, [role, cur?.ai_daily, cur?.backtest_monthly])

  const saveMut = useMutation({
    mutationFn: () =>
      api.adminSetQuotaDefaults({ role, ai_daily: Number(ai), backtest_monthly: Number(bt) }),
    onSuccess: () => {
      setMsg({ ok: true, text: '已保存，立即生效' })
      qc.invalidateQueries({ queryKey: ['admin-quota-defaults'] })
      qc.invalidateQueries({ queryKey: ['admin-users'] })
      qc.invalidateQueries({ queryKey: ['account-me'] })
    },
    onError: (e: unknown) => setMsg({ ok: false, text: e instanceof Error ? e.message : '保存失败' }),
  })

  const inputCls =
    'h-7 w-20 rounded-btn border border-border bg-base px-1.5 text-center font-mono text-[11px] text-foreground outline-none focus:border-accent/50'

  return (
    <div className="mx-4 mb-3 rounded-card border border-border bg-surface/60 px-3 py-2.5">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <SlidersHorizontal className="h-3.5 w-3.5 text-accent" />
        <span className="text-xs font-medium text-foreground">配额默认额度</span>
        <span className="text-[11px] text-muted">
          改完立即对该角色所有账号生效（已用量不清零；-1 表示不限）
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <select
          value={role}
          onChange={e => setRole(e.target.value as 'free' | 'pro')}
          className="h-7 rounded-btn border border-border bg-base px-1.5 text-[11px] text-foreground outline-none focus:border-accent/50"
        >
          <option value="free">免费版</option>
          <option value="pro">专业版</option>
        </select>
        <label className="inline-flex items-center gap-1.5 text-[11px] text-muted">
          AI 每日
          <input
            type="number"
            value={ai}
            onChange={e => { setAi(e.target.value); setMsg(null) }}
            className={inputCls}
          />
        </label>
        <label className="inline-flex items-center gap-1.5 text-[11px] text-muted">
          回测 每月
          <input
            type="number"
            value={bt}
            onChange={e => { setBt(e.target.value); setMsg(null) }}
            className={inputCls}
          />
        </label>
        <button
          onClick={() => saveMut.mutate()}
          disabled={saveMut.isPending || ai === '' || bt === ''}
          className="inline-flex h-7 items-center gap-1 rounded-btn bg-accent px-2.5 text-[11px] font-medium text-white transition-colors hover:bg-accent/90 disabled:opacity-50 cursor-pointer"
        >
          {saveMut.isPending && <Loader2 className="h-3 w-3 animate-spin" />}
          保存
        </button>
        {msg && <span className={cn('text-[11px]', msg.ok ? 'text-accent' : 'text-danger')}>{msg.text}</span>}
      </div>
    </div>
  )
}

// ── 邀请码面板 ────────────────────────────────────────────
const INVITE_STATUS: Record<string, { label: string; cls: string }> = {
  available: { label: '可用', cls: 'bg-emerald-500/15 text-emerald-400' },
  used: { label: '已用完', cls: 'bg-muted/20 text-muted' },
  disabled: { label: '已停用', cls: 'bg-amber-500/15 text-amber-400' },
}

/** 邀请码管理 — 内测注册闸门，默认一码一人，注册成功即失效 */
function InviteCodesPanel() {
  const qc = useQueryClient()
  const codesQuery = useQuery({
    queryKey: ['admin', 'invite-codes'],
    queryFn: () => api.adminListInviteCodes(),
  })

  const [count, setCount] = useState(5)
  const [note, setNote] = useState('')
  const [maxUses, setMaxUses] = useState(1)
  const [copied, setCopied] = useState<string | null>(null)

  const createMut = useMutation({
    mutationFn: () => api.adminCreateInviteCodes(count, note, maxUses),
    onSuccess: () => {
      setNote('')
      qc.invalidateQueries({ queryKey: ['admin', 'invite-codes'] })
    },
  })
  const toggleMut = useMutation({
    mutationFn: (v: { id: number; disabled: boolean }) => api.adminUpdateInviteCode(v.id, v.disabled),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['admin', 'invite-codes'] }),
  })
  const legacyMut = useMutation({
    mutationFn: () => api.adminDisableLegacyInviteCode(),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['admin', 'invite-codes'] }),
  })

  const data = codesQuery.data
  const stats = data?.stats
  const codes = data?.codes ?? []
  const legacy = data?.legacy_code ?? null

  const copy = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(code)
      setTimeout(() => setCopied(c => (c === code ? null : c)), 1500)
    } catch {
      window.prompt('手动复制邀请码', code)
    }
  }

  const statCell = (label: string, value: number | undefined, tone: string) => (
    <div className="rounded-card border border-border bg-surface/60 px-3 py-2">
      <div className="text-[11px] text-muted">{label}</div>
      <div className={cn('font-mono text-lg font-semibold', tone)}>{value ?? '—'}</div>
    </div>
  )

  return (
    <div className="pb-6">
      <div className="mx-4 mb-3 rounded-card border border-border bg-surface/60 p-3">
        <div className="mb-1 flex items-center gap-2 text-xs font-medium text-foreground">
          <Ticket className="h-3.5 w-3.5 text-accent" />一码一人 · 注册成功即失效
        </div>
        <p className="text-[11px] leading-relaxed text-muted">
          内测期不对外开放注册。生成的邀请码发给指定的人，对方注册成功后该码立即失效（一个码只能注册一个账号）。
          注册中途失败（如邮箱已存在）会自动退回码，不会白白消耗。
        </p>
      </div>

      <div className="mx-4 mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
        {statCell('累计生成', stats?.total, 'text-foreground')}
        {statCell('尚未使用', stats?.available, 'text-emerald-400')}
        {statCell('已用完', stats?.used, 'text-muted')}
        {statCell('已停用', stats?.disabled, 'text-amber-400')}
      </div>

      {/* 生成 */}
      <div className="mx-4 mb-3 rounded-card border border-border bg-surface/60 p-3">
        <div className="mb-2 flex items-center gap-2 text-xs font-medium text-foreground">
          <Plus className="h-3.5 w-3.5 text-accent" />生成邀请码
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <div>
            <div className="mb-1 text-[10px] text-muted">数量</div>
            <input
              type="number" min={1} max={200} value={count}
              onChange={e => setCount(Math.max(1, Math.min(200, Number(e.target.value) || 1)))}
              className="h-8 w-20 rounded-btn border border-border bg-base px-2 text-xs text-foreground outline-none focus:border-accent/50"
            />
          </div>
          <div className="min-w-[160px] flex-1">
            <div className="mb-1 text-[10px] text-muted">备注（发给谁、用途）</div>
            <input
              value={note}
              onChange={e => setNote(e.target.value)}
              maxLength={120}
              placeholder="例如：给老王"
              className="h-8 w-full rounded-btn border border-border bg-base px-2 text-xs text-foreground outline-none focus:border-accent/50"
            />
          </div>
          <div>
            <div className="mb-1 text-[10px] text-muted">使用次数</div>
            <select
              value={maxUses}
              onChange={e => setMaxUses(Number(e.target.value))}
              className="h-8 rounded-btn border border-border bg-base px-1.5 text-xs text-foreground outline-none focus:border-accent/50"
            >
              <option value={1}>一码一人（推荐）</option>
              <option value={0}>不限次</option>
            </select>
          </div>
          <button
            onClick={() => createMut.mutate()}
            disabled={createMut.isPending}
            className="inline-flex h-8 items-center gap-1 rounded-btn bg-accent px-3 text-xs font-medium text-white transition-colors hover:bg-accent/90 disabled:opacity-50 cursor-pointer"
          >
            {createMut.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
            生成
          </button>
        </div>
        {createMut.isSuccess && createMut.data && (
          <div className="mt-2 rounded-btn border border-emerald-500/30 bg-emerald-500/10 px-2 py-1.5 text-[11px] text-emerald-400">
            已生成 {createMut.data.codes.length} 个：
            <span className="ml-1 font-mono">{createMut.data.codes.map(c => c.code).join('  ')}</span>
            <button onClick={() => copy(createMut.data!.codes.map(c => c.code).join('\n'))}
              className="ml-2 inline-flex items-center gap-1 text-accent hover:underline cursor-pointer">
              <Copy className="h-3 w-3" />全部复制
            </button>
          </div>
        )}
        {createMut.isError && (
          <div className="mt-2 text-[11px] text-warning">{(createMut.error as Error)?.message || '生成失败'}</div>
        )}
      </div>

      {/* 旧共享母码 */}
      {legacy && (
        <div className="mx-4 mb-3 rounded-card border border-amber-500/30 bg-amber-500/5 p-3">
          <div className="mb-1 flex items-center gap-2 text-xs font-medium text-amber-400">
            <AlertTriangle className="h-3.5 w-3.5" />旧共享母码仍可用（多人可注册）
          </div>
          <p className="text-[11px] leading-relaxed text-muted">
            母码 <span className="font-mono text-foreground/90">{legacy}</span> 是从早期内测沿用下来的共享码，
            不限人数。建议停用，统一改用上面生成的一码一人邀请码。
          </p>
          <button
            onClick={() => { if (confirm('确认停用共享母码？停用后该码无法再注册。')) legacyMut.mutate() }}
            disabled={legacyMut.isPending}
            className="mt-2 inline-flex h-7 items-center gap-1 rounded-btn border border-amber-500/40 px-2 text-[11px] text-amber-400 transition-colors hover:bg-amber-500/10 disabled:opacity-50 cursor-pointer"
          >
            {legacyMut.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <Ban className="h-3 w-3" />}停用共享母码
          </button>
          {legacyMut.isSuccess && (
            <div className="mt-1 text-[11px] text-muted">
              {legacyMut.data?.env_configured
                ? '文件已删除，但服务器仍通过环境变量注入母码，需改部署后重启才彻底失效。'
                : '已停用，请刷新查看。'}
            </div>
          )}
        </div>
      )}

      {/* 列表 */}
      <div className="mx-4 overflow-x-auto rounded-card border border-border bg-surface/60">
        <table className="w-full text-left text-xs">
          <thead>
            <tr className="border-b border-border text-[11px] uppercase tracking-wide text-muted">
              <th className="px-3 py-2 font-normal">邀请码</th>
              <th className="px-3 py-2 font-normal">备注</th>
              <th className="px-3 py-2 font-normal">状态</th>
              <th className="px-3 py-2 font-normal">使用</th>
              <th className="px-3 py-2 font-normal">使用账号</th>
              <th className="px-3 py-2 font-normal">生成时间</th>
              <th className="px-3 py-2 font-normal text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            {codesQuery.isLoading && (
              <tr><td colSpan={7} className="px-3 py-8 text-center text-muted">
                <Loader2 className="mx-auto h-4 w-4 animate-spin" />
              </td></tr>
            )}
            {!codesQuery.isLoading && codes.length === 0 && (
              <tr><td colSpan={7} className="px-3 py-8 text-center text-muted">还没有邀请码，先生成几个</td></tr>
            )}
            {codes.map(c => {
              const st = INVITE_STATUS[c.status] ?? INVITE_STATUS.available
              return (
                <tr key={c.id} className="border-b border-border/60 last:border-0">
                  <td className="px-3 py-2">
                    <span className={cn('font-mono tracking-wide', c.status === 'available' ? 'text-foreground' : 'text-muted line-through decoration-1')}>
                      {c.code}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-muted">{c.note || '—'}</td>
                  <td className="px-3 py-2">
                    <span className={cn('rounded px-1.5 py-0.5 text-[10px] font-medium', st.cls)}>{st.label}</span>
                  </td>
                  <td className="px-3 py-2 font-mono text-secondary">
                    {c.max_uses === 0 ? `${c.used_count}/不限` : `${c.used_count}/${c.max_uses}`}
                  </td>
                  <td className="px-3 py-2">
                    {c.uses.length === 0
                      ? <span className="text-muted/60">—</span>
                      : <span className="text-secondary">{c.uses[0].email}</span>}
                  </td>
                  <td className="px-3 py-2">{fmtTime(c.created_at)}</td>
                  <td className="px-3 py-2">
                    <div className="flex items-center justify-end gap-1">
                      {c.status !== 'used' && (
                        <button onClick={() => copy(c.code)} title="复制"
                          className="inline-flex h-7 items-center gap-1 rounded-btn border border-border px-2 text-[11px] text-muted transition-colors hover:text-foreground hover:border-accent/40 cursor-pointer">
                          <Copy className="h-3 w-3" />{copied === c.code ? '已复制' : '复制'}
                        </button>
                      )}
                      <button
                        onClick={() => toggleMut.mutate({ id: c.id, disabled: !c.disabled })}
                        disabled={toggleMut.isPending || c.status === 'used'}
                        className={cn(
                          'inline-flex h-7 items-center gap-1 rounded-btn border border-border px-2 text-[11px] transition-colors disabled:opacity-40 cursor-pointer',
                          c.disabled ? 'text-emerald-400 hover:bg-emerald-500/10' : 'text-warning hover:bg-warning/10',
                        )}
                      >
                        {c.disabled ? <CheckCircle2 className="h-3 w-3" /> : <Ban className="h-3 w-3" />}
                        {c.disabled ? '恢复' : '停用'}
                      </button>
                    </div>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
