import React, { useState, useEffect, useRef, useMemo } from 'react'
import { Input, Button, Card, Spin, Empty, Tag, Typography, message, Popconfirm, Tabs, Modal, FloatButton, Drawer, Tooltip, Alert, Steps, Switch } from 'antd'
import { SearchOutlined, ReloadOutlined, ApartmentOutlined, ArrowUpOutlined, DeleteOutlined, SwapOutlined, PlusOutlined, StarOutlined, BulbOutlined, CopyOutlined, ImportOutlined, FireOutlined } from '@ant-design/icons'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { industryMapApi, watchlistApi } from './api'
import { useTaskCenter } from './contexts/TaskCenter'
import Stage2Cell from './Stage2Cell'
import { SCORE_THRESHOLD, filterChainByScore, countStocks, maxHeadingScore } from './components/industryMap/scoreFilter'
import { getAppScrollEl } from './utils/appScroll'

const { Text, Paragraph, Title } = Typography

// ===== 返回本页时的状态保持（数据 + 滚动位置）=====
const MAP_CACHE_PREFIX = 'industry_map:data:'
const MAP_SCROLL_PREFIX = 'industry_map:scroll:'

const readMapCache = (kw) => {
  try {
    const raw = sessionStorage.getItem(MAP_CACHE_PREFIX + kw)
    return raw ? JSON.parse(raw) : null
  } catch { return null }
}
const writeMapCache = (kw, data) => {
  if (!kw || !data) return
  try { sessionStorage.setItem(MAP_CACHE_PREFIX + kw, JSON.stringify(data)) } catch { /* 忽略 */ }
}
const readScroll = (kw) => {
  try { return Number(sessionStorage.getItem(MAP_SCROLL_PREFIX + kw) || 0) } catch { return 0 }
}
const writeScroll = (kw, y) => {
  if (!kw) return
  try { sessionStorage.setItem(MAP_SCROLL_PREFIX + kw, String(Math.max(0, Math.round(y)))) } catch { /* 忽略 */ }
}

// 生成给 DeepSeek 的产业分析提示文案
function buildDeepseekPrompt(keyword) {
  const kw = (keyword || '').trim()
  return `请帮我深度分析「${kw}」产业的 A 股产业链，输出结构化结果，要求：

一、产业链分层（必须分为 上游 / 中游 / 下游 三个阶段）
- 上游：原材料、核心零部件、设备、EDA/IP 等
- 中游：制造、封装、集成、平台等
- 下游：应用、终端、渠道、服务等

二、每个阶段下按大类组织，大类下再拆 2-5 个垂直分类

三、每个垂直分类列出 2-6 家 A 股上市公司，包含：
- 股票名称与 6 位代码
- 市场地位（如：龙头 / 第二梯队 / 细分龙头 / 新进入者）
- 市占率（若可查）
- 核心产品（1-2 个）
- 重要客户或大牌伙伴（若可查）

四、额外要求
1. 只收录 A 股上市公司（沪深主板、创业板、科创板、北交所均可）
2. 股票代码必须准确，不确定的宁可不写
3. 产业链逻辑要符合产业实际，不要为了凑数硬塞公司
4. 用 JSON 格式输出，schema 如下：

{
  "industry": "产业名称",
  "overview": "150字以内的产业概况",
  "chain": [
    {
      "stage": "上游",
      "summary": "本阶段概述",
      "categories": [
        {
          "name": "大类名称",
          "subcategories": [
            {
              "name": "垂直分类名称",
              "companies": [
                {
                  "name": "公司名称",
                  "stock_code": "600000",
                  "market_position": "龙头",
                  "market_share": "30%",
                  "key_products": "核心产品",
                  "key_partners": "重要伙伴"
                }
              ]
            }
          ]
        }
      ]
    }
  ]
}

请直接输出 JSON，不要输出其他内容。`
}

// 上游 / 中游 / 下游 的阶段配色（色条 + Tag 一致）
const STAGE_THEME = {
  上游: { bar: 'bg-green-500', tag: 'green' },
  中游: { bar: 'bg-blue-500', tag: 'blue' },
  下游: { bar: 'bg-orange-500', tag: 'orange' },
}

function RpsBadge({ label, value }) {
  if (value == null) return null
  const tone = value >= 90
    ? 'bg-red-50 text-red-600 border-red-200'
    : value >= 80
      ? 'bg-orange-50 text-orange-600 border-orange-200'
      : value <= 20
        ? 'bg-green-50 text-green-600 border-green-200'
        : 'bg-slate-50 text-slate-600 border-slate-200'
  return (
    <span className={`inline-flex items-baseline gap-1 px-2 py-0.5 rounded-md border ${tone}`}>
      <span className="text-[10px] text-gray-400 font-medium">{label}</span>
      <span className="text-xs font-semibold tabular-nums">{value}</span>
    </span>
  )
}

function CompanyCard({ company, navigate, onWatch }) {
  const hasCode = Boolean(company.stock_code)
  const goStock = () => {
    if (hasCode) {
      navigate(`/search?code=${company.stock_code}&name=${encodeURIComponent(company.name)}`)
    } else {
      navigate(`/search?keyword=${encodeURIComponent(company.name)}`)
    }
  }
  return (
    <Card
      size="small"
      className="h-full transition-shadow hover:shadow-md"
      styles={{ body: { padding: '12px 14px' } }}
    >
      <div className="flex items-start justify-between gap-1 mb-1.5">
        <span
          onClick={goStock}
          title={hasCode ? `查看 ${company.name}（${company.stock_code}）` : `搜索 ${company.name}`}
          className={`font-semibold leading-tight ${hasCode ? 'text-blue-700 cursor-pointer hover:underline' : 'text-gray-800'}`}
        >
          {company.name}
          {hasCode && <span className="text-xs text-gray-400 font-normal ml-1">{company.stock_code}</span>}
        </span>
        {company.market_position && (
          <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>{company.market_position}</Tag>
        )}
      </div>
      {(company.is_stage2 != null || company.rps_10 != null || company.rps_50 != null || company.rps_120 != null) && (
        <div className="flex items-center gap-1.5 flex-wrap mb-2">
          {company.is_stage2 != null && (
            <Stage2Cell
              isStage2={company.is_stage2}
              detail={company.stage2_detail}
              labelPrefix="二阶段"
            />
          )}
          <RpsBadge label="RPS10" value={company.rps_10} />
          <RpsBadge label="RPS50" value={company.rps_50} />
          <RpsBadge label="RPS120" value={company.rps_120} />
        </div>
      )}
      <div className="text-xs space-y-1 leading-relaxed">
        {company.market_share && (
          <div><span className="text-gray-400 mr-1">市占率</span>{company.market_share}</div>
        )}
        {company.key_products && (
          <div><span className="text-gray-400 mr-1">重要产品</span>{company.key_products}</div>
        )}
        {company.key_partners && (
          <div><span className="text-gray-400 mr-1">大牌伙伴</span>{company.key_partners}</div>
        )}
      </div>
      {onWatch && company.stock_code && (
        <div className="mt-2 pt-2 border-t border-gray-100 text-right">
          <Button size="small" type="link" icon={<StarOutlined />} onClick={() => onWatch(company)}>
            加入关注
          </Button>
        </div>
      )}
    </Card>
  )
}

function StageSection({ stage, navigate, onWatch }) {
  const theme = STAGE_THEME[stage.stage] || { bar: 'bg-gray-400', tag: 'default' }
  const categories = stage.categories || []

  return (
    <section className="mb-8">
      {/* 阶段标题 */}
      <div className="flex items-center gap-2 mb-2">
        <span className={`w-1.5 h-6 rounded ${theme.bar}`} />
        <Title level={4} style={{ margin: 0 }}>{stage.stage}</Title>
        <Tag color={theme.tag} className="ml-1">{categories.length} 大类</Tag>
        <RpsAvgTag stats={stage.rps_stats} />
      </div>
      {stage.summary && <Paragraph type="secondary" className="mb-4">{stage.summary}</Paragraph>}

      {/* 大类 → 垂直分类 → 公司，全平铺 */}
      {categories.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无数据" />}
      {categories.map(category => {
        const subs = category.subcategories || []
        return (
          <div key={category.name} className="mb-5">
            <div className="flex items-baseline gap-2 mb-2 pl-2 border-l-2 border-gray-200">
              <span className="font-semibold text-gray-800">{category.name}</span>
              <span className="text-xs text-gray-400">{subs.length} 个垂直分类</span>
              <RpsAvgTag stats={category.rps_stats} compact />
            </div>
            {subs.map(sub => {
              const companies = sub.companies || []
              return (
                <div key={sub.name} className="mb-3 pl-4">
                  <div className="flex items-center gap-1.5 mb-2">
                    <span className="w-1.5 h-1.5 rounded-full bg-gray-300" />
                    <span className="text-sm font-medium text-gray-600">{sub.name}</span>
                    <span className="text-xs text-gray-400">{companies.length} 家</span>
                    <RpsAvgTag stats={sub.rps_stats} compact />
                  </div>
                  {companies.length > 0 ? (
                    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
                      {companies.map(c => (
                        <CompanyCard key={c.name} company={c} navigate={navigate} onWatch={onWatch} />
                      ))}
                    </div>
                  ) : (
                    <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无公司数据" />
                  )}
                </div>
              )
            })}
          </div>
        )
      })}
    </section>
  )
}

/** 平均分：有 RPS 的个股的 RPS 之和 ÷ 有 RPS 的个股数 ÷ 3（量纲仍是单个 RPS，便于跨产业比较） */
function RpsAvgTag({ stats, compact = false, label = '平均分' }) {
  if (!stats || stats.avg == null) return null
  const avg = stats.avg
  const tone = avg >= 70 ? { color: '#ef5350', bg: '#fef2f2', border: '#fecaca' }
    : avg >= 55 ? { color: '#ea580c', bg: '#fff7ed', border: '#fed7aa' }
      : { color: '#475569', bg: '#f8fafc', border: '#e2e8f0' }
  return (
    <Tooltip
      title={
        <span>
          {label} = 有 RPS 的个股的 RPS 之和 ÷ 有 RPS 的个股数 ÷ 3
          <br />
          当前：{stats.stock_count} 只有 RPS（共 {stats.value_count} 个 RPS 值），同一层里重复出现只算一次
        </span>
      }
    >
      <span
        className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-medium cursor-help ${compact ? 'text-[11px]' : 'text-xs'}`}
        style={{ color: tone.color, background: tone.bg, border: `1px solid ${tone.border}` }}
      >
        {!compact && <span>{label}</span>}
        <span className={`font-mono font-bold ${compact ? 'text-xs' : 'text-sm'}`}>{avg.toFixed(1)}</span>
        {compact && <span className="opacity-70">分</span>}
      </span>
    </Tooltip>
  )
}

function IndustryMap() {
  const navigate = useNavigate()
  const [searchParams, setSearchParams] = useSearchParams()
  const [keyword, setKeyword] = useState('')
  const [loading, setLoading] = useState(false)
  // 「只看 N 分以上」开关（默认关闭，看全貌）
  const [scoreFilterOn, setScoreFilterOn] = useState(false)
  const { startTask } = useTaskCenter()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [history, setHistory] = useState([])
  // 首次进入先拉历史列表，命中后才加载第一个产业；期间不能先闪「点击右下角搜索图标」空态
  const [historyLoading, setHistoryLoading] = useState(true)
  const [wizardOpen, setWizardOpen] = useState(false)
  const [wizardStep, setWizardStep] = useState(0)
  const [rpsRedOpen, setRpsRedOpen] = useState(false)
  const [rpsRedData, setRpsRedData] = useState([])
  const [rpsRedLoading, setRpsRedLoading] = useState(false)
  const [importText, setImportText] = useState('')
  const [importKeyword, setImportKeyword] = useState('')
  const [importing, setImporting] = useState(false)
  const [compareList, setCompareList] = useState(() => {
    try {
      const saved = localStorage.getItem('industry_map_compare')
      return saved ? JSON.parse(saved) : []
    } catch {
      return []
    }
  })
  const [compareOpen, setCompareOpen] = useState(false)
  const [intersectResult, setIntersectResult] = useState(null)
  const [intersectLoading, setIntersectLoading] = useState(false)
  const [deepseekAvailable, setDeepseekAvailable] = useState(true)
  const [deepseekMsg, setDeepseekMsg] = useState('')
  const keywordRef = useRef('')

  // 加载历史记录；无 URL keyword 时默认显示第一个产业（避免空白）
  useEffect(() => {
    industryMapApi.getHistory()
      .then(res => {
        const list = res?.data || []
        setHistory(list)
        setHistoryLoading(false)
        const kwFromUrl = (searchParams.get('keyword') || '').trim()
        if (!kwFromUrl && list.length > 0) {
          const first = (list[0].keyword || '').trim()
          if (first) {
            setKeyword(first)
            keywordRef.current = first
            fetchMap(false, first)
          }
        }
      })
      .catch(() => { setHistoryLoading(false) })
  }, [])

  // 轮询 DeepSeek 时间窗口状态（用于禁用查询/更新按钮）
  useEffect(() => {
    const check = () => {
      industryMapApi.deepseekAvailable()
        .then(res => {
          setDeepseekAvailable(res?.available ?? true)
          setDeepseekMsg(res?.message || '')
        })
        .catch(() => setDeepseekAvailable(true))
    }
    check()
    const timer = setInterval(check, 30000)
    return () => clearInterval(timer)
  }, [])

  // 对比列表持久化到 localStorage（刷新不清理）
  useEffect(() => {
    try {
      localStorage.setItem('industry_map_compare', JSON.stringify(compareList))
    } catch { /* 忽略 */ }
  }, [compareList])

  const fetchMap = async (refresh, kwOverride) => {
    const kw = (kwOverride ?? keyword).trim()
    if (!kw) {
      message.warning('请输入产业关键字')
      return
    }
    if (kwOverride) setKeyword(kwOverride)
    keywordRef.current = kw
    setSearchParams({ keyword: kw }, { replace: true })
    setLoading(true)
    setError('')
    setData(null)
    try {
      const res = await industryMapApi.generate(kw, refresh)
      if (res.cached) {
        setData(res.data)
        setLoading(false)
      } else {
        startTask(res.task_id, {
          title: `产业分析：${kw}`,
          kind: 'industry-map',
          message: '正在调用 AI 生成产业链...',
          onDone: async () => {
            try {
              const r = await industryMapApi.getCached(keywordRef.current)
              setData(r?.data)
            } catch (e) { /* 忽略 */ }
          },
          onFailed: (st) => setError(st?.error || '生成失败，请稍后重试'),
        })
        setLoading(false)
      }
    } catch (e) {
      setError(e?.response?.data?.detail || e?.message || '生成失败，请稍后重试')
      setLoading(false)
    }
  }

  const handleDelete = async () => {
    try {
      await industryMapApi.remove(keywordRef.current)
      message.success('已删除')
      setData(null)
      setSearchParams({}, { replace: true })
      const res = await industryMapApi.getHistory()
      setHistory(res?.data || [])
    } catch (e) {
      message.error(e?.response?.data?.detail || '删除失败')
    }
  }

  const handleImportJson = async () => {
    const text = importText.trim()
    if (!text) {
      message.warning('请粘贴产业链 JSON 文本')
      return
    }
    setImporting(true)
    try {
      const res = await industryMapApi.importJson(text, importKeyword.trim() || undefined)
      const imported = res?.data
      const kw = imported?.keyword || imported?.industry || ''
      message.success(`已导入「${kw || '产业链'}」`)
      setWizardOpen(false)
      setWizardStep(0)
      setImportText('')
      setImportKeyword('')
      if (imported) {
        setData(imported)
        setKeyword(kw)
        keywordRef.current = kw
        setError('')
        if (kw) setSearchParams({ keyword: kw }, { replace: true })
      }
      const his = await industryMapApi.getHistory()
      setHistory(his?.data || [])
    } catch (e) {
      message.error(e?.response?.data?.detail || '导入失败，请检查 JSON 格式')
    } finally {
      setImporting(false)
    }
  }

  const currentKeyword = () => (data?.keyword || keyword).trim()

  const handleAddToCompare = () => {
    const kw = currentKeyword()
    if (!kw) return
    setCompareList(prev => prev.includes(kw) ? prev : [...prev, kw])
    message.success(`已加入对比：${kw}`)
  }

  const handleRemoveFromCompare = (kw) => {
    setCompareList(prev => prev.filter(k => k !== kw))
  }

  const handleIntersect = async () => {
    if (compareList.length < 2) {
      message.warning('至少选择 2 个产业')
      return
    }
    setIntersectLoading(true)
    setIntersectResult(null)
    try {
      const res = await industryMapApi.intersect(compareList)
      setIntersectResult(res?.data || [])
    } catch (e) {
      message.error(e?.response?.data?.detail || '生成交集失败')
    } finally {
      setIntersectLoading(false)
    }
  }

  const handleAddWatch = async (company) => {
    if (!company?.stock_code) return
    try {
      await watchlistApi.add(company.stock_code)
      message.success(`已加入关注：${company.name}`)
    } catch (e) {
      if (e?.response?.status === 409) {
        message.info('已在关注列表中')
      } else {
        message.error(e?.response?.data?.detail || '加入关注失败')
      }
    }
  }

  const handleOpenRpsRed = async () => {
    setRpsRedOpen(true)
    setRpsRedLoading(true)
    try {
      const res = await industryMapApi.rpsRed(90)
      setRpsRedData(res?.data || [])
    } catch (e) {
      message.error(e?.response?.data?.detail || '加载失败')
    } finally {
      setRpsRedLoading(false)
    }
  }

  const handleCopyAndNext = async () => {
    const kw = keyword.trim()
    if (!kw) {
      message.warning('请输入产业关键字')
      return
    }
    const text = buildDeepseekPrompt(kw)
    try {
      await navigator.clipboard.writeText(text)
    } catch {
      const ta = document.createElement('textarea')
      ta.value = text
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
    }
    message.success('提示文案已复制，去 DeepSeek 粘贴发送，再把返回的 JSON 粘到下一步')
    if (!importKeyword.trim()) setImportKeyword(kw)
    setWizardStep(1)
  }

  // 挂载时从 URL 参数恢复：命中会话缓存则立即渲染（返回本页不闪），再静默刷新
  useEffect(() => {
    const kwFromUrl = searchParams.get('keyword')
    const kw = (kwFromUrl || '').trim()
    if (!kw) return

    setKeyword(kw)
    keywordRef.current = kw

    const cached = readMapCache(kw)
    if (cached) {
      setData(cached)          // 立即渲染，不显示 loading、不清空
      // 后台静默刷新（getCached 只读缓存并回填最新 RPS，不会触发 AI 生成）
      industryMapApi.getCached(kw)
        .then(res => { if (res?.data) setData(res.data) })
        .catch(() => {})
    } else {
      fetchMap(false, kw)
    }
  }, [])

  // 数据变化时写入会话缓存（供返回本页秒开）
  useEffect(() => {
    if (data && keyword) writeMapCache(keyword, data)
  }, [data, keyword])

  // 滚动位置：滚动时记录，卸载前保存，挂载后恢复
  useEffect(() => {
    const kw = (searchParams.get('keyword') || '').trim()
    if (!kw) return

    const savedY = readScroll(kw)
    if (savedY > 0) {
      const timer = setTimeout(() => getAppScrollEl()?.scrollTo(0, savedY), 80)
      return () => clearTimeout(timer)
    }
  }, [])

  useEffect(() => {
    const kw = (searchParams.get('keyword') || '').trim()
    if (!kw) return
    const scroller = getAppScrollEl()
    if (!scroller) return

    let raf = 0
    const onScroll = () => {
      cancelAnimationFrame(raf)
      raf = requestAnimationFrame(() => writeScroll(kw, scroller.scrollTop))
    }
    scroller.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      scroller.removeEventListener('scroll', onScroll)
      cancelAnimationFrame(raf)
      // 离开时兜底保存；若滚动已被浏览器重置为 0，保留滚动过程中记录的值
      if (scroller.scrollTop > 0) writeScroll(kw, scroller.scrollTop)
    }
  }, [searchParams])

  const chain = data?.chain || []
  // 「只看 N 分以上」：标题与自己个股的分数都要严格大于阈值（m14816）
  const minScore = scoreFilterOn ? SCORE_THRESHOLD : 0
  const shownChain = useMemo(() => filterChainByScore(chain, minScore), [chain, minScore])
  const shownCount = useMemo(() => countStocks(shownChain), [shownChain])
  const bestHeading = useMemo(() => maxHeadingScore(chain), [chain])

  return (
    <div className="space-y-4">
      {/* 悬浮图标组：导入 + 搜索 + 产业对比 */}
      <FloatButton.Group>
        <FloatButton
          type="primary"
          icon={<SearchOutlined />}
          onClick={() => { setWizardStep(0); setWizardOpen(true) }}
          tooltip="新增产业"
        />
        <FloatButton
          icon={<FireOutlined />}
          onClick={handleOpenRpsRed}
          tooltip="RPS 两线红"
        />
        <FloatButton
          icon={<SwapOutlined />}
          badge={compareList.length > 0 ? { count: compareList.length } : undefined}
          onClick={() => setCompareOpen(true)}
          tooltip="产业对比"
        />
      </FloatButton.Group>

      {/* RPS 两线红（所有产业） */}
      <Drawer
        title={`RPS 两线红（所有产业，共 ${rpsRedData.length} 只）`}
        open={rpsRedOpen}
        onClose={() => setRpsRedOpen(false)}
        width={760}
      >
        {rpsRedLoading ? (
          <div className="flex justify-center py-10"><Spin /></div>
        ) : rpsRedData.length === 0 ? (
          <Empty description="所有产业下暂无 RPS 两线红的个股" />
        ) : (
          <div className="space-y-2">
            {rpsRedData.map((item) => (
              <div key={item.stock_code || item.name} className="border border-gray-100 rounded-lg p-3">
                <div className="flex items-center justify-between flex-wrap gap-2">
                  <div className="flex items-center gap-2">
                    <span
                      className="font-bold text-sm cursor-pointer hover:text-blue-600"
                      onClick={() => {
                        setRpsRedOpen(false)
                        if (item.stock_code) navigate(`/search?code=${item.stock_code}&name=${encodeURIComponent(item.name)}`)
                        else navigate(`/search?keyword=${encodeURIComponent(item.name)}`)
                      }}
                    >
                      {item.name}
                    </span>
                    <span className="text-xs text-gray-400">{item.stock_code}</span>
                    <Tag color="red">红 {item.red_count}</Tag>
                  </div>
                  <div className="flex items-center gap-1.5">
                    <RpsBadge label="RPS10" value={item.rps_10} />
                    <RpsBadge label="RPS50" value={item.rps_50} />
                    <RpsBadge label="RPS120" value={item.rps_120} />
                  </div>
                </div>
                <div className="mt-1 text-[11px] text-gray-500 truncate">
                  {[...new Set(item.industries.map((i) => i.keyword))].join('、')}
                </div>
                {(item.market_share || item.market_position) && (
                  <div className="mt-1 text-[11px] text-gray-600 leading-relaxed">
                    {item.market_share && (
                      <div className="truncate">
                        <span className="text-gray-400">市占率：</span>
                        {item.market_share}
                      </div>
                    )}
                    {item.market_position && (
                      <div className="truncate">
                        <span className="text-gray-400">市场地位：</span>
                        {item.market_position}
                      </div>
                    )}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Drawer>

      {/* 新增产业向导：1. 复制提示词 → 2. 导入 JSON */}
      <Modal
        title="新增产业地图"
        open={wizardOpen}
        onCancel={() => setWizardOpen(false)}
        footer={null}
        width={760}
      >
        <Steps
          current={wizardStep}
          size="small"
          className="mb-4"
          items={[
            { title: '复制提示词' },
            { title: '导入 JSON' },
          ]}
        />

        {wizardStep === 0 && (
          <div className="space-y-3">
            <Input
              size="large"
              autoFocus
              prefix={<ApartmentOutlined className="text-gray-400" />}
              value={keyword}
              onChange={e => setKeyword(e.target.value)}
              onPressEnter={handleCopyAndNext}
              placeholder="输入产业关键字，如：国产CPU、创新药、光伏、半导体…"
              allowClear
            />
            <Alert
              type="info"
              showIcon
              message="使用方法：复制下方提示词 → 打开 DeepSeek 粘贴发送 → 把返回的 JSON 粘到下一步"
            />
            <pre className="max-h-[320px] overflow-auto bg-gray-50 border border-gray-200 rounded-lg p-4 text-xs leading-relaxed whitespace-pre-wrap break-words select-text">
              {keyword.trim() ? buildDeepseekPrompt(keyword.trim()) : '请输入产业关键字，将自动生成提示词'}
            </pre>
            <div className="flex justify-end gap-2">
              <Button onClick={() => setWizardOpen(false)}>取消</Button>
              <Button type="primary" icon={<CopyOutlined />} onClick={handleCopyAndNext}>
                复制文案并下一步
              </Button>
            </div>
          </div>
        )}

        {wizardStep === 1 && (
          <div className="space-y-3">
            <Input
              prefix={<ApartmentOutlined className="text-gray-400" />}
              value={importKeyword}
              onChange={e => setImportKeyword(e.target.value)}
              placeholder={`产业关键字（默认：${keyword.trim() || 'JSON 里的 industry'}）`}
              allowClear
            />
            <Input.TextArea
              value={importText}
              onChange={e => setImportText(e.target.value)}
              placeholder="在此粘贴 DeepSeek 返回的产业链 JSON"
              rows={14}
              style={{ fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', fontSize: 12 }}
            />
            <Alert
              type="info"
              showIcon
              message="导入后自动匹配个股代码与最新 RPS"
              description="层级需为 stage → categories → subcategories → companies；公司名会自动匹配 stock_basics 回填股票代码，缺失字段自动补空。"
            />
            <div className="flex justify-between">
              <Button onClick={() => setWizardStep(0)}>上一步</Button>
              <div className="flex gap-2">
                <Button onClick={() => setWizardOpen(false)}>取消</Button>
                <Button type="primary" icon={<ImportOutlined />} loading={importing} onClick={handleImportJson}>
                  导入
                </Button>
              </div>
            </div>
          </div>
        )}
      </Modal>

      {/* 主内容：历史 tab 与产业链内容衔接 */}
      <Card>
        {history.length > 0 && (
          <Tabs
            type="card"
            size="small"
            activeKey={data?.keyword || keyword || undefined}
            onChange={(key) => fetchMap(false, key)}
            items={history.slice(0, 20).map(h => ({
              key: h.keyword,
              label: (
                <span className="inline-flex items-center gap-1">
                  <span>{h.industry || h.keyword}</span>
                  {h.rps_stats?.avg != null && (
                    <span
                      className="font-mono text-xs"
                      style={{ color: h.rps_stats.avg >= 70 ? '#ef5350' : h.rps_stats.avg >= 55 ? '#ea580c' : '#94a3b8' }}
                    >
                      {h.rps_stats.avg.toFixed(1)}
                    </span>
                  )}
                </span>
              ),
            }))}
            className="mb-4 industry-history-tabs"
          />
        )}

        {/* 加载中（生成中） */}
        {loading && (
          <div className="flex flex-col items-center justify-center py-20 gap-3">
            <Spin size="large" />
            <Text type="secondary">正在生成产业链图谱（约 30-60 秒，可离开本页稍后回查）…</Text>
          </div>
        )}

        {/* 错误 */}
        {!loading && error && <Empty description={error} />}

        {/* 结果：单页纵向平铺，无需点击展开 */}
        {!loading && !error && data && (
          <div>
            <div className="flex items-start justify-between gap-4 mb-4">
              <div className="min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <Title level={3} style={{ margin: 0 }}>{data.industry || keyword}</Title>
                  <RpsAvgTag stats={data.rps_stats} />
                  {data.generated_at && <Text type="secondary" className="text-xs">{data.generated_at}</Text>}
                </div>
                {data.overview && <Paragraph className="mt-2 mb-0">{data.overview}</Paragraph>}
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <Tooltip title={`只看平均分 > ${SCORE_THRESHOLD} 的阶段/大类/垂直分类；保留的标题下个股全部显示`}>
                  <label className="flex items-center gap-1.5 text-xs text-gray-600 cursor-pointer select-none whitespace-nowrap">
                    <Switch size="small" checked={scoreFilterOn} onChange={setScoreFilterOn} />
                    只看 {SCORE_THRESHOLD} 分以上
                    {scoreFilterOn && shownChain.length > 0 && <span className="text-gray-400">（{shownCount} 只）</span>}
                  </label>
                </Tooltip>
                <Button size="small" icon={<PlusOutlined />} onClick={handleAddToCompare}>
                  加入对比
                </Button>
                <Popconfirm
                  title="重新生成？"
                  description="将重新调用 DeepSeek，耗时约 30-60 秒"
                  onConfirm={() => fetchMap(true)}
                  okText="确认更新"
                  cancelText="取消"
                  disabled={!deepseekAvailable}
                >
                  <Button icon={<ReloadOutlined />} size="small" disabled={!deepseekAvailable} title={!deepseekAvailable ? deepseekMsg : undefined}>更新</Button>
                </Popconfirm>
                <Popconfirm
                  title="删除该产业地图？"
                  description="删除后需重新生成"
                  onConfirm={handleDelete}
                  okText="确认删除"
                  cancelText="取消"
                  okButtonProps={{ danger: true }}
                >
                  <Button icon={<DeleteOutlined />} danger size="small">删除</Button>
                </Popconfirm>
              </div>
            </div>

            {scoreFilterOn && shownChain.length === 0 && (
              <Alert
                type="info"
                showIcon
                className="mb-3"
                title={`当前产业没有平均分 > ${SCORE_THRESHOLD} 的环节`}
                description={`这条产业链最高的环节平均分是 ${bestHeading == null ? '-' : bestHeading.toFixed(1)}，未达 ${SCORE_THRESHOLD}；关掉开关可看全貌`}
              />
            )}
            {shownChain.length > 0 ? (
              shownChain.map(stage => (
                <StageSection key={stage.stage} stage={stage} navigate={navigate} onWatch={handleAddWatch} />
              ))
            ) : (
              !scoreFilterOn && <Empty description="未解析出产业链结构" />
            )}

            {/* 回到顶部 */}
            <div className="text-center mt-2">
              <Button
                type="text"
                size="small"
                icon={<ArrowUpOutlined />}
                onClick={() => getAppScrollEl()?.scrollTo({ top: 0, behavior: 'smooth' })}
              >
                回到顶部
              </Button>
            </div>
          </div>
        )}

        {/* 首次加载历史列表 */}
        {!loading && !error && !data && historyLoading && (
          <div className="flex justify-center py-20"><Spin size="large" /></div>
        )}

        {/* 初始空态 */}
        {!loading && !error && !data && !historyLoading && (
          <Empty description="点击右下角搜索图标，查询产业链上游/中游/下游生态图谱" />
        )}
      </Card>

      {/* 产业对比面板 */}
      <Drawer
        title="产业对比"
        open={compareOpen}
        onClose={() => setCompareOpen(false)}
        width={1000}
      >
        <div className="mb-4">
          <div className="text-sm font-medium text-gray-700 mb-2">已选产业（{compareList.length}）</div>
          {compareList.length > 0 ? (
            <div className="flex flex-wrap gap-2">
              {compareList.map(kw => (
                <Tag key={kw} closable onClose={() => handleRemoveFromCompare(kw)}>{kw}</Tag>
              ))}
            </div>
          ) : (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="尚未添加产业，在产业地图标题栏点「加入对比」" />
          )}
        </div>

        <Button
          type="primary"
          block
          icon={<SwapOutlined />}
          loading={intersectLoading}
          disabled={compareList.length < 2}
          onClick={handleIntersect}
        >
          生成交集
        </Button>

        {intersectResult && intersectResult.length > 0 && (
          <div className="mt-4">
            <div className="text-sm font-medium text-gray-700 mb-2">交集个股（{intersectResult.length}）</div>
            <div className="grid grid-cols-3 gap-2">
              {intersectResult.map(item => (
                <div key={item.stock_code || item.name}>
                  <CompanyCard company={item} navigate={navigate} onWatch={handleAddWatch} />
                  <div className="text-[10px] text-gray-400 px-1 mt-1 leading-relaxed">
                    {(item.matched_in || []).map(m => `${m.keyword}·${m.subcategory}`).join(' ｜ ')}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
        {intersectResult && intersectResult.length === 0 && (
          <div className="mt-4">
            <Empty description="没有同时存在于这些产业的个股" />
          </div>
        )}
      </Drawer>

    </div>
  )
}

export default IndustryMap
