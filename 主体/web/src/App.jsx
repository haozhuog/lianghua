import { Suspense, lazy, useEffect, useState } from 'react'
import { NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import {
  Activity,
  Archive,
  Briefcase,
  Calendar,
  ChevronDown,
  Database,
  Menu,
  Moon,
  ScrollText,
  Settings,
  Sun,
  Target,
  TrendingUp,
} from 'lucide-react'
import { toast } from 'sonner'
import { api, err } from '@/api'
import { Toaster } from '@/components/ui/sonner'
import { ConfirmProvider } from '@/components/confirm'
import { TaskChip } from '@/components/task-chip'
import { ErrorBoundary } from '@/components/error-boundary'
import { LogDrawer } from '@/components/log-drawer'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { useApp, useRunning } from '@/store'
import { cn } from '@/lib/utils'

const DataPage = lazy(() => import('@/pages/data'))
const StrategyPage = lazy(() => import('@/pages/strategy'))
const HoldingsPage = lazy(() => import('@/pages/holdings'))
const ForwardPage = lazy(() => import('@/pages/forward'))
const WatchPage = lazy(() => import('@/pages/watch'))
const BackupPage = lazy(() => import('@/pages/backup'))
const SchedulerPage = lazy(() => import('@/pages/scheduler'))
const SettingsPage = lazy(() => import('@/pages/settings'))

const PRIMARY_NAV = [
  { to: '/strategy', label: '策略', sub: '均线反转选股 · 两池评估与买卖计划', icon: Target },
  { to: '/watch', label: '盯盘', sub: '5 分钟分时轮询 · 止损目标实时监控', icon: Activity },
  { to: '/holdings', label: '持仓', sub: '持仓台账 · 离场与保本规则检查', icon: Briefcase },
  { to: '/forward', label: '前向', sub: '信号跟踪 · N 日收益与胜率回填统计', icon: TrendingUp },
  { to: '/data', label: '数据', sub: '本地 ETF 行情库 · 复权与 K 线巡检', icon: Database },
]

const OPS_NAV = [
  { to: '/backup', label: '备份', sub: '快照归档 · 版本回档与 Git 记录', icon: Archive },
  { to: '/scheduler', label: '计划任务', sub: '每日定时调度 · 全流程自动跑批', icon: Calendar },
  { to: '/settings', label: '设置', sub: '资金参数 · 推送配置与运行自检', icon: Settings },
]

const META = Object.fromEntries([...PRIMARY_NAV, ...OPS_NAV].map((n) => [n.to, n]))

function Topbar() {
  const location = useLocation()
  const navigate = useNavigate()
  const running = useRunning()
  const job = useApp((s) => s.current?.job)
  const watching = running && job === 'watch_loop'
  const logs = useApp((s) => s.logs)
  const setLogOpen = useApp((s) => s.setLogOpen)
  const theme = useApp((s) => s.theme)
  const applyThemeDom = useApp((s) => s.applyThemeDom)
  const setPersistedTheme = useApp((s) => s.setPersistedTheme)
  const current = useApp((s) => s.current)
  const version = useApp((s) => s.version)

  const meta = META[location.pathname]
  const title = meta?.label || '量化面板'
  const activeOps = OPS_NAV.find((n) => n.to === location.pathname)

  useEffect(() => {
    document.title = `${title} · 量化面板`
  }, [title])

  const toggleTheme = async () => {
    const prev = theme
    const next = prev === 'light' ? 'dark' : 'light'
    applyThemeDom(next)
    try {
      await api.put('/api/settings', { theme: next })
      setPersistedTheme(next)
    } catch (e) {
      applyThemeDom(prev)
      toast.error(err(e))
    }
  }

  return (
    <header className="shrink-0 border-b bg-card/95 backdrop-blur-xs">
      <div className="mx-auto flex h-13 w-full max-w-[1340px] items-center gap-2 px-3 sm:gap-3 sm:px-6">
        <NavLink to="/strategy" className="flex shrink-0 items-center gap-2.5 pr-2 transition-opacity hover:opacity-85">
          <div className="grid size-7 place-items-center rounded-md bg-primary text-primary-foreground">
            <TrendingUp className="size-4" />
          </div>
          <div className="leading-tight">
            <div className="font-editorial text-[14.5px] font-bold tracking-tight text-foreground">量化面板</div>
            <div className="hidden text-[10px] text-muted-foreground sm:block">A 股 ETF 策略研报</div>
          </div>
        </NavLink>

        <nav aria-label="主导航" className="ml-2 hidden h-full items-stretch gap-1 md:flex">
          {PRIMARY_NAV.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                cn(
                  'relative inline-flex items-center gap-1.5 border-b-2 px-3 text-[12.5px] transition-colors duration-150',
                  isActive
                    ? 'border-primary font-semibold text-foreground'
                    : 'border-transparent text-muted-foreground hover:text-foreground',
                )
              }
            >
              {({ isActive }) => (
                <>
                  <Icon className={cn('size-3.5', isActive ? 'text-primary' : 'opacity-70')} />
                  <span>{label}</span>
                  {to === '/watch' && watching && (
                    <span className="size-1.5 rounded-full bg-up animate-pulse" aria-label="盯盘监控中" />
                  )}
                </>
              )}
            </NavLink>
          ))}

          <DropdownMenu>
            <DropdownMenuTrigger
              className={cn(
                'inline-flex items-center gap-1 border-b-2 px-3 text-[12.5px] outline-none transition-colors duration-150 focus-visible:ring-2 focus-visible:ring-ring',
                activeOps
                  ? 'border-primary font-semibold text-foreground'
                  : 'border-transparent text-muted-foreground hover:text-foreground',
              )}
            >
              <span>{activeOps ? `运维 / ${activeOps.label}` : '系统运维'}</span>
              <ChevronDown className="size-3.5 opacity-70" />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" sideOffset={6} className="w-48">
              <DropdownMenuLabel className="flex items-center justify-between text-[11px]">
                <span>数据与运维</span>
                <span className="mono font-normal">v{version || 'dev'}</span>
              </DropdownMenuLabel>
              <DropdownMenuSeparator />
              {OPS_NAV.map(({ to, label, icon: Icon }) => {
                const active = location.pathname === to
                return (
                  <DropdownMenuItem
                    key={to}
                    onClick={() => navigate(to)}
                    className={cn('gap-2 text-[12.5px]', active && 'bg-accent-tint font-medium text-primary')}
                  >
                    <Icon className="size-3.5" />
                    <span>{label}</span>
                  </DropdownMenuItem>
                )
              })}
            </DropdownMenuContent>
          </DropdownMenu>
        </nav>

        <span className="flex-1" />

        <div className="hidden sm:block">
          <TaskChip />
        </div>

        <button
          type="button"
          onClick={toggleTheme}
          aria-label={theme === 'light' ? '切换到夜读暗色' : '切换到浅色研报'}
          title={theme === 'light' ? '切换到夜读暗色' : '切换到浅色研报'}
          className="inline-flex size-8 items-center justify-center rounded-md border bg-background text-muted-foreground transition-[transform,color] duration-150 hover:text-foreground active:scale-[0.97]"
        >
          {theme === 'light' ? <Moon className="size-3.5" /> : <Sun className="size-3.5" />}
        </button>

        <button
          type="button"
          onClick={() => setLogOpen(true)}
          aria-label="运行日志"
          title="运行日志"
          className="relative inline-flex h-8 items-center gap-1.5 rounded-md border bg-background px-2.5 text-[12px] text-muted-foreground transition-[transform,color] duration-150 hover:text-foreground active:scale-[0.97]"
        >
          <ScrollText className="size-3.5" />
          <span className="hidden sm:inline">日志</span>
          {logs.length > 0 && (
            <span className="tnum absolute -right-1.5 -top-1.5 grid min-w-4 place-items-center rounded-full bg-primary px-1 text-[9px] font-semibold leading-4 text-primary-foreground">
              {logs.length > 999 ? '999+' : logs.length}
            </span>
          )}
        </button>
      </div>

      {current && (
        <div className="border-t px-3 py-1.5 sm:hidden">
          <TaskChip />
        </div>
      )}
    </header>
  )
}

function MobileNav({ onOpenMore }) {
  const location = useLocation()
  const running = useRunning()
  const job = useApp((s) => s.current?.job)
  const watching = running && job === 'watch_loop'
  const inMore = OPS_NAV.some((i) => i.to === location.pathname)

  return (
    <nav
      aria-label="移动端主导航"
      className="fixed inset-x-0 bottom-0 z-40 flex items-stretch border-t bg-card/95 backdrop-blur md:hidden"
      style={{ paddingBottom: 'env(safe-area-inset-bottom)' }}
    >
      {PRIMARY_NAV.map(({ to, label, icon: Icon }) => (
        <NavLink
          key={to}
          to={to}
          className={({ isActive }) =>
            cn(
              'relative flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-[10px] transition-colors',
              isActive ? 'font-medium text-primary' : 'text-muted-foreground hover:text-foreground',
            )
          }
        >
          {({ isActive }) => (
            <>
              <span className="relative">
                <Icon className="size-4" />
                {to === '/watch' && watching && (
                  <span className="absolute -right-1 -top-0.5 size-2 rounded-full bg-up ring-2 ring-card animate-pulse" />
                )}
              </span>
              <span>{label}</span>
              {isActive && <span className="absolute top-0 h-[2px] w-7 rounded-full bg-primary" />}
            </>
          )}
        </NavLink>
      ))}
      <button
        type="button"
        onClick={onOpenMore}
        aria-label="更多功能"
        className={cn(
          'relative flex flex-1 flex-col items-center justify-center gap-0.5 py-2 text-[10px] transition-colors',
          inMore ? 'font-medium text-primary' : 'text-muted-foreground hover:text-foreground',
        )}
      >
        <Menu className="size-4" />
        <span>更多</span>
        {inMore && <span className="absolute top-0 h-[2px] w-7 rounded-full bg-primary" />}
      </button>
    </nav>
  )
}

function Shell() {
  const location = useLocation()
  const init = useApp((s) => s.init)
  const version = useApp((s) => s.version)
  const [moreOpen, setMoreOpen] = useState(false)

  useEffect(() => {
    init()
  }, [init])

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-background">
      <Topbar />
      <main className="scroll-thin flex-1 overflow-auto">
        <div className="mx-auto w-full max-w-[1340px] px-3 py-4 pb-20 sm:px-6 sm:py-5 md:pb-8">
          <ErrorBoundary resetKey={location.pathname}>
            <Suspense fallback={<div className="py-16 text-center text-[13px] text-muted-foreground">加载页面…</div>}>
              <Routes>
                <Route path="/" element={<Navigate to="/strategy" replace />} />
                <Route path="/data" element={<DataPage />} />
                <Route path="/strategy" element={<StrategyPage />} />
                <Route path="/holdings" element={<HoldingsPage />} />
                <Route path="/forward" element={<ForwardPage />} />
                <Route path="/watch" element={<WatchPage />} />
                <Route path="/backup" element={<BackupPage />} />
                <Route path="/scheduler" element={<SchedulerPage />} />
                <Route path="/settings" element={<SettingsPage />} />
                <Route path="*" element={<Navigate to="/strategy" replace />} />
              </Routes>
            </Suspense>
          </ErrorBoundary>
        </div>
      </main>
      <MobileNav onOpenMore={() => setMoreOpen(true)} />
      <Sheet open={moreOpen} onOpenChange={setMoreOpen}>
        <SheetContent side="bottom" className="gap-3 px-4 pb-6 pt-4">
          <SheetHeader className="p-0">
            <SheetTitle className="text-[14px]">系统与运维</SheetTitle>
            <SheetDescription className="text-[11px]">量化面板 v{version || 'dev'} · 本地运行</SheetDescription>
          </SheetHeader>
          <div className="grid grid-cols-3 gap-2">
            {OPS_NAV.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                onClick={() => setMoreOpen(false)}
                className={({ isActive }) =>
                  cn(
                    'flex flex-col items-center gap-1.5 rounded-xl border p-3 text-[12px] transition-colors',
                    isActive ? 'border-primary/40 bg-accent-tint font-medium text-primary' : 'bg-card text-foreground hover:bg-muted',
                  )
                }
              >
                <Icon className="size-5" />
                <span>{label}</span>
              </NavLink>
            ))}
          </div>
        </SheetContent>
      </Sheet>
      <LogDrawer />
    </div>
  )
}

export default function App() {
  return (
    <ConfirmProvider>
      <Shell />
      <Toaster />
    </ConfirmProvider>
  )
}
