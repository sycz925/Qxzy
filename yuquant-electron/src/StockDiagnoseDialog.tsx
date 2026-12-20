/**
 * StockDiagnoseDialog —— 照搬上游 app/client/src/components/settings/StockDiagnoseDialog.jsx（tag 1.0.0 @ 4625565）
 *
 * 个股诊断确认弹窗：说明这一次会做哪四件事，再启动后台任务。
 * 后端：maintenance:diagnoseStart（任务模式，进度走全局任务中心）
 */
import React from 'react'
import { Modal, Button, Alert, Typography } from 'antd'
import {
  EditOutlined,
  PieChartOutlined,
  StopOutlined,
  DatabaseOutlined,
  MedicineBoxOutlined
} from '@ant-design/icons'

const { Text } = Typography

const CHECKS = [
  {
    key: 'names',
    icon: <EditOutlined className="text-blue-600" />,
    title: '更新名称',
    desc: '对比 baostock 完整简称，修复截断（如「生益科」）、改名、空格与全角字符，保留 ST/*ST 标记'
  },
  {
    key: 'shares',
    icon: <PieChartOutlined className="text-orange-500" />,
    title: '更新股本',
    desc: '用 pytdx 财务信息刷新 liutongguben（流通股本）与 zongguben（总股本），单位：股'
  },
  {
    key: 'delisted',
    icon: <StopOutlined className="text-red-500" />,
    title: '清理退市个股',
    desc: 'baostock 状态为退市、有摘牌日期或名称含「退」的，标记 is_disable 并写入 delist_date（不删历史数据）'
  },
  {
    key: 'basics',
    icon: <DatabaseOutlined className="text-cyan-600" />,
    title: '补齐基础字段',
    desc: '缺上市日期的用 pytdx ipo_date 补，is_st 按最新名称同步，market 缺失时按代码补'
  }
]

interface Props {
  open: boolean
  onClose: () => void
  onStart: () => void
  loading: boolean
}

const StockDiagnoseDialog: React.FC<Props> = ({ open, onClose, onStart, loading }) => {
  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={<span><MedicineBoxOutlined className="mr-2 text-blue-600" />个股诊断</span>}
      width={620}
      footer={[
        <Button key="cancel" onClick={onClose}>取消</Button>,
        <Button key="start" type="primary" loading={loading} onClick={onStart}>开始诊断</Button>
      ]}
    >
      {/* 上游原文把提示文案写在 Alert 的 title 属性（antd 无此 prop，实际渲染为
          description-only Alert + 根节点 title tooltip）——保持同一可见行为 */}
      <Alert
        type="info"
        showIcon
        className="mb-4"
        {...({ title: '诊断会直接校准 stock_basics 表，可重复执行（值没变就不写）' } as any)}
        description="更新股本要连约 5000 次行情服务器（6 线程并发，通常 30-60 秒）；期间可以切页面，进度在右下角任务中心。"
      />
      <div className="space-y-3">
        {CHECKS.map((c, idx) => (
          <div key={c.key} className="flex items-start gap-3">
            <span className="mt-0.5 w-6 text-center text-base">{c.icon}</span>
            <div>
              <Text strong className="text-sm">{idx + 1}. {c.title}</Text>
              <Text type="secondary" className="text-xs block leading-relaxed">{c.desc}</Text>
            </div>
          </div>
        ))}
      </div>
    </Modal>
  )
}

export default StockDiagnoseDialog
