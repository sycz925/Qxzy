import React, { useState, useEffect, useRef, useCallback } from 'react'
import { useNavigate } from 'react-router-dom'
import { Card, Button, Tag, Alert, Progress, Typography, Steps, message, Tooltip } from 'antd'
import {
  CloudSyncOutlined,
  SettingOutlined,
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
} from '@ant-design/icons'
import { dataRecoveryApi } from '../api/dataRecoveryApi'
import BackButton from '../components/BackButton'
import { taskApi } from '../api'

const { Title, Text } = Typography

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
// 对比度（ui-ux-pro-max P0，WCAG AA 4.5:1）：
// - Hero 使用深色渐变（rose-700/amber-700/emerald-700 起步），纯白文字对比度 >= 4.5:1
// - 状态徽章用白色实底 + 深色字，避免半透明白底上白字对比度不足
const STATUS_THEME = {
  locked: {
    hero: 'bg-gradient-to-br from-rose-700 via-red-700 to-orange-700',
    badge: 'bg-white text-rose-700',
    bubble: 'bg-white/15',
    tone: 'text-rose-600',
    icon: LockOutlined,
    label: '系统已锁定',
    hint: '缺失数据超过阈值，请立即完成数据恢复以恢复系统功能',
    action: '立即恢复',
  },
  warning: {
    hero: 'bg-gradient-to-br from-amber-700 via-orange-700 to-amber-800',
    badge: 'bg-white text-amber-700',
    bubble: 'bg-white/15',
    tone: 'text-amber-600',
    icon: UnlockOutlined,
    label: '数据有缺口',
    hint: '缺失未超过阈值，不影响使用，可按需补全',
    action: '补全数据',
  },
  healthy: {
    hero: 'bg-gradient-to-br from-emerald-700 via-teal-700 to-green-800',
    badge: 'bg-white text-emerald-700',
    bubble: 'bg-white/15',
    tone: 'text-emerald-600',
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
  const intervalRef = useRef(null)

  const gap = localStatus || status || {}
  const missingDates = gap.missing_dates || []
  const missingCount = gap.missing_count ?? missingDates.length
  const locked = !!gap.locked
  const details = gap.details || []
  const maxAllowed = gap.max_allowed ?? 2

  const stateKey = locked ? 'locked' : missingCount > 0 ? 'warning' : 'healthy'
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
      const res = await dataRecoveryApi.recover()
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

  const steps = task?.steps || []
  const finishedSteps = steps.filter((s) => s.status === 'completed' || s.status === 'failed').length
  const percent = steps.length > 0 ? Math.round((finishedSteps / steps.length) * 100) : 0

  const metrics = [
    { icon: DatabaseOutlined, label: '最后完整交易日', value: formatDate(gap.latest_complete_date), tone: 'text-slate-700' },
    { icon: CalendarOutlined, label: '预期最新交易日', value: formatDate(gap.expected_latest_date), tone: 'text-slate-700' },
    { icon: ClockCircleOutlined, label: '缺失交易日', value: `${missingCount} 天`, tone: theme.tone },
    { icon: StatusIcon, label: '系统状态', value: theme.label, tone: theme.tone },
  ]

  // 市场覆盖数据：后端字段为 actual / expected / ok（不是 count）
  const makeCells = (meta) => details.length
    ? details.map((rec) => ({ date: rec.date, m: (rec.markets || {})[meta.key] }))
    : missingDates.map((d) => ({ date: d, m: null }))

  return (
    <div className="min-h-screen bg-slate-50">
      {/* ===== 顶部状态横幅 ===== */}
      <div className={`relative overflow-hidden ${theme.hero} text-white`}>
        <div className="absolute -right-16 -top-24 h-72 w-72 rounded-full bg-white/10" aria-hidden="true" />
        <div className="absolute -left-10 bottom-0 h-40 w-40 rounded-full bg-white/5" aria-hidden="true" />
        <div className="relative max-w-6xl mx-auto px-6 py-9">
          <div className="flex items-start justify-between gap-4 flex-wrap">
            <div className="flex items-center gap-4">
              <div className={`h-14 w-14 rounded-2xl ${theme.bubble} ring-1 ring-white/30 flex items-center justify-center`} aria-hidden="true">
                <CloudSyncOutlined className="text-3xl" />
              </div>
              <div>
                <div className="flex items-center gap-2 flex-wrap">
                  <Title level={2} className="!mb-0 !text-white">数据恢复中心</Title>
                  <span className={`inline-flex items-center gap-1 rounded-full border-0 px-2.5 py-0.5 text-xs font-semibold ${theme.badge}`}>
                    <StatusIcon /> {theme.label}
                  </span>
                </div>
                <p className="mt-1.5 mb-0 text-white text-sm max-w-xl">{theme.hint}</p>
              </div>
            </div>
            <div className="flex gap-2">
              {stateKey === 'healthy' && (
                <BackButton fallback="/" className="!text-white/90 hover:!bg-white/15 hover:!text-white" />
              )}
              <Button
                type="text"
                icon={<SettingOutlined />}
                onClick={() => navigate('/settings')}
                className="!text-white hover:!bg-white/15 min-h-[44px] transition-colors duration-200"
                aria-label="打开设置"
              >
                设置
              </Button>
            </div>
          </div>

          {/* 大号缺失天数 */}
          {missingCount > 0 && (
            <div className="mt-6 flex items-end gap-3">
              <span className="text-6xl font-bold leading-none tabular-nums">{missingCount}</span>
              <div className="pb-1">
                <div className="text-sm font-medium">个交易日待补全</div>
                <div className="text-xs text-white">阈值 {maxAllowed} 天 · {locked ? '已触发锁定' : '未触发锁定'}</div>
              </div>
            </div>
          )}
        </div>
      </div>

      <div className="max-w-6xl mx-auto px-6 py-6 space-y-5">
        {/* ===== 关键指标 ===== */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {metrics.map((m) => {
            const Icon = m.icon
            return (
              <Card key={m.label} size="small" className="!rounded-xl shadow-sm border-slate-100 transition-shadow hover:shadow-md duration-200">
                <div className="flex items-center gap-3">
                  <div className="h-9 w-9 rounded-lg bg-slate-50 flex items-center justify-center" aria-hidden="true">
                    <Icon className={`text-lg ${m.tone}`} />
                  </div>
                  <div className="min-w-0">
                    <div className="text-xs text-slate-500 truncate">{m.label}</div>
                    <div className={`font-semibold tabular-nums ${m.tone} truncate`}>{m.value}</div>
                  </div>
                </div>
              </Card>
            )
          })}
        </div>

        {/* ===== 缺失明细 ===== */}
        {missingCount > 0 && (
          <Card className="!rounded-xl shadow-sm border-slate-100" title={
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
                  <div key={meta.key} className="flex items-center gap-3 rounded-lg bg-slate-50 px-3 py-2">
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
                    <div className="w-12 text-right text-xs text-slate-500 shrink-0 tabular-nums">{okCount}/{cells.length}</div>
                  </div>
                )
              })}
            </div>
          </Card>
        )}

        {/* ===== 操作 ===== */}
        {missingCount > 0 && (
          <Card className="!rounded-xl shadow-sm border-slate-100">
            <div className="flex items-center justify-between gap-4 flex-wrap">
              <div className="flex items-center gap-3">
                <div className={`h-10 w-10 rounded-lg bg-slate-50 ${theme.tone} flex items-center justify-center`} aria-hidden="true">
                  <ThunderboltOutlined className="text-xl" />
                </div>
                <div>
                  <div className="font-semibold text-slate-800">完整更新缺失数据</div>
                  <div className="text-xs text-slate-500 mt-0.5">复用一键更新链路，补全指数 / 个股 / 板块 / ETF 缺失交易日</div>
                </div>
              </div>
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
                {running ? '正在更新...' : theme.action}
              </Button>
            </div>

            {task && (
              <div className="mt-5 pt-5 border-t border-slate-100">
                <div className="flex items-center justify-between mb-2">
                  <Text strong>{task.name || '数据恢复'} · {task.status === 'completed' ? '已完成' : task.status === 'failed' ? '失败' : '进行中'}</Text>
                  <Text type="secondary" className="tabular-nums">{percent}%</Text>
                </div>
                <Progress
                  percent={percent}
                  status={task.status === 'failed' ? 'exception' : task.status === 'completed' ? 'success' : 'active'}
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
        <div className="flex items-center justify-center gap-1.5 text-xs text-slate-500 py-2">
          <InfoCircleOutlined aria-hidden="true" />
          系统其它功能缺失 {maxAllowed} 个及以上交易日完整数据时会自动锁定，补全后自动恢复
        </div>
      </div>
    </div>
  )
}

export default DataRecoveryPage
