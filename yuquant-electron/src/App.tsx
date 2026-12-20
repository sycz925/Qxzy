import React, { useState, useEffect } from 'react'
import { Routes, Route, Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import {
  SettingOutlined, WarningOutlined,
  ArrowLeftOutlined, ArrowRightOutlined,
} from '@ant-design/icons'
import { Button, Tag, Tooltip, message, Spin, Empty, Table, Alert as AntdAlert } from 'antd'
import { useElectronAPI, useIpcListener } from './hooks/useElectronAPI'
import brand from '../shared/app-brand.json'
import { useDashboardData, useDesktopStatus, type Alert } from './hooks/useDesktopData'
import SettingsPage from './SettingsPage'
import ETFPage from './ETFPage'
import ETFAlertPage from './ETFAlertPage'
import BroadBaseMonitor from './BroadBaseMonitor'
import SearchPage from './SearchPage'
import StockPage from './StockPage'
import StrongStockPage from './StrongStockPage'
import SectorPage from './SectorPage'
import StrongSectorPage from './StrongSectorPage'
import SectorDetail from './SectorDetail'
import CalendarReview from './CalendarReview'
import ReviewDetail from './ReviewDetail'
import MarketMonitor from './MarketMonitor'
import MarketAnalysis from './MarketAnalysis'
import StockAlertPage from './StockAlertPage'
import WatchlistPage from './WatchlistPage'
import WatchlistAlertPage from './WatchlistAlertPage'
import RestrictedRelease from './RestrictedRelease'
import DataRecoveryPage from './pages/DataRecoveryPage'
import StrategyPage from './StrategyPage'
import IndustryMap from './IndustryMap'
import PositionPage from './PositionPage'
import calendarApi, { oneClickUpdateApi } from './api/calendarApi'
import { dataRecoveryApi } from './api/dataRecoveryApi'
import { TaskCenterProvider, useTaskCenter } from './contexts/TaskCenter'
import StatusSlogan from './components/StatusSlogan'
import TaskIndicator from './components/TaskIndicator'
import QuoteTicker from './components/QuoteTicker'
import ErrorBoundary from './components/ErrorBoundary'
import AppSidebar from './components/AppSidebar'
import { IS_MAC, useAppHistory } from './hooks/useAppHistory'

// ============ 顶部工具条（Electron 标题栏：可拖拽、macOS 红绿灯避让、后退/前进） ============
// 标题栏图标按钮统一样式（28px 点击区；hover / disabled / focus-visible 都有清晰反馈）
const HEADER_ICON_BTN =
  'flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-white/75 transition-colors ' +
  'hover:bg-white/15 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 ' +
  'disabled:cursor-not-allowed disabled:text-white/30 disabled:hover:bg-transparent disabled:hover:text-white/30'

const HEADER_FOCUS = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80'

const TopNav: React.FC<{
  healthy: boolean
  dataGap?: { locked?: boolean; missing_count?: number } | null
}> = ({ healthy, dataGap }) => {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const { canGoBack, canGoForward, goBack, goForward } = useAppHistory()
  const backTip = IS_MAC ? '返回上一页（⌘[）' : '返回上一页（Alt+←）'
  const forwardTip = IS_MAC ? '前进（⌘]）' : '前进（Alt+→）'

  return (
    <header className="app-titlebar relative z-50 shrink-0 bg-gradient-to-r from-blue-600 to-blue-800 text-white shadow-lg">
      {/* macOS 窗口是 hiddenInset：左上角红绿灯悬在内容上，必须留出安全区，不然窄窗口时会压住 Logo */}
      <div className={`w-full ${IS_MAC ? 'pl-[84px] pr-3 md:pr-4' : 'px-3 md:px-4'}`}>
        <div className="flex h-12 items-center justify-between gap-2 sm:h-14 md:h-16">
          {/* 左侧：后退/前进 + 品牌（一级导航在左侧 AppSidebar） */}
          <div className="flex min-w-0 items-center gap-1 md:gap-1.5">
            <div className="flex shrink-0 items-center gap-0.5" role="group" aria-label="页面历史导航">
              <Tooltip title={backTip}>
                <button type="button" aria-label="返回上一页" disabled={!canGoBack} onClick={goBack} className={HEADER_ICON_BTN}>
                  <ArrowLeftOutlined />
                </button>
              </Tooltip>
              <Tooltip title={forwardTip}>
                <button type="button" aria-label="前进" disabled={!canGoForward} onClick={goForward} className={HEADER_ICON_BTN}>
                  <ArrowRightOutlined />
                </button>
              </Tooltip>
            </div>
            <Link
              to={dataGap?.locked ? '/data-recovery' : '/'}
              aria-label={`${brand.name}首页`}
              title={brand.name}
              className={`flex shrink-0 items-center rounded-md px-1 py-1 transition-opacity hover:opacity-90 ${HEADER_FOCUS}`}
            >
              <span
                aria-hidden="true"
                className="flex h-8 select-none items-center justify-center rounded-[10px] bg-white/10 px-2.5 text-white shadow-[inset_0_1px_0_rgba(255,255,255,0.28)] ring-1 ring-inset ring-white/35"
                style={{ fontFamily: '"Songti SC", "STSong", "SimSun", "Noto Serif CJK SC", serif' }}
              >
                <span className="text-[15px] font-bold leading-none tracking-[0.06em]">{brand.shortName}</span>
              </span>
            </Link>
          </div>

          {/* 右侧：数据缺口 + slogan + 设置 + 任务指示 + 在线状态（搜索、一键更新已移入左侧栏） */}
          <div className="flex shrink-0 items-center gap-1 md:gap-1.5">
            {/* 数据缺口：缺失天数入口（照搬上游 App.jsx：locked 或 missing_count>0 时显示） */}
            {(dataGap?.missing_count ?? 0) > 0 && (
              <Link
                to="/data-recovery"
                className={`flex items-center gap-1 rounded-md bg-amber-400/20 px-2 py-1 text-xs text-amber-100 transition-colors hover:bg-amber-400/30 ${HEADER_FOCUS}`}
              >
                <WarningOutlined />
                <span>缺失 {dataGap?.missing_count} 天</span>
              </Link>
            )}
            {/* 主导航移到左侧栏后顶栏有了富余：slogan 在 1024px 以上常显 */}
            <span className="hidden lg:inline-flex">
              <StatusSlogan />
            </span>
            {/* 设置：统一放在顶栏（slogan → 设置 → 任务指示）；从数据恢复页进入时沿用之前的全屏无侧栏设置页 */}
            <Tooltip title="管理指数、个股和板块">
              <Button
                type="text"
                aria-label="设置"
                icon={<SettingOutlined />}
                onClick={() => {
                  if (pathname === '/settings') return
                  navigate('/settings', { state: pathname === '/data-recovery' ? { fromRecovery: true } : undefined })
                }}
                className="text-white/80 hover:!text-white hover:!bg-white/10"
                size="small"
              >
                <span className="hidden md:inline">设置</span>
              </Button>
            </Tooltip>
            {/* 全局任务指示器（切页面不中断） */}
            <TaskIndicator />
            <div
              role="status"
              aria-label={healthy ? '后端在线' : '后端离线'}
              className={`flex items-center gap-1 rounded-full px-2 py-1 text-xs md:px-2.5 ${
                healthy ? 'bg-green-500/20' : 'bg-red-500/20'
              }`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${healthy ? 'bg-green-400' : 'bg-red-400'}`} aria-hidden="true" />
              <span className="hidden md:inline">{healthy ? '在线' : '离线'}</span>
            </div>
          </div>
        </div>
      </div>
    </header>
  )
}

// ============ 概览页（原项目首页是复盘日历，这里保持简洁概览） ============
const Dashboard: React.FC = () => {
  const { stats, recentAlerts, loading } = useDashboardData()

  if (loading) return <Spin size="large" style={{ display: 'flex', justifyContent: 'center', marginTop: 100 }} />

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-bold">系统概览</h2>
        <Tag color="red" className="text-xs">{brand.name}</Tag>
      </div>
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-4 mb-4">
        {[
          { title: '股票数量', value: stats.stocks, color: 'text-blue-600' },
          { title: '板块数量', value: stats.sectors, color: 'text-green-600' },
          { title: 'ETF数量', value: stats.etfs, color: 'text-orange-500' },
          { title: '最新交易日', value: stats.latestDate, color: 'text-red-500' },
          { title: '未读预警', value: stats.alerts, color: 'text-purple-600' },
          { title: '自选股', value: stats.watchlist, color: 'text-cyan-600' },
        ].map(item => (
          <div key={item.title} className="bg-white rounded-lg shadow-sm p-4">
            <div className="text-xs text-gray-500 mb-1">{item.title}</div>
            <div className={`text-2xl font-bold font-mono ${item.color}`}>{item.value}</div>
          </div>
        ))}
      </div>
      <div className="bg-white rounded-lg shadow-sm p-4">
        <h3 className="font-bold mb-3">最近预警</h3>
        {recentAlerts.length === 0 ? (
          <Empty description="暂无预警记录" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <Table
            dataSource={recentAlerts}
            size="small"
            pagination={false}
            rowKey="id"
            columns={[
              { title: '类型', dataIndex: 'alert_type', width: 80, render: (v: string) => <Tag color="blue">{v}</Tag> },
              { title: '代码/名称', dataIndex: 'code', render: (_: string, r: Alert) => `${r.code} ${r.name || ''}` },
              { title: '消息', dataIndex: 'message', ellipsis: true },
              { title: '日期', dataIndex: 'trade_date', width: 100 },
            ]}
          />
        )}
      </div>
    </div>
  )
}

// ============ 主布局（原项目：顶部固定导航 + 灰底内容区） ============
const MainLayout: React.FC = () => {
  const [syncRunning, setSyncRunning] = useState(false)
  const [latestTradeDate, setLatestTradeDate] = useState<string | undefined>(undefined)
  const [dataGap, setDataGap] = useState<any>(null)
  const api = useElectronAPI()
  const { healthy } = useDesktopStatus()
  const routeLocation = useLocation()
  const routeNavigate = useNavigate()

  // 系统菜单「设置…」(⌘,) → 路由跳转到设置页；若当前在数据恢复页，则保持全屏（不显示侧栏）进入设置
  useIpcListener('menu:navigate', (path: string) => {
    if (path === '/settings') {
      routeNavigate(path, { state: { fromRecovery: routeLocation.pathname === '/data-recovery' } })
    } else {
      routeNavigate(path)
    }
  })

  // 数据缺口检测（照搬上游 App.jsx checkDataGap + 60s 轮询）
  const checkDataGap = React.useCallback(() => {
    dataRecoveryApi.getStatus().then(setDataGap).catch(() => { /* 静默：检测失败不阻塞 */ })
  }, [])
  useEffect(() => {
    checkDataGap()
    const timer = setInterval(checkDataGap, 60_000)
    return () => clearInterval(timer)
  }, [checkDataGap])

  // 数据缺口锁定逻辑（完全照搬上游 App.jsx :77-81）
  const dataLocked = !!dataGap?.locked
  // 从数据恢复页点顶栏「设置」进入时保持全屏：不显示左侧栏（顶栏统一为 TopNav）
  const recoverySettings =
    routeLocation.pathname === '/settings' && !!(routeLocation.state as { fromRecovery?: boolean } | null)?.fromRecovery

  // 最新交易日（照搬上游 App.jsx：health 返回 latest_trade_date；桌面走 calendar:latestTradeDate）
  useEffect(() => {
    let alive = true
    calendarApi.getLatestTradeDate().then(res => {
      if (alive && res?.latest_trade_date) setLatestTradeDate(res.latest_trade_date)
    }).catch(() => { /* 静默：日历页会显示加载中 */ })
    return () => { alive = false }
  }, [])

  // 一键更新任务注册到全局任务中心 → 顶栏 TaskIndicator（Popover）展示进度，切页/刷新后由 task:getRunning 接管
  const { activeTasks, startTask } = useTaskCenter()
  const oneClickRunning = activeTasks.some((t: any) => t.kind === 'one-click-update')
  const syncBusy = syncRunning || oneClickRunning

  const handleSync = async () => {
    if (syncBusy) return
    setSyncRunning(true)
    try {
      if (!api) throw new Error('Electron API 未就绪')
      const res = await oneClickUpdateApi.start()
      if (!res?.success) {
        message.warning(res?.message || '无法启动更新')
        return
      }
      startTask(res.task_id, { title: '一键更新', kind: 'one-click-update', message: '正在准备...' })
      message.success('已启动，任务进行中')
    } catch (e: any) {
      message.error(`一键更新失败: ${e.message}`)
    } finally { setSyncRunning(false) }
  }

  // 左侧导航：复盘详情页不保留侧栏（内容更宽）；数据恢复中心为缺数据时才进入的全屏页；从恢复页进入设置页时也不显示侧栏
  const onReviewDetail = routeLocation.pathname.startsWith('/review/')
  const onRecoveryPage = routeLocation.pathname === '/data-recovery'
  const showSidebar = !onReviewDetail && !recoverySettings && !onRecoveryPage

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-gray-50">
      {/* 所有页面共用同一顶栏（含数据恢复页与设置页）：顶栏在滚动容器之外，始终固定 */}
      <TopNav healthy={healthy} dataGap={dataGap} />
      <div className="flex min-h-0 flex-1">
        {showSidebar && <AppSidebar onSyncClick={handleSync} syncRunning={syncBusy} />}
        <div className="flex min-w-0 flex-1 flex-col">
        {/* 唯一纵向滚动容器：滚动条只出现在顶栏与底部语录条之间的中间内容区 */}
        <main id="app-main-scroll" className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <div className="max-w-7xl mx-auto px-2 sm:px-3 md:px-4 pb-12 md:pb-14 pt-4">
        {/* 数据缺口锁定：设置页提示 + 其它页强制跳转恢复页（照搬上游 App.jsx :253-262） */}
        {dataLocked && routeLocation.pathname === '/settings' && (
          <AntdAlert
            type="warning"
            showIcon
            message={`检测到缺失 ${dataGap?.missing_count ?? 0} 个交易日的数据，系统其它功能已暂时锁定`}
            action={<Button type="primary" size="small" onClick={() => routeNavigate('/data-recovery')}>前往数据恢复</Button>}
            className="mb-4"
          />
        )}
        <ErrorBoundary key={routeLocation.pathname}>
        {/* 数据缺口锁定时，除设置页与恢复页外一律重定向到恢复页（照搬上游 App.jsx :261-262） */}
        {dataLocked && routeLocation.pathname !== '/settings' && routeLocation.pathname !== '/data-recovery' ? (
          <Navigate to="/data-recovery" replace />
        ) : (
        <Routes>
          {/* 首页：上游 / 为复盘日历（CalendarReview），桌面原系统概览 Dashboard 保留在 /dashboard */}
          <Route path="/" element={<CalendarReview latestTradeDate={latestTradeDate} />} />
          <Route path="/review/:date" element={<ReviewDetail latestTradeDate={latestTradeDate} />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/etf" element={<ETFPage />} />
          <Route path="/etf/alerts" element={<ETFAlertPage />} />
          <Route path="/etf/broad-base" element={<BroadBaseMonitor />} />
          <Route path="/stocks" element={<StockPage />} />
          <Route path="/stocks/strong" element={<StrongStockPage />} />
          <Route path="/sectors" element={<SectorPage />} />
          <Route path="/sectors/strong" element={<StrongSectorPage />} />
          <Route path="/sector/:code" element={<SectorDetail />} />
          <Route path="/stocks/alerts" element={<StockAlertPage />} />
          <Route path="/watchlist" element={<WatchlistPage />} />
          <Route path="/watchlist/alerts" element={<WatchlistAlertPage />} />
          <Route path="/positions" element={<PositionPage />} />
          <Route path="/strategies" element={<StrategyPage />} />
          <Route path="/restricted-release" element={<RestrictedRelease />} />
          <Route path="/industry-map" element={<IndustryMap />} />
          <Route path="/data-recovery" element={<DataRecoveryPage status={dataGap} onRefresh={checkDataGap} />} />
          {/* 上游 /market-monitor、/market-analysis：页面依赖大盘研判数据链路，桌面暂不可用（显式占位） */}
          <Route path="/market-monitor" element={<MarketMonitor />} />
          <Route path="/market-analysis" element={<MarketAnalysis />} />
          <Route path="/search" element={<SearchPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Routes>
        )}
        </ErrorBoundary>
        </div>
      </main>

      {/* 页脚语录跑马灯（无语录时自动隐藏）：固定在底部，不随内容滚动 */}
      <QuoteTicker />
        </div>
      </div>
    </div>
  )
}

const App: React.FC = () => (
  <TaskCenterProvider>
    <Routes>
      <Route path="/*" element={<MainLayout />} />
    </Routes>
  </TaskCenterProvider>
)

export default App
