import React, { useMemo } from 'react'
import { Card, Table, Tag, Button, Tooltip, Progress, Spin, Empty, DatePicker } from 'antd'
import { FireOutlined } from '@ant-design/icons'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from './hooks/useQuery'
import dayjs from 'dayjs'
import { factorApi } from './api/factorApi'
import { useTradingDays } from './hooks/useTradingDays'
import BackButton from './components/BackButton'

/**
 * 强势板块：两线红板块中，成分股两线红占比最高的 Top 20。
 * 口径见 app/server/services/strong_sector_service.py：
 *   板块两线红 = rps_10/50/120 中 ≥2 个 > 87
 *   个股两线红 = rps_10/20/50/120/250 中 ≥2 个 > 87（与 /stocks「二线红」一致）
 */
const LIMIT = 20

function StrongSectorPage() {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const { disabledDate } = useTradingDays()

  // 数据日期：URL 里带了就看历史那天，没带就取最新交易日（用户 m15022）
  const dateParam = searchParams.get('date') || ''
  const picked = useMemo(() => (dateParam ? dayjs(dateParam, 'YYYYMMDD') : null), [dateParam])

  const { data, isFetching } = useQuery({
    queryKey: ['strong_sectors', LIMIT, dateParam],
    queryFn: () => factorApi.getStrongSectors({ limit: LIMIT, ...(dateParam ? { trade_date: dateParam } : {}) }),
    staleTime: 60 * 1000,
  })

  const items = data?.items || []
  const tradeDate = data?.trade_date

  const handleDateChange = (value) => {
    const next = new URLSearchParams(searchParams)
    if (value) next.set('date', value.format('YYYYMMDD'))
    else next.delete('date')
    setSearchParams(next, { replace: true })
  }

  const goDetail = (record) => {
    // 从强势板块进来，默认就按「二线红」筛成分股（用户 m14912）
    navigate(`/sector/${record.code}?name=${encodeURIComponent(record.name || '')}&rps_red=two`)
  }

  // 点击板块名称 → K 线分析页（与 /sectors 板块列表一致）；「板块详情」按钮仍进板块详情页（用户 m14912）
  const goSearch = (record) => {
    navigate(`/search?sector=${record.code}&name=${encodeURIComponent(record.name || '')}`)
  }

  // 排名变化：正数=名次上升（红），负数=下降（绿），当日在榜但当时不在榜 = 新
  const renderRankDelta = (current, past) => {
    if (past === null || past === undefined) {
      return <span className="text-[11px] text-indigo-500 bg-indigo-50 rounded px-1">新</span>
    }
    const delta = Number(past) - Number(current)
    if (!Number.isFinite(delta) || delta === 0) return <span className="text-gray-300">–</span>
    const up = delta > 0
    return (
      <span className={up ? 'text-rose-500 font-medium' : 'text-emerald-600 font-medium'}>
        {up ? '↑' : '↓'}{Math.abs(delta)}
      </span>
    )
  }

  const rankColumns = [
    { key: 'rank_prev', title: '较昨日', dataIndex: 'rank_prev', width: 78, align: 'center',
      render: (v, r) => renderRankDelta(r.rank, v) },
    { key: 'rank_5d', title: '较5日', dataIndex: 'rank_5d', width: 78, align: 'center',
      render: (v, r) => renderRankDelta(r.rank, v) },
    { key: 'rank_10d', title: '较10日', dataIndex: 'rank_10d', width: 78, align: 'center',
      render: (v, r) => renderRankDelta(r.rank, v) },
  ]

  const columns = [
    {
      title: '#',
      key: 'rank',
      width: 56,
      align: 'center',
      render: (_v, _r, idx) => (
        <span className={idx < 3 ? 'font-bold text-rose-500' : 'text-gray-400'}>{idx + 1}</span>
      ),
    },
    {
      title: '板块',
      dataIndex: 'name',
      key: 'name',
      width: 180,
      render: (v, r) => (
        <button
          type="button"
          className="text-left font-medium text-gray-900 hover:text-indigo-600 hover:underline"
          onClick={() => goSearch(r)}
        >
          {v}
          <span className="ml-1.5 text-xs text-gray-400 font-mono font-normal">{r.code}</span>
        </button>
      ),
    },
    {
      title: (
        <Tooltip title="两线红个股数 ÷ 有 RPS 数据的成分股数（次新股等无 RPS 的不计入分母）">
          <span className="cursor-help border-b border-dotted border-gray-300">两线红占比</span>
        </Tooltip>
      ),
      dataIndex: 'red_ratio',
      key: 'red_ratio',
      width: 230,
      sorter: (a, b) => (a.red_ratio || 0) - (b.red_ratio || 0),
      defaultSortOrder: 'descend',
      render: (v, r) => (
        <div className="flex items-center gap-2">
          <Progress
            percent={Math.min(100, v || 0)}
            size="small"
            showInfo={false}
            strokeColor="#ef5350"
            railColor="#f1f5f9"
            style={{ width: 96, marginBottom: 0 }}
          />
          <span className="font-mono text-sm text-gray-800">{(v ?? 0).toFixed(1)}%</span>
          <span className="text-xs text-gray-400 font-mono">
            {r.red_count}/{r.total_count}
          </span>
        </div>
      ),
    },
    ...rankColumns,
    {
      title: (
        <Tooltip title="板块自身 RPS：10 / 50 / 120 日（>87 记为红）">
          <span className="cursor-help border-b border-dotted border-gray-300">板块 RPS</span>
        </Tooltip>
      ),
      key: 'rps',
      width: 200,
      render: (_v, r) => (
        <div className="flex flex-nowrap gap-1">
          {[
            ['10', r.rps_10],
            ['50', r.rps_50],
            ['120', r.rps_120],
          ].map(([label, value]) => {
            const red = value != null && value > 87
            return (
              <Tag key={label} color={red ? 'red' : 'default'} className="m-0 text-xs">
                {label}d{value == null ? '-' : Math.round(value)}
              </Tag>
            )
          })}
        </div>
      ),
    },
    {
      title: '日涨跌幅',
      dataIndex: 'chg_pct',
      key: 'chg_pct',
      width: 110,
      align: 'right',
      sorter: (a, b) => (a.chg_pct || 0) - (b.chg_pct || 0),
      render: (v) =>
        v == null ? '-' : (
          <span className={v >= 0 ? 'text-red-600 font-mono' : 'text-green-600 font-mono'}>
            {v >= 0 ? '+' : ''}
            {Number(v).toFixed(2)}%
          </span>
        ),
    },
    {
      title: '操作',
      key: 'action',
      width: 100,
      align: 'right',
      render: (_v, r) => (
        <Button type="link" size="small" className="px-0" onClick={() => goDetail(r)}>
          板块详情
        </Button>
      ),
    },
  ]

  return (
    <div className="max-w-[1500px] mx-auto px-4 py-4">
      <Card
        size="small"
        title={
          <span className="inline-flex items-center gap-2">
            <BackButton fallback="/sectors" />
            <FireOutlined className="text-orange-500" />
            <span className="font-semibold">强势板块</span>
            <span className="text-xs text-gray-400 font-normal">
              两线红板块中，成分股两线红占比 Top{LIMIT}
            </span>
          </span>
        }
        extra={
          <div className="flex items-center gap-2">
            <span className="text-xs text-gray-500">数据日期</span>
            <DatePicker
              size="small"
              allowClear
              value={picked}
              onChange={handleDateChange}
              disabledDate={disabledDate}
              placeholder={tradeDate || '最新交易日'}
              style={{ width: 130 }}
            />
            {dateParam && (
              <Button size="small" type="link" onClick={() => handleDateChange(null)}>回到最新</Button>
            )}
          </div>
        }
      >
        <div className="text-xs text-gray-500 mb-3 leading-relaxed">
          {tradeDate ? `交易日 ${tradeDate}` : '加载中…'}
          <span className="mx-1">·</span>
          两线红板块 {data?.two_line_sectors ?? '-'} 个（共 {data?.total_sectors ?? '-'} 个）
          <span className="mx-1">·</span>
          RPS 阈值 {data?.threshold ?? 87}
          <div className="mt-1 text-gray-400">
            只看「板块自身两线红」的板块；占比 = 成分股两线红数 ÷ 有 RPS 数据的成分股数；
            个股两线红按 rps_10/20/50/120/250 计（与 /stocks「二线红」一致）
          </div>
          <div className="mt-0.5 text-gray-400">
            排名变化 = 当日名次 vs 昨日 / 5 个交易日前 / 10 个交易日前（在当日全部两线红板块里排名，↑ 上升、↓ 下降、新 = 当时不在榜）
          </div>
        </div>

        {isFetching && !items.length ? (
          <div className="py-16 text-center">
            <Spin />
          </div>
        ) : items.length ? (
          <Table
            dataSource={items}
            columns={columns}
            rowKey="code"
            size="small"
            pagination={false}
            scroll={{ x: 880 }}
          />
        ) : (
          <Empty description="当日没有两线红板块" />
        )}
      </Card>
    </div>
  )
}

export default StrongSectorPage
