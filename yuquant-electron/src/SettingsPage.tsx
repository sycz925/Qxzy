import React, { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Card, Button, Space, Typography, Switch, message, Table, Input, InputNumber, Select,
  Modal, Tag, Popconfirm, Empty, Spin, Alert,
} from 'antd'
import {
  SettingOutlined, DatabaseOutlined, ToolOutlined, BarChartOutlined,
  StockOutlined, AppstoreOutlined, FundOutlined, ApiOutlined, MessageOutlined,
  SwapOutlined, MedicineBoxOutlined, UploadOutlined, PlusOutlined,
  EditOutlined, DeleteOutlined, CheckOutlined, CloseOutlined,
  SearchOutlined, ReloadOutlined, ThunderboltOutlined,
  CloudSyncOutlined,
} from '@ant-design/icons'
import { usePython } from './hooks/useElectronAPI'
import { useTaskCenter } from './contexts/TaskCenter'
import CompareDataModal from './CompareDataModal'
import ImportSectorModal from './ImportSectorModal'
import StockDiagnoseDialog from './StockDiagnoseDialog'
import LeguleguTokenDialog from './components/settings/LeguleguTokenDialog'

const { Title, Text } = Typography

function SectionTitle({ icon, children }: { icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="flex items-center space-x-2">
      <span className="text-gray-400">{icon}</span>
      <Title level={4} className="!mb-0">{children}</Title>
    </div>
  )
}

function EntityCard({ icon, iconBg, title, description, onManage }: {
  icon: React.ReactNode; iconBg: string; title: string; description: string; onManage: () => void
}) {
  return (
    <Card className="rounded-2xl shadow-sm border-gray-100" styles={{ body: { padding: 16 } }}>
      <div className="flex items-start justify-between">
        <div className="p-2 rounded-xl" style={{ background: iconBg }}>{icon}</div>
        <Button type="link" size="small" onClick={onManage}>管理</Button>
      </div>
      <div className="mt-3 font-medium">{title}</div>
      <div className="text-xs text-gray-500 mt-1 leading-relaxed">{description}</div>
    </Card>
  )
}

const SettingsPage: React.FC = () => {
  const { call } = usePython()
  const navigate = useNavigate()
  const [manage, setManage] = useState<ManageState>({ open: false, category: '', title: '' })
  const [tdxOpen, setTdxOpen] = useState(false)
  const [deepseek, setDeepseek] = useState(true)
  // 乐咕乐股 Token 配置（照搬上游 Settings.jsx 2026-12-20 新增卡片）
  const [leguleguOpen, setLeguleguOpen] = useState(false)
  const [leguleguStatus, setLeguleguStatus] = useState<{ configured: boolean; source: string; token_masked: string }>({ configured: false, source: '', token_masked: '' })

  const rpc = useCallback(async (method: string, params?: any) => {
    const r = await call(method, params)
    if (r && r.success === false) throw new Error(r.message || '调用失败')
    return r
  }, [call])

  const loadDeepseek = useCallback(async () => {
    try { const r = await rpc('settings:deepseekGet'); setDeepseek(!!r.enabled) } catch { /* 静默 */ }
  }, [rpc])
  useEffect(() => { loadDeepseek() }, [loadDeepseek])

  const loadLeguleguConfig = useCallback(async () => {
    try {
      const res = await call('factor:leguleguTokenGet', {})
      if (res?.success) setLeguleguStatus(res)
    } catch { /* 静默 */ }
  }, [call])
  useEffect(() => { loadLeguleguConfig() }, [loadLeguleguConfig])

  const toggleDeepseek = async (v: boolean) => {
    try { await rpc('settings:deepseekSet', { enabled: v }); setDeepseek(v); message.success(`已${v ? '启用' : '禁用'}时间窗口限制`) }
    catch (e: any) { message.error(e.message || '设置失败') }
  }

  // 对比数据状态（照上游 Settings.jsx:45）
  const [compareModal, setCompareModal] = useState<{ open: boolean; type: 'stock' | 'sector'; data: any; loading: boolean; taskStep?: string | null }>({ open: false, type: 'stock', data: null, loading: false })

  // 个股诊断状态（原「名称修复」，照上游 Settings.jsx:49-52）
  const { activeTasks, startTask } = useTaskCenter()
  // 任务状态由全局任务中心派生（切页面/刷新不丢）
  const diagnosing = activeTasks.some((t: any) => t.kind === 'stock-diagnose' || /个股诊断/.test(t.name || ''))
  const [diagnosingLocal, setDiagnosingLocal] = useState(false)
  const [diagnoseOpen, setDiagnoseOpen] = useState(false)

  // 导入板块弹窗（mode: 'sector' 仅代码 | 'sector_with_stocks' 板块+成分股）
  const [importModal, setImportModal] = useState<{ open: boolean; mode: 'sector' | 'sector_with_stocks' }>({ open: false, mode: 'sector' })

  const handleDiagnoseStockBasics = async () => {
    if (diagnosing || diagnosingLocal) return
    setDiagnosingLocal(true)
    try {
      const res = await rpc('maintenance:diagnoseStart')
      const taskId = res?.task_id
      if (!taskId) {
        message.error('启动个股诊断失败')
        return
      }
      setDiagnoseOpen(false)
      startTask(taskId, { title: '个股诊断', kind: 'stock-diagnose', message: '正在诊断个股基础数据...' })
    } catch (e: any) {
      message.error(e?.message || '个股诊断启动失败')
    } finally {
      setDiagnosingLocal(false)
    }
  }

  // 对比数据（任务模式，进度由全局任务中心驱动；照上游 Settings.jsx:112-155）
  const handleCompare = async (type: 'stock' | 'sector') => {
    setCompareModal({ open: true, type, data: null, loading: true, taskStep: '启动中...' })
    try {
      const res = await rpc(type === 'stock' ? 'maintenance:compareStart' : 'maintenance:compareStart', { kind: type === 'stock' ? 'stocks' : 'sectors' })

      if (!res?.task_id) {
        message.error('启动对比任务失败')
        setCompareModal({ open: false, type: 'stock', data: null, loading: false })
        return
      }

      const taskId = res.task_id
      startTask(taskId, {
        title: type === 'stock' ? '数据对比：个股' : '数据对比：板块',
        kind: 'compare',
        message: '启动中...',
        onProgress: (st: any) => setCompareModal(prev => ({
          ...prev,
          taskStep: st.message || st.current_stock_name || '处理中...',
        })),
        onDone: async () => {
          try {
            // 上游 compareStatus 对「任务不存在」返回 success:false（HTTP 200），不抛错 → result 为空
            const st = await call('maintenance:compareStatus', { task_id: taskId })
            setCompareModal({ open: true, type, data: st?.result, loading: false, taskStep: null })
          } catch (e) {
            message.error('获取对比结果失败')
            setCompareModal({ open: false, type: 'stock', data: null, loading: false })
          }
        },
        onFailed: (st: any) => {
          message.error('对比任务失败: ' + (st.error || '未知错误'))
          setCompareModal({ open: false, type: 'stock', data: null, loading: false })
        },
      })
    } catch (e) {
      console.error('启动对比任务失败:', e)
      message.error('启动对比任务失败')
      setCompareModal({ open: false, type: 'stock', data: null, loading: false })
    }
  }

  // 关闭弹窗（任务仍在全局任务中心继续，进度可从顶栏查看）
  const handleCloseCompareModal = () => {
    setCompareModal({ open: false, type: 'stock', data: null, loading: false })
  }

  const handleImportSuccess = () => {
    setCompareModal(prev => {
      const data = { ...prev.data }
      if (prev.type === 'stock') {
        data.new_stocks = []
        data.new_count = 0
      } else {
        data.update_sectors = []
        data.update_count = 0
      }
      return { ...prev, data }
    })
  }

  return (
    <div className="max-w-4xl mx-auto space-y-8 pb-12">
      <header className="flex items-center space-x-4">
        <div className="p-3 bg-gray-900 rounded-2xl text-white">
          <SettingOutlined style={{ fontSize: '24px' }} />
        </div>
        <div>
          <Title level={2} style={{ margin: 0, fontWeight: 900, letterSpacing: '-0.5px' }}>系统设置</Title>
          <Text type="secondary" className="text-xs font-bold uppercase tracking-widest">
            Entity Management · Data Maintenance · System Config
          </Text>
        </div>
      </header>

      {/* 实体管理 */}
      <section className="space-y-4">
        <SectionTitle icon={<DatabaseOutlined />}>实体管理</SectionTitle>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-4">
          <EntityCard icon={<BarChartOutlined className="text-blue-600 text-xl" />} iconBg="#dbeafe"
            title="指数" description="管理指数的启用/禁用与 TDX 代码"
            onManage={() => setManage({ open: true, category: 'index', title: '管理指数' })} />
          <EntityCard icon={<StockOutlined className="text-green-600 text-xl" />} iconBg="#dcfce7"
            title="个股" description="管理个股的启用/禁用与退市标记"
            onManage={() => setManage({ open: true, category: 'stock', title: '管理个股' })} />
          <EntityCard icon={<AppstoreOutlined className="text-purple-600 text-xl" />} iconBg="#f3e8ff"
            title="板块" description="管理板块与成分股，支持导入板块代码"
            onManage={() => setManage({ open: true, category: 'sector', title: '管理板块' })} />
          <EntityCard icon={<FundOutlined className="text-orange-600 text-xl" />} iconBg="#ffedd5"
            title="ETF" description="查看 ETF 列表与二阶段状态"
            onManage={() => setManage({ open: true, category: 'etf', title: '管理ETF' })} />
          <EntityCard icon={<ApiOutlined className="text-cyan-600 text-xl" />} iconBg="#cffafe"
            title="通达信服务" description="管理 pytdx 行情服务器 IP/端口"
            onManage={() => setTdxOpen(true)} />
        </div>
      </section>

      {/* 数据维护 */}
      <section className="space-y-4">
        <SectionTitle icon={<ToolOutlined />}>数据维护</SectionTitle>
        <Card className="rounded-2xl shadow-sm border-gray-100">
          <div className="space-y-5">
            <div className="flex items-center justify-between gap-4 flex-wrap">
              <div>
                <Text className="text-sm font-medium">数据恢复</Text>
                <Text type="secondary" className="text-xs block">查看数据完整性，补全缺失交易日数据</Text>
              </div>
              <Button icon={<CloudSyncOutlined />} onClick={() => navigate('/data-recovery')}>
                进入数据恢复
              </Button>
            </div>
            <div className="flex items-center justify-between gap-4 flex-wrap">
              <div>
                <Text className="text-sm font-medium">数据对比</Text>
                <Text type="secondary" className="text-xs block">对比 pytdx 与本地数据，发现缺失次新股或板块变化</Text>
              </div>
              <Space>
                <Button icon={<SwapOutlined />} onClick={() => handleCompare('stock')}>次新股对比</Button>
                <Button icon={<SwapOutlined />} onClick={() => handleCompare('sector')}>板块对比</Button>
              </Space>
            </div>
            <div className="flex items-center justify-between gap-4 flex-wrap">
              <div>
                <Text className="text-sm font-medium">个股诊断</Text>
                <Text type="secondary" className="text-xs block">
                  一次校准 stock_basics：更新名称、更新流通/总股本、清理退市个股、补齐上市日期与 ST 标记
                </Text>
              </div>
              <Button
                icon={<MedicineBoxOutlined />}
                loading={diagnosing || diagnosingLocal}
                disabled={diagnosing || diagnosingLocal}
                onClick={() => setDiagnoseOpen(true)}
              >
                开始诊断
              </Button>
            </div>
            <div className="flex items-center justify-between gap-4 flex-wrap">
              <div>
                <Text className="text-sm font-medium">导入板块</Text>
                <Text type="secondary" className="text-xs block">导入板块代码（Excel）或板块带成分股（txt），预览后确认</Text>
              </div>
              <Space>
                <Button icon={<UploadOutlined />} onClick={() => setImportModal({ open: true, mode: 'sector' })}>
                  导入板块
                </Button>
                <Button icon={<UploadOutlined />} onClick={() => setImportModal({ open: true, mode: 'sector_with_stocks' })}>
                  导入板块带成分股
                </Button>
              </Space>
            </div>
          </div>
        </Card>
      </section>

      {/* 系统配置 */}
      <section className="space-y-4">
        <SectionTitle icon={<SettingOutlined />}>系统配置</SectionTitle>
        <Card className="rounded-2xl shadow-sm border-gray-100">
          <div className="flex items-center justify-between gap-4 flex-wrap">
            <div>
              <Text className="text-sm font-medium">DeepSeek API 空闲时段限制</Text>
              <Text type="secondary" className="text-xs block">高峰时段（工作日 9:00-12:00、14:00-18:00）不可用；其余时间含周末与法定节假日全天可用。关闭后不限时</Text>
            </div>
            <Space>
              <Text className="text-sm" type={deepseek ? 'secondary' : 'success'}>{deepseek ? '已启用' : '已禁用'}</Text>
              <Switch checked={deepseek} onChange={toggleDeepseek} />
            </Space>
          </div>
        </Card>
        <Card className="rounded-2xl shadow-sm border-gray-100">
          <div className="flex items-center justify-between gap-4 flex-wrap">
            <div>
              <Text className="text-sm font-medium">乐咕乐股 Token（指数 PE_TTM）</Text>
              <Text type="secondary" className="text-xs block">
                用于更新主要大盘指数的 PE_TTM；设置页未配置时依次使用 .env 与系统自动生成的每日 Token
              </Text>
            </div>
            <Space>
              <Text className="text-sm" type={leguleguStatus.configured ? 'success' : 'secondary'}>
                {leguleguStatus.source === 'config' ? '设置页已配置' : leguleguStatus.source === 'env' ? '.env 已配置' : '自动（每日）'}
              </Text>
              <Button onClick={() => setLeguleguOpen(true)}>配置</Button>
            </Space>
          </div>
        </Card>
      </section>

      {/* 语录管理 */}
      <section className="space-y-4">
        <SectionTitle icon={<MessageOutlined />}>语录管理</SectionTitle>
        <QuoteManager rpc={rpc} />
      </section>

      {/* 管理弹窗 */}
      <ManageModal state={manage} onClose={() => setManage({ open: false, category: '', title: '' })} rpc={rpc} />
      <TdxModal open={tdxOpen} onClose={() => setTdxOpen(false)} rpc={rpc} />

      {/* 数据维护弹窗（照上游 Settings.jsx:313-336） */}
      <CompareDataModal
        compareModal={compareModal}
        onClose={handleCloseCompareModal}
        onImportSuccess={handleImportSuccess}
      />

      <ImportSectorModal
        open={importModal.open}
        mode={importModal.mode}
        onClose={() => setImportModal(prev => ({ ...prev, open: false }))}
        onImported={() => { /* 上游未传回调，导入成功仅提示 */ }}
      />

      <StockDiagnoseDialog
        open={diagnoseOpen}
        onClose={() => setDiagnoseOpen(false)}
        onStart={handleDiagnoseStockBasics}
        loading={diagnosing || diagnosingLocal}
      />

      <LeguleguTokenDialog
        open={leguleguOpen}
        onClose={() => setLeguleguOpen(false)}
        onSaved={(res) => setLeguleguStatus({ configured: !!res.configured, source: res.source || '', token_masked: res.token_masked || '' })}
      />
    </div>
  )
}

// ============ 实体管理弹窗（照搬上游 ManagementDialog.jsx）============
interface ManageState { open: boolean; category: '' | 'index' | 'stock' | 'sector' | 'etf'; title: string }

const ManageModal: React.FC<{ state: ManageState; onClose: () => void; rpc: (m: string, p?: any) => Promise<any> }> = ({ state, onClose, rpc }) => {
  const [rows, setRows] = useState<any[]>([])
  const [loading, setLoading] = useState(false)
  const [keyword, setKeyword] = useState('')
  const [filterMode, setFilterMode] = useState<'enabled' | 'disabled'>('enabled')
  const [stage2Filter, setStage2Filter] = useState<'all' | 'yes' | 'no'>('all')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [total, setTotal] = useState(0)
  const [changedItems, setChangedItems] = useState<Record<string, boolean>>({})
  const [saving, setSaving] = useState(false)
  const [addVisible, setAddVisible] = useState(false)
  const [addLoading, setAddLoading] = useState(false)
  const [addCode, setAddCode] = useState('')
  const [addName, setAddName] = useState('')
  const [addSource, setAddSource] = useState('手动新增')
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<{ success: boolean; message: string } | null>(null)

  const category = state.category

  const loadData = useCallback(async (pg: number, size: number, kw: string, filter: string, s2: string) => {
    setLoading(true)
    try {
      let res: any
      if (category === 'index') {
        res = await rpc('settings:listIndices', { keyword: kw, filter_mode: filter })
      } else if (category === 'sector') {
        res = await rpc('settings:listSectors', { keyword: kw, page: pg, page_size: size, filter_mode: filter, stage2: s2 === 'all' ? undefined : s2 })
      } else if (category === 'stock') {
        res = await rpc('settings:listStocks', { keyword: kw, page: pg, page_size: size, filter_mode: filter, stage2: s2 === 'all' ? undefined : s2 })
      } else if (category === 'etf') {
        res = await rpc('etf:getList', { keyword: kw, stage2: s2 === 'all' ? undefined : s2 })
      }
      setRows(res?.items || res?.data || [])
      setTotal(res?.total || 0)
    } catch (e: any) {
      message.error('加载数据失败')
    } finally {
      setLoading(false)
    }
  }, [category, rpc])

  // 照上游：打开时重置到第 1 页、清空改动、默认"已启用"筛选
  useEffect(() => {
    if (state.open && category) {
      setPage(1)
      setChangedItems({})
      loadData(1, pageSize, '', 'enabled', 'all')
    }
  }, [state.open, category, pageSize, loadData])

  // 照上游 resetConditions：关闭时清空搜索/筛选/分页/改动
  const handleClose = () => {
    setKeyword(''); setFilterMode('enabled'); setStage2Filter('all'); setPage(1)
    setChangedItems({}); setRows([]); setTotal(0)
    onClose()
  }

  const handleSearch = () => {
    setPage(1)
    loadData(1, pageSize, keyword, filterMode, stage2Filter)
  }

  // 照上游：筛选条件只记状态，统一由「搜索」按钮触发请求
  const handleFilterChange = (v: 'enabled' | 'disabled') => { setFilterMode(v); setPage(1) }
  const handleStage2Change = (v: 'all' | 'yes' | 'no') => { setStage2Filter(v); setPage(1) }

  // 照上游 handleSave：批量提交 changedItems
  const handleSave = async () => {
    if (Object.keys(changedItems).length === 0) { message.info('没有需要保存的修改'); return }
    setSaving(true)
    try {
      const keycol = category === 'stock' ? 'stock_code' : 'code'
      const items = Object.entries(changedItems).map(([code, disabled]) => ({ [keycol]: code, is_disable: disabled ? 1 : 0 }))
      await rpc('settings:updateDisable', { category, items })
      message.success('保存成功')
      setChangedItems({})
      loadData(page, pageSize, keyword, filterMode, stage2Filter)
    } catch (e: any) {
      message.error('保存失败')
    } finally { setSaving(false) }
  }

  // 照上游 handleTestTdx：仅测试能否从通达信获取日线
  const handleTestTdx = async () => {
    const code = (addCode || '').trim()
    if (!/^\d{6}$/.test(code)) { message.warning('请输入 6 位数字的 ETF 代码'); return }
    setTesting(true); setTestResult(null)
    try {
      const res = await rpc('settings:testTdx', { code })
      setTestResult({ success: !!res?.success, message: res?.message || (res?.success ? '通达信获取成功' : '通达信获取失败') })
      if (res?.success) message.success(res.message || '通达信获取成功')
      else message.error(res?.message || '通达信获取失败')
    } catch (e: any) {
      const detail = e.message || '测试失败'
      setTestResult({ success: false, message: detail })
      message.error(detail)
    } finally { setTesting(false) }
  }

  // 照上游 handleAdd：createItem（重复返回 success:false + message）
  const handleAdd = async () => {
    if (!addCode.trim() || !addName.trim()) { message.error('请输入代码和名称'); return }
    setAddLoading(true)
    try {
      const res = await rpc('settings:createItem', { category, code: addCode.trim(), name: addName.trim(), source: addSource })
      if (res?.success) {
        message.success(res.message || '新增成功')
        setAddVisible(false); setAddCode(''); setAddName(''); setAddSource('手动新增'); setTestResult(null)
        loadData(page, pageSize, keyword, filterMode, stage2Filter)
      } else {
        message.error(res?.message || '新增失败')
      }
    } catch (e: any) {
      message.error(e.message || '新增失败')
    } finally { setAddLoading(false) }
  }

  const columns = [
    { title: '代码', dataIndex: category === 'stock' ? 'stock_code' : 'code', key: 'code', width: 120,
      render: (t: any) => <span className="font-mono text-xs">{t}</span> },
    { title: '名称', dataIndex: 'name', key: 'name',
      render: (t: any, r: any) => r.stock_name || r.name || t },
    ...(category === 'sector' ? [
      { title: '数据源', dataIndex: 'source', key: 'source', width: 110, render: (t: any) => <span className="text-xs text-gray-500">{t || '-'}</span> },
      { title: '成分股数', dataIndex: 'stock_count', key: 'stock_count', width: 100 },
    ] : []),
    ...(category === 'index' ? [{ title: 'TDX代码', dataIndex: 'tdx_code', key: 'tdx_code', width: 100,
      render: (t: any) => <span className="font-mono text-xs">{t}</span> }] : []),
    ...(category !== 'index' ? [{
      title: '二阶段', dataIndex: 'is_stage2', key: 'is_stage2', width: 90,
      render: (v: any) => v === true ? <Tag color="green">是</Tag>
        : v === false ? <span className="text-xs text-gray-400">否</span>
        : <span className="text-xs text-gray-300">-</span>,
    }] : []),
    ...(category !== 'etf' ? [{
      title: '禁用', key: 'disabled', width: 80,
      render: (_: any, r: any) => {
        const code = r.code || r.stock_code
        const isChanged = changedItems[code] !== undefined
        const disabled = isChanged ? changedItems[code] : (r.is_disable === 1 || r.is_disable === true)
        return <Switch size="small" checked={disabled}
          onChange={(checked) => setChangedItems(prev => ({ ...prev, [code]: checked }))} />
      },
    }] : []),
  ]

  return (
    <Modal title={state.title} open={state.open} onCancel={handleClose} width={900} footer={null} destroyOnClose>
      <div className="mb-4">
        <div className="flex items-center justify-between mb-4">
          <Space>
            <Input prefix={<SearchOutlined />} placeholder="搜索..." value={keyword}
              onChange={(e) => setKeyword(e.target.value)} onPressEnter={handleSearch} style={{ width: 200 }} size="small" />
            <Select value={filterMode} onChange={handleFilterChange} size="small" style={{ width: 100 }}
              options={[{ value: 'enabled', label: '已启用' }, { value: 'disabled', label: '已禁用' }]} />
            {category !== 'index' && (
              <Select value={stage2Filter} onChange={handleStage2Change} size="small" style={{ width: 120 }}
                options={[{ value: 'all', label: '二阶段：全部' }, { value: 'yes', label: '二阶段：是' }, { value: 'no', label: '二阶段：否' }]} />
            )}
            <Button size="small" onClick={handleSearch}>搜索</Button>
            <Button size="small" icon={<ReloadOutlined />} onClick={() => loadData(page, pageSize, keyword, filterMode, stage2Filter)} />
          </Space>
          <Space>
            {(category === 'sector' || category === 'index' || category === 'etf') && (
              <Button size="small" icon={<PlusOutlined />} onClick={() => setAddVisible(true)}>新增</Button>
            )}
            {category !== 'etf' && Object.keys(changedItems).length > 0 && (
              <Button type="primary" size="small" loading={saving} onClick={handleSave}>
                保存 ({Object.keys(changedItems).length})
              </Button>
            )}
          </Space>
        </div>

        <Table columns={columns} dataSource={rows} rowKey={(r: any) => r.code || r.stock_code} loading={loading} size="small"
          pagination={{ current: page, pageSize, total,
            onChange: (p, s) => { setPage(p); setPageSize(s); loadData(p, s, keyword, filterMode, stage2Filter) } }} />
      </div>

      {/* 新增弹窗（照上游：板块带数据源、ETF 带通达信测试） */}
      <Modal
        title={`新增${category === 'sector' ? '板块' : category === 'etf' ? 'ETF' : '指数'}`}
        open={addVisible}
        onCancel={() => { setAddVisible(false); setAddCode(''); setAddName(''); setAddSource('手动新增'); setTestResult(null) }}
        onOk={handleAdd}
        confirmLoading={addLoading}
        destroyOnClose
        width={400}
      >
        <div className="space-y-3">
          <div>
            <div className="text-sm mb-1">代码 <span className="text-red-500">*</span></div>
            <Input placeholder={category === 'sector' ? '如 885955' : category === 'etf' ? '如 159783' : '如 000300'}
              value={addCode} onChange={(e) => setAddCode(e.target.value)} />
          </div>
          <div>
            <div className="text-sm mb-1">名称 <span className="text-red-500">*</span></div>
            <Input placeholder={category === 'sector' ? '如 人工智能' : category === 'etf' ? '如 科创创业50ETF华夏' : '如 沪深300'}
              value={addName} onChange={(e) => setAddName(e.target.value)} />
          </div>
          {category === 'sector' && (
            <div>
              <div className="text-sm mb-1">数据源</div>
              <Select value={addSource} onChange={setAddSource} style={{ width: '100%' }}
                options={[
                  { value: '手动新增', label: '手动新增' },
                  { value: '通达信概念', label: '通达信概念' },
                  { value: '通达信行业', label: '通达信行业' },
                  { value: '同花顺', label: '同花顺' },
                ]} />
            </div>
          )}
          {category === 'etf' && (
            <div className="mb-2">
              <Space size="small">
                <Button size="small" loading={testing} onClick={handleTestTdx}>测试通达信获取</Button>
                <span className="text-[11px] text-gray-400">仅测试能否从通达信获取日线，不会保存</span>
              </Space>
              {testResult && (
                <div className={`mt-1 text-[11.5px] ${testResult.success ? 'text-green-600' : 'text-red-500'}`}>
                  {testResult.message}
                </div>
              )}
            </div>
          )}
        </div>
      </Modal>
    </Modal>
  )
}

// ============ 通达信服务器弹窗（照搬上游 TdxServerDialog.jsx）============
const TdxModal: React.FC<{ open: boolean; onClose: () => void; rpc: (m: string, p?: any) => Promise<any> }> = ({ open, onClose, rpc }) => {
  const [rows, setRows] = useState<any[]>([])
  const [loading, setLoading] = useState(false)
  const [adding, setAdding] = useState(false)
  const [checking, setChecking] = useState(false)
  const [host, setHost] = useState('')
  const [port, setPort] = useState<number>(7709)
  const [name, setName] = useState('')
  const [checkMap, setCheckMap] = useState<Record<string, { bars_ok: boolean; connect_ok: boolean }>>({})

  const load = useCallback(async () => {
    setLoading(true)
    try { const r = await rpc('settings:tdxList'); setRows(Array.isArray(r.data) ? r.data : []) }
    catch (e: any) { message.error(e.message || '加载失败') }
    finally { setLoading(false) }
  }, [rpc])
  useEffect(() => { if (open) load() }, [open, load])

  // 照上游 handleAdd：host 必填，新增成功提示「新增成功」
  const doAdd = async () => {
    if (!host.trim()) { message.warning('请输入服务器地址'); return }
    setAdding(true)
    try { await rpc('settings:tdxAdd', { host: host.trim(), port: Number(port) || 7709, name }); message.success('新增成功'); setHost(''); setName(''); load() }
    catch (e: any) { message.error(e.message || '新增失败') }
    finally { setAdding(false) }
  }

  const doRemove = async (r: any) => {
    try { await rpc('settings:tdxRemove', { host: r.host, port: r.port }); message.success('删除成功'); load() }
    catch (e: any) { message.error(e.message || '删除失败') }
  }

  const doSetPrimary = async (r: any) => {
    try { await rpc('settings:tdxSetPrimary', { host: r.host, port: r.port }); message.success('已设为主服务器'); load() }
    catch (e: any) { message.error(e.message || '设置失败') }
  }

  // 照上游 handleHealthCheck：结果映射到 K线状态 列
  const doHealthCheck = async () => {
    setChecking(true)
    try {
      const res = await rpc('settings:tdxHealthCheck')
      const map: Record<string, { bars_ok: boolean; connect_ok: boolean }> = {}
      for (const r of (res?.data || [])) map[`${r.host}:${r.port}`] = { bars_ok: !!r.bars_ok, connect_ok: !!r.connect_ok }
      setCheckMap(map)
      if ((res?.ok_count || 0) > 0) message.success(`健康检查完成：${res.ok_count}/${res.total} 台可拉 K 线`)
      else message.error(`健康检查完成：0/${res?.total || 0} 台可拉 K 线，数据源可能故障`)
    } catch (e: any) { message.error(e.message || '健康检查失败') }
    finally { setChecking(false) }
  }

  const columns = [
    { title: '服务器', dataIndex: 'host',
      render: (h: any, r: any) => (
        <span>{r.is_primary ? <Tag color="gold" className="mr-1">主</Tag> : null}{h}</span>
      ) },
    { title: '端口', dataIndex: 'port', width: 80 },
    { title: '备注', dataIndex: 'name', width: 110, render: (v: any) => v || '-' },
    { title: 'K线状态', width: 110,
      render: (_: any, r: any) => {
        const c = checkMap[`${r.host}:${r.port}`]
        if (!c) return <span className="text-gray-400">-</span>
        if (c.bars_ok) return <Tag color="green">可拉K线</Tag>
        if (c.connect_ok) return <Tag color="orange">仅连接</Tag>
        return <Tag color="red">连接失败</Tag>
      } },
    { title: '操作', width: 160, render: (_: any, r: any) => (
      <Space size={4}>
        {!r.is_primary && <Button size="small" onClick={() => doSetPrimary(r)}>设为主</Button>}
        <Popconfirm title="删除该服务器？" okText="删除" cancelText="取消" onConfirm={() => doRemove(r)}>
          <Button size="small" danger icon={<DeleteOutlined />}>删除</Button>
        </Popconfirm>
      </Space>
    ) },
  ]

  return (
    <Modal open={open} onCancel={onClose} footer={null} title="通达信行情服务器" width={680}>
      <Alert type="info" showIcon className="mb-3" message="如何获取新的服务器 IP"
        description={
          <span>
            在任务管理器找到通达信 <code>tdxw.exe</code> 进程 PID，执行{' '}
            <code>netstat -ano | findstr "PID"</code>，看到 <code>7709</code>{' '}
            端口（ESTABLISHED）对应的远端 IP 即是新的服务器 IP。
          </span>
        } />
      <div className="flex gap-2 mb-3">
        <Input placeholder="IP/域名，如 39.108.166.99" value={host}
          onChange={(e) => setHost(e.target.value)} onPressEnter={doAdd} style={{ flex: 2 }} />
        <InputNumber placeholder="端口" value={port} onChange={(v) => setPort(v || 7709)} min={1} max={65535} style={{ width: 100 }} />
        <Input placeholder="备注（可选）" value={name} onChange={(e) => setName(e.target.value)} onPressEnter={doAdd} style={{ flex: 1 }} />
        <Button type="primary" icon={<PlusOutlined />} loading={adding} onClick={doAdd}>新增</Button>
      </div>

      <Table size="small" rowKey={(r: any) => `${r.host}:${r.port}`} loading={loading}
        dataSource={rows} pagination={false} columns={columns} />

      <div className="flex items-center justify-between mt-2">
        <span className="text-xs text-gray-500">
          共 {rows.length} 台服务器，增删后立即生效（pytdx 服务器列表已实时刷新）
        </span>
        <div className="flex gap-2">
          <Button size="small" icon={<ThunderboltOutlined />} loading={checking} onClick={doHealthCheck}>健康检查</Button>
          <Button size="small" icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>
        </div>
      </div>
    </Modal>
  )
}

// ============ 语录管理（照搬上游 QuoteManager 语义）============
const TAG_COLORS: Record<string, string> = { 名言: 'blue', 策略: 'green', 其他: 'default' }
const QUOTE_TAGS = ['名言', '策略', '其他']

const QuoteManager: React.FC<{ rpc: (m: string, p?: any) => Promise<any> }> = ({ rpc }) => {
  const [quotes, setQuotes] = useState<any[]>([])
  const [loading, setLoading] = useState(false)
  const [newText, setNewText] = useState('')
  const [newTag, setNewTag] = useState('名言')
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editingText, setEditingText] = useState('')
  const [editingTag, setEditingTag] = useState('名言')

  const load = useCallback(async () => {
    setLoading(true)
    try { const r = await rpc('settings:quotesList'); setQuotes(Array.isArray(r.data) ? r.data : []) }
    catch { /* 静默 */ } finally { setLoading(false) }
  }, [rpc])
  useEffect(() => { load() }, [load])

  const doAdd = async () => {
    if (!newText.trim()) return message.warning('请先输入语录内容')
    try { const r = await rpc('settings:quotesAdd', { text: newText.trim(), tag: newTag }); setQuotes(r.data); setNewText(''); message.success('语录已添加') }
    catch (e: any) { message.error(e.message || '添加失败') }
  }
  const doSave = async (id: string) => {
    try { const r = await rpc('settings:quotesUpdate', { quote_id: id, text: editingText, tag: editingTag }); setQuotes(r.data); setEditingId(null); message.success('已保存') }
    catch (e: any) { message.error(e.message || '保存失败') }
  }
  const doDelete = async (id: string) => {
    try { const r = await rpc('settings:quotesDelete', { quote_id: id }); setQuotes(r.data); message.success('已删除') }
    catch (e: any) { message.error(e.message || '删除失败') }
  }

  return (
    <Card className="rounded-2xl shadow-sm border-gray-100">
      <div className="flex gap-2 mb-4">
        <Input.TextArea rows={2} maxLength={150} value={newText} onChange={e => setNewText(e.target.value)} placeholder="输入新语录（最多 150 字）" />
        <Space direction="vertical">
          <Select value={newTag} onChange={setNewTag} style={{ width: 100 }} options={QUOTE_TAGS.map(t => ({ value: t, label: t }))} />
          <Button type="primary" icon={<PlusOutlined />} onClick={doAdd}>添加</Button>
        </Space>
      </div>
      {loading ? <div className="py-6 text-center"><Spin /></div> : quotes.length === 0 ? <Empty description="暂无语录" /> : (
        <div className="space-y-2">
          {quotes.map(q => (
            <div key={q.id} className="flex items-center gap-2 p-2 border rounded-lg">
              <Tag color={TAG_COLORS[q.tag] || 'default'}>{q.tag}</Tag>
              {editingId === q.id ? (
                <>
                  <Input.TextArea rows={1} maxLength={150} value={editingText} onChange={e => setEditingText(e.target.value)} />
                  <Select value={editingTag} onChange={setEditingTag} style={{ width: 90 }} options={QUOTE_TAGS.map(t => ({ value: t, label: t }))} />
                  <Button size="small" icon={<CheckOutlined />} onClick={() => doSave(q.id)} />
                  <Button size="small" icon={<CloseOutlined />} onClick={() => setEditingId(null)} />
                </>
              ) : (
                <>
                  <Text className="flex-1">{q.text}</Text>
                  <Text type="secondary" className="text-xs">{q.created_at}</Text>
                  <Button size="small" type="link" icon={<EditOutlined />} onClick={() => { setEditingId(q.id); setEditingText(q.text); setEditingTag(q.tag) }} />
                  <Popconfirm title="删除该语录?" onConfirm={() => doDelete(q.id)}>
                    <Button size="small" type="link" danger icon={<DeleteOutlined />} />
                  </Popconfirm>
                </>
              )}
            </div>
          ))}
        </div>
      )}
    </Card>
  )
}

export default SettingsPage
