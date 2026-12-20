import React, { useState, useEffect, useCallback } from 'react'
import { Table, DatePicker, Space, Tag, message, Card, Segmented } from 'antd'
import { AlertOutlined } from '@ant-design/icons'
import { useLocation, useNavigate } from 'react-router-dom'
import { watchlistApi } from './api/watchlistApi'
import { useListQueryState, useScrollRestore } from './hooks/useListQueryState'
import AlertReasonTag from './AlertReasonTag'
import BackButton from './components/BackButton'

const { RangePicker } = DatePicker

const CATEGORY_OPTIONS = [
    { label: '全部', value: '' },
    { label: '转红', value: 'red' },
    { label: '转绿', value: 'green' },
    { label: '击穿ENE', value: 'ene' },
    { label: '跌破均线', value: 'ma' },
  ]

// 交易日 20261119 → 2026-11-19（与右侧触发时间风格统一，避免看成别的数字）
const formatTradeDate = (v) => {
  if (!v || String(v).length !== 8) return v || '-'
  const s = String(v)
  return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`
}

const klinePeriodForReason = (reason) => {
  const r = String(reason || '')
  if (r.includes('周线')) return 'week'
  if (r.includes('月线')) return 'month'
  return 'day'
}

function WatchlistAlertPage() {
  const navigate = useNavigate()
  const [data, setData] = useState([])
  // 挂载后立刻发起首屏请求：首帧就是 loading，避免先闪空表格/空态
  const [loading, setLoading] = useState(true)
  const [total, setTotal] = useState(0)
  const location = useLocation()
  // 页码/每页条数放进 URL：点进个股再返回时仍停在第 N 页
  const { page, pageSize, setParam, onTableChange, pagination, searchParams } =
    useListQueryState({ defaultPageSize: 50 })
  const category = searchParams.get('category') || ''
  const [dateRange, setDateRange] = useState([null, null])

  const fetchData = useCallback(async (p = page, size = pageSize) => {
    setLoading(true)
    try {
      const params = { page: p, page_size: size }
      if (dateRange[0]) params.start_date = dateRange[0].format('YYYYMMDD')
      if (dateRange[1]) params.end_date = dateRange[1].format('YYYYMMDD')
      if (category) params.category = category
      const res = await watchlistApi.getAlerts(params)
      setData(res.items || [])
      setTotal(res.total || 0)
    } catch (e) {
      message.error('获取预警记录失败')
    } finally {
      setLoading(false)
    }
  }, [dateRange, page, pageSize, category])

  useEffect(() => { fetchData(page, pageSize) }, [fetchData, page, pageSize])

  const onDateChange = useCallback((dates) => {
    setDateRange(dates || [null, null])
    setParam('page', null)
  }, [setParam])


  // 从个股页返回时回到原来的滚动位置
  useScrollRestore(location.pathname + location.search, !loading && data.length > 0)

  const columns = [
    {
      title: '代码',
      dataIndex: 'code',
      key: 'code',
      width: 100,
      render: (v) => <span className="font-mono text-gray-500">{v}</span>
    },
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      width: 200,
      render: (v, record) => {
        const isEtf = record.type === 'etf' || record.code.startsWith('5')
        return (
          <span
            className="font-medium text-blue-600 hover:text-blue-800 cursor-pointer"
            onClick={() => navigate(`/search?${isEtf ? 'etf' : 'code'}=${record.code}&name=${encodeURIComponent(v)}&period=${klinePeriodForReason(record.reason)}`)}
          >
            {v}
          </span>
        )
      }
    },
    {
      title: '日期',
      dataIndex: 'trade_date',
      key: 'trade_date',
      width: 110,
      render: (v) => <span className="font-mono">{formatTradeDate(v)}</span>
    },
    {
      title: '收盘价',
      dataIndex: 'close',
      key: 'close',
      width: 110,
      render: (v) => <span className="font-mono">{v?.toFixed(3)}</span>
    },
    {
      title: '当日涨幅',
      dataIndex: 'chg_pct',
      key: 'chg_pct',
      width: 100,
      render: (v) => {
        if (v == null) return '-'
        const color = v >= 0 ? 'text-red-500' : 'text-green-500'
        return <span className={`font-mono ${color}`}>{v >= 0 ? '+' : ''}{v.toFixed(2)}%</span>
      }
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 80,
      render: (v) => {
        if (v === 0) return <Tag color="blue">盘中</Tag>
        if (v === 1) return <Tag color="orange">盘后</Tag>
        if (v === 2) return <Tag color="default">失效</Tag>
        return <span className="text-gray-400">-</span>
      }
    },
    {
      title: '原因',
      dataIndex: 'reason',
      key: 'reason',
      render: (v, record) => (
        <AlertReasonTag reason={v} weekStatus={record.week_status} monthStatus={record.month_status} />
      )
    },
    {
      title: '触发时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 170,
      render: (v) => {
        if (!v) return '-'
        const d = new Date(v + 'Z')
        return <span className="font-mono text-xs">{d.toLocaleString('zh-CN')}</span>
      }
    },
  ]

  return (
    <div>
      <Card
        title={
          <span className="inline-flex items-center gap-1.5">
            <BackButton fallback="/watchlist" />
            <AlertOutlined className="text-red-500" />
            <span>关注列表均线预警</span>
          </span>
        }
        extra={<Space><Tag color="blue">共 {total} 条</Tag></Space>}
        className="bg-white rounded-lg shadow-sm">
        <div className="mb-4">
          <Space>
            <RangePicker
              onChange={onDateChange}
              allowClear
              placeholder={['开始日期', '结束日期']}
            />
            <Segmented
              options={CATEGORY_OPTIONS}
              value={category}
              onChange={(v) => setParam('category', v, { resetPage: true })}
            />
          </Space>
        </div>
        <Table
          dataSource={data}
          columns={columns}
          rowKey={(r) => `${r.code}_${r.trade_date}_${r.reason}`}
          loading={loading}
          onChange={onTableChange}
          pagination={{ ...pagination, total, showTotal: (t) => `共 ${t} 条` }}
          size="small"
        />
      </Card>
    </div>
  )
}

export default WatchlistAlertPage
