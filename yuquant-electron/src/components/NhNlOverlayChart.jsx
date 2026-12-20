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

const formatDate = (dateStr) => {
  if (!dateStr) return dateStr
  const s = String(dateStr)
  if (s.length === 4 && /^\d{4}$/.test(s)) return s
  if (s.length === 7 && /^\d{4}Q\d$/.test(s)) return s
  if (s.length === 7 && /^\d{4}W\d{2}$/.test(s)) return s
  if (s.length === 7 && /^\d{4}-\d{2}$/.test(s)) return s
  if (s.length === 8 && /^\d{8}$/.test(s)) return `${s.slice(4,6)}-${s.slice(6,8)}`
  return s
}
const formatDateFull = (dateStr) => {
  if (!dateStr) return dateStr
  const s = String(dateStr)
  if (s.length === 8 && /^\d{8}$/.test(s)) return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`
  return formatDate(s)
}

function NhNlOverlayChart({ endDate }) {
  const [data, setData] = useState([])
  const [loading, setLoading] = useState(true)
  const [indexConfig, setIndexConfig] = useState([])
  const [selectedIndex, setSelectedIndex] = useState('000001')
  const [period, setPeriod] = useState('day')
  // 图例点击切换系列显示（key: nh250 / nh3m / nh1m / index）
  const [hiddenSeries, setHiddenSeries] = useState([])
  const toggleSeries = useCallback((key) => {
    setHiddenSeries(prev => prev.includes(key) ? prev.filter(k => k !== key) : [...prev, key])
  }, [])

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
      const res = await marketReviewApi.getBaseData({ type: 'nh-nl', period, index_code: selectedIndex, end_date: endDate || undefined })
      setData(res?.data || [])
    } catch (e) {
      console.error('加载NH-NL数据失败:', e)
    } finally {
      setLoading(false)
    }
  }

  const indexName = indexConfig.find(c => c.code === selectedIndex)?.name || '上证指数'

  const getOption = () => {
    // 周期聚合已由后端 /api/market-review/base-data 完成（周/月/季/年直接返回聚合后的点），
    // 这里不能再聚合一次，否则会把「周合计」再合并成桶，日期键还会解析失败。
    const displayData = data
    if (!displayData.length) return {}

    const dates = displayData.map(d => d.date)
    const labelOf = (v) => {
      const row = displayData.find(x => x.date === v)
      return (row && row.date_label) || formatDate(v)
    }
    const fullLabelOf = (v) => {
      const row = displayData.find(x => x.date === v)
      return formatDateFull((row && row.date_label) || v)
    }
    const nhNlRaw = displayData.map(d => (d.nh || 0) - (d.nl || 0))
    const nhNl3m = displayData.map(d => (d.nh_3m || 0) - (d.nl_3m || 0))
    const nhNl1m = displayData.map(d => (d.nh_1m || 0) - (d.nl_1m || 0))
    const indexPrices = displayData.map(d => d.index_raw || 0).filter(v => v > 0)

    // 大盘指数动态极值 + 50%缓冲
    const minPrice = Math.min(...indexPrices)
    const maxPrice = Math.max(...indexPrices)
    const priceGap = maxPrice - minPrice
    const yAxisMin = Math.floor(minPrice - priceGap * 0.5)
    const yAxisMax = Math.ceil(maxPrice + priceGap * 0.5)

    // NH-NL 对称极值（零轴居中）
    const allNlValues = [...nhNlRaw, ...nhNl3m, ...nhNl1m]
    const nhNlMax = Math.max(...allNlValues.map(v => Math.abs(v)), 100)
    const nhNlYMin = -nhNlMax
    const nhNlYMax = nhNlMax

    return {
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'cross' },
        backgroundColor: 'rgba(255,255,255,0.95)',
        borderColor: '#e5e7eb',
        textStyle: { color: '#374151', fontSize: 12 },
        formatter: (params) => {
          if (!params.length) return ''
          const date = params[0].axisValue
          let html = `<div style="font-weight:700;margin-bottom:4px">${fullLabelOf(date)}</div>`
          params.forEach(p => {
            if (p.seriesName === '_zero') return
            let raw, color
            if (p.seriesName === 'NH-NL (250日)') {
              raw = nhNlRaw[p.dataIndex]
              color = raw >= 0 ? '#ef4444' : '#22c55e'
            } else if (p.seriesName === 'NH-NL (3个月)') {
              raw = nhNl3m[p.dataIndex]
              color = raw >= 0 ? '#f97316' : '#14b8a6'
            } else if (p.seriesName === 'NH-NL (1个月)') {
              raw = nhNl1m[p.dataIndex]
              color = raw >= 0 ? '#a855f7' : '#7c3aed'
            } else {
              raw = p.value
              color = '#f59e0b'
            }
            html += `<div style="display:flex;justify-content:space-between;gap:16px">
              <span>${p.seriesName}</span>
              <span style="font-weight:700;color:${color}">${p.value != null ? p.value.toFixed(0) : '-'}</span>
            </div>`
          })
          return html
        }
      },
      legend: {
        data: ['NH-NL (250日)', 'NH-NL (3个月)', 'NH-NL (1个月)', indexName],
        selected: {
          'NH-NL (250日)': !hiddenSeries.includes('nh250'),
          'NH-NL (3个月)': !hiddenSeries.includes('nh3m'),
          'NH-NL (1个月)': !hiddenSeries.includes('nh1m'),
          [indexName]: !hiddenSeries.includes('index'),
        },
        top: 5,
        textStyle: { fontSize: 11, color: '#6b7280' }
      },
      grid: { left: 55, right: 15, top: 35, bottom: 30 },
      xAxis: { type: 'category', data: dates, axisLabel: { fontSize: 10, color: '#9ca3af', formatter: (v) => labelOf(v) }, axisLine: { lineStyle: { color: '#e5e7eb' } }, axisTick: { show: false } },
      yAxis: [
        {
          type: 'value', name: 'NH-NL',
          min: nhNlYMin, max: nhNlYMax,
          nameTextStyle: { fontSize: 10, color: '#6b7280' },
          axisLabel: { fontSize: 10, color: '#9ca3af' },
          splitLine: { lineStyle: { color: '#f3f4f6' } },
          axisLine: { show: false }, axisTick: { show: false }
        },
        {
          type: 'value', name: indexName,
          min: yAxisMin, max: yAxisMax, scale: true,
          position: 'right',
          nameTextStyle: { fontSize: 10, color: '#f59e0b' },
          axisLabel: { fontSize: 10, color: '#f59e0b' },
          splitLine: { show: false },
          axisLine: { show: false }, axisTick: { show: false }
        }
      ],
      series: [
        { name: 'NH-NL (250日)', type: 'line', yAxisIndex: 0, data: nhNlRaw, lineStyle: { color: '#6366f1', width: 2.5 }, itemStyle: { color: '#6366f1' }, symbol: 'none', smooth: true, areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1, colorStops: [{ offset: 0, color: 'rgba(99,102,241,0.15)' }, { offset: 1, color: 'rgba(99,102,241,0.01)' }] } } },
        { name: 'NH-NL (3个月)', type: 'line', yAxisIndex: 0, data: nhNl3m, lineStyle: { color: '#f97316', width: 2 }, itemStyle: { color: '#f97316' }, symbol: 'none', smooth: true },
        { name: 'NH-NL (1个月)', type: 'line', yAxisIndex: 0, data: nhNl1m, lineStyle: { color: '#a855f7', width: 1.5 }, itemStyle: { color: '#a855f7' }, symbol: 'none', smooth: true },
        { name: indexName, type: 'line', yAxisIndex: 1, data: displayData.map(d => d.index_raw || null), lineStyle: { color: '#f59e0b', width: 2, type: 'dashed' }, itemStyle: { color: '#f59e0b' }, symbol: 'none', smooth: true },
        { name: '_zero', type: 'line', data: [], markLine: { silent: true, symbol: 'none', lineStyle: { color: '#9ca3af', type: 'solid', width: 1 }, data: [{ yAxis: 0 }], label: { show: true, position: 'end', formatter: '0', fontSize: 10, color: '#9ca3af' } } }
      ]
    }
  }

  return (
    <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-6">
      <div className="flex items-center justify-between mb-4 flex-wrap gap-4">
        <div className="flex items-center space-x-4">
          <div className="w-1 h-5 bg-rose-500 rounded-full"></div>
          <h2 className="text-base font-black text-gray-900 tracking-tight">新高新低指数（NH-NL）</h2>
          <Segmented options={PERIOD_OPTIONS} value={period} onChange={setPeriod} size="small" />
        </div>
        <div className="flex items-center space-x-3 text-xs font-bold text-gray-500">
          <button type="button" onClick={() => toggleSeries('nh250')} title="点击切换显示/隐藏"
            className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
            style={{ opacity: hiddenSeries.includes('nh250') ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}>
            <span className="w-3 h-3 rounded-full bg-indigo-500 mr-1.5"></span>
            <span className={hiddenSeries.includes('nh250') ? 'line-through' : ''}>NH-NL (250日)</span>
          </button>
          <button type="button" onClick={() => toggleSeries('nh3m')} title="点击切换显示/隐藏"
            className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
            style={{ opacity: hiddenSeries.includes('nh3m') ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}>
            <span className="w-3 h-3 rounded-full bg-orange-500 mr-1.5"></span>
            <span className={hiddenSeries.includes('nh3m') ? 'line-through' : ''}>NH-NL (3个月)</span>
          </button>
          <button type="button" onClick={() => toggleSeries('nh1m')} title="点击切换显示/隐藏"
            className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
            style={{ opacity: hiddenSeries.includes('nh1m') ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}>
            <span className="w-3 h-3 rounded-full bg-purple-500 mr-1.5"></span>
            <span className={hiddenSeries.includes('nh1m') ? 'line-through' : ''}>NH-NL (1个月)</span>
          </button>
          <button type="button" onClick={() => toggleSeries('index')} title="点击切换显示/隐藏"
            className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
            style={{ opacity: hiddenSeries.includes('index') ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}>
            <span className="w-3 h-3 rounded-full bg-amber-500 mr-1.5"></span>
            <span className={hiddenSeries.includes('index') ? 'line-through' : ''}>{indexName}</span>
          </button>
          <Select value={selectedIndex} onChange={setSelectedIndex} size="small" style={{ width: 120 }}
            options={indexConfig.map(c => ({ value: c.code, label: c.name }))} />
        </div>
      </div>

      {loading ? (
        <div className="h-[300px] flex items-center justify-center"><Spin /></div>
      ) : (
        <div className="h-[300px] w-full">
          <ReactECharts
            option={getOption()}
            onEvents={{
              // 内置图例点击时回写 state，保证内置图例与自定义图例状态一致
              legendselectchanged: (params) => {
                const sel = params?.selected || {}
                const hidden = []
                if (sel['NH-NL (250日)'] === false) hidden.push('nh250')
                if (sel['NH-NL (3个月)'] === false) hidden.push('nh3m')
                if (sel['NH-NL (1个月)'] === false) hidden.push('nh1m')
                if (sel[indexName] === false) hidden.push('index')
                setHiddenSeries(hidden)
              }
            }}
            style={{ height: '100%', width: '100%' }}
          />
        </div>
      )}
    </div>
  )
}

export default NhNlOverlayChart
