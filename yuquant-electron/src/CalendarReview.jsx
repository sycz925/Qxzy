import React, { useState, useEffect, useMemo, useRef, useCallback } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { message, notification, DatePicker, ConfigProvider, Tooltip, Spin } from 'antd'
import { LikeFilled } from '@ant-design/icons'
import zhCN from 'antd/locale/zh_CN'
import 'dayjs/locale/zh-cn'
import { toPng } from 'html-to-image'
import dayjs from 'dayjs'
import { calendarApi, taskApi } from './api/calendarApi'
import { compressScreenshot } from './utils/screenshot'
import { useTaskCenter } from './contexts/TaskCenter'
import InputDataModal from './components/calendar/InputDataModal'
import WeeklySummaryModal from './components/calendar/WeeklySummaryModal'
import MonthlySummaryModal from './components/calendar/MonthlySummaryModal'

// 设置 dayjs 中文 locale
dayjs.locale('zh-cn')

// 设计系统：Slate灰 + 股票绿
const DESIGN = {
  colors: {
    primary: '#334155',
    accent: '#059669',
    accentLight: '#d1fae5',
    background: '#F8FAFC',
    foreground: '#0F172A',
    muted: '#F2F3F4',
    border: '#E6E8EA',
    red: '#DC2626',
    redLight: '#fef2f2',
    redBorder: '#fca5a5',
    green: '#059669',
    greenLight: '#f0fdf4',
    greenBorder: '#86efac',
    gray: '#9CA3AF',
    grayLight: '#F3F4F6',
  }
}

// TDX状态颜色（与WatchlistPage、MarketOverview一致）
const STATUS_COLORS = { '红': '#ef5350', '绿': '#22c55e', '蓝': '#3b82f6' }

// 日X周X 状态 → 日历格子背景色（绿/红各 4 档 + 中性；周线权重大于日线）
// bg 用浅色保证文字可读，border 用深色阶体现「深深/深/浅/浅浅」层次
const TDX_BG_COLORS = {
  '日绿周绿': { bg: '#bbf7d0', border: '#15803d' },  // 深深绿
  '日蓝周绿': { bg: '#dcfce7', border: '#22c55e' },  // 深绿
  '日绿周蓝': { bg: '#f0fdf4', border: '#86efac' },  // 浅绿
  '日红周绿': { bg: '#f7fef9', border: '#bbf7d0' },  // 浅浅绿
  '日蓝周蓝': { bg: '#ffffff', border: '#e5e7eb' },  // 中性无色
  '日绿周红': { bg: '#fef7f7', border: '#fecaca' },  // 浅浅红
  '日红周蓝': { bg: '#fef2f2', border: '#fca5a5' },  // 浅红
  '日蓝周红': { bg: '#fee2e2', border: '#ef4444' },  // 深红
  '日红周红': { bg: '#fecaca', border: '#b91c1c' },  // 深深红
}

const renderTdxStatus = (text) => {
  if (!text) return null
  // 兼容 日X周X（旧快照）与 日X周X月X（后端已就地补齐）
  const parts = text.match(/日([红绿蓝])周([红绿蓝])(?:月([红绿蓝]))?/)
  if (!parts) return <span>{text}</span>
  return (
    <span title={text} className="whitespace-nowrap">
      <span style={{ color: STATUS_COLORS[parts[1]] }}>日{parts[1]}</span>
      <span style={{ color: STATUS_COLORS[parts[2]] }}>周{parts[2]}</span>
      {parts[3] && <span style={{ color: STATUS_COLORS[parts[3]] }}>月{parts[3]}</span>}
    </span>
  )
}

// 中证红利周线转折标签：只在周线状态第一次变色那一天出现。
// 文字用动作而非「转折」：红利周红（资金避险）= 绿底「避险」；红利周绿（资金进攻）= 红底「入场」。
// 周红（资金转防御）用绿色「避险」标签、周绿（资金转进攻）用红色「入场」标签，
// 与日历「红=强」的底色语义相反是有意的：红利走强意味着资金在避险。
const DIVIDEND_TURN_META = {
  up: {
    label: '避险',
    color: '#15803d',
    bg: '#dcfce7',
    border: '#86efac',
    tip: '中证红利周线已转红，平均股价首次同步走弱（日绿或周绿）：资金转向防御，宜避险',
  },
  down: {
    label: '入场',
    color: '#b91c1c',
    bg: '#fee2e2',
    border: '#fca5a5',
    tip: '中证红利周线已转绿，平均股价首次同步走强（日红或周红）：资金转向进攻，可视作入场',
  },
}

const DividendTurnTag = ({ turn, small, noTip }) => {
  const meta = DIVIDEND_TURN_META[turn]
  if (!meta) return null
  return (
    <span
      title={noTip ? undefined : meta.tip}
      className={`inline-flex items-center rounded whitespace-nowrap ${small ? 'text-[8px]' : 'text-[10px]'}`}
      style={{
        color: meta.color,
        background: meta.bg,
        border: `1px solid ${meta.border}`,
        padding: small ? '0 3px' : '0 4px',
        fontFamily: 'Fira Code',
        fontWeight: 600,
        letterSpacing: '0.5px',
      }}
    >
      {small ? `红利${meta.label}` : meta.label}
    </span>
  )
}

// 主涨 / 主跌：平均股价周红 + 创业板指/中证红利/科创50 各自「日红或周红」，第一次同时成立。
// 这里与日历底色同向（红=强），跟上面「转折」标签的配色逻辑相反，是有意为之：
// 转折说的是红利与大盘背离，主涨/主跌说的是四个指数步调一致的方向。
const MARKET_TURN_META = {
  bull: {
    label: '主涨',
    color: '#b91c1c',
    bg: '#fee2e2',
    border: '#fca5a5',
    tip: '平均股价周线转红，且创业板指、中证红利、科创50 当日均为日红或周红：主涨',
  },
  bear: {
    label: '主跌',
    color: '#15803d',
    bg: '#dcfce7',
    border: '#86efac',
    tip: '平均股价周线转绿，且创业板指、中证红利、科创50 当日均为日绿或周绿：主跌',
  },
}

const MarketTurnTag = ({ turn, small, noTip }) => {
  const meta = MARKET_TURN_META[turn]
  if (!meta) return null
  return (
    <span
      title={noTip ? undefined : meta.tip}
      className={`inline-flex items-center rounded whitespace-nowrap ${small ? 'text-[8px]' : 'text-[10px]'}`}
      style={{
        color: meta.color,
        background: meta.bg,
        border: `1px solid ${meta.border}`,
        padding: small ? '0 3px' : '0 4px',
        fontFamily: 'Fira Code',
        fontWeight: 600,
        letterSpacing: '0.5px',
      }}
    >
      {meta.label}
    </span>
  )
}

// 策略标签：日历上命中的策略，买入日显示「策略Buy」、卖出日显示「策略Sell」。
// 口径见 /strategies 页与 strategy_service；完整名称与持有期放进 title / 浮层。
const STRATEGY_TAG_STYLE = {
  buy: { color: '#6b21a8', bg: '#f3e8ff', border: '#d8b4fe' },
  sell: { color: '#0369a1', bg: '#e0f2fe', border: '#7dd3fc' },
}

const StrategyTag = ({ items, small, noTip }) => {
  if (!items || items.length === 0) return null
  const seen = new Map()
  for (const it of items) {
    const action = it.action === 'sell' ? 'sell' : 'buy'
    const label = it.label || (action === 'sell' ? '策略Sell' : '策略Buy')
    if (!seen.has(label)) seen.set(label, { label, action, items: [] })
    seen.get(label).items.push(it)
  }
  const tip = [...seen.values()]
    .map(g => `${g.label}：${g.items.map(it => it.name).join('；')}`)
    .join('\n')
  return (
    <span className="inline-flex items-center gap-1" title={noTip ? undefined : tip}>
      {[...seen.values()].map(g => (
        <span
          key={g.label}
          className={`inline-flex items-center rounded whitespace-nowrap ${small ? 'text-[8px]' : 'text-[10px]'}`}
          style={{
            color: STRATEGY_TAG_STYLE[g.action].color,
            background: STRATEGY_TAG_STYLE[g.action].bg,
            border: `1px solid ${STRATEGY_TAG_STYLE[g.action].border}`,
            padding: small ? '0 3px' : '0 4px',
            fontFamily: 'Fira Code',
            fontWeight: 600,
            letterSpacing: '0.5px',
          }}
        >
          {g.label}
        </span>
      ))}
    </span>
  )
}

// 满分板块角标（与 /review 页板块数据同款语义）：方块 + 点赞图标，
// 挂在日历当日格子的「板块」那一行行首；hover 卡片浮层里也会显示名单。
// 条件：(RPS10>99 或 RPS20>99) 且 RPS50>99 且 (RPS120>99 或 RPS250>99)（只看启用板块）。
const FullScoreSquare = ({ sectors, small }) => {
  if (!sectors || sectors.length === 0) return null
  const size = small ? 11 : 14
  const icon = small ? 6.5 : 8.5
  return (
    <span
      title={`满分板块：${sectors.join('、')}`}
      className="inline-flex items-center justify-center shrink-0 cursor-help"
      style={{
        width: size,
        height: size,
        borderRadius: 3,
        background: 'linear-gradient(135deg, #fb923c 0%, #f59e0b 100%)',
      }}
    >
      <LikeFilled style={{ fontSize: icon, color: '#fff', lineHeight: 1 }} />
    </span>
  )
}

// 状态取色键：日历配色只用「日X周X」两维（月线不参与）。
// 解析后取键可同时兼容 日X周X（历史数据）和 日X周X月X（新数据），
// 避免精确匹配失配导致整月背景色 fallback 成白色。
const tdxBgKey = (text) => {
  const m = (text || '').match(/日([红绿蓝])周([红绿蓝])/)
  return m ? `日${m[1]}周${m[2]}` : null
}

// 月度状态 → emoji：月红笑脸 / 月蓝正常脸 / 月绿难过脸
const MONTH_STATUS_EMOJI = {
  '红': { emoji: '😄', label: '月线趋势强（不能卖）', color: STATUS_COLORS['红'] },
  '蓝': { emoji: '😐', label: '月线中性（可观望）', color: STATUS_COLORS['蓝'] },
  '绿': { emoji: '😢', label: '月线趋势弱（不能买）', color: STATUS_COLORS['绿'] },
}

// 市场难度配色：红=简单/好，绿=困难/差（与 A 股红涨绿跌一致）
const DIFFICULTY_COLOR = {
  easy: '#dc2626',
  normal: '#2563eb',
  hard: '#16a34a',
  hell: '#15803d',
  unknown: '#6b7280',
}

// 星期标题（只显示工作日）
const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五']

function CalendarReview({ latestTradeDate }) {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  // 首屏 / 切月都会立即拉取月度日历数据：首帧即加载态，避免整月格子先闪「无数据」
  const [loading, setLoading] = useState(true)
  const [calendarData, setCalendarData] = useState({})
  // 月度状态（以当月最后一个有数据的交易日为准）：{ status: '红'|'蓝'|'绿'|'', date: 'YYYYMMDD' }
  const [monthStatus, setMonthStatus] = useState({ status: '', date: '' })
  // 市场难度（P / MA50 / MA200 多空排列）：{ key, label, desc, date, close, ma20, ma50, ma200 }
  const [marketDifficulty, setMarketDifficulty] = useState({})
  const [currentDate, setCurrentDate] = useState(() => {
    // 从 URL 书签 ?ym=YYYYMM 恢复月份，保证刷新后停留在当前查看的月份
    const ym = searchParams.get('ym')
    if (ym && /^\d{6}$/.test(ym)) {
      const d = dayjs(`${ym}01`, 'YYYYMMDD')
      if (d.isValid() && !d.isAfter(dayjs().endOf('month'))) {
        return d
      }
    }
    return dayjs()
  })
  const [generatingSnapshot, setGeneratingSnapshot] = useState(false)
  const [weekStatus, setWeekStatus] = useState([])
  const [weeklyModalVisible, setWeeklyModalVisible] = useState(false)
  const [weeklySummary, setWeeklySummary] = useState('')
  const [weeklyPosition, setWeeklyPosition] = useState(null) // {ai_range, rule_range, effective, ...}
  const [weeklyLoading, setWeeklyLoading] = useState(false)
  const [weeklyMeta, setWeeklyMeta] = useState(null) // { week_index, dates }
  const [weeklyInputData, setWeeklyInputData] = useState('')
  const [weeklyInputVisible, setWeeklyInputVisible] = useState(false)
  const [monthlySummary, setMonthlySummary] = useState('')
  const [monthlyLoading, setMonthlyLoading] = useState(false)
  const [monthlyModalVisible, setMonthlyModalVisible] = useState(false)
  const [monthlyInputData, setMonthlyInputData] = useState('')
  const [monthlyInputVisible, setMonthlyInputVisible] = useState(false)
  const weeklyScreenshotRef = useRef(null)
  const monthlyScreenshotRef = useRef(null)
  const [weeklyScreenshotLoading, setWeeklyScreenshotLoading] = useState(false)
  const [monthlyScreenshotLoading, setMonthlyScreenshotLoading] = useState(false)
  // 月度重算状态
  const { activeTasks, startTask } = useTaskCenter()
  // 任务状态由全局任务中心派生：切页面/刷新后仍能正确反映是否在跑
  const monthlyRecalcRunning = activeTasks.some(
    t => t.kind === 'monthly-recalc' || /月度重算/.test(t.name || ''))
  const monthlyAiRunning = activeTasks.some(
    t => t.kind === 'monthly-ai-fill' || /AI分析补全|AI补全/.test(t.name || ''))
  const recalcMetaRef = useRef({ year: null, month: null })
  // AI分析补全状态

  const aiFillMetaRef = useRef({ year: null, month: null })


  useEffect(() => {
    // URL 书签变化时（如手动编辑地址栏）同步月份状态
    const ym = searchParams.get('ym')
    if (ym && /^\d{6}$/.test(ym)) {
      const d = dayjs(`${ym}01`, 'YYYYMMDD')
      if (d.isValid() && !d.isSame(currentDate, 'month')) {
        setCurrentDate(d)
      }
    }
  }, [searchParams])

  // 切换月份：同步状态 + 更新 URL 书签（replace 避免历史堆叠）
  const setMonth = (date) => {
    setCurrentDate(date)
    setSearchParams({ ym: date.format('YYYYMM') }, { replace: true })
  }

  useEffect(() => {
    const y = currentDate.year()
    const m = currentDate.month() + 1
    loadCalendarData(y, m)
    loadWeekStatus(y, m)
  }, [currentDate])

  const loadCalendarData = async (year, month) => {
    setLoading(true)
    // 切月时先清空，避免显示上一个月的月度状态
    setMonthStatus({ status: '', date: '' })
    setMarketDifficulty({})
    try {
      const res = await calendarApi.getDailySummary(year, month)
      if (res?.success && res?.data) {
        // 转换为以date为key的对象
        const dataMap = {}
        let prevAmount = null
        
        res.data.forEach(item => {
          // 计算成交额变化百分比（相对前一天）
          let amountPct = 0
          if (prevAmount !== null && prevAmount > 0) {
            amountPct = ((item.total_amount - prevAmount) / prevAmount * 100)
          }
          
          dataMap[item.date] = {
            ...item,
            amount_pct: amountPct,
            market_change_pct: item.market_change_pct || 0,
            is_weekend: !item.is_trading_day
          }
          
          if (item.total_amount > 0) {
            prevAmount = item.total_amount
          }
        })
        setCalendarData(dataMap)
        setMonthStatus({
          status: res.month_status || '',
          date: res.month_status_date || '',
        })
        setMarketDifficulty(res.market_difficulty || {})
      }
    } catch (e) {
      console.error('加载日历数据失败:', e)
      setCalendarData({})
      setMonthStatus({ status: '', date: '' })
      setMarketDifficulty({})
    } finally {
      setLoading(false)
    }
  }

  const loadWeekStatus = async (year, month) => {
    try {
      const res = await calendarApi.getWeekStatus(year, month)
      if (res?.success && res?.weeks) {
        setWeekStatus(res.weeks)
      }
    } catch (e) {
      console.error('加载周状态失败:', e)
      setWeekStatus([])
    }
  }

  const handleWeekClick = async (week) => {
    setWeeklyMeta({ week_index: week.week_index, dates: week.dates })
    setWeeklyModalVisible(true)
    // 先查缓存
    setWeeklyLoading(true)
    setWeeklySummary('')
    setWeeklyPosition(null)
    try {
      const y = currentDate.year()
      const m = currentDate.month() + 1
      const res = await calendarApi.getWeeklyCached(y, m, week.week_index)
      if (res?.success && res?.summary) {
        setWeeklySummary(res.summary)
      }
    } catch (e) {
      console.error('查询缓存失败:', e)
    } finally {
      setWeeklyLoading(false)
    }
  }

  const handleMonthlyClick = async () => {
    const y = currentDate.year()
    const m = currentDate.month() + 1
    setMonthlyModalVisible(true)
    setMonthlyLoading(true)
    setMonthlySummary('')
    // 先查缓存
    try {
      const res = await calendarApi.getMonthlyCached(y, m)
      if (res?.success && res?.summary) {
        setMonthlySummary(res.summary)
      }
    } catch (e) {
      console.error('查询月总结缓存失败:', e)
    } finally {
      setMonthlyLoading(false)
    }
  }

  const handleViewMonthlyInput = async () => {
    const y = currentDate.year()
    const m = currentDate.month() + 1
    setMonthlyInputVisible(true)
    setMonthlyInputData('')
    try {
      const res = await calendarApi.getMonthlyInputData(y, m)
      if (res?.success) {
        setMonthlyInputData(res.user_message)
      } else {
        setMonthlyInputData('获取失败')
      }
    } catch (e) {
      setMonthlyInputData('获取失败: ' + (e?.response?.data?.detail || e.message))
    }
  }

  const handleGenerateMonthly = async () => {
    const y = currentDate.year()
    const m = currentDate.month() + 1
    setMonthlyLoading(true)
    setMonthlySummary('')
    try {
      const res = await calendarApi.getMonthlySummary(y, m)
      // 缓存命中，直接显示
      if (res?.is_cached && res?.summary) {
        setMonthlySummary(res.summary)
        setMonthlyLoading(false)
        return
      }
      // 启动了任务，开始轮询
      const taskId = res?.task_id
      if (!taskId) {
        setMonthlySummary('生成失败：未获得任务ID')
        setMonthlyLoading(false)
        return
      }
      startTask(taskId, { title: '月度总结生成', kind: 'monthly-summary', message: '正在生成月度总结...' })
      const poll = async () => {
        try {
          const task = await taskApi.getStatus(taskId)
          if (task?.status === 'completed') {
            // 任务完成，读取缓存
            const cached = await calendarApi.getMonthlyCached(y, m)
            setMonthlySummary(cached?.summary || '生成完成但读取失败')
            setMonthlyLoading(false)
          } else if (task?.status === 'failed') {
            setMonthlySummary(`生成失败: ${task?.error || '未知错误'}`)
            setMonthlyLoading(false)
          } else {
            // 进行中，3秒后重试
            setTimeout(poll, 3000)
          }
        } catch (err) {
          setMonthlySummary('轮询任务状态失败')
          setMonthlyLoading(false)
        }
      }
      poll()
    } catch (e) {
      console.error('启动月总结任务失败:', e)
      const detail = e?.response?.data?.detail || '启动失败'
      setMonthlySummary(`生成失败: ${detail}`)
      setMonthlyLoading(false)
    }
  }

  const handleScreenshot = async (ref, setLoading, filename, onClose) => {
    if (!ref.current) {
      message.warning('未找到截图区域')
      return
    }
    setLoading(true)
    try {
      const target = ref.current

      // 保存所有需要修改的元素的原始样式
      const styleStack = []
      const collectStyles = (el) => {
        const s = el.style
        styleStack.push({
          el,
          overflow: s.overflow,
          overflowY: s.overflowY,
          maxHeight: s.maxHeight,
          height: s.height,
        })
      }

      // 向上收集 ant-modal-body / ant-modal-wrap 的样式
      let cur = target.parentElement
      while (cur && !cur.classList.contains('ant-modal-root')) {
        if (cur.classList.contains('ant-modal-body') || cur.classList.contains('ant-modal-wrap')) {
          collectStyles(cur)
        }
        cur = cur.parentElement
      }

      // 展开所有滚动容器
      styleStack.forEach(({ el }) => {
        el.style.overflow = 'visible'
        el.style.overflowY = 'visible'
        el.style.maxHeight = 'none'
        el.style.height = 'auto'
      })

      const imageData = await toPng(target, {
        pixelRatio: 2,
        backgroundColor: '#ffffff',
      })

      // 还原所有样式
      styleStack.forEach(({ el, overflow, overflowY, maxHeight, height }) => {
        el.style.overflow = overflow
        el.style.overflowY = overflowY
        el.style.maxHeight = maxHeight
        el.style.height = height
      })

      // 桌面端：上游 POST /api/screenshot/compress → JSON-RPC screenshot:compress（python/screenshot.py）
      const blob = await compressScreenshot(imageData, 500)
      const sizeKB = Math.round(blob.size / 1024)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.download = filename
      link.href = url
      link.click()
      URL.revokeObjectURL(url)
      message.success(`截图已保存 (${sizeKB}KB)`)
      if (onClose) onClose()
    } catch (err) {
      console.error('截图失败:', err)
      message.error('截图失败，请重试')
    } finally {
      setLoading(false)
    }
  }

  const handleViewInputData = async () => {
    if (!weeklyMeta) return
    const y = currentDate.year()
    const m = currentDate.month() + 1
    setWeeklyInputVisible(true)
    setWeeklyInputData('')
    try {
      const res = await calendarApi.getWeeklyInputData(y, m, weeklyMeta.week_index)
      if (res?.success) {
        setWeeklyInputData(res.user_message)
      } else {
        setWeeklyInputData('获取失败')
      }
    } catch (e) {
      setWeeklyInputData('获取失败: ' + (e?.response?.data?.detail || e.message))
    }
  }

  const handleGenerateWeekly = async () => {
    if (!weeklyMeta) return
    const y = currentDate.year()
    const m = currentDate.month() + 1
    setWeeklyLoading(true)
    setWeeklySummary('')
    try {
      const res = await calendarApi.getWeeklySummary(y, m, weeklyMeta.week_index)
      // 缓存命中，直接显示
      if (res?.is_cached && res?.summary) {
        setWeeklySummary(res.summary)
        setWeeklyPosition(res.position_consistency || null)
        setWeeklyLoading(false)
        return
      }
      // 启动了任务，开始轮询
      const taskId = res?.task_id
      if (!taskId) {
        setWeeklySummary('生成失败：未获得任务ID')
        setWeeklyLoading(false)
        return
      }
      startTask(taskId, { title: '周度总结生成', kind: 'weekly-summary', message: '正在生成周度总结...' })
      const poll = async () => {
        try {
          const task = await taskApi.getStatus(taskId)
          if (task?.status === 'completed') {
            // 任务完成，读取缓存
            const cached = await calendarApi.getWeeklyCached(y, m, weeklyMeta.week_index)
            setWeeklySummary(cached?.summary || '生成完成但读取失败')
            setWeeklyPosition(cached?.position_consistency || null)
            setWeeklyLoading(false)
          } else if (task?.status === 'failed') {
            setWeeklySummary(`生成失败: ${task?.error || '未知错误'}`)
            setWeeklyLoading(false)
          } else {
            // 进行中，3秒后重试
            setTimeout(poll, 3000)
          }
        } catch (err) {
          setWeeklySummary('轮询任务状态失败')
          setWeeklyLoading(false)
        }
      }
      poll()
    } catch (e) {
      console.error('启动周总结任务失败:', e)
      const detail = e?.response?.data?.detail || '启动失败'
      setWeeklySummary(`生成失败: ${detail}`)
      setWeeklyLoading(false)
    }
  }

  // 计算日历网格（只显示工作日）
  const calendarDays = useMemo(() => {
    const year = currentDate.year()
    const month = currentDate.month()
    const firstDay = dayjs(`${year}-${(month + 1).toString().padStart(2, '0')}-01`)
    const daysInMonth = firstDay.daysInMonth()
    
    let startWeekday = firstDay.day()
    if (startWeekday === 0) startWeekday = 7
    
    const days = []
    
    // 填充月初空白（只计算工作日）
    let emptyCount = 0
    for (let i = 1; i < startWeekday; i++) {
      if (i !== 6 && i !== 7) { // 跳过周六周日
        emptyCount++
      }
    }
    for (let i = 0; i < emptyCount; i++) {
      days.push({ day: null, isCurrentMonth: false })
    }
    
    // 添加当月日期（跳过周末）
    for (let day = 1; day <= daysInMonth; day++) {
      const date = dayjs(`${year}-${(month + 1).toString().padStart(2, '0')}-${day.toString().padStart(2, '0')}`)
      const weekday = date.day()
      if (weekday === 0 || weekday === 6) continue // 跳过周末
      
      const dateStr = `${year}${(month + 1).toString().padStart(2, '0')}${day.toString().padStart(2, '0')}`
      days.push({
        day,
        dateStr,
        isCurrentMonth: true,
        isWeekend: false,
      })
    }
    
    // 填充月末空白使每行都是5列
    const remaining = (5 - (days.length % 5)) % 5
    for (let i = 1; i <= remaining; i++) {
      days.push({ day: i, isCurrentMonth: false })
    }
    
    return days
  }, [currentDate])

  const handlePrevMonth = () => {
    setMonth(currentDate.subtract(1, 'month'))
  }

  const handleNextMonth = () => {
    // 限制不能切换到未来月份
    const now = dayjs()
    const nextMonth = currentDate.add(1, 'month')
    // 如果下一个月的年月大于当前年月，则不允许切换
    if (nextMonth.year() > now.year() || (nextMonth.year() === now.year() && nextMonth.month() > now.month())) {
      return
    }
    setMonth(nextMonth)
  }

  const handleGenerateSnapshot = async () => {
    const year = currentDate.year()
    const month = currentDate.month() + 1

    setGeneratingSnapshot(true)
    try {
      // 桌面端：上游直接 fetch POST /api/calendar/generate-snapshots → calendarApi.generateSnapshots
      const data = await calendarApi.generateSnapshots(year, month)
      if (data.success) {
        message.success(`生成 ${year}-${String(month).padStart(2, '0')} 快照完成，共 ${data.count} 天`)
        // 重新加载日历数据
        loadCalendarData(year, month)
      } else {
        message.error(data.detail || data.message || '生成快照失败')
      }
    } catch (e) {
      message.error('生成快照失败')
    } finally {
      setGeneratingSnapshot(false)
    }
  }

  // 清理快照
  const handleClearSnapshot = async () => {
    const year = currentDate.year()
    const month = currentDate.month() + 1

    try {
      // 桌面端：上游直接 fetch POST /api/calendar/clear-snapshots → calendarApi.clearSnapshots
      const data = await calendarApi.clearSnapshots(year, month)
      if (data.success) {
        message.success(`清理 ${year}-${String(month).padStart(2, '0')} 快照完成，共 ${data.count} 天`)
        // 重新加载日历数据
        loadCalendarData(year, month)
      } else {
        message.error(data.detail || data.message || '清理快照失败')
      }
    } catch (e) {
      message.error('清理快照失败')
    }
  }

  // 月度重算：逐日重算RPS+基础数据（进度由全局任务中心驱动，切页面不中断）
  const handleMonthlyRecalc = async () => {
    if (monthlyRecalcRunning) return

    const year = currentDate.year()
    const month = currentDate.month() + 1

    try {
      const res = await calendarApi.recalculateMonth(year, month)
      if (!res?.success) {
        message.warning(res?.message || '无法启动月度重算')
        return
      }

      recalcMetaRef.current = { year, month }
      startTask(res.task_id, {
        title: `月度重算 ${year}-${String(month).padStart(2, '0')}`,
        kind: 'monthly-recalc',
        message: res.already_running ? '任务已在进行中...' : '正在逐日计算RPS和基础数据...',
        onDone: () => { if (recalcMetaRef.current.year) loadCalendarData(recalcMetaRef.current.year, recalcMetaRef.current.month) },
      })
    } catch (e) {
      console.error('启动月度重算失败:', e)
      message.error('启动月度重算失败')
    }
  }

  // AI分析补全：只为没有AI分析的日期生成（进度由全局任务中心驱动）
  const handleMonthlyAiFill = async () => {
    if (monthlyAiRunning) return

    const year = currentDate.year()
    const month = currentDate.month() + 1

    try {
      const res = await calendarApi.fillAiAnalysis(year, month)
      if (!res?.success) {
        message.warning(res?.message || '无法启动AI分析补全')
        return
      }

      aiFillMetaRef.current = { year, month }
      startTask(res.task_id, {
        title: `AI分析补全 ${year}-${String(month).padStart(2, '0')}`,
        kind: 'monthly-ai-fill',
        message: res.already_running ? '任务已在进行中...' : '正在为缺失AI分析的日期生成分析...',
        onDone: () => { if (aiFillMetaRef.current.year) loadCalendarData(aiFillMetaRef.current.year, aiFillMetaRef.current.month) },
      })
    } catch (e) {
      console.error('启动AI分析补全失败:', e)
      message.error('启动AI分析补全失败')
    }
  }

  const handleDateClick = (dateStr) => {
    if (dateStr) {
      navigate(`/review/${dateStr}`)
    }
  }

  const renderCellContent = (item) => {
    if (!item.day || !item.isCurrentMonth) {
      return <div className="h-full"></div>
    }

    const dayData = calendarData[item.dateStr]
    const isToday = dayjs(item.dateStr, 'YYYYMMDD').isSame(dayjs(), 'day')
    const isLatest = latestTradeDate && item.dateStr === latestTradeDate
    
    // 使用后端返回的is_trading_day字段判断非交易日（包括周末和节假日）
    const isNonTradingDay = dayData ? !dayData.is_trading_day : true

    // 非交易日（周末或节假日）
    if (isNonTradingDay) {
      return (
        <div className="h-full p-1 sm:p-1.5 rounded border" 
             style={{background: DESIGN.colors.grayLight, borderColor: DESIGN.colors.border}}>
          <div className="text-[10px] sm:text-[11px] font-medium" 
               style={{color: DESIGN.colors.gray, fontFamily: 'Fira Code'}}>
            {item.day}
          </div>
        </div>
      )
    }

    // 判断数据是否有效（有数据且不是全0）
    const isDataValid = dayData && (dayData.up_count > 0 || dayData.down_count > 0 || dayData.total_amount > 0)

    // 交易日但无数据或数据无效
    if (!isDataValid) {
      return (
        <div className="h-full p-1 sm:p-1.5 rounded border" 
             style={{
               background: isToday ? '#FFFBEB' : 'white', 
               borderColor: isToday ? '#FDE68A' : DESIGN.colors.border
             }}>
          <div className="text-[10px] sm:text-[11px] font-medium" 
               style={{color: DESIGN.colors.foreground, fontFamily: 'Fira Code'}}>
            {item.day}
          </div>
          <div className="flex items-center justify-center mt-1">
            <span className="text-[7px] sm:text-[8px] px-1 py-0.5 rounded" 
                  style={{
                    background: isToday ? '#FEF3C7' : '#F3F4F6',
                    color: isToday ? '#D97706' : '#9CA3AF',
                    fontFamily: 'Fira Sans'
                  }}>
              {isToday ? '待更新' : '无数据'}
            </span>
          </div>
        </div>
      )
    }

    // 交易日数据
    const marketChangePct = dayData.market_change_pct || 0
    // 背景色完全由「日X周X」状态决定（涨跌幅继续用文字展示；空状态按日蓝周蓝中性处理）
    // 用 tdxBgKey 解析取键，兼容 日X周X 与 日X周X月X 两种格式
    const tdxStyle = TDX_BG_COLORS[tdxBgKey(dayData.tdx_status)] || TDX_BG_COLORS['日蓝周蓝']
    const bgStyle = { background: tdxStyle.bg, borderColor: DESIGN.colors.border }

    const amount = dayData.total_amount || 0
    const amountPct = dayData.amount_pct || 0

    // 板块：优先 AI 推荐（core_target_sectors），没有则退回新高强力板块
    const aiSectors = dayData.core_target_sectors || []
    const newHighSectors = dayData.new_high_sectors || []
    const hasAiSectors = aiSectors.length > 0
    const targetSectors = hasAiSectors ? aiSectors : newHighSectors
    const sectorColor = hasAiSectors ? '#7c3aed' : '#0891b2'
    const fullScoreSectors = dayData.full_score_sectors || []
    const sectorTitle = hasAiSectors
      ? `AI 核心推荐：${aiSectors.join('、')}`
      : `新高强力板块：${targetSectors.join('、')}`

    // 状态标 - is_final=true为盘后，有数据但is_final!=true为盘中
    let statusTag = null
    if (dayData.is_final === true) {
      statusTag = (
        <span className="inline-flex items-center px-1 py-0.5 rounded text-[9px] sm:text-[11px]" 
              style={{background: '#F3F4F6', color: '#6B7280', fontFamily: 'Fira Sans'}}>
          盘后
        </span>
      )
    } else {
      statusTag = (
        <span className="text-[9px] sm:text-[11px]" style={{color: '#94a3b8', fontFamily: 'Fira Sans'}}>
          盘中
        </span>
      )
    }

    // 悬浮浮层：格子内只保留「日期 / 仓位 / 难度 / 涨跌幅 / 日X周X月X / 标签 / 成交额 / 板块」，
    // 难度说明、仓位规则、标签释义、AI 仓位点评这些需要读的文字放进 Tooltip：
    // 桌面端 hover 查看，移动端点击卡片直接跳 /review/<日期> 看全部明细。
    const difficulty = dayData.market_difficulty || {}
    const posInfo = dayData.position_info || {}
    const hoverDetail = (
      <div className="text-[11.5px] leading-[1.75]" style={{ fontFamily: 'Fira Code' }}>
        <div className="flex items-center justify-between gap-4">
          <span className="font-semibold">{item.dateStr}</span>
          <span className="font-bold" style={{ color: marketChangePct >= 0 ? '#fca5a5' : '#86efac' }}>
            {marketChangePct >= 0 ? '+' : ''}{marketChangePct.toFixed(2)}%
          </span>
        </div>
        <div className="mt-0.5 flex items-center gap-1.5">
          {renderTdxStatus(dayData.tdx_status)}
          <span className="opacity-70">
            · {amount}亿 · {dayData.is_final === true ? '盘后' : '盘中'}
          </span>
        </div>
        {difficulty.label && (
          <div className="opacity-90">
            难度：{difficulty.label}{difficulty.desc ? `（${difficulty.desc}）` : ''}
          </div>
        )}
        {dayData.recommended_position && (
          <div className="opacity-90">
            仓位建议：{dayData.recommended_position}
            {posInfo.ai ? `（AI: ${posInfo.ai}）` : ''}
            {posInfo.rule ? `｜规则：${posInfo.rule}` : ''}
            {posInfo.note ? `（${posInfo.note}）` : ''}
          </div>
        )}
        {dayData.dividend_turn && DIVIDEND_TURN_META[dayData.dividend_turn] && (
          <div className="opacity-90">{DIVIDEND_TURN_META[dayData.dividend_turn].tip}</div>
        )}
        {dayData.market_turn && MARKET_TURN_META[dayData.market_turn] && (
          <div className="opacity-90">{MARKET_TURN_META[dayData.market_turn].tip}</div>
        )}
        {fullScoreSectors.length > 0 && (
          <div style={{ color: '#fbbf24' }}>
            满分板块：{fullScoreSectors.join('、')}
          </div>
        )}
        {(dayData.matched_strategies || []).length > 0 && (
          <div style={{ color: '#d8b4fe' }}>
            {(dayData.matched_strategies || []).map(it =>
              `${it.label || (it.action === 'sell' ? '策略Sell' : '策略Buy')}：${it.name}`).join('；')}
          </div>
        )}
        {targetSectors.length > 0 && (
          <div style={{ color: '#c4b5fd' }}>
            {hasAiSectors ? '看好' : '新高板块'}：{targetSectors.join('、')}
          </div>
        )}
        {(dayData.position_management_commentary || dayData.recommended_position) && (
          <div
            className="mt-1 pt-1"
            style={{ borderTop: '1px solid rgba(148,163,184,0.35)', color: '#e0e7ff' }}
          >
            {dayData.position_management_commentary || dayData.recommended_position}
          </div>
        )}
      </div>
    )

    return (
      <Tooltip
        title={hoverDetail}
        trigger={['hover']}
        mouseEnterDelay={0.3}
        styles={{ root: { maxWidth: 360 } }}
      >
      <div 
        className="h-full p-1 sm:p-1.5 md:p-2 rounded cursor-pointer border transition-all duration-200 active:scale-[0.97] sm:hover:shadow-md overflow-hidden"
        style={bgStyle}
        onClick={() => handleDateClick(item.dateStr)}
      >
        {/* ===== 移动端视图（69px 格宽，只留四件必须看见的事） ===== */}
        <div className="md:hidden">
          {/* 第一行：日期 + 仓位区间 + 涨跌幅
              难度徽标在手机上不显示：它和底色深浅高度相关（深深绿/深深红≈地狱/天堂），
              且行宽不够，隐藏后日期行不再被挤出格子。 */}
          <div className="flex items-center justify-between gap-0.5">
            <div className="flex items-center gap-0.5 min-w-0">
              <span className="text-[11px] font-bold"
                    style={{
                      fontFamily: 'Fira Code',
                      color: isToday ? DESIGN.colors.accent : DESIGN.colors.foreground,
                    }}>
                {item.day}
              </span>
              {dayData.recommended_position && (() => {
                const info = dayData.position_info || {}
                const tip = info.rule
                  ? `AI: ${info.ai || dayData.recommended_position}｜规则9: ${info.rule}${info.note ? `（${info.note}）` : ''}`
                  : `AI 推荐仓位 ${dayData.recommended_position}`
                return (
                  <span
                    className="text-[8px] px-1 rounded cursor-help shrink min-w-0 truncate"
                    title={tip}
                    style={{
                      color: info.capped ? '#b45309' : '#6366f1',
                      fontWeight: 600,
                      backgroundColor: info.capped ? '#fef3c7' : '#eef2ff',
                    }}
                  >
                    仓:{dayData.recommended_position}
                  </span>
                )
              })()}
              {/* 难度徽标在手机端省略（见上方注释） */}
            </div>
            <span className="text-[10px] font-bold shrink-0"
                  style={{
                    color: marketChangePct >= 0 ? DESIGN.colors.red : DESIGN.colors.green,
                    fontFamily: 'Fira Code'
                  }}>
              {marketChangePct >= 0 ? '+' : ''}{marketChangePct.toFixed(2)}%
            </span>
          </div>

          {/* 第二行：平均股价状态（成交额挪到详情页：59px 内宽放不下状态+成交额，
              之前「亿」字一直被裁掉一半，属于看着像 bug 的溢出） */}
          <div className="flex items-center text-[9px] mt-0.5" style={{fontFamily: 'Fira Code'}}>
            {renderTdxStatus(dayData.tdx_status)}
          </div>

          {/* 移动端格子只有 ~59px 宽，状态行已经挤满，转折 / 主涨主跌标签单独一行 */}
          {(dayData.dividend_turn || dayData.market_turn || (dayData.matched_strategies || []).length > 0) && (
            <div className="mt-0.5 flex flex-wrap gap-1">
              {dayData.dividend_turn && <DividendTurnTag turn={dayData.dividend_turn} small />}
              {dayData.market_turn && <MarketTurnTag turn={dayData.market_turn} small />}
              <StrategyTag items={dayData.matched_strategies} small />
            </div>
          )}

          {/* 第三行：核心目标板块（无 AI 推荐时用新高强力板块兜底），满分板块日行首带方块点赞角标 */}
          {(targetSectors.length > 0 || fullScoreSectors.length > 0) && (
            <div className="text-[9px] mt-0.5 flex items-center gap-0.5 min-w-0"
                 style={{fontFamily: 'Fira Code'}}>
              <FullScoreSquare sectors={fullScoreSectors} small />
              {targetSectors.length > 0 && (
                <span className="truncate" title={sectorTitle} style={{color: sectorColor}}>
                  {targetSectors.join('、')}
                </span>
              )}
            </div>
          )}

          {/* AI 仓位点评已收进悬浮浮层（移动端点击卡片跳详情），格子内不再占行 */}
        </div>

        {/* ===== 桌面端视图 ===== */}
        <div className="hidden md:block">
          {/* 第一行：日期 + 仓位 + 难度 + 涨跌幅 */}
          <div className="flex items-center justify-between mb-0.5 gap-1">
            <div className="flex items-center gap-1 min-w-0">
              <span className="text-[14px] font-semibold"
                    style={{
                      fontFamily: 'Fira Code',
                      color: isToday ? DESIGN.colors.accent : DESIGN.colors.foreground,
                    }}>
                {item.day}
              </span>
              {dayData.recommended_position && (
                <span
                  className="text-[10px] px-1.5 py-0.5 rounded cursor-help shrink-0"
                  title={posInfo.rule
                    ? `AI: ${posInfo.ai || dayData.recommended_position}｜规则9: ${posInfo.rule}${posInfo.note ? `（${posInfo.note}）` : ''}`
                    : `AI 推荐仓位 ${dayData.recommended_position}`}
                  style={{
                    color: posInfo.capped ? '#b45309' : '#6366f1',
                    fontWeight: 600,
                    backgroundColor: posInfo.capped ? '#fef3c7' : '#eef2ff',
                  }}
                >
                  仓:{dayData.recommended_position}
                </span>
              )}
              {difficulty.label && (
                <span
                  className="text-[10px] px-1.5 py-0.5 rounded shrink-0"
                  title={`${difficulty.label}：${difficulty.desc || ''}`}
                  style={{
                    color: DIFFICULTY_COLOR[difficulty.tone] || '#6b7280',
                    fontWeight: 600,
                    backgroundColor: '#f1f5f9',
                  }}
                >
                  {difficulty.label}
                </span>
              )}
            </div>
            <span className="text-[13px] font-bold shrink-0"
                  style={{
                    color: marketChangePct >= 0 ? DESIGN.colors.red : DESIGN.colors.green,
                    fontFamily: 'Fira Code'
                  }}>
              {marketChangePct >= 0 ? '+' : ''}{marketChangePct.toFixed(2)}%
            </span>
          </div>

          {/* 第二行：平均股价状态（日X周X月X）+ 转折 / 主涨主跌标签 + 成交额 */}
          <div className="flex items-center justify-between gap-1 min-w-0" style={{fontFamily: 'Fira Code'}}>
            <div className="flex items-center gap-1 min-w-0 overflow-hidden">
              <span className="text-[12px] shrink-0">{renderTdxStatus(dayData.tdx_status)}</span>
              <DividendTurnTag turn={dayData.dividend_turn} noTip />
              <MarketTurnTag turn={dayData.market_turn} noTip />
              <StrategyTag items={dayData.matched_strategies} noTip />
            </div>
            <span className="text-[12px] shrink-0" style={{color: '#64748b'}}>{amount}亿</span>
          </div>

          {/* 第三行：核心板块全量，满分板块日行首带方块点赞角标 */}
          {(targetSectors.length > 0 || fullScoreSectors.length > 0) && (
            <div className="text-[11px] mt-1 flex items-center gap-1 min-w-0"
                 style={{fontFamily: 'Fira Code'}}>
              <FullScoreSquare sectors={fullScoreSectors} />
              {targetSectors.length > 0 && (
                <span className="truncate" title={sectorTitle} style={{color: sectorColor}}>
                  {targetSectors.join('、')}
                </span>
              )}
            </div>
          )}
        </div>
      </div>
      </Tooltip>
    )
  }

  const monthStr = currentDate.format('YYYY年 MM月')

  return (
    <ConfigProvider locale={zhCN}>
      <div className="rounded-2xl p-2 sm:p-4" 
           style={{background: 'white', boxShadow: '0 1px 3px rgba(15, 23, 42, 0.04), 0 1px 2px rgba(15, 23, 42, 0.06)'}}>
        
        {/* 月份切换 */}
        <div className="flex items-center justify-between mb-2 sm:mb-4">
        <button 
          onClick={handlePrevMonth} 
          className="w-9 h-9 sm:w-8 sm:h-8 flex items-center justify-center rounded-lg transition-all active:bg-gray-200 sm:hover:bg-gray-100"
          style={{color: DESIGN.colors.primary}}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
            <path d="M15 18l-6-6 6-6"/>
          </svg>
        </button>
        
        {/* 月份选择器 - 使用 Ant Design DatePicker */}
        <div className="flex items-center space-x-1.5 sm:space-x-2">
          <DatePicker
            picker="month"
            value={currentDate}
            onChange={(date) => {
              if (date) {
                setMonth(date)
              }
            }}
            disabledDate={(current) => {
              // 禁用未来月份
              return current && current > dayjs().endOf('month')
            }}
            allowClear={false}
            className="month-picker"
            style={{width: 'auto'}}
            format="YYYY年 MM月"
          />
          {/* 市场难度 + 月度状态 emoji：均以当月最后一个有数据的交易日为准 */}
          {(marketDifficulty.label || MONTH_STATUS_EMOJI[monthStatus.status]) && (
            <span
              className="flex items-center justify-center rounded-lg cursor-help select-none whitespace-nowrap text-[11px] sm:text-xs font-bold leading-none px-1.5 py-1"
              style={{ background: DESIGN.colors.muted, color: DIFFICULTY_COLOR[marketDifficulty.tone] || '#374151' }}
              title={[
                marketDifficulty.label
                  ? `${currentDate.format('YYYY年MM月')}市场难度：${marketDifficulty.label}（${marketDifficulty.desc}）`
                  : '',
                marketDifficulty.label
                  ? `收盘 ${marketDifficulty.close} / MA20 ${marketDifficulty.ma20 ?? '-'} / MA50 ${marketDifficulty.ma50} / MA200 ${marketDifficulty.ma200}`
                  : '',
                MONTH_STATUS_EMOJI[monthStatus.status]
                  ? `月线状态：${MONTH_STATUS_EMOJI[monthStatus.status].label}`
                  : '',
                `依据交易日 ${marketDifficulty.date
                  ? dayjs(marketDifficulty.date, 'YYYYMMDD').format('YYYY-MM-DD')
                  : (monthStatus.date ? dayjs(monthStatus.date, 'YYYYMMDD').format('YYYY-MM-DD') : '-')}`,
              ].filter(Boolean).join('\n')}
            >
              {marketDifficulty.label && <span>{marketDifficulty.label}市场</span>}
              {MONTH_STATUS_EMOJI[monthStatus.status] && (
                <span className="ml-1 text-base sm:text-lg leading-none" style={{ color: 'inherit' }}>
                  {MONTH_STATUS_EMOJI[monthStatus.status].emoji}
                </span>
              )}
            </span>
          )}
        </div>
        
        <button 
          onClick={handleNextMonth} 
          className={`w-9 h-9 sm:w-8 sm:h-8 flex items-center justify-center rounded-lg transition-all ${
            (currentDate.year() > dayjs().year() || (currentDate.year() === dayjs().year() && currentDate.month() >= dayjs().month()))
              ? 'opacity-30 cursor-not-allowed' 
              : 'active:bg-gray-200 sm:hover:bg-gray-100'
          }`}
          style={{color: DESIGN.colors.primary}}
          disabled={currentDate.year() > dayjs().year() || (currentDate.year() === dayjs().year() && currentDate.month() >= dayjs().month())}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
            <path d="M9 18l6-6-6-6"/>
          </svg>
        </button>
      </div>

      {/* 图例 + 生成快照 + 月度重算 + AI补全 */}
      <div className="flex items-center justify-between mb-2 sm:mb-3">
        <div className="flex items-center space-x-2 sm:space-x-3 text-[9px] sm:text-[10px]" style={{color: '#64748b'}}>
          <div className="flex items-center">
            <div className="w-2 h-2 sm:w-2.5 sm:h-2.5 rounded-sm mr-1" style={{background: '#fecaca', border: '1px solid #f87171'}}></div>
            <span>涨</span>
          </div>
          <div className="flex items-center">
            <div className="w-2 h-2 sm:w-2.5 sm:h-2.5 rounded-sm mr-1" style={{background: '#bbf7d0', border: '1px solid #4ade80'}}></div>
            <span>跌</span>
          </div>
          <div className="flex items-center">
            <div className="w-2 h-2 sm:w-2.5 sm:h-2.5 rounded-sm mr-1" style={{background: DESIGN.colors.grayLight, border: `1px solid ${DESIGN.colors.border}`}}></div>
            <span>非交易日</span>
          </div>
          {/* 中证红利周线转折（仅桌面端展示，移动端格子太窄只留标签本身） */}
        </div>
        <div className="flex items-center gap-1 sm:gap-1.5">
          <button
            onClick={handleGenerateSnapshot}
            disabled={generatingSnapshot}
            className="px-2 py-1 text-[9px] sm:text-[10px] rounded border transition-all active:bg-gray-100"
            style={{
              background: generatingSnapshot ? '#f3f4f6' : 'white',
              borderColor: generatingSnapshot ? '#d1d5db' : '#e5e7eb',
              color: generatingSnapshot ? '#9ca3af' : '#6366f1',
              cursor: generatingSnapshot ? 'not-allowed' : 'pointer'
            }}
          >
            {generatingSnapshot ? '生成中...' : '生成快照'}
          </button>
          <button
            onClick={handleClearSnapshot}
            className="px-2 py-1 text-[9px] sm:text-[10px] rounded border transition-all active:bg-gray-100"
            style={{
              background: 'white',
              borderColor: '#e5e7eb',
              color: '#ef4444',
              cursor: 'pointer'
            }}
          >
            清理快照
          </button>
          <button
            onClick={handleMonthlyRecalc}
            disabled={monthlyRecalcRunning}
            className="px-2 py-1 text-[9px] sm:text-[10px] rounded border transition-all active:bg-gray-100"
            style={{
              background: monthlyRecalcRunning ? '#f3f4f6' : 'white',
              borderColor: monthlyRecalcRunning ? '#d1d5db' : '#e5e7eb',
              color: monthlyRecalcRunning ? '#9ca3af' : '#059669',
              cursor: monthlyRecalcRunning ? 'not-allowed' : 'pointer'
            }}
          >
            {monthlyRecalcRunning ? '重算中...' : '月度重算'}
          </button>
          <button
            onClick={handleMonthlyAiFill}
            disabled={monthlyAiRunning}
            className="px-2 py-1 text-[9px] sm:text-[10px] rounded border transition-all active:bg-gray-100"
            style={{
              background: monthlyAiRunning ? '#f3f4f6' : 'white',
              borderColor: monthlyAiRunning ? '#d1d5db' : '#e5e7eb',
              color: monthlyAiRunning ? '#9ca3af' : '#d97706',
              cursor: monthlyAiRunning ? 'not-allowed' : 'pointer'
            }}
          >
            {monthlyAiRunning ? '补全中...' : 'AI补全'}
          </button>
        </div>
      </div>

      {/* 星期标题 */}
      <div className="grid grid-cols-5 mb-1 sm:mb-2">
        {WEEKDAYS.map((weekday, index) => (
          <div key={weekday} 
               className="text-center text-[10px] sm:text-[11px] font-semibold py-1"
               style={{
                 color: DESIGN.colors.primary,
                 fontFamily: 'Fira Sans'
               }}>
            {weekday}
          </div>
        ))}
      </div>

      {/* 日历网格（加载中加遮罩，避免先闪一屏灰色「无数据」格） */}
      <Spin spinning={loading} tip="加载中...">
        <div className="grid grid-cols-5 gap-[3px] sm:gap-1">
          {calendarDays.map((item, index) => (
            <div key={index} className="min-h-[72px] sm:h-[88px]">
              {renderCellContent(item)}
            </div>
          ))}
        </div>
      </Spin>

      {/* 周AI总结 */}
      {weekStatus.length > 0 && (
        <div className="mt-3 sm:mt-4 pt-3 sm:pt-4" style={{borderTop: `1px solid ${DESIGN.colors.border}`}}>
          <div className="flex items-center mb-2 sm:mb-3">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="#6366f1" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="mr-1.5">
              <path d="M12 2a10 10 0 1 0 10 10A10 10 0 0 0 12 2Z"/>
              <path d="M12 6v6l4 2"/>
            </svg>
            <span className="text-[11px] sm:text-xs font-semibold" style={{color: DESIGN.colors.primary, fontFamily: 'Fira Sans'}}>
              AI 周总结
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            {weekStatus.map((week) => {
              const isComplete = week.is_complete
              const hasSummary = week.has_summary
              const dateRange = `${week.dates[0]?.slice(4, 6)}.${week.dates[0]?.slice(6)} - ${week.dates[week.dates.length - 1]?.slice(4, 6)}.${week.dates[week.dates.length - 1]?.slice(6)}`
              return (
                <button
                  key={week.week_index}
                  onClick={() => isComplete && handleWeekClick(week)}
                  disabled={!isComplete}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[11px] sm:text-xs transition-all"
                  style={{
                    background: isComplete ? 'linear-gradient(135deg, #eef2ff 0%, #e0e7ff 100%)' : '#f9fafb',
                    border: `1px solid ${isComplete ? '#c7d2fe' : DESIGN.colors.border}`,
                    color: isComplete ? '#4338ca' : '#9ca3af',
                    cursor: isComplete ? 'pointer' : 'not-allowed',
                    fontFamily: 'Fira Sans',
                    fontWeight: 600,
                  }}
                >
                  <span>第{week.week_index}周</span>
                  <span style={{color: isComplete ? '#6366f1' : '#d1d5db', fontSize: '10px'}}>{dateRange}</span>
                  {isComplete && hasSummary && (
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#059669" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M5 12h14M12 5l7 7-7 7"/>
                    </svg>
                  )}
                  {isComplete && !hasSummary && (
                    <span className="text-[9px]" style={{color: '#fbbf24'}}>待生成</span>
                  )}
                  {!isComplete && (
                    <span className="text-[9px]" style={{color: '#d1d5db'}}>{week.ai_ready_count}/{week.total_days}</span>
                  )}
                </button>
              )
            })}
          </div>
          {/* 月总结按钮 */}
          {(() => {
            // 月总结启用条件：所有周都有周总结（has_summary）
            const allWeeklySummaryDone = weekStatus.length > 0 && weekStatus.every(w => w.has_summary)
            return (
              <div className="mt-2 sm:mt-3">
                <button
                  onClick={() => allWeeklySummaryDone && handleMonthlyClick()}
                  disabled={!allWeeklySummaryDone}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[11px] sm:text-xs transition-all"
                  style={{
                    background: allWeeklySummaryDone ? 'linear-gradient(135deg, #fef3c7 0%, #fde68a 100%)' : '#f9fafb',
                    border: `1px solid ${allWeeklySummaryDone ? '#fbbf24' : DESIGN.colors.border}`,
                    color: allWeeklySummaryDone ? '#92400e' : '#9ca3af',
                    cursor: allWeeklySummaryDone ? 'pointer' : 'not-allowed',
                    fontFamily: 'Fira Sans',
                    fontWeight: 600,
                  }}
                >
                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <rect x="3" y="4" width="18" height="18" rx="2" ry="2"/>
                    <line x1="16" y1="2" x2="16" y2="6"/>
                    <line x1="8" y1="2" x2="8" y2="6"/>
                    <line x1="3" y1="10" x2="21" y2="10"/>
                  </svg>
                  {currentDate.format('YYYY年MM月')} AI 月总结
                  {!allWeeklySummaryDone && weekStatus.length > 0 && (
                    <span className="text-[9px] ml-1" style={{color: '#d1d5db'}}>
                      ({weekStatus.filter(w => w.has_summary).length}/{weekStatus.length}周)
                    </span>
                  )}
                </button>
              </div>
            )
          })()}
        </div>
      )}

      <WeeklySummaryModal
        visible={weeklyModalVisible}
        onClose={() => setWeeklyModalVisible(false)}
        weeklyMeta={weeklyMeta}
        weeklySummary={weeklySummary}
        weeklyLoading={weeklyLoading}
        positionConsistency={weeklyPosition}
        weeklyScreenshotRef={weeklyScreenshotRef}
        weeklyScreenshotLoading={weeklyScreenshotLoading}
        onGenerate={handleGenerateWeekly}
        onViewInput={handleViewInputData}
        onScreenshot={() => handleScreenshot(weeklyScreenshotRef, setWeeklyScreenshotLoading, `周总结_${currentDate.format('YYYYMM')}_第${weeklyMeta?.week_index}周.jpg`, () => setWeeklyModalVisible(false))}
      />

      <InputDataModal
        visible={weeklyInputVisible}
        onClose={() => setWeeklyInputVisible(false)}
        title="DeepSeek 输入数据"
        data={weeklyInputData}
      />

      <MonthlySummaryModal
        visible={monthlyModalVisible}
        onClose={() => setMonthlyModalVisible(false)}
        monthLabel={currentDate.format('YYYY年MM月')}
        monthlySummary={monthlySummary}
        monthlyLoading={monthlyLoading}
        monthlyScreenshotRef={monthlyScreenshotRef}
        monthlyScreenshotLoading={monthlyScreenshotLoading}
        onGenerate={handleGenerateMonthly}
        onViewInput={handleViewMonthlyInput}
        onScreenshot={() => handleScreenshot(monthlyScreenshotRef, setMonthlyScreenshotLoading, `月总结_${currentDate.format('YYYYMM')}.jpg`, () => setMonthlyModalVisible(false))}
      />

      <InputDataModal
        visible={monthlyInputVisible}
        onClose={() => setMonthlyInputVisible(false)}
        title="DeepSeek 月总结输入数据"
        data={monthlyInputData}
      />
      </div>
    </ConfigProvider>
  )
}

export default CalendarReview
