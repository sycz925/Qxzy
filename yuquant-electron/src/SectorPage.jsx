import React, { useCallback } from 'react'
import { Table, Tag, Select, DatePicker, Tooltip, Button } from 'antd'
import { FireOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from './hooks/useQuery'
import { factorApi } from './api/factorApi'
import { useListQueryState, useScrollRestore } from './hooks/useListQueryState'
import { useTradingDays } from './hooks/useTradingDays'

const { RangePicker } = DatePicker

function SectorPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const { searchParams, setSearchParams, page, pageSize, sortBy, sortOrder, setParam, onTableChange, pagination } =
    useListQueryState({ defaultPageSize: 50 })

  // 从 URL 参数读取筛选状态（返回时自动恢复）
  const keyword = searchParams.get('keyword') || ''
  const rpsRed = searchParams.get('rpsRed') || undefined
  const rangeStart = searchParams.get('start') || ''
  const rangeEnd = searchParams.get('end') || ''
  // 同一天不构成区间 → 按日显示（与 /etf 口径一致）
  const singleDay = !!(rangeStart && rangeEnd && rangeStart === rangeEnd)
  const rangeActive = !!(rangeStart && rangeEnd && rangeStart !== rangeEnd)

  // 更新 URL 参数（保留现有参数，只更新指定 key）

  // 区间变更（清空则回到「最新一天」模式）
  const handleRangeChange = useCallback((dates) => {
    setSearchParams(prev => {
      const next = new URLSearchParams(prev)
      if (!dates || !dates[0] || !dates[1]) {
        next.delete('start')
        next.delete('end')
      } else {
        next.set('start', dates[0].format('YYYYMMDD'))
        next.set('end', dates[1].format('YYYYMMDD'))
      }
      next.delete('sortBy')
      next.delete('sortOrder')
      return next
    }, { replace: true })
  }, [setSearchParams])

  // 区间只能选交易日（周末与节假日都置灰）
  const { disabledDate } = useTradingDays()

  const rangeValue = (rangeActive || singleDay)
    ? [dayjs(rangeStart, 'YYYYMMDD'), dayjs(rangeEnd, 'YYYYMMDD')]
    : null

  const { data = {}, isFetching } = useQuery({
    queryKey: ['sector_list', keyword, rpsRed, sortBy, sortOrder, rangeStart, rangeEnd],
    queryFn: () => {
      const params = { filter_mode: 'enabled' }
      if (keyword) params.keyword = keyword
      if (rpsRed) params.rps_red = rpsRed
      if (rangeActive) {
        params.start_date = rangeStart
        params.end_date = rangeEnd
      } else if (rangeEnd) {
        // 同一天：只给终点 → 该交易日的行情与日涨幅
        params.end_date = rangeEnd
      }
      if (sortBy) {
        params.sort_by = sortBy
        params.sort_order = sortOrder
      }
      return factorApi.getSectors(params).then(r => r || {})
    },
  })

  const items = data.items || []

  // 从详情页返回时回到原来的滚动位置
  useScrollRestore(location.pathname + location.search, !isFetching && items.length > 0)
  const effStart = data.start_date
  const effEnd = data.end_date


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

  const columns = [
    {
      title: '代码',
      dataIndex: 'code',
      key: 'code',
      width: 110,
      render: (v) => <span className="font-mono text-gray-500">{v}</span>
    },
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      width: 120,
      render: (v, record) => (
        <span
          className="font-medium text-blue-600 hover:text-blue-800 cursor-pointer"
          onClick={() => navigate(`/search?sector=${record.code}&name=${encodeURIComponent(v)}`)}
        >
          {v}
        </span>
      )
    },
    // {
    //   title: '成分股数',
    //   dataIndex: 'stock_count',
    //   key: 'stock_count',
    //   width: 100,
    //   render: (v) => v != null ? <span className="font-mono">{v}</span> : '-'
    // },
    {
      title: '最新价',
      dataIndex: 'close',
      key: 'close',
      width: 100,
      sorter: true,
      render: (v) => v != null ? <span className="font-mono">{v.toFixed(2)}</span> : '-'
    },
    {
      title: rangeActive ? '区间涨幅' : '日涨幅',
      dataIndex: rangeActive ? 'range_chg_pct' : 'change_pct',
      key: rangeActive ? 'range_chg_pct' : 'change_pct',
      width: 100,
      sorter: true,
      render: renderChange
    },
    {
      title: '5日涨幅',
      dataIndex: 'chg_5d',
      key: 'chg_5d',
      width: 100,
      sorter: true,
      render: renderChange
    },
    {
      title: '10日涨幅',
      dataIndex: 'chg_10d',
      key: 'chg_10d',
      width: 100,
      sorter: true,
      render: renderChange
    },
    {
      title: '20日涨幅',
      dataIndex: 'chg_20d',
      key: 'chg_20d',
      width: 100,
      sorter: true,
      render: renderChange
    },
    {
      title: '50日涨幅',
      dataIndex: 'chg_50d',
      key: 'chg_50d',
      width: 100,
      sorter: true,
      render: renderChange
    },
    {
      title: '120日涨幅',
      dataIndex: 'chg_120d',
      key: 'chg_120d',
      width: 100,
      sorter: true,
      render: renderChange
    },
    {
      title: 'RPS10',
      dataIndex: 'rps_10',
      key: 'rps_10',
      width: 80,
      sorter: true,
      render: renderRPS
    },
    {
      title: 'RPS50',
      dataIndex: 'rps_50',
      key: 'rps_50',
      width: 80,
      sorter: true,
      render: renderRPS
    },
    {
      title: 'RPS120',
      dataIndex: 'rps_120',
      key: 'rps_120',
      width: 80,
      sorter: true,
      render: renderRPS
    },
  ]

  return (
    <div>
      {/* 操作栏 */}
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
        <div className="flex items-center space-x-3">
          <h2 className="text-lg font-bold">板块列表</h2>
          <Tag color="blue" className="text-xs">{data.total ?? items.length} 个</Tag>
          {rangeActive && effStart && effEnd && (
            <Tooltip title="区间涨幅 = 区间首日收盘 → 区间末日收盘；其余字段均为区间末日数据">
              <Tag color="orange" className="text-xs font-mono">
                {effStart} ~ {effEnd}
              </Tag>
            </Tooltip>
          )}
          {!rangeActive && effEnd && (
            <Tooltip title={singleDay ? '同一天不构成区间，按日显示该交易日的行情与日涨幅' : '最新交易日'}>
              <span className="text-xs text-gray-400 font-mono">{effEnd}{singleDay ? '（单日）' : ''}</span>
            </Tooltip>
          )}
        </div>
        <div className="flex items-center space-x-3">
          <RangePicker
            value={rangeValue}
            onChange={handleRangeChange}
            disabledDate={disabledDate}
            allowClear
            size="small"
            placeholder={['区间开始', '区间结束']}
            style={{ width: 240 }}
          />
          <Tooltip title="两线红板块中，成分股两线红占比最高的 Top20；点击进入榜单">
            <Button size="small" icon={<FireOutlined />} onClick={() => navigate('/sectors/strong')}>
              强势板块
            </Button>
          </Tooltip>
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
            ]}
          />
        </div>
      </div>

      {/* 板块表格 */}
      <Table
        dataSource={items}
        columns={columns}
        rowKey="code"
        loading={isFetching}
        onChange={onTableChange}
        pagination={{ ...pagination, showTotal: (t) => `共 ${t} 个` }}
        size="small"
        className="bg-white rounded-lg shadow-sm"
      />
    </div>
  )
}

export default SectorPage