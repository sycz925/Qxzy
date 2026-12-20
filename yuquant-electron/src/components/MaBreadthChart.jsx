import React, { useState, useEffect, useCallback, useMemo } from 'react'
import { Spin, Segmented, Select } from 'antd'
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, ReferenceLine } from 'recharts'
import { marketReviewApi, factorApi } from '../api'

const PERIOD_OPTIONS = [
  { value: 'day', label: '日' },
  { value: 'week', label: '周' },
  { value: 'month', label: '月' },
  { value: 'quarter', label: '季' },
  { value: 'year', label: '年' },
]

const formatDate = (dateStr) => {
  if (!dateStr) return dateStr
  const s = String(dateStr)
  if (s.length === 4 && /^\d{4}$/.test(s)) return s
  if (s.length === 7 && /^\d{4}-\d{2}$/.test(s)) return s
  if (s.length === 6 && /^\d{4}Q\d$/.test(s)) return s
  if (s.length === 7 && /^\d{4}W\d{2}$/.test(s)) return s
  if (s.length === 8 && /^\d{8}$/.test(s)) return `${s.slice(4,6)}-${s.slice(6,8)}`
  return s
}
const formatDateFull = (dateStr) => {
  if (!dateStr) return dateStr
  const s = String(dateStr)
  if (s.length === 8 && /^\d{8}$/.test(s)) return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`
  return formatDate(s)
}

const CustomTooltip = ({ active, payload, label }) => {
  if (active && payload && payload.length) {
    const rawData = payload[0]?.payload
    return (
      <div className="bg-white rounded-xl shadow-2xl border border-gray-100 p-3 min-w-[150px]">
        <p className="text-xs font-bold text-gray-400 uppercase mb-2 tracking-wider">{formatDateFull(rawData?.date_label || label)}</p>
        {payload.map((p, i) => {
          // 大盘指数显示原始值，其他显示百分比
          const isIndex = p.dataKey === 'index_value'
          const displayValue = isIndex ? rawData?.index_raw : p.value
          const suffix = isIndex ? '' : '%'
          return (
            <div key={i} className="flex items-center justify-between mb-1">
              <span style={{ color: p.color }} className="text-xs font-bold">{p.name}</span>
              <span style={{ color: p.color }} className="font-mono font-bold text-xs">
                {displayValue != null ? `${displayValue}${suffix}` : '-'}
              </span>
            </div>
          )
        })}
      </div>
    )
  }
  return null
}

function MaBreadthChart({ endDate }) {
  const [data, setData] = useState([])
  const [loading, setLoading] = useState(true)
  const [period, setPeriod] = useState('day')
  const [indexConfig, setIndexConfig] = useState([])
  const [selectedIndex, setSelectedIndex] = useState('')
  const [initialized, setInitialized] = useState(false)
  // 图例点击切换系列显示（key: ma50_pct / ma250_pct / ma20_pct / index_value）
  const [hiddenSeries, setHiddenSeries] = useState([])
  const toggleSeries = useCallback((key) => {
    setHiddenSeries(prev => prev.includes(key) ? prev.filter(k => k !== key) : [...prev, key])
  }, [])

  useEffect(() => {
    loadIndices()
  }, [])

  useEffect(() => {
    if (initialized) {
      loadData()
    }
  }, [period, selectedIndex, initialized, endDate])

  const loadIndices = async () => {
    try {
      const res = await factorApi.getIndices({ filter_mode: 'enabled' })
      const indices = res.items || res.indices || res.data || []
      if (indices.length > 0) {
        setIndexConfig(indices)
        setSelectedIndex(indices[0].code)
      }
    } catch (e) {
      console.error('加载指数列表失败:', e)
    } finally {
      setInitialized(true)
    }
  }

  const loadData = useCallback(async () => {
    setLoading(true)
    try {
      const res = await marketReviewApi.getBaseData({ type: 'ma', period, index_code: selectedIndex || undefined, end_date: endDate || undefined })
      setData(res.data || [])
    } catch (e) {
      console.error('加载MA占比数据失败:', e)
    } finally {
      setLoading(false)
    }
  }, [period, selectedIndex, endDate])

  const indexName = indexConfig.find(c => c.code === selectedIndex)?.name || ''

  // 周线标签：后端给出 date_label（202611W5），比 ISO 周键 2026W48 更直观
  const dateLabels = useMemo(() => {
    const m = {}
    data.forEach((d) => { if (d.date_label) m[d.date] = d.date_label })
    return m
  }, [data])

  return (
    <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-3 md:p-6">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between mb-3 md:mb-4 gap-2 md:gap-4">
        <div className="flex items-center space-x-3">
          <div className="w-1 h-4 md:h-5 bg-teal-500 rounded-full"></div>
          <h2 className="text-sm md:text-base font-black text-gray-900 tracking-tight">均线占比趋势</h2>
          <Segmented options={PERIOD_OPTIONS} value={period} onChange={setPeriod} size="small" />
        </div>
        <div className="flex items-center justify-between md:space-x-4">
          <div className="flex items-center space-x-2 md:space-x-3 text-[10px] md:text-xs font-bold text-gray-500">
            <button type="button" onClick={() => toggleSeries('ma50_pct')} title="点击切换显示/隐藏"
              className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
              style={{ opacity: hiddenSeries.includes('ma50_pct') ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}>
              <span className="w-2.5 h-2.5 md:w-3 md:h-3 rounded-full bg-blue-500 mr-1 md:mr-1.5"></span>
              <span className={hiddenSeries.includes('ma50_pct') ? 'line-through' : ''}>MA50</span>
            </button>
            <button type="button" onClick={() => toggleSeries('ma250_pct')} title="点击切换显示/隐藏"
              className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
              style={{ opacity: hiddenSeries.includes('ma250_pct') ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}>
              <span className="w-2.5 h-2.5 md:w-3 md:h-3 rounded-full bg-emerald-500 mr-1 md:mr-1.5"></span>
              <span className={hiddenSeries.includes('ma250_pct') ? 'line-through' : ''}>MA250</span>
            </button>
            <button type="button" onClick={() => toggleSeries('ma20_pct')} title="点击切换显示/隐藏"
              className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
              style={{ opacity: hiddenSeries.includes('ma20_pct') ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}>
              <span className="w-2.5 h-2.5 md:w-3 md:h-3 rounded-full bg-purple-500 mr-1 md:mr-1.5"></span>
              <span className={hiddenSeries.includes('ma20_pct') ? 'line-through' : ''}>MA20</span>
            </button>
            {selectedIndex && (
              <button type="button" onClick={() => toggleSeries('index_value')} title="点击切换显示/隐藏"
                className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
                style={{ opacity: hiddenSeries.includes('index_value') ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}>
                <span className="w-2.5 h-2.5 md:w-3 md:h-3 rounded-full bg-orange-400 mr-1 md:mr-1.5"></span>
                <span className={hiddenSeries.includes('index_value') ? 'line-through' : ''}>{indexName}</span>
              </button>
            )}
          </div>
          <Select value={selectedIndex} onChange={setSelectedIndex} size="small" className="w-28 md:w-32 flex-shrink-0"
            options={indexConfig.map(c => ({ value: c.code, label: c.name }))} />
        </div>
      </div>

      {loading ? (
        <div className="h-[200px] md:h-[280px] flex items-center justify-center">
          <Spin />
        </div>
      ) : (
        <div className="h-[200px] md:h-[280px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 10, right: 10, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#f3f4f6" />
              <XAxis dataKey="date" tick={{ fontSize: 10, fill: '#9ca3af', fontWeight: 600 }}
                tickFormatter={(v) => dateLabels[v] || formatDate(v)} axisLine={false} tickLine={false}
                interval={Math.floor(data.length / 6)} />
              <YAxis yAxisId="pct" domain={[0, 100]} tick={{ fontSize: 10, fill: '#9ca3af', fontWeight: 600 }}
                tickFormatter={(val) => `${val}%`} axisLine={false} tickLine={false} width={35} />
              {data.some(d => d.index_value != null) && (
                <YAxis yAxisId="idx" orientation="right" hide />
              )}
              <Tooltip content={<CustomTooltip />} />
              <ReferenceLine yAxisId="pct" y={80} stroke="#ef4444" strokeDasharray="8 8" strokeWidth={1}
                label={{ value: '80%警戒', position: 'insideTopRight', fill: '#ef4444', fontSize: 9, fontWeight: 700 }} />
              <ReferenceLine yAxisId="pct" y={20} stroke="#22c55e" strokeDasharray="8 8" strokeWidth={1}
                label={{ value: '20%超跌', position: 'insideBottomRight', fill: '#22c55e', fontSize: 9, fontWeight: 700 }} />
              <Line yAxisId="pct" type="monotone" dataKey="ma50_pct" stroke="#3b82f6" strokeWidth={2} dot={false}
                activeDot={{ r: 4, strokeWidth: 0, fill: '#3b82f6' }} name="MA50占比" hide={hiddenSeries.includes('ma50_pct')} />
              <Line yAxisId="pct" type="monotone" dataKey="ma250_pct" stroke="#10b981" strokeWidth={1.5} dot={false}
                activeDot={{ r: 3, strokeWidth: 0, fill: '#10b981' }} name="MA250占比" hide={hiddenSeries.includes('ma250_pct')} />
              <Line yAxisId="pct" type="monotone" dataKey="ma20_pct" stroke="#a855f7" strokeWidth={1.5} dot={false}
                activeDot={{ r: 3, strokeWidth: 0, fill: '#a855f7' }} name="MA20占比" hide={hiddenSeries.includes('ma20_pct')} />
              {data.some(d => d.index_value != null) && (
                <Line yAxisId="pct" type="monotone" dataKey="index_value" stroke="#fbbf24" strokeWidth={1.5} dot={false}
                  strokeDasharray="8 4" strokeOpacity={0.8} name={indexName} hide={hiddenSeries.includes('index_value')} />
              )}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  )
}

export default MaBreadthChart
