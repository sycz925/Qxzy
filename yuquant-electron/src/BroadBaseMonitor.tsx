/**
 * BroadBaseMonitor —— 1:1 移植上游 app/client/src/pages/BroadBaseMonitor.jsx（tag 1.0.0 @ 4625565）
 *
 * 进程适配差异（仅传输层）：
 *   etfApi.broadBaseMonitor(params)      → marketApi.broadBaseMonitor(params)
 *   etfApi.broadBaseSyncTask(params)     → marketApi.broadBaseSync(params)
 *   taskApi.getStatus(taskId)            → electronApi.callPython('task:getStatus', {task_id})
 * 业务口径（常量、chartRows 摊平、yAxis 刻度、汇总表列、1.5s 轮询）完全照上游。
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Button, DatePicker, Empty, Segmented, Select, Spin, Table, Tooltip, message } from 'antd'
import { SyncOutlined } from '@ant-design/icons'
import {
  CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis,
} from 'recharts'
import dayjs from 'dayjs'
import marketApi from './api/marketApi'
import BackButton from './components/BackButton'
import { electronApi } from './hooks/useElectronAPI'

const COLORS: Record<string, string> = {
  510300: '#3b82f6',
  510500: '#f59e0b',
  588000: '#a855f7',
  159915: '#10b981',
}
const INDEX_COLOR = '#475569'

const MODES = [
  { value: 'chg', label: '份额变化率' },
  { value: 'shares', label: '份额(亿份)' },
  { value: 'scale', label: '规模(亿元)' },
]
const RANGE_PRESETS = [
  { label: '近3月', days: 90 },
  { label: '近6月', days: 180 },
  { label: '近1年', days: 365 },
  { label: '近3年', days: 365 * 3 },
  { label: '全部', days: null },
]
const INDEX_OPTIONS = [
  { value: '000300', label: '沪深300' },
  { value: '000905', label: '中证500' },
  { value: '000688', label: '科创50' },
  { value: '399006', label: '创业板指' },
  { value: '000001', label: '上证指数' },
  { value: '399106', label: '深圳综指' },
  { value: '880003', label: '平均股价' },
  { value: '880823', label: '微盘股' },
]

const fmtDate = (v: any) => {
  const s = String(v || '')
  return s.length === 8 ? `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}` : s
}
const fmtNum = (v: any, digits = 2) =>
  v === null || v === undefined || Number.isNaN(v) ? '-' : Number(v).toFixed(digits)
const chgColor = (v: any) => (v === null || v === undefined ? '#6b7280' : v >= 0 ? '#dc2626' : '#16a34a')

const NICE_LADDER = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10]
const niceAxisStep = (raw: number) => {
  if (!Number.isFinite(raw) || raw <= 0) return 1
  const mag = Math.pow(10, Math.floor(Math.log10(raw)))
  const norm = raw / mag
  const scaled = NICE_LADDER.find((v) => norm <= v) ?? 10
  return scaled * mag
}

const CustomTooltip = ({ active, payload, label, unit }: any) => {
  if (!active || !payload || !payload.length) return null
  return (
    <div className="bg-white rounded-xl shadow-2xl border border-gray-100 p-3 min-w-[150px]">
      <p className="text-xs font-bold text-gray-400 uppercase mb-2 tracking-wider">{label}</p>
      {payload.map((p: any, i: number) => (
        <div key={i} className="flex items-center justify-between mb-1 gap-4">
          <span style={{ color: p.color }} className="text-xs font-bold">{p.name}</span>
          <span style={{ color: p.color }} className="font-mono font-bold text-xs">
            {p.value == null ? '-' : `${p.value}${unit === '%' ? '%' : ` ${unit}`}`}
          </span>
        </div>
      ))}
    </div>
  )
}

function BroadBaseMonitor() {
  const [mode, setMode] = useState('chg')
  const [indexCode, setIndexCode] = useState('000300')
  const [hiddenSeries, setHiddenSeries] = useState<string[]>([])
  const [range, setRange] = useState<any[]>([dayjs().subtract(1, 'year'), dayjs()])
  const [data, setData] = useState<any>(null)
  // 挂载后立刻发起首屏请求：首帧就是 loading，避免先闪空表格/空态
  const [loading, setLoading] = useState(true)
  const [syncing, setSyncing] = useState(false)
  const [syncTask, setSyncTask] = useState<any>(null)
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null)

  const load = useCallback(async (r: any, idx: string) => {
    setLoading(true)
    try {
      const params: any = { index_code: idx || '000300' }
      if (r && r[0] && r[1]) {
        params.start_date = r[0].format('YYYYMMDD')
        params.end_date = r[1].format('YYYYMMDD')
      }
      const res = await marketApi.broadBaseMonitor(params)
      setData(res)
    } catch (err: any) {
      message.error(`加载宽基份额失败: ${err?.response?.data?.detail || err.message}`)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load(range, indexCode) }, [load, range, indexCode])

  const stopPolling = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current)
      pollRef.current = null
    }
  }, [])
  useEffect(() => stopPolling, [stopPolling])

  // 轮询任务中心进度（与上游 /calendar/task/:id 等价 → task:getStatus RPC）
  const startPolling = useCallback((taskId: string) => {
    stopPolling()
    pollRef.current = setInterval(async () => {
      try {
        const status = await electronApi.callPython('task:getStatus', { task_id: taskId })
        if (!status) return
        setSyncTask(status)
        if (status.status === 'completed') {
          stopPolling()
          setSyncing(false)
          setSyncTask(null)
          message.success(status.message || '宽基份额同步完成')
          load(range, indexCode)
        } else if (status.status === 'failed' || status.status === 'cancelled') {
          stopPolling()
          setSyncing(false)
          setSyncTask(null)
          message.error(status.message || (status.status === 'failed' ? '同步失败' : '同步已取消'))
        }
      } catch (err) {
        console.warn('[BroadBaseMonitor] 轮询任务状态失败:', err)
      }
    }, 1500)
  }, [stopPolling, load, range, indexCode])

  const handleSync = useCallback(async () => {
    setSyncing(true)
    try {
      const params: any = {}
      if (range && range[0] && range[1]) {
        params.start_date = range[0].format('YYYYMMDD')
        params.end_date = range[1].format('YYYYMMDD')
      }
      const res = await marketApi.broadBaseSync(params)
      if (!res?.task_id) {
        setSyncing(false)
        message.warning(res?.message || '无法启动同步任务')
        return
      }
      setSyncTask({ status: 'running', current_step: 0, steps: [] })
      startPolling(res.task_id)
    } catch (err: any) {
      setSyncing(false)
      message.error(`启动同步失败: ${err?.response?.data?.detail || err.message}`)
    }
  }, [startPolling, range])

  const syncProgress = useMemo(() => {
    if (!syncing || !syncTask) return ''
    const steps = syncTask.steps || []
    const idx = syncTask.current_step ?? 0
    const step = steps[idx]
    if (!step) return '正在准备…'
    const total = step.total_count || 0
    const done = step.completed_count || 0
    const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0
    return `第 ${idx + 1}/${Math.max(steps.length, 1)} 步 ${step.name || ''} ${done}/${total}${total > 0 ? ` (${pct}%)` : ''}`
  }, [syncing, syncTask])

  const codes = data?.codes || []
  const refIndex = data?.index_code || indexCode
  const refIndexName = INDEX_OPTIONS.find((o) => o.value === refIndex)?.label || refIndex

  const toggleSeries = useCallback((key: string) => {
    setHiddenSeries((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]))
  }, [])

  const chartRows = useMemo(() => {
    const series = data?.series || []
    if (!series.length) return []
    const firstShares: Record<string, number> = {}
    const firstIndex: Record<string, number> = {}
    for (const point of series) {
      for (const item of codes) {
        const value = point.shares?.[item.code]
        if (value && firstShares[item.code] === undefined) firstShares[item.code] = value
      }
      const idx = point.index?.[refIndex]
      if (idx && firstIndex[refIndex] === undefined) firstIndex[refIndex] = idx
    }
    return series.map((point: any) => {
      const row: any = { date: fmtDate(point.trade_date) }
      for (const item of codes) {
        const shares = point.shares?.[item.code]
        const close = point.close?.[item.code]
        if (shares) {
          const base = firstShares[item.code]
          row[`${item.code}_chg`] = base ? +(((shares - base) / base) * 100).toFixed(2) : null
          row[`${item.code}_shares`] = +(shares / 1e8).toFixed(2)
          row[`${item.code}_scale`] = close ? +((shares * close) / 1e8).toFixed(2) : null
        }
      }
      const idx = point.index?.[refIndex]
      if (idx && firstIndex[refIndex]) {
        row.index_chg = +(((idx - firstIndex[refIndex]) / firstIndex[refIndex]) * 100).toFixed(2)
      }
      return row
    })
  }, [data, codes, refIndex])

  const summaryColumns = useMemo(() => {
    const base: any[] = [
      {
        title: 'ETF', dataIndex: 'code', key: 'code', fixed: 'left', width: 190,
        render: (v: string, row: any) => {
          const dimmed = hiddenSeries.includes(v)
          return (
            <div className="flex items-center space-x-2" style={{ opacity: dimmed ? 0.35 : 1 }}>
              <span className="inline-block rounded-full" style={{ width: 10, height: 10, background: COLORS[v] || '#9ca3af' }} />
              <div>
                <div className="text-sm font-medium">{row.name}</div>
                <div className="text-xs text-gray-500">{v} · {row.benchmark?.name || '-'}</div>
              </div>
            </div>
          )
        },
      },
      {
        title: '份额(亿份)', dataIndex: 'shares_yi', key: 'shares_yi', width: 100, align: 'right',
        render: (v: any) => (v === null || v === undefined ? '-' : Number(v).toFixed(2)),
      },
      {
        title: '规模(亿元)', dataIndex: 'scale_yi', key: 'scale_yi', width: 110, align: 'right',
        render: (v: any) => (v === null || v === undefined ? '-' : Number(v).toFixed(1)),
      },
    ]
    const win = [1, 5, 20, 60].map((w) => ({
      title: `${w}日`, dataIndex: `chg_${w}d`, key: `chg_${w}d`, width: 82, align: 'right',
      render: (v: any) => (
        <span style={{ color: chgColor(v) }}>{v === null || v === undefined ? '-' : `${v > 0 ? '+' : ''}${fmtNum(v)}%`}</span>
      ),
    }))
    const flow = [5, 20].map((w) => ({
      title: `近${w}日净流入(亿)`, dataIndex: `inflow_${w}d`, key: `inflow_${w}d`, width: 130, align: 'right',
      render: (v: any) => (
        <span style={{ color: chgColor(v) }}>{v === null || v === undefined ? '-' : `${v > 0 ? '+' : ''}${fmtNum(v)}`}</span>
      ),
    }))
    return [
      ...base, ...win, ...flow,
      {
        title: '基准20日', dataIndex: 'benchmark_chg_20d', key: 'benchmark_chg_20d', width: 100, align: 'right',
        render: (v: any) => (
          <span style={{ color: chgColor(v) }}>{v === null || v === undefined ? '-' : `${v > 0 ? '+' : ''}${fmtNum(v)}%`}</span>
        ),
      },
    ]
  }, [hiddenSeries])

  const showIndexLine = mode === 'chg'

  const yAxis = useMemo(() => {
    const fallback = { domain: ['auto', 'auto'] as any[], tickCount: 5 }
    if (!chartRows.length) return fallback
    const suffix = mode === 'chg' ? '_chg' : mode === 'shares' ? '_shares' : '_scale'
    const keys = codes
      .filter((item: any) => !hiddenSeries.includes(item.code))
      .map((item: any) => `${item.code}${suffix}`)
    if (showIndexLine && !hiddenSeries.includes('index_chg')) keys.push('index_chg')
    let lo = Infinity
    let hi = -Infinity
    for (const row of chartRows) {
      for (const key of keys) {
        const v = row[key]
        if (typeof v === 'number' && Number.isFinite(v)) {
          if (v < lo) lo = v
          if (v > hi) hi = v
        }
      }
    }
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return fallback
    if (mode === 'chg') {
      lo = Math.min(lo, 0)
      hi = Math.max(hi, 0)
    }
    const span = Math.max(hi - lo, mode === 'chg' ? 4 : 1)
    const step = niceAxisStep(span / 5)
    let min = Math.floor(lo / step) * step
    let max = Math.ceil(hi / step) * step
    if (hi > max - step * 0.08) max += step
    if (lo < min + step * 0.08 || min > lo) min -= step
    const tickCount = Math.max(2, Math.round((max - min) / step))
    return { domain: [+min.toFixed(4), +max.toFixed(4)], tickCount }
  }, [chartRows, mode, codes, hiddenSeries, showIndexLine])

  const unit = mode === 'chg' ? '%' : mode === 'shares' ? '亿份' : '亿元'
  const modeLabel = MODES.find((m) => m.value === mode)?.label || ''
  const indexMissing = useMemo(
    () => showIndexLine && chartRows.length > 0 && chartRows.every((r: any) => r.index_chg === null || r.index_chg === undefined),
    [showIndexLine, chartRows],
  )

  const legendButton = (key: string, color: string, name: string) => {
    const hidden = hiddenSeries.includes(key)
    return (
      <button
        key={key}
        type="button"
        onClick={() => toggleSeries(key)}
        title="点击切换显示/隐藏"
        className="flex items-center cursor-pointer select-none transition-opacity hover:opacity-70"
        style={{ opacity: hidden ? 0.35 : 1, background: 'none', border: 'none', padding: 0, font: 'inherit', color: 'inherit' }}
      >
        <span className="w-2.5 h-2.5 md:w-3 md:h-3 rounded-full mr-1 md:mr-1.5"
          style={{ background: hidden ? '#d1d5db' : color, display: 'inline-block' }} />
        <span className={hidden ? 'line-through' : ''}>{name}</span>
      </button>
    )
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <BackButton fallback="/etf" />
        <span className="text-xs text-gray-500">
          {data?.start_date
            ? `数据区间 ${fmtDate(data.start_date)} ~ ${fmtDate(data.end_date)}${data.series?.length ? ` · ${data.series.length} 个交易日` : ''}`
            : '加载中…'}
        </span>
      </div>

      <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-3 md:p-6">
        <div className="flex flex-col md:flex-row md:items-center md:justify-between mb-3 md:mb-4 gap-2 md:gap-4">
          <div className="flex items-center space-x-3">
            <div className="w-1 h-4 md:h-5 bg-teal-500 rounded-full" />
            <h2 className="text-sm md:text-base font-black text-gray-900 tracking-tight">宽基份额</h2>
            <Segmented options={MODES} value={mode} onChange={(v) => setMode(v as string)} size="small" />
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2 md:space-x-4">
            <div className="flex flex-wrap items-center gap-x-2 md:space-x-3 text-[10px] md:text-xs font-bold text-gray-500">
              {codes.map((item: any) => legendButton(item.code, COLORS[item.code] || '#9ca3af', item.name))}
              {showIndexLine && legendButton('index_chg', INDEX_COLOR, refIndexName)}
            </div>
            <Tooltip title={showIndexLine ? '叠加的参照指数' : '切换到「份额变化率」后生效'}>
              <Select value={refIndex} onChange={setIndexCode} size="small"
                className="w-24 md:w-28 flex-shrink-0" options={INDEX_OPTIONS} disabled={!showIndexLine} />
            </Tooltip>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 mb-3">
          <DatePicker.RangePicker value={range as any}
            onChange={(v: any) => setRange(v || [dayjs().subtract(1, 'year'), dayjs()])}
            allowClear={false} size="small" />
          <div className="flex items-center gap-1">
            {RANGE_PRESETS.map((p) => (
              <Button key={p.label} size="small" type="text"
                onClick={() => setRange(p.days ? [dayjs().subtract(p.days, 'day'), dayjs()] : [dayjs('2019-01-01'), dayjs()])}>
                {p.label}
              </Button>
            ))}
          </div>
          <Button size="small" icon={<SyncOutlined />} loading={syncing} onClick={handleSync} style={{ marginLeft: 'auto' }}>
            {syncing ? '同步中…' : '同步份额'}
          </Button>
          {syncing && syncProgress && (
            <span style={{ fontSize: 11, color: '#0891b2', marginLeft: 6 }}>{syncProgress}</span>
          )}
        </div>

        {indexMissing && (
          <p className="text-[11px] mb-2" style={{ color: '#d97706' }}>
            参照指数 {refIndex} 无数据：后端服务仍是旧版本（不返回该指数），重启后端后即可显示。
          </p>
        )}

        <p className="text-[11px] text-gray-400 mb-2">
          {modeLabel}（{unit}）{showIndexLine ? ` · 虚线为 ${refIndexName} 参照` : ''} ·
          份额增加 = 场内资金真金白银申购，减少 = 赎回；净流入为「份额变化 × 收盘价」估算值
        </p>

        {loading && !chartRows.length ? (
          <div className="h-[240px] md:h-[360px] flex items-center justify-center"><Spin /></div>
        ) : chartRows.length ? (
          <div className="h-[240px] md:h-[360px] w-full">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartRows} margin={{ top: 10, right: 10, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#f3f4f6" />
                <XAxis dataKey="date" tick={{ fontSize: 10, fill: '#9ca3af', fontWeight: 600 }}
                  axisLine={false} tickLine={false} interval={Math.max(0, Math.floor(chartRows.length / 7))} />
                <YAxis tick={{ fontSize: 10, fill: '#9ca3af', fontWeight: 600 }}
                  axisLine={false} tickLine={false} width={42}
                  domain={yAxis.domain} tickCount={yAxis.tickCount} allowDataOverflow={false}
                  tickFormatter={(val: any) => (mode === 'chg' ? `${+Number(val).toFixed(2)}%` : String(+Number(val).toFixed(2)))} />
                <ChartTooltip content={<CustomTooltip unit={unit} />} />
                {mode === 'chg' && <ReferenceLine y={0} stroke="#e5e7eb" strokeWidth={1} />}
                {codes.map((item: any, idx: number) => (
                  <Line key={item.code} type="basis"
                    dataKey={mode === 'chg' ? `${item.code}_chg` : mode === 'shares' ? `${item.code}_shares` : `${item.code}_scale`}
                    stroke={COLORS[item.code] || '#9ca3af'} strokeWidth={idx === 0 ? 2 : 1.5}
                    dot={false} activeDot={{ r: idx === 0 ? 4 : 3, strokeWidth: 0, fill: COLORS[item.code] || '#9ca3af' }}
                    connectNulls name={item.name} isAnimationActive={false} hide={hiddenSeries.includes(item.code)} />
                ))}
                {showIndexLine && (
                  <Line type="basis" dataKey="index_chg" stroke={INDEX_COLOR} strokeWidth={1.5}
                    strokeDasharray="8 4" strokeOpacity={0.9} dot={false}
                    activeDot={{ r: 3, strokeWidth: 0, fill: INDEX_COLOR }}
                    connectNulls name={refIndexName} isAnimationActive={false} hide={hiddenSeries.includes('index_chg')} />
                )}
              </LineChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div className="h-[240px] md:h-[360px] flex items-center justify-center">
            <Empty description={loading ? '加载中…' : '暂无份额数据，请先点击「同步份额」'} />
          </div>
        )}
      </div>

      <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-3 md:p-6">
        <div className="flex items-center space-x-3 mb-3 md:mb-4">
          <div className="w-1 h-4 md:h-5 bg-teal-500 rounded-full" />
          <h2 className="text-sm md:text-base font-black text-gray-900 tracking-tight">最新份额与资金流向</h2>
        </div>
        <Table dataSource={data?.summary || []} columns={summaryColumns} rowKey="code"
          pagination={false} size="small" loading={loading} scroll={{ x: 1200 }} />
      </div>
    </div>
  )
}

export default BroadBaseMonitor
