import React, { useState, useEffect } from 'react'
import { Spin, Table, Tooltip } from 'antd'
import { Link } from 'react-router-dom'
import { marketReviewApi } from '../api'

function MarketOverview({ date }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  useEffect(() => {
    loadData()
  }, [date])

  const loadData = async () => {
    setLoading(true)
    setError(null)
    try {
      const res = await marketReviewApi.getOverview(date)
      setData(res)
    } catch (e) {
      console.error('加载市场概览失败:', e)
      setError(e.response?.data?.detail || '加载失败')
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    return (
      <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-12 flex flex-col items-center justify-center">
        <Spin size="large" />
        <p className="mt-4 text-sm text-gray-500 font-medium">加载市场数据...</p>
      </div>
    )
  }

  if (error) {
    return (
      <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-8 text-center">
        <p className="text-red-500 text-sm">{error}</p>
      </div>
    )
  }

  if (!data || !data.indices || data.indices.length === 0) return null

  const { indices, trade_date } = data

  const formatDate = (d) => {
    if (!d || d.length !== 8) return d
    return `${d.slice(0,4)}-${d.slice(4,6)}-${d.slice(6,8)}`
  }

  const STATUS_COLORS = { '红': '#ef5350', '绿': '#22c55e', '蓝': '#3b82f6' }

  // 市场难度配色：红=简单/好，绿=困难/差（与 A 股红涨绿跌一致）
  const DIFFICULTY_COLOR = {
    easy: '#dc2626',
    normal: '#2563eb',
    hard: '#16a34a',
    hell: '#15803d',
    unknown: '#6b7280',
  }
  // 指数成交量单位是「手」（1 手 = 100 股）
  const formatVolume = (v) => {
    const n = Number(v) || 0
    if (n >= 1e8) return `${(n / 1e8).toFixed(2)} 亿手`
    if (n >= 1e4) return `${(n / 1e4).toFixed(0)} 万手`
    return n > 0 ? `${Math.round(n)} 手` : '-'
  }

  const renderStatus = (text) => {
    if (!text) return '-'
    // 兼容两种历史格式：日X周X（旧数据） 与 日X周X月X（新数据）
    const parts = text.match(/日([红绿蓝])周([红绿蓝])(?:月([红绿蓝]))?/)
    if (!parts) return <span>{text}</span>
    return (
      <span>
        <span style={{ color: STATUS_COLORS[parts[1]] }}>日{parts[1]}</span>
        <span style={{ color: STATUS_COLORS[parts[2]] }}>周{parts[2]}</span>
        {parts[3] && <span style={{ color: STATUS_COLORS[parts[3]] }}>月{parts[3]}</span>}
      </span>
    )
  }

  const columns = [
    {
      title: '指数名称',
      dataIndex: 'name',
      key: 'name',
      width: 120,
      render: (v, record, idx) => (
        <Link
          to={`/search?index=${record.code}&name=${encodeURIComponent(v)}`}
          title={`查看 ${v} K 线`}
          className={`font-bold hover:underline ${idx === 0 ? 'text-indigo-600' : 'text-gray-900'}`}
        >
          {v}
        </Link>
      ),
    },
    {
      title: '代码',
      dataIndex: 'code',
      key: 'code',
      width: 60,
      render: (v) => <span className="font-mono text-gray-400 text-xs">{v}</span>,
    },
    {
      title: '最新价',
      dataIndex: 'close',
      key: 'close',
      width: 100,
      align: 'center',
      render: (v) => <span className="font-mono font-bold text-gray-700">{v?.toFixed(2)}</span>,
    },
    {
      title: '涨跌幅',
      dataIndex: 'pct_chg',
      key: 'pct_chg',
      width: 100,
      align: 'center',
      sorter: (a, b) => (a.pct_chg || 0) - (b.pct_chg || 0),
      render: (v) => (
        <span className={`font-mono font-bold ${v > 0 ? 'text-red-600' : v < 0 ? 'text-green-600' : 'text-gray-500'}`}>
          {v > 0 ? '+' : ''}{v?.toFixed(2)}%
        </span>
      ),
    },
    {
      title: '量能',
      dataIndex: 'volume_summary',
      key: 'volume',
      width: 96,
      align: 'center',
      sorter: (a, b) => (a.volume_summary?.volume || 0) - (b.volume_summary?.volume || 0),
      // 只给结论（放量/缩量），具体手数与均量放在悬停里。
      // 颜色跟 K 线阴阳走（阴线绿 / 阳线红），与图上柱子一致；没有 candle 时退回量能强弱色
      render: (v, record) => {
        if (!v || !v.volume) return <span className="text-xs text-gray-400">-</span>
        const tone = record.candle_tone || v.volume_tone
        const toneClass = tone === 'up' ? 'text-red-500'
          : tone === 'down' ? 'text-green-500'
          : 'text-gray-500'
        // 量能主口径是「较昨日」的环比，20 日均量只作辅助参考（用户 m14051）
        const chg = v.volume_chg_pct != null ? `较昨日 ${v.volume_chg_pct > 0 ? '+' : ''}${v.volume_chg_pct}%` : ''
        const ratio = v.volume_ratio_50d != null ? `50日均量 ${v.volume_ratio_50d.toFixed(2)}×` : ''
        const tip = [v.volume_label, chg, `成交量 ${formatVolume(v.volume)}`, ratio].filter(Boolean).join('｜')
        return (
          <Tooltip title={tip} placement="left">
            <span className={`text-xs font-medium ${toneClass}`}>{v.volume_label}</span>
          </Tooltip>
        )
      },
    },
    {
      title: '难度',
      dataIndex: 'market_difficulty',
      key: 'market_difficulty',
      width: 80,
      align: 'center',
      render: (v) => (v?.label
        ? (
          <span
            className="text-xs font-bold cursor-help"
            style={{ color: DIFFICULTY_COLOR[v.tone] || '#6b7280' }}
            title={`${v.label}：${v.desc}`}
          >
            {v.label}
          </span>
        )
        : '-'),
    },
    {
      title: '状态',
      dataIndex: 'tdx_status',
      key: 'tdx_status',
      width: 130,
      align: 'center',
      render: (v) => renderStatus(v),
    },
    {
      title: 'PE_TTM',
      dataIndex: 'pe_ttm',
      key: 'pe_ttm',
      width: 100,
      align: 'center',
      render: (v) => <span className="font-mono text-gray-500 text-xs">{v ? v.toFixed(2) : '-'}</span>,
    },
    {
      title: '点评',
      dataIndex: 'comment',
      key: 'comment',
      // 颜色跟 K 线阴阳走（阴线绿 / 阳线红），与图上柱子一致；没有 candle 时退回涨跌方向色。
      // 这里只陈述形态事实（如「大涨但高开低走收阴」），是否风险/见顶交给 AI 判断
      render: (v, record) => {
        const tone = record.candle_tone || record.comment_tone
        const toneClass = tone === 'up' ? 'text-red-500'
          : tone === 'down' ? 'text-green-500'
          : 'text-gray-500'
        return (
          <Tooltip title={record.comment_detail || ''} placement="left">
            <span className={`text-xs font-medium ${toneClass}`}>{v || '-'}</span>
          </Tooltip>
        )
      },
    },
  ]

  return (
    <div className="bg-white rounded-2xl shadow-sm border border-gray-100 overflow-hidden">
      {/* 标题栏 */}
      <div className="px-3 md:px-6 py-3 md:py-4 border-b border-gray-100 flex items-center justify-between">
        <div className="flex items-center space-x-2 md:space-x-3">
          <div className="w-1 h-4 md:h-5 bg-indigo-500 rounded-full"></div>
          <h2 className="text-sm md:text-base font-black text-gray-900 tracking-tight">主要大盘指数涨跌幅</h2>
        </div>
        <span className="text-[10px] md:text-xs text-gray-400 font-mono">{formatDate(trade_date)}</span>
      </div>

      {/* 指数表格 */}
      <div className="p-3 md:p-6">
        <Table
          dataSource={indices}
          columns={columns}
          rowKey="code"
          pagination={false}
          size="small"
          scroll={{ x: 880 }}
        />
      </div>
    </div>
  )
}

export default MarketOverview
