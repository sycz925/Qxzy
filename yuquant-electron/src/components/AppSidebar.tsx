import type { ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import {
  HomeOutlined, StockOutlined, AppstoreOutlined, FundOutlined, StarOutlined,
  WalletOutlined, TrophyOutlined, CalendarOutlined, ApartmentOutlined,
  DatabaseOutlined, SettingOutlined,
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

const FOOTER_ITEMS: SidebarItem[] = [
  { to: '/data-recovery', label: '数据恢复', icon: <DatabaseOutlined /> },
  { to: '/settings', label: '设置', icon: <SettingOutlined /> },
]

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
 * 当前页：淡蓝底 + 蓝色文字 + 左侧 3px 指示条；底部固定「数据恢复 / 设置」。
 */
export default function AppSidebar() {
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
        {FOOTER_ITEMS.map(item => (
          <SidebarLink key={item.to} item={item} active={isActive(item, pathname)} />
        ))}
      </div>
    </aside>
  )
}
