import React, { useState, useEffect, useRef, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import { Card, Button, Tag, Alert, Progress, Typography, Steps, message, Tooltip, Spin, DatePicker, Space } from 'antd'
import dayjs from 'dayjs'
import {
  CloudSyncOutlined,
  ImportOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  LockOutlined,
  UnlockOutlined,
  CalendarOutlined,
  DatabaseOutlined,
  LineChartOutlined,
  BarChartOutlined,
  AppstoreOutlined,
  PieChartOutlined,
  ClockCircleOutlined,
  ThunderboltOutlined,
  InfoCircleOutlined,
  PauseCircleOutlined,
} from '@ant-design/icons'
import { dataRecoveryApi } from '../api/dataRecoveryApi'
import { taskApi } from '../api'

const { Text } = Typography

// 语义色 token（ui-ux-pro-max: color-semantic，组件内不写裸 hex）
const PRIMARY = '#2563eb' // blue-600

// 四类市场元信息（图标使用统一 SVG 图标集，不用 emoji）
const MARKET_META = [
  { key: 'index', label: '指数', icon: LineChartOutlined, tone: 'text-blue-600' },
  { key: 'stock', label: '个股', icon: BarChartOutlined, tone: 'text-violet-600' },
  { key: 'sector', label: '板块', icon: AppstoreOutlined, tone: 'text-cyan-700' },
  { key: 'etf', label: 'ETF', icon: PieChartOutlined, tone: 'text-amber-600' },
]

const STEP_STATUS = {
  pending: 'wait',
  running: 'process',
  completed: 'finish',
  failed: 'error',
}

// 三态主题：类名写成完整字面量，保证 Tailwind JIT 能扫描到。
// 顶部蓝渐变通栏由主壳 TopNav 统一提供；三态只在状态徽章/指标图标上表达颜色（rose=锁定、amber=缺口、blue=完整）。
const STATUS_THEME = {
  // 空库（从未初始化）：不是「数据缺失超阈值」，而是还没有导入初始数据
  empty: {
    badge: 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-200',
    tone: 'text-blue-600',
    icon: ImportOutlined,
    label: '尚未导入数据',
    hint: '当前数据库为空，请先导入随安装包提供的初始数据文件',
    action: '导入初始数据',
  },
  locked: {
    badge: 'bg-rose-50 text-rose-700 ring-1 ring-inset ring-rose-200',
    tone: 'text-rose-600',
    icon: LockOutlined,
    label: '系统已锁定',
    hint: '缺失数据超过阈值，请立即完成数据恢复以恢复系统功能',
    action: '立即恢复',
  },
  warning: {
    badge: 'bg-amber-50 text-amber-700 ring-1 ring-inset ring-amber-200',
    tone: 'text-amber-600',
    icon: UnlockOutlined,
    label: '数据有缺口',
    hint: '缺失未超过阈值，不影响使用，可按需补全',
    action: '补全数据',
  },
  healthy: {
    badge: 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-200',
    tone: 'text-blue-600',
    icon: CheckCircleOutlined,
    label: '数据完整',
    hint: '所有市场数据均已覆盖至最新交易日',
    action: '返回首页',
  },
}

const formatDate = (d) => {
  if (!d || d.length !== 8) return d || '-'
  return `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}`
}

function DataRecoveryPage({ status, onRefresh }) {
  const navigate = useNavigate()
  const [taskId, setTaskId] = useState(null)
  const [task, setTask] = useState(null)
  const [running, setRunning] = useState(false)
  const [starting, setStarting] = useState(false)
  const [localStatus, setLocalStatus] = useState(null)
  const [importing, setImporting] = useState(false)
  const [range, setRange] = useState(null)
  const [cancelling, setCancelling] = useState(false)
  const intervalRef = useRef(null)

  const handleImport = async () => {
    try {
      const filePath = await dataRecoveryApi.selectInitialDataFile()
      if (!filePath) return
      setImporting(true)
      const res = await dataRecoveryApi.importData(filePath)
      if (res?.success) {
        message.success('初始数据导入成功，正在刷新状态')
        await refreshStatus()
      } else {
        message.error(res?.message || '导入失败')
      }
    } catch (e) {
      message.error(`导入失败：${e?.message || e}`)
    } finally {
      setImporting(false)
    }
  }

  const gap = localStatus || status || {}
  const missingDates = gap.missing_dates || []
  const missingCount = gap.missing_count ?? missingDates.length
  const locked = !!gap.locked
  const details = gap.details || []
  const maxAllowed = gap.max_allowed ?? 2
  // 首次使用：库无数据时引导导入初始数据文件（SQLite 裸文件）
  const isEmpty = !gap.latest_complete_date && missingCount === 0

  // 补全区间：默认最近缺失交易日 → 预期最新交易日；可手动拉长到 5 年前
  const defaultStart = missingDates[0] || gap.latest_complete_date || null
  const defaultEnd = gap.expected_latest_date || null
  const defaultRange = defaultStart && defaultEnd ? [dayjs(defaultStart), dayjs(defaultEnd)] : null
  const effectiveRange = range || defaultRange
  const rangeDisabledDate = (current) => {
    if (!current) return false
    return current.isBefore(dayjs().subtract(5, 'year'), 'day') || current.isAfter(dayjs(), 'day')
  }

  const stateKey = isEmpty ? 'empty' : locked ? 'locked' : missingCount > 0 ? 'warning' : 'healthy'
  const theme = STATUS_THEME[stateKey]
  const StatusIcon = theme.icon

  const stopPolling = useCallback(() => {
    if (intervalRef.current) {
      clearInterval(intervalRef.current)
      intervalRef.current = null
    }
  }, [])

  const refreshStatus = useCallback(async () => {
    try {
      const res = await dataRecoveryApi.getStatus()
      setLocalStatus(res)
      if (onRefresh) onRefresh()
      return res
    } catch (e) {
      return null
    }
  }, [onRefresh])

  // 页面加载时若已有恢复任务在运行，接管其进度
  useEffect(() => {
    let alive = true
    taskApi.getRunning().then((res) => {
      const t = (res?.data || []).find((x) => x.name === '数据恢复')
      if (alive && t?.task_id) {
        setTaskId(t.task_id)
        setTask(t)
        setRunning(true)
      }
    }).catch(() => {})
    return () => { alive = false }
  }, [])

  // 轮询恢复任务进度
  useEffect(() => {
    if (!taskId || !running) return
    const poll = async () => {
      try {
        const st = await taskApi.getStatus(taskId)
        setTask(st)
        if (!st || st.status === 'completed' || st.status === 'failed' || st.status === 'cancelled') {
          stopPolling()
          setRunning(false)
          const latest = await refreshStatus()
          if (st?.status === 'completed') {
            if (latest && !latest.locked) {
              message.success('缺失数据已完整更新，系统功能已恢复')
              setTimeout(() => navigate('/'), 800)
            } else if (latest && latest.missing_count > 0) {
              message.warning(`更新完成，但仍缺失 ${latest.missing_count} 个交易日数据`)
            }
          } else if (st?.status === 'failed') {
            message.error('数据恢复失败，请重试')
          } else if (st?.status === 'cancelled') {
            message.info('数据恢复任务已暂停，可稍后重新开始')
          }
        }
      } catch (e) { /* 静默 */ }
    }
    poll()
    intervalRef.current = setInterval(poll, 2000)
    return stopPolling
  }, [taskId, running, refreshStatus, stopPolling, navigate])

  const startRecovery = async () => {
    setStarting(true)
    try {
      const res = await dataRecoveryApi.recover(
        effectiveRange?.[0]?.format('YYYYMMDD'),
        effectiveRange?.[1]?.format('YYYYMMDD'),
      )
      if (!res?.success) {
        message.warning(res?.message || '启动数据恢复失败')
        await refreshStatus()
        return
      }
      setTask(null)
      setTaskId(res.task_id)
      setRunning(true)
      message.info('数据恢复任务已启动，正在补全缺失交易日数据...')
    } catch (e) {
      message.error('启动数据恢复失败，请稍后重试')
    } finally {
      setStarting(false)
    }
  }

  // 暂停补全：走上游 sync.py cancel_task 语义（置 cancelled，工作线程下次检查时停止）
  const cancelRecovery = async () => {
    if (!taskId) return
    setCancelling(true)
    try {
      const res = await taskApi.cancel(taskId)
      if (res?.success) {
        message.info(res.message || '已发送暂停请求')
      } else {
        message.warning(res?.message || '暂停失败')
      }
    } catch (e) {
      message.error('暂停失败，请稍后重试')
    } finally {
      setCancelling(false)
    }
  }

  const steps = task?.steps || []
  const finishedSteps = steps.filter((s) => s.status === 'completed' || s.status === 'failed').length
  const percent = steps.length > 0 ? Math.round((finishedSteps / steps.length) * 100) : 0

  // 父级 dataGap 与本地 getStatus 都还没回来时先显示加载态，避免先闪一帧「数据完整」
  if (!localStatus && !status) {
    return (
      <div className="flex flex-col items-center justify-center gap-3 py-24">
        <Spin size="large" />
        <span className="text-sm text-gray-500">正在检查数据完整性...</span>
      </div>
    )
  }

  const metrics = [
    { icon: DatabaseOutlined, label: '最后完整交易日', value: formatDate(gap.latest_complete_date), tone: 'text-gray-700' },
    { icon: CalendarOutlined, label: '预期最新交易日', value: formatDate(gap.expected_latest_date), tone: 'text-gray-700' },
    // 空库没有 is_final 水位，缺口语义不适用（后端按「空库一律锁定」处理）——显示占位符而不是误导性的 0 天
    { icon: ClockCircleOutlined, label: '缺失交易日', value: isEmpty ? '—' : `${missingCount} 天`, tone: theme.tone },
    { icon: StatusIcon, label: '系统状态', value: theme.label, tone: theme.tone },
  ]

  // 市场覆盖数据：后端字段为 actual / expected / ok（不是 count）
  const makeCells = (meta) => details.length
    ? details.map((rec) => ({ date: rec.date, m: (rec.markets || {})[meta.key] }))
    : missingDates.map((d) => ({ date: d, m: null }))

  return (
    <div className="space-y-5">
      {/* ===== 首次使用引导：导入初始数据文件 ===== */}
      {isEmpty && (
        <Card className="!rounded-xl shadow-sm border-blue-200 bg-blue-50/40">
          <div className="flex items-start gap-3">
            <div className="h-10 w-10 rounded-lg bg-blue-600 text-white flex items-center justify-center shrink-0" aria-hidden="true">
              <ImportOutlined className="text-xl" />
            </div>
            <div className="flex-1 min-w-0">
              <div className="font-semibold text-gray-800">首次使用：导入初始数据文件</div>
              <div className="text-xs text-gray-500 mt-1 leading-relaxed">
                当前数据库为空。请选择随安装包提供的 <code className="rounded bg-gray-100 px-1 py-0.5 font-mono">yuquant-initial-data.db</code> 初始数据文件（含近 2 年行情），导入后即可补全缺失数据并使用全部功能。
              </div>
              <Button
                type="primary"
                icon={<ImportOutlined />}
                loading={importing}
                onClick={handleImport}
                className="!rounded-lg mt-3"
                style={{ backgroundColor: PRIMARY, borderColor: PRIMARY }}
              >
                {importing ? '正在导入...' : '选择并导入初始数据文件'}
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* ===== 页面标题与状态（顶部蓝色通栏由主壳 TopNav 统一提供） ===== */}
      <div className="flex flex-wrap items-center gap-2 md:gap-3">
        <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[10px] bg-blue-600 text-white" aria-hidden="true">
          <CloudSyncOutlined className="text-base" />
        </span>
        <h2 className="shrink-0 text-lg font-semibold text-gray-800">数据恢复中心</h2>
        <span className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs font-semibold ${theme.badge}`}>
          <StatusIcon /> {theme.label}
        </span>
        <span className="hidden min-w-0 truncate text-xs text-gray-500 lg:inline">{theme.hint}</span>
        {missingCount > 0 && (
          <span className="hidden shrink-0 items-center rounded-md bg-gray-100 px-2 py-0.5 text-xs font-medium text-gray-600 tabular-nums sm:inline-flex">
            缺 {missingCount} 天 · 阈值 {maxAllowed} 天{locked ? ' · 已锁定' : ''}
          </span>
        )}
      </div>

        {/* ===== 关键指标 ===== */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {metrics.map((m) => {
            const Icon = m.icon
            return (
              <Card key={m.label} size="small" className="!rounded-xl shadow-sm border-gray-200 transition-shadow hover:shadow-md duration-200">
                <div className="flex items-center gap-3">
                  <div className="h-9 w-9 rounded-lg bg-gray-50 flex items-center justify-center" aria-hidden="true">
                    <Icon className={`text-lg ${m.tone}`} />
                  </div>
                  <div className="min-w-0">
                    <div className="text-xs text-gray-500 truncate">{m.label}</div>
                    <div className={`font-semibold tabular-nums ${m.tone} truncate`}>{m.value}</div>
                  </div>
                </div>
              </Card>
            )
          })}
        </div>

        {/* ===== 缺失明细 ===== */}
        {missingCount > 0 && (
          <Card className="!rounded-xl shadow-sm border-gray-200" title={
            <div className="flex items-center gap-2">
              <ClockCircleOutlined className={theme.tone} aria-hidden="true" />
              <span>缺失交易日明细</span>
              <Tag className="!ml-1 tabular-nums">{details.length || missingCount} 天</Tag>
            </div>
          } extra={
            <Text type="secondary" className="text-xs tabular-nums">
              最后完整 {formatDate(gap.latest_complete_date)} · 预期最新 {formatDate(gap.expected_latest_date)}
            </Text>
          }>
            {/* 日期胶囊 */}
            <div className="flex flex-wrap gap-2 mb-5">
              {missingDates.map((d) => (
                <div key={d} className="inline-flex items-center gap-1.5 rounded-lg border border-rose-100 bg-rose-50 px-3 py-1.5">
                  <ClockCircleOutlined className="text-rose-500 text-xs" aria-hidden="true" />
                  <span className="font-mono text-sm font-medium text-rose-700 tabular-nums">{formatDate(d)}</span>
                </div>
              ))}
            </div>

            {/* 各市场覆盖 */}
            <div className="space-y-2">
              {MARKET_META.map((meta) => {
                const Icon = meta.icon
                const cells = makeCells(meta)
                const okCount = cells.filter((c) => c.m?.ok).length
                return (
                  <div key={meta.key} className="flex items-center gap-3 rounded-lg bg-gray-50 px-3 py-2">
                    <div className={`flex items-center gap-1.5 w-16 shrink-0 text-sm font-medium ${meta.tone}`}>
                      <Icon aria-hidden="true" /> {meta.label}
                    </div>
                    <div className="flex-1 flex flex-wrap gap-1.5">
                      {cells.map((c) => {
                        const actual = c.m?.actual ?? 0
                        const expected = c.m?.expected ?? 0
                        const ok = !!c.m?.ok
                        return (
                          <Tooltip key={c.date} title={`${formatDate(c.date)} · ${c.m ? `${actual}/${expected} 条` : '未提供'}`}>
                            <span className={`inline-flex items-center gap-1 rounded px-2 py-0.5 text-xs font-mono tabular-nums ${
                              ok ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'
                            }`}>
                              {ok ? <CheckCircleOutlined aria-hidden="true" /> : <CloseCircleOutlined aria-hidden="true" />}
                              {/* color-not-only：图标 + 数值，不只靠颜色传达状态 */}
                              {c.m ? `${actual}/${expected}` : formatDate(c.date).slice(5)}
                            </span>
                          </Tooltip>
                        )
                      })}
                    </div>
                    <div className="w-12 text-right text-xs text-gray-500 shrink-0 tabular-nums">{okCount}/{cells.length}</div>
                  </div>
                )
              })}
            </div>
          </Card>
        )}

        {/* ===== 操作 ===== */}
        {!isEmpty && (
          <Card className="!rounded-xl shadow-sm border-gray-200">
            <div className="flex items-center justify-between gap-4 flex-wrap">
              <div className="flex items-center gap-3">
                <div className={`h-10 w-10 rounded-lg bg-gray-50 ${theme.tone} flex items-center justify-center`} aria-hidden="true">
                  <ThunderboltOutlined className="text-xl" />
                </div>
                <div>
                  <div className="font-semibold text-gray-800">{missingCount > 0 ? '完整更新缺失数据' : '补全历史数据'}</div>
                  <div className="text-xs text-gray-500 mt-0.5">{missingCount > 0 ? '复用一键更新链路，补全指数 / 个股 / 板块 / ETF 缺失交易日' : '选择补全区间，补齐更早的历史交易日数据（最远 5 年）'}</div>
                </div>
              </div>
              <Space>
                {running && (
                  <Button
                    size="large"
                    icon={<PauseCircleOutlined />}
                    loading={cancelling}
                    onClick={cancelRecovery}
                    className="!rounded-lg min-h-[44px]"
                  >
                    暂停任务
                  </Button>
                )}
                <Button
                  type="primary"
                  size="large"
                  icon={<CloudSyncOutlined />}
                  loading={starting || running}
                  disabled={running}
                  onClick={startRecovery}
                  className="!rounded-lg !shadow-md min-h-[44px]"
                  style={{ backgroundColor: PRIMARY, borderColor: PRIMARY }}
                >
                  {running ? '正在更新...' : missingCount > 0 ? theme.action : '补全区间数据'}
                </Button>
              </Space>
            </div>

            <div className="mt-4 flex flex-wrap items-center gap-2 text-xs text-gray-500">
              <span className="font-medium text-gray-600">补全区间</span>
              <DatePicker.RangePicker
                size="small"
                value={effectiveRange}
                onChange={(v) => setRange(v)}
                format="YYYY-MM-DD"
                allowClear={false}
                disabled={running || starting}
                disabledDate={rangeDisabledDate}
              />
              <span>默认从最近缺失交易日到今天；最远可拉长到 5 年前</span>
            </div>

            {task && (
              <div className="mt-5 pt-5 border-t border-gray-100">
                <div className="flex items-center justify-between mb-2">
                  <Text strong>{task.name || '数据恢复'} · {task.status === 'completed' ? '已完成' : task.status === 'failed' ? '失败' : task.status === 'cancelled' ? '已暂停' : '进行中'}</Text>
                  <Text type="secondary" className="tabular-nums">{percent}%</Text>
                </div>
                <Progress
                  percent={percent}
                  status={task.status === 'failed' ? 'exception' : task.status === 'completed' ? 'success' : task.status === 'cancelled' ? 'normal' : 'active'}
                  strokeColor={PRIMARY}
                />
                {task.status === 'failed' && task.message && (
                  <Alert type="error" showIcon className="mt-3 !rounded-lg" message={task.message} />
                )}
                <Steps
                  direction="vertical"
                  size="small"
                  className="mt-4"
                  current={steps.findIndex((s) => s.status === 'running')}
                  items={steps.map((s) => ({
                    title: s.name,
                    status: STEP_STATUS[s.status] || 'wait',
                    description: s.message
                      ? s.message
                      : (s.total_count > 1 ? `${s.completed_count || 0}/${s.total_count}` : undefined),
                  }))}
                />
              </div>
            )}
          </Card>
        )}

        {/* ===== 底部说明 ===== */}
        <div className="flex items-center justify-center gap-1.5 text-xs text-gray-500 py-2">
          <InfoCircleOutlined aria-hidden="true" />
          系统其它功能缺失 {maxAllowed} 个及以上交易日完整数据时会自动锁定，补全后自动恢复
        </div>
    </div>
  )
}

export default DataRecoveryPage
