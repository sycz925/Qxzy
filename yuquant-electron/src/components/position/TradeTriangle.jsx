import React from 'react'
import { Popover } from 'antd'

// 风险:回报 → 保本成功率（成功率需达到该值才不亏；= 风险 ÷（风险 + 回报））
export const BREAKEVEN_TABLE = [
  [10, 1], [5, 1], [3, 1], [2, 1], [1, 1],
  [1, 2], [1, 3], [1, 5], [1, 10],
]

export function breakevenWinRate(riskPct, rewardPct) {
  const r = Number(riskPct)
  const p = Number(rewardPct)
  if (!Number.isFinite(r) || !Number.isFinite(p) || r <= 0 || p <= 0) return null
  return (r / (r + p)) * 100
}

export function BreakevenTable() {
  return (
    <div className="text-xs">
      <div className="text-gray-400 mb-1">风险 : 回报 → 成功率需达到的值（才避免亏损）</div>
      <div className="grid grid-cols-2 gap-x-4 gap-y-0.5 font-mono">
        {BREAKEVEN_TABLE.map(([risk, reward]) => (
          <div key={`${risk}-${reward}`}>
            <span className="text-gray-500">风险{risk} 回报{reward}</span>
            <span className="mx-1 text-gray-300">→</span>
            <span className="text-blue-600">{Math.round((risk / (risk + reward)) * 100)}%</span>
          </div>
        ))}
      </div>
    </div>
  )
}

export function TradeTriangleTip({ children }) {
  return (
    <Popover content={<BreakevenTable />} title="交易金三角 · 保本成功率" trigger="click">
      {children}
    </Popover>
  )
}

/** 交易金三角：风险（预计亏损率）/ 回报（预计盈利率）/ 预计盈亏比率 / 所需成功率 */
export default function TradeTriangle({ riskPct, rewardPct, ratio, breakeven }) {
  const cells = [
    { label: '风险（预计亏损率）', value: riskPct == null ? '-' : `${Number(riskPct).toFixed(2)}%`, color: '#26a69a' },
    { label: '回报（预计盈利率）', value: rewardPct == null ? '-' : `+${Number(rewardPct).toFixed(2)}%`, color: '#ef5350' },
    { label: '预计盈亏比率', value: ratio == null ? '-' : Number(ratio).toFixed(2), color: '#111827' },
    { label: '所需成功率', value: breakeven == null ? '-' : `${Math.round(Number(breakeven))}%`, color: '#6b21a8' },
  ]
  return (
    <div className="rounded-md border border-purple-100 bg-purple-50/40 px-2.5 py-2">
      <div className="flex items-center justify-between mb-1.5">
        <span className="text-xs font-medium text-gray-600">交易金三角</span>
        <TradeTriangleTip>
          <span className="text-[11px] text-blue-500 cursor-pointer underline decoration-dotted">
            成功率需多少才不亏？
          </span>
        </TradeTriangleTip>
      </div>
      <div className="grid grid-cols-4 gap-1.5">
        {cells.map((c) => (
          <div key={c.label} className="text-center">
            <div className="text-[10px] text-gray-400 leading-3">{c.label}</div>
            <div className="font-mono text-[13px] font-bold mt-1" style={{ color: c.color }}>{c.value}</div>
          </div>
        ))}
      </div>
      <div className="text-[10.5px] text-gray-400 mt-1.5 leading-4">
        预计盈亏比率 = 预计盈利率 ÷ 预计亏损率（建仓时按成本/初始止损/止盈确定，不随止损上移变化）；所需成功率 = 风险 ÷（风险 + 回报），成功率高于它才长期不亏。
      </div>
    </div>
  )
}
