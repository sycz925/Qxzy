import type { ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  HomeOutlined, StockOutlined, AppstoreOutlined, FundOutlined, StarOutlined,
  WalletOutlined, TrophyOutlined, CalendarOutlined, ApartmentOutlined,
  SearchOutlined, SyncOutlined,
} from '@ant-design/icons'

interface SidebarItem {
  to: string
  label: string
  icon: ReactNode
  /** 额外的当前页匹配规则；不填时按「等于 to 或以 to + '/' 开头」判定 */
  match?: (pathname: string) => boolean
}

// 一级入口：首页 + 8 个业务模块（子页面如强势股 / 预警记录不单独进侧栏）
const NAV_ITEMS: SidebarItem[] = [
  {
    to: '/',
    label: '首页',
    icon: <HomeOutlined />,
    match: pathname => pathname === '/' || pathname === '/dashboard' || pathname.startsWith('/review/'),
  },
  { to: '/stocks', label: '股票', icon: <StockOutlined /> },
  {
    to: '/sectors',
    label: '板块',
    icon: <AppstoreOutlined />,
    match: pathname => pathname === '/sectors' || pathname.startsWith('/sectors/') || pathname.startsWith('/sector/'),
  },
  { to: '/etf', label: 'ETF', icon: <FundOutlined /> },
  { to: '/watchlist', label: '关注', icon: <StarOutlined /> },
  { to: '/positions', label: '持仓', icon: <WalletOutlined /> },
  { to: '/strategies', label: '策略', icon: <TrophyOutlined /> },
  { to: '/restricted-release', label: '解禁', icon: <CalendarOutlined /> },
  { to: '/industry-map', label: '产业地图', icon: <ApartmentOutlined /> },
]

// 底部工具区：仅搜索（导航入口）；设置已移到顶栏。数据恢复只在缺数据时由顶栏缺口提示/锁定跳转进入，不作为常驻入口。
const FOOTER_ITEMS: SidebarItem[] = [
  { to: '/search', label: '搜索', icon: <SearchOutlined /> },
]

interface AppSidebarProps {
  /** 顶栏「一键更新」已迁入侧栏：沿用主壳的启动逻辑与运行态 */
  onSyncClick: () => void
  syncRunning: boolean
}

function isActive(item: SidebarItem, pathname: string): boolean {
  if (item.match) return item.match(pathname)
  return pathname === item.to || pathname.startsWith(item.to + '/')
}

function SidebarLink({ item, active }: { item: SidebarItem; active: boolean }) {
  return (
    <Link
      to={item.to}
      aria-current={active ? 'page' : undefined}
      className={`relative flex w-full flex-col items-center justify-center gap-1 rounded-xl px-1 py-1.5 text-[11px] leading-none transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/50 ${
        active ? 'bg-blue-50 font-semibold text-blue-600' : 'font-medium text-gray-500 hover:bg-gray-50 hover:text-gray-800'
      }`}
    >
      {active && (
        <span
          aria-hidden="true"
          className="absolute left-0 top-1/2 h-6 w-[3px] -translate-y-1/2 rounded-r-full bg-blue-600"
        />
      )}
      <span className={`text-[18px] leading-none ${active ? 'text-blue-600' : 'text-gray-500'}`}>{item.icon}</span>
      <span className="whitespace-nowrap">{item.label}</span>
    </Link>
  )
}

/**
 * 左侧主导航：固定 72px 的白底竖栏（图标 + 文字），位于蓝渐变顶栏下方。
 * 当前页：淡蓝底 + 蓝色文字 + 左侧 3px 指示条。底部：「一键更新」是实心蓝色操作按钮，与上方的导航入口区分开；其下是「搜索」入口。
 */
export default function AppSidebar({ onSyncClick, syncRunning }: AppSidebarProps) {
  const { pathname } = useLocation()

  return (
    <aside
      aria-label="侧边导航"
      className="fixed bottom-0 left-0 top-12 z-40 flex w-[72px] flex-col border-r border-gray-200 bg-white sm:top-14 md:top-16"
    >
      <nav
        aria-label="主导航"
        className="no-scrollbar flex min-h-0 flex-1 flex-col gap-0.5 overflow-y-auto px-1.5 pb-1 pt-2"
      >
        {NAV_ITEMS.map(item => (
          <SidebarLink key={item.to} item={item} active={isActive(item, pathname)} />
        ))}
      </nav>
      <div className="flex flex-col gap-0.5 border-t border-gray-100 px-1.5 py-1.5">
        {/* 一键更新：是操作按钮而非导航入口 → 实心蓝底白字 + shadow（导航项为白底灰字）；运行中禁用并旋转图标 */}
        <button
          type="button"
          onClick={onSyncClick}
          disabled={syncRunning}
          title="同步数据 → 计算RPS/PE → 同步基础数据"
          aria-label={syncRunning ? '更新中' : '一键更新'}
          className={`flex w-full flex-col items-center justify-center gap-1 rounded-lg px-1 py-2 text-[11px] font-semibold leading-none shadow-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60 focus-visible:ring-offset-1 ${
            syncRunning
              ? 'cursor-not-allowed bg-blue-400 text-white'
              : 'bg-blue-600 text-white hover:bg-blue-700 active:bg-blue-800'
          }`}
        >
          <span className="text-[18px] leading-none">
            <SyncOutlined spin={syncRunning} />
          </span>
          <span className="whitespace-nowrap">{syncRunning ? '更新中' : '一键更新'}</span>
        </button>
        {FOOTER_ITEMS.map(item => (
          <SidebarLink key={item.to} item={item} active={isActive(item, pathname)} />
        ))}
      </div>
    </aside>
  )
}
