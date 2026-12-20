import React, { useState, useCallback } from 'react'
import { Table, Input, Button, Space, Tag, message, Select, Tooltip } from 'antd'
import { PlusOutlined, AlertOutlined, StarFilled, TagsOutlined } from '@ant-design/icons'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from './hooks/useQuery'
import { watchlistApi } from './api/watchlistApi'
import { useListQueryState, useScrollRestore } from './hooks/useListQueryState'
import Stage2Cell from './Stage2Cell'
import WatchlistMarkCell from './WatchlistMarkCell'
import MarkWizardModal from './components/watchlist/MarkWizardModal'

function WatchlistPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const { searchParams, page, pageSize, sortBy, sortOrder, setParam, onTableChange, pagination } =
    useListQueryState({ defaultPageSize: 50 })
  const queryClient = useQueryClient()
  const [addCode, setAddCode] = useState('')
  const [adding, setAdding] = useState(false)
  const [markWizardOpen, setMarkWizardOpen] = useState(false)

  const keyword = searchParams.get('keyword') || ''
  const rpsRed = searchParams.get('rpsRed') || undefined
  const tdxStatus = searchParams.get('tdxStatus') || undefined


  const { data = [], isFetching } = useQuery({
    queryKey: ['watchlist', keyword, rpsRed, tdxStatus, sortBy, sortOrder],
    queryFn: () => {
      const params = {}
      if (keyword) params.keyword = keyword
      if (rpsRed) params.rps_red = rpsRed
      if (tdxStatus) params.tdx_status = tdxStatus
      if (sortBy) { params.sort_by = sortBy; params.sort_order = sortOrder }
      return watchlistApi.getList(params).then(r => r.data || [])
    },
  })

  // 从详情页返回时回到原来的滚动位置
  useScrollRestore(location.pathname + location.search, !isFetching && data.length > 0)

  const handleAdd = async () => {
    const code = addCode.trim()
    if (!code) return
    if (adding) return
    setAdding(true)
    try {
      await watchlistApi.add(code)
      message.success(`已添加 ${code}`)
      setAddCode('')
      queryClient.invalidateQueries({ queryKey: ['watchlist'] })
    } catch (e) {
      message.error(e?.response?.data?.detail || '添加失败')
    } finally {
      setAdding(false)
    }
  }

  const handleDelete = async (code) => {
    try {
      await watchlistApi.remove(code)
      message.success(`已删除 ${code}`)
      queryClient.invalidateQueries({ queryKey: ['watchlist'] })
    } catch (e) {
      message.error(e?.response?.data?.detail || '删除失败')
    }
  }

  const [checking, setChecking] = useState(false)
  const handleCheckAlerts = async () => {
    if (checking) return
    setChecking(true)
    try {
      const res = await watchlistApi.checkAlerts()
      const n = res?.new_alerts || 0
      message.success(n > 0 ? `预警检查完成，新增 ${n} 条预警` : '预警检查完成，无新增预警')
      queryClient.invalidateQueries({ queryKey: ['watchlist'] })
    } catch (e) {
      message.error(e?.response?.data?.detail || '预警检查失败')
    } finally {
      setChecking(false)
    }
  }

  const STATUS_COLORS = { '红': '#ef5350', '绿': '#22c55e', '蓝': '#3b82f6' }

  const renderChange = (value) => {
    if (value == null) return '-'
    const color = value >= 0 ? 'text-red-500' : 'text-green-500'
    return <span className={`font-mono ${color}`}>{value >= 0 ? '+' : ''}{value.toFixed(2)}%</span>
  }

  const renderRps = (v) => v != null
    ? <span className={`font-mono ${v >= 90 ? 'text-red-500 font-bold' : v >= 80 ? 'text-orange-500' : v <= 20 ? 'text-green-500' : ''}`}>{v}</span>
    : '-'

  const renderStatus = (text) => {
    if (!text) return '-'
    // 解析 "日红周绿月蓝" 格式（月为可选，兼容历史数据 "日红周绿"）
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
    { title: '代码', dataIndex: 'code', key: 'code', width: 80,
      render: (v) => <span className="font-mono text-gray-500">{v}</span> },
    { title: '状态', key: 'tdx_status', width: 150,
      render: (_, r) => renderStatus(r.tdx_status) },
    { title: '标记', dataIndex: 'mark', key: 'mark', width: 150, sorter: true,
      render: (v, r) => <WatchlistMarkCell code={r.code} mark={v} /> },
    { title: '名称', dataIndex: 'name', key: 'name', width: 200,
      render: (v, r) => (
        <span className="font-medium text-blue-600 hover:text-blue-800 cursor-pointer"
          onClick={() => navigate(`/search?${r.type === 'etf' ? 'etf' : r.type === 'sector' ? 'sector' : 'code'}=${r.code}&name=${encodeURIComponent(v)}`)}>
          {v}
        </span>
      ) },
    { title: '最新价', dataIndex: 'close', key: 'close', width: 100, sorter: true,
      render: (v) => v != null ? <span className="font-mono">{v.toFixed(3)}</span> : '-' },
    { title: '日涨幅', dataIndex: 'change_pct', key: 'change_pct', width: 100, sorter: true, render: renderChange },
    { title: '5日涨幅', dataIndex: 'chg_5d', key: 'chg_5d', width: 100, sorter: true, render: renderChange },
    // { title: '10日涨幅', dataIndex: 'chg_10d', key: 'chg_10d', width: 100, sorter: true, render: renderChange },
    { title: '50日涨幅', dataIndex: 'chg_50d', key: 'chg_50d', width: 100, sorter: true, render: renderChange },
    { title: 'RPS10', dataIndex: 'rps_10', key: 'rps_10', width: 80, sorter: true, render: renderRps },
    { title: 'RPS50', dataIndex: 'rps_50', key: 'rps_50', width: 80, sorter: true, render: renderRps },
    { title: 'RPS120', dataIndex: 'rps_120', key: 'rps_120', width: 80, sorter: true, render: renderRps },
    { title: '二阶段', dataIndex: 'is_stage2', key: 'is_stage2', width: 80,
      render: (v, r) => <Stage2Cell isStage2={v} detail={r.stage2_detail} /> },
    { title: '操作', key: 'action', width: 80,
      render: (_, r) => (
        <Button size="small" danger type="link" onClick={() => handleDelete(r.code)}>删除</Button>
      ) },
  ]


  return (
    <div>
      <div className="flex items-center justify-between mb-4 flex-wrap gap-2">
        <div className="flex items-center space-x-3">
          <h2 className="text-lg font-bold flex items-center"><StarFilled className="text-yellow-500 mr-1.5" />重点关注</h2>
          <Tag color="blue" className="text-xs">{data.length} 只</Tag>
        </div>
        <Space wrap>
          <Input.Search
            placeholder="输入代码(个股/ETF/板块)"
            style={{ width: 220 }}
            value={addCode}
            onChange={(e) => setAddCode(e.target.value)}
            onSearch={handleAdd}
            loading={adding}
            enterButton={<PlusOutlined />}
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
            ]}
          />
          <Select
            placeholder="状态筛选"
            allowClear
            style={{ width: 110 }}
            value={tdxStatus}
            onChange={(v) => setParam('tdxStatus', v, { resetPage: true })}
            options={[
              { value: '红', label: <span style={{ color: '#ef5350' }}>红</span> },
              { value: '绿', label: <span style={{ color: '#22c55e' }}>绿</span> },
              { value: '蓝', label: <span style={{ color: '#3b82f6' }}>蓝</span> },
            ]}
          />
          <Tooltip title="把未标记的标的整理成提示词，交给 DeepSeek 生成标记后再导入 JSON">
            <Button icon={<TagsOutlined />} onClick={() => setMarkWizardOpen(true)}>标记助手</Button>
          </Tooltip>
          <Button icon={<AlertOutlined />} onClick={() => navigate('/watchlist/alerts')}>预警记录</Button>
          <Tooltip
            placement="bottomRight"
            title={(
              <div className="text-xs leading-5">
                <div>· 跌破 10/20/50 日均线（缩量，首次跌破）—— 仅周线红或月线红时提醒</div>
                <div>· 击穿 ENE 下轨 —— 不限状态</div>
                <div>· 首次周线转红 —— 前一交易日不是红、当日变红</div>
                <div>· 首次周线转绿 —— 前一交易日不是绿、当日变绿</div>
                <div>· 首次月线转绿 —— 前一交易日不是绿、当日变绿</div>
                <div>· 首次月线转红 —— 前一交易日不是红、当日变红</div>
              </div>
            )}
          >
            <Button type="primary" icon={<AlertOutlined />} loading={checking} onClick={handleCheckAlerts}>预警检查</Button>
          </Tooltip>
        </Space>
      </div>

      <Table dataSource={data} columns={columns} rowKey="code" loading={isFetching}
        onChange={onTableChange}
        pagination={{ ...pagination, showTotal: (t) => `共 ${t} 只` }}
        size="small" className="bg-white rounded-lg shadow-sm" />

      <MarkWizardModal
        open={markWizardOpen}
        items={data}
        onClose={() => setMarkWizardOpen(false)}
      />
    </div>
  )
}

export default WatchlistPage
