import React, { useMemo } from 'react'
import { Table, Tag, DatePicker } from 'antd'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from './hooks/useQuery'
import dayjs from 'dayjs'
import { factorApi } from './api/factorApi'
import { useListQueryState } from './hooks/useListQueryState'
import { useTradingDays } from './hooks/useTradingDays'
import BackButton from './components/BackButton'

/** 强势股票页筛选条件（固定口径） */
export const STRONG_STOCK_PARAMS = {
  filter_mode: 'enabled',
  rps_red: 'three',
  tdx_day: '红',
  tdx_week: '红',
  min_amount: 10,
  min_chg_pct: 4,
  min_turnover: 2,
  max_turnover: 12,
}

function StrongStockPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const { searchParams, setParam } = useListQueryState({ defaultPageSize: 50 })
  const date = searchParams.get('date') || undefined
  const { disabledDate } = useTradingDays()

  const { data = {}, isFetching } = useQuery({
    queryKey: ['strong_stock_list', date],
    queryFn: () => {
      // 1.0.1：优先读每日快照（盘后由更新管线写入）；无快照时回退实时筛选
      return factorApi.getStrongStocks(date ? { trade_date: date } : {}).then((r) => {
        if (r && r.success !== false) return r
        const params = { ...STRONG_STOCK_PARAMS }
        if (date) params.end_date = date
        return factorApi.getStocks(params)
      }).then((r) => r || {})
    },
  })

  const items = useMemo(() => {
    const list = [...(data.items || [])]
    list.sort((a, b) => (b.change_pct ?? -1e9) - (a.change_pct ?? -1e9))
    return list
  }, [data.items])
  const effEnd = data.end_date

  const renderRPS = (v) => {
    if (v == null) return '-'
    return (
      <span className={`font-mono ${v >= 90 ? 'text-red-500 font-bold' : v >= 80 ? 'text-orange-500' : v <= 20 ? 'text-green-500' : ''}`}>
        {v}
      </span>
    )
  }

  const TDX_COLORS = {
    红: '#ef5350',
    绿: '#26a69a',
    蓝: '#3b82f6',
  }
  const renderStatus = (record) => {
    if (!record.tdx_status) return <span className="text-gray-300">-</span>
    const parts = [['日', record.tdx_day], ['周', record.tdx_week], ['月', record.tdx_month]]
    return (
      <span className="whitespace-nowrap text-xs font-medium">
        {parts.map(([label, value], i) => (
          <React.Fragment key={label}>
            {i > 0 && <span className="text-gray-200"> </span>}
            <span style={{ color: TDX_COLORS[value] || '#d1d5db' }}>
              {label}{value || '-'}
            </span>
          </React.Fragment>
        ))}
      </span>
    )
  }

  const columns = [
    {
      title: '代码',
      dataIndex: 'code',
      key: 'code',
      width: 88,
      render: (v) => <span className="font-mono text-gray-500">{v}</span>,
    },
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      width: 100,
      render: (v, record) => (
        <span
          className="font-medium text-blue-600 hover:text-blue-800 cursor-pointer"
          onClick={() => navigate(`/search?code=${record.code}&name=${encodeURIComponent(v || '')}&period=week`)}
        >
          {v}
        </span>
      ),
    },
    {
      title: '状态',
      key: 'tdx_status',
      width: 112,
      render: (_, record) => renderStatus(record),
    },
    {
      title: '最新价',
      dataIndex: 'close',
      key: 'close',
      width: 84,
      align: 'right',
      sorter: (a, b) => (a.close ?? 0) - (b.close ?? 0),
      render: (v) => (v != null ? <span className="font-mono">{Number(v).toFixed(2)}</span> : '-'),
    },
    {
      title: '当日涨幅',
      dataIndex: 'change_pct',
      key: 'change_pct',
      width: 96,
      align: 'right',
      sorter: (a, b) => (a.change_pct ?? 0) - (b.change_pct ?? 0),
      defaultSortOrder: 'descend',
      render: (v) => {
        if (v == null) return '-'
        const color = v >= 0 ? 'text-red-500' : 'text-green-500'
        return <span className={`font-mono ${color}`}>{v >= 0 ? '+' : ''}{Number(v).toFixed(2)}%</span>
      },
    },
    {
      title: '成交额(亿)',
      dataIndex: 'amount',
      key: 'amount',
      width: 100,
      align: 'right',
      sorter: (a, b) => (a.amount ?? 0) - (b.amount ?? 0),
      render: (v) => (v != null ? <span className="font-mono">{Number(v / 1e8).toFixed(2)}</span> : '-'),
    },
    {
      title: '换手率',
      dataIndex: 'turnover',
      key: 'turnover',
      width: 88,
      align: 'right',
      sorter: (a, b) => (a.turnover ?? 0) - (b.turnover ?? 0),
      render: (v) => (v != null ? <span className="font-mono">{Number(v).toFixed(2)}%</span> : '-'),
    },
    ...[10, 20, 50, 120, 250].map((p) => ({
      title: `RPS${p}`,
      dataIndex: `rps_${p}`,
      key: `rps_${p}`,
      width: 72,
      align: 'right',
      sorter: (a, b) => (a[`rps_${p}`] ?? 0) - (b[`rps_${p}`] ?? 0),
      render: renderRPS,
    })),
  ]

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div className="flex items-center space-x-3">
          <BackButton fallback="/stocks" />
          <h2 className="text-lg font-bold">强势股票</h2>
          <Tag color="red" className="text-xs">{data.total ?? items.length} 只</Tag>
          {effEnd && <span className="text-xs text-gray-400 font-mono">{effEnd}</span>}
        </div>
        <DatePicker
          placeholder="数据日期"
          allowClear
          style={{ width: 130 }}
          format="YYYY-MM-DD"
          value={date ? dayjs(`${date.slice(0, 4)}-${date.slice(4, 6)}-${date.slice(6, 8)}`) : null}
          disabledDate={disabledDate}
          onChange={(d) => setParam('date', d ? d.format('YYYYMMDD') : undefined)}
        />
      </div>

      <div className="text-xs text-gray-500 mb-3">
        筛选条件：涨幅 &gt; 4% · 三线红（RPS 五线中 ≥3 线 &gt; 87） · 日红 · 周红 · 成交额 &gt; 10 亿 · 换手率 2%~12%
      </div>

      <Table
        dataSource={items}
        columns={columns}
        rowKey="code"
        loading={isFetching}
        pagination={{ defaultPageSize: 50, showTotal: (t) => `共 ${t} 只` }}
        size="small"
        scroll={{ x: 1150 }}
        className="bg-white rounded-lg shadow-sm"
      />
    </div>
  )
}

export default StrongStockPage
