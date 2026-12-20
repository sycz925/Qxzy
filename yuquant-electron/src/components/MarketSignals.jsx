import React, { useState, useEffect } from 'react'
import { Spin, Modal, Table, Button, Tooltip } from 'antd'
import { useNavigate } from 'react-router-dom'
import { marketReviewApi } from '../api'
import { DownOutlined, UpOutlined, LikeFilled } from '@ant-design/icons'

// 板块卡片三列口径说明（与后端 app/server/services/market_sectors.py::build_cluster_roles 一致）
const ROLE_TIPS = {
  pioneer: '先锋：板块内（剔除 ST、停牌/零成交）50 日涨幅最高的 3 只。看的是「这一波谁涨得多」，与是否创新高无关。',
  mainForce: '中军：流通市值前 10 只里，50 日涨幅最高的 3 只。看的是「大块头里谁最强」。',
  followers: '后排：流通市值最小的 20 只里，当日涨幅最高的 2 只。看的是「小票里今天谁最活跃」。'
}

// 带口径说明的表头
const RoleHeader = ({ role, children, className = '' }) => (
  <Tooltip title={ROLE_TIPS[role]}>
    <span className={`cursor-help border-b border-dotted border-gray-300 ${className}`}>{children}</span>
  </Tooltip>
)

// 满分板块判定（与后端 app/server/services/market_sectors.py::is_full_score_rps 同一口径）
// 条件：(RPS10>99 或 RPS20>99) 且 RPS50>99 且 (RPS120>99 或 RPS250>99)
const isFullScoreSector = (item) => {
  if (!item) return false
  if (item.full_score != null) return !!item.full_score
  const n = (v) => {
    const num = Number(v)
    return Number.isFinite(num) ? num : 0
  }
  return ((n(item.rps_10) > 99 || n(item.rps_20) > 99)
    && n(item.rps_50) > 99
    && (n(item.rps_120) > 99 || n(item.rps_250) > 99))
}

const FULL_SCORE_TIP = '满分板块：(RPS10>99 或 RPS20>99) 且 RPS50>99 且 (RPS120>99 或 RPS250>99)'

const FullScoreCorner = ({ item }) => {
  if (!isFullScoreSector(item)) return null
  return (
    <Tooltip title={FULL_SCORE_TIP}>
      <span
        className="absolute left-0 top-0 h-[22px] w-[22px] cursor-help"
        style={{
          background: 'linear-gradient(135deg, #fb923c 0%, #f59e0b 100%)',
          clipPath: 'polygon(0 0, 100% 0, 0 100%)',
        }}
      >
        <LikeFilled
          style={{ position: 'absolute', left: 2.5, top: 1.5, fontSize: 9, color: '#fff', lineHeight: 1 }}
        />
      </span>
    </Tooltip>
  )
}

// 从股票字符串解析当日涨幅，返回颜色class
// 涨幅>5%红、涨幅<-2%绿、其他蓝
const getStockColor = (stock) => {
  if (!stock) return 'bg-blue-50 text-blue-700 border-blue-200'
  // 匹配 "今日+13.3%" 或 "(+20.0%)" 中的最后一个数字
  const match = stock.match(/今日([+-]?\d+\.?\d*)%/) || stock.match(/\(([+-]?\d+\.?\d*)%\)/)
  if (match) {
    const chg = parseFloat(match[1])
    if (chg > 5) return 'bg-red-50 text-red-700 border-red-200'
    if (chg < -2) return 'bg-green-50 text-green-700 border-green-200'
  }
  return 'bg-blue-50 text-blue-700 border-blue-200'
}

// 从股票字符串中提取股票代码
const extractStockCode = (stock) => {
  if (!stock) return null
  // 匹配括号中的数字代码，如 "平安银行(000001)" 或 "平安银行(000001 今日+1.5%)"
  const match = stock.match(/\((\d{6})/)
  return match ? match[1] : null
}

// 从股票字符串中提取股票名称
const extractStockName = (stock) => {
  if (!stock) return null
  // 匹配括号前的名称
  const match = stock.match(/^(.+?)\(/)
  return match ? match[1] : stock
}

const StockTag = ({ stock, className = '' }) => {
  const navigate = useNavigate()
  const stockCode = extractStockCode(stock)
  const stockName = extractStockName(stock)
  
  const handleClick = () => {
    if (stockCode) {
      // 如果有股票代码，直接用代码搜索
      navigate(`/search?code=${stockCode}&name=${encodeURIComponent(stockName || stockCode)}`)
    } else if (stockName) {
      // 如果没有股票代码但有名称，用关键词搜索
      navigate(`/search?keyword=${encodeURIComponent(stockName)}`)
    }
  }
  
  return (
    <span 
      className={`font-mono text-[11px] px-1.5 py-0.5 rounded border mr-1 mb-1 inline-block whitespace-nowrap ${getStockColor(stock)} ${(stockCode || stockName) ? 'cursor-pointer hover:opacity-80' : ''} ${className}`}
      onClick={handleClick}
    >
      {stock}
    </span>
  )
}

function MarketSignals({ date }) {
  const navigate = useNavigate()
  const [signalsData, setSignalsData] = useState(null)
  const [blocksData, setBlocksData] = useState(null)
  const [lpsData, setLpsData] = useState(null)
  const [activeData, setActiveData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [modalVisible, setModalVisible] = useState(false)
  const [modalTitle, setModalTitle] = useState('')
  const [modalData, setModalData] = useState([])
  const [clustersExpanded, setClustersExpanded] = useState(false)

  useEffect(() => {
    loadData()
  }, [date])

  const loadData = async () => {
    setLoading(true)
    setError(null)
    try {
      const [signalsRes, blocksRes, lpsRes, activeRes] = await Promise.all([
        marketReviewApi.getSignals(date),
        marketReviewApi.getNewHighBlocks(date),
        marketReviewApi.getLowPositionSectors(date),
        marketReviewApi.getActiveSectors(date)
      ])
      setSignalsData(signalsRes)
      setBlocksData(blocksRes)
      setLpsData(lpsRes)
      setActiveData(activeRes)
    } catch (e) {
      console.error('加载市场数据失败:', e)
      setError(e.response?.data?.detail || '加载失败')
    } finally {
      setLoading(false)
    }
  }

  if (loading) {
    return (
      <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-12 flex flex-col items-center justify-center">
        <Spin size="large" />
        <p className="mt-4 text-sm text-gray-500 font-medium">分析市场状态...</p>
      </div>
    )
  }

  if (error) {
    return (
      <div className="bg-white rounded-2xl shadow-sm border border-gray-100 p-8 text-center">
        <p className="text-red-500 text-sm">{error}</p>
      </div>
    )
  }

  if (!signalsData || !blocksData) return null

  const { indicators, interpretation, trade_date } = signalsData
  const { industry_clusters } = blocksData || {}
  const lps_sectors = lpsData?.sectors || []
  const active_sectors = activeData?.sectors || []
  // backend 会带 cached=false 表示「该日没有快照」，与「当天 0 个板块达标」不同
  const lpsCached = lpsData ? lpsData.cached !== false : true
  const activeCached = activeData ? activeData.cached !== false : true

  const formatDate = (d) => {
    if (!d || d.length !== 8) return d
    return `${d.slice(0,4)}-${d.slice(4,6)}-${d.slice(6,8)}`
  }

  const getSignalColor = (signal) => {
    if (signal.includes('极强') || signal.includes('结构性')) return 'text-indigo-600 font-bold'
    if (signal.includes('最强')) return 'text-orange-500 font-bold'
    if (signal.includes('弱势') || signal.includes('偏离')) return 'text-green-600'
    return 'text-gray-600'
  }

  const getIndicatorBar = (value, max) => {
    if (!max) return null
    const pct = Math.min((value / max) * 100, 100)
    let color = 'bg-gray-300'
    if (pct > 70) color = 'bg-green-500'
    else if (pct > 50) color = 'bg-blue-500'
    else if (pct > 30) color = 'bg-amber-500'
    else color = 'bg-red-400'
    return (
      <div className="w-full bg-gray-100 rounded-full h-1.5 mt-1.5 overflow-hidden">
        <div className={`${color} h-full rounded-full transition-all`} style={{ width: `${pct}%` }} />
      </div>
    )
  }

  const getChgColor = (v) => {
    if (v > 0) return 'text-red-500'
    if (v < 0) return 'text-green-500'
    return 'text-gray-400'
  }

  const showStockModal = (title, stocks) => {
    setModalTitle(title)
    setModalData(stocks || [])
    setModalVisible(true)
  }

  // 卡片里「X%」到底是哪个占比 —— 三张卡片口径不同，必须各自说清
  const pctTip = (item, kind) => {
    if (kind === 'newHigh') {
      if (item.pct_basis === 'market_share') {
        return `占全市场近新高股比例 ${item.pct}%（这是旧快照口径，不是板块内占比；该板块内近新高 ${item.count} 只）`
      }
      return `板块内近新高股占比 ${item.count}/${item.component_count ?? '?'} = ${item.pct}%（分母是当日有行情的成分股，停牌/退市不计）`
    }
    if (kind === 'low') {
      return `板块内创 20 日新高股占比 ${item.count}/${item.component_count ?? '?'} = ${item.pct}%（分母是板块全部成分股）`
    }
    return `核心异动股占「符合基础条件」个股 ${item.count}/${item.total ?? '?'} = ${item.pct}%（基础条件：流通市值>200亿且涨幅>5%）`
  }

  // 弹窗标题带上分母，避免「只数」被误读成板块全部个股
  const modalTitleFor = (item, kind) => {
    // 旧快照没有 component_count / total，宁可只写只数，也不写「未知」占位
    const denom = (n, label) => (n ? ` / ${label} ${n} 只` : '')
    if (kind === 'newHigh') {
      return `${item.industry} · 近新高个股（${item.count} 只${denom(item.component_count, '成分股')}）`
    }
    if (kind === 'low') {
      return `${item.name} · 创 20 日新高（${item.count} 只${denom(item.component_count, '成分股')}）`
    }
    return `${item.name} · 核心异动股（RPS和>250 共 ${item.count} 只${denom(item.total, '符合基础条件')}）`
  }

  const stockColumns = [
    { title: '代码', dataIndex: 'code', key: 'code', width: 80, render: (v) => <span className="font-mono text-xs">{v}</span> },
    { title: '名称', dataIndex: 'name', key: 'name', width: 100 },
    { title: '涨跌幅', dataIndex: 'pct_chg', key: 'pct_chg', width: 80, render: (v) => <span className={`font-mono text-xs ${getChgColor(v)}`}>{v > 0 ? '+' : ''}{v}%</span> },
    { title: '收盘价', dataIndex: 'close', key: 'close', width: 80, render: (v) => <span className="font-mono text-xs">{v?.toFixed(2)}</span> },
  ]

  const renderHighlightedText = (text) => {
    if (!text) return null
    const parts = text.split(/(\d+%|消费电子|光伏|国防军工|锂电池|汽车电子|半导体|芯片|新能源|医疗|白酒|银行)/g)
    return parts.map((part, i) => {
      if (part.match(/\d+%/)) {
        return <span key={i} className="text-amber-700 font-bold">{part}</span>
      }
      if (part.match(/消费电子|光伏|国防军工|锂电池|汽车电子|半导体|芯片|新能源|医疗|白酒|银行/)) {
        return <span key={i} className="text-amber-700 font-bold">{part}</span>
      }
      return <span key={i}>{part}</span>
    })
  }

  // 使用后端生成的综合分析文案
  const combinedInterpretation = interpretation

  return (
    <div className="bg-white rounded-2xl shadow-sm border border-gray-100 overflow-hidden">
      {/* 标题栏 */}
      <div className="px-3 md:px-6 py-3 md:py-4 border-b border-gray-100 flex items-center justify-between">
        <div className="flex items-center space-x-2 md:space-x-3">
          <div className="w-1 h-4 md:h-5 bg-emerald-500 rounded-full"></div>
          <h2 className="text-xs md:text-base font-black text-gray-900 tracking-tight">A股运行状态与板块效应</h2>
        </div>
        <div className="flex items-center space-x-2 md:space-x-3">
          <span className="text-[10px] md:text-xs text-gray-400 font-mono">{formatDate(trade_date)}</span>
        </div>
      </div>

      {/* 第二部分：板块效应聚类 - 收起展开效果 */}
      {industry_clusters && industry_clusters.length > 0 && (
        <div className="p-3 md:p-6 border-b border-gray-100">
          <div className="flex items-center justify-between mb-2 md:mb-4">
            <div className="flex items-center space-x-1.5 md:space-x-2">
              <div className="w-1 h-3 md:h-4 bg-amber-500 rounded-full"></div>
              <h3 className="text-xs md:text-sm font-bold text-gray-700">新高强力板块</h3>
              <Tooltip title="筛选规则（宁缺毋滥，凑不满不补位）：① 近新高 = 个股收盘 ≥ 近 52 周最高收盘 × 0.9；② 近新高股 ≥ 1 只的板块才入列，优先取 RPS10=RPS20=RPS50=100 的板块，不足 5 个时从「RPS10+RPS20+RPS50 > 250 且板块收盘 ≥ 近 50 日最高收盘 × 0.85」的板块里按 RPS 和降序补；③ 卡片上的百分比 = 板块内近新高股占比（近新高只数 ÷ 当日有行情的成分股数），不是占全市场比例；④ 条目左上角三角角标（点赞图标）＝满分板块，判定： (RPS10>99 或 RPS20>99) 且 RPS50>99 且 (RPS120>99 或 RPS250>99)">
                <span className="text-[10px] md:text-xs text-gray-400 cursor-help">({industry_clusters.length}个)</span>
              </Tooltip>
            </div>
            {industry_clusters.length > 5 && (
              <Button
                type="text"
                size="small"
                onClick={() => setClustersExpanded(!clustersExpanded)}
                className="text-xs text-gray-500 hover:text-amber-600"
              >
                {clustersExpanded ? '收起' : '展开全部'}
                {clustersExpanded ? <UpOutlined className="ml-1" /> : <DownOutlined className="ml-1" />}
              </Button>
            )}
          </div>
          
          {/* 移动端：紧凑卡片列表 */}
          <div className="md:hidden space-y-3">
            {(clustersExpanded ? industry_clusters : industry_clusters.slice(0, 5)).map((item, idx) => {
              const originalIdx = clustersExpanded ? idx : idx
              return (
                <div
                  key={idx}
                  className={`relative overflow-hidden p-3 rounded-xl border ${
                    originalIdx === 0 ? 'bg-amber-50/50 border-amber-200' : 'bg-gray-50/50 border-gray-100'
                  }`}
                >
                  <FullScoreCorner item={item} />
                  <div className="flex items-center justify-between mb-2">
                    <div className="flex items-center space-x-1.5">
                      <span 
                        className={`text-sm font-bold cursor-pointer hover:underline ${originalIdx === 0 ? 'text-amber-700' : 'text-gray-900'}`}
                        onClick={() => navigate(`/search?keyword=${encodeURIComponent(item.industry)}`)}
                      >
                        {item.industry}
                      </span>
                    </div>
                    <div className="flex items-center space-x-2">
                      <Tooltip title={pctTip(item, 'newHigh')}>
                        <span 
                          className={`text-sm font-mono font-black cursor-pointer ${
                            originalIdx === 0 ? 'text-amber-600' : 'text-gray-900'
                          }`}
                          onClick={() => showStockModal(modalTitleFor(item, 'newHigh'), item.stocks)}
                        >
                          {item.count}只
                        </span>
                      </Tooltip>
                      <span className="text-[10px] text-gray-500 font-mono cursor-help underline decoration-dotted decoration-gray-300">
                        {item.pct}%
                      </span>
                      <span className={`text-xs font-mono font-bold ${
                        (item.chg_pct || item.chg || 0) > 0 ? 'text-red-500' : (item.chg_pct || item.chg || 0) < 0 ? 'text-green-500' : 'text-gray-500'
                      }`}>
                        {(item.chg_pct || item.chg || 0) > 0 ? '+' : ''}{(item.chg_pct || item.chg || 0)}%
                      </span>
                    </div>
                  </div>
                  <div style={{ lineHeight: '28px' }}>
                    {(item.pioneer || item.representative_stocks || item.representative || []).slice(0, 3).map((stock, si) => (
                      <StockTag key={si} stock={stock} />
                    ))}
                    {(item.main_force || item.core_stocks || item.core || []).slice(0, 2).map((stock, si) => (
                      <StockTag key={`core-${si}`} stock={stock} />
                    ))}
                  </div>
                </div>
              )
            })}
          </div>

          {/* 桌面端：完整表格 */}
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-gray-100">
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3">板块方向</th>
                  <th className="text-center text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3 w-24">新高个股</th>
                  <th className="text-center text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3 w-24">涨幅</th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="pioneer">先锋</RoleHeader></th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="mainForce">中军</RoleHeader></th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="followers">后排</RoleHeader></th>
                </tr>
              </thead>
              <tbody>
                {(clustersExpanded ? industry_clusters : industry_clusters.slice(0, 5)).map((item, idx) => {
                  const originalIdx = clustersExpanded ? idx : idx
                  return (
                    <tr
                      key={idx}
                      className={`border-b border-gray-50 last:border-0 hover:bg-gray-50/50 transition-colors ${
                        originalIdx === 0 ? 'bg-amber-50/30' : ''
                      }`}
                    >
                      <td className="py-3 relative">
                        <FullScoreCorner item={item} />
                        <div className="flex items-center space-x-2">
                              <span 
                            className={`text-sm font-bold cursor-pointer hover:underline ${originalIdx === 0 ? 'text-amber-700' : 'text-gray-900'}`}
                            onClick={() => navigate(`/search?keyword=${encodeURIComponent(item.industry)}`)}
                          >
                            {item.industry}
                          </span>
                        </div>
                      </td>
                      <td className="py-3 text-center">
                        <Tooltip title={pctTip(item, 'newHigh')}>
                          <span 
                            className={`text-base font-mono font-black cursor-pointer hover:text-indigo-600 transition-colors ${
                              originalIdx === 0 ? 'text-amber-600' : 'text-gray-900'
                            }`}
                            onClick={() => showStockModal(modalTitleFor(item, 'newHigh'), item.stocks)}
                          >
                            {item.count}
                          </span>
                        </Tooltip>
                        <span className="text-[10px] text-gray-400 ml-0.5">只</span>
                        <Tooltip title={pctTip(item, 'newHigh')}>
                          <div className="text-[10px] text-gray-500 mt-0.5 cursor-help underline decoration-dotted decoration-gray-300">{item.pct}%</div>
                        </Tooltip>
                      </td>
                      <td className="py-3 text-center">
                        <span className={`text-sm font-mono font-bold ${
                          (item.chg_pct || item.chg || 0) > 0 ? 'text-red-500' : (item.chg_pct || item.chg || 0) < 0 ? 'text-green-500' : 'text-gray-500'
                        }`}>
                          {(item.chg_pct || item.chg || 0) > 0 ? '+' : ''}{(item.chg_pct || item.chg || 0)}%
                        </span>
                      </td>
                       <td className="py-3">
                        <div style={{ lineHeight: '24px' }}>
                          {(item.pioneer || item.representative_stocks || item.representative || []).map((stock, si) => (
                            <StockTag key={si} stock={stock} />
                          ))}
                        </div>
                      </td>
                      <td className="py-3">
                        <div style={{ lineHeight: '24px' }}>
                          {(item.main_force || item.core_stocks || item.core || []).map((stock, si) => (
                            <StockTag key={si} stock={stock} />
                          ))}
                        </div>
                      </td>
                      <td className="py-3">
                        <div style={{ lineHeight: '24px' }}>
                          {(item.followers || []).map((stock, si) => (
                            <StockTag key={si} stock={stock} />
                          ))}
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* 新高强力板块：无信号时的诚实提示（宁缺毋滥，不用成分股占位） */}
      {(!industry_clusters || industry_clusters.length === 0) && (
        <div className="px-3 md:px-6 py-3 border-b border-gray-100 text-[11px] md:text-xs text-gray-400">
          新高强力板块：{blocksData?.source === 'computed'
            ? '今日没有板块同时满足「有近新高股 + 板块强度」，不补空位。'
            : '该日快照里没有新高强力板块。'}
        </div>
      )}

      {/* 低位潜力板块 */}
      {lps_sectors.length > 0 && (
        <div className="p-3 md:p-6 border-b border-gray-100">
          <div className="flex items-center space-x-1.5 md:space-x-2 mb-2 md:mb-4">
            <div className="w-1 h-3 md:h-4 bg-emerald-500 rounded-full"></div>
            <h3 className="text-xs md:text-sm font-bold text-gray-700">低位潜力板块</h3>
            <Tooltip title="筛选规则：板块涨幅>2% + MA10>MA20 + RPS10>85(短线爆发力) + RPS50<70(长线低位) + 近3天有1天以上≥15%个股创20日新高 + 近5天有4天净新高>-10。卡片上的百分比 = 板块内创 20 日新高股占比（只数 ÷ 板块全部成分股），只数是真实计数；条目左上角三角角标（点赞图标）＝满分板块，判定： (RPS10>99 或 RPS20>99) 且 RPS50>99 且 (RPS120>99 或 RPS250>99)">
              <span className="text-[10px] md:text-xs text-gray-400 cursor-help">({lps_sectors.length}个)</span>
            </Tooltip>
          </div>

          {/* 桌面端表格 */}
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-gray-100">
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3">板块方向</th>
                  <th className="text-center text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3 w-24">新高个股</th>
                  <th className="text-center text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3 w-24">涨幅</th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="pioneer">先锋</RoleHeader></th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="mainForce">中军</RoleHeader></th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="followers">后排</RoleHeader></th>
                </tr>
              </thead>
              <tbody>
                {lps_sectors.map((item, idx) => (
                  <tr key={idx} className="border-b border-gray-50 last:border-0 hover:bg-gray-50/50 transition-colors">
                    <td className="py-3 relative">
                      <FullScoreCorner item={item} />
                      <div className="flex items-center space-x-2">
                        <span 
                          className="text-sm font-bold text-gray-900 cursor-pointer hover:underline"
                          onClick={() => navigate(`/search?keyword=${encodeURIComponent(item.name)}`)}
                        >
                          {item.name}
                        </span>
                      </div>
                    </td>
                    <td className="py-3 text-center">
                      <Tooltip title={pctTip(item, 'low')}>
                        <span
                          className="text-base font-mono font-black text-gray-900 cursor-pointer hover:text-indigo-600 transition-colors"
                          onClick={() => showStockModal(modalTitleFor(item, 'low'), item.stocks)}
                        >
                          {item.count}
                        </span>
                      </Tooltip>
                      <span className="text-[10px] text-gray-400 ml-0.5">只</span>
                      <Tooltip title={pctTip(item, 'low')}>
                        <div className="text-[10px] text-gray-500 mt-0.5 cursor-help underline decoration-dotted decoration-gray-300">{item.pct}%</div>
                      </Tooltip>
                    </td>
                    <td className="py-3 text-center">
                      <span className={`text-sm font-mono font-bold ${item.chg_pct > 0 ? 'text-red-500' : item.chg_pct < 0 ? 'text-green-500' : 'text-gray-500'}`}>
                        {item.chg_pct > 0 ? '+' : ''}{item.chg_pct}%
                      </span>
                    </td>
                    <td className="py-3">
                      <div style={{ lineHeight: '24px' }}>
                                                  {(item.pioneer || []).map((stock, si) => (
                          <StockTag key={si} stock={stock} />
                        ))}
                      </div>
                    </td>
                    <td className="py-3">
                      <div style={{ lineHeight: '24px' }}>
                        {(item.main_force || []).map((stock, si) => (
                          <StockTag key={si} stock={stock} />
                        ))}
                      </div>
                    </td>
                    <td className="py-3">
                      <div style={{ lineHeight: '24px' }}>
                        {(item.followers || []).map((stock, si) => (
                          <StockTag key={si} stock={stock} />
                        ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* 移动端卡片 */}
          <div className="md:hidden space-y-3">
            {lps_sectors.map((item, idx) => (
              <div key={idx} className="relative overflow-hidden p-3 rounded-xl border bg-emerald-50/50 border-emerald-100">
                <FullScoreCorner item={item} />
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center space-x-1.5 min-w-0">
                    <span 
                      className="text-sm font-bold text-gray-900 cursor-pointer hover:underline"
                      onClick={() => navigate(`/search?keyword=${encodeURIComponent(item.name)}`)}
                    >
                      {item.name}
                    </span>
                  </div>
                  <div className="flex items-center space-x-2">
                    <Tooltip title={pctTip(item, 'low')}>
                      <span
                        className="text-sm font-mono font-black text-gray-900 cursor-pointer hover:text-indigo-600 transition-colors"
                        onClick={() => showStockModal(modalTitleFor(item, 'low'), item.stocks)}
                      >
                        {item.count}只
                      </span>
                    </Tooltip>
                    <span className={`text-sm font-mono font-bold ${item.chg_pct > 0 ? 'text-red-500' : item.chg_pct < 0 ? 'text-green-500' : 'text-gray-500'}`}>
                      {item.chg_pct > 0 ? '+' : ''}{item.chg_pct}%
                    </span>
                  </div>
                </div>
                <div style={{ lineHeight: '28px' }}>
                  {(item.pioneer || []).slice(0, 3).map((stock, si) => (
                    <StockTag key={si} stock={stock} />
                  ))}
                  {(item.main_force || []).slice(0, 2).map((stock, si) => (
                    <StockTag key={`core-${si}`} stock={stock} />
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 低位潜力板块：区分「无快照」与「当日 0 个达标」 */}
      {lps_sectors.length === 0 && (
        <div className="px-3 md:px-6 py-3 border-b border-gray-100 text-[11px] md:text-xs text-gray-400">
          低位潜力板块：{lpsCached
            ? '当日没有板块满足筛选条件（宁缺毋滥，不补位）。'
            : '该日无快照 —— 这几张卡片只读预计算时落库的结果，历史日期不回溯计算。'}
        </div>
      )}

      {/* 异动活跃板块 */}
      {active_sectors.length > 0 && (
        <div className="p-3 md:p-6 border-b border-gray-100">
          <div className="flex items-center space-x-1.5 md:space-x-2 mb-2 md:mb-4">
            <div className="w-1 h-3 md:h-4 bg-orange-500 rounded-full"></div>
            <h3 className="text-xs md:text-sm font-bold text-gray-700">异动活跃板块</h3>
            <Tooltip title="筛选规则：板块内流通市值>200亿且涨幅>5%的个股≥10只（记为 total）+ 其中 RPS10+RPS20+RPS50>250 的占比>30%（记为 count/pct）+ 板块自身 RPS10+RPS20+RPS50≤250 + 板块当日涨幅>2%。弹窗里只列「核心异动股」（RPS 和>250 的那部分），不是全部达标个股；条目左上角三角角标（点赞图标）＝满分板块，判定： (RPS10>99 或 RPS20>99) 且 RPS50>99 且 (RPS120>99 或 RPS250>99)">
              <span className="text-[10px] md:text-xs text-gray-400 cursor-help">({active_sectors.length}个)</span>
            </Tooltip>
          </div>

          {/* 桌面端表格 */}
          <div className="hidden md:block overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-gray-100">
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3">板块方向</th>
                  <th className="text-center text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3 w-24">
                    <Tooltip title="核心异动股 / 符合基础条件（流通市值>200亿且当日涨幅>5%）的个股数">
                      <span className="cursor-help border-b border-dotted border-gray-300">核心/达标</span>
                    </Tooltip>
                  </th>
                  <th className="text-center text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3 w-24">涨幅</th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="pioneer">先锋</RoleHeader></th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="mainForce">中军</RoleHeader></th>
                  <th className="text-left text-[10px] font-bold text-gray-400 uppercase tracking-wider pb-3"><RoleHeader role="followers">后排</RoleHeader></th>
                </tr>
              </thead>
              <tbody>
                {active_sectors.map((item, idx) => (
                  <tr key={idx} className="border-b border-gray-50 last:border-0 hover:bg-gray-50/50 transition-colors">
                    <td className="py-3 relative">
                      <FullScoreCorner item={item} />
                      <div className="flex items-center space-x-2">
                        <span
                          className="text-sm font-bold text-gray-900 cursor-pointer hover:underline"
                          onClick={() => navigate(`/search?keyword=${encodeURIComponent(item.name)}`)}
                        >
                          {item.name}
                        </span>
                      </div>
                    </td>
                    <td className="py-3 text-center">
                      <Tooltip title={pctTip(item, 'active')}>
                        <span
                          className="text-base font-mono font-black text-gray-900 cursor-pointer hover:text-indigo-600 transition-colors"
                          onClick={() => showStockModal(modalTitleFor(item, 'active'), item.stocks)}
                        >
                          {item.count}
                        </span>
                      </Tooltip>
                      <span className="text-[10px] text-gray-400 ml-0.5">/{item.total ?? '?'}只</span>
                      <Tooltip title={pctTip(item, 'active')}>
                        <div className="text-[10px] text-gray-500 mt-0.5 cursor-help underline decoration-dotted decoration-gray-300">{item.pct}%</div>
                      </Tooltip>
                    </td>
                    <td className="py-3 text-center">
                      <span className={`text-sm font-mono font-bold ${item.chg_pct > 0 ? 'text-red-500' : item.chg_pct < 0 ? 'text-green-500' : 'text-gray-500'}`}>
                        {item.chg_pct > 0 ? '+' : ''}{item.chg_pct}%
                      </span>
                    </td>
                    <td className="py-3">
                      <div style={{ lineHeight: '24px' }}>
                        {(item.pioneer || []).map((stock, si) => (
                          <StockTag key={si} stock={stock} />
                        ))}
                      </div>
                    </td>
                    <td className="py-3">
                      <div style={{ lineHeight: '24px' }}>
                        {(item.main_force || []).map((stock, si) => (
                          <StockTag key={si} stock={stock} />
                        ))}
                      </div>
                    </td>
                    <td className="py-3">
                      <div style={{ lineHeight: '24px' }}>
                        {(item.followers || []).map((stock, si) => (
                          <StockTag key={si} stock={stock} />
                        ))}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          {/* 移动端卡片 */}
          <div className="md:hidden space-y-3">
            {active_sectors.map((item, idx) => (
              <div key={idx} className="relative overflow-hidden p-3 rounded-xl border bg-orange-50/50 border-orange-100">
                <FullScoreCorner item={item} />
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center space-x-1.5 min-w-0">
                    <span
                      className="text-sm font-bold text-gray-900 cursor-pointer hover:underline"
                      onClick={() => navigate(`/search?keyword=${encodeURIComponent(item.name)}`)}
                    >
                      {item.name}
                    </span>
                  </div>
                  <div className="flex items-center space-x-2">
                    <Tooltip title={pctTip(item, 'active')}>
                      <span
                        className="text-sm font-mono font-black text-gray-900 cursor-pointer hover:text-indigo-600 transition-colors"
                        onClick={() => showStockModal(modalTitleFor(item, 'active'), item.stocks)}
                      >
                        {item.count}/{item.total ?? '?'}只
                      </span>
                    </Tooltip>
                    <span className={`text-sm font-mono font-bold ${item.chg_pct > 0 ? 'text-red-500' : item.chg_pct < 0 ? 'text-green-500' : 'text-gray-500'}`}>
                      {item.chg_pct > 0 ? '+' : ''}{item.chg_pct}%
                    </span>
                  </div>
                </div>
                <div style={{ lineHeight: '28px' }}>
                  {(item.pioneer || []).slice(0, 3).map((stock, si) => (
                    <StockTag key={`pioneer-${si}`} stock={stock} />
                  ))}
                </div>
                <div className="mt-1.5">
                  <div className="text-[10px] text-gray-400 mb-1">中军</div>
                  <div style={{ lineHeight: '28px' }}>
                    {(item.main_force || []).slice(0, 2).map((stock, si) => (
                      <StockTag key={`core-${si}`} stock={stock} />
                    ))}
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 异动活跃板块：区分「无快照」与「当日 0 个达标」 */}
      {active_sectors.length === 0 && (
        <div className="px-3 md:px-6 py-3 border-b border-gray-100 text-[11px] md:text-xs text-gray-400">
          异动活跃板块：{activeCached
            ? '当日没有板块满足筛选条件（门槛未降，宁缺毋滥）。'
            : '该日无快照 —— 只读预计算时落库的结果，历史日期不回溯计算。'}
        </div>
      )}

      {/* Modal */}
      <Modal
        title={modalTitle}
        open={modalVisible}
        onCancel={() => setModalVisible(false)}
        footer={null}
        width={600}
        className="max-w-[90vw]"
      >
        <Table
          dataSource={modalData}
          columns={stockColumns}
          rowKey="code"
          size="small"
          // 弹窗标题已经写明「共 N 只」，表格若只显示前 10 行会自相矛盾
          pagination={modalData.length > 20
            ? { pageSize: 20, size: 'small', showSizeChanger: false, showTotal: (t) => `共 ${t} 只` }
            : false}
          bordered
          scroll={{ x: 400, y: modalData.length > 10 ? 420 : undefined }}
        />
      </Modal>
    </div>
  )
}

export default MarketSignals
