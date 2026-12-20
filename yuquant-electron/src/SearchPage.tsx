/**
 * SearchPage —— 1:1 移植上游 app/client/src/pages/SearchPage.jsx（tag 1.0.0 @ 4625565）
 *
 * 进程适配差异（仅 API 层）：
 *   searchApi.search(kw)                    → marketApi.search({ keyword })
 *   factorApi.getStage2Status(code,type)    → marketApi.stage2Status({ code, type })
 * 路由/交互/Stage2Cell/StockAnalysis 与上游一致。点击搜索结果 → /search?{type}={code}&name=。
 */
import { useState, useEffect, useRef } from 'react'
import { Input, Spin, Empty } from 'antd'
import { SearchOutlined, AppstoreOutlined } from '@ant-design/icons'
import { useNavigate, useSearchParams } from 'react-router-dom'
import marketApi from './api/marketApi'
import StockAnalysis from './StockAnalysis'
import BackButton from './components/BackButton'
import Stage2Cell from './Stage2Cell'

function SearchPage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const [keyword, setKeyword] = useState('')
  const [searching, setSearching] = useState(false)
  const [results, setResults] = useState<any>({ stocks: [], sectors: [], etfs: [], indices: [] })
  const [selectedItem, setSelectedItem] = useState<any>(null)
  const [stage2, setStage2] = useState<any>(null)
  const inputRef = useRef<any>(null)

  // 从URL参数恢复状态
  useEffect(() => {
    const code = searchParams.get('code')
    const sector = searchParams.get('sector')
    const etf = searchParams.get('etf')
    const index = searchParams.get('index')
    const name = searchParams.get('name')
    const keywordParam = searchParams.get('keyword')
    if (code) {
      setSelectedItem({ type: 'stock', code, name: name || code })
    } else if (sector) {
      setSelectedItem({ type: 'sector', code: sector, name: name || sector })
    } else if (etf) {
      setSelectedItem({ type: 'etf', code: etf, name: name || etf })
    } else if (index) {
      setSelectedItem({ type: 'index', code: index, name: name || index })
    } else if (keywordParam) {
      // 如果有keyword参数，设置搜索关键词并触发搜索
      setKeyword(keywordParam)
      setSelectedItem(null)
    } else {
      setSelectedItem(null)
    }
  }, [searchParams])

  useEffect(() => {
    if (!selectedItem) {
      inputRef.current?.focus()
    }
  }, [selectedItem])

  // 加载该标的的二阶段状态（个股/板块/ETF）
  useEffect(() => {
    if (!selectedItem?.code || selectedItem.type === 'index') {
      setStage2(null)
      return
    }
    let cancelled = false
    marketApi
      .stage2Status({ code: selectedItem.code, type: selectedItem.type })
      .then((res: any) => {
        if (!cancelled) setStage2(res?.success ? res : null)
      })
      .catch(() => {
        if (!cancelled) setStage2(null)
      })
    return () => { cancelled = true }
  }, [selectedItem?.code, selectedItem?.type])

  useEffect(() => {
    if (keyword.trim()) {
      const timer = setTimeout(() => {
        handleSearch(keyword)
      }, 300)
      return () => clearTimeout(timer)
    } else {
      setResults({ stocks: [], sectors: [], etfs: [], indices: [] })
    }
  }, [keyword])

  const handleSearch = async (value: string) => {
    const kw = (value || keyword).trim()
    if (!kw) {
      setResults({ stocks: [], sectors: [], etfs: [], indices: [] })
      return
    }
    setSearching(true)
    try {
      const res: any = await marketApi.search({ keyword: kw })
      if (res?.success && res?.data) {
        setResults(res.data)
      } else {
        setResults({ stocks: [], sectors: [], etfs: [], indices: [] })
      }
    } catch (e) {
      console.error('搜索失败:', e)
      setResults({ stocks: [], sectors: [], etfs: [], indices: [] })
    } finally {
      setSearching(false)
    }
  }

  const handleSelect = (item: any) => {
    setSelectedItem(item)
    setResults({ stocks: [], sectors: [], etfs: [], indices: [] })
    setKeyword('')
    if (item.type === 'stock') {
      navigate(`/search?code=${item.code}&name=${encodeURIComponent(item.name)}`)
    } else if (item.type === 'sector') {
      navigate(`/search?sector=${item.code}&name=${encodeURIComponent(item.name)}`)
    } else if (item.type === 'index') {
      navigate(`/search?index=${item.code}&name=${encodeURIComponent(item.name)}`)
    } else {
      navigate(`/search?etf=${item.code}&name=${encodeURIComponent(item.name)}`)
    }
  }

  const hasResults = results.stocks.length > 0 || results.sectors.length > 0 || results.etfs?.length > 0 || results.indices?.length > 0

  // 如果已选中某个股票/板块，显示选中状态和行情分析
  if (selectedItem) {
    return (
      <div className="max-w-7xl mx-auto">
        <div className="bg-white rounded-2xl shadow-sm p-4 mb-4">
          <div className="flex items-center space-x-3">
            <BackButton fallback="/search" />
            <span className="text-gray-300">|</span>
            <span className={`text-xs px-2 py-0.5 rounded font-bold ${
              selectedItem.type === 'stock'
                ? 'bg-blue-100 text-blue-600'
                : selectedItem.type === 'etf'
                  ? 'bg-cyan-100 text-cyan-600'
                  : selectedItem.type === 'index'
                    ? 'bg-amber-100 text-amber-600'
                    : 'bg-purple-100 text-purple-600'
            }`}>
              {selectedItem.type === 'stock' ? '个股' : selectedItem.type === 'etf' ? 'ETF' : selectedItem.type === 'index' ? '指数' : '板块'}
            </span>
            <span className="text-sm font-medium text-gray-700">{selectedItem.name}</span>
            <Stage2Cell
              isStage2={stage2?.is_stage2}
              detail={stage2?.stage2_detail}
              labelPrefix="二阶段"
            />
            {/* 板块情况按钮 */}
            {selectedItem.type === 'sector' && (
              <button
                onClick={() => navigate(`/sector/${selectedItem.code}?name=${encodeURIComponent(selectedItem.name)}`)}
                className="ml-auto flex items-center px-3 py-1.5 text-xs font-medium text-purple-600 bg-purple-50 rounded-lg hover:bg-purple-100 transition-colors"
              >
                <AppstoreOutlined className="mr-1" />
                板块情况
              </button>
            )}
          </div>
        </div>

        {/* 行情分析组件 */}
        <StockAnalysis initialCode={selectedItem.code} initialType={selectedItem.type} />
      </div>
    )
  }

  // 搜索页面
  return (
    <div className="space-y-4">
      {/* 搜索栏 */}
      <div className="bg-white rounded-2xl shadow-sm p-4 mb-4">
        <Input
          ref={inputRef}
          prefix={<SearchOutlined className="text-gray-400" />}
          placeholder="输入股票代码、名称、板块或指数关键词"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          onPressEnter={() => handleSearch(keyword)}
          size="large"
          allowClear
        />
      </div>

      {/* 搜索结果 */}
      <div className="bg-white rounded-2xl shadow-sm overflow-hidden">
        {searching ? (
          <div className="p-12 flex flex-col items-center justify-center">
            <Spin size="large" />
            <p className="mt-4 text-sm text-gray-500">搜索中...</p>
          </div>
        ) : hasResults ? (
          <div>
            {results.stocks.length > 0 && (
              <div>
                <div className="px-4 py-2 bg-gray-50 text-xs font-bold text-gray-500 uppercase">
                  股票 ({results.stocks.length})
                </div>
                <div className="divide-y divide-gray-100">
                  {results.stocks.map((item: any, index: number) => (
                    <div key={`stock-${index}`}
                      className="px-4 py-3 hover:bg-blue-50 cursor-pointer flex items-center justify-between transition-colors"
                      onClick={() => handleSelect({ type: 'stock', code: item.code, name: item.name })}>
                      <div className="flex items-center space-x-3">
                        <span className="text-[10px] px-2 py-1 rounded font-bold bg-blue-100 text-blue-600">股票</span>
                        <div>
                          <div className="text-sm font-medium text-gray-800">{item.name}</div>
                          <div className="text-xs text-gray-500">{item.code}</div>
                        </div>
                      </div>
                      <span className="text-gray-400 text-sm">→</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
            {results.sectors.length > 0 && (
              <div>
                <div className="px-4 py-2 bg-gray-50 text-xs font-bold text-gray-500 uppercase">
                  板块 ({results.sectors.length})
                </div>
                <div className="divide-y divide-gray-100">
                  {results.sectors.map((item: any, index: number) => (
                    <div key={`sector-${index}`}
                      className="px-4 py-3 hover:bg-blue-50 cursor-pointer flex items-center justify-between transition-colors"
                      onClick={() => handleSelect({ type: 'sector', code: item.code, name: item.name })}>
                      <div className="flex items-center space-x-3">
                        <span className="text-[10px] px-2 py-1 rounded font-bold bg-purple-100 text-purple-600">板块</span>
                        <div><div className="text-sm font-medium text-gray-800">{item.name}</div></div>
                      </div>
                      <span className="text-gray-400 text-sm">→</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
            {results.etfs?.length > 0 && (
              <div>
                <div className="px-4 py-2 bg-gray-50 text-xs font-bold text-gray-500 uppercase">
                  ETF ({results.etfs.length})
                </div>
                <div className="divide-y divide-gray-100">
                  {results.etfs.map((item: any, index: number) => (
                    <div key={`etf-${index}`}
                      className="px-4 py-3 hover:bg-cyan-50 cursor-pointer flex items-center justify-between transition-colors"
                      onClick={() => handleSelect({ type: 'etf', code: item.code, name: item.name })}>
                      <div className="flex items-center space-x-3">
                        <span className="text-[10px] px-2 py-1 rounded font-bold bg-cyan-100 text-cyan-600">ETF</span>
                        <div>
                          <div className="text-sm font-medium text-gray-800">{item.name}</div>
                          <div className="text-xs text-gray-500">{item.code}</div>
                        </div>
                      </div>
                      <span className="text-gray-400 text-sm">→</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
            {results.indices?.length > 0 && (
              <div>
                <div className="px-4 py-2 bg-gray-50 text-xs font-bold text-gray-500 uppercase">
                  大盘指数 ({results.indices.length})
                </div>
                <div className="divide-y divide-gray-100">
                  {results.indices.map((item: any, index: number) => (
                    <div key={`index-${index}`}
                      className="px-4 py-3 hover:bg-amber-50 cursor-pointer flex items-center justify-between transition-colors"
                      onClick={() => handleSelect({ type: 'index', code: item.code, name: item.name })}>
                      <div className="flex items-center space-x-3">
                        <span className="text-[10px] px-2 py-1 rounded font-bold bg-amber-100 text-amber-600">指数</span>
                        <div>
                          <div className="text-sm font-medium text-gray-800">{item.name}</div>
                          <div className="text-xs text-gray-500">{item.code}</div>
                        </div>
                      </div>
                      <span className="text-gray-400 text-sm">→</span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : keyword ? (
          <div className="p-12"><Empty description="未找到匹配结果" /></div>
        ) : (
          <div className="p-12 text-center text-gray-400 text-sm">
            输入股票代码、名称、板块或指数关键词进行搜索
          </div>
        )}
      </div>
    </div>
  )
}

export default SearchPage
