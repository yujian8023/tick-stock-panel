/**
 * 访问认证页 — 邮箱注册 / 登录 / 邮箱验证 / 忘记密码（多用户账号体系）。
 *
 * 五态（由 /api/accounts/status 驱动）:
 *   - initialized=false → 显示「注册」（系统首个账号自动成为管理员）
 *   - initialized=true, authenticated=false → 登录页（可切换注册 / 忘记密码）
 *   - authenticated=true → 直接进入面板
 *   - register 成功后 → 「验证邮箱」步骤（必须完成，验证通过后才发放会话）
 *   - forgot / reset → 忘记密码自助重置流程
 *
 * 兼容: 后端若无多用户体系（旧版 /api/accounts 404）时, 回退到原
 * 面板密码登录（/api/auth/setup + /api/auth/login）。
 */
import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useMutation } from '@tanstack/react-query'
import { motion } from 'framer-motion'
import { ArrowLeft, BadgeCheck, Eye, EyeOff, Loader2, Lock, Mail, MailCheck, ShieldAlert, Sparkles, UserPlus } from 'lucide-react'
import { api, type AccountUser } from '@/lib/api'
import { cn } from '@/lib/cn'

type Mode = 'login' | 'register' | 'verify' | 'forgot' | 'reset'

export function Auth({ initialMode = 'login' }: { initialMode?: Mode }) {
  const navigate = useNavigate()
  const [mode, setMode] = useState<Mode>(initialMode)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const INVITE_CODE_RE = /^[A-Za-z0-9-]{6,32}$/
  const [code, setCode] = useState('')
  const [showPwd, setShowPwd] = useState(false)
  const [localError, setLocalError] = useState('')
  const [notice, setNotice] = useState('')
  const [devCode, setDevCode] = useState('')
  const [resending, setResending] = useState(false)

  // 账号体系状态: 加载中(null) / 可用 / 回退旧面板密码
  const [status, setStatus] = useState<{ initialized: boolean; authenticated: boolean; user: AccountUser | null } | null>(null)
  const [legacy, setLegacy] = useState<{ configured: boolean; authenticated: boolean } | null>(null)

  useEffect(() => {
    // 优先多用户账号体系
    api.accountStatus()
      .then(s => {
        setStatus(s)
        if (s.authenticated && s.user) {
          navigate('/', { replace: true })
        } else if (!s.initialized) {
          setMode('register') // 系统未初始化 → 注册首个管理员
        }
      })
      .catch(() => {
        // 旧版后端: 回退面板密码模式
        api.authStatus()
          .then(s => {
            setLegacy(s)
            if (s.authenticated) navigate('/', { replace: true })
          })
          .catch(() => setLegacy({ configured: false, authenticated: false }))
      })
  }, [navigate])

  const isAccounts = status !== null
  const isSetup = legacy !== null && !legacy.configured // 旧版设密码模式

  const go = (m: Mode) => { setMode(m); setLocalError(''); setNotice('') }

  const submitMut = useMutation({
    mutationFn: async () => {
      if (!isAccounts) {
        if (isSetup) return api.authSetup(password)
        return api.authLogin(password)
      }
      if (mode === 'register') return api.accountRegister(email, password, inviteCode.trim())
      if (mode === 'login') return api.accountLogin(email, password)
      if (mode === 'verify') return api.accountVerifyEmail(code, email)
      if (mode === 'forgot') return api.accountForgotPassword(email)
      return api.accountResetPassword(email, code, password) // reset
    },
    onSuccess: (data: any) => {
      if (mode === 'register') {
        // 注册成功 → 进入邮箱验证。验证码已由后端随注册一并发出，不再重复请求（避免触发 60 秒限流）
        const r = (data ?? {}) as { sent?: boolean; dev_code?: string | null }
        go('verify')
        setDevCode(r.dev_code ?? '')
        setNotice(r.sent === false
          ? '未配置邮件服务，当前为开发模式：验证码见下方（生产环境请在「设置 → 邮件推送」配置 SMTP）'
          : '验证码已发送至你的邮箱（15 分钟内有效）')
        return
      }
      if (mode === 'verify') {
        navigate('/', { replace: true })
        return
      }
      if (mode === 'forgot') {
        if (data?.dev_code) {
          setDevCode(data.dev_code)
          setNotice('开发模式：重置验证码见下方（生产环境将发送至你的邮箱）')
          go('reset')
        } else {
          setNotice('若该邮箱已注册，重置验证码已发送（15 分钟内有效）。请查收邮件（含垃圾箱），未收到可稍后重试。')
          go('reset')
        }
        return
      }
      if (mode === 'reset') {
        setNotice('密码已重置，请使用新密码登录')
        go('login')
        return
      }
      // login
      const redirect = new URLSearchParams(window.location.search).get('redirect') || '/'
      navigate(redirect, { replace: true })
    },
    onError: (err: any) => {
      const msg = err?.message || ''
      if (mode === 'login' && msg.includes('EMAIL_UNVERIFIED')) {
        go('verify')
        setDevCode('')
        setNotice('该邮箱还未完成验证，正在重新发送验证码')
        api.accountSendVerify(email)
          .then(r => {
            if (r.sent === false && r.dev_code) {
              setDevCode(r.dev_code)
              setNotice('未配置邮件服务，当前为开发模式：验证码见下方')
            } else if (r.sent) {
              setNotice('验证码已发送至你的邮箱（15 分钟内有效）')
            } else {
              setNotice('该邮箱还未完成验证，请点击下方「重新发送验证码」')
            }
          })
          .catch(() => setNotice('该邮箱还未完成验证，请点击下方「重新发送验证码」'))
        return
      }
      setLocalError(msg || (isSetup ? '设置失败' : '操作失败'))
    },
  })

  const resendCode = async () => {
    if (!email) { setLocalError('请输入邮箱地址'); return }
    setResending(true)
    setLocalError('')
    try {
      const r = await api.accountSendVerify(email)
      if (r.already_verified) {
        setNotice('该邮箱已完成验证，可直接登录')
        return
      }
      if (r.sent === false && r.dev_code) {
        setDevCode(r.dev_code)
        setNotice('未配置邮件服务，当前为开发模式：验证码见下方')
      } else if (r.sent === false) {
        setNotice('发送过于频繁（同邮箱 60 秒一次），请稍后重试')
      } else {
        setNotice('验证码已重新发送（15 分钟内有效）')
      }
    } catch (err: any) {
      setLocalError(err?.message || '发送失败')
    } finally {
      setResending(false)
    }
  }

  // 内测邀请码：首个账号（库内无用户）免码，其余必填
  const inviteRequired = mode === 'register' && status?.initialized !== false
  const inviteCodeClean = inviteCode.trim()
  const inviteFormatOk = INVITE_CODE_RE.test(inviteCodeClean)

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault()
    setLocalError('')
    const emailOk = /^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$/.test(email.trim())
    if (isAccounts && mode !== 'login' && mode !== 'reset' && mode !== 'forgot' && !emailOk) {
      setLocalError('请输入正确的邮箱地址')
      return
    }
    if (mode === 'register' || mode === 'reset') {
      if (password.length < 6) { setLocalError('密码至少 6 位'); return }
      if (password !== confirmPassword) { setLocalError('两次密码不一致'); return }
    }
    if (mode === 'register' && inviteRequired) {
      if (!inviteCodeClean) { setLocalError('请填写内测邀请码'); return }
      if (!INVITE_CODE_RE.test(inviteCodeClean)) {
        setLocalError('邀请码格式不正确，应形如 LZZ-XXXX-XXXX（区分大小写）')
        return
      }
    }
    if (mode === 'verify' && !code.trim()) { setLocalError('请输入验证码'); return }
    if (mode === 'reset' && !code.trim()) { setLocalError('请输入验证码'); return }
    if (isSetup && password.length < 6) { setLocalError('密码至少 6 位'); return }
    submitMut.mutate()
  }

  if (status === null && legacy === null) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-base">
        <Loader2 className="h-6 w-6 animate-spin text-muted" />
      </div>
    )
  }

  const title = isAccounts
    ? ({ login: '登录', register: '创建账号', verify: '验证邮箱', forgot: '忘记密码', reset: '重置密码' } as const)[mode]
    : (isSetup ? '设置访问密码' : '登录访问')
  const subtitle = isAccounts
    ? ({ login: '请输入邮箱与密码以继续', register: status?.initialized === false ? '首个注册账号自动成为管理员' : '创建账号，验证邮箱后即可使用（免费版，可随时升级）', verify: '输入 6 位验证码完成邮箱验证，验证后自动进入', forgot: '输入注册邮箱，验证码将发送至已验证邮箱', reset: '输入验证码并设置新密码' } as const)[mode]
    : (isSetup ? '首次使用, 请为面板设置访问密码' : '请输入访问密码以继续')

  return (
    <div className="relative flex min-h-screen items-center justify-center overflow-hidden bg-base px-4">
      <Link
        to="/"
        className="absolute left-4 top-4 z-10 inline-flex items-center gap-1.5 rounded-lg border border-border bg-surface/70 px-3 py-2 text-xs text-muted backdrop-blur transition-colors hover:text-foreground"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        返回首页
      </Link>

      {/* 背景辉光(与 Onboarding 风格一致) */}
      <div className="pointer-events-none absolute inset-0 bg-[radial-gradient(circle_at_30%_20%,rgba(139,92,246,0.15),transparent_40%),radial-gradient(circle_at_70%_80%,rgba(59,130,246,0.12),transparent_40%)]" />

      <motion.div
        initial={{ opacity: 0, y: 16 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.4, ease: [0.16, 1, 0.3, 1] }}
        className="relative w-full max-w-sm"
      >
        {/* 品牌区：蜡烛仔招手 + 名字 + 宗旨 */}
        <div className="mb-6 flex flex-col items-center gap-3">
          <img
            src="/mascot/hello-transparent.png"
            alt="蜡烛仔"
            className="h-24 w-24 object-contain drop-shadow-[0_10px_24px_rgba(216,57,46,0.35)]"
          />
          <div className="flex items-center gap-2">
            <h1 className="text-lg font-semibold tracking-tight text-foreground">蜡烛仔 AI</h1>
            <span className="rounded-[5px] bg-[#D8392E] px-1.5 pb-[1px] pt-[2px] text-[10px] font-bold leading-none text-white">
              AI
            </span>
          </div>
          <p className="text-[11px] tracking-wide text-muted">把工具交给散户，把判断留给自己。</p>
        </div>

        <div className="rounded-card border border-border bg-surface/90 p-6 shadow-2xl backdrop-blur">
          {/* 标题区: 图标 + 文案随模式切换 */}
          <div className="mb-5 flex items-center gap-2.5">
            <div className={cn(
              'grid h-9 w-9 place-items-center rounded-lg',
              isAccounts && mode === 'register' ? 'bg-accent/15 text-accent'
                : isAccounts && (mode === 'verify' || mode === 'forgot' || mode === 'reset') ? 'bg-emerald-500/15 text-emerald-400'
                : 'bg-purple-500/15 text-purple-400',
            )}>
              {isAccounts && mode === 'register' ? <UserPlus className="h-5 w-5" />
                : isAccounts && (mode === 'verify' || mode === 'forgot' || mode === 'reset') ? <MailCheck className="h-5 w-5" />
                : <Lock className="h-5 w-5" />}
            </div>
            <div>
              <div className="text-sm font-medium text-foreground">{title}</div>
              <div className="text-[11px] text-muted">{subtitle}</div>
            </div>
          </div>

          <form onSubmit={handleSubmit} className="space-y-3">
            {/* 邮箱(账号体系 + 非 verify) */}
            {isAccounts && mode !== 'verify' && (
              <div className="relative">
                <input
                  type="email"
                  value={email}
                  onChange={e => setEmail(e.target.value)}
                  placeholder="邮箱地址"
                  autoFocus={mode === 'login' || mode === 'register' || mode === 'forgot'}
                  autoComplete="email"
                  className="h-10 w-full rounded-btn border border-border bg-base pl-9 pr-3 text-sm text-foreground outline-none transition-colors focus:border-accent/50"
                />
                <Mail className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
              </div>
            )}

            {/* 验证码(verify / reset) */}
            {(mode === 'verify' || mode === 'reset') && (
              <div className="relative">
                <input
                  type="text"
                  value={code}
                  onChange={e => setCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                  placeholder={mode === 'verify' ? '6 位邮箱验证码' : '6 位重置验证码'}
                  autoFocus
                  inputMode="numeric"
                  className="h-10 w-full rounded-btn border border-border bg-base pl-3 pr-3 text-center text-base tracking-[0.5em] text-foreground outline-none transition-colors focus:border-accent/50"
                />
              </div>
            )}

            {/* 密码输入 */}
            {(mode === 'login' || mode === 'register' || mode === 'reset') && (
              <div className="relative">
                <input
                  type={showPwd ? 'text' : 'password'}
                  value={password}
                  onChange={e => setPassword(e.target.value)}
                  placeholder={isAccounts ? (mode === 'reset' ? '新密码 (至少 6 位)' : '密码 (至少 6 位)') : '访问密码'}
                  autoFocus={!isAccounts}
                  autoComplete={isAccounts ? (mode === 'register' || mode === 'reset' ? 'new-password' : 'current-password') : 'current-password'}
                  className="h-10 w-full rounded-btn border border-border bg-base px-3 pr-9 text-sm text-foreground outline-none transition-colors focus:border-accent/50"
                />
                <button
                  type="button"
                  onClick={() => setShowPwd(s => !s)}
                  className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-muted hover:text-foreground"
                  tabIndex={-1}
                >
                  {showPwd ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                </button>
              </div>
            )}

            {/* 确认密码(注册 / 重置) */}
            {(mode === 'register' || mode === 'reset') && (
              <input
                type={showPwd ? 'text' : 'password'}
                value={confirmPassword}
                onChange={e => setConfirmPassword(e.target.value)}
                placeholder="再次输入新密码"
                autoComplete="new-password"
                className="h-10 w-full rounded-btn border border-border bg-base px-3 text-sm text-foreground outline-none transition-colors focus:border-accent/50"
              />
            )}

            {/* 邀请码(内测) — 一码一人，注册成功即失效 */}
            {mode === 'register' && (
              <>
                <input
                  type="text"
                  value={inviteCode}
                  onChange={e => setInviteCode(e.target.value.replace(/\s/g, ''))}
                  placeholder={inviteRequired ? '内测邀请码（必填）' : '内测邀请码（首个账号可留空）'}
                  autoComplete="off"
                  spellCheck={false}
                  className={cn(
                    'h-10 w-full rounded-btn border bg-base px-3 text-sm text-foreground outline-none transition-colors focus:border-accent/50',
                    inviteCodeClean && !inviteFormatOk ? 'border-danger/60' : 'border-border',
                  )}
                />
                {inviteRequired && !inviteCodeClean && (
                  <div className="-mt-1 text-[11px] text-muted/70">
                    内测期不开放公开注册，请向管理员索取邀请码
                  </div>
                )}
                {inviteCodeClean && !inviteFormatOk && (
                  <div className="-mt-1 text-[11px] text-danger">
                    邀请码格式不正确，应形如 LZZ-XXXX-XXXX（区分大小写）
                  </div>
                )}
              </>
            )}

            {/* 开发模式验证码 / 提示 */}
            {devCode && (mode === 'verify' || mode === 'reset') && (
              <div className="flex items-center justify-center gap-2 rounded-btn bg-emerald-500/10 px-3 py-2.5">
                <BadgeCheck className="h-4 w-4 text-emerald-400" />
                <span className="text-base font-semibold tracking-[0.3em] text-emerald-400">{devCode}</span>
              </div>
            )}

            {/* 提示 / 错误 */}
            {notice && !localError && (
              <div className="flex items-start gap-1.5 rounded-btn bg-accent/10 px-3 py-2 text-[11px] leading-relaxed text-accent">
                <MailCheck className="mt-px h-3.5 w-3.5 shrink-0" />
                <span>{notice}</span>
              </div>
            )}
            {(localError || submitMut.error) && (
              <div className="flex items-start gap-1.5 rounded-btn bg-danger/10 px-3 py-2 text-[11px] text-danger">
                <ShieldAlert className="mt-px h-3.5 w-3.5 shrink-0" />
                <span>{localError}</span>
              </div>
            )}

            <button
              type="submit"
              disabled={
                submitMut.isPending
                || (isAccounts && mode !== 'verify' && mode !== 'forgot' && !email)
                || (mode === 'verify' && !code)
                || (mode === 'reset' && (!code || !password))
                || (mode === 'register' && inviteRequired && !inviteFormatOk)
              }
              className="inline-flex h-10 w-full items-center justify-center gap-1.5 rounded-btn bg-accent text-sm font-medium text-white transition-colors hover:bg-accent/90 disabled:opacity-50"
            >
              {submitMut.isPending ? (
                <><Loader2 className="h-4 w-4 animate-spin" />处理中…</>
              ) : (
                <>{isAccounts ? ({ login: '登录', register: '注册并发送验证码', verify: '完成验证并进入', forgot: '发送验证码', reset: '重置密码' } as const)[mode] : (isSetup ? '设置并进入' : '登录')}</>
              )}
            </button>
          </form>

          {/* 底部导航 */}
          {isAccounts && (
            <div className="mt-4 flex items-center justify-between text-[11px] text-muted">
              {mode === 'login' ? (
                <>
                  <span>
                    还没有账号？{' '}
                    <button type="button" onClick={() => go('register')} className="text-accent underline-offset-2 hover:underline">免费注册</button>
                  </span>
                  <button type="button" onClick={() => go('forgot')} className="underline-offset-2 hover:underline hover:text-foreground">忘记密码？</button>
                </>
              ) : mode === 'verify' ? (
                <>
                  <button
                    type="button"
                    onClick={resendCode}
                    disabled={resending}
                    className="underline-offset-2 hover:underline hover:text-foreground disabled:opacity-50"
                  >
                    {resending ? '发送中…' : '没收到？重新发送验证码'}
                  </button>
                  <button
                    type="button"
                    onClick={() => go('login')}
                    className="inline-flex items-center gap-1 underline-offset-2 hover:underline hover:text-foreground"
                  >
                    <ArrowLeft className="h-3 w-3" />返回登录
                  </button>
                </>
              ) : mode === 'register' ? (
                <button
                  type="button"
                  onClick={() => go('login')}
                  className="inline-flex items-center gap-1 text-accent underline-offset-2 hover:underline"
                >
                  <ArrowLeft className="h-3 w-3" />已有账号？去登录
                </button>
              ) : (
                <button type="button" onClick={() => go('login')} className="inline-flex items-center gap-1 text-accent underline-offset-2 hover:underline">
                  <ArrowLeft className="h-3 w-3" />返回登录
                </button>
              )}
            </div>
          )}

          {/* 提示: 旧版设密码模式告知本机限制 */}
          {isSetup && (
            <div className="mt-3 space-y-1.5 text-[10px] leading-relaxed text-muted/70">
              <p>
                出于安全考虑, 首次设置密码需在服务器本机或内网访问时操作。公网环境下仅可登录。
              </p>
            </div>
          )}
        </div>

        <div className="mt-4 flex items-center justify-center gap-1.5 text-[10px] text-muted/60">
          <Sparkles className="h-3 w-3" />
          自托管量化工作台 · 数据完全掌握在自己手里
        </div>
        <p className="mx-auto mt-2 max-w-xs text-center text-[10px] leading-relaxed text-muted/50">
          本站为量化研究工具，所有指标、信号与分析不构成投资建议；模拟盘使用虚拟资金，与实盘无关；行情数据来自第三方，可能存在延迟或缺失。
        </p>
      </motion.div>
    </div>
  )
}
