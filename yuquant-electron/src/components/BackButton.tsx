import { Button } from 'antd'
import { ArrowLeftOutlined } from '@ant-design/icons'
import { useNavigate } from 'react-router-dom'

export interface BackButtonProps {
  /** 没有可返回的历史记录时（直接打开子页面）去的上级路由，默认首页 */
  fallback?: string
  /** 仅用于深色背景等个别场景的配色覆盖；尺寸 / 图标 / 文案保持一致 */
  className?: string
}

/**
 * 子页面统一的「返回」按钮。
 *
 * - 有上一页历史：后退一步（等价于浏览器后退，列表页的筛选 / 分页 / 滚动由页面自己恢复）
 * - 没有历史（直接打开子页面）：回到 fallback 指定的上级列表
 * - 外观：32px 高、左箭头 + 「返回」、灰字 hover 变蓝
 */
export default function BackButton({ fallback = '/', className = '' }: BackButtonProps) {
  const navigate = useNavigate()

  const handleClick = () => {
    const state = window.history.state as { idx?: number } | null
    if (state && typeof state.idx === 'number' && state.idx > 0) navigate(-1)
    else navigate(fallback)
  }

  return (
    <Button
      type="text"
      icon={<ArrowLeftOutlined />}
      onClick={handleClick}
      aria-label="返回上一页"
      className={`!inline-flex !h-8 !items-center !rounded-lg !px-2.5 !text-[13px] !font-medium !text-gray-600 hover:!bg-blue-50 hover:!text-blue-600 focus-visible:!outline-none focus-visible:!ring-2 focus-visible:!ring-blue-500/50 ${className}`}
    >
      返回
    </Button>
  )
}
