import React, { useState, useEffect, useCallback } from 'react'
import { Spin, Select, Segmented } from 'antd'
import ReactECharts from 'echarts-for-react'
import { marketReviewApi, factorApi } from '../api'

const PERIOD_OPTIONS = [
  { value: 'day', label: '日' },
  { value: 'week', label: '周' },
  { value: 'month', label: '月' },
  { value: 'quarter', label: '季' },
  { value: 'year', label: '年' },
]

const RATIO_COLOR = '#0ea5e9'
const INDEX_COLOR = '#f59e0b'
// 比值轴等分刻度：跨度归一成 1/2/2.5/5/10 × 10^n（比值的刻度都是整小数）
const NICE_LADDER = [1, 2, 2.5, 5, 10]
const niceAxisStep = (raw) => {
  if (!Number.isFinite(raw) || raw <= 0) return 0.1
  const mag = Math.pow(10, Math.floor(Math.log10(raw)))
  const norm = raw / mag
  const scaled = NICE_LADDER.find((v) => norm <= v) ?? 10
  return Number((scaled * mag).toFixed(10))
}
// 参考线（0.3 以下偏红利、0.7 以上偏成长），Y 轴始终把它们包含进来
const REF_LINES = [0.3, 0.7]
const roundTo = (v, decimals) => Number(v.toFixed(decimals))

const formatDate = (dateStr) => {
  if (!dateStr) return dateStr
  const s = String(dateStr)
  if (s.length === 4 && /^\d{4}$/.test(s)) return s
  if (s.length === 7 && /^\d{4}Q\d$/.test(s)) return s
  if (s.length === 7 && /^\d{4}W\d{2}$/.test(s)) return s
  if (s.length === 7 && /^\d{4}-\d{2}$/.test(s)) return s
  if (s.length === 8 && /^\d{8}$/.test(s)) return `${s.slice(4, 6)}-${s.slice(6, 8)}`
  return s
}
const formatDateFull = (dateStr) => {
  if (!dateStr) return dateStr
  const s = String(dateStr)
  if (s.length === 8 && /^\d{8}$/.test(s)) return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`
  return formatDate(s)
}

const fmtPct = (v) => (v === null || v === undefined ? '-' : `${v > 0 ? '+' : ''}${Number(v).toFixed(2)}%`)

// 创业红利比值：创业板指 / 中证红利，叠加大盘指数看风格切换
function IndexRatioChart({ endDate }) {
  const [data, setData] = useState({ points: [], latest: null })
  const [loading, setLoading] = useState(true)
  const [indexConfig, setIndexConfig] = useState([])
  const [selectedIndex, setSelectedIndex] = useState('000001')
  const [period, setPeriod] = useState('day')
  const [showIndex, setShowIndex] = useState(true)

  useEffect(() => { loadIndices() }, [])
  useEffect(() => { loadData() }, [selectedIndex, period, endDate])

  const loadIndices = async () => {
    try {
      const res = await factorApi.getIndices({ filter_mode: 'enabled' })
      setIndexConfig(res?.items || res?.indices || res?.data || [])
    } catch (e) {
      console.error('加载指数列表失败:', e)
    }
  }

  const loadData = async () => {
    setLoading(true)
    try {
      const res = await marketReviewApi.getIndexRatio({
        index_code: selectedIndex,
        period,
        end_date: endDate || undefined,
      })
      setData({ points: res?.points || [], latest: res?.latest || null })
    } catch (e) {
      console.error('加载创业红利比值失败:', e)
      setData({ points: [], latest: null })
    } finally {
      setLoading(false)
    }
  }

  const indexName = indexConfig.find((c) => c.code === selectedIndex)?.name || '上证指数'
  const points = data.points || []
  const latest = data.latest

  const toggleIndex = useCallback(() => setShowIndex((v) => !v), [])

  const getOption = () => {
    if (!points.length) return {}

    const dates = points.map((p) => p.date)
    const ratios = points.map((p) => p.ratio)
    const indexPrices = points.map((p) => p.index_raw ?? null)
    const validPrices = indexPrices.filter((v) => v !== null && v > 0)

    // 比值轴等分：先定步长，再让轴上下各留「半格」余量，
    // 这样最上和最下的刻度都不会贴在边框上（否则 0.3 会顶到底部）。
    const validRatios = ratios.filter((v) => v !== null && Number.isFinite(v))
    const rMin = validRatios.length ? Math.min(...validRatios) : 0
    const rMax = validRatios.length ? Math.max(...validRatios) : 1
    const wantLo = Math.min(rMin, ...REF_LINES)
    const wantHi = Math.max(rMax, ...REF_LINES)
    const rStep = niceAxisStep(Math.max(wantHi - wantLo, 0.05) / 6)
    const rDecimals = rStep < 0.1 ? 3 : 2
    const rLo = roundTo(Math.floor((wantLo - rStep * 0.5) / rStep + 1e-9) * rStep, rDecimals)
    const rHi = roundTo(Math.ceil((wantHi + rStep * 0.5) / rStep - 1e-9) * rStep, rDecimals)

    const pMin = validPrices.length ? Math.min(...validPrices) : 0
    const pMax = validPrices.length ? Math.max(...validPrices) : 1
    const pPad = (pMax - pMin || pMax * 0.1 || 1) * 0.5

    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        backgroundColor: 'rgba(255,255,255,0.95)',
        borderColor: '#e5e7eb',
        textStyle: { color: '#374151', fontSize: 12 },
        formatter: (params) => {
          if (!params || !params.length) return ''
          const idx = params[0].dataIndex
          const p = points[idx] || {}
          const chgColor = (p.ratio_chg || 0) >= 0 ? '#dc2626' : '#16a34a'
          let html = `<div style="font-weight:700;margin-bottom:4px">${formatDateFull((points.find(x => x.date === p.date) || {}).date_label || p.date)}</div>`
          html += `<div style="display:flex;justify-content:space-between;gap:16px">
            <span>创业红利比值</span>
            <span style="font-weight:700;color:${RATIO_COLOR}">${p.ratio != null ? Number(p.ratio).toFixed(4) : '-'}</span>
          </div>`
          html += `<div style="display:flex;justify-content:space-between;gap:16px">
            <span>区间变化</span>
            <span style="font-weight:700;color:${chgColor}">${fmtPct(p.ratio_chg)}</span>
          </div>`
          html += `<div style="display:flex;justify-content:space-between;gap:16px">
            <span>创业板指</span><span>${p.num_close != null ? Number(p.num_close).toFixed(2) : '-'}</span>
          </div>`
          html += `<div style="display:flex;justify-content:space-between;gap:16px">
            <span>中证红利</span><span>${p.den_close != null ? Number(p.den_close).toFixed(2) : '-'}</span>
          </div>`
          if (p.index_raw != null) {
            html += `<div style="display:flex;justify-content:space-between;gap:16px">
              <span>${indexName}</span><span style="color:${INDEX_COLOR}">${Number(p.index_raw).toFixed(2)}</span>
            </div>`
          }
          return html
        },
      },
      grid: { left: 55, right: 60, top: 20, bottom: 30 },
      xAxis: {
        type: 'category',
        data: dates,
        axisLabel: {
          fontSize: 10, color: '#9ca3af',
          formatter: (v) => {
            const row = points.find(x => x.date === v)
            return (row && row.date_label) || formatDate(v)
          },
        },
        axisLine: { lineStyle: { color: '#e5e7eb' } },
        axisTick: { show: false },
      },
      yAxis: [
        {
          type: 'value',
          name: '比值',
          min: rLo,
          max: rHi,
          interval: rStep,
          scale: true,
          nameTextStyle: { fontSize: 10, color: RATIO_COLOR },
          axisLabel: { fontSize: 10, color: '#9ca3af', formatter: (v) => Number(v).toFixed(rDecimals) },
          splitLine: { lineStyle: { color: '#f3f4f6' } },
          axisLine: { show: false },
          axisTick: { show: false },
        },
        {
          // 右轴只用来定标，不显示任何刻度/数值
          type: 'value',
          name: '',
          min: +(pMin - pPad).toFixed(2),
          max: +(pMax + pPad).toFixed(2),
          scale: true,
          position: 'right',
          axisLabel: { show: false },
          nameTextStyle: { show: false },
          splitLine: { show: false },
          axisLine: { show: false },
          axisTick: { show: false },
        },
      ],
      series: [
        {
          name: '创业红利比值',
          type: 'line',
          yAxisIndex: 0,
          data: ratios,
          symbol: 'none',
          smooth: true,
          lineStyle: { color: RATIO_COLOR, width: 2.5 },
          itemStyle: { color: RATIO_COLOR },
          areaStyle: {
            color: {
              type: 'linear', x: 0, y: 0, x2: 0, y2: 1,
              colorStops: [
                { offset: 0, color: 'rgba(14,165,233,0.20)' },
                { offset: 1, color: 'rgba(14,165,233,0.01)' },
              ],
            },
          },
          markLine: {
            silent: true,
            symbol: 'none',
            lineStyle: { color: '#9ca3af', type: 'dashed', width: 1 },
            label: {
              show: true,
              position: 'insideStartTop',
              fontSize: 10,
              color: '#9ca3af',
              formatter: (p) => Number(p.value).toFixed(1),
            },
            data: REF_LINES.map((v) => ({ yAxis: v })),
          },
        },
        {
          name: indexName,
          type: 'line',
          yAxisIndex: 1,
          data: showIndex ? indexPrices : [],
          symbol: 'none',
          smooth: true,
          lineStyle: { color: INDEX_COLOR, width: 2, type: 'dashed' },
          itemStyle: { color: INDEX_COLOR },
        },
      ],
    }
  }

  const chgColor = latest && latest.ratio_chg >= 0 ? '#dc2626' : '#16a34a'

  return (
    <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-6">
      <div className="flex items-center justify-between mb-4 flex-wrap gap-4">
        <div className="flex items-center space-x-4">
          <div className="w-1 h-5 bg-sky-500 rounded-full"></div>
          <h2 className="text-base font-black text-gray-900 tracking-tight">
            创业红利比值（创业板指 / 中证红利）
          </h2>
          <Segmented options={PERIOD_OPTIONS} value={period} onChange={setPeriod} size="small" />
        </div>
        <div className="flex items-center space-x-3 text-xs font-bold text-gray-500">
          {latest && (
            <span className="text-gray-600">
              当前
              <span className="ml-1 font-black" style={{ color: RATIO_COLOR }}>
                {Number(latest.ratio).toFixed(4)}
              </span>
              <span className="ml-2" style={{ color: chgColor }}>
                {fmtPct(latest.ratio_chg)}
              </span>
            </span>
          )}
          <button
            type="button"
            onClick={toggleIndex}
            title="点击切换显示/隐藏"
            className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
            style={{
              opacity: showIndex ? 1 : 0.35,
              background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit',
            }}
          >
            <span className="w-3 h-3 rounded-full mr-1.5" style={{ background: INDEX_COLOR }}></span>
            <span className={showIndex ? '' : 'line-through'}>{indexName}</span>
          </button>
          <Select
            value={selectedIndex}
            onChange={setSelectedIndex}
            size="small"
            style={{ width: 120 }}
            options={indexConfig.map((c) => ({ value: c.code, label: c.name }))}
          />
        </div>
      </div>

      {loading ? (
        <div className="h-[300px] flex items-center justify-center"><Spin /></div>
      ) : !points.length ? (
        <div className="h-[300px] flex items-center justify-center text-sm text-gray-400">
          暂无数据（需创业板指与中证红利同时有该区间的日线）
        </div>
      ) : (
        <div className="h-[300px] w-full">
          <ReactECharts option={getOption()} style={{ height: '100%', width: '100%' }} />
        </div>
      )}
    </div>
  )
}

export default IndexRatioChart
