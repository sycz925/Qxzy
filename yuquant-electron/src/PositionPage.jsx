import React, { useEffect, useMemo, useState, useCallback, useRef } from 'react'
import {
  Select, Button, Tag, Table, Space, Tabs, Empty, Tooltip, Popconfirm, message, Badge, Alert, Switch,
} from 'antd'
import {
  PlusOutlined, WalletOutlined, SettingOutlined, SyncOutlined, ReloadOutlined, DeleteOutlined,
  ProfileOutlined, UserAddOutlined, QuestionCircleOutlined, StopOutlined, EditOutlined,
} from '@ant-design/icons'
import { useQuery, useQueryClient } from './hooks/useQuery'
import { useNavigate } from 'react-router-dom'
import { positionApi } from './api'
import {
  ACTION_META, MTR_META, fmtPrice, fmtMoney, fmtPct, fmtDate, pnlStyle, assetLabel,
  STOP_LOSS_ACTIONS, TAKE_PROFIT_ACTIONS,
  fmtHoldingSpan, GRADE_META,
} from './components/position/utils'
import AccountDialog from './components/position/AccountDialog'
import PositionEntryDialog from './components/position/PositionEntryDialog'
import SellPositionDialog from './components/position/SellPositionDialog'
import PositionDetailDrawer from './components/position/PositionDetailDrawer'
import RiskParamsDialog from './components/position/RiskParamsDialog'
import WeeklyReviewPanel from './components/position/WeeklyReviewPanel'

// 风控提醒分组里最多直接列出多少只票名，超出才省略
const ALERT_NAMES_MAX = 12

const STORAGE_KEY = 'positionAccountId'

/** 列头 + 问号说明 */
function ColTitle({ text, desc }) {
  return (
    <span className="inline-flex items-center gap-1">
      {text}
      <Tooltip title={desc} overlayStyle={{ maxWidth: 380 }}>
        <QuestionCircleOutlined className="text-gray-400" style={{ fontSize: 11 }} />
      </Tooltip>
    </span>
  )
}

/** 账户看板统计卡 */
function Stat({ label, value, sub, color, tone, desc }) {
  return (
    <div className={`rounded-lg border p-2.5 ${tone || 'border-gray-200 bg-white'}`}>
      <div className="text-[11px] text-gray-500 flex items-center gap-1">
        <span className="truncate">{label}</span>
        {desc && (
          <Tooltip overlayStyle={{ maxWidth: 340 }} title={<div style={{ lineHeight: 1.7, fontSize: 12 }}>{desc}</div>}>
            <QuestionCircleOutlined className="text-gray-400 cursor-help shrink-0" style={{ fontSize: 10 }} />
          </Tooltip>
        )}
      </div>
      <div className="text-base font-bold font-mono truncate" style={{ color: color || '#111827' }}>{value}</div>
      {sub && <div className="text-[11px] text-gray-400 truncate">{sub}</div>}
    </div>
  )
}

function PositionPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [accountId, setAccountId] = useState(null)
  const [entryOpen, setEntryOpen] = useState(false)
  const [accountDlg, setAccountDlg] = useState({ open: false, mode: 'create' })
  const [paramsOpen, setParamsOpen] = useState(false)
  const [sellTarget, setSellTarget] = useState(null)
  const [detailId, setDetailId] = useState(null)
  const [alertExpanded, setAlertExpanded] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [tab, setTab] = useState('active')

  // ---- 账户 ----
  const { data: accounts = [], isFetching: accountsLoading } = useQuery({
    queryKey: ['position-accounts'],
    queryFn: () => positionApi.getAccounts(),
  })

  useEffect(() => {
    if (accountId && accounts.some((a) => a.account_id === accountId)) return
    if (!accounts.length) { setAccountId(null); return }
    // 进入页面优先展示「主账户」；没设主账户时退回上次选中的，再退回第一个
    const primary = accounts.find((a) => a.is_primary)
    if (primary) { setAccountId(primary.account_id); return }
    const saved = typeof window !== 'undefined' ? window.localStorage.getItem(STORAGE_KEY) : null
    const hit = accounts.find((a) => a.account_id === saved)
    setAccountId(hit ? saved : accounts[0].account_id)
  }, [accounts, accountId])

  useEffect(() => {
    if (accountId) window.localStorage.setItem(STORAGE_KEY, accountId)
  }, [accountId])

  // ---- 持仓 ----
  const { data: positions = [], isFetching } = useQuery({
    queryKey: ['positions', accountId],
    queryFn: () => positionApi.getList({ account_id: accountId }),
    enabled: !!accountId,
  })
  // 进入页面时先等账户列表就绪，随后才由 useEffect 选中账户并触发持仓查询；
  // 这两段间隙持仓查询处于 enabled:false，isFetching 为 false，表格会先闪空态。
  const listLoading = accountsLoading || !accountId || isFetching

  // 仅在切换账户时把最新快照写回库里（供顶部红点使用）；进入页面（含自动选中主账户/上次账户）不自动刷新
  const prevAccountIdRef = useRef(null)
  useEffect(() => {
    if (!accountId) return
    const prevAccountId = prevAccountIdRef.current
    prevAccountIdRef.current = accountId
    // 首次进入页面不算切换，只记录当前账户；之后账户变化才静默刷新一次
    if (!prevAccountId || prevAccountId === accountId) return
    let cancelled = false
    positionApi.refreshAll(accountId)
      .then(() => {
        if (cancelled) return
        queryClient.invalidateQueries({ queryKey: ['position-accounts'] })
        queryClient.invalidateQueries({ queryKey: ['position-alerts'] })
      })
      .catch(() => { /* 静默 */ })
    return () => { cancelled = true }
  }, [accountId, queryClient])

  const account = useMemo(
    () => accounts.find((a) => a.account_id === accountId) || null,
    [accounts, accountId],
  )

  const active = useMemo(() => positions.filter((p) => p.status === 'OPEN'), [positions])
  const closed = useMemo(() => positions.filter((p) => p.status === 'CLOSED'), [positions])
  // 预警只保留两类：跳空止损、周绿止损；同一笔若两者都满足，则两条都列
  const alerts = useMemo(() => {
    const out = []
    active.forEach((p) => {
      if (p.action === '跳空止损') {
        out.push({ ...p, alertType: '跳空止损', suggestion: p.action_suggestion })
      }
      if (p.action === '利润保护参考') {
        out.push({ ...p, alertType: '利润保护参考', suggestion: p.action_suggestion })
      }
      if (p.weekly_status === '绿') {
        const stop = p.current_stop_loss_price
        out.push({
          ...p,
          alertType: '周绿止损',
          suggestion: `周线转弱（${p.tdx_status || '周绿'}）：周线 EMA7/EMA21 下行、MACD 下行，`
            + `${stop != null ? `当前止损 ${stop}` : '当前无止损'}。建议减仓或收紧止损。`,
        })
      }
    })
    return out
  }, [active])

  // 提醒区的整体色调：有硬性止损才算 error，否则 warning，只有止盈时 success
  const alertLevel = useMemo(() => {
    if (alerts.some((a) => a.alertType === '跳空止损')) return 'error'
    if (alerts.some((a) => a.alertType === '周绿止损')) return 'warning'
    return 'success'
  }, [alerts])

  // 涉及多少笔持仓（同一笔可能贡献多条提醒）
  const alertPositionCount = useMemo(
    () => new Set(alerts.map((a) => a.position_id)).size,
    [alerts],
  )
  // 风控提醒按「动作类型」归纳，按紧急程度排序
  const alertGroups = useMemo(() => {
    const ORDER = ['跳空止损', '周绿止损', '利润保护参考']
    const map = new Map()
    alerts.forEach((a) => {
      const k = a.alertType || '其他'
      if (!map.has(k)) map.set(k, [])
      map.get(k).push(a)
    })
    return [...map.entries()]
      .sort((x, y) => {
        const ix = ORDER.indexOf(x[0]); const iy = ORDER.indexOf(y[0])
        return (ix < 0 ? 99 : ix) - (iy < 0 ? 99 : iy)
      })
      .map(([action, list]) => ({ action, list }))
  }, [alerts])

  // 只要有任意一笔活跃持仓发生过部分卖出，才显示「已实现」列
  const hasRealized = useMemo(
    () => active.some((p) => (p.sold_shares ?? 0) > 0),
    [active],
  )

  // 删除账户后：关闭弹窗、清空当前选择、刷新所有相关查询
  const handleAccountDeleted = useCallback(() => {
    setAccountDlg({ open: false, mode: 'create' })
    setAccountId(null)
    try { window.localStorage.removeItem(STORAGE_KEY) } catch (e) { /* ignore */ }
    queryClient.invalidateQueries({ queryKey: ['position-accounts'] })
    queryClient.invalidateQueries({ queryKey: ['positions'] })
    queryClient.invalidateQueries({ queryKey: ['position-alerts'] })
  }, [queryClient])

  const reload = useCallback(() => {
    queryClient.invalidateQueries({ queryKey: ['positions', accountId] })
    queryClient.invalidateQueries({ queryKey: ['position-accounts'] })
    queryClient.invalidateQueries({ queryKey: ['position-alerts'] })
  }, [queryClient, accountId])

  const handleRefresh = async () => {
    if (!accountId || refreshing) return
    setRefreshing(true)
    try {
      const res = await positionApi.refreshAll(accountId)
      const dr = res?.data || {}
      const synced = dr.synced || []
      const failed = dr.failed || []
      const refDay = dr.ref_day || ''
      const collLast = (dr.market_latest && (dr.market_latest.stock || dr.market_latest.etf)) || ''
      const latestBars = Object.values(dr.latest_bar || {}).filter(Boolean).sort()
      const newestHeld = latestBars.length ? latestBars[latestBars.length - 1] : ''

      let msg = `已重算 ${res.updated}/${res.total} 笔持仓`
      if (synced.length) msg += `，补齐日线 ${synced.length} 只（${synced.join('、')}）`
      if (failed.length) msg += `，${failed.length} 只补齐失败（${failed.join('、')}）`

      if (!synced.length && !failed.length) {
        msg += `；持仓日线均已最新${newestHeld ? `（${fmtDate(newestHeld)}）` : ''}`
      }
      // 全市场日线还没到今天 → 明确告诉用户该跑一键更新，而不是以为刷新没生效
      if (refDay && collLast && collLast < refDay) {
        msg += `。注意：全市场日线库还停在 ${fmtDate(collLast)}（今天是 ${fmtDate(refDay)}），`
          + '今日数据尚未入库，请先跑「一键更新」'
        message.warning({ content: msg, duration: 10 })
      } else if (synced.length || failed.length) {
        message.info(msg, 6)
      } else {
        message.success(msg)
      }
      reload()
    } catch (e) {
      message.error(e?.response?.data?.detail?.message || '刷新失败')
    } finally {
      setRefreshing(false)
    }
  }

  const handleDelete = async (id) => {
    try {
      await positionApi.remove(id)
      message.success('已删除记录')
      reload()
    } catch (e) {
      message.error(e?.response?.data?.detail?.message || '删除失败')
    }
  }

  // ---- 列定义 ----
  // 「已实现」列只在存在部分卖出时才显示（否则整列都是 "-"，没有意义）
  const realizedColumn = {
    title: '已实现', dataIndex: 'realized_pnl', key: 'realized', width: 112,
    sorter: (a, b) => (a.realized_pnl || 0) - (b.realized_pnl || 0),
    render: (v) => <div className="leading-4 font-mono" style={pnlStyle(v)}>{fmtMoney(v)}</div>,
  }

  const activeColumns = [
    {
      title: '代码', dataIndex: 'stock_code', key: 'stock_code', width: 80, fixed: 'left',
      render: (v, r) => (
        <span
          className="font-mono text-blue-600 hover:text-blue-800 cursor-pointer hover:underline"
          title="打开 K 线 / 搜索页"
          onClick={() => navigate(`/search?${r.asset_type === 'etf' ? 'etf' : 'code'}=${v}`
            + `&name=${encodeURIComponent(r.stock_name || '')}`)}
        >
          {v}
        </span>
      ),
    },
    {
      title: '名称', dataIndex: 'stock_name', key: 'stock_name', width: 110, fixed: 'left',
      render: (v, r) => (
        <span className="font-medium text-blue-600 hover:text-blue-800 cursor-pointer"
          onClick={() => setDetailId(r.position_id)}>
          {v}
          {r.asset_type === 'etf' && <Tag className="ml-1" color="blue" style={{ fontSize: 10 }}>ETF</Tag>}
        </span>
      ),
    },
    { title: '买入日', dataIndex: 'buy_date', key: 'buy_date', width: 96, render: (v) => fmtDate(v) },
    {
      title: '持股时间',
      dataIndex: 'holding_calendar_days', key: 'holding', width: 88,
      sorter: (a, b) => (a.holding_calendar_days || 0) - (b.holding_calendar_days || 0),
      render: (v) => (v == null ? <span className="text-gray-300">-</span> : fmtHoldingSpan(v)),
    },
    {
      title: (
        <ColTitle
          text="日周月状态"
          desc="通达信变色线状态，读一键更新第 5 步（同步状态）落库的结果，「股票」「关注」三处口径完全一致。红：EMA7↑ 且 EMA21↑ 且 MACD↑ 且（MA10↑ 或 收盘 > MA50）；绿：(EMA7↓ 或 EMA21↓) 且 MACD↓；蓝：其他。周为「绿」时触发「周绿止损」提醒（周线级别的趋势转弱）。"
        />
      ),
      dataIndex: 'tdx_status', key: 'tdx', width: 120,
      sorter: (a, b) => String(a.tdx_status || '').localeCompare(String(b.tdx_status || '')),
      render: (v) => {
        const m = String(v || '').match(/日([红绿蓝])周([红绿蓝])(?:月([红绿蓝]))?/)
        if (!m) return <span className="text-gray-300">-</span>
        const C = { 红: '#ef5350', 绿: '#22c55e', 蓝: '#3b82f6' }
        return (
          <span className="font-mono text-[12px]">
            <span style={{ color: C[m[1]] }}>日{m[1]}</span>
            <span style={{ color: C[m[2]] }}>周{m[2]}</span>
            {m[3] && <span style={{ color: C[m[3]] }}>月{m[3]}</span>}
          </span>
        )
      },
    },
    {
      title: '买入价', dataIndex: 'buy_price', key: 'buy_price', width: 88,
      render: (v, r) => (
        <Tooltip title={Math.abs((r.adjust_ratio ?? 1) - 1) > 1e-6 ? `复权成本 ${fmtPrice(r.buy_price_adj, r.price_dec)}` : null}>
          <span className="font-mono">{fmtPrice(v, r.price_dec)}</span>
        </Tooltip>
      ),
    },
    {
      title: '持仓', dataIndex: 'remaining_shares', key: 'shares', width: 80,
      sorter: (a, b) => (a.remaining_shares || 0) - (b.remaining_shares || 0),
      render: (v, r) => (
        <div className="leading-4">
          <div className="font-mono">{v?.toLocaleString()}</div>
          {(r.sold_shares ?? 0) > 0 && (
            <div className="text-[10px] text-gray-400">已卖 {r.sold_shares?.toLocaleString()}</div>
          )}
        </div>
      ),
    },
    {
      title: '现价', dataIndex: 'current_price', key: 'current_price', width: 88,
      render: (v, r) => <span className="font-mono" style={pnlStyle((v ?? 0) - r.buy_price_adj)}>{fmtPrice(v, r.price_dec)}</span>,
    },
    {
      title: '浮盈', dataIndex: 'unrealized_pnl', key: 'unrealized_pnl', width: 80,
      render: (v, r) => (
        <div className="leading-4">
          <div className="font-mono text-[13px]" style={pnlStyle(v)}>{fmtMoney(v)}</div>
          <div className="font-mono text-[11px]" style={pnlStyle(r.unrealized_return_ratio)}>{fmtPct(r.unrealized_return_ratio)}</div>
        </div>
      ),
    },
    {
      title: (
        <ColTitle
          text="止盈参考"
          desc="建仓时按当时 ATR 冻结的参考价 = 买入价 + k_take_profit × 建仓日 ATR_entry，建仓后固定不变，不随每日 ATR（列表 ATR 列显示的是当前 ATR）或股价变化；发生分红送转时按复权比例同步换算为前复权价。"
        />
      ),
      dataIndex: 'take_profit_reference_price_adj', key: 'tp', width: 100,
      render: (v, r) => (
        <Tooltip title={Math.abs((r.adjust_ratio ?? 1) - 1) > 1e-6
          ? `建仓时冻结的参考价 ${fmtPrice(r.take_profit_reference_price, r.price_dec)}，前复权 ×${Number(r.adjust_ratio).toFixed(4)} = ${fmtPrice(v, r.price_dec)}；不随每日 ATR 变化`
          : '建仓时按当时 ATR 冻结的参考价，不随每日 ATR 变化'}>
          <span className="font-mono text-red-500">{fmtPrice(v, r.price_dec)}</span>
        </Tooltip>
      ),
    },
    {
      title: (
        <ColTitle
          text="止损参考"
          desc="当前生效的移动止损价：建仓时取初始止损，之后按移动止损规则上移（MTR 过滤通过才上移、只升不降），与「止盈参考」一样是参考位；现价不高于该价即已破止损。"
        />
      ),
      dataIndex: 'current_stop_loss_price', key: 'cur_stop', width: 100,
      sorter: (a, b) => (a.current_stop_loss_price || 0) - (b.current_stop_loss_price || 0),
      render: (v, r) => (
        <div className="leading-4">
          <div className="font-mono text-green-600 font-bold">{fmtPrice(v, r.price_dec)}</div>
          {r.current_price != null && v != null && (
            <div className="text-[10px] text-gray-400">
              距现价 {(((v / r.current_price) - 1) * 100).toFixed(1)}%
            </div>
          )}
        </div>
      ),
    },
    {
      title: (
        <ColTitle
          text="风险额"
          desc="「现在这笔跌到止损参考价，会亏多少钱」=（前复权成本 − 止损参考）× 剩余股数。止损随价格上移，所以这个数每天都在变，不是建仓时定死的 1R 风险。止损已上移到成本之上时，算式结果为负，界面显示为「锁盈 X」—— 意思是即使跌到止损也是赚 X，利润已经锁定，不会亏钱。"
        />
      ),
      dataIndex: 'position_risk_amount', key: 'risk', width: 100,
      sorter: (a, b) => (a.position_risk_amount || 0) - (b.position_risk_amount || 0),
      render: (v) => {
        if (v == null) return <span className="text-gray-300">-</span>
        if (v > 0) return <span className="font-mono" style={{ color: '#26a69a' }}>{fmtMoney(v)}</span>
        if (v < 0) {
          return (
            <span className="font-mono" style={{ color: '#ef5350' }} title="止损已高于成本，跌到止损也是盈利">
              锁盈 {fmtMoney(-v)}
            </span>
          )
        }
        return <span className="font-mono text-gray-400">0</span>
      },
    },
    ...(hasRealized ? [realizedColumn] : []),
    {
      title: (
        <ColTitle
          text="潜在R倍数"
          desc="潜在R倍数 = 标准 R 倍数（R-multiple）=（现价 − 成本）÷（成本 − 初始止损），即现在的浮盈相当于建仓时初始风险 1R 的几倍（+2R = 赚 2 倍初始风险，−1R = 亏完初始风险）。分母固定为 1R（初始止损不被上移改变），所以数值只随股价变化，不会因止损上移被放大；它和「预计盈亏比率」不是一回事：预计盈亏比率是建仓时计划的「回报 ÷ 风险」（恒定，属风险报酬比），潜在R倍数是「现在实际赚/亏了几 R」；「盈亏比/赔率」按行业口径通常指已平仓的平均盈利 ÷ 平均亏损（事后统计，见统计分析里的「真实盈亏比率」）。参考区间：≤ −0.5 危险（浮亏已达初始风险一半以上）；−0.5~0 回落（浮亏但风险仍可控）；0~1 一般；1~2 健康；≥ 2 优秀。当前止损 ≥ 现价（已破止损）时优先显示「已破止损」；当前止损 ≥ 成本（已锁盈，无亏损风险）时显示「已锁盈」。"
        />
      ),
      dataIndex: 'current_rr', key: 'rr', width: 118,
      sorter: (a, b) => (a.current_rr ?? -99) - (b.current_rr ?? -99),
      render: (v, r) => {
        if (r.current_stop_loss_price != null && r.current_price != null
          && r.current_stop_loss_price >= r.current_price) {
          return (
            <Tooltip title={`现价 ${fmtPrice(r.current_price, r.price_dec)} 已不高于当前止损 ${fmtPrice(r.current_stop_loss_price, r.price_dec)}（止损已破），请按止损纪律处理；潜在R倍数 ${v == null ? '-' : v}R 仅供参考。`}>
              <Tag className="!mr-0" color="red">已破止损</Tag>
            </Tooltip>
          )
        }
        if (v == null) {
          if (r.current_stop_loss_price != null && r.buy_price_adj != null
            && r.current_stop_loss_price >= r.buy_price_adj) {
            return (
              <Tooltip title="当前止损已高于成本，这笔交易已锁盈，不再有亏损风险。">
                <Tag className="!mr-0" color="green">已锁盈</Tag>
              </Tooltip>
            )
          }
          return <span className="text-gray-300">-</span>
        }
        const grade = v <= -0.5
          ? { label: '危险', color: 'red' }
          : v < 0 ? { label: '回落', color: 'orange' }
            : v < 1 ? { label: '一般', color: 'gold' }
              : v < 2 ? { label: '健康', color: 'green' }
                : { label: '优秀', color: 'blue' }
        const stopDist = (r.current_price > 0 && r.current_stop_loss_price != null)
          ? ((r.current_price - r.current_stop_loss_price) / r.current_price) * 100
          : null
        return (
          <div className="leading-4">
            <div className="flex items-center gap-1">
              <span className="font-mono" style={pnlStyle(v)}>{v}</span>
              <Tag className="!mr-0 !px-1 !text-[10px] !leading-4" color={grade.color}>{grade.label}</Tag>
            </div>
            {stopDist != null && (
              <div className="text-[10px] text-gray-400">距止损 {stopDist.toFixed(1)}%</div>
            )}
          </div>
        )
      },
    },
    {
      title: (
        <ColTitle
          text="ATR"
          desc="ATR（平均真实波幅，14 日）：每日真实波幅 max(高−低, |高−前收|, |低−前收|) 的 14 日均值，用来衡量该股当前的波动幅度。"
        />
      ),
      dataIndex: 'atr_current', key: 'atr_current', width: 96,
      render: (v, r) => <span className="font-mono">{fmtPrice(v, r.price_dec)}</span>,
    },
    {
      title: (
        <ColTitle
          text="MTR"
          desc="MTR（修正真实波幅，20 日）：只看跳空幅度 max(|高−前收|, |低−前收|)。今日 MTR > 20日均值 + 2×标准差 才算「有效放大」，此时才允许移动止损上移；否则当天止损不动（硬性止损触发不受影响）。"
        />
      ),
      dataIndex: 'mtr_filter_status', key: 'mtr', width: 100,
      render: (v, r) => {
        const m = MTR_META[v]
        return (
          <Tooltip title={r.mtr_current != null ? `MTR ${fmtPrice(r.mtr_current, r.price_dec)} / 均值 ${fmtPrice(r.mtr_mean, r.price_dec)} / 标准差 ${fmtPrice(r.mtr_std, r.price_dec)}` : null}>
            {m ? <Tag color={m.color}>{m.label}</Tag> : <span className="text-gray-400">-</span>}
          </Tooltip>
        )
      },
    },
    {
      title: '动作建议', dataIndex: 'action', key: 'action', width: 100,
      filters: Object.keys(ACTION_META).filter((k) => k !== '已平仓').map((k) => ({ text: k, value: k })),
      onFilter: (val, r) => r.action === val,
      render: (v, r) => {
        const m = ACTION_META[v] || { color: 'default', label: v || '-' }
        return (
          <Tooltip title={r.action_suggestion}>
            <Tag color={m.color}>{m.label}</Tag>
          </Tooltip>
        )
      },
    },
    {
      title: '操作', key: 'op', width: 120, fixed: 'right',
      render: (_, r) => (
        <Space size={0}>
          <Button type="link" size="small" onClick={() => setDetailId(r.position_id)}>详情</Button>
          <Button type="link" size="small" danger onClick={() => setSellTarget(r)}>卖出</Button>
        </Space>
      ),
    },
  ]

  const closedColumns = [
    {
      title: '代码', dataIndex: 'stock_code', key: 'code', width: 84,
      render: (v, r) => (
        <span
          className="font-mono text-blue-600 hover:text-blue-800 cursor-pointer hover:underline"
          title="打开 K 线 / 搜索页"
          onClick={() => navigate(`/search?${r.asset_type === 'etf' ? 'etf' : 'code'}=${v}`
            + `&name=${encodeURIComponent(r.stock_name || '')}`)}
        >
          {v}
        </span>
      ),
    },
    {
      title: '名称', dataIndex: 'stock_name', key: 'name', width: 130,
      render: (v, r) => (
        <span className="font-medium text-blue-600 hover:text-blue-800 cursor-pointer" onClick={() => setDetailId(r.position_id)}>{v}</span>
      ),
    },
    { title: '买入日', dataIndex: 'buy_date', key: 'bd', width: 96, render: fmtDate },
    { title: '卖出日', dataIndex: 'sell_date', key: 'sd', width: 96, render: fmtDate },
    { title: '买入价', dataIndex: 'buy_price', key: 'bp', width: 88, render: (v, r) => <span className="font-mono">{fmtPrice(v, r.price_dec)}</span> },
    {
      title: '卖出价', dataIndex: 'sell_price', key: 'sp', width: 100,
      render: (v, r) => {
        const avg = r.avg_sell_price ?? v
        return (
          <div className="leading-4">
            <div className="font-mono">{fmtPrice(avg, r.price_dec)}</div>
            {(r.sell_count ?? 1) > 1 && (
              <div className="text-[10px] text-gray-400">均价 · 分 {r.sell_count} 笔</div>
            )}
          </div>
        )
      },
    },
    { title: '建仓股数', dataIndex: 'buy_shares', key: 'sh', width: 86, render: (v) => v?.toLocaleString() },
    {
      title: '已实现盈亏', dataIndex: 'realized_pnl', key: 'pnl', width: 120,
      sorter: (a, b) => (a.realized_pnl || 0) - (b.realized_pnl || 0),
      render: (v) => <span className="font-mono font-bold" style={pnlStyle(v)}>{fmtMoney(v)}</span>,
    },
    {
      title: '收益率', dataIndex: 'return_ratio', key: 'rr', width: 92,
      render: (v) => <span className="font-mono" style={pnlStyle(v)}>{fmtPct(v)}</span>,
    },
    {
      title: (
        <ColTitle
          text="执行评分"
          desc="参考《以交易为生》的交易日记载评分法，只评「过程」不评结果。买入分：趋势一致 30 + 入场位置 25 + 风控合规 20 + 盈亏比 15 + 系统信号 10；卖出分：离场纪律 35 + 利润保护 30 + 执行质量 20 + 分批纪律 15。A≥85 / B≥70 / C≥55 / D<55"
        />
      ),
      key: 'score', width: 138,
      render: (_, r) => {
        const s = r.score
        if (!s || s.buy_score == null) return <span className="text-gray-300">-</span>
        const g = (x) => (x ? GRADE_META[x] : null)
        const bg = g(s.buy_grade)
        const sg = g(s.sell_grade)
        return (
          <Tooltip
            title={(
              <div className="text-[11px] leading-5">
                {(s.buy_reasons || []).length > 0 && <div>买入：{(s.buy_reasons || []).join('；')}</div>}
                {(s.sell_reasons || []).length > 0 && <div>卖出：{(s.sell_reasons || []).join('；')}</div>}
                {s.process_label && <div>过程判定：{s.process_label}</div>}
              </div>
            )}
          >
            <div className="leading-4 cursor-help">
              <div className="text-[12px]">
                买 <span className="font-mono font-semibold">{Number(s.buy_score).toFixed(0)}</span>
                {bg && <Tag color={bg.color} className="!mr-0 !ml-0.5 !px-1 !text-[10px] !leading-4">{s.buy_grade}</Tag>}
              </div>
              {s.sell_score != null && (
                <div className="text-[12px] text-gray-500">
                  卖 <span className="font-mono font-semibold">{Number(s.sell_score).toFixed(0)}</span>
                  {sg && <Tag color={sg.color} className="!mr-0 !ml-0.5 !px-1 !text-[10px] !leading-4">{s.sell_grade}</Tag>}
                </div>
              )}
            </div>
          </Tooltip>
        )
      },
    },
    {
      title: (
        <ColTitle
          text="清仓后收益"
          desc="清仓之后该股至今的涨跌幅 —— 正数=卖出后还在涨（卖飞了），负数=卖出后下跌（卖对了）。下方金额 =（最新价 − 卖出均价）× 卖出股数"
        />
      ),
      dataIndex: 'post_exit_change_pct', key: 'post_exit', width: 118,
      sorter: (a, b) => (a.post_exit_change_pct || 0) - (b.post_exit_change_pct || 0),
      render: (v, r) => (v == null
        ? <span className="text-gray-300">-</span>
        : (
          <div className="leading-4">
            <div className="font-mono text-[13px]" style={pnlStyle(v)}>
              {v >= 0 ? '+' : ''}{v.toFixed(2)}%
            </div>
            {r.post_exit_pnl != null && (
              <div className="font-mono text-[10px]" style={pnlStyle(r.post_exit_pnl)}>
                {r.post_exit_pnl >= 0 ? '+' : ''}{fmtMoney(r.post_exit_pnl)}
              </div>
            )}
          </div>
        )),
    },
    {
      title: <ColTitle text="清仓时长" desc="从买入到最终清仓的持仓时长，按自然日折算为天 / 周 / 月 / 年" />,
      dataIndex: 'holding_calendar_days', key: 'hd', width: 88,
      sorter: (a, b) => (a.holding_calendar_days || 0) - (b.holding_calendar_days || 0),
      render: (v) => (v == null ? <span className="text-gray-300">-</span> : fmtHoldingSpan(v)),
    },
    {
      title: '操作', key: 'op', width: 120, fixed: 'right',
      render: (_, r) => (
        <Space size={0}>
          <Button type="link" size="small" onClick={() => setDetailId(r.position_id)}>详情</Button>
          <Popconfirm title="删除该历史记录？" okText="删除" cancelText="取消" onConfirm={() => handleDelete(r.position_id)}>
            <Button type="link" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ]

  // ---- 无账户 ----
  if (!accountsLoading && accounts.length === 0) {
    return (
      <div className="py-20 text-center">
        <Empty
          image={<WalletOutlined style={{ fontSize: 56, color: '#cbd5e1' }} />}
          description={
            <div className="text-gray-500">
              <div className="text-base mb-1">还没有账户</div>
              <div className="text-xs">持仓风控以账户为管理单元，先创建一个账户（资金池）</div>
            </div>
          }
        >
          <Button type="primary" icon={<UserAddOutlined />} onClick={() => setAccountDlg({ open: true, mode: 'create' })}>
            新建账户
          </Button>
        </Empty>
        <AccountDialog
          open={accountDlg.open}
          mode={accountDlg.mode}
          account={account}
          onCancel={() => setAccountDlg({ open: false, mode: 'create' })}
          onOk={() => { setAccountDlg({ open: false, mode: 'create' }); queryClient.invalidateQueries({ queryKey: ['position-accounts'] }) }}
        />
      </div>
    )
  }

  return (
    <div>
      {/* 头部 */}
      <div className="flex items-center justify-between mb-3 flex-wrap gap-2">
        <div className="flex items-center space-x-2">
          <h2 className="text-lg font-bold">持仓列表</h2>
          <Select
            style={{ width: 240 }}
            value={accountId}
            onChange={setAccountId}
            options={accounts.map((a) => ({
              value: a.account_id,
              label: `${a.is_primary ? '★ ' : ''}${a.is_disable ? '⏸ ' : ''}${a.account_name} · 权益 ${fmtMoney(a.current_equity)}`,
            }))}
            loading={accountsLoading}
          />
          <Tag color="blue">{active.length} 活跃</Tag>
          <Tag>{closed.length} 已平仓</Tag>
          {alerts.length > 0 && (
            <Badge count={alertPositionCount} size="small" offset={[4, 0]}>
              <Tag color="red" icon={<ProfileOutlined />}>风险提醒</Tag>
            </Badge>
          )}
        </div>
        <Space wrap>
          <Button icon={<ReloadOutlined />} loading={refreshing} onClick={handleRefresh}>刷新监控</Button>
          <Button icon={<SettingOutlined />} onClick={() => setParamsOpen(true)}>风控参数</Button>
          <Tooltip title="改名 / 调整单笔风险比例 / 出入金 / 启用或禁用该账户">
            <Button
              icon={<EditOutlined />}
              disabled={!account}
              onClick={() => setAccountDlg({ open: true, mode: 'edit' })}
            >
              编辑账户
            </Button>
          </Tooltip>
          <Button icon={<UserAddOutlined />} onClick={() => setAccountDlg({ open: true, mode: 'create' })}>新建账户</Button>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            disabled={!accountId}
            onClick={() => setEntryOpen(true)}
          >
            建仓
          </Button>
        </Space>
      </div>

      {/* 账户看板 */}
      {account && (
        <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-8 gap-2 mb-3">
          <Stat label="当前总权益" value={fmtMoney(account.current_equity)}
            sub={`初始 ${fmtMoney(account.initial_capital)}`}
            color={account.equity_return_ratio >= 0 ? '#ef5350' : '#26a69a'} />
          <Stat label="可用现金" value={fmtMoney(account.current_cash)} />
          <Stat label="持仓市值" value={fmtMoney(account.market_value)} sub={`成本 ${fmtMoney(account.cost_basis)}`} />
          <Stat label="浮动盈亏" value={fmtMoney(account.total_unrealized_pnl)}
            sub={fmtPct(account.unrealized_return_ratio)} color={account.total_unrealized_pnl >= 0 ? '#ef5350' : '#26a69a'}
            desc="所有活跃持仓的未实现盈亏合计 = Σ（最新价 − 前复权成本）× 剩余股数。只算还没卖出的仓位，不含已实现盈亏。下方百分比 = 浮亏 ÷ 持仓成本合计，只看仓位本身，不摊到整个账户。" />
          <Stat label="已实现盈亏" value={fmtMoney(account.total_realized_pnl)}
            color={account.total_realized_pnl >= 0 ? '#ef5350' : '#26a69a'} />
          <Stat label="总风险金额" value={fmtMoney(account.total_position_risk_amount)}
            sub={`占权益 ${((account.total_position_risk_ratio || 0) * 100).toFixed(2)}%`}
            desc="假设所有活跃持仓同时跌到各自的当前止损价，合计会亏多少钱 = Σ max(0, (成本 − 当前止损) × 剩余股数)。止损已被上移到成本价之上的持仓，该项计 0（说明这笔已经不可能亏钱了，利润已锁定）。超过权益 6% 会标红提醒。" 
            tone={account.total_position_risk_ratio > 0.06 ? 'border-red-200 bg-red-50' : 'border-gray-200 bg-white'} />
          <Stat label="活跃持仓" value={`${account.active_positions_count} 笔`}
            sub={account.locked_profit_amount > 0 ? `已锁定利润 ${fmtMoney(account.locked_profit_amount)}` : '止损均低于成本'} />
          <Stat label="账户收益率" value={fmtPct(account.equity_return_ratio)}
            sub={`单笔风险 ${((account.risk_ratio_per_trade || 0) * 100).toFixed(2)}%`}
            desc="（当前总权益 − 净投入本金）÷ 净投入本金。净投入本金 = 入金 − 出金，所以出入金不会被误算成盈利或亏损。注意它和「浮动盈亏」的分母不同：那个只除以持仓成本，这个除以整个账户本金，因此仓位较轻时两者会差很多。" 
            color={account.equity_return_ratio >= 0 ? '#ef5350' : '#26a69a'} />
        </div>
      )}

      {/* 风险提醒 */}
      {alerts.length > 0 && (
        <Alert
          className="mb-3"
          type="error"
          showIcon
          message={
            <div className="flex items-center justify-between gap-2">
              <span>
                {alertPositionCount} 笔持仓触发风控提醒
                {alerts.length !== alertPositionCount && (
                  <span className="text-xs font-normal text-gray-500 ml-1">
                    （共 {alerts.length} 条，含同一笔的多个信号）
                  </span>
                )}
              </span>
              <Button
                type="link"
                size="small"
                className="!px-1 shrink-0"
                onClick={() => setAlertExpanded((v) => !v)}
              >
                {alertExpanded ? '收起明细' : '展开明细'}
              </Button>
            </div>
          }
          description={
            alertExpanded ? (
              <div className="space-y-1 max-h-64 overflow-auto pr-1">
                {alerts.map((a) => (
                  <div key={`${a.position_id}-${a.alertType}`} className="text-xs flex items-start gap-1.5">
                    <Tag className="!mr-0 shrink-0" color={ACTION_META[a.alertType]?.color}>{a.alertType}</Tag>
                    <span
                      className="font-medium cursor-pointer hover:underline shrink-0"
                      onClick={() => setDetailId(a.position_id)}
                    >
                      {a.stock_code} {a.stock_name}
                    </span>
                    <span className="text-gray-500">{a.suggestion}</span>
                  </div>
                ))}
              </div>
            ) : (
              <div className="space-y-1">
                {alertGroups.map((g) => (
                  <div key={g.action} className="text-xs flex items-start gap-1.5">
                    <Tag className="!mr-0 shrink-0" color={ACTION_META[g.action]?.color}>
                      {g.action}
                    </Tag>
                    <span className="font-semibold shrink-0">{g.list.length} 笔：</span>
                    <span className="truncate">
                      {g.list.slice(0, ALERT_NAMES_MAX).map((a, i) => (
                        <span key={a.position_id}>
                          {i > 0 && <span className="text-gray-300">、</span>}
                          <span
                            className="cursor-pointer hover:underline"
                            onClick={() => setDetailId(a.position_id)}
                          >
                            {a.stock_name}
                          </span>
                        </span>
                      ))}
                      {g.list.length > ALERT_NAMES_MAX && (
                        <span className="text-gray-400"> 等 {g.list.length} 只</span>
                      )}
                    </span>
                  </div>
                ))}
                <div className="text-[11px] text-gray-400 pt-0.5">
                  点击股票名称查看详情 · 点「展开明细」看每笔的具体建议
                </div>
              </div>
            )
          }
        />
      )}

      <Tabs
        size="small"
        activeKey={tab}
        onChange={setTab}
        items={[
          {
            key: 'active',
            label: `活跃持仓（${active.length}）`,
            children: (
              <Table
                dataSource={active}
                columns={activeColumns}
                rowKey="position_id"
                loading={listLoading}
                size="small"
                scroll={{ x: 1840 }}
                pagination={{ defaultPageSize: 20, showSizeChanger: true, showTotal: (t) => `共 ${t} 笔` }}
                className="bg-white rounded-lg shadow-sm"
                rowClassName={(r) => (STOP_LOSS_ACTIONS.has(r.action)
                  ? 'position-row-stop'
                  : TAKE_PROFIT_ACTIONS.has(r.action) ? 'position-row-tp' : '')}
              />
            ),
          },
          {
            key: 'closed',
            label: `历史持仓（${closed.length}）`,
            children: (
              <Table
                dataSource={closed}
                columns={closedColumns}
                rowKey="position_id"
                loading={listLoading}
                size="small"
                scroll={{ x: 1380 }}
                pagination={{ defaultPageSize: 20, showSizeChanger: true, showTotal: (t) => `共 ${t} 笔` }}
                className="bg-white rounded-lg shadow-sm"
              />
            ),
          },
          {
            key: 'weekly',
            label: '统计分析',
            children: (
              <WeeklyReviewPanel
                accountId={accountId}
                enabled={tab === 'weekly'}
                onOpenDetail={(id) => setDetailId(id)}
              />
            ),
          },
        ]}
      />

      {/* 弹窗 */}
      <PositionEntryDialog
        open={entryOpen}
        defaultAccountId={accountId}
        accounts={accounts}
        onCancel={() => setEntryOpen(false)}
        onOk={() => { setEntryOpen(false); reload() }}
      />

      <SellPositionDialog
        open={!!sellTarget}
        position={sellTarget}
        onCancel={() => setSellTarget(null)}
        onOk={() => { setSellTarget(null); reload() }}
      />

      <PositionDetailDrawer
        open={!!detailId}
        positionId={detailId}
        onClose={() => setDetailId(null)}
        onChanged={() => reload()}
      />

      <RiskParamsDialog
        open={paramsOpen}
        onCancel={() => setParamsOpen(false)}
        onSaved={() => { setParamsOpen(false); reload() }}
      />

      <AccountDialog
        open={accountDlg.open}
        mode={accountDlg.mode}
        account={account}
        positionCount={positions.length}
        onCancel={() => setAccountDlg({ open: false, mode: 'create' })}
        onOk={() => { setAccountDlg({ open: false, mode: 'create' }); queryClient.invalidateQueries({ queryKey: ['position-accounts'] }) }}
        onDeleted={handleAccountDeleted}
      />
    </div>
  )
}

export default PositionPage
