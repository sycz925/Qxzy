import React, { useState, useEffect } from 'react'
import { Routes, Route, Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import {
  StockOutlined, AppstoreOutlined, FundOutlined, StarOutlined, WalletOutlined,
  TrophyOutlined, CalendarOutlined, ApartmentOutlined, SearchOutlined,
  SettingOutlined, SyncOutlined, WarningOutlined,
  ArrowLeftOutlined, ArrowRightOutlined,
} from '@ant-design/icons'
import { Button, Tag, Tooltip, message, Spin, Empty, Table, Alert as AntdAlert } from 'antd'
import { useElectronAPI } from './hooks/useElectronAPI'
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
import { TaskCenterProvider } from './contexts/TaskCenter'
import StatusSlogan from './components/StatusSlogan'
import TaskIndicator from './components/TaskIndicator'
import QuoteTicker from './components/QuoteTicker'
import ErrorBoundary from './components/ErrorBoundary'
import { IS_MAC, useAppHistory } from './hooks/useAppHistory'

// 顶部导航项（与原项目 App.jsx 一致）
const NAV_LINKS = [
  { to: '/stocks', label: '股票', icon: <StockOutlined /> },
  { to: '/sectors', label: '板块', icon: <AppstoreOutlined /> },
  { to: '/etf', label: 'ETF', icon: <FundOutlined /> },
  { to: '/watchlist', label: '关注', icon: <StarOutlined /> },
  { to: '/positions', label: '持仓', icon: <WalletOutlined /> },
  { to: '/strategies', label: '策略', icon: <TrophyOutlined /> },
  { to: '/restricted-release', label: '解禁', icon: <CalendarOutlined /> },
  { to: '/industry-map', label: '产业地图', icon: <ApartmentOutlined /> },
]

// ============ 顶部导航栏（Electron 标题栏：可拖拽、macOS 红绿灯避让、后退/前进） ============
// 标题栏图标按钮统一样式（28px 点击区；hover / disabled / focus-visible 都有清晰反馈）
const HEADER_ICON_BTN =
  'flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-white/75 transition-colors ' +
  'hover:bg-white/15 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80 ' +
  'disabled:cursor-not-allowed disabled:text-white/30 disabled:hover:bg-transparent disabled:hover:text-white/30'

const HEADER_FOCUS = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-white/80'

const TopNav: React.FC<{
  onSyncClick: () => void
  syncRunning: boolean
  healthy: boolean
  dataGap?: { locked?: boolean; missing_count?: number } | null
  chromeHidden?: boolean
}> = ({ onSyncClick, syncRunning, healthy, dataGap, chromeHidden }) => {
  const location = useLocation()
  const navigate = useNavigate()
  const { canGoBack, canGoForward, goBack, goForward } = useAppHistory()
  const backTip = IS_MAC ? '返回上一页（⌘[）' : '返回上一页（Alt+←）'
  const forwardTip = IS_MAC ? '前进（⌘]）' : '前进（Alt+→）'

  return (
    <header className="app-titlebar fixed inset-x-0 top-0 z-50 bg-gradient-to-r from-blue-600 to-blue-800 text-white shadow-lg">
      {/* macOS 窗口是 hiddenInset：左上角红绿灯悬在内容上，必须留出安全区，不然窄窗口时会压住 Logo */}
      <div className={`w-full ${IS_MAC ? 'pl-[84px] pr-3 md:pr-4' : 'px-3 md:px-4'}`}>
        <div className="flex h-12 items-center justify-between gap-2 sm:h-14 md:h-16">
          {/* 左侧：后退/前进 + Logo + 主导航 */}
          <div className="flex min-w-0 items-center gap-1 md:gap-1.5">
            {!chromeHidden && (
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
            )}
            <Link
              to={dataGap?.locked ? '/data-recovery' : '/'}
              aria-label="启行智研首页"
              title="启行智研"
              className={`flex shrink-0 items-center rounded-md px-1 py-1 transition-opacity hover:opacity-90 ${HEADER_FOCUS}`}
            >
              <span
                aria-hidden="true"
                className="flex h-8 w-8 select-none items-center justify-center rounded-[10px] bg-gradient-to-br from-[#c21224] to-[#8a0011] pb-px text-[20px] font-black leading-none text-white shadow-[0_2px_8px_rgba(0,0,0,0.22),inset_0_1px_0_rgba(255,255,255,0.22)] ring-1 ring-inset ring-white/25"
                style={{ fontFamily: '"Songti SC", "STSong", "SimSun", "Noto Serif CJK SC", serif' }}
              >
                研
              </span>
            </Link>
            {!chromeHidden && (
              <>
                <span aria-hidden="true" className="mx-0.5 h-5 w-px shrink-0 bg-white/20 md:mx-1" />
                <nav aria-label="主导航" className="no-scrollbar flex min-w-0 items-center gap-0.5 overflow-x-auto">
                  {NAV_LINKS.map(item => {
                    const active = location.pathname === item.to || location.pathname.startsWith(item.to + '/')
                    return (
                      <Link
                        key={item.to}
                        to={item.to}
                        aria-current={active ? 'page' : undefined}
                        className={`flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 text-[13px] font-medium transition-colors ${HEADER_FOCUS} ${
                          active ? 'bg-white/20 text-white shadow-sm' : 'text-white/75 hover:bg-white/10 hover:text-white'
                        }`}
                      >
                        {item.icon}
                        <span>{item.label}</span>
                      </Link>
                    )
                  })}
                </nav>
              </>
            )}
          </div>

          {/* 右侧：slogan + 搜索 + 设置 + 任务指示 + 一键更新 + 状态 */}
          <div className="flex shrink-0 items-center gap-1 md:gap-1.5">
            {/* 数据缺口：缺失天数入口（照搬上游 App.jsx：locked 或 missing_count>0 时显示） */}
            {!chromeHidden && (dataGap?.missing_count ?? 0) > 0 && (
              <Link
                to="/data-recovery"
                className={`flex items-center gap-1 rounded-md bg-amber-400/20 px-2 py-1 text-xs text-amber-100 transition-colors hover:bg-amber-400/30 ${HEADER_FOCUS}`}
              >
                <WarningOutlined />
                <span>缺失 {dataGap?.missing_count} 天</span>
              </Link>
            )}
            {/* slogan 较宽：窄窗口（<1280）先让位，把空间留给主导航 */}
            {!chromeHidden && (
              <span className="hidden xl:inline-flex">
                <StatusSlogan />
              </span>
            )}
            {!chromeHidden && (
              <Tooltip title="搜索">
                <Button
                  type="text"
                  aria-label="搜索"
                  icon={<SearchOutlined />}
                  onClick={() => navigate('/search')}
                  className="text-white/80 hover:!text-white hover:!bg-white/10"
                  size="small"
                />
              </Tooltip>
            )}
            <Tooltip title="设置">
              <Button
                type="text"
                aria-label="设置"
                icon={<SettingOutlined />}
                onClick={() => navigate('/settings')}
                className="text-white/80 hover:!text-white hover:!bg-white/10"
                size="small"
              >
                <span className="hidden md:inline">设置</span>
              </Button>
            </Tooltip>
            {/* 全局任务指示器（切页面不中断） */}
            {!chromeHidden && <TaskIndicator />}
            {!chromeHidden && (
              <Tooltip title="同步数据 → 计算RPS/PE → 同步基础数据">
                <Button
                  type="primary"
                  icon={<SyncOutlined />}
                  loading={syncRunning}
                  disabled={syncRunning}
                  onClick={onSyncClick}
                  className="!bg-white/20 !border-white/30 hover:!bg-white/30 !px-2 sm:!px-4"
                  size="small"
                >
                  <span className="hidden md:inline">{syncRunning ? '更新中...' : '一键更新'}</span>
                </Button>
              </Tooltip>
            )}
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
        <Tag color="red" className="text-xs">启行智研</Tag>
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
  const onRecoveryPage = routeLocation.pathname === '/data-recovery'
  const chromeHidden = dataLocked || onRecoveryPage

  // 最新交易日（照搬上游 App.jsx：health 返回 latest_trade_date；桌面走 calendar:latestTradeDate）
  useEffect(() => {
    let alive = true
    calendarApi.getLatestTradeDate().then(res => {
      if (alive && res?.latest_trade_date) setLatestTradeDate(res.latest_trade_date)
    }).catch(() => { /* 静默：日历页会显示加载中 */ })
    return () => { alive = false }
  }, [])

  const handleSync = async () => {
    setSyncRunning(true)
    try {
      if (!api) throw new Error('Electron API 未就绪')
      const res = await oneClickUpdateApi.start()
      if (!res?.success) {
        message.warning(res?.message || '无法启动更新')
        return
      }
      message.success('已启动，任务进行中')
    } catch (e: any) {
      message.error(`一键更新失败: ${e.message}`)
    } finally { setSyncRunning(false) }
  }

  return (
    <div className="min-h-screen bg-gray-50">
      <TopNav onSyncClick={handleSync} syncRunning={syncRunning} healthy={healthy} dataGap={dataGap} chromeHidden={chromeHidden} />
      <main className="max-w-7xl mx-auto px-2 sm:px-3 md:px-4 pt-14 sm:pt-16 md:pt-20 pb-12 md:pb-14">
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
      </main>

      {/* 页脚语录跑马灯（无语录时自动隐藏） */}
      <QuoteTicker />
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
