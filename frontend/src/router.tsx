import { lazy, Suspense } from 'react'
import { useQuery } from '@tanstack/react-query'
import { createBrowserRouter, Navigate, isRouteErrorResponse, useLocation, useRouteError, useSearchParams } from 'react-router-dom'
import { Layout } from './components/Layout'
import { useSettings } from './lib/useSharedQueries'
import { api } from './lib/api'
import { Logo } from './components/Logo'
import { Landing } from './pages/Landing'
import { ExtensionBoundary } from './extensions/ExtensionBoundary'
import {
  finalizeFrontendExtensions,
  getFrontendExtensionLoadErrors,
  getFrontendExtensionRoutes,
} from './extensions/registry'

// 代码分割: 页面全部 lazy 加载, 避免首屏打包所有页面 (ECharts / lightweight-charts /
// framer-motion 等重库) → 大幅减小首屏 bundle。命名导出用 .then 映射为 default。
// Layout / Onboarding / Auth 为应用外壳与入口, 保持同步加载。
const Watchlist = lazy(() => import('./pages/Watchlist').then(m => ({ default: m.Watchlist })))
const Screener = lazy(() => import('./pages/Screener').then(m => ({ default: m.Screener })))
const Backtest = lazy(() => import('./pages/Backtest').then(m => ({ default: m.Backtest })))
const TReplay = lazy(() => import('./pages/TReplay').then(m => ({ default: m.TReplay })))
const Factors = lazy(() => import('./pages/Factors').then(m => ({ default: m.Factors })))
const Financials = lazy(() => import('./pages/Financials').then(m => ({ default: m.Financials })))
const EquityLink = lazy(() => import('./pages/EquityLink').then(m => ({ default: m.EquityLink })))
const EquityHolder = lazy(() => import('./pages/EquityHolder').then(m => ({ default: m.EquityHolder })))
const Data = lazy(() => import('./pages/Data').then(m => ({ default: m.Data })))
const Monitor = lazy(() => import('./pages/Monitor').then(m => ({ default: m.Monitor })))
const Lots = lazy(() => import('./pages/Lots').then(m => ({ default: m.Lots })))
const Paper = lazy(() => import('./pages/Paper').then(m => ({ default: m.Paper })))
const Dashboard = lazy(() => import('./pages/Dashboard').then(m => ({ default: m.Dashboard })))
const AnalysisDetail = lazy(() => import('./pages/AnalysisDetail').then(m => ({ default: m.AnalysisDetail })))
const ConceptAnalysis = lazy(() => import('./pages/ConceptAnalysis').then(m => ({ default: m.ConceptAnalysis })))
const IndustryAnalysis = lazy(() => import('./pages/IndustryAnalysis').then(m => ({ default: m.IndustryAnalysis })))
const IndustryChainList = lazy(() =>
  import('./pages/IndustryChainList').then(m => ({ default: m.IndustryChainList })),
)
const IndustryChainEmbodied = lazy(() =>
  import('./pages/IndustryChainEmbodied').then(m => ({ default: m.IndustryChainEmbodied })),
)
const StockAnalysis = lazy(() => import('./pages/StockAnalysis').then(m => ({ default: m.StockAnalysis })))
const Signals = lazy(() => import('./pages/Signals').then(m => ({ default: m.Signals })))
const Review = lazy(() => import('./pages/Review').then(m => ({ default: m.Review })))
const LimitUpLadder = lazy(() => import('./pages/LimitUpLadder').then(m => ({ default: m.LimitUpLadder })))
const Indices = lazy(() => import('./pages/Indices').then(m => ({ default: m.Indices })))
const News = lazy(() => import('./pages/News').then(m => ({ default: m.News })))
const Branding = lazy(() => import('./pages/Branding').then(m => ({ default: m.Branding })))
const Settings = lazy(() => import('./pages/Settings').then(m => ({ default: m.Settings })))
const Regime = lazy(() => import('./pages/Regime').then(m => ({ default: m.Regime })))
const Cycle = lazy(() => import('./pages/Cycle').then(m => ({ default: m.Cycle })))
const MarketIndicators = lazy(() => import('./pages/MarketIndicators').then(m => ({ default: m.MarketIndicators })))
const DelistMonitor = lazy(() => import('./pages/DelistMonitor').then(m => ({ default: m.DelistMonitor })))
const AbnormalMoves = lazy(() => import('./pages/AbnormalMoves').then(m => ({ default: m.AbnormalMoves })))
const Dev = lazy(() => import('./pages/Dev').then(m => ({ default: m.Dev })))
const AdminUsers = lazy(() => import('./pages/AdminUsers').then(m => ({ default: m.AdminUsers })))
const ConvertibleBondIpo = lazy(() => import('./pages/ConvertibleBondIpo').then(m => ({ default: m.ConvertibleBondIpo })))
const ConvertibleBondDualLow = lazy(() => import('./pages/ConvertibleBondDualLow').then(m => ({ default: m.ConvertibleBondDualLow })))
const ConvertibleBondEvents = lazy(() => import('./pages/ConvertibleBondEvents').then(m => ({ default: m.ConvertibleBondEvents })))
// Onboarding 只在首次使用时进入, Auth 只在登录页用到 — 均改按需加载
const Onboarding = lazy(() => import('./pages/Onboarding').then(m => ({ default: m.Onboarding })))
const Auth = lazy(() => import('./pages/Auth').then(m => ({ default: m.Auth })))

const CORE_ROUTE_PATHS = new Set([
  '/',
  '/onboarding',
  '/login',
  '/register',
  '/overview',
  '/analysis',
  '/analysis/:menuId',
  '/concept-analysis',
  '/industry-analysis',
  '/industry-chain',
  '/industry-chain/embodied',
  '/stock-analysis',
  '/review',
  '/watchlist',
  '/screener',
  '/backtest',
  '/t-replay',
  '/factors',
  '/mining',
  '/financials',
  '/equity-link',
  '/equity-holder',
  '/data',
  '/monitor',
  '/limit-ladder',
  '/indices',
  '/regime',
  '/cycle',
  '/convertible-bond/ipo',
  '/convertible-bond/events',
  '/abnormal',
  '/delist-monitor',
  '/branding',
  '/settings',
  '/dev',
  '/admin/users',
  '/settings/keys',
  '/settings/ai',
  '/settings/queries',
])

finalizeFrontendExtensions(CORE_ROUTE_PATHS)
const frontendExtensionRoutes = getFrontendExtensionRoutes()
const frontendExtensionErrors = getFrontendExtensionLoadErrors()
if (frontendExtensionErrors.length > 0) {
  console.error('部分前端扩展加载失败', frontendExtensionErrors)
}

// 旧链接兼容: 挖掘已并入因子页 (/factors?tab=mining), 保留 run/candidate 等参数重定向
function MiningRedirect() {
  const [searchParams] = useSearchParams()
  const search = searchParams.toString()
  return <Navigate to={`/factors?tab=mining${search ? `&${search}` : ''}`} replace />
}

// 公开根入口 —— 只决定「/」给游客看宣传页、给登录用户看工作台。
// 深层链接（/financials 等）不在这里截断：未登录时照旧放行给 Layout 查询，
// 由全局 401 拦截跳 /login?redirect=...，登录后回到原路径。
function PublicRoot({ children }: { children: React.ReactNode }) {
  const location = useLocation()
  const status = useQuery({
    queryKey: ['account-status-public'],
    queryFn: () => api.accountStatus(),
    retry: false,
    staleTime: 0,
    refetchOnMount: 'always',
  })

  // 状态接口异常时不做拦截，保持原有工作台/登录链路。
  if (status.isError) return <>{children}</>

  if (!status.data) {
    return (
      <div className="min-h-full bg-base grid place-items-center">
        <Logo size={28} className="text-foreground" />
      </div>
    )
  }

  if (!status.data.authenticated && location.pathname === '/') return <Landing />
  return <>{children}</>
}

// 首次使用守卫 —— 仅对「管理员」生效: 未完成向导则重定向到 /onboarding。
// 向导内容是配置数据源/API Key, 属于管理员初始化环境; 普通用户(免费/专业)
// 首次登录直接进入看板, 不经过向导。
// 只挂在根路由上;/onboarding 本身不被守卫,避免循环重定向。
function OnboardingGuard({ children }: { children: React.ReactNode }) {
  const settings = useSettings()
  const me = useQuery({
    queryKey: ['account-me'],
    queryFn: () => api.accountMe().then(r => r.user),
    retry: false,
    staleTime: 60_000,
  })

  // 仅首次加载(本地无缓存)时显示占位。
  // 后台重取 (isFetching) 时本地已有上一份缓存可用, 直接放行, 避免切页时整屏 logo 闪烁。
  // 防误重定向已由 Onboarding/AI 等处 invalidate 前的 setQueryData 同步缓存兜底。
  if (settings.isLoading && !settings.data) {
    return (
      <div className="min-h-full bg-base grid place-items-center">
        <div className="flex flex-col items-center gap-3 text-muted">
          <Logo size={28} className="text-foreground" />
          <div className="text-xs">加载中…</div>
        </div>
      </div>
    )
  }

  // 非管理员: 一律直接放行进看板, 不展示数据源配置向导
  if (me.data && me.data.role !== 'admin') return <>{children}</>

  // 管理员且未完成首次配置: 进向导
  if (me.data && me.data.role === 'admin' && settings.data && settings.data.onboarding_completed === false) {
    return <Navigate to="/onboarding" replace />
  }

  return <>{children}</>
}

// /onboarding 访问守卫: 只有管理员可进入, 普通用户访问直接回看板
function OnboardingRouteGuard() {
  const me = useQuery({
    queryKey: ['account-me'],
    queryFn: () => api.accountMe().then(r => r.user),
    retry: false,
    staleTime: 60_000,
  })
  if (!me.data) {
    return (
      <div className="min-h-full bg-base grid place-items-center">
        <Logo size={28} className="text-foreground" />
      </div>
    )
  }
  if (me.data.role !== 'admin') return <Navigate to="/" replace />
  return (
    <Suspense fallback={<RouteFallback />}>
      <Onboarding />
    </Suspense>
  )
}

// 按需路由的加载占位 (与 OnboardingGuard 的加载态同风格)
function RouteFallback() {
  return (
    <div className="min-h-full bg-base grid place-items-center">
      <Logo size={28} className="text-foreground" />
    </div>
  )
}

// 全局路由错误页 —— 覆盖 lazy chunk 加载失败(部署换版后旧 chunk 404)、
// 渲染异常等场景; 对普通用户给出可执行的恢复指引, 而不是白屏/默认报错。
function RouteErrorPage() {
  const error = useRouteError()
  const staleBuild = error instanceof Error
    && /dynamically imported module|Failed to fetch/i.test(error.message ?? '')
  return (
    <div className="min-h-full bg-base grid place-items-center px-4">
      <div className="max-w-md w-full rounded-card border border-border bg-card p-8 text-center">
        <Logo size={32} className="mx-auto text-foreground mb-4" />
        <h2 className="text-base font-semibold text-foreground mb-2">
          {staleBuild ? '应用已更新，请刷新页面' : '页面加载失败'}
        </h2>
        <p className="text-xs text-muted leading-relaxed mb-6">
          {staleBuild
            ? '检测到本地缓存了旧版本资源，刷新一次即可正常使用。'
            : isRouteErrorResponse(error)
              ? `请求出错（${error.status}），请稍后重试。`
              : '发生了意外错误，请刷新页面重试。'}
        </p>
        <div className="flex items-center justify-center gap-2">
          <button
            onClick={() => window.location.reload()}
            className="rounded-btn bg-accent px-4 py-2 text-xs font-medium text-white hover:bg-accent/90"
          >
            刷新页面
          </button>
          <button
            onClick={() => { window.location.href = '/' }}
            className="rounded-btn border border-border px-4 py-2 text-xs font-medium text-foreground hover:bg-elevated"
          >
            返回首页
          </button>
        </div>
      </div>
    </div>
  )
}

export const router = createBrowserRouter([
  {
    path: '/onboarding',
    errorElement: <RouteErrorPage />,
    element: <OnboardingRouteGuard />,
  },
  {
    path: '/login',
    errorElement: <RouteErrorPage />,
    element: (
      <Suspense fallback={<RouteFallback />}>
        <Auth />
      </Suspense>
    ),
  },
  {
    path: '/register',
    errorElement: <RouteErrorPage />,
    element: (
      <Suspense fallback={<RouteFallback />}>
        <Auth initialMode="register" />
      </Suspense>
    ),
  },
  {
    path: '/',
    errorElement: <RouteErrorPage />,
    element: (
      <PublicRoot>
        <OnboardingGuard>
          <Layout />
        </OnboardingGuard>
      </PublicRoot>
    ),
    children: [
      { index: true, element: <Dashboard /> },
      { path: 'overview', element: <Navigate to="/" replace /> },
      { path: 'analysis', element: <Navigate to="/settings?tab=ext-pages" replace /> },
      { path: 'analysis/:menuId', element: <AnalysisDetail /> },
      { path: 'concept-analysis', element: <ConceptAnalysis /> },
      { path: 'industry-analysis', element: <IndustryAnalysis /> },
      { path: 'industry-chain', element: <IndustryChainList /> },
      { path: 'industry-chain/:chainId', element: <IndustryChainEmbodied /> },
      { path: 'stock-analysis', element: <StockAnalysis /> },
      { path: 'review', element: <Review /> },
      { path: 'watchlist', element: <Watchlist /> },
      { path: 'screener', element: <Screener /> },
      { path: 'backtest', element: <Backtest /> },
      { path: 't-replay', element: <TReplay /> },
      { path: 'factors', element: <Factors /> },
      { path: 'mining', element: <MiningRedirect /> },
      { path: 'financials', element: <Financials /> },
      { path: 'equity-link', element: <EquityLink /> },
      { path: 'equity-holder', element: <EquityHolder /> },
      { path: 'data', element: <Data /> },
      { path: 'monitor', element: <Monitor /> },
      { path: 'lots', element: <Lots /> },
      { path: 'paper', element: <Paper /> },
      { path: 'signals', element: <Signals /> },
      { path: 'limit-ladder', element: <LimitUpLadder /> },
      { path: 'indices', element: <Indices /> },
    { path: 'regime', element: <Regime /> },
    { path: 'cycle', element: <Cycle /> },
      { path: 'convertible-bond/ipo', element: <ConvertibleBondIpo /> },
      { path: 'convertible-bond/dual-low', element: <ConvertibleBondDualLow /> },
      { path: 'convertible-bond/events', element: <ConvertibleBondEvents /> },
      { path: 'market-indicators', element: <MarketIndicators /> },
      { path: 'news', element: <News /> },
      { path: 'abnormal', element: <AbnormalMoves /> },
      { path: 'delist-monitor', element: <DelistMonitor /> },
      { path: 'branding', element: <Branding /> },
      { path: 'settings', element: <Settings /> },
      // 管理员用户管理（页面内做角色守卫, 后端 /api/admin/* 二次校验）
      { path: 'admin/users', element: <AdminUsers /> },
      // 隐藏路由：开发者工具（不暴露在菜单，仅供调试）
      { path: 'dev', element: <Dev /> },
      // 旧路由兼容重定向
      { path: 'settings/keys', element: <Navigate to="/settings?tab=data-sources" replace /> },
      { path: 'settings/ai', element: <Navigate to="/settings?tab=ai" replace /> },
      { path: 'settings/queries', element: <Navigate to="/settings?tab=queries" replace /> },
      ...frontendExtensionRoutes.map(route => {
        const ExtensionPage = route.component
        return {
          path: route.path.slice(1),
          element: (
            <ExtensionBoundary extensionId={route.extensionId}>
              <ExtensionPage />
            </ExtensionBoundary>
          ),
        }
      }),
    ],
  },
])
