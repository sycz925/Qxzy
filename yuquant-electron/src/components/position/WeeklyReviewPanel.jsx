/**
 * 统计分析面板（/positions → 统计分析 Tab）
 *
 * 口径（与用户确认）：
 *   周期 = 自然周 / 自然月 / 自然年；胜率按「一笔完整清仓」判胜负（只用已平仓）；
 *   区间收益率含浮动盈亏；与账户绑定；自动点评并归档。
 */
import { useMemo, useState } from 'react'
import { useQuery } from '../../hooks/useQuery'
import { Row, Col, Table, Tag, Tooltip, Empty, Spin, Button, Space, Segmented, Alert as AntAlert } from 'antd'
import {
  LeftOutlined, RightOutlined, ReloadOutlined, QuestionCircleOutlined,
  CheckCircleOutlined, InfoCircleOutlined, WarningOutlined, CloseCircleOutlined,
} from '@ant-design/icons'

import { positionApi } from '../../api'
import {
  fmtMoney, fmtPct, fmtDate, fmtPrice, pnlStyle, textWidth,
  GRADE_META, PROCESS_META, REASON_META,
} from './utils'

// ==================== 小组件 ====================

const dash = (v) => v === null || v === undefined || v === '' || Number.isNaN(Number(v))

function StatBox({ title, value, sub, tone, hint }) {
  return (
    <div className="bg-white rounded-lg shadow-sm border border-gray-100 px-3 py-2.5 h-full">
      <div className="text-[11px] text-gray-500 flex items-center gap-1">
        {title}
        {hint && (
          <Tooltip title={hint}>
            <QuestionCircleOutlined className="text-gray-300 cursor-help" />
          </Tooltip>
        )}
      </div>
      <div className={`text-[19px] font-semibold leading-tight mt-0.5 ${tone || 'text-gray-800'}`}>{value}</div>
      {sub && <div className="text-[11px] text-gray-400 mt-0.5 truncate">{sub}</div>}
    </div>
  )
}

function GradeTag({ grade }) {
  if (!grade) return <span className="text-gray-300">-</span>
  const m = GRADE_META[grade] || { color: 'default', label: grade }
  return <Tag color={m.color} className="!mr-0">{grade}</Tag>
}

/** 分数 + 等级 + A/B/C/D 分布 */
function ScoreBlock({ label, score, dist, hint }) {
  const total = Object.values(dist || {}).reduce((a, b) => a + (b || 0), 0)
  const colors = { A: '#22c55e', B: '#3b82f6', C: '#f59e0b', D: '#ef4444' }
  return (
    <div className="h-full flex flex-col justify-between bg-white rounded-lg shadow-sm border border-gray-100 px-3.5 py-3">
      <div className="flex items-center justify-between">
        <div className="text-[12px] text-gray-500 flex items-center gap-1">
          {label}
          {hint && (
            <Tooltip title={hint}>
              <QuestionCircleOutlined className="text-gray-300 cursor-help" />
            </Tooltip>
          )}
        </div>
        <div className="text-[22px] font-semibold leading-none" style={{ color: dash(score) ? '#9ca3af' : score >= 70 ? '#22c55e' : score >= 55 ? '#f59e0b' : '#ef4444' }}>
          {dash(score) ? '-' : Number(score).toFixed(1)}
        </div>
      </div>
      <div className="mt-2 h-1.5 rounded-full bg-gray-100 overflow-hidden flex">
        {total > 0 && ['A', 'B', 'C', 'D'].map((g) => (
          dist[g] > 0 ? (
            <div key={g} style={{ width: `${(dist[g] / total) * 100}%`, background: colors[g] }} title={`${g}: ${dist[g]}`} />
          ) : null
        ))}
      </div>
      <div className="mt-1 flex items-center justify-between text-[11px] text-gray-400">
        {['A', 'B', 'C', 'D'].map((g) => (
          <span key={g}><span style={{ color: colors[g] }}>■</span> {g} {dist?.[g] ?? 0}</span>
        ))}
      </div>
    </div>
  )
}

/** 买入分(x) × 卖出分(y) 四象限散点 */
function Quadrant({ items, pass, onOpenDetail }) {
  const S = 250
  const PAD = 30
  const pos = (v) => PAD + (Math.max(0, Math.min(100, Number(v))) / 100) * (S - 2 * PAD)
  const dotColor = (q) => (q.buy_score >= pass && q.sell_score >= pass ? '#22c55e'
    : q.buy_score >= pass ? '#f59e0b'
      : q.sell_score >= pass ? '#3b82f6' : '#ef4444')

  if (!items.length) {
    return <div className="h-[226px] flex items-center justify-center text-[11.5px] text-gray-400 text-center px-2">期间没有同时具备买入分与卖出分的交易</div>
  }

  // 同分重叠的点做一点螺旋错位，保证每一个都悬停得到
  const seen = {}
  const pts = items.map((q) => {
    const key = `${Math.round(q.buy_score)}|${Math.round(q.sell_score)}`
    const n = seen[key] || 0
    seen[key] = n + 1
    const bx = pos(q.buy_score)
    const by = S - pos(q.sell_score)
    if (!n) return { ...q, px: bx, py: by }
    const ang = n * 2.399
    const rad = n > 6 ? 12 : 7
    return { ...q, px: bx + Math.cos(ang) * rad, py: by + Math.sin(ang) * rad }
  })

  const tip = (q) => (
    <div className="text-[12px] leading-[18px] tabular-nums">
      <div className="font-medium">
        {q.name}<span className="text-gray-400 ml-1">{q.code}</span>
      </div>
      <div>
        买入 <b>{q.buy_score?.toFixed?.(1) ?? q.buy_score}</b>
        <span className="ml-0.5" style={{ color: GRADE_META[q.buy_grade]?.color }}>{q.buy_grade}</span>
        <span className="mx-1.5 text-gray-500">·</span>
        卖出 <b>{q.sell_score?.toFixed?.(1) ?? q.sell_score}</b>
        <span className="ml-0.5" style={{ color: GRADE_META[q.sell_grade]?.color }}>{q.sell_grade}</span>
      </div>
      <div>
        实现 <b style={pnlStyle(q.realized_r)}>
          {q.realized_r == null ? '-' : `${q.realized_r > 0 ? '+' : ''}${q.realized_r.toFixed(2)}R`}</b>
        {q.process_label && <span className="ml-1.5 text-gray-300">{q.process_label}</span>}
      </div>
      {onOpenDetail && <div className="text-[10px] text-gray-400 mt-0.5">点击圆点查看详情</div>}
    </div>
  )

  return (
    <div className="w-full">
      <svg viewBox={`0 0 ${S} ${S}`} className="w-full max-w-[226px] mx-auto block">
        <rect x={PAD} y={PAD} width={pos(pass) - PAD} height={pos(pass) - PAD} fill="#fef2f2" />
        <rect x={PAD} y={pos(pass)} width={pos(pass) - PAD} height={S - PAD - pos(pass)} fill="#fefce8" />
        <rect x={pos(pass)} y={PAD} width={S - PAD - pos(pass)} height={pos(pass) - PAD} fill="#eff6ff" />
        <rect x={pos(pass)} y={pos(pass)} width={S - PAD - pos(pass)} height={S - PAD - pos(pass)} fill="#f0fdf4" />
        <line x1={pos(pass)} y1={PAD} x2={pos(pass)} y2={S - PAD} stroke="#d1d5db" strokeDasharray="4 3" />
        <line x1={PAD} y1={S - pos(pass)} x2={S - PAD} y2={S - pos(pass)} stroke="#d1d5db" strokeDasharray="4 3" />
        <line x1={PAD} y1={S - PAD} x2={S - PAD} y2={S - PAD} stroke="#9ca3af" />
        <line x1={PAD} y1={PAD} x2={PAD} y2={S - PAD} stroke="#9ca3af" />
        <text x={S / 2} y={S - 8} textAnchor="middle" fontSize="10" fill="#6b7280">买入分 →</text>
        <text x={10} y={S / 2} textAnchor="middle" fontSize="10" fill="#6b7280" transform={`rotate(-90 10 ${S / 2})`}>卖出分 →</text>
        <text x={PAD + 4} y={PAD + 12} fontSize="9" fill="#dc2626">双差</text>
        <text x={S - PAD - 4} y={PAD + 12} fontSize="9" fill="#2563eb" textAnchor="end">会买不会卖</text>
        <text x={PAD + 4} y={S - PAD - 6} fontSize="9" fill="#ca8a04">靠止损救命</text>
        <text x={S - PAD - 4} y={S - PAD - 6} fontSize="9" fill="#16a34a" textAnchor="end">双优</text>
        {pts.map((q) => (
          <Tooltip key={q.position_id} title={tip(q)} mouseEnterDelay={0.05}
            overlayStyle={{ maxWidth: 300 }}
            getPopupContainer={(node) => node.ownerDocument.body}>
            <g style={{ cursor: onOpenDetail ? 'pointer' : 'default' }}
              onClick={() => onOpenDetail && onOpenDetail(q.position_id)}>
              <circle cx={q.px} cy={q.py} r="5" fill={dotColor(q)} fillOpacity="0.85" stroke="#fff" strokeWidth="1.5" />
              {/* 放大命中区域，避免圆点太小不好悬停 */}
              <circle cx={q.px} cy={q.py} r="10" fill="transparent" />
            </g>
          </Tooltip>
        ))}
      </svg>
    </div>
  )
}

/** 收益曲线：纵轴为相对期初的累计收益率（%） */
function ReturnCurve({ points }) {
  const [hover, setHover] = useState(null)

  if (!points || points.length < 2) {
    return <div className="h-[150px] flex items-center justify-center text-[12px] text-gray-400">数据不足，无法绘制曲线</div>
  }
  const W = 720
  const H = 170
  const PAD_R = 12
  const PAD_Y = 16
  const n = points.length
  const rets = points.map((p) => Number(p.return_ratio) || 0)   // 小数，如 0.0202

  // 纵轴区间必须包含 0，这样零轴永远可见
  let lo = Math.min(0, ...rets)
  let hi = Math.max(0, ...rets)
  if (hi - lo < 1e-6) { hi += 0.005; lo -= 0.005 }
  const span = hi - lo
  const mid = lo + span / 2

  const fmtRet = (v) => `${v > 0 ? '+' : ''}${(v * 100).toFixed(2)}%`
  const ticks = [hi, mid, lo]
  const labelW = Math.max(...ticks.map((v) => textWidth(fmtRet(v))))
  const PAD_L = Math.ceil(labelW) + 12

  const x = (i) => PAD_L + (i / (n - 1)) * (W - PAD_L - PAD_R)
  const y = (v) => PAD_Y + ((hi - v) / span) * (H - PAD_Y * 2)
  const zeroY = y(0)
  const path = points.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i).toFixed(1)},${y(Number(p.return_ratio) || 0).toFixed(1)}`).join(' ')
  // 面积以零轴为基线，涨跌方向更直观
  const area = `${path} L${x(n - 1).toFixed(1)},${zeroY.toFixed(1)} L${x(0).toFixed(1)},${zeroY.toFixed(1)} Z`
  const up = rets[rets.length - 1] >= 0
  const color = up ? '#ef5350' : '#26a69a'
  const dotR = n > 80 ? 1.4 : 2.4

  // 鼠标位置 → 最近的数据点索引
  const handleMove = (e) => {
    const rect = e.currentTarget.getBoundingClientRect()
    if (!rect.width) return
    const vx = ((e.clientX - rect.left) / rect.width) * W
    const ratio = (vx - PAD_L) / (W - PAD_L - PAD_R)
    const i = Math.round(ratio * (n - 1))
    setHover(Math.max(0, Math.min(n - 1, i)))
  }

  let tip = null
  if (hover != null && points[hover]) {
    const p = points[hover]
    const v = Number(p.return_ratio) || 0
    const cx = x(hover)
    const cy = y(v)
    const l1 = fmtDate(p.date)
    const l2 = `收益 ${fmtPct(v)}  权益 ${fmtMoney(p.equity)}`
    const tw = Math.max(textWidth(l1), textWidth(l2)) + 14
    // 跟随鼠标的读数框：贴在上半区还是下半区，避开被跟踪的点
    const ly = cy < H / 2 ? H - PAD_Y - 30 : PAD_Y + 4
    const lx = Math.min(Math.max(cx + 8, PAD_L + 2), W - PAD_R - tw - 2)
    tip = (
      <g pointerEvents="none">
        <line x1={cx} y1={PAD_Y} x2={cx} y2={H - PAD_Y} stroke="#94a3b8" strokeDasharray="3 2" />
        <circle cx={cx} cy={cy} r="4" fill="#fff" stroke={color} strokeWidth="2" />
        <rect x={lx} y={ly} width={tw} height={30} rx={4} fill="rgba(17,24,39,0.86)" />
        <text x={lx + 7} y={ly + 12} fontSize="9.5" fill="#cbd5e1">{l1}</text>
        <text x={lx + 7} y={ly + 24} fontSize="9.5" fill="#f9fafb">{l2}</text>
      </g>
    )
  }

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full" style={{ cursor: 'crosshair' }}
      onMouseMove={handleMove} onMouseLeave={() => setHover(null)}>
      <defs>
        <linearGradient id="retFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.22" />
          <stop offset="100%" stopColor={color} stopOpacity="0.02" />
        </linearGradient>
      </defs>
      {ticks.map((v, i) => (
        <g key={i}>
          <line x1={PAD_L} y1={y(v)} x2={W - PAD_R} y2={y(v)} stroke="#f1f5f9" />
          <text x={PAD_L - 7} y={y(v) + 3} textAnchor="end" fontSize="9"
            fill={i === 0 ? '#6b7280' : '#9ca3af'}>{fmtRet(v)}</text>
        </g>
      ))}
      <line x1={PAD_L} y1={zeroY} x2={W - PAD_R} y2={zeroY} stroke="#cbd5e1" strokeDasharray="3 3" />
      <path d={area} fill="url(#retFill)" />
      <path d={path} fill="none" stroke={color} strokeWidth="1.8" strokeLinejoin="round" />
      {points.map((p, i) => (
        <circle key={p.date} cx={x(i)} cy={y(Number(p.return_ratio) || 0)} r={dotR} fill={color} opacity="0.9" />
      ))}
      {tip}
      <text x={PAD_L} y={H - 2} fontSize="9" fill="#9ca3af">{fmtDate(points[0].date)}</text>
      <text x={W - PAD_R} y={H - 2} fontSize="9" fill="#9ca3af" textAnchor="end">{fmtDate(points[n - 1].date)}</text>
    </svg>
  )
}

const COMMENT_ICON = {
  success: <CheckCircleOutlined className="text-green-500" />,
  info: <InfoCircleOutlined className="text-blue-500" />,
  warning: <WarningOutlined className="text-amber-500" />,
  error: <CloseCircleOutlined className="text-red-500" />,
}

// ==================== 主面板 ====================

const fmtDay = (d) => `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`

const toDate = (s) => new Date(`${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6)}T00:00:00`)

/** 按周期前后翻页：周 ±7 天、月 ±1 月、年 ±1 年 */
const shiftAnchor = (s, period, dir) => {
  const d = toDate(s)
  if (period === 'month') d.setMonth(d.getMonth() + dir)
  else if (period === 'year') d.setFullYear(d.getFullYear() + dir)
  else d.setDate(d.getDate() + dir * 7)
  return fmtDay(d)
}

const PERIOD_OPTIONS = [
  { label: '周', value: 'week' },
  { label: '月', value: 'month' },
  { label: '年', value: 'year' },
]

const PERIOD_WORD = { week: '周', month: '月', year: '年' }

export default function WeeklyReviewPanel({ accountId, enabled = true, onOpenDetail }) {
  const [period, setPeriod] = useState('week')    // week / month / year
  const [anchor, setAnchor] = useState(null)      // null = 当前周期
  const [nonce, setNonce] = useState(0)
  const unit = PERIOD_WORD[period] || '周'

  const { data, isFetching, error } = useQuery({
    queryKey: ['weekly-review', accountId, period, anchor, nonce],
    queryFn: () => positionApi.getWeeklyReview(accountId, anchor, period),
    enabled: !!accountId && enabled,
    staleTime: 30 * 1000,
    retry: false,
  })

  const s = data?.summary || {}
  const q = data?.quality || {}
  const d = data?.discipline || {}

  const columns = useMemo(() => [
    { title: '卖出日', dataIndex: 'sell_date', width: 96, render: fmtDate },
    {
      title: '股票',
      dataIndex: 'code',
      width: 150,
      render: (v, r) => (
        <a onClick={() => onOpenDetail?.(r.position_id)} className="text-blue-600 hover:underline">
          {r.name} <span className="text-gray-400 text-[11px]">{v}</span>
        </a>
      ),
    },
    { title: '买入日', dataIndex: 'buy_date', width: 96, render: fmtDate },
    {
      title: '卖出价', dataIndex: 'sell_price', width: 84, align: 'right',
      render: (v, r) => fmtPrice(v, r.asset_type === 'etf' ? 3 : 2),
    },
    { title: '股数', dataIndex: 'shares', width: 76, align: 'right', render: (v) => (v ?? 0).toLocaleString() },
    {
      title: '已实现', dataIndex: 'realized_pnl', width: 100, align: 'right',
      render: (v) => <span style={pnlStyle(v)}>{fmtMoney(v)}</span>,
    },
    {
      title: '原因', dataIndex: 'reason', width: 86,
      render: (v, r) => {
        const m = REASON_META[v] || { color: 'default', label: v || '-' }
        return <Tag color={m.color} className="!mr-0">{r.reason_label || m.label}</Tag>
      },
    },
    { title: 'R', dataIndex: 'realized_r', width: 62, align: 'right', render: (v) => (dash(v) ? '-' : <span style={pnlStyle(v)}>{Number(v).toFixed(2)}</span>) },
    {
      title: '买入分', dataIndex: 'buy_score', width: 78, align: 'right',
      render: (v, r) => (dash(v) ? '-' : <span>{Number(v).toFixed(0)} <GradeTag grade={r.buy_grade} /></span>),
    },
    {
      title: '卖出分', dataIndex: 'sell_score', width: 78, align: 'right',
      render: (v, r) => (dash(v) ? '-' : <span>{Number(v).toFixed(0)} <GradeTag grade={r.sell_grade} /></span>),
    },
    {
      title: '过程判定', dataIndex: 'process_label', width: 128,
      render: (v) => {
        if (!v) return '-'
        const m = PROCESS_META[v] || { color: 'default' }
        return <Tag color={m.color} className="!mr-0">{v}</Tag>
      },
    },
    {
      title: '批', dataIndex: 'fully_closed', width: 52, align: 'center',
      render: (v) => (v ? <Tag color="green" className="!mr-0">清</Tag> : <Tag className="!mr-0">减</Tag>),
    },
  ], [onOpenDetail])

  if (!accountId) {
    return <Empty description="请先选择一个账户" className="py-12" />
  }

  return (
    <Spin spinning={isFetching}>
      {/* 周期切换 */}
      <div className="flex items-center justify-between mb-3 flex-wrap gap-2">
        <Space size={6}>
          <Segmented size="small" value={period} options={PERIOD_OPTIONS}
            onChange={(v) => { setPeriod(v); setAnchor(null) }} />
          <Button size="small" icon={<LeftOutlined />}
            onClick={() => setAnchor(shiftAnchor(data?.period_start || anchor || todayStr(), period, -1))} />
          <span className="text-[14px] font-medium text-gray-700 tabular-nums min-w-[132px] text-center">
            {data?.period_label || data?.week_label || '—'}
          </span>
          <Button size="small" icon={<RightOutlined />}
            onClick={() => setAnchor(shiftAnchor(data?.period_start || anchor || todayStr(), period, 1))} />
          <Button size="small" disabled={!anchor} onClick={() => setAnchor(null)}>本期</Button>
        </Space>
        <Space size={6}>
          {data && (
            <span className="text-[11px] text-gray-400">
              {data.trade_day_count} 个交易日 · {data.start_date === data.end_date ? '' : `${fmtDate(data.start_date)} ~ `}{fmtDate(data.end_date)}
            </span>
          )}
          <Tooltip title="重新生成并以当前数据覆盖归档">
            <Button size="small" icon={<ReloadOutlined />} onClick={() => setNonce((n) => n + 1)} />
          </Tooltip>
        </Space>
      </div>

      {error && (
        <AntAlert type="warning" showIcon className="mb-3"
          message={error?.response?.data?.detail || error?.message || '统计生成失败'} />
      )}

      {!data ? (
        <div className="py-16 text-center text-gray-400 text-[13px]">选择周期后加载…</div>
      ) : (
        <div className="space-y-3">
          {/* 概览 */}
          <Row gutter={[8, 8]}>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title={`${unit}收益率`} value={<span style={pnlStyle(s.week_return)}>{fmtPct(s.week_return)}</span>}
                hint="（期末权益 − 期初权益）/ 期初权益，含浮动盈亏"
                sub={`权益 ${fmtMoney(s.equity_start)} → ${fmtMoney(s.equity_end)}`} />
            </Col>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title="已实现盈亏" value={<span style={pnlStyle(s.realized_pnl)}>{fmtMoney(s.realized_pnl)}</span>}
                sub={`${s.sell_count} 笔卖出`} />
            </Col>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title="期末浮动盈亏" value={<span style={pnlStyle(s.unrealized_pnl)}>{fmtMoney(s.unrealized_pnl)}</span>}
                sub={`在手 ${s.held_count} 笔`} />
            </Col>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title="完整平仓" value={`${s.closed_count} 笔`} sub={`期间开仓 ${s.opened_count} 笔`}
                hint="一笔持仓的股数全部卖完才算一次完整平仓，胜负与胜率都只统计这类" />
            </Col>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title="胜率" value={dash(s.win_rate) ? '-' : `${(s.win_rate * 100).toFixed(0)}%`}
                sub={dash(s.win_rate) ? '期间无完整平仓' : `盈利因子 ${dash(s.profit_factor) ? '∞' : s.profit_factor}`}
                hint="盈利平仓笔数 / 完整平仓笔数；部分卖出不计入。盈利因子 = 总盈利 ÷ 总亏损" />
            </Col>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title="真实盈亏比率" value={dash(s.realized_rr) ? '-' : Number(s.realized_rr).toFixed(2)}
                tone={dash(s.realized_rr) ? '' : s.win_rate != null && s.realized_breakeven_win_rate != null
                  ? (s.win_rate >= s.realized_breakeven_win_rate ? 'text-red-500' : 'text-green-500') : ''}
                sub={dash(s.realized_rr)
                  ? '期间无完整平仓'
                  : `均盈 ${(s.avg_win_pct * 100).toFixed(1)}% / 均亏 ${(s.avg_loss_pct * 100).toFixed(1)}%`}
                hint={dash(s.realized_rr)
                  ? '真实盈亏比率 = 已平仓盈利单平均盈利率 ÷ 已平仓亏损单平均亏损率；盈利单与亏损单都存在时才计算'
                  : `真实盈亏比率 = 已平仓盈利单平均盈利率 ÷ 已平仓亏损单平均亏损率（真实成交口径，事后统计；持仓页的「预计盈亏比率」是建仓时按参数确定的预计值，两者不是一回事）。所需成功率 ${(s.realized_breakeven_win_rate * 100).toFixed(0)}% = 风险 ÷（风险 + 回报），实际胜率高于它才长期不亏`} />
            </Col>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title="每笔期望" value={dash(s.expectancy_r) ? '-' : `${s.expectancy_r >= 0 ? '+' : ''}${s.expectancy_r.toFixed(2)}R`}
                tone={dash(s.expectancy_r) ? '' : s.expectancy_r >= 0 ? 'text-red-500' : 'text-green-500'}
                sub={`金额 ${fmtMoney(s.expectancy)}`} hint="平均每笔实现 R 倍数（已实现盈亏 / 1R），系统是否正期望的核心指标" />
            </Col>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title="最大回撤" value={fmtPct(s.max_drawdown)} tone="text-green-500"
                sub="期间权益峰值回撤" hint="期初~期末逐日权益相对前期峰值的最大跌幅" />
            </Col>
            <Col xs={12} sm={8} md={6} lg={4}>
              <StatBox title="止损执行率" value={dash(d.exec_rate) ? '-' : `${(d.exec_rate * 100).toFixed(0)}%`}
                sub={`触发 ${d.stop_triggered} 笔 / 已离场 ${d.stop_executed}`}
                hint={`期间触发硬性止损（跳空/盘中/收盘）的持仓中，1 ${unit}内完成卖出的比例`} />
            </Col>
          </Row>

          {/* 执行质量 */}
          <div className="bg-white rounded-lg shadow-sm border border-gray-100 p-3.5">
            <div className="flex items-center justify-between mb-3">
              <div className="text-[13px] font-medium text-gray-700 flex items-center gap-1.5">
                交易执行质量
                <Tooltip title="参考《以交易为生》的交易日记载评分法：只评「过程」（有没有按规则做），结果好坏由 R 倍数独立展示。买卖两维分开评分，不合成综合分。">
                  <QuestionCircleOutlined className="text-gray-300 cursor-help" />
                </Tooltip>
              </div>
              <span className="text-[11px] text-gray-400">
                达标线 {q.pass_score} 分 · 期间 {q.quadrants?.length || 0} 笔参与
              </span>
            </div>
            <div className="flex flex-col lg:flex-row gap-2.5">
              {/* 左：四象限 */}
              <div className="rounded-lg border border-gray-100 bg-gray-50/50 p-2 lg:w-[250px] shrink-0 flex flex-col">
                <div className="text-[12px] text-gray-500 mb-0.5 flex items-center justify-between gap-2">
                  <span>买入分 × 卖出分 四象限</span>
                  <span className="text-[10.5px] text-gray-400 shrink-0">悬浮圆点看明细</span>
                </div>
                <div className="flex-1 flex items-center justify-center min-h-[226px]">
                  <Quadrant items={q.quadrants || []} pass={q.pass_score || 70} onOpenDetail={onOpenDetail} />
                </div>
              </div>

              {/* 右：2×2 指标卡 */}
              <div className="flex-1 grid grid-cols-1 sm:grid-cols-2 gap-2.5 auto-rows-fr">
                <ScoreBlock label="平均买入分" score={q.avg_buy_score} dist={q.buy_distribution}
                  hint="趋势一致 30 + 入场位置 25 + 风控合规 20 + 盈亏比 15 + 系统信号 10；缺数据的维度不计入分母" />
                <ScoreBlock label="平均卖出分" score={q.avg_sell_score} dist={q.sell_distribution}
                  hint="离场纪律 35 + 利润保护 30 + 执行质量 20 + 分批纪律 15；卖出分只对已发生的卖出评分" />

                {/* 过程好 vs 过程差 */}
                <div className="h-full flex flex-col justify-between bg-white rounded-lg shadow-sm border border-gray-100 px-3.5 py-3">
                  <div className="text-[12px] text-gray-500 flex items-center gap-1">
                    过程好 vs 过程差
                    <Tooltip title={`买入分与卖出分的均值 ≥ ${q.pass_score} 记为「过程好」。用来看守规矩是不是真的更赚钱。`}>
                      <QuestionCircleOutlined className="text-gray-300 cursor-help" />
                    </Tooltip>
                  </div>
                  {!q.split?.available ? (
                    <div className="text-[11.5px] text-gray-400 leading-snug">
                      有效样本 <b className="text-gray-500">{q.split?.sample ?? 0}</b> 笔，不足 3 笔，仅展示分布不给结论。
                    </div>
                  ) : (
                    <div className="grid grid-cols-2 gap-1.5">
                      <div className="rounded-md bg-emerald-50/80 px-2 py-1.5">
                        <div className="text-[10.5px] text-emerald-700">过程好 · {q.split.good.count} 笔</div>
                        <div className="text-[13px] font-semibold leading-tight" style={pnlStyle(q.split.good.avg_r)}>
                          {dash(q.split.good.avg_r) ? '-' : `${q.split.good.avg_r > 0 ? '+' : ''}${q.split.good.avg_r.toFixed(2)}R`}
                        </div>
                        <div className="text-[10.5px] text-gray-500">
                          {dash(q.split.good.win_rate) ? '胜率 -' : `胜率 ${(q.split.good.win_rate * 100).toFixed(0)}%`}
                        </div>
                      </div>
                      <div className="rounded-md bg-amber-50/80 px-2 py-1.5">
                        <div className="text-[10.5px] text-amber-700">过程差 · {q.split.bad.count} 笔</div>
                        <div className="text-[13px] font-semibold leading-tight" style={pnlStyle(q.split.bad.avg_r)}>
                          {dash(q.split.bad.avg_r) ? '-' : `${q.split.bad.avg_r > 0 ? '+' : ''}${q.split.bad.avg_r.toFixed(2)}R`}
                        </div>
                        <div className="text-[10.5px] text-gray-500">
                          {dash(q.split.bad.win_rate) ? '胜率 -' : `胜率 ${(q.split.bad.win_rate * 100).toFixed(0)}%`}
                        </div>
                      </div>
                    </div>
                  )}
                </div>

                {/* 纪律执行 */}
                <div className="h-full flex flex-col justify-between bg-white rounded-lg shadow-sm border border-gray-100 px-3.5 py-3">
                  <div className="text-[12px] text-gray-500 flex items-center gap-1">
                    纪律执行
                    <Tooltip title="滑点＝触发价与成交价的偏离；浮盈回吐＝(最大浮盈−已实现)／最大浮盈；违规＝跳空/周绿触发后超期未处理。">
                      <QuestionCircleOutlined className="text-gray-300 cursor-help" />
                    </Tooltip>
                  </div>
                  <div className="grid grid-cols-2 gap-x-3 gap-y-1 text-[11.5px] text-gray-600">
                    <span className="truncate">平均滑点 <b className="tabular-nums">{dash(d.avg_slippage) ? '-' : fmtPct(d.avg_slippage)}</b></span>
                    <span className="truncate">最大回吐 <b className="tabular-nums">{dash(d.max_giveback) ? '-' : fmtPct(d.max_giveback)}</b></span>
                    <span className="truncate">违规持仓 <b className={`tabular-nums ${d.violations?.length ? 'text-red-500' : ''}`}>{d.violations?.length || 0}</b> 笔</span>
                    <span className="truncate">
                      隐含盈亏比 <b className="tabular-nums">{dash(q.structural_rr) ? '-' : `${q.structural_rr.toFixed(2)}:1`}</b>
                    </span>
                    <span className="truncate">
                      止损执行 <b className="tabular-nums">{d.stop_executed ?? 0}/{d.stop_triggered ?? 0}</b> 笔
                    </span>
                  </div>
                  {!!d.violations?.length && (
                    <div className="flex flex-wrap gap-1 overflow-hidden max-h-[22px]">
                      {d.violations.slice(0, 3).map((v) => (
                        <Tag key={v.position_id} color="red" className="!mr-0 !text-[10.5px] !px-1 !leading-4">
                          {v.name} · {v.action}
                        </Tag>
                      ))}
                      {d.violations.length > 3 && <span className="text-[10.5px] text-gray-400">+{d.violations.length - 3}</span>}
                    </div>
                  )}
                </div>
              </div>
            </div>
          </div>

          {/* 收益曲线 */}
          <div className="bg-white rounded-lg shadow-sm border border-gray-100 px-3 py-2.5">
            <div className="text-[12px] text-gray-500 mb-1">
              收益曲线（相对期初的逐日累计收益率，%）<span className="text-gray-300 ml-1.5">鼠标移动可查看任意交易日</span>
            </div>
            <ReturnCurve points={data.equity_curve} />
          </div>

          {/* 自动点评 */}
          <div className="bg-white rounded-lg shadow-sm border border-gray-100 px-3.5 py-3">
            <div className="text-[13px] font-medium text-gray-700 mb-2">自动点评</div>
            <div className="space-y-1.5">
              {(data.commentary || []).map((c, i) => (
                <div key={i} className="flex items-start gap-2 text-[12.5px] leading-relaxed">
                  <span className="mt-0.5 shrink-0">{COMMENT_ICON[c.level] || COMMENT_ICON.info}</span>
                  <span className="text-gray-700">{c.text}</span>
                </div>
              ))}
            </div>
          </div>

          {/* 交易明细 */}
          <div className="bg-white rounded-lg shadow-sm border border-gray-100">
            <div className="px-3.5 py-2 text-[13px] font-medium text-gray-700 border-b border-gray-100">
              {unit}内卖出明细（{data.trades?.length || 0} 笔）
            </div>
            <Table
              dataSource={data.trades || []}
              columns={columns}
              rowKey={(r) => `${r.position_id}-${r.sell_date}-${r.sell_price}-${r.shares}`}
              size="small"
              pagination={false}
              scroll={{ x: 1080 }}
              locale={{ emptyText: <Empty description="期间没有卖出" image={Empty.PRESENTED_IMAGE_SIMPLE} /> }}
            />
          </div>

          <div className="text-[11px] text-gray-300 text-right">生成于 {data.generated_at}</div>
        </div>
      )}
    </Spin>
  )
}

function todayStr() {
  const d = new Date()
  return `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, '0')}${String(d.getDate()).padStart(2, '0')}`
}
