import React, { useEffect, useMemo, useState } from 'react'
import {
  Drawer, Spin, Alert, Tag, Table, Tabs, Button, Empty, message, Tooltip, Switch, Space,
  Popconfirm,
} from 'antd'
import { ReloadOutlined, LeftOutlined, RightOutlined, QuestionCircleOutlined } from '@ant-design/icons'
import PositionKlineChart from './PositionKlineChart'
import { positionApi } from '../../api'
import {
  ACTION_META, MTR_META, fmtPrice, fmtMoney, fmtPct, fmtDate, assetLabel, pnlStyle,
  fmtHoldingSpan, GRADE_META, PROCESS_META,
} from './utils'

/** 每日风控轨迹表 */
function TrajectoryTable({ rows, dec }) {
  const columns = [
    { title: '日期', dataIndex: 'date', key: 'date', width: 100, fixed: 'left' },
    { title: '收盘', dataIndex: 'close', key: 'close', width: 82, render: (v) => <span className="font-mono">{fmtPrice(v, dec)}</span> },
    { title: '最高', dataIndex: 'high', key: 'high', width: 82, render: (v) => <span className="font-mono text-gray-500">{fmtPrice(v, dec)}</span> },
    { title: '买入以来最高', dataIndex: 'highest_since_entry', key: 'hse', width: 110, render: (v) => <span className="font-mono">{fmtPrice(v, dec)}</span> },
    { title: 'ATR', dataIndex: 'atr', key: 'atr', width: 76, render: (v) => <span className="font-mono">{fmtPrice(v, dec)}</span> },
    { title: '止损价', dataIndex: 'current_stop_loss_price', key: 'stop', width: 88,
      render: (v, r) => (
        <span className="font-mono" style={{ color: r.stop_raised ? '#ef5350' : '#9ca3af', fontWeight: r.stop_raised ? 600 : 400 }}>
          {fmtPrice(v, dec)}
        </span>
      ) },
    { title: 'MTR', dataIndex: 'mtr', key: 'mtr', width: 76, render: (v) => <span className="font-mono">{fmtPrice(v, dec)}</span> },
    { title: 'MTR阈值', dataIndex: 'mtr_threshold', key: 'mtrt', width: 88, render: (v) => <span className="font-mono text-gray-500">{fmtPrice(v, dec)}</span> },
    { title: '过滤状态', dataIndex: 'mtr_filter_status', key: 'mtrs', width: 96,
      render: (v) => {
        const m = MTR_META[v]
        return m ? <Tag color={m.color}>{m.label}</Tag> : '-'
      } },
    { title: '动作', dataIndex: 'action', key: 'action', width: 100,
      render: (v) => {
        const m = ACTION_META[v] || { color: 'default', label: v || '-' }
        return <Tag color={m.color}>{m.label}</Tag>
      } },
    { title: '浮盈', dataIndex: 'unrealized_pnl', key: 'upnl', width: 100,
      render: (v) => <span className="font-mono" style={pnlStyle(v)}>{fmtMoney(v)}</span> },
  ]
  return (
    <Table
      dataSource={[...rows].reverse()}
      columns={columns}
      rowKey="trade_date"
      size="small"
      pagination={{ pageSize: 30, showSizeChanger: false, size: 'small' }}
      scroll={{ x: 1000 }}
    />
  )
}

/** 卖出记录表（分批卖出明细） */
function SellRecordsTable({ sells, dec, onRevoke, revokingId }) {
  const columns = [
    { title: '卖出日', dataIndex: 'sell_date', key: 'd', width: 108, render: fmtDate },
    { title: '卖出价', dataIndex: 'sell_price', key: 'p', width: 90,
      render: (v) => <span className="font-mono">{fmtPrice(v, dec)}</span> },
    { title: '股数', dataIndex: 'shares', key: 's', width: 90,
      render: (v) => <span className="font-mono">{v?.toLocaleString()}</span> },
    { title: '本笔盈亏', dataIndex: 'realized_pnl', key: 'pnl', width: 116,
      render: (v) => <span className="font-mono" style={pnlStyle(v)}>{fmtMoney(v)}</span> },
    { title: '收益率', dataIndex: 'return_ratio', key: 'r', width: 92,
      render: (v) => <span className="font-mono" style={pnlStyle(v)}>{fmtPct(v)}</span> },
    { title: '理由', dataIndex: 'reason', key: 'reason', width: 100,
      render: (v, r) => {
        const color = v === 'stop_loss' ? 'red' : v === 'take_profit' ? 'green' : 'default'
        return <Tag color={color}>{r.reason_label || v}</Tag>
      } },
    { title: '备注', dataIndex: 'note', key: 'note', render: (v) => v || <span className="text-gray-300">-</span> },
    {
      title: '操作', key: 'op', width: 90, fixed: 'right',
      render: (_, r) => (
        <Popconfirm
          title="撤回这笔卖出？"
          description="会回滚现金、恢复持仓并重算已实现盈亏"
          okText="撤回"
          okButtonProps={{ danger: true }}
          cancelText="取消"
          onConfirm={() => onRevoke?.(r)}
        >
          <Button size="small" type="link" danger loading={revokingId === r.sell_id}>
            撤回
          </Button>
        </Popconfirm>
      ),
    },
  ]
  const total = (sells || []).reduce((a, x) => a + (x.realized_pnl || 0), 0)
  const shares = (sells || []).reduce((a, x) => a + (x.shares || 0), 0)
  return (
    <div>
      <div className="mb-1 text-xs text-gray-500">
        共 <b>{sells.length}</b> 笔卖出，合计 <b>{shares.toLocaleString()}</b> 股，
        累计已实现 <b style={pnlStyle(total)}>{fmtMoney(total)}</b>
      </div>
      <Table
        dataSource={sells}
        columns={columns}
        rowKey={(r) => r.sell_id || r.sell_date}
        size="small"
        pagination={false}
        scroll={{ x: 880 }}
      />
    </div>
  )
}

// ==================== 顶部概览 ====================

/** 键值 chip：灰度标签 + 等宽数值，成组排列时比 bordered Descriptions 更紧凑 */
function Chip({ label, hint, children }) {
  return (
    <span className="inline-flex items-baseline gap-1 text-[11.5px] whitespace-nowrap">
      <span className="text-gray-400">{label}</span>
      <span className="text-gray-800 font-mono">{children}</span>
      {hint && (
        <Tooltip title={hint}>
          <QuestionCircleOutlined className="text-gray-300 cursor-help" style={{ fontSize: 10 }} />
        </Tooltip>
      )}
    </span>
  )
}

/**
 * 持仓顶部概览：一屏看清「现在赚多少 / 跌到止损亏多少 / 离止损止盈还有多远」。
 * 价格阶梯沿用建仓弹窗里那套（用户已认可）：止损—成本—止盈色带 + 现价标记。
 */
function PositionHeadline({ pos, dec }) {
  const isOpen = pos.status !== 'CLOSED'
  const buy = Number(pos.buy_price_adj) || 0
  const stop = Number(pos.current_stop_loss_price) || 0
  const initStop = Number(pos.initial_stop_loss_price_adj) || 0
  const tp = Number(pos.take_profit_reference_price_adj) || 0
  const now = Number(pos.current_price) || 0
  const shares = Number(pos.remaining_shares) || 0
  const exitPrice = Number(pos.avg_sell_price ?? pos.sell_price) || 0

  const mainPnl = isOpen ? (Number(pos.unrealized_pnl) || 0) : (Number(pos.realized_pnl) || 0)
  const mainPct = isOpen ? pos.unrealized_return_ratio : (pos.realized_pnl_ratio ?? pos.return_ratio)
  // 跌到当前止损时的盈亏：<0 亏损，>0 说明止损已高于成本、锁住了利润
  const atStop = shares * (stop - buy)

  const span = tp - stop
  const pctOf = (v) => (span > 0 ? Math.min(100, Math.max(0, ((v - stop) / span) * 100)) : 50)
  const pBuy = pctOf(buy)
  const markerVal = isOpen ? now : exitPrice
  const pMarker = pctOf(markerVal)
  const overTp = isOpen && tp > 0 && now > tp
  const distStop = now > 0 && stop > 0 ? ((now - stop) / now) * 100 : null
  const distTp = now > 0 && tp > 0 ? ((tp - now) / now) * 100 : null

  return (
    <div className="mb-2 rounded-lg border border-gray-200 bg-white px-3 py-2">
      {/* 一行三列：主盈亏 | 价格阶梯（横向撑满，不再单独占一整行）| 止损敞口 */}
      <div className="flex items-center gap-4">
        <div className="shrink-0">
          <div className="text-[11px] leading-none text-gray-400">{isOpen ? '浮动盈亏' : '已实现盈亏'}</div>
          <div className="mt-1 flex items-baseline gap-2">
            <span className="font-mono text-[21px] font-bold leading-none" style={pnlStyle(mainPnl)}>
              {fmtMoney(mainPnl)}
            </span>
            <span className="font-mono text-[12.5px]" style={pnlStyle(mainPct)}>{fmtPct(mainPct)}</span>
            {(pos.current_rr != null || pos.gain_r != null) && (
              <span className="ml-1 flex items-baseline gap-2 text-[11px] text-gray-500">
                {pos.current_rr != null && (
                  <span>潜在R倍数 <b className="font-mono text-gray-700">{Number(pos.current_rr).toFixed(2)}</b></span>
                )}
                {pos.reward_risk_ratio != null && (
                  <span>预计盈亏比率 <b className="font-mono text-gray-700">{Number(pos.reward_risk_ratio).toFixed(2)}</b>
                    {pos.breakeven_win_rate != null && (
                      <span className="ml-1 text-gray-400">需成功率 ≥ {Math.round(pos.breakeven_win_rate)}%</span>
                    )}
                  </span>
                )}
                {pos.gain_r != null && (
                  <span>{isOpen ? '浮盈' : '实现'} <b className="font-mono" style={pnlStyle(pos.gain_r)}>
                    {Number(pos.gain_r) > 0 ? '+' : ''}{Number(pos.gain_r).toFixed(2)}R</b></span>
                )}
              </span>
            )}
            {isOpen && stop > 0 && now > 0 && stop >= now && (
              <Tooltip title={`现价 ${fmtPrice(now, dec)} 已不高于当前止损 ${fmtPrice(stop, dec)}，止损已破，请按止损纪律处理。`}>
                <Tag className="!mr-0 !ml-1" color="red">已破止损</Tag>
              </Tooltip>
            )}
          </div>
        </div>

        {span > 0 ? (
          <div className="min-w-[240px] flex-1">
            {/* 止损 — 成本 — 止盈 刻度 */}
            <div className="relative h-[13px] font-mono text-[10.5px] leading-none whitespace-nowrap">
              <span className="absolute left-0" style={{ color: '#26a69a' }}>止损 {fmtPrice(stop, dec)}</span>
              <span className="absolute" style={{ left: `${Math.min(84, Math.max(16, pBuy))}%`, transform: 'translateX(-50%)', color: '#6b7280' }}>
                成本 {fmtPrice(buy, dec)}
              </span>
              <span className="absolute right-0" style={{ color: '#ef5350' }}>止盈 {fmtPrice(tp, dec)}</span>
            </div>
            {/* 色带 + 现价标记 */}
            <div className="relative h-1.5">
              <div className="absolute left-0 top-0 h-full rounded-l-full" style={{ width: `${pBuy}%`, background: '#26a69a' }} />
              <div className="absolute top-0 h-full rounded-r-full" style={{ left: `${pBuy}%`, width: `${100 - pBuy}%`, background: '#ef5350' }} />
              <Tooltip title={`${isOpen ? '现价' : '卖出价'} ${fmtPrice(markerVal, dec)}`}>
                <div className="absolute w-[2.5px] rounded bg-gray-900 shadow"
                  style={{ left: `${pMarker}%`, top: -2.5, height: 11, transform: 'translateX(-1px)' }} />
              </Tooltip>
            </div>
            {/* 现价 + 距止损/距止盈（清仓后不重复显示卖出价，右侧已有卖出均价） */}
            {isOpen && (
              <div className="mt-0.5 flex items-center justify-between font-mono text-[10.5px] leading-none">
                <span className="text-gray-500">
                  现价 {fmtPrice(markerVal, dec)}
                  {overTp && <span className="ml-1 text-[#ef5350]">已突破止盈参考</span>}
                </span>
                <span className="flex items-center gap-2.5 text-gray-400">
                  {distStop != null && <span>距止损 {distStop > 0 ? '+' : ''}{distStop.toFixed(1)}%</span>}
                  {distTp != null && <span>距止盈 {distTp > 0 ? '+' : ''}{distTp.toFixed(1)}%</span>}
                </span>
              </div>
            )}
          </div>
        ) : (
          <div className="flex-1" />
        )}

        <div className="shrink-0 text-right">
          {isOpen ? (
            <>
              <div className="text-[11px] leading-none text-gray-400">
                若跌到当前止损
                <Tooltip title="（当前止损 − 复权成本）× 剩余股数。结果为负是亏损；止损已高于成本时显示为锁住的利润。">
                  <QuestionCircleOutlined className="ml-1 text-gray-300 cursor-help" style={{ fontSize: 10 }} />
                </Tooltip>
              </div>
              <div className="mt-1 font-mono text-[15px] font-bold leading-none"
                style={{ color: atStop >= 0 ? '#ef5350' : '#26a69a' }}>
                {atStop >= 0 ? '锁盈 ' : ''}{fmtMoney(Math.abs(atStop))}
              </div>
            </>
          ) : (
            <>
              <div className="text-[11px] leading-none text-gray-400">卖出均价</div>
              <div className="mt-1 font-mono text-[15px] font-bold leading-none text-gray-800">
                {fmtPrice(exitPrice, dec)}
                {(pos.sell_count ?? 1) > 1 && <span className="text-[11px] font-normal text-gray-400 ml-1">分 {pos.sell_count} 笔</span>}
              </div>
            </>
          )}
        </div>
      </div>

      {/* 持仓要素 + 状态触发（合并为一排，用竖线分隔） */}
      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-0.5 rounded-md border border-gray-100 bg-gray-50/70 px-2.5 py-1">
        <Chip label="买入日">{fmtDate(pos.buy_date)}</Chip>
        <Chip label="买入价" hint={pos.adjust_ratio && Math.abs(pos.adjust_ratio - 1) > 1e-6 ? '持有期内发生除权，括号内为复权后成本' : null}>
          {fmtPrice(pos.buy_price, dec)}
          {pos.adjust_ratio && Math.abs(pos.adjust_ratio - 1) > 1e-6 && (
            <span className="text-gray-400 ml-1">（复权 {fmtPrice(buy, dec)}）</span>
          )}
        </Chip>
        <Chip label="持股" hint="括号内为建仓股数 / 已卖出股数">
          {((pos.remaining_shares ?? 0) > 0 ? pos.remaining_shares : (pos.buy_shares ?? 0)).toLocaleString()}
          {(pos.sold_shares ?? 0) > 0 && (
            (pos.remaining_shares ?? 0) > 0
              ? <span className="text-gray-400 ml-1">/ {pos.buy_shares?.toLocaleString()}（已卖 {pos.sold_shares?.toLocaleString()}）</span>
              : <span className="text-gray-400 ml-1">（已全部卖出）</span>
          )}
        </Chip>
        <Chip label="持有">
          {pos.holding_calendar_days != null
            ? fmtHoldingSpan(pos.holding_calendar_days)
            : (pos.holding_days != null ? `${pos.holding_days} 天` : '-')}
        </Chip>
        <Chip label="ATR">{fmtPrice(pos.atr_current, dec)}</Chip>
        <Chip label="最高" hint="买入以来最高价（移动止损的计算基准；参数里可切换用收盘价或最高价）">
          {fmtPrice(pos.highest_since_entry, dec)}
        </Chip>
        <Chip label="MTR">{fmtPrice(pos.mtr_current, dec)}</Chip>
        <Chip label="初始止损">{fmtPrice(initStop, dec)}</Chip>
        {pos.dynamic_tp_price != null && (
          <Chip label="动态止盈线" hint="浮盈达设定档位后接管：收盘跌破该线即提示分批止盈/离场">
            <span style={{ color: '#a855f7' }}>{fmtPrice(pos.dynamic_tp_price, dec)}</span>
          </Chip>
        )}
        {isOpen && (pos.sold_shares ?? 0) > 0 && (
          <Chip label="累计已实现">
            <span style={pnlStyle(pos.realized_pnl)}>{fmtMoney(pos.realized_pnl)}</span>
            <span className="text-gray-400 ml-1">（{fmtPct(pos.realized_pnl_ratio)}）</span>
          </Chip>
        )}

        <span className="h-3.5 w-px shrink-0 bg-gray-200" aria-hidden="true" />

        {/* 状态与触发 */}
        <span className="inline-flex items-center gap-1 text-[11.5px] text-gray-400">
          动作
          {ACTION_META[pos.action]
            ? <Tag color={ACTION_META[pos.action].color} className="!mr-0">{pos.action}</Tag>
            : <span className="text-gray-800 font-mono">{pos.action || '-'}</span>}
        </span>
        <span className="inline-flex items-center gap-1 text-[11.5px] text-gray-400">
          止损触发
          {pos.stop_trigger_date ? (
            <>
              <Tag color="orange" className="!mr-0">{pos.stop_trigger_action || '止损'}</Tag>
              <span className="font-mono text-gray-800">{fmtDate(pos.stop_trigger_date)}</span>
              {pos.stop_trigger_count > 1 && <span className="text-gray-400">共 {pos.stop_trigger_count} 天</span>}
            </>
          ) : <span className="text-gray-800">未触发</span>}
        </span>
        <span className="inline-flex items-center gap-1 text-[11.5px] text-gray-400">
          止盈触发
          {pos.take_profit_hit_date ? (
            <>
              <span className="font-mono text-gray-800">{fmtDate(pos.take_profit_hit_date)}</span>
              {pos.take_profit_hit_count > 1 && <span className="text-gray-400">共 {pos.take_profit_hit_count} 天</span>}
            </>
          ) : <span className="text-gray-800">未触发</span>}
        </span>
        {MTR_META[pos.mtr_filter_status] && (
          <span className="inline-flex items-center gap-1 text-[11.5px] text-gray-400">
            MTR 过滤
            <Tag color={MTR_META[pos.mtr_filter_status].color} className="!mr-0">
              {MTR_META[pos.mtr_filter_status].label}
            </Tag>
          </span>
        )}
        {!isOpen && (
          <Chip label="卖出日">{fmtDate(pos.last_sell_date || pos.sell_date)}</Chip>
        )}
      </div>
    </div>
  )
}

/** 持仓详情抽屉：只画 K 线 + 持仓标注，下方挂每日轨迹表 */
export default function PositionDetailDrawer({ open, positionId, onClose, onChanged }) {
  const [loading, setLoading] = useState(false)
  const [traj, setTraj] = useState(null)
  const [refreshing, setRefreshing] = useState(false)
  const [showAtr, setShowAtr] = useState(false)   // ATR 通道开关
  const chartRef = React.useRef(null)             // 用于「前 / 后」平移
  const repeatRef = React.useRef({ delay: null, timer: null })

  // 平移 1 个交易日；按住不放时先等 300ms 再连续平移
  const stopShift = React.useCallback(() => {
    if (repeatRef.current.delay) { clearTimeout(repeatRef.current.delay); repeatRef.current.delay = null }
    if (repeatRef.current.timer) { clearInterval(repeatRef.current.timer); repeatRef.current.timer = null }
  }, [])

  const startShift = React.useCallback((dir) => {
    stopShift()
    chartRef.current?.shift(dir, 1)          // 点击立刻走一格
    repeatRef.current.delay = setTimeout(() => {
      repeatRef.current.timer = setInterval(() => {
        chartRef.current?.shift(dir, 1)      // 长按后每 60ms 一格
      }, 60)
    }, 300)
  }, [stopShift])

  // 组件卸载/弹窗关闭时清理定时器
  React.useEffect(() => stopShift, [stopShift])
  React.useEffect(() => { if (!open) stopShift() }, [open, stopShift])
  const [lastRecalcAt, setLastRecalcAt] = useState(null)
  const [activeTab, setActiveTab] = useState('chart')
  const [revokingId, setRevokingId] = useState(null)

  // 撤回一笔卖出
  const handleRevokeSell = async (rec) => {
    if (!positionId || !rec?.sell_id) return
    setRevokingId(rec.sell_id)
    try {
      const res = await positionApi.revokeSell(positionId, rec.sell_id)
      message.success(`已撤回 ${rec.sell_date} 的 ${rec.shares} 股卖出`)
      if (res?.warnings?.length) res.warnings.forEach((w) => message.warning(w, 6))
      onChanged?.(res)
      const t = await positionApi.getTrajectory(positionId)
      setTraj(t)
    } catch (e) {
      message.error(e?.response?.data?.detail?.message || e?.response?.data?.detail || '撤回失败')
    } finally {
      setRevokingId(null)
    }
  }

  const load = React.useCallback(async (pid) => {
    const res = await positionApi.getTrajectory(pid)
    setTraj(res)
    return res
  }, [])

  useEffect(() => {
    if (!open || !positionId) return
    let cancelled = false
    setLoading(true)
    setTraj(null)
    load(positionId)
      .catch((e) => {
        if (!cancelled) {
          message.error(e?.response?.data?.detail?.message || e?.response?.data?.detail || '加载持仓详情失败')
        }
      })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [open, positionId, load])

  const handleRefresh = async () => {
    setRefreshing(true)
    try {
      const res = await positionApi.refreshOne(positionId)
      const synced = res?.data_report?.synced || []
      const daily = res?.chart?.daily || []
      const ups = daily.filter((d) => d.stop_raised).length
      const filtered = daily.filter((d) => d.stop_move_filtered).length
      const stop = res?.current_stop_loss_price
      const detail = `${daily.length} 天 · 止损上移 ${ups} 次`
        + (filtered ? ` · MTR 过滤 ${filtered} 次` : '')
        + (stop != null ? ` · 当前止损 ${stop}` : '')
        + (synced.length ? ` · 已补齐 ${synced.join('、')} 日线` : '')
      message.success({ content: `重算完成：${detail}`, duration: 6 })
      setLastRecalcAt(new Date())
      onChanged?.(res)
      const t = await positionApi.getTrajectory(positionId)
      setTraj(t)
    } catch (e) {
      message.error(e?.response?.data?.detail?.message || '刷新失败')
    } finally {
      setRefreshing(false)
    }
  }


  const pos = traj?.position
  const chart = traj?.chart
  const dec = pos?.price_dec ?? 2

  const priceLines = useMemo(() => {
    const base = chart?.price_lines || []
    if (!pos) return base
    return [
      {
        price: pos.buy_price_adj,
        color: '#9ca3af', lineStyle: 2, lineWidth: 1,
        title: `成本 ${fmtPrice(pos.buy_price_adj, dec)}`, axisLabelVisible: true,
      },
      ...base,
    ]
  }, [chart, pos, dec])

  const dailyStates = chart?.daily || []
  const title = pos ? `${pos.stock_name} ${pos.stock_code}` : '持仓详情'

  return (
    <Drawer
      title={
        <div className="flex items-center space-x-2">
          <span>{title}</span>
          {pos && <Tag color="blue">{assetLabel(pos.asset_type)}</Tag>}
          {pos && <Tag color={pos.status === 'OPEN' ? 'green' : 'default'}>{pos.status === 'OPEN' ? '活跃' : '已平仓'}</Tag>}
        </div>
      }
      open={open}
      onClose={onClose}
      width={Math.min(1500, typeof window !== 'undefined' ? window.innerWidth - 40 : 1280)}
      destroyOnClose
      styles={{ body: { paddingTop: 12 } }}
      extra={
        <Space size={8}>
          {lastRecalcAt && (
            <span className="text-[11px] text-gray-400">
              重算于 {lastRecalcAt.toLocaleTimeString('zh-CN', { hour12: false })}
            </span>
          )}
          <Button size="small" icon={<ReloadOutlined />} loading={refreshing} onClick={handleRefresh}>
            重算轨迹
          </Button>
        </Space>
      }
    >
      {loading && (
        <div className="py-16 text-center"><Spin tip="正在回算止损轨迹..." /></div>
      )}

      {!loading && !pos && <Empty description="暂无数据" />}

      {!loading && pos && (
        <>
          {pos.error && <Alert className="mb-2" type="error" showIcon message={`回算异常：${pos.error}`} />}

          {pos.action && pos.action !== '持仓' && pos.action !== '已平仓' && (
            <Alert
              className="mb-2"
              showIcon
              type={pos.action === '利润保护参考' ? 'warning' : 'error'}
              message={pos.action_suggestion}
            />
          )}

          <PositionHeadline pos={pos} dec={dec} />

          {/* 交易执行质量评分（Elder 交易日记载法） */}
          {pos.score && (pos.score.buy_score != null || pos.score.sell_score != null) && (() => {
            const sc = pos.score
            const gc = { A: 'green', B: 'blue', C: 'orange', D: 'red' }
            const pc = PROCESS_META[sc.process_label]
            return (
              <div className="mb-2 rounded-lg border border-gray-100 bg-gray-50/70 px-3 py-2">
                <div className="flex items-center justify-between mb-1.5">
                  <span className="text-[12px] font-medium text-gray-700 inline-flex items-center gap-1">
                    交易执行质量
                    <Tooltip title="参考《以交易为生》的交易日记载评分法：只评「过程」（是否按规则执行），结果好坏由实现 R 倍数独立展示。买入分与卖出分相互独立，不合成综合分。">
                      <QuestionCircleOutlined className="text-gray-400" style={{ fontSize: 11 }} />
                    </Tooltip>
                  </span>
                  <Space size={4}>
                    {sc.process_label && <Tag color={pc?.color || 'default'} className="!mr-0">{sc.process_label}</Tag>}
                    {sc.outcome_label && <Tag className="!mr-0">{sc.outcome_label}</Tag>}
                  </Space>
                </div>
                <div className="flex flex-wrap gap-x-7 gap-y-1 text-[12px] text-gray-600">
                  <span className="inline-flex items-center gap-1">
                    买入分
                    {sc.buy_score == null ? <span className="text-gray-300">未评</span> : (
                      <>
                        <b className="font-mono text-[13px]">{Number(sc.buy_score).toFixed(1)}</b>
                        <Tag color={gc[sc.buy_grade] || 'default'} className="!mr-0 !px-1">{sc.buy_grade}</Tag>
                      </>
                    )}
                  </span>
                  <span className="inline-flex items-center gap-1">
                    卖出分
                    {sc.sell_score == null ? <span className="text-gray-300">未评</span> : (
                      <>
                        <b className="font-mono text-[13px]">{Number(sc.sell_score).toFixed(1)}</b>
                        <Tag color={gc[sc.sell_grade] || 'default'} className="!mr-0 !px-1">{sc.sell_grade}</Tag>
                      </>
                    )}
                  </span>
                  {sc.realized_r != null && (
                    <span>实现 <b className="font-mono" style={pnlStyle(sc.realized_r)}>{sc.realized_r > 0 ? '+' : ''}{Number(sc.realized_r).toFixed(2)}R</b></span>
                  )}
                  {sc.max_favorable_r != null && (
                    <span className="text-gray-500">最大浮盈 {Number(sc.max_favorable_r).toFixed(2)}R</span>
                  )}
                  {sc.giveback_ratio != null && (
                    <span className="text-gray-500">回吐 {(Number(sc.giveback_ratio) * 100).toFixed(0)}%</span>
                  )}
                </div>
                {sc.buy_breakdown && Object.keys(sc.buy_breakdown).length > 0 && (
                  <div className="mt-1 text-[11px] text-gray-500">
                    买入构成：
                    {Object.entries(sc.buy_breakdown).map(([k, v], i) => (
                      <span key={k}>{i > 0 ? ' · ' : ''}{k} {Number(v).toFixed(0)}</span>
                    ))}
                  </div>
                )}
                {sc.sell_breakdown && Object.keys(sc.sell_breakdown).length > 0 && (
                  <div className="mt-0.5 text-[11px] text-gray-500">
                    卖出构成：
                    {Object.entries(sc.sell_breakdown).map(([k, v], i) => (
                      <span key={k}>{i > 0 ? ' · ' : ''}{k} {Number(v).toFixed(0)}</span>
                    ))}
                  </div>
                )}
                {((sc.buy_reasons || []).length > 0 || (sc.sell_reasons || []).length > 0) && (
                  <div className="mt-1 text-[11px] text-gray-500 leading-5">
                    {(sc.buy_reasons || []).length > 0 && <div>买入理由：{sc.buy_reasons.join('；')}</div>}
                    {(sc.sell_reasons || []).length > 0 && <div>卖出理由：{sc.sell_reasons.join('；')}</div>}
                  </div>
                )}
                {((sc.buy_missing || []).length > 0 || (sc.sell_missing || []).length > 0) && (
                  <div className="mt-0.5 text-[11px] text-amber-600">
                    数据缺失（已从分母剔除）：{[...(sc.buy_missing || []), ...(sc.sell_missing || [])].join('、')}
                  </div>
                )}
              </div>
            )
          })()}

          {/* 标注图例 */}
          <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[11px] text-gray-500 mb-1.5">
            <span><span style={{ color: '#ef5350' }}>▲</span> 买入点</span>
            <span><span style={{ color: '#26a69a' }}>▼</span> 实际卖出点</span>
            <span><span style={{ color: '#f59e0b' }}>●</span> 止损触发点（硬性风控）</span>
            <span><span style={{ color: '#22c55e' }}>●</span> 止盈参考触发点</span>
            <span className="hidden md:inline"><span style={{ color: '#38bdf8' }}>╌╌</span> ATR 通道（收盘价 ± {traj?.params?.k_initial ?? 2.0}×ATR）</span>
            <span><span style={{ color: '#f59e0b' }}>▁▂▃</span> 止损阶梯线（逐日上移）</span>
            {(chart?.dynamic_tp_series || []).length > 0 && (
              <span><span style={{ color: '#a855f7' }}>▁▂▃</span> 动态止盈线（浮盈达标后接管离场）</span>
            )}
            <span><span style={{ color: '#9ca3af' }}>╌╌</span> 成本价</span>
            <span><span style={{ color: '#9ca3af' }}>┈┈</span> 初始止损</span>
            <span><span style={{ color: '#ef5350' }}>╌╌</span> 当前止损</span>
            <span><span style={{ color: '#22c55e' }}>╌╌</span> 止盈参考</span>
            <span className="text-gray-400 hidden md:inline">
              左右按钮逐日平移（可长按连发）· 已禁止缩放 · 最新交易日固定在最右侧
            </span>
            <span className="flex items-center gap-1.5 ml-auto pl-2 pr-1 py-0.5 rounded"
              style={{ background: showAtr ? 'rgba(56,189,248,0.12)' : 'transparent' }}>
              <Switch size="small" checked={showAtr} onChange={setShowAtr} />
              <span style={{ color: showAtr ? '#0284c7' : '#9ca3af', fontWeight: showAtr ? 600 : 400 }}>
                ATR 通道
              </span>
            </span>
          </div>

          <Tabs
            activeKey={activeTab}
            onChange={setActiveTab}
            size="small"
            items={[
              {
                key: 'chart',
                label: 'K线标注',
                children: (traj?.bars || []).length ? (
                  <div className="relative">
                    <Button
                      size="small"
                      shape="circle"
                      icon={<LeftOutlined />}
                      title="往前平移 1 个交易日（长按连续）"
                      onMouseDown={() => startShift(-1)}
                      onMouseUp={stopShift}
                      onMouseLeave={stopShift}
                      onTouchStart={(e) => { e.preventDefault(); startShift(-1) }}
                      onTouchEnd={stopShift}
                      onTouchCancel={stopShift}
                      className="!absolute !left-2 !top-1/2 !-translate-y-1/2 !z-20 opacity-60 hover:opacity-100 select-none"
                    />
                    <Button
                      size="small"
                      shape="circle"
                      icon={<RightOutlined />}
                      title="往后平移 1 个交易日（长按连续）"
                      onMouseDown={() => startShift(1)}
                      onMouseUp={stopShift}
                      onMouseLeave={stopShift}
                      onTouchStart={(e) => { e.preventDefault(); startShift(1) }}
                      onTouchEnd={stopShift}
                      onTouchCancel={stopShift}
                      className="!absolute !right-16 !top-1/2 !-translate-y-1/2 !z-20 opacity-60 hover:opacity-100 select-none"
                    />
                    <PositionKlineChart
                      ref={chartRef}
                      bars={traj.bars}
                      daily={dailyStates}
                      markers={chart?.markers || []}
                      priceLines={priceLines}
                      atrSeries={traj?.atr_series || []}
                      dynamicTpSeries={chart?.dynamic_tp_series || []}
                      atrBandK={traj?.params?.k_initial ?? 2.0}
                      buyDate={pos.buy_date}
                      priceDec={dec}
                      atrPeriod={traj?.params?.atr_period ?? 14}
                      showAtr={showAtr}
                      height={typeof window !== 'undefined' && window.innerWidth < 768 ? 440 : 620}
                    />
                  </div>
                ) : <Empty description="暂无日线数据" />,
              },
              {
                key: 'daily',
                label: `每日轨迹（${dailyStates.length} 天）`,
                children: <TrajectoryTable rows={dailyStates} dec={dec} />,
              },
              ...((pos.sells && pos.sells.length) ? [{
                key: 'sells',
                label: `卖出记录（${pos.sells.length} 笔）`,
                children: (
                  <SellRecordsTable
                    sells={pos.sells}
                    dec={dec}
                    onRevoke={handleRevokeSell}
                    revokingId={revokingId}
                  />
                ),
              }] : []),
            ]}
          />
        </>
      )}
    </Drawer>
  )
}
