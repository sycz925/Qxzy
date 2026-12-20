import React, { useCallback, useEffect, useState } from 'react'
import { Table, Button, Space, Tag, message, Select, DatePicker, Tooltip } from 'antd'
import { SyncOutlined, AlertOutlined, FundOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { useNavigate } from 'react-router-dom'
import { usePython } from './hooks/useElectronAPI'
import { useTaskCenter } from './contexts/TaskCenter'

const { RangePicker } = DatePicker

// 涨跌幅：红涨绿跌（与上游 ETFPage.renderChange 一致）
const renderChange = (value: any) => {
  if (value == null) return '-'
  const color = value >= 0 ? 'text-red-500' : 'text-green-500'
  return <span className={`font-mono ${color}`}>{value >= 0 ? '+' : ''}{Number(value).toFixed(2)}%</span>
}
const renderAmount = (value: any) => {
  if (value == null || Number.isNaN(Number(value))) return '-'
  return <span className="font-mono">{(Number(value) / 1e8).toFixed(2)}</span>
}
const renderRps = (v: any) => v != null
  ? <span className={`font-mono ${v >= 90 ? 'text-red-500 font-bold' : v >= 80 ? 'text-orange-500' : v <= 20 ? 'text-green-500' : ''}`}>{v}</span>
  : '-'

const ETFPage: React.FC = () => {
  const { call } = usePython()
  const navigate = useNavigate()
  const { activeTasks, startTask } = useTaskCenter()
  const [items, setItems] = useState<any[]>([])
  const [total, setTotal] = useState(0)
  const [endDate, setEndDate] = useState('')
  // 挂载后立刻发起首屏请求：首帧就是 loading，避免先闪空表格/空态
  const [loading, setLoading] = useState(true)
  const [rpsRed, setRpsRed] = useState<string | undefined>()
  const [minAmount, setMinAmount] = useState<string | undefined>()
  const [range, setRange] = useState<[string, string] | null>(null)
  const [sortBy, setSortBy] = useState('')
  const [sortOrder, setSortOrder] = useState('desc')

  const fetchList = useCallback(async () => {
    setLoading(true)
    try {
      const params: any = { sort_by: sortBy, sort_order: sortOrder }
      if (rpsRed) params.rps_red = rpsRed
      if (minAmount) params.min_amount = minAmount
      if (range && range[0] && range[1]) {
        params.start_date = range[0]
        params.end_date = range[1]
      }
      const r = await call('etf:getList', params)
      setItems(Array.isArray(r.data) ? r.data : [])
      setTotal(r.total || 0)
      setEndDate(r.end_date || '')
    } catch (e: any) {
      message.error(e.message || '获取 ETF 数据失败')
    } finally { setLoading(false) }
  }, [call, rpsRed, minAmount, range, sortBy, sortOrder])

  useEffect(() => { fetchList() }, [fetchList])

  const handleRangeChange = (dates: any) => {
    if (!dates || !dates[0] || !dates[1]) {
      setRange(null)
    } else {
      setRange([dates[0].format('YYYYMMDD'), dates[1].format('YYYYMMDD')])
    }
    setSortBy('')  // 换区间后旧排序字段可能无意义（与上游一致）
  }

  const syncing = activeTasks.some((t: any) => t.kind === 'etf' || (t.name || '').includes('ETF'))

  const handleSync = async () => {
    if (syncing) return
    try {
      const res = await call('etf:syncStart', {})
      if (!res?.success) { message.warning(res?.message || '无法启动同步'); return }
      startTask(res.task_id, {
        title: 'ETF同步', kind: 'etf', message: '正在准备...',
        onDone: () => fetchList(),
      })
    } catch (e: any) { message.error(e.message || '启动同步失败') }
  }

  const rangeActive = !!(range && range[0] && range[1] && range[0] !== range[1])
  const singleDay = !!(range && range[0] && range[1] && range[0] === range[1])

  const columns: any[] = [
    { title: '代码', dataIndex: 'code', key: 'code', width: 110,
      render: (v: string) => <span className="font-mono text-gray-500">{v}</span> },
    { title: '名称', dataIndex: 'name', key: 'name', width: 200,
      render: (v: string, record: any) => (
        <span className="font-medium text-blue-600 hover:text-blue-800 cursor-pointer"
          onClick={() => navigate(`/search?etf=${record.code}&name=${encodeURIComponent(v)}`)}>{v}</span>
      ) },
    { title: '最新价', dataIndex: 'close', key: 'close', width: 100, sorter: true,
      render: (v: any) => v != null ? <span className="font-mono">{Number(v).toFixed(3)}</span> : '-' },
    { title: rangeActive ? '区间涨幅' : '日涨幅',
      dataIndex: rangeActive ? 'range_chg_pct' : 'change_pct',
      key: rangeActive ? 'range_chg_pct' : 'change_pct', width: 100, sorter: true,
      render: renderChange },
    { title: '成交额(亿)', dataIndex: 'amount', key: 'amount', width: 110, align: 'right',
      sorter: true, sortDirections: ['descend', 'ascend'] as any, render: renderAmount },
    { title: '5日涨幅', dataIndex: 'chg_5d', key: 'chg_5d', width: 100, sorter: true, render: renderChange },
    { title: '10日涨幅', dataIndex: 'chg_10d', key: 'chg_10d', width: 100, sorter: true, render: renderChange },
    { title: '50日涨幅', dataIndex: 'chg_50d', key: 'chg_50d', width: 100, sorter: true, render: renderChange },
    { title: '120日涨幅', dataIndex: 'chg_120d', key: 'chg_120d', width: 100, sorter: true, render: renderChange },
    { title: 'RPS10', dataIndex: 'rps_10', key: 'rps_10', width: 80, sorter: true, render: renderRps },
    { title: 'RPS50', dataIndex: 'rps_50', key: 'rps_50', width: 80, sorter: true, render: renderRps },
    { title: 'RPS120', dataIndex: 'rps_120', key: 'rps_120', width: 80, sorter: true, render: renderRps },
  ]

  return (
    <div>
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center space-x-3">
          <h2 className="text-lg font-bold">ETF列表</h2>
          <Tag color="blue" className="text-xs">{total} 只</Tag>
          {rangeActive && range && (
            <Tooltip title="区间涨幅 = 区间首日收盘 → 末日收盘；其余字段均为末日数据">
              <Tag color="orange" className="text-xs font-mono">{range[0]} ~ {range[1]}</Tag>
            </Tooltip>
          )}
          {!rangeActive && endDate && (
            <Tooltip title={singleDay ? '同一天不构成区间，按日显示' : '最新交易日'}>
              <span className="text-xs text-gray-400 font-mono">{endDate}{singleDay ? '（单日）' : ''}</span>
            </Tooltip>
          )}
        </div>
        <Space>
          <RangePicker value={range ? [dayjs(range[0], 'YYYYMMDD'), dayjs(range[1], 'YYYYMMDD')] : null}
            onChange={handleRangeChange} disabledDate={(c) => c.day() === 0 || c.day() === 6}
            allowClear size="small" placeholder={['区间开始', '区间结束']} style={{ width: 240 }} />
          <Select placeholder="RPS红筛选" allowClear style={{ width: 140 }}
            value={rpsRed} onChange={(v) => { setRpsRed(v); setSortBy('') }}
            options={[{ value: 'one', label: '一线红' }, { value: 'two', label: '二线红' }, { value: 'three', label: '三线红' }]} />
          <Select placeholder="成交额" allowClear style={{ width: 140 }}
            value={minAmount} onChange={(v) => { setMinAmount(v); setSortBy('') }}
            options={[
              { value: '20', label: '成交额 >20亿' }, { value: '50', label: '成交额 >50亿' },
              { value: '80', label: '成交额 >80亿' }, { value: '100', label: '成交额 >100亿' },
              { value: '150', label: '成交额 >150亿' },
            ]} />
          <Button icon={<FundOutlined />} onClick={() => navigate('/etf/broad-base')}>宽基监控</Button>
          <Button icon={<AlertOutlined />} onClick={() => navigate('/etf/alerts')}>预警记录</Button>
          <Button type="primary" icon={<SyncOutlined />} onClick={handleSync} loading={syncing}>
            {syncing ? '同步中...' : '同步数据'}
          </Button>
        </Space>
      </div>

      <Table dataSource={items} columns={columns} rowKey="code" loading={loading}
        pagination={{ pageSize: 50, showSizeChanger: true, showTotal: (t) => `共 ${t} 只` }}
        size="small" className="bg-white rounded-lg shadow-sm"
        onChange={(_pg, _f, sorter: any) => {
          const s = Array.isArray(sorter) ? sorter[0] : sorter
          if (s && s.order && s.field) {
            setSortBy(String(s.field))
            setSortOrder(s.order === 'ascend' ? 'asc' : 'desc')
          } else {
            setSortBy(''); setSortOrder('desc')
          }
        }} />
    </div>
  )
}

export default ETFPage
