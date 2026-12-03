/**
 * 公开宣传首页：未登录访问 `/` 时展示。
 *
 * 设计约束：
 *   - 只讲“是什么、能干什么、口径如何”，不出现任何收费/套餐/额度内容；
 *   - 产品截图来自 beta 实拍，统一 16:10，不虚构数字；
 *   - 不引 ECharts 等重库，首屏只加载吉祥物与一张实拍图。
 */
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Activity,
  ArrowRight,
  BarChart3,
  BellRing,
  BrainCircuit,
  Check,
  ChevronDown,
  DatabaseZap,
  FileText,
  GitBranch,
  Layers,
  LineChart,
  Menu,
  Radar,
  Search,
  Server,
  Sparkles,
  Target,
  X,
  type LucideIcon,
} from 'lucide-react'
import { Logo } from '@/components/Logo'
import { DataSourceThanks } from '@/components/DataSourceThanks'
import { cn } from '@/lib/cn'

const NAV = [
  { label: '能做什么', href: '#features' },
  { label: '研究闭环', href: '#workflow' },
  { label: 'AI 助手', href: '#assistant' },
  { label: '数据与口径', href: '#data' },
  { label: '常见问题', href: '#faq' },
]

type Capability = {
  icon: LucideIcon
  title: string
  desc: string
  tags: string[]
}

const CAPABILITIES: Capability[] = [
  {
    icon: Radar,
    title: '看清市场',
    desc: '市场环境、情绪周期、指标宽表与指数复盘，先把今天处在什么位置看清楚。',
    tags: ['市场环境', '市场指标', '指数复盘', '连板梯队'],
  },
  {
    icon: FileText,
    title: '研究个股',
    desc: '行情、概念、行业、财务放在同一张桌上；AI 能读三表，也能翻股本与十大股东。',
    tags: ['个股分析', '财务分析', 'AI 财报解读', '十大股东'],
  },
  {
    icon: GitBranch,
    title: '验证想法',
    desc: '25 个内置策略、因子检验、三种回测模式，把「我觉得」变成可复现的结果。',
    tags: ['策略选股', '因子平台', '回测', '模拟盘'],
  },
  {
    icon: BellRing,
    title: '盯住变化',
    desc: '策略、个股、异动与自选四类监控，触发时写明命中了哪条条件。',
    tags: ['监控中心', '异动监控', '自选', '持仓提醒'],
  },
]

type WorkflowStep = {
  no: string
  title: string
  desc: string
  img: string
  alt: string
}

const WORKFLOW: WorkflowStep[] = [
  {
    no: '01',
    title: '看市场',
    desc: '市场环境、情绪周期、指标宽表先定背景，不从一只票开始。',
    img: '/landing/market-cycle.png',
    alt: '蜡烛仔市场环境页：情绪周期与阶段规律',
  },
  {
    no: '02',
    title: '找标的',
    desc: '用策略扫描、概念 / 行业筛选缩小范围，再看财务质量与股东结构。',
    img: '/landing/financials.png',
    alt: '蜡烛仔财务分析页：核心指标与财务质量',
  },
  {
    no: '03',
    title: '验策略',
    desc: '三种回测模式，带 T+1、手续费、滑点与止损约束；结果可导出、可复测。',
    img: '/landing/backtest.png',
    alt: '蜡烛仔回测页：收益、回撤、胜率与净值曲线',
  },
  {
    no: '04',
    title: '盯变化',
    desc: '四类监控规则 + 全市场异动，触发时说明命中了哪条条件。',
    img: '/landing/abnormal.png',
    alt: '蜡烛仔异动监控页：涨停、新高、放量等信号',
  },
]

const DATA_PILLARS = [
  {
    icon: DatabaseZap,
    title: '数据可追溯',
    desc: '行情与指标落盘，来源、更新时间在「数据」页可查。',
  },
  {
    icon: Server,
    title: '盘后自动更新',
    desc: '交易日 15:35 自动拉日 K、重算指标，第二天打开就是新的。',
  },
  {
    icon: Layers,
    title: '口径公开',
    desc: '指标怎么算、回测用了什么约束，写在页面与文档里。',
  },
  {
    icon: BarChart3,
    title: '股票 + ETF',
    desc: '日线与分钟数据按资产类型与周期路由，选股、回测、监控共用一套口径。',
  },
]

const FAQS = [
  {
    q: 'AI 会替我做决定吗？',
    a: '不会。它只把数据、算法与口径摆清楚，买不买、卖不卖仍由你判断。',
  },
  {
    q: '需要自己安装吗？',
    a: 'beta 版直接用浏览器注册使用，不需要安装客户端。',
  },
  {
    q: '数据从哪里来？',
    a: '行情源插件化接入，日线与分钟数据落盘；具体来源与更新时间可在「数据」页查看。',
  },
  {
    q: '适合谁？',
    a: '适合有自己方法、愿意用历史数据验证的 A 股研究者；不适合找代码、跟单或求涨停的人。',
  },
  {
    q: '和看盘软件有什么区别？',
    a: '不替代看盘软件，也不做涨停预测；它是一张研究工作台，重点在指标、回测、监控与 AI 取数。',
  },
]

function SectionHeading({
  eyebrow,
  title,
  desc,
  align = 'left',
}: {
  eyebrow: string
  title: string
  desc?: string
  align?: 'left' | 'center'
}) {
  return (
    <div className={cn('max-w-[760px]', align === 'center' && 'mx-auto text-center')}>
      <div className="mb-4 flex items-center gap-2 text-[11px] font-semibold uppercase tracking-[0.18em] text-[#A78BFA]">
        <span className="h-px w-6 bg-[#8B5CF6]/60" />
        {eyebrow}
      </div>
      <h2 className="text-[30px] font-semibold leading-[1.18] tracking-[-0.025em] text-[#F7F5F2] sm:text-[38px]">
        {title}
      </h2>
      {desc && (
        <p className="mt-4 text-[15px] leading-7 text-[#A7A3AE]">{desc}</p>
      )}
    </div>
  )
}

function PrimaryCta({ to, children, className }: { to: string; children: React.ReactNode; className?: string }) {
  return (
    <Link
      to={to}
      className={cn(
        'group inline-flex h-12 items-center justify-center gap-2 rounded-xl bg-[#8B5CF6] px-6 text-[14px] font-semibold text-white shadow-[0_12px_32px_rgba(139,92,246,0.28)] transition-all duration-300 hover:-translate-y-0.5 hover:bg-[#7C4DEB] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#A78BFA]/70 focus-visible:ring-offset-2 focus-visible:ring-offset-[#0B0C10]',
        className,
      )}
    >
      {children}
      <ArrowRight className="h-4 w-4 transition-transform duration-300 group-hover:translate-x-0.5" />
    </Link>
  )
}

function GhostCta({ to, children, className }: { to: string; children: React.ReactNode; className?: string }) {
  return (
    <Link
      to={to}
      className={cn(
        'inline-flex h-12 items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/[0.03] px-5 text-[14px] font-medium text-[#D8D4DE] transition-colors hover:border-white/20 hover:bg-white/[0.06] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/30',
        className,
      )}
    >
      {children}
    </Link>
  )
}

function NavBar({ onOpen }: { onOpen: () => void }) {
  return (
    <header className="sticky top-0 z-50 border-b border-white/[0.06] bg-[#0B0C10]/[0.82] backdrop-blur-xl">
      <div className="mx-auto flex h-[68px] max-w-[1200px] items-center justify-between px-5 sm:px-6">
        <a href="#top" className="flex items-center gap-2.5 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#8B5CF6]/60">
          <Logo size={30} />
          <span className="text-[15px] font-semibold tracking-tight text-[#F7F5F2]">蜡烛仔 <span className="text-[#A78BFA]">AI</span></span>
          <span className="ml-1 hidden items-center gap-1.5 rounded-full border border-[#D8B25A]/25 bg-[#D8B25A]/[0.06] px-2 py-0.5 text-[10px] font-medium tracking-wide text-[#D8B25A] sm:inline-flex">
            <span className="h-1 w-1 rounded-full bg-[#D8B25A]" />
            内测中
          </span>
        </a>

        <nav className="hidden items-center gap-1 lg:flex" aria-label="首页导航">
          {NAV.map(item => (
            <a
              key={item.href}
              href={item.href}
              className="rounded-lg px-3 py-2 text-[13px] text-[#A7A3AE] transition-colors hover:text-[#F7F5F2] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/20"
            >
              {item.label}
            </a>
          ))}
        </nav>

        <div className="hidden items-center gap-2 sm:flex">
          <Link
            to="/login"
            className="rounded-lg px-3 py-2 text-[13px] font-medium text-[#C9C5D0] transition-colors hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/20"
          >
            登录
          </Link>
          <Link
            to="/register"
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#8B5CF6] px-4 text-[13px] font-semibold text-white transition-colors hover:bg-[#7C4DEB] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#A78BFA]/70"
          >
            开始使用
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>

        <button
          type="button"
          onClick={onOpen}
          className="grid h-10 w-10 place-items-center rounded-lg border border-white/10 text-[#D8D4DE] sm:hidden"
          aria-label="打开导航菜单"
        >
          <Menu className="h-5 w-5" />
        </button>
      </div>
    </header>
  )
}

function MobileMenu({ open, onClose }: { open: boolean; onClose: () => void }) {
  useEffect(() => {
    if (!open) return
    const previous = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => { document.body.style.overflow = previous }
  }, [open])

  if (!open) return null

  return (
    <div className="fixed inset-0 z-[60] sm:hidden" role="dialog" aria-modal="true" aria-label="首页导航">
      <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" onClick={onClose} />
      <div className="absolute inset-x-3 top-3 rounded-2xl border border-white/10 bg-[#121318] p-4 shadow-2xl">
        <div className="mb-4 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <Logo size={28} />
            <span className="text-[15px] font-semibold text-white">蜡烛仔 AI</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="grid h-9 w-9 place-items-center rounded-lg border border-white/10 text-[#C9C5D0]"
            aria-label="关闭导航菜单"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="flex flex-col">
          {NAV.map(item => (
            <a
              key={item.href}
              href={item.href}
              onClick={onClose}
              className="border-b border-white/[0.06] py-3.5 text-[14px] text-[#D8D4DE] last:border-0"
            >
              {item.label}
            </a>
          ))}
        </div>
        <div className="mt-5 grid grid-cols-2 gap-2">
          <GhostCta to="/login" className="h-11">登录</GhostCta>
          <PrimaryCta to="/register" className="h-11 px-4">开始使用</PrimaryCta>
        </div>
      </div>
    </div>
  )
}

export function Landing() {
  const [menuOpen, setMenuOpen] = useState(false)

  // 轻量的进入动画：只做 12px 上移淡入；减少动效时直接全部显示。
  useEffect(() => {
    const nodes = document.querySelectorAll<HTMLElement>('[data-reveal]')
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    if (reduce) {
      nodes.forEach(node => node.classList.add('is-visible'))
      return
    }
    const observer = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (!entry.isIntersecting) return
        entry.target.classList.add('is-visible')
        observer.unobserve(entry.target)
      })
    }, { threshold: 0.12, rootMargin: '0px 0px -6% 0px' })
    nodes.forEach(node => observer.observe(node))
    return () => observer.disconnect()
  }, [])

  return (
    <div className="landing-page min-h-screen overflow-x-hidden bg-[#0B0C10] text-[#F7F5F2]">
      <NavBar onOpen={() => setMenuOpen(true)} />
      <MobileMenu open={menuOpen} onClose={() => setMenuOpen(false)} />

      <main id="top">
        {/* ===== 首屏 ===== */}
        <section className="relative isolate overflow-hidden border-b border-white/[0.06] pb-20 pt-16 sm:pb-24 sm:pt-20 lg:pb-28 lg:pt-24">
          <div className="pointer-events-none absolute inset-0 -z-10">
            <div className="landing-grid absolute inset-0 opacity-[0.55]" />
            <div className="absolute -left-40 top-[-160px] h-[560px] w-[560px] rounded-full bg-[#8B5CF6]/[0.16] blur-[120px]" />
            <div className="absolute -right-44 top-24 h-[520px] w-[520px] rounded-full bg-[#D8B25A]/[0.08] blur-[130px]" />
            <div className="absolute inset-x-0 bottom-0 h-40 bg-gradient-to-t from-[#0B0C10] to-transparent" />
          </div>

          <div className="mx-auto grid max-w-[1200px] items-center gap-14 px-5 sm:px-6 lg:grid-cols-[1.04fr_0.96fr] lg:gap-10">
            <div className="max-w-[620px]">
              <div className="mb-5 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.035] px-3 py-1.5 text-[11px] text-[#C9C5D0]">
                <span className="h-1.5 w-1.5 rounded-full bg-[#D8B25A] shadow-[0_0_10px_rgba(216,178,90,0.55)]" />
                面向 A 股散户 · 内测中
                <span className="text-[#6F6A78]">/</span>
                <span className="text-[#A7A3AE]">每个结论可复验</span>
              </div>

              <h1 className="text-[38px] font-semibold leading-[1.08] tracking-[-0.04em] text-[#F7F5F2] sm:text-[52px] lg:text-[62px]">
                红绿都看得懂，
                <br />
                涨跌都算得清。
              </h1>

              <p className="mt-6 max-w-[540px] text-[15px] leading-8 text-[#A7A3AE] sm:text-[16px]">
                蜡烛仔 AI 是给散户用的 A 股研究工作台。行情、指标、策略、财务与 AI 助手放在同一张桌上，
                先看清市场处在什么位置，再决定要不要动手。
              </p>

              <div className="mt-8 flex flex-wrap items-center gap-3">
                <PrimaryCta to="/register">开始使用</PrimaryCta>
                <a
                  href="#features"
                  className="inline-flex h-12 items-center gap-2 rounded-xl border border-white/10 px-5 text-[14px] font-medium text-[#D8D4DE] transition-colors hover:border-white/20 hover:bg-white/[0.04] hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/30"
                >
                  看看能做什么
                  <ChevronDown className="h-4 w-4" />
                </a>
              </div>

              <div className="mt-8 flex flex-wrap items-center gap-x-5 gap-y-2 text-[12px] text-[#8E8A97]">
                {['全 A 股 + ETF', '盘后 15:35 自动更新', '指标与回测口径可查'].map(text => (
                  <span key={text} className="inline-flex items-center gap-1.5">
                    <Check className="h-3.5 w-3.5 text-[#A78BFA]" />
                    {text}
                  </span>
                ))}
              </div>
            </div>

            <div className="relative mx-auto h-[390px] w-full max-w-[560px] sm:h-[440px] lg:h-[500px]">
              <div className="absolute right-2 top-[-26px] z-20 w-[170px] sm:w-[205px] lg:w-[235px]">
                <div className="landing-mascot relative">
                  <div className="absolute inset-x-8 bottom-2 h-10 rounded-full bg-[#D8392E]/25 blur-2xl" />
                  <img
                    src="/landing/mascot-hero.png"
                    alt="蜡烛仔 3D 吉祥物"
                    width={720}
                    height={720}
                    className="relative z-10 w-full drop-shadow-[0_24px_40px_rgba(0,0,0,0.45)]"
                  />
                </div>
              </div>

              <div className="absolute inset-x-0 bottom-2 top-16 rotate-[-1.5deg] rounded-[20px] border border-white/10 bg-[#121318] p-2 shadow-[0_30px_80px_rgba(0,0,0,0.5)] sm:top-20">
                <img
                  src="/landing/market-regime.png"
                  alt="蜡烛仔市场环境界面：强势 73 分、四维拆解与状态时间轴"
                  width={1216}
                  height={760}
                  className="h-full w-full rounded-[13px] border border-white/[0.06] object-cover"
                />
                <div className="pointer-events-none absolute inset-x-0 bottom-0 h-24 rounded-b-[20px] bg-gradient-to-t from-[#0B0C10]/75 to-transparent" />
                <div className="absolute bottom-4 left-4 hidden items-center gap-2 rounded-lg border border-white/10 bg-[#0B0C10]/80 px-3 py-1.5 text-[11px] text-[#C9C5D0] backdrop-blur sm:flex">
                  <Activity className="h-3.5 w-3.5 text-[#A78BFA]" />
                  市场环境 · 示例数据
                </div>
              </div>

              <div className="absolute -bottom-2 right-0 z-20 hidden origin-bottom-right rotate-[2deg] rounded-xl border border-[#D8B25A]/20 bg-[#121318]/90 px-3.5 py-2.5 shadow-xl backdrop-blur sm:block">
                <div className="text-[10px] uppercase tracking-[0.16em] text-[#7E7888]">今日状态</div>
                <div className="mt-1 flex items-baseline gap-1.5">
                  <span className="text-[18px] font-semibold text-[#F04438]">强势</span>
                  <span className="font-mono text-[12px] text-[#8E8A97]">73</span>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ===== 能力区 ===== */}
        <section id="features" className="scroll-mt-24 border-b border-white/[0.06] py-20 sm:py-24">
          <div className="mx-auto max-w-[1200px] px-5 sm:px-6">
            <div data-reveal className="landing-reveal flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
              <SectionHeading
                eyebrow="What you can do"
                title="打开蜡烛仔，你能做什么"
                desc="四件事覆盖从看市场到盯变化的主路径；每一块都能在同一个工作台里走完。"
              />
              <div className="hidden shrink-0 items-center gap-2 text-[12px] text-[#7E7888] md:flex">
                <span className="font-mono text-[#A78BFA]">01—04</span>
                <span className="h-px w-10 bg-white/10" />
                <span>一张工作台</span>
              </div>
            </div>

            <div className="mt-10 grid gap-4 sm:grid-cols-2">
              {CAPABILITIES.map((item, index) => (
                <article
                  key={item.title}
                  data-reveal
                  className="landing-reveal group relative overflow-hidden rounded-2xl border border-white/[0.08] bg-[#121318] p-6 transition-colors duration-300 hover:border-[#8B5CF6]/35 sm:p-7"
                  style={{ transitionDelay: `${index * 40}ms` }}
                >
                  <div className="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-[#8B5CF6]/50 to-transparent opacity-0 transition-opacity group-hover:opacity-100" />
                  <div className="flex items-start justify-between gap-4">
                    <div className="grid h-11 w-11 place-items-center rounded-xl border border-[#8B5CF6]/20 bg-[#8B5CF6]/10 text-[#A78BFA]">
                      <item.icon className="h-5 w-5" />
                    </div>
                    <span className="font-mono text-[11px] text-[#5F5A68]">0{index + 1}</span>
                  </div>
                  <h3 className="mt-5 text-[20px] font-semibold tracking-tight text-[#F7F5F2]">{item.title}</h3>
                  <p className="mt-2 min-h-[52px] text-[13px] leading-6 text-[#A7A3AE]">{item.desc}</p>
                  <div className="mt-5 flex flex-wrap gap-1.5">
                    {item.tags.map(tag => (
                      <span key={tag} className="rounded-md border border-white/[0.07] bg-white/[0.025] px-2 py-1 text-[10px] text-[#8E8A97]">
                        {tag}
                      </span>
                    ))}
                  </div>
                </article>
              ))}
            </div>
          </div>
        </section>

        {/* ===== 研究闭环 ===== */}
        <section id="workflow" className="scroll-mt-24 border-b border-white/[0.06] py-20 sm:py-24">
          <div className="mx-auto max-w-[1200px] px-5 sm:px-6">
            <div data-reveal className="landing-reveal">
              <SectionHeading
                eyebrow="Research loop"
                title="一条能走完的研究闭环"
                desc="不是把功能堆在一起：看市场、找标的、验策略、盯变化，四步前后咬合，结论能回到数据里。"
              />
            </div>

            <div className="mt-10 grid gap-4 lg:grid-cols-2">
              {WORKFLOW.map((step, index) => (
                <article
                  key={step.no}
                  data-reveal
                  className="landing-reveal group overflow-hidden rounded-2xl border border-white/[0.08] bg-[#121318]"
                  style={{ transitionDelay: `${index * 50}ms` }}
                >
                  <div className="relative aspect-[16/10] overflow-hidden border-b border-white/[0.06] bg-[#0B0C10]">
                    <img
                      src={step.img}
                      alt={step.alt}
                      width={1216}
                      height={760}
                      loading="lazy"
                      className="h-full w-full object-cover transition-transform duration-700 ease-[cubic-bezier(0.16,1,0.3,1)] group-hover:scale-[1.025]"
                    />
                    <div className="pointer-events-none absolute inset-0 bg-gradient-to-t from-[#0B0C10]/55 via-transparent to-transparent" />
                    <span className="absolute left-4 top-4 inline-flex h-8 min-w-8 items-center justify-center rounded-lg border border-white/10 bg-[#0B0C10]/75 px-2 font-mono text-[11px] text-[#D8B25A] backdrop-blur">
                      {step.no}
                    </span>
                  </div>
                  <div className="flex items-start gap-4 p-5 sm:p-6">
                    <div className="mt-0.5 h-8 w-px shrink-0 bg-gradient-to-b from-[#8B5CF6]/70 to-transparent" />
                    <div>
                      <h3 className="text-[17px] font-semibold text-[#F7F5F2]">{step.title}</h3>
                      <p className="mt-1.5 text-[13px] leading-6 text-[#A7A3AE]">{step.desc}</p>
                    </div>
                  </div>
                </article>
              ))}
            </div>
            <p className="mt-4 text-[11px] text-[#6F6A78]">截图来自 beta 工作台，示例数据；仅演示功能，不代表未来表现。</p>
          </div>
        </section>

        {/* ===== AI 助手 ===== */}
        <section id="assistant" className="relative scroll-mt-24 overflow-hidden border-b border-white/[0.06] py-20 sm:py-24">
          <div className="pointer-events-none absolute right-[-160px] top-1/2 h-[520px] w-[520px] -translate-y-1/2 rounded-full bg-[#8B5CF6]/[0.10] blur-[120px]" />
          <div className="relative mx-auto grid max-w-[1200px] items-center gap-12 px-5 sm:px-6 lg:grid-cols-[0.92fr_1.08fr]">
            <div data-reveal className="landing-reveal">
              <SectionHeading
                eyebrow="AI research assistant"
                title="它替你看，不替你做决定。"
                desc="问一句「宁德时代最近一期十大股东有什么变化」，它会去已落盘的数据里取数、算集中度、标清口径，再把依据摊开给你看。"
              />
              <div className="mt-7 space-y-3">
                {[
                  '只基于已落盘数据回答，不编数',
                  '每条结论可展开核对取数过程',
                  '只摆事实与口径，买卖决定留给你',
                ].map(text => (
                  <div key={text} className="flex items-start gap-2.5 text-[13px] leading-6 text-[#C9C5D0]">
                    <span className="mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full border border-[#8B5CF6]/25 bg-[#8B5CF6]/10">
                      <Check className="h-3 w-3 text-[#A78BFA]" />
                    </span>
                    {text}
                  </div>
                ))}
              </div>
            </div>

            <div data-reveal className="landing-reveal relative">
              <div className="absolute -inset-3 rounded-[26px] bg-gradient-to-br from-[#8B5CF6]/20 via-transparent to-[#D8B25A]/10 blur-xl" />
              <div className="relative overflow-hidden rounded-2xl border border-white/10 bg-[#121318] shadow-[0_30px_80px_rgba(0,0,0,0.45)]">
                <div className="flex items-center justify-between border-b border-white/[0.07] px-4 py-3">
                  <div className="flex items-center gap-2.5">
                    <div className="grid h-7 w-7 place-items-center rounded-lg bg-[#8B5CF6]/[0.12] text-[#A78BFA]">
                      <Sparkles className="h-3.5 w-3.5" />
                    </div>
                    <div>
                      <div className="text-[12px] font-medium text-[#F7F5F2]">AI 研究助手</div>
                      <div className="text-[10px] text-[#6F6A78]">取数 / 计算 / 标注口径</div>
                    </div>
                  </div>
                  <span className="rounded-md border border-[#D8B25A]/20 bg-[#D8B25A]/[0.06] px-2 py-0.5 text-[10px] text-[#D8B25A]">示例</span>
                </div>

                <div className="space-y-4 p-5 sm:p-6">
                  <div className="flex justify-end">
                    <div className="max-w-[86%] rounded-2xl rounded-tr-sm border border-white/[0.07] bg-white/[0.055] px-4 py-3 text-[13px] leading-6 text-[#E7E4EC]">
                      宁德时代最近一期十大股东有什么变化？
                    </div>
                  </div>

                  <div className="flex items-start gap-2.5">
                    <img
                      src="/landing/mascot-hero.png"
                      alt=""
                      width={720}
                      height={720}
                      loading="lazy"
                      className="h-8 w-8 shrink-0 rounded-lg object-contain"
                    />
                    <div className="max-w-[88%] rounded-2xl rounded-tl-sm border border-[#8B5CF6]/20 bg-[#8B5CF6]/[0.075] px-4 py-3">
                      <div className="text-[13px] leading-6 text-[#E7E4EC]">
                        前十大合计占总股本 <span className="font-mono text-[#F7F5F2]">64.69%</span>；香港中央结算较上期减少
                        <span className="font-mono text-[#F7F5F2]"> 7,376.62 </span>
                        万股；厦门瑞庭仍为第一大股东，持股 <span className="font-mono text-[#F7F5F2]">22.04%</span>。
                      </div>
                      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-[#8B5CF6]/15 pt-2.5 text-[10px] text-[#8E8A97]">
                        <span className="rounded bg-white/[0.05] px-1.5 py-0.5">报告期 2026-09-30</span>
                        <span>占比为总股本口径</span>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 rounded-lg border border-white/[0.06] bg-[#0B0C10]/60 px-3 py-2 text-[10px] text-[#6F6A78]">
                    <BrainCircuit className="h-3.5 w-3.5 text-[#A78BFA]" />
                    示例数据；实际回答会随最新报告期变化，取数过程可展开核对。
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ===== 数据与口径 ===== */}
        <section id="data" className="scroll-mt-24 border-b border-white/[0.06] py-20 sm:py-24">
          <div className="mx-auto max-w-[1200px] px-5 sm:px-6">
            <div data-reveal className="landing-reveal">
              <SectionHeading
                eyebrow="Data & definitions"
                title="数据有出处，口径在明处。"
                desc="工具的价值不在「替你下结论」，而在每个结论都能找到来源、算法和约束。"
              />
            </div>

            <div className="mt-10 grid gap-px overflow-hidden rounded-2xl border border-white/[0.08] bg-white/[0.08] sm:grid-cols-2 lg:grid-cols-4">
              {DATA_PILLARS.map((item, index) => (
                <div
                  key={item.title}
                  data-reveal
                  className="landing-reveal group bg-[#0E0F13] p-6 transition-colors hover:bg-[#121318]"
                  style={{ transitionDelay: `${index * 40}ms` }}
                >
                  <div className="flex items-center justify-between">
                    <item.icon className="h-5 w-5 text-[#A78BFA]" />
                    <span className="font-mono text-[10px] text-[#5F5A68]">0{index + 1}</span>
                  </div>
                  <h3 className="mt-6 text-[15px] font-semibold text-[#F7F5F2]">{item.title}</h3>
                  <p className="mt-2 text-[12px] leading-6 text-[#8E8A97]">{item.desc}</p>
                </div>
              ))}
            </div>

            <div data-reveal className="landing-reveal mt-6 flex flex-col gap-4 rounded-2xl border border-[#D8B25A]/15 bg-[#D8B25A]/[0.035] px-6 py-5 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-start gap-3">
                <Target className="mt-0.5 h-4 w-4 shrink-0 text-[#D8B25A]" />
                <p className="text-[13px] leading-6 text-[#C9C5D0]">
                  把工具交给散户，把判断留给自己。不同意我们的口径也没关系——先在页面上看见它。
                </p>
              </div>
              <a
                href="#faq"
                className="inline-flex shrink-0 items-center gap-1.5 text-[12px] font-medium text-[#D8B25A] hover:text-[#E7C778]"
              >
                继续了解
                <ArrowRight className="h-3.5 w-3.5" />
              </a>
            </div>
          </div>
        </section>

        {/* ===== FAQ ===== */}
        <section id="faq" className="scroll-mt-24 border-b border-white/[0.06] py-20 sm:py-24">
          <div className="mx-auto grid max-w-[1200px] gap-10 px-5 sm:px-6 lg:grid-cols-[0.72fr_1.28fr]">
            <div data-reveal className="landing-reveal">
              <SectionHeading
                eyebrow="FAQ"
                title="你可能想问的"
                desc="先把边界说清楚，再开始使用。"
              />
              <div className="mt-8 rounded-2xl border border-white/[0.08] bg-[#121318] p-5">
                <div className="flex items-center gap-2 text-[12px] font-medium text-[#D8D4DE]">
                  <Search className="h-4 w-4 text-[#A78BFA]" />
                  还有别的问题？
                </div>
                <p className="mt-2 text-[12px] leading-6 text-[#8E8A97]">
                  登录后可以在工作台里直接问 AI 助手，或到「数据」页核对指标来源。
                </p>
              </div>
            </div>

            <div data-reveal className="landing-reveal divide-y divide-white/[0.07] border-y border-white/[0.07]">
              {FAQS.map(item => (
                <details key={item.q} className="group py-1">
                  <summary className="flex cursor-pointer list-none items-center justify-between gap-4 py-4 text-[14px] font-medium text-[#E7E4EC] transition-colors hover:text-white [&::-webkit-details-marker]:hidden">
                    {item.q}
                    <ChevronDown className="h-4 w-4 shrink-0 text-[#6F6A78] transition-transform duration-300 group-open:rotate-180" />
                  </summary>
                  <p className="pb-4 pr-8 text-[13px] leading-6 text-[#A7A3AE]">{item.a}</p>
                </details>
              ))}
            </div>
          </div>
        </section>

        {/* ===== 末屏 CTA ===== */}
        <section className="relative overflow-hidden py-20 sm:py-24">
          <div className="pointer-events-none absolute inset-0">
            <div className="absolute left-1/2 top-1/2 h-[420px] w-[820px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-[#8B5CF6]/[0.12] blur-[100px]" />
          </div>
          <div data-reveal className="landing-reveal relative mx-auto max-w-[1000px] px-5 sm:px-6">
            <div className="rounded-[26px] bg-gradient-to-br from-[#8B5CF6]/35 via-white/[0.08] to-[#D8B25A]/20 p-px">
              <div className="relative overflow-hidden rounded-[25px] bg-[#101116] px-6 py-10 text-center sm:px-12 sm:py-14">
                <div className="landing-grid pointer-events-none absolute inset-0 opacity-30" />
                <img
                  src="/landing/mascot-hero.png"
                  alt=""
                  width={720}
                  height={720}
                  loading="lazy"
                  className="pointer-events-none absolute -right-10 bottom-[-36px] w-[190px] opacity-25 sm:opacity-35"
                />
                <div className="relative">
                  <div className="mb-3 text-[11px] uppercase tracking-[0.2em] text-[#A78BFA]">Start here</div>
                  <h2 className="mx-auto max-w-[640px] text-[30px] font-semibold leading-[1.2] tracking-[-0.025em] text-[#F7F5F2] sm:text-[40px]">
                    把工具递给你，把判断还给你。
                  </h2>
                  <p className="mx-auto mt-4 max-w-[520px] text-[14px] leading-7 text-[#A7A3AE]">
                    不用先相信结论。打开一张真实的工作台，自己把每一步走一遍。
                  </p>
                  <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
                    <PrimaryCta to="/register">开始使用</PrimaryCta>
                    <GhostCta to="/login">登录</GhostCta>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-white/[0.07] bg-[#090A0D] py-10">
        <div className="mx-auto max-w-[1200px] px-5 sm:px-6">
          <div className="flex flex-col gap-8 sm:flex-row sm:items-start sm:justify-between">
            <div className="max-w-[360px]">
              <div className="flex items-center gap-2.5">
                <Logo size={26} />
                <span className="text-[14px] font-semibold text-[#F7F5F2]">蜡烛仔 <span className="text-[#A78BFA]">AI</span></span>
              </div>
              <p className="mt-3 text-[12px] leading-6 text-[#7E7888]">
                A 股量化研究工作台。红绿都看得懂，涨跌都算得清。
              </p>
            </div>
            <div className="flex flex-wrap gap-x-10 gap-y-6 text-[12px]">
              <div>
                <div className="mb-3 font-medium text-[#C9C5D0]">产品</div>
                <div className="flex flex-col gap-2 text-[#7E7888]">
                  <a href="#features" className="hover:text-[#C9C5D0]">能做什么</a>
                  <a href="#workflow" className="hover:text-[#C9C5D0]">研究闭环</a>
                  <a href="#assistant" className="hover:text-[#C9C5D0]">AI 助手</a>
                </div>
              </div>
              <div>
                <div className="mb-3 font-medium text-[#C9C5D0]">入口</div>
                <div className="flex flex-col gap-2 text-[#7E7888]">
                  <Link to="/login" className="hover:text-[#C9C5D0]">登录</Link>
                  <Link to="/register" className="hover:text-[#C9C5D0]">开始使用</Link>
                  <a href="#faq" className="hover:text-[#C9C5D0]">常见问题</a>
                </div>
              </div>
            </div>
          </div>
          <DataSourceThanks variant="landing" className="mt-8 border-t border-white/[0.06] pt-5" />
          <div className="mt-3 flex flex-col gap-2 text-[11px] text-[#5F5A68] sm:flex-row sm:items-center sm:justify-between">
            <span>仅供学习研究，不构成投资建议。历史回测不代表未来表现。</span>
            <span className="inline-flex items-center gap-1.5">
              <LineChart className="h-3.5 w-3.5" />
              © 2026 蜡烛仔 AI
            </span>
          </div>
        </div>
      </footer>
    </div>
  )
}
