import React from 'react'
import { Table, Tag, Select, DatePicker, Button } from 'antd'
import { AlertOutlined, ThunderboltOutlined } from '@ant-design/icons'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from './hooks/useQuery'
import dayjs from 'dayjs'
import { factorApi } from './api/factorApi'
import { useListQueryState, useScrollRestore } from './hooks/useListQueryState'
import { useTradingDays } from './hooks/useTradingDays'

function StockPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const { searchParams, page, pageSize, sortBy, sortOrder, setParam, onTableChange, pagination } =
    useListQueryState({ defaultPageSize: 50 })

  // 从 URL 参数读取筛选状态（返回时自动恢复）
  const rpsRed = searchParams.get('rpsRed') || undefined
  const tdxDay = searchParams.get('tdxDay') || undefined
  const tdxWeek = searchParams.get('tdxWeek') || undefined
  const date = searchParams.get('date') || undefined
  const stage2 = searchParams.get('stage2') || undefined
  const minAmount = searchParams.get('minAmount') || undefined
  const { disabledDate } = useTradingDays()

  const { data = {}, isFetching } = useQuery({
    queryKey: ['stock_list', rpsRed, tdxDay, tdxWeek, date, stage2, minAmount, sortBy, sortOrder],
    queryFn: () => {
      const params = { filter_mode: 'enabled' }
      if (rpsRed) params.rps_red = rpsRed
      if (tdxDay) params.tdx_day = tdxDay
      if (tdxWeek) params.tdx_week = tdxWeek
      if (date) params.end_date = date
      if (stage2) params.stage2 = stage2
      if (minAmount) params.min_amount = minAmount
      if (sortBy) {
        params.sort_by = sortBy
        params.sort_order = sortOrder
      }
      return factorApi.getStocks(params).then(r => r || {})
    },
  })

  const items = data.items || []
  const effEnd = data.end_date

  // 从个股页返回时回到原来的滚动位置
  useScrollRestore(location.pathname + location.search, !isFetching && items.length > 0)

  const renderChange = (value) => {
    if (value == null) return '-'
    const color = value >= 0 ? 'text-red-500' : 'text-green-500'
    return <span className={`font-mono ${color}`}>{value >= 0 ? '+' : ''}{value.toFixed(2)}%</span>
  }

  const renderRPS = (v) => {
    if (v == null) return '-'
    return (
      <span className={`font-mono ${v >= 90 ? 'text-red-500 font-bold' : v >= 80 ? 'text-orange-500' : v <= 20 ? 'text-green-500' : ''}`}>
        {v}
      </span>
    )
  }

  const TDX_COLORS = {
    红: { color: '#ef5350', bg: 'rgba(239,83,80,0.12)' },
    绿: { color: '#26a69a', bg: 'rgba(38,166,154,0.12)' },
    蓝: { color: '#3b82f6', bg: 'rgba(59,130,246,0.12)' },
  }

  // 状态用纯文字 + 颜色区分（不用标签，节省列宽）
  const renderStatus = (record) => {
    if (!record.tdx_status) return <span className="text-gray-300">-</span>
    const parts = [['日', record.tdx_day], ['周', record.tdx_week], ['月', record.tdx_month]]
    return (
      <span className="whitespace-nowrap text-xs font-medium">
        {parts.map(([label, value], i) => (
          <React.Fragment key={label}>
            {i > 0 && <span className="text-gray-200"> </span>}
            <span style={{ color: (TDX_COLORS[value] || {}).color || '#d1d5db' }}>
              {label}{value || '-'}
            </span>
          </React.Fragment>
        ))}
      </span>
    )
  }

  // 选中后显示「日红 / 周绿 / 月蓝」，避免三个下拉看起来一模一样
  const statusOptions = (prefix) => [
    { value: '红', label: `${prefix}红` },
    { value: '绿', label: `${prefix}绿` },
    { value: '蓝', label: `${prefix}蓝` },
  ]

  const columns = [
    {
      title: '代码',
      dataIndex: 'code',
      key: 'code',
      width: 90,
      render: (v) => <span className="font-mono text-gray-500">{v}</span>
    },
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      width: 96,
      render: (v, record) => (
        <span
          className="font-medium text-blue-600 hover:text-blue-800 cursor-pointer"
          onClick={() => navigate(`/search?code=${record.code}&name=${encodeURIComponent(v)}`)}
        >
          {v}
        </span>
      )
    },
    {
      title: '状态',
      key: 'tdx_status',
      width: 110,
      render: (_, record) => renderStatus(record),
    },
    {
      title: '最新价',
      dataIndex: 'close',
      key: 'close',
      width: 88,
      sorter: true,
      render: (v) => v != null ? <span className="font-mono">{v.toFixed(2)}</span> : '-'
    },
    {
      title: '当日涨幅',
      dataIndex: 'change_pct',
      key: 'change_pct',
      width: 100,
      sorter: true,
      render: renderChange
    },
    {
      title: '5日涨幅',
      dataIndex: 'chg_5d',
      key: 'chg_5d',
      width: 92,
      sorter: true,
      render: renderChange
    },
    {
      title: '成交额(亿)',
      dataIndex: 'amount',
      key: 'amount',
      width: 96,
      sorter: true,
      sortDirections: ['descend', 'ascend'],
      render: (v) => v != null ? <span className="font-mono text-gray-600">{(v / 1e8).toFixed(2)}</span> : '-'
    },
    {
      title: '换手率',
      dataIndex: 'turnover',
      key: 'turnover',
      width: 88,
      sorter: true,
      sortDirections: ['descend', 'ascend'],
      render: (v) => v != null ? <span className="font-mono text-gray-600">{v.toFixed(2)}%</span> : '-'
    },
    {
      title: 'RPS10',
      dataIndex: 'rps_10',
      key: 'rps_10',
      width: 72,
      sorter: true,
      render: renderRPS
    },
    {
      title: 'RPS20',
      dataIndex: 'rps_20',
      key: 'rps_20',
      width: 72,
      sorter: true,
      render: renderRPS
    },
    {
      title: 'RPS50',
      dataIndex: 'rps_50',
      key: 'rps_50',
      width: 72,
      sorter: true,
      render: renderRPS
    },
    {
      title: 'RPS120',
      dataIndex: 'rps_120',
      key: 'rps_120',
      width: 72,
      sorter: true,
      render: renderRPS
    },
    {
      title: 'RPS250',
      dataIndex: 'rps_250',
      key: 'rps_250',
      width: 72,
      sorter: true,
      render: renderRPS
    },
  ]

  return (
    <div>
      {/* 操作栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div className="flex items-center space-x-3">
          <h2 className="text-lg font-bold">股票列表</h2>
          <Tag color="blue" className="text-xs">{data.total ?? items.length} 只</Tag>
          {effEnd && (
            <span className="text-xs text-gray-400 font-mono">{effEnd}</span>
          )}
        </div>
        <div className="flex items-center space-x-3">
          <DatePicker
            placeholder="数据日期"
            allowClear
            style={{ width: 130 }}
            format="YYYY-MM-DD"
            value={date ? dayjs(`${date.slice(0, 4)}-${date.slice(4, 6)}-${date.slice(6, 8)}`) : null}
            disabledDate={disabledDate}
            onChange={(d) =>
              setParam('date', d ? d.format('YYYYMMDD') : undefined, { resetPage: true })
            }
          />
          <Select
            placeholder="RPS红筛选"
            allowClear
            style={{ width: 140 }}
            value={rpsRed}
            onChange={(v) => setParam('rpsRed', v, { resetPage: true })}
            options={[
              { value: 'one', label: '一线红' },
              { value: 'two', label: '二线红' },
              { value: 'three', label: '三线红' },
              { value: 'four', label: '四线红' },
              { value: 'five', label: '五线红' },
            ]}
          />
          <Select
            placeholder="日线"
            allowClear
            style={{ width: 92 }}
            value={tdxDay}
            onChange={(v) => setParam('tdxDay', v, { resetPage: true })}
            options={statusOptions('日')}
          />
          <Select
            placeholder="周线"
            allowClear
            style={{ width: 92 }}
            value={tdxWeek}
            onChange={(v) => setParam('tdxWeek', v, { resetPage: true })}
            options={statusOptions('周')}
          />
          <Select
            placeholder="二阶段"
            allowClear
            style={{ width: 110 }}
            value={stage2}
            onChange={(v) => setParam('stage2', v, { resetPage: true })}
            options={[
              { value: 'yes', label: '二阶段' },
              { value: 'no', label: '非二阶段' },
            ]}
          />
          <Select
            placeholder="成交额"
            allowClear
            style={{ width: 140 }}
            value={minAmount}
            onChange={(v) => setParam('minAmount', v, { resetPage: true })}
            options={[
              { value: '20', label: '成交额 >20亿' },
              { value: '50', label: '成交额 >50亿' },
              { value: '80', label: '成交额 >80亿' },
              { value: '100', label: '成交额 >100亿' },
              { value: '150', label: '成交额 >150亿' },
            ]}
          />
          <Button icon={<ThunderboltOutlined />} onClick={() => navigate('/stocks/strong')}>
            强势股票
          </Button>
          <Button icon={<AlertOutlined />} onClick={() => navigate('/stocks/alerts')}>
            预警记录
          </Button>
        </div>
      </div>

      {/* 个股表格 */}
      <Table
        dataSource={items}
        columns={columns}
        rowKey="code"
        loading={isFetching}
        onChange={onTableChange}
        pagination={{ ...pagination, showTotal: (t) => `共 ${t} 只` }}
        size="small"
        className="bg-white rounded-lg shadow-sm"
      />
    </div>
  )
}

export default StockPage
