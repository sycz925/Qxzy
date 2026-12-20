/**
 * 照搬上游 app/client/src/components/AlertReasonTag.jsx（tag 1.0.0 @ 4625565）
 * 预警原因标签：只显示原因本身，不括注周/月状态（周线、月线各是独立记录）。
 */
import React from 'react'
import { Tag } from 'antd'
import { AlertOutlined } from '@ant-design/icons'

export function reasonColor(reason = ''): string {
  if (reason.includes('转绿')) return 'green'
  if (reason.includes('转红')) return 'red'
  if (reason.includes('击穿')) return 'gold'
  if (reason.includes('跌破')) return 'blue'
  return 'blue'
}

const AlertReasonTag: React.FC<{ reason: string }> = ({ reason }) => (
  <Tag color={reasonColor(reason)} className="text-xs m-0 whitespace-nowrap">
    <AlertOutlined className="mr-1" />
    {reason}
  </Tag>
)

export default AlertReasonTag
