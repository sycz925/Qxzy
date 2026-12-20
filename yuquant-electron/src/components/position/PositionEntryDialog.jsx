import React, { useEffect, useMemo, useState, useCallback } from 'react'
import {
  Modal, Form, Input, InputNumber, DatePicker, Select, Alert, Row, Col,
  Tag, Spin, Button, message, Tooltip,
} from 'antd'
import { WalletOutlined, QuestionCircleOutlined } from '@ant-design/icons'
import dayjs from 'dayjs'
import { positionApi, calendarApi, stockApi, etfApi } from '../../api'
import Stage2Cell from '../../Stage2Cell'
import TradeTriangle, { breakevenWinRate } from './TradeTriangle'
import { RISK_META, fmtPrice, fmtMoney, assetLabel, textWidth } from './utils'

const { TextArea } = Input

// ---- 交易日列表（模块级缓存，日期选择器用来禁用周末/节假日）----
let _tdCache = null
let _tdLoading = null
async function loadTradingDays() {
  if (_tdCache) return _tdCache
  if (_tdLoading) return _tdLoading
  const end = dayjs().format('YYYYMMDD')
  const start = dayjs().subtract(3, 'year').format('YYYYMMDD')
  _tdLoading = calendarApi.getTradingDays(start, end)
    .then((r) => {
      const arr = Array.isArray(r) ? r : (r?.data || [])
      _tdCache = new Set(arr)
      return _tdCache
    })
    .catch(() => {
      _tdCache = new Set()   // 失败时退化为「只禁周末」
      return _tdCache
    })
    .finally(() => { _tdLoading = null })
  return _tdLoading
}

const fmtDateLabel = (d) => {
  const s2 = String(d || '')
  return s2.length === 8 ? `${s2.slice(4, 6)}-${s2.slice(6)}` : s2
}

const isFin = (v) => v !== null && v !== undefined && v !== '' && isFinite(Number(v))

/**
 * 建仓预览用迷你 K 线：近 N 根日线 + 止损 / 买入 / 止盈三条参考线。
 * 纯 SVG 实现（不复用 lightweight-charts）：弹窗里图表尺寸固定、无需交互，
 * 用 canvas 图表反而要处理挂载时序和 resize，得不偿失。
 */
function MiniKline({ bars, buyPrice, stopPrice, tpPrice, dec }) {
  if (!bars || !bars.length) return null

  const n = bars.length
  const W = 460
  const H = 168
  const PAD_T = 8
  const PAD_B = 16
  const PAD_L = 4

  const barHi = Math.max(...bars.map((b) => Number(b.high)))
  const barLo = Math.min(...bars.map((b) => Number(b.low)))

  const lines = []
  if (isFin(stopPrice)) lines.push({ key: 'stop', v: Number(stopPrice), color: '#26a69a', text: `止损 ${fmtPrice(stopPrice, dec)}` })
  if (isFin(buyPrice)) lines.push({ key: 'buy', v: Number(buyPrice), color: '#6b7280', text: `买入 ${fmtPrice(buyPrice, dec)}` })
  if (isFin(tpPrice)) lines.push({ key: 'tp', v: Number(tpPrice), color: '#ef5350', text: `止盈 ${fmtPrice(tpPrice, dec)}` })
  const padR = Math.max(46, ...lines.map((l) => textWidth(l.text) + 12))

  // 纵轴范围：K 线本身 + 三条参考线；若参考线把范围拉得过宽（例如止盈很远），
  // 就退回「K 线 + 止损 + 买入」，让止盈线贴在上边缘，避免 K 线被压成一条线。
  const stopV = isFin(stopPrice) ? Number(stopPrice) : barLo
  const buyV = isFin(buyPrice) ? Number(buyPrice) : barHi
  const tpV = isFin(tpPrice) ? Number(tpPrice) : barHi
  const barSpan = Math.max(barHi - barLo, 0.01)
  let lo = Math.min(barLo, stopV, buyV, tpV)
  let hi = Math.max(barHi, stopV, buyV, tpV)
  if (hi - lo > barSpan * 2.2) {
    lo = Math.min(barLo, stopV)
    hi = Math.max(barHi, buyV)
  }
  const vPad = Math.max((hi - lo) * 0.06, 0.01)
  lo -= vPad
  hi += vPad

  const plotW = W - PAD_L - padR
  const step = plotW / n
  const bw = Math.max(2, Math.min(9, step * 0.62))

  const y = (v) => {
    const yy = PAD_T + ((hi - v) / (hi - lo)) * (H - PAD_T - PAD_B)
    return Math.max(PAD_T, Math.min(H - PAD_B, yy))
  }

  const lastDate = String(bars[n - 1].trade_date || '')
  const lastX = PAD_L + step * (n - 0.5)

  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full block">
      {/* 买入日高亮 */}
      <rect x={PAD_L + step * (n - 1)} y={PAD_T} width={step} height={H - PAD_T - PAD_B} fill="#eff6ff" />
      {/* K 线 */}
      {bars.map((b, i) => {
        const o = Number(b.open)
        const c = Number(b.close)
        const h = Number(b.high)
        const l = Number(b.low)
        const up = c >= o
        const color = up ? '#ef5350' : '#26a69a'
        const cx = PAD_L + step * (i + 0.5)
        const yO = y(o)
        const yC = y(c)
        const top = Math.min(yO, yC)
        const hgt = Math.max(1, Math.abs(yC - yO))
        return (
          <g key={`${b.trade_date}-${i}`}>
            <line x1={cx} x2={cx} y1={y(h)} y2={y(l)} stroke={color} strokeWidth="1" />
            <rect x={cx - bw / 2} y={top} width={bw} height={hgt} fill={color} stroke={color} strokeWidth="0.8" />
          </g>
        )
      })}
      {/* 三条参考线 + 右侧数值 */}
      {lines.map((l) => (
        <g key={l.key}>
          <line x1={PAD_L} y1={y(l.v)} x2={W - padR} y2={y(l.v)}
            stroke={l.color} strokeWidth="1" strokeDasharray="4 3" opacity="0.9" />
          <text x={W - padR + 5} y={y(l.v) + 3.2} fontSize="9.5" fill={l.color}>{l.text}</text>
        </g>
      ))}
      {/* 买入日三角标记 */}
      <polygon points={`${lastX - 3.2},${H - PAD_B + 2} ${lastX + 3.2},${H - PAD_B + 2} ${lastX},${H - PAD_B - 4.5}`} fill="#2563eb" />
      <text x={PAD_L} y={H - 3} fontSize="9" fill="#9ca3af">{fmtDateLabel(bars[0].trade_date)}</text>
      <text x={W - padR} y={H - 3} fontSize="9" fill="#9ca3af" textAnchor="end">{fmtDateLabel(lastDate)}</text>
    </svg>
  )
}

/** 建仓弹窗：输入代码/日期/价格/股数 → 实时风控预览 → 确认建仓 */
export default function PositionEntryDialog({ open, defaultAccountId, accounts = [], onCancel, onOk }) {
  const [form] = Form.useForm()
  const [preview, setPreview] = useState(null)
  const [loading, setLoading] = useState(false)
  const [creating, setCreating] = useState(false)
  const [barInfo, setBarInfo] = useState(null)
  const [barError, setBarError] = useState(null)
  const [error, setError] = useState(null)
  const [forceNeeded, setForceNeeded] = useState(false)
  const [tradingDays, setTradingDays] = useState(null)
  const [miniBars, setMiniBars] = useState([])
  const [miniKey, setMiniKey] = useState('')      // H 线对应的「代码|买入日」，避免换了代码还显示旧图
  const [miniLoading, setMiniLoading] = useState(false)
  const [showChart, setShowChart] = useState(false)   // 默认收起：不点不开，避免边填边刷新

  const values = Form.useWatch([], form) || {}

  // 当前页面选中的账户；没有显式传入时退回第一个账户
  const initialAccount = defaultAccountId || (accounts[0] && accounts[0].account_id)
  const singleAccount = accounts.length === 1

  const accountOptions = useMemo(
    () => accounts.map((a) => ({
      value: a.account_id,
      label: `${a.account_name}（权益 ${fmtMoney(a.current_equity)}）`,
    })),
    [accounts],
  )

  // ⚠ 初始值必须走 Form 的 initialValues —— 在 useEffect 里调 setFieldsValue
  // 会因为 Modal 内容还没挂载、Form 尚未连接而静默失效（表现为账户和买入日期全空）。
  // 配合 Modal 的 destroyOnHidden：每次打开都重新挂载，initialValues 重新生效。
  // 注意：不要 useMemo 住 dayjs()，否则跨天后再打开会带出上次的日期。
  // Form 只在挂载瞬间读一次 initialValues，每次渲染重建对象没有副作用。
  const initialValues = {
    account_id: initialAccount,
    buy_date: dayjs(),      // 默认当天，仍可自由选择历史交易日
    buy_shares: 100,
  }

  // 打开/关闭时的副作用清理（不在这里写表单值）
  useEffect(() => {
    if (!open) {
      form.resetFields()
      setPreview(null)
      setBarInfo(null)
      setBarError(null)
      setMiniBars([])
      setMiniKey('')
      setShowChart(false)
      setError(null)
      setForceNeeded(false)
      return
    }
    // 兜底：如果打开时账户列表还没加载完，等它到了再补填（不覆盖用户已选）
    if (!form.getFieldValue('account_id') && initialAccount) {
      form.setFieldValue('account_id', initialAccount)
    }
  }, [open, initialAccount, form])

  // 打开时拉取交易日列表（仅一次，模块级缓存）
  useEffect(() => {
    if (!open) return undefined
    let cancelled = false
    loadTradingDays().then((set) => { if (!cancelled) setTradingDays(set) })
    return () => { cancelled = true }
  }, [open])

  // 代码 + 日期 → 取当日行情，自动填买入价
  useEffect(() => {
    if (!open) return
    const code = (values.stock_code || '').trim()
    const date = values.buy_date
    // 代码必须是 6 位数字才去查行情，避免输入过程中反复发请求
    if (!/^\d{6}$/.test(code) || !date) {
      setBarInfo(null)
      setBarError(null)
      return
    }
    let cancelled = false
    const timer = setTimeout(async () => {
      try {
        const res = await positionApi.getBar(code, dayjs(date).format('YYYYMMDD'))
        if (cancelled) return
        setBarInfo(res)
        setBarError(null)
        const cur = form.getFieldValue('buy_price')
        if (cur === undefined || cur === null || cur === '') {
          form.setFieldValue('buy_price', res.close)
        }
      } catch (e) {
        if (cancelled) return
        setBarInfo(null)
        setBarError(e?.response?.data?.detail?.message || e?.response?.data?.detail || '该日期无行情')
      }
    }, 350)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [open, values.stock_code, values.buy_date])

  // 迷你 K 线取数：**只有点了「查看 K 线」才拉数据**，避免输入过程中频繁请求/刷新
  const barsKey = `${(values.stock_code || '').trim()}|${
    values.buy_date ? dayjs(values.buy_date).format('YYYYMMDD') : ''
  }`

  useEffect(() => {
    if (!open || !showChart) return undefined
    const code = (values.stock_code || '').trim()
    const date = values.buy_date
    if (!barInfo || !/^\d{6}$/.test(code) || !date) return undefined
    let cancelled = false
    setMiniLoading(true)
    const timer = setTimeout(async () => {
      try {
        const end = dayjs(date).format('YYYYMMDD')
        const start = dayjs(date).subtract(120, 'day').format('YYYYMMDD')
        const fn = barInfo.asset_type === 'etf' ? etfApi.getDailyData : stockApi.getDailyData
        const res = await fn(code, start, end, 30)
        if (cancelled) return
        const rows = (res?.data || res || [])
          .map((b) => ({
            trade_date: b.trade_date,
            open: Number(b.open),
            high: Number(b.high),
            low: Number(b.low),
            close: Number(b.close),
          }))
          .filter((b) => isFin(b.open) && isFin(b.high) && isFin(b.low) && isFin(b.close))
        setMiniBars(rows)
        setMiniKey(`${code}|${end}`)
      } catch (e) {
        if (!cancelled) setMiniBars([])
      } finally {
        if (!cancelled) setMiniLoading(false)
      }
    }, 120)
    return () => { cancelled = true; clearTimeout(timer); setMiniLoading(false) }
  }, [open, showChart, barInfo?.asset_type, values.stock_code, values.buy_date])

  // 风控预览（防抖）
  useEffect(() => {
    if (!open) return
    const { account_id, stock_code, buy_date, buy_price, buy_shares } = values
    if (!/^\d{6}$/.test((stock_code || '').trim())) {
      setPreview(null)
      setError(null)
      return
    }
    if (!account_id || !stock_code || !buy_date || !buy_price || !buy_shares) {
      setPreview(null)
      setError(null)
      setForceNeeded(false)
      return
    }
    let cancelled = false
    const timer = setTimeout(async () => {
      setLoading(true)
      try {
        const res = await positionApi.preview({
          account_id,
          stock_code: stock_code.trim(),
          buy_date: dayjs(buy_date).format('YYYYMMDD'),
          buy_price: Number(buy_price),
          buy_shares: Number(buy_shares),
        })
        if (cancelled) return
        setPreview(res)
        setError(null)
        setForceNeeded(res.risk_check_status !== 'PASS')
      } catch (e) {
        if (cancelled) return
        setPreview(null)
        setForceNeeded(false)
        setError(e?.response?.data?.detail?.message || e?.response?.data?.detail || '预览失败')
      } finally {
        if (!cancelled) setLoading(false)
      }
    }, 420)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [open, values.account_id, values.stock_code, values.buy_date, values.buy_price, values.buy_shares])

  const handleCreate = useCallback(async (force) => {
    let v
    try {
      v = await form.validateFields()
    } catch (e) {
      return
    }
    setCreating(true)
    try {
      const res = await positionApi.create({
        account_id: v.account_id,
        stock_code: v.stock_code.trim(),
        buy_date: dayjs(v.buy_date).format('YYYYMMDD'),
        buy_price: Number(v.buy_price),
        buy_shares: Number(v.buy_shares),
        force: !!force,
        note: v.note || null,
      })
      message.success(`已建仓 ${res.stock_code} ${res.stock_name}`)
      onOk?.(res)
    } catch (e) {
      const detail = e?.response?.data?.detail
      if (e?.response?.status === 409 && detail && detail.preview) {
        setPreview(detail.preview)
        setForceNeeded(true)
        message.warning(detail.message || '风险超标，请确认后建仓')
      } else {
        message.error(detail?.message || detail || '建仓失败')
      }
    } finally {
      setCreating(false)
    }
  }, [form, onOk])

  // Cmd/Ctrl + Enter 直接提交
  useEffect(() => {
    if (!open) return undefined
    const onKey = (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
        e.preventDefault()
        handleCreate(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, handleCreate])

  const dec = preview?.price_dec ?? 2
  const riskMeta = preview ? RISK_META[preview.risk_check_status] : null
  // 展示条件：用户点了「查看」+ 数据已拉到 + 数据确实属于当前「代码|买入日」
  const chartReady = showChart && miniBars.length > 0 && miniKey === barsKey

  // 买入价是否明显偏离当日行情（防手滑填错）
  const priceWarn = useMemo(() => {
    if (!barInfo || !preview?.buy_price) return null
    const p = Number(preview.buy_price)
    const hi = Number(barInfo.high)
    const lo = Number(barInfo.low)
    if (!isFinite(p) || !isFinite(hi) || !isFinite(lo)) return null
    if (hi > 0 && p > hi * 1.02) {
      return `买入价 ${fmtPrice(p, dec)} 高于当日最高价 ${fmtPrice(hi, dec)} 2% 以上，请确认是否填错`
    }
    if (lo > 0 && p < lo * 0.98) {
      return `买入价 ${fmtPrice(p, dec)} 低于当日最低价 ${fmtPrice(lo, dec)} 2% 以上，请确认是否填错`
    }
    return null
  }, [barInfo, preview, dec])

  // 关键结论：最大亏损额 / 占权益 / 盈亏比
  const keyStats = useMemo(() => {
    if (!preview) return null
    const buy = Number(preview.buy_price) || 0
    const stop = Number(preview.initial_stop_loss_price) || 0
    const tp = Number(preview.take_profit_reference_price) || 0
    const shares = Number(values.buy_shares) || 0
    const riskPs = Number(preview.risk_per_share) || 0
    const equity = Number(preview.current_equity) || 0
    const maxLoss = Math.max(buy - stop, 0) * shares
    return {
      maxLoss,
      lossPct: equity > 0 ? (maxLoss / equity) * 100 : 0,
      rr: riskPs > 0 ? (tp - buy) / riskPs : null,
      stopPct: buy > 0 ? ((stop - buy) / buy) * 100 : null,
      tpPct: buy > 0 ? ((tp - buy) / buy) * 100 : null,
      downRatio: buy > stop && tp > buy
        ? Math.min(Math.max((buy - stop) / ((buy - stop) + (tp - buy)) * 100, 8), 92)
        : 50,
    }
  }, [preview, values.buy_shares])

  return (
    <Modal
      title="建仓（新增持仓）"
      open={open}
      onCancel={onCancel}
      destroyOnHidden
      width={880}
      maskClosable={false}
      footer={[
        <Button key="cancel" onClick={onCancel}>取消</Button>,
        forceNeeded && preview ? (
          <Button key="force" danger loading={creating} onClick={() => handleCreate(true)}>
            仍按 {preview.buy_shares} 股建仓
          </Button>
        ) : null,
        <Button
          key="ok"
          type="primary"
          loading={creating}
          disabled={!preview || !!error}
          onClick={() => handleCreate(false)}
          title="Cmd/Ctrl + Enter"
        >
          确认建仓
        </Button>,
      ]}
    >
      <Row gutter={20} className="mt-2">
        {/* 左：表单 */}
        <Col xs={24} md={11}>
          <Form form={form} layout="vertical" preserve={false} initialValues={initialValues}>
            {/* 账户：隐藏字段负责校验，可见部分压缩成一行，不再占 label+extra 三行高度 */}
            <Form.Item name="account_id" hidden rules={[{ required: true, message: '请选择账户' }]}>
              <Input />
            </Form.Item>
            <div className="flex items-center gap-1.5 mb-3 text-xs text-gray-500">
              <WalletOutlined className="text-blue-600" />
              <span className="shrink-0">账户</span>
              {singleAccount ? (
                <>
                  <span className="font-medium text-[13px] text-gray-800 truncate">
                    {accounts[0].account_name}
                  </span>
                  <span className="text-gray-400 shrink-0">
                    · 权益 {fmtMoney(accounts[0].current_equity)}
                  </span>
                </>
              ) : (
                <Select
                  size="small"
                  variant="borderless"
                  value={values.account_id}
                  placeholder="选择账户"
                  options={accountOptions}
                  style={{ minWidth: 220, maxWidth: '100%' }}
                  popupMatchSelectWidth={false}
                  onChange={(v) => form.setFieldValue('account_id', v)}
                />
              )}
            </div>

            <Row gutter={12}>
              <Col span={13}>
              <Form.Item
                name="stock_code"
                label="代码（个股 / ETF）"
                rules={[
                  { required: true, message: '请输入代码' },
                  { pattern: /^\d{6}$/, message: '代码必须是 6 位数字' },
                ]}
                extra={(() => {
                  const c = (values.stock_code || '').trim()
                  if (c.length > 0 && !/^\d{6}$/.test(c)) {
                    return `代码需为 6 位数字，当前 ${c.length} 位`
                  }
                  if (barInfo) return `${barInfo.stock_name}（${assetLabel(barInfo.asset_type)}）`
                  return barError || '输入完整的 6 位代码后自动带出当日收盘价'
                })()}
              >
                <Input placeholder="如 000001 / 510300" maxLength={6} />
              </Form.Item>
              </Col>
              <Col span={11}>
              <Form.Item
                name="buy_date"
                label="买入日期"
                rules={[{ required: true, message: '请选择买入日期' }]}
                extra="默认今天，只能选历史交易日（周末、节假日、未来不可选）"
              >
                <DatePicker
                  style={{ width: '100%' }}
                  allowClear={false}
                  inputReadOnly={false}
                  format="YYYY-MM-DD"
                  disabledDate={(d) => {
                    if (!d) return false
                    if (d.isAfter(dayjs(), 'day')) return true        // 未来
                    const dow = d.day()
                    if (dow === 0 || dow === 6) return true           // 周末
                    // 非交易日（节假日/停市）；列表未就绪时跳过，由后端兜底校验
                    if (tradingDays && tradingDays.size > 0
                        && !tradingDays.has(d.format('YYYYMMDD'))) return true
                    return false
                  }}
                />
              </Form.Item>
              </Col>
            </Row>

            <Row gutter={12}>
              <Col span={12}>
                <Form.Item name="buy_price" label={`买入价${barInfo ? '（元）' : ''}`} rules={[{ required: true, message: '请输入买入价' }]}>
                  <InputNumber min={0.001} step={0.01} style={{ width: '100%' }} placeholder="成交价" />
                </Form.Item>
              </Col>
              <Col span={12}>
                <Form.Item
                  name="buy_shares"
                  label="买入股数"
                  rules={[{ required: true, message: '请输入股数' }]}
                  extra="A 股/ETF 均为 100 股整数倍"
                >
                  <InputNumber min={100} step={100} style={{ width: '100%' }} />
                </Form.Item>
              </Col>
            </Row>

            {/* 股数快捷：建议值 + 常用手数 */}
            <div className="flex items-center flex-wrap gap-1 -mt-2 mb-2">
              {preview?.suggested_max_shares > 0 && (
                <Button
                  size="small"
                  type={Number(values.buy_shares) === preview.suggested_max_shares ? 'primary' : 'default'}
                  onClick={() => form.setFieldValue('buy_shares', preview.suggested_max_shares)}
                >
                  建议 {preview.suggested_max_shares.toLocaleString()} 股
                </Button>
              )}
              {[1, 3, 5, 10].map((k) => (
                <Button
                  key={k}
                  size="small"
                  onClick={() => form.setFieldValue('buy_shares', k * 100)}
                >
                  {k} 手
                </Button>
              ))}
            </div>

            {barInfo && (
              <div className="text-xs text-gray-500 -mt-2 mb-3 flex items-center flex-wrap gap-x-1">
                <span>{barInfo.trade_date} 行情：</span>
                {[['开', barInfo.open], ['高', barInfo.high], ['低', barInfo.low], ['收', barInfo.close]]
                  .map(([label, val], i) => {
                    const picked = Number(values.buy_price) === Number(val)
                    return (
                      <span key={label} className="inline-flex items-center">
                        {i > 0 && <span className="mx-1 text-gray-300">·</span>}
                        <span>{label}</span>
                        <Tooltip title={`点击填入买入价 ${fmtPrice(val, barInfo.price_dec)}`}>
                          <span
                            role="button"
                            tabIndex={0}
                            onClick={() => form.setFieldValue('buy_price', val)}
                            onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') form.setFieldValue('buy_price', val) }}
                            className={`ml-0.5 font-mono cursor-pointer rounded px-1 -mx-0.5 transition-colors ${
                              picked
                                ? 'text-blue-600 font-bold bg-blue-50'
                                : 'text-blue-600 hover:bg-blue-50 hover:underline'
                            }`}
                          >
                            {fmtPrice(val, barInfo.price_dec)}
                          </span>
                        </Tooltip>
                      </span>
                    )
                  })}
                <span className="mx-2 text-gray-300">|</span>
                <span>二阶段</span>
                <Stage2Cell isStage2={barInfo.is_stage2} detail={barInfo.stage2_detail} />
              </div>
            )}

            <Form.Item name="note" label="备注（可选）">
              <TextArea rows={2} maxLength={200} placeholder="如：突破平台买入 / 板块轮动" />
            </Form.Item>
          </Form>
        </Col>

        {/* 右：风控预览 */}
        <Col xs={24} md={13}>
          <div className="rounded-lg border border-gray-200 bg-gray-50 p-3 h-full min-h-[300px]">
            <div className="flex items-center justify-between mb-2">
              <span className="text-sm font-bold text-gray-700 flex items-center gap-1">
                事前风控预览
                <Tooltip title={
                  <span className="text-[12px] leading-5">
                    止损 = 买入价 − k_initial×ATR<br />
                    止盈参考 = 买入价 + k_take_profit×ATR<br />
                    移动止损 = 最高价 − k_trail×ATR（MTR 过滤后只上移）<br />
                    止盈参考为提醒位，非强制卖出价。
                  </span>
                }>
                  <QuestionCircleOutlined className="text-gray-300 cursor-help text-[13px]" />
                </Tooltip>
              </span>
              {loading && <Spin size="small" />}
            </div>

            {error && <Alert type="error" showIcon message={error} />}

            {!error && !preview && !loading && (
              <div className="text-xs text-gray-400 mt-8 text-center">
                填写代码、日期、价格、股数后<br />自动计算 ATR 止损 / 止盈参考 / 建议股数
              </div>
            )}

            {preview && (
              <>
                <div className="mb-2 flex items-center flex-wrap gap-2">
                  <span className="font-bold">{preview.stock_name}</span>
                  <Tag>{preview.stock_code}</Tag>
                  <Tag color="blue">{assetLabel(preview.asset_type)}</Tag>
                  {riskMeta && <Tag color={riskMeta.color}>{riskMeta.label}</Tag>}
                </div>

                {/* 迷你K线：默认收起（占位框同高，展开不跳版），点「查看」才拉数据 */}
                {chartReady ? (
                  <div className="mb-2 rounded-md border border-gray-200 bg-white px-2 pt-1 pb-0.5">
                    <div className="flex items-center justify-between text-[11px] text-gray-400">
                      <span>近 {miniBars.length} 根日K（截至买入日）· ▲ 买入日</span>
                      <button
                        type="button"
                        className="text-blue-600 hover:underline shrink-0"
                        onClick={() => setShowChart(false)}
                      >收起</button>
                    </div>
                    <MiniKline
                      bars={miniBars}
                      buyPrice={preview.buy_price}
                      stopPrice={preview.initial_stop_loss_price}
                      tpPrice={preview.take_profit_reference_price}
                      dec={dec}
                    />
                  </div>
                ) : (
                  <div className="mb-2 h-[172px] rounded-md border border-dashed border-gray-300 bg-white/60 flex flex-col items-center justify-center gap-2">
                    {showChart && !miniLoading && miniKey === barsKey ? (
                      <span className="text-[11.5px] text-gray-400">该期间没有可用的日线数据</span>
                    ) : (
                      <>
                        <span className="text-[11.5px] text-gray-400">
                          K 线标注预览：止损 / 买入 / 止盈 三条线在近期 K 线上的位置
                        </span>
                        <Button size="small" loading={miniLoading} onClick={() => setShowChart(true)}>
                          查看 K 线（30 根）
                        </Button>
                      </>
                    )}
                  </div>
                )}

                {/* 关键结论：一眼看到会亏多少、赚多少 */}
                {keyStats && (
                  <div className="mb-2 rounded-md border border-gray-200 bg-white px-2.5 py-2">
                    <div className="flex items-baseline justify-between mb-1.5">
                      <span className="text-xs text-gray-500">
                        若触发止损，本笔亏损
                      </span>
                      <span className="font-mono text-sm font-bold" style={{ color: '#26a69a' }}>
                        {fmtMoney(keyStats.maxLoss)}
                        <span className="text-[11px] font-normal text-gray-400 ml-1">
                          （占权益 {keyStats.lossPct.toFixed(2)}%）
                        </span>
                      </span>
                    </div>

                    {/* 价格阶梯：止损 — 买入价 — 止盈参考 */}
                    <div className="flex justify-between text-[11px] font-mono mb-0.5">
                      <span style={{ color: '#26a69a' }}>{fmtPrice(preview.initial_stop_loss_price, dec)}</span>
                      <span className="font-bold text-gray-800">{fmtPrice(preview.buy_price, dec)}</span>
                      <span style={{ color: '#ef5350' }}>{fmtPrice(preview.take_profit_reference_price, dec)}</span>
                    </div>
                    <div className="flex h-1.5 rounded-full overflow-hidden bg-gray-100">
                      <div style={{ width: `${keyStats.downRatio}%`, background: '#26a69a' }} />
                      <div style={{ width: `${100 - keyStats.downRatio}%`, background: '#ef5350' }} />
                    </div>
                    <div className="flex justify-between text-[10px] text-gray-400 mt-0.5">
                      <span>
                        止损 {keyStats.stopPct != null ? keyStats.stopPct.toFixed(2) : '-'}%
                      </span>
                      <span>
                        止盈 {keyStats.tpPct != null ? `+${keyStats.tpPct.toFixed(2)}` : '-'}%
                        {keyStats.rr != null && ` · 预计盈亏比率 ${keyStats.rr.toFixed(2)}`}
                      </span>
                    </div>
                  </div>
                )}

                {preview && keyStats && (
                  <div className="mt-2">
                    <TradeTriangle
                      riskPct={preview.expected_loss_pct ?? (keyStats.stopPct != null ? Math.abs(keyStats.stopPct) : null)}
                      rewardPct={preview.expected_profit_pct ?? keyStats.tpPct}
                      ratio={preview.reward_risk_ratio ?? keyStats.rr}
                      breakeven={preview.breakeven_win_rate ?? breakevenWinRate(
                        preview.expected_loss_pct ?? (keyStats.stopPct != null ? Math.abs(keyStats.stopPct) : 0),
                        preview.expected_profit_pct ?? (keyStats.tpPct ?? 0),
                      )}
                    />
                  </div>
                )}

                <div className="mt-2 flex flex-wrap items-center gap-x-3.5 gap-y-0.5 text-[11.5px] text-gray-500">
                  <span>ATR({preview.atr_period}) <b className="text-gray-700 tabular-nums">{fmtPrice(preview.atr_entry, dec)}</b></span>
                  <span>每股风险 <b className="text-gray-700 tabular-nums">{fmtPrice(preview.risk_per_share, dec)}</b></span>
                  <span>建议上限 <b className="text-gray-700 tabular-nums">{preview.suggested_max_shares?.toLocaleString()}</b> 股</span>
                  <span>买入金额 <b className="text-gray-700 tabular-nums">{fmtMoney(preview.position_value)}</b></span>
                  <span>可承受亏损 <b className="text-gray-700 tabular-nums">{fmtMoney(preview.max_loss_per_trade)}</b></span>
                </div>

                    {priceWarn && (
                  <Alert className="mt-2" showIcon type="warning" message={priceWarn} />
                )}

                {preview.data_pending && (
                  <Alert
                    className="mt-2"
                    showIcon
                    type="info"
                    message="买入日行情尚未同步"
                    description="不影响建仓：ATR 用买入日之前的日线计算。建仓后点「刷新监控」会自动补齐该股日线；补齐前止损轨迹暂不可用。"
                  />
                )}

                {(preview.messages || []).map((m, i) => (
                  <Alert
                    key={i}
                    className="mt-2"
                    showIcon
                    type={preview.risk_check_status === 'PASS' ? 'success'
                      : preview.risk_check_status === 'REJECT' ? 'error' : 'warning'}
                    message={m}
                    action={preview.suggested_max_shares > 0 && preview.risk_check_status !== 'PASS' ? (
                      <Button size="small" onClick={() => form.setFieldValue('buy_shares', preview.suggested_max_shares)}>
                        采用建议股数
                      </Button>
                    ) : null}
                  />
                ))}

              </>
            )}
          </div>
        </Col>
      </Row>
    </Modal>
  )
}
