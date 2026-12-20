import React, { useMemo, useState } from 'react'
import { Button, Card, Empty, Input, Modal, Segmented, Spin, Tooltip, message } from 'antd'
import { EditOutlined, ReloadOutlined, TrophyOutlined } from '@ant-design/icons'
import { useQuery, useQueryClient } from './hooks/useQuery'
import { strategyApi } from './api'

/**
 * 策略页：左侧策略列表 + 右侧详情（指标 / 条件与事件统计 / 月度收益率柱状图 / 逐笔明细）。
 * 策略口径见 app/server/services/strategy_service.py：
 *   - 信号日收盘买入、持有 hold_days 个交易日；
 *   - 连续信号顺延：持有期内（含到期日）出现新信号，链尾信号 + hold_days 统一卖出；
 *   - 逐笔收益独立统计，累计曲线按成交顺序复利；不计手续费。
 */

const fmtDay = (d) => {
  if (!d) return '—'
  const s = String(d)
  return s.length === 8 ? `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}` : s
}

const fmtPrice = (v) => {
  const n = Number(v)
  return Number.isFinite(n) ? n.toFixed(4) : '—'
}

const fmtPct = (v, digits = 2) => {
  const n = Number(v)
  if (!Number.isFinite(n)) return '—'
  return `${n > 0 ? '+' : ''}${n.toFixed(digits)}%`
}

const fmtUnits = (v, digits = 2) => {
  const n = Number(v)
  return Number.isFinite(n) ? n.toFixed(digits) : '—'
}

const targetLabel = (s) => {
  if (s?.targets?.length) return s.targets.map((t) => t.code).join(' → ')
  return `${s?.target?.code || ''} ${s?.target?.name || ''}`.trim()
}

const pctColor = (v) => {
  const n = Number(v)
  if (!Number.isFinite(n) || n === 0) return '#64748b'
  return n > 0 ? '#ef4444' : '#16a34a'
}

function StatBox({ label, value, sub, color, tip }) {
  const body = (
    <div className="rounded-lg border border-gray-100 bg-gray-50/60 px-3 py-2.5">
      <div className="text-[11px] text-gray-500 flex items-center gap-1">
        {label}
        {tip && <span className="text-gray-300 cursor-help">?</span>}
      </div>
      <div className="mt-0.5 text-[20px] font-bold leading-tight"
           style={{ fontFamily: 'Fira Code', color: color || '#111827' }}>
        {value}
      </div>
      {sub && <div className="mt-0.5 text-[10.5px] text-gray-400 leading-tight">{sub}</div>}
    </div>
  )
  return tip ? <Tooltip title={tip}>{body}</Tooltip> : body
}

/** 月度收益率柱状图：按年份切换，悬浮每个月柱显示明细 */
function MonthlyReturnChart({ monthly }) {
  const W = 560
  const H = 210
  const PAD = { l: 46, r: 10, t: 14, b: 26 }
  const points = monthly || []
  const years = useMemo(
    () => Array.from(new Set(points.map((p) => (p.year_month || '').slice(0, 4)).filter(Boolean))).sort(),
    [points],
  )
  const [year, setYear] = useState(null)
  const activeYear = year && years.includes(year) ? year : years[years.length - 1]

  const byMonth = useMemo(() => {
    const map = {}
    for (const p of points) {
      const ym = p.year_month || ''
      if (ym.slice(0, 4) === activeYear) map[ym.slice(5, 7)] = p
    }
    return map
  }, [points, activeYear])

  const vals = Array.from({ length: 12 }, (_, i) => {
    const key = String(i + 1).padStart(2, '0')
    const p = byMonth[key]
    return p ? Number(p.month_return_pct) || 0 : null
  })
  const present = vals.filter((v) => v != null)
  if (present.length === 0) {
    return <div className="text-[12px] text-gray-400 py-6 text-center">暂无月度收益数据</div>
  }

  const yearFactor = present.reduce((acc, v) => acc * (1 + v / 100), 1)
  const yearTotal = (yearFactor - 1) * 100

  let hi = Math.max(0, ...present)
  let lo = Math.min(0, ...present)
  if (hi === lo) { hi = 1; lo = -1 }
  const span = hi - lo
  lo -= span * 0.12
  hi += span * 0.12
  const y = (v) => PAD.t + (H - PAD.t - PAD.b) * ((hi - v) / (hi - lo))
  const slot = (W - PAD.l - PAD.r) / 12
  const xCenter = (i) => PAD.l + slot * (i + 0.5)
  const barW = slot * 0.56
  const zeroY = y(0)
  const ticks = [hi, (hi + lo) / 2, lo]

  const tipFor = (i, v) => {
    const mm = String(i + 1).padStart(2, '0')
    const p = byMonth[mm]
    return (
      <div className="text-[11px] leading-relaxed" style={{ fontFamily: 'Fira Code' }}>
        <div className="font-semibold">{activeYear}-{mm}</div>
        <div>当月收益率 {fmtPct(v)}</div>
        {p && <div>月末累计 {fmtPct(p.return_pct)}</div>}
        {p && p.equity != null && (
          <div>权益 {fmtUnits(p.equity)} 份 · 投入 {fmtUnits(p.contributed)} 份</div>
        )}
      </div>
    )
  }

  return (
    <div>
      <div className="flex items-center justify-between gap-2 mb-1 flex-wrap">
        <div className="text-[10.5px] text-gray-400">
          柱状 = 当月收益率（%），鼠标移到柱子上显示明细
        </div>
        <div className="flex items-center gap-2">
          <span className="text-[11px] text-gray-600" style={{ fontFamily: 'Fira Code' }}>
            {activeYear} 年 {fmtPct(yearTotal)}
          </span>
          {years.length > 1 && (
            <Segmented size="small" value={activeYear} onChange={setYear}
                       options={years.map((yv) => ({ label: yv, value: yv }))} />
          )}
        </div>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" style={{ display: 'block', maxHeight: 240 }}>
        {ticks.map((tv, i) => (
          <g key={i}>
            <line x1={PAD.l} x2={W - PAD.r} y1={y(tv)} y2={y(tv)}
                  stroke={i === 1 ? '#e5e7eb' : '#f1f5f9'} strokeDasharray="3 3" strokeWidth="1" />
            <text x={PAD.l - 6} y={y(tv) + 3} textAnchor="end"
                  fontSize="10" fill="#94a3b8" style={{ fontFamily: 'Fira Code' }}>
              {fmtPct(tv, 1)}
            </text>
          </g>
        ))}
        <line x1={PAD.l} x2={W - PAD.r} y1={zeroY} y2={zeroY} stroke="#94a3b8" strokeWidth="1" />
        {vals.map((v, i) => {
          if (v == null) return null
          const barTop = Math.min(y(v), zeroY)
          const barH = Math.max(1.5, Math.abs(y(v) - zeroY))
          return (
            <Tooltip key={i} title={tipFor(i, v)} placement="top" mouseEnterDelay={0.05}>
              <g className="cursor-pointer">
                <rect x={xCenter(i) - slot / 2} y={PAD.t} width={slot}
                      height={H - PAD.t - PAD.b} fill="transparent" />
                <rect x={xCenter(i) - barW / 2} y={barTop} width={barW} height={barH} rx="2"
                      fill={v >= 0 ? '#ef4444' : '#16a34a'} opacity="0.82" />
                <circle cx={xCenter(i)} cy={y(v)} r="6" fill="transparent" />
              </g>
            </Tooltip>
          )
        })}
        {vals.map((_, i) => (
          <text key={`m-${i}`} x={xCenter(i)} y={H - 7} textAnchor="middle"
                fontSize="9.5" fill="#94a3b8" style={{ fontFamily: 'Fira Code' }}>
            {i + 1}月
          </text>
        ))}
      </svg>
    </div>
  )
}

/** 逐笔明细表（表头保留；窄屏允许横向滚动，价格固定 4 位小数） */
function TradesTable({ trades }) {
  if (!trades || trades.length === 0) {
    return <div className="text-[12px] text-gray-400 py-6 text-center">暂无信号</div>
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[520px] border-collapse text-[12px]">
        <thead>
          <tr className="text-[11px] text-gray-500 bg-gray-50 border-y border-gray-100">
            <th className="text-left font-medium px-2 py-2 whitespace-nowrap">信号日</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">买入价</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">卖出日</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">卖出价</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">持有交易日</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">收益</th>
          </tr>
        </thead>
        <tbody>
          {trades.map((t) => (
            <tr key={t.signal_date} className="border-b border-gray-50 last:border-0">
              <td className="px-2 py-2 whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtDay(t.signal_date)}
                {t.extended && (
                  <span className="ml-1.5 text-[10px] text-amber-600 bg-amber-50 border border-amber-200 rounded px-1">
                    顺延
                  </span>
                )}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtPrice(t.buy_price)}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtDay(t.sell_date)}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtPrice(t.sell_price)}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {t.hold_days}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap font-semibold"
                  style={{ fontFamily: 'Fira Code', color: pctColor(t.return_pct) }}>
                {fmtPct(t.return_pct)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** 轮动腿明细表（按持仓腿：标的 / 首次买入 / 定投笔数 / 均价 / 卖出 / 持有 / 收益） */
function LegsTable({ legs }) {
  if (!legs || legs.length === 0) {
    return <div className="text-[12px] text-gray-400 py-6 text-center">暂无完整轮动周期</div>
  }
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[760px] border-collapse text-[12px]">
        <thead>
          <tr className="text-[11px] text-gray-500 bg-gray-50 border-y border-gray-100">
            <th className="text-left font-medium px-2 py-2 whitespace-nowrap">标的</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">首次买入</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">定投笔数</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">买入均价</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">卖出日</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">卖出价</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">持有交易日</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">收益</th>
          </tr>
        </thead>
        <tbody>
          {legs.map((t, i) => (
            <tr key={`${t.code}-${t.signal_date}-${i}`} className="border-b border-gray-50 last:border-0">
              <td className="px-2 py-2 whitespace-nowrap">
                <span className="font-semibold text-gray-800" style={{ fontFamily: 'Fira Code' }}>{t.code}</span>
                <span className="ml-1.5 text-gray-500">{t.name}</span>
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtDay(t.signal_date)}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {t.buy_count}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtPrice(t.buy_price)}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtDay(t.sell_date)}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtPrice(t.sell_price)}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {t.hold_days}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap font-semibold"
                  style={{ fontFamily: 'Fira Code', color: pctColor(t.return_pct) }}>
                {fmtPct(t.return_pct)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** 轮动调仓明细（逐笔买入 / 卖出） */
function OrdersTable({ orders }) {
  if (!orders || orders.length === 0) {
    return <div className="text-[12px] text-gray-400 py-6 text-center">暂无调仓记录</div>
  }
  return (
    <div className="overflow-x-auto max-h-[360px] overflow-y-auto">
      <table className="w-full min-w-[620px] border-collapse text-[12px]">
        <thead>
          <tr className="text-[11px] text-gray-500 bg-gray-50 border-y border-gray-100">
            <th className="text-left font-medium px-2 py-2 whitespace-nowrap">日期</th>
            <th className="text-left font-medium px-2 py-2 whitespace-nowrap">方向</th>
            <th className="text-left font-medium px-2 py-2 whitespace-nowrap">标的</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">价格</th>
            <th className="text-right font-medium px-2 py-2 whitespace-nowrap">比值</th>
            <th className="text-left font-medium px-2 py-2 whitespace-nowrap">说明</th>
          </tr>
        </thead>
        <tbody>
          {orders.map((o, i) => (
            <tr key={`${o.date}-${o.code}-${o.action}-${i}`} className="border-b border-gray-50 last:border-0">
              <td className="px-2 py-2 whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtDay(o.date)}
              </td>
              <td className="px-2 py-2 whitespace-nowrap">
                <span className={o.action === 'buy'
                  ? 'text-[11px] text-red-600 bg-red-50 border border-red-200 rounded px-1'
                  : 'text-[11px] text-blue-600 bg-blue-50 border border-blue-200 rounded px-1'}>
                  {o.action === 'buy' ? '买入' : '卖出'}
                </span>
              </td>
              <td className="px-2 py-2 whitespace-nowrap">
                <span className="font-semibold text-gray-800" style={{ fontFamily: 'Fira Code' }}>{o.code}</span>
                <span className="ml-1.5 text-gray-500">{o.name}</span>
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtPrice(o.price)}
              </td>
              <td className="px-2 py-2 text-right whitespace-nowrap" style={{ fontFamily: 'Fira Code' }}>
                {fmtPrice(o.ratio)}
              </td>
              <td className="px-2 py-2 text-gray-500 whitespace-nowrap">{o.note}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function StrategyPage() {
  const qc = useQueryClient()
  const [selectedId, setSelectedId] = useState(null)
  const [renameOpen, setRenameOpen] = useState(false)
  const [renameText, setRenameText] = useState('')
  const [renaming, setRenaming] = useState(false)

  const listQuery = useQuery({
    queryKey: ['strategies'],
    queryFn: () => strategyApi.list(),
    staleTime: 60 * 1000,
  })
  const list = listQuery.data?.data || []
  const activeId = selectedId || list[0]?.id

  const detailQuery = useQuery({
    queryKey: ['strategy-detail', activeId],
    queryFn: () => strategyApi.detail(activeId),
    enabled: !!activeId,
    staleTime: 60 * 1000,
  })
  const detail = detailQuery.data?.data
  const summary = detail?.summary || {}
  const funnel = detail?.funnel || []
  const trades = detail?.trades || []
  const orders = detail?.orders || []
  const monthlyCurve = detail?.monthly_curve || []
  const isRotation = detail?.kind === 'rotation'
  const maxFunnel = Math.max(1, ...funnel.map(f => f.count || 0))
  const cumulativeReturn = monthlyCurve.length
    ? monthlyCurve[monthlyCurve.length - 1].return_pct
    : null

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['strategies'] })
    if (activeId) qc.invalidateQueries({ queryKey: ['strategy-detail', activeId] })
  }

  const openRename = () => {
    if (!detail) return
    setRenameText(detail.name || '')
    setRenameOpen(true)
  }

  const submitRename = async () => {
    const text = renameText.trim()
    if (!text) {
      message.warning('策略名称不能为空')
      return
    }
    setRenaming(true)
    try {
      await strategyApi.rename(activeId, text)
      message.success('策略名称已更新')
      setRenameOpen(false)
      qc.invalidateQueries({ queryKey: ['strategies'] })
      if (activeId) qc.invalidateQueries({ queryKey: ['strategy-detail', activeId] })
    } catch (e) {
      const msg = e?.response?.data?.detail || e?.message || '重命名失败'
      message.error(msg)
    } finally {
      setRenaming(false)
    }
  }

  return (
    <div className="max-w-7xl mx-auto">
      <div className="flex items-start justify-between gap-2 mb-3">
        <div>
          <h1 className="text-base md:text-lg font-bold text-gray-900 flex items-center gap-1.5">
            <TrophyOutlined className="text-amber-500" />
            策略
          </h1>
          <div className="text-[11.5px] text-gray-500 mt-0.5">
            信号日收盘价成交 · 口径见各策略说明 · 实时计算不存快照 · 不计手续费
          </div>
        </div>
        <Button size="small" icon={<ReloadOutlined />} loading={listQuery.isFetching || detailQuery.isFetching} onClick={refresh}>
          刷新
        </Button>
      </div>

      {listQuery.isLoading ? (
        <div className="py-16 text-center"><Spin /></div>
      ) : list.length === 0 ? (
        <Empty description="暂无策略" />
      ) : (
        <div className="flex flex-col lg:flex-row gap-3">
          {/* 左侧：策略列表 */}
          <div className="w-full lg:w-72 shrink-0 space-y-2">
            {list.map((s) => {
              const sel = s.id === activeId
              const sm = s.summary || {}
              return (
                <Card
                  key={s.id}
                  size="small"
                  hoverable
                  onClick={() => setSelectedId(s.id)}
                  style={{
                    borderColor: sel ? '#3b82f6' : undefined,
                    boxShadow: sel ? '0 0 0 2px rgba(59,130,246,0.15)' : undefined,
                  }}
                >
                  <div className="text-[13px] font-semibold text-gray-900 truncate">{s.name}</div>
                  <div className="mt-1 text-[11px] text-gray-500" style={{ fontFamily: 'Fira Code' }}>
                    {targetLabel(s)}
                  </div>
                  <div className="mt-1.5 flex items-center justify-between text-[11px] text-gray-500">
                    <span>{s.kind === 'rotation' ? `周期 ${sm.cycle_count ?? 0} 轮` : `信号 ${sm.signal_count ?? 0} 笔`}</span>
                    <span style={{
                      fontFamily: 'Fira Code',
                      color: pctColor(s.kind === 'rotation' ? sm.total_return : sm.avg_return),
                      fontWeight: 600,
                    }}>
                      {s.kind === 'rotation'
                        ? `累计 ${fmtPct(sm.total_return)}`
                        : `均 ${fmtPct(sm.avg_return)}`}
                    </span>
                  </div>
                </Card>
              )
            })}
          </div>

          {/* 右侧：策略详情 */}
          <div className="flex-1 min-w-0">
            {detailQuery.isLoading || !detail ? (
              <div className="py-16 text-center"><Spin /></div>
            ) : (
              <div className="space-y-3">
                <Card size="small">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-1">
                        <div className="text-[15px] font-bold text-gray-900">{detail.name}</div>
                        <Tooltip title="重命名策略">
                          <Button type="text" size="small" icon={<EditOutlined />} onClick={openRename} />
                        </Tooltip>
                      </div>
                      <div className="mt-1 text-[11.5px] text-gray-500 leading-relaxed">
                        {detail.description}
                      </div>
                    </div>
                    <div className="text-right shrink-0 text-[11px] text-gray-500 leading-relaxed"
                         style={{ fontFamily: 'Fira Code' }}>
                      {(detail.targets?.length ? detail.targets : [detail.target]).filter(Boolean).map((t) => (
                        <div key={t.code}>{t.code} · {t.name}</div>
                      ))}
                      <div>{fmtDay(detail.start_date)} ~ {fmtDay(detail.end_date)}</div>
                      <div>{detail.trade_day_count} 个交易日</div>
                    </div>
                  </div>

                  <div className="mt-3 grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
                    {isRotation ? (
                      <>
                        <StatBox label="完整周期" value={`${summary.cycle_count ?? 0}`} sub="已清仓轮动周期" />
                        <StatBox label="累计收益" value={fmtPct(summary.total_return)} color={pctColor(summary.total_return)}
                                 sub="完整周期收益率复利" />
                        <StatBox label="期末市值" value={`${fmtUnits(summary.final_units)} 份`} sub="清仓后累计市值" />
                        <StatBox label="胜率" value={summary.win_rate == null ? '—' : `${summary.win_rate}%`}
                                 tip="周期收益 > 0 的轮数 / 总轮数" />
                        <StatBox label="投入资金" value={`${fmtUnits(summary.contributed_units)} 份`} sub="每笔定投按 1 份计" />
                        <StatBox label="当前比值" value={summary.latest_ratio == null ? '—' : Number(summary.latest_ratio).toFixed(4)}
                                 sub={fmtDay(summary.latest_date)} />
                      </>
                    ) : (
                      <>
                        <StatBox label="信号数" value={`${summary.signal_count ?? 0}`} sub="满足全部条件的天数" />
                        <StatBox label="累计收益" value={fmtPct(cumulativeReturn)} color={pctColor(cumulativeReturn)}
                                 sub="逐笔复利" />
                        <StatBox label="平均收益" value={fmtPct(summary.avg_return)} color={pctColor(summary.avg_return)} sub="逐笔等权" />
                        <StatBox label="胜率" value={summary.win_rate == null ? '—' : `${summary.win_rate}%`}
                                 tip="收益 > 0 的笔数 / 总笔数" />
                        <StatBox label="最佳一笔" value={fmtPct(summary.best)} color={pctColor(summary.best)} />
                        <StatBox label="最差一笔" value={fmtPct(summary.worst)} color={pctColor(summary.worst)} />
                      </>
                    )}
                  </div>
                  <div className="mt-2 text-[11px] text-gray-500 leading-relaxed" style={{ fontFamily: 'Fira Code' }}>
                    {isRotation && `当前状态 ${detail.state?.label || '—'} · `}
                    最新信号 {fmtDay(summary.latest_signal)} · 最新卖出 {fmtDay(summary.latest_sell)}
                    {summary.in_holding ? ' · 持有中' : ''}
                  </div>
                </Card>

                <Card size="small" title={<span className="text-[12.5px]">策略条件与事件统计（按顺序逐级收窄）</span>}>
                  {(detail.conditions || []).length > 0 && (
                    <ul className="mb-3 space-y-1">
                      {detail.conditions.map((c) => (
                        <li key={c.key} className="text-[11.5px] text-gray-600 flex gap-1.5">
                          <span className="text-blue-400">·</span>
                          <span>{c.label}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                  <div className="space-y-1.5">
                    {funnel.map((f) => (
                      <div key={f.key} className="flex items-center gap-2">
                        <div className="w-[46%] sm:w-[52%] shrink-0 text-[11.5px] text-gray-600 truncate" title={f.label}>
                          {f.label}
                        </div>
                        <div className="flex-1 h-4 rounded bg-gray-100 overflow-hidden">
                          <div className="h-full rounded bg-gradient-to-r from-blue-400 to-blue-500"
                               style={{ width: `${(f.count || 0) / maxFunnel * 100}%` }} />
                        </div>
                        <div className="w-12 text-right text-[11.5px] font-semibold text-gray-700 shrink-0"
                             style={{ fontFamily: 'Fira Code' }}>
                          {f.count ?? 0}
                        </div>
                      </div>
                    ))}
                  </div>
                  {detail.notes && (
                    <div className="mt-2 text-[11px] text-gray-400">备注：{detail.notes}</div>
                  )}
                </Card>

                <Card size="small" title={<span className="text-[12.5px]">月度收益率（按年切换，%）</span>}>
                  <MonthlyReturnChart key={detail.id} monthly={monthlyCurve} />
                  <div className="mt-1 text-[10.5px] text-gray-400">
                    {isRotation
                      ? '当月收益率按时间加权（剔除定投带来的资金进出，换仓不计新增投入）；年度收益为 12 个月复利'
                      : '当月收益率按卖出日前后的累计收益折算；年度收益为 12 个月复利'}
                  </div>
                </Card>

                {isRotation ? (
                  <>
                    <Card size="small" title={<span className="text-[12.5px]">逐笔明细 · 轮动腿（{trades.length} 条）</span>}>
                      <LegsTable legs={trades} />
                    </Card>
                    <Card size="small" title={<span className="text-[12.5px]">调仓明细（{orders.length} 笔）</span>}>
                      <OrdersTable orders={orders} />
                    </Card>
                  </>
                ) : (
                  <Card size="small" title={<span className="text-[12.5px]">逐笔明细（{trades.length} 笔）</span>}>
                    <TradesTable trades={trades} />
                    <div className="mt-2 text-[10.5px] text-gray-400 leading-relaxed">
                      连续信号示例：20240201、20240202 连续触发，两笔都卖在 20240206（链尾信号 20240202 后第 2 个交易日）；
                      「顺延」表示该笔实际持有天数超过 hold_days。
                    </div>
                  </Card>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      <Modal
        title="重命名策略"
        open={renameOpen}
        onOk={submitRename}
        onCancel={() => setRenameOpen(false)}
        confirmLoading={renaming}
        okText="保存"
        cancelText="取消"
        destroyOnHidden
      >
        <div className="text-[11.5px] text-gray-500 mb-2">
          只改显示名称（最长 30 字），策略 ID、条件与回测结果不受影响。
        </div>
        <Input
          value={renameText}
          onChange={(e) => setRenameText(e.target.value)}
          maxLength={30}
          showCount
          placeholder="输入新的策略名称"
          onPressEnter={submitRename}
          autoFocus
        />
      </Modal>
    </div>
  )
}

export default StrategyPage
