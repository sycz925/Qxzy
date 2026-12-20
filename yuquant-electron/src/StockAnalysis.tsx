/**
 * StockAnalysis —— 1:1 移植上游 app/client/src/pages/StockAnalysis.jsx（tag 1.0.0 @ 4625565）
 *
 * 进程适配差异（仅 API 层，业务逻辑/指标口径完全照上游）：
 *   stockApi.getDailyData / getStockRPS / searchStocks  → marketApi.stockDaily / stockRps / searchStocks
 *   factorApi.getSectors / getSectorDaily / getIndices / getIndexDaily / getQuoteSnapshot
 *                                                      → marketApi.sectors / sectorDaily / indices / indexDaily / quoteSnapshot
 *   etfApi.getDailyData                                → marketApi.stockDaily({ type:'etf', ... })
 *   TradingViewChart + chart/snapshot 组件 1:1 复用（见 src/components/）。
 *
 * 周/月线由后端按日线聚合，复权口径一致；ETF 日线取 etf_daily，个股取 stock_daily。
 */
import { useState, useEffect, useMemo, useCallback, useRef } from 'react'
import { Select, Card, Typography, Spin, Button, Space, Segmented } from 'antd'
import {
  SearchOutlined,
  BarChartOutlined,
  CloseCircleOutlined,
  LeftOutlined,
  RightOutlined
} from '@ant-design/icons'
import marketApi from './api/marketApi'
import TradingViewChart from './components/TradingViewChart'
import { buildSnapshotItems, buildSnapshotPrimary } from './components/chart/snapshot'

const { Title, Text } = Typography

/** 快照数值配色：比昨收高红、低绿、相等黑 */
const SNAPSHOT_TONE: Record<string, string> = {
  up: 'text-red-500',
  down: 'text-green-600',
  flat: 'text-gray-800',
}

// 防抖函数
const debounce = (fn: (...args: any[]) => void, delay: number) => {
  let timer: any = null
  return (...args: any[]) => {
    if (timer) clearTimeout(timer)
    timer = setTimeout(() => fn(...args), delay)
  }
}

type MarketType = 'stock' | 'sector' | 'etf' | 'index'

interface Props {
  initialCode?: string
  initialType?: MarketType
}

function StockAnalysis({ initialCode, initialType }: Props) {
  const [marketType, setMarketType] = useState<MarketType>(
    initialType === 'sector' ? 'sector'
      : initialType === 'etf' ? 'etf'
        : initialType === 'index' ? 'index'
          : 'stock'
  )
  const [selectedCode, setSelectedCode] = useState(initialCode || '688279')
  const [allData, setAllData] = useState<any[]>([]) // 全部数据
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [currentIndex, setCurrentIndex] = useState(0)
  const [loadingMore, setLoadingMore] = useState(false)
  const [noMoreData, setNoMoreData] = useState(false) // 已经加载到最早一根
  const [period, setPeriod] = useState('day')
  // 最新交易日的行情快照（高/开/低/均/换/量/额/市值）
  const [snapshot, setSnapshot] = useState<any>(null)
  const snapshotItems = useMemo(() => buildSnapshotItems(snapshot, marketType), [snapshot, marketType])
  const snapshotPrimary = useMemo(() => buildSnapshotPrimary(snapshot, marketType), [snapshot, marketType])

  /* 叠加大盘指数：默认平均股价 880003，线画在主图下方 1/3 的独立轴上 */
  const [overlayOn, setOverlayOn] = useState(true)
  const [overlayCode, setOverlayCode] = useState('880003')
  const [overlayList, setOverlayList] = useState<any[]>([])
  const [overlayPoints, setOverlayPoints] = useState<any[]>([])
  const overlayName = useMemo(
    () => overlayList.find((i: any) => i.code === overlayCode)?.name || '平均股价',
    [overlayList, overlayCode],
  )

  // 搜索相关
  const [searchOptions, setSearchOptions] = useState<any[]>([])
  const [searching, setSearching] = useState(false)
  const [, setSearchValue] = useState('')

  // 搜索
  const searchItems = useCallback(async (keyword: string) => {
    if (!keyword || keyword.length < 1) {
      setSearchOptions([])
      return
    }
    setSearching(true)
    try {
      if (marketType === 'stock') {
        const res = await marketApi.searchStocks({ keyword })
        setSearchOptions(res.data || [])
      } else {
        const res = await marketApi.sectors({ keyword, limit: 20 })
        setSearchOptions(res.items || [])
      }
    } catch (e) {
      console.error('搜索失败:', e)
      setSearchOptions([])
    } finally {
      setSearching(false)
    }
  }, [marketType])

  const debouncedSearch = useMemo(() => debounce(searchItems, 300), [searchItems])

  const handleSearch = (value: string) => {
    setSearchValue(value)
    debouncedSearch(value)
  }

  const handleSelect = (value: string) => {
    setSelectedCode(value)
    setSearchValue('')
    setCurrentIndex(0) // 重置索引
  }

  // 切换市场类型时清空搜索和选中
  useEffect(() => {
    setSearchOptions([])
    setSearchValue('')
  }, [marketType])

  // 当选中股票或K线周期改变时加载数据
  useEffect(() => {
    if (selectedCode) {
      loadInitialData()
    }
  }, [selectedCode, period])

  // 最新交易日行情快照
  useEffect(() => {
    if (!selectedCode) {
      setSnapshot(null)
      return
    }
    let alive = true
    marketApi
      // 单标的形态：返回扁平 {trade_date, close, prev_close, change_pct, high, open, low, avg, turnover, volume, amount, market_cap}
      .quoteSnapshot({ code: selectedCode, kind: marketType } as any)
      .then((res: any) => {
        if (alive) setSnapshot(res && res.success !== false ? res : null)
      })
      .catch(() => {
        if (alive) setSnapshot(null)
      })
    return () => {
      alive = false
    }
  }, [selectedCode, marketType])

  /* 叠加大盘指数：指数列表只拉一次 */
  useEffect(() => {
    if (overlayList.length) return
    let alive = true
    marketApi
      .indices({ filter_mode: 'enabled' })
      .then((res: any) => {
        if (!alive) return
        const items = res.items || res.indices || res.data || []
        if (items.length) setOverlayList(items)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [overlayList.length])

  useEffect(() => {
    if (!overlayOn || !overlayCode) {
      setOverlayPoints([])
      return
    }
    let alive = true
    // 多取一些：板块翻页加载更早数据时叠加线也要跟得上
    marketApi
      .indexDaily({ code: overlayCode, limit: 2000, period: period as any })
      .then((res: any) => {
        if (!alive) return
        const pts = (res.data || []).map((d: any) => ({ date: d.trade_date, close: d.close }))
        setOverlayPoints(pts)
      })
      .catch(() => {
        if (alive) setOverlayPoints([])
      })
    return () => {
      alive = false
    }
  }, [overlayOn, overlayCode, period])

  const calculateEMA = (data: any[], p: number, field = 'close') => {
    const result: Array<number | null> = []
    const k = 2 / (p + 1)
    let ema: number | null = null
    data.forEach((d, i) => {
      if (i < p - 1) {
        result.push(null)
      } else {
        ema = ema === null ? d[field] : (d[field] - ema) * k + ema
        result.push(ema)
      }
    })
    return result
  }

  const calculateMACD = (data: any[]) => {
    const ema12 = calculateEMA(data, 12)
    const ema26 = calculateEMA(data, 26)
    const dif = data.map((_, i) => (ema12[i] !== null && ema26[i] !== null) ? (ema12[i]! - ema26[i]!) : null)

    const dea: Array<number | null> = []
    let ema9: number | null = null
    const k = 2 / (9 + 1)
    dif.forEach((d) => {
      if (d === null) {
        dea.push(null)
      } else {
        ema9 = ema9 === null ? d : (d - ema9) * k + ema9
        dea.push(ema9)
      }
    })

    const macd = data.map((_, i) => (dif[i] !== null && dea[i] !== null) ? (dif[i]! - dea[i]!) * 2 : null)

    return { dif, dea, macd }
  }
  void calculateMACD // 上游同样定义了该函数但未调用（图表内部自算指标）；保留定义满足 1:1

  // 统一日线请求（仅 API 适配，口径与上游一致）
  const fetchDaily = useCallback(async (
    type: MarketType, code: string, start: string | undefined, end: string | undefined, limit: number, p: string
  ): Promise<any> => {
    if (type === 'stock') {
      return marketApi.stockDaily({ code, start_date: start, end_date: end, limit, period: p as any })
    } else if (type === 'etf') {
      // ETF 日线取 etf_daily：与个股共用 stockDaily RPC，用 type 区分 vol_scale 与 rps 口径
      return marketApi.stockDaily({ code, start_date: start, end_date: end, limit, period: p as any, type: 'etf' } as any)
    } else if (type === 'index') {
      return marketApi.indexDaily({ code, start_date: start, end_date: end, limit, period: p as any })
    } else {
      return marketApi.sectorDaily({ code, start_date: start, end_date: end, limit })
    }
  }, [])

  // 把后端日线映射成图表数据（与上游逐字段一致）
  const mapRow = useCallback((item: any, type: MarketType, rps: any = {}) => {
    if (type === 'stock') {
      return {
        date: item.trade_date,
        open: item.open, high: item.high, low: item.low, close: item.close, volume: item.volume,
        ma10: item.ma10, ma20: item.ma20, ma50: item.ma50, ma120: item.ma120,
        vol_ma5: item.vol_ma5, vol_ma10: item.vol_ma10, vol_ma20: item.vol_ma20, vol_ma50: item.vol_ma50,
        rps_10: rps.rps_10, rps_20: rps.rps_20, rps_50: rps.rps_50, rps_120: rps.rps_120, rps_250: rps.rps_250,
      }
    } else if (type === 'etf') {
      return {
        date: item.trade_date,
        open: item.open, high: item.high, low: item.low, close: item.close, volume: item.volume,
        ma10: item.ma10, ma20: item.ma20, ma50: item.ma50, ma120: item.ma120,
        vol_ma5: item.vol_ma5, vol_ma10: item.vol_ma10, vol_ma20: item.vol_ma20, vol_ma50: item.vol_ma50,
        rps_10: item.rps_10, rps_20: item.rps_20, rps_50: item.rps_50, rps_120: item.rps_120, rps_250: item.rps_250,
      }
    } else if (type === 'sector') {
      return {
        date: item.trade_date,
        open: item.open, high: item.high, low: item.low, close: item.close, volume: item.volume,
        vol_ma5: item.vol_ma5, vol_ma10: item.vol_ma10, vol_ma20: item.vol_ma20, vol_ma50: item.vol_ma50,
        rps_10: item.rps_10, rps_20: item.rps_20, rps_50: item.rps_50, rps_120: item.rps_120, rps_250: item.rps_250,
      }
    } else {
      // 大盘指数：没有 RPS，均线只有 ma20/ma50
      return {
        date: item.trade_date,
        open: item.open, high: item.high, low: item.low, close: item.close, volume: item.volume,
        amount: item.amount, ma20: item.ma20, ma50: item.ma50,
        vol_ma5: item.vol_ma5, vol_ma50: item.vol_ma50,
      }
    }
  }, [])

  const loadRpsMap = useCallback(async (code: string): Promise<Record<string, any>> => {
    const rpsMap: Record<string, any> = {}
    try {
      const rpsRes: any = await marketApi.stockRps({ code, period: 'day' })
      if (rpsRes && rpsRes.data) {
        rpsRes.data.forEach((item: any) => {
          rpsMap[item.date || item.trade_date] = {
            rps_10: item.rps_10, rps_20: item.rps_20, rps_50: item.rps_50,
            rps_120: item.rps_120, rps_250: item.rps_250,
          }
        })
      }
    } catch (e) { /* 上游 .catch(() => ({data:[]})) */ }
    return rpsMap
  }, [])

  // 初始加载（最近200条）
  const loadingRef = useRef(false)
  const moreLoadingRef = useRef(false)
  const loadInitialData = async () => {
    if (loadingRef.current) return // 防止重复调用
    loadingRef.current = true
    setLoading(true)
    setError('')
    setCurrentIndex(0)
    setNoMoreData(false)
    // 首屏多取一些，缩放/平移才有余地（日线 500 根≈2 年）
    const initialLimit = period === 'day' ? 500 : 200
    try {
      let dailyRes: any
      let rpsMap: Record<string, any> = {}
      if (marketType === 'stock') {
        const [stockDaily, rps] = await Promise.all([
          fetchDaily(marketType, selectedCode, undefined, undefined, initialLimit, period),
          loadRpsMap(selectedCode),
        ])
        dailyRes = stockDaily
        rpsMap = rps
      } else {
        dailyRes = await fetchDaily(marketType, selectedCode, undefined, undefined, initialLimit, period)
      }
      const data = (dailyRes.data || []).map((item: any) => mapRow(item, marketType, rpsMap[item.trade_date] || {}))
      setAllData(data)
    } catch (e: any) {
      console.error('加载日线数据失败:', e)
      setError(e?.response?.data?.detail || e?.message || '加载数据失败，请先同步数据')
      setAllData([])
    } finally {
      setLoading(false)
      loadingRef.current = false
    }
  }

  // 加载更多历史数据（左移时调用）
  const loadMoreData = async () => {
    if (moreLoadingRef.current || loadingMore || allData.length === 0) return
    moreLoadingRef.current = true
    setLoadingMore(true)
    try {
      const earliestDate = allData[0]?.date
      if (!earliestDate) return
      // 计算更早的开始日期（一次尽量多拉一些，少来回请求）
      const lookbackYears = period === 'day' ? 3 : period === 'week' ? 6 : 15
      const fetchLimit = period === 'day' ? 500 : 200
      const year = parseInt(earliestDate.slice(0, 4)) - lookbackYears
      const startDate = `${year}${earliestDate.slice(4)}`

      let dailyRes: any
      let rpsMap: Record<string, any> = {}
      if (marketType === 'stock') {
        const [stockDaily, rps] = await Promise.all([
          fetchDaily(marketType, selectedCode, startDate, earliestDate, fetchLimit, period),
          loadRpsMap(selectedCode),
        ])
        dailyRes = stockDaily
        rpsMap = rps
      } else {
        dailyRes = await fetchDaily(marketType, selectedCode, startDate, earliestDate, fetchLimit, period)
      }
      const newData = (dailyRes.data || []).map((item: any) => mapRow(item, marketType, rpsMap[item.trade_date] || {}))

      // 过滤掉已有的数据
      const existingDates = new Set(allData.map((d) => d.date))
      const uniqueNewData = newData.filter((d: any) => !existingDates.has(d.date))

      if (uniqueNewData.length > 0) {
        // 合并数据（新数据在前）；currentIndex 是「距末端的偏移」，头部追加不影响它
        setAllData([...uniqueNewData, ...allData])
      } else {
        setNoMoreData(true) // 已经到最早一根，别再请求
      }
    } catch (e) {
      console.error('加载更多数据失败:', e)
    } finally {
      moreLoadingRef.current = false
      setLoadingMore(false)
    }
  }

  // 左移（显示更早的数据）
  const handleMoveLeft = useCallback(() => {
    const displayCount = 120
    const maxIndex = allData.length - displayCount
    if (currentIndex + 20 >= maxIndex - 50) {
      loadMoreData()
    }
    setCurrentIndex(prev => Math.min(prev + 20, maxIndex))
  }, [allData.length, currentIndex])

  // 右移（显示更新的数据）
  const handleMoveRight = useCallback(() => {
    setCurrentIndex(prev => Math.max(prev - 20, 0))
  }, [])

  return (
    <div className="space-y-3 md:space-y-4">
      {/* 顶部标题和股票选择 - 仅在非搜索页面调用时显示 */}
      {!initialCode && (
        <Card className="rounded-2xl shadow-sm border-gray-100">
          <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-3">
            <div className="flex items-center space-x-3">
              <div className="p-2 md:p-3 bg-gradient-to-br from-blue-500 to-purple-600 rounded-xl md:rounded-2xl text-white">
                <BarChartOutlined style={{ fontSize: '18px' }} className="md:!text-2xl" />
              </div>
              <div>
                <Title level={5} style={{ margin: 0 }} className="!text-sm md:!text-lg">行情分析</Title>
                <Text type="secondary" className="text-[10px] md:text-xs">
                  {selectedCode || (marketType === 'stock' ? '选择股票开始分析' : '选择板块开始分析')}
                </Text>
              </div>
            </div>

            <div className="flex flex-col md:flex-row md:items-center gap-2 md:space-x-4">
              <Segmented
                options={[
                  { label: '个股', value: 'stock' },
                  { label: '板块', value: 'sector' }
                ]}
                value={marketType}
                onChange={(v) => {
                  setMarketType(v as MarketType)
                  // 板块没有周线/月线接口，切到板块时强制回到日线
                  if (v === 'sector') setPeriod('day')
                }}
                size="small"
              />
              <Select
                showSearch
                placeholder={marketType === 'stock' ? '输入代码/名称搜索' : '输入板块名称搜索'}
                className="w-full md:w-64"
                value={selectedCode}
                onChange={handleSelect}
                onSearch={handleSearch}
                filterOption={false}
                loading={searching}
                notFoundContent={searching ? <Spin size="small" /> : <Text type="secondary">输入关键词搜索</Text>}
                suffixIcon={<SearchOutlined />}
                allowClear
                size="small"
              >
                {searchOptions.map(s => (
                  <Select.Option key={s.code} value={s.code}>
                    <div className="flex items-center justify-between">
                      <span className="font-mono text-xs">{s.code}</span>
                      <span className="text-gray-500 ml-2 text-xs">{s.name}</span>
                    </div>
                  </Select.Option>
                ))}
              </Select>

              <Space size="small">
                <Button icon={<LeftOutlined />} onClick={handleMoveLeft} loading={loadingMore} size="small" />
                <Button icon={<RightOutlined />} onClick={handleMoveRight} disabled={currentIndex <= 0} size="small" />
              </Space>
            </div>
          </div>
        </Card>
      )}

      {/* 图表区域 */}
      <Card className="rounded-2xl shadow-sm border-gray-100 p-0 overflow-hidden">
        {/* 最新交易日行情快照：最新价+涨跌幅大字 + 高/开/低/均/换/量/额/市值 */}
        {snapshotPrimary && (
          <div
            className="flex flex-wrap items-baseline gap-x-5 gap-y-1 px-3 md:px-4 py-2 border-b border-gray-100"
            title={`最新交易日 ${snapshot.trade_date}｜均 = 成交额 ÷ 成交量；换 = 成交量 ÷ 流通股本；市值 = 收盘价 × 总股本；高/开/低/均的颜色 = 与昨收 ${snapshot.prev_close ?? '-'} 比较`}
          >
            <span className="flex items-baseline gap-2 mr-1">
              <span className={`font-mono font-bold text-xl md:text-2xl leading-none ${SNAPSHOT_TONE[snapshotPrimary.close.tone]}`}>
                {snapshotPrimary.close.text}
              </span>
              <span className={`font-mono font-semibold text-sm md:text-base leading-none ${SNAPSHOT_TONE[snapshotPrimary.change.tone]}`}>
                {snapshotPrimary.change.text}
              </span>
            </span>
            {snapshotItems.map((item: any) => (
              <span key={item.key} className="whitespace-nowrap text-[11px] md:text-xs">
                <span className="text-gray-400 mr-1">{item.label}</span>
                <span className={`font-mono font-semibold ${SNAPSHOT_TONE[item.tone] || 'text-gray-800'}`}>
                  {item.text}
                </span>
              </span>
            ))}
          </div>
        )}
        {marketType !== 'sector' && (
          <div className="flex items-center justify-between px-3 md:px-4 py-2 border-b border-gray-100">
            <Segmented
              size="small"
              value={period}
              onChange={(v) => setPeriod(v as string)}
              options={[
                { label: '日线', value: 'day' },
                { label: '周线', value: 'week' },
                { label: '月线', value: 'month' },
              ]}
            />
            <Text type="secondary" className="text-[10px] md:text-xs">周线/月线由日线聚合，复权口径一致</Text>
          </div>
        )}
        {loading ? (
          <div className="flex justify-center items-center h-64 md:h-96">
            <Spin size="large" tip="加载数据中..." />
          </div>
        ) : error ? (
          <div className="flex flex-col justify-center items-center h-64 md:h-96">
            <CloseCircleOutlined className="text-red-500 text-3xl md:text-4xl mb-3 md:mb-4" />
            <Text type="danger" className="text-sm md:text-lg">{error}</Text>
            <Button type="primary" onClick={loadInitialData} className="mt-3 md:mt-4" size="small">重新加载</Button>
          </div>
        ) : allData.length === 0 ? (
          <div className="flex flex-col justify-center items-center h-64 md:h-96">
            <BarChartOutlined className="text-gray-300 text-4xl md:text-5xl mb-3 md:mb-4" />
            <Text type="secondary" className="text-sm md:text-lg">暂无数据</Text>
            <Text type="secondary" className="text-[10px] md:text-sm">请先在数据管理页面同步该股票的数据</Text>
          </div>
        ) : (
          <TradingViewChart
            data={allData}
            height={window.innerWidth < 768 ? 500 : 800}
            stockCode={selectedCode}
            marketType={marketType}
            period={period}
            viewEnd={currentIndex}
            viewBars={period === 'day' ? 200 : 150}
            onRequestMore={loadMoreData}
            canLoadMore={!noMoreData}
            loadingMore={loadingMore}
            showRps={marketType !== 'index'}
            indexOverlay={
              overlayOn && overlayPoints.length
                ? { code: overlayCode, name: overlayName, points: overlayPoints }
                : null
            }
            indexOverlayOptions={overlayList}
            indexOverlayCode={overlayCode}
            onIndexOverlayCodeChange={(code: string) => {
              setOverlayCode(code)
              if (!overlayOn) setOverlayOn(true) // 直接选指数即视为要叠加
            }}
            onIndexOverlayToggle={() => setOverlayOn((v) => !v)}
          />
        )}
      </Card>
    </div>
  )
}

export default StockAnalysis
