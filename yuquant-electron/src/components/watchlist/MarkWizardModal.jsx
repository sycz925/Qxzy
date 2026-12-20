import { useMemo, useState } from 'react'
import { Alert, Button, Input, Modal, Space, Steps, Table, Tag, Typography, message } from 'antd'
import { CopyOutlined, ImportOutlined } from '@ant-design/icons'
import { useQueryClient } from '../../hooks/useQuery'
import { watchlistApi } from '../../api/watchlistApi'
import { buildMarkPrompt, parseMarkJson, MARK_MAX_LEN } from './markPrompt'

const { TextArea } = Input

/**
 * 标记助手（对标「新增产业地图」的两步向导）：
 * 第 1 步复制提示词 → 去 DeepSeek 生成 JSON；第 2 步粘贴 JSON → 批量写入标记。
 */
export default function MarkWizardModal({ open, onClose, items = [] }) {
  const [step, setStep] = useState(0)
  const [importText, setImportText] = useState('')
  const [importing, setImporting] = useState(false)
  const queryClient = useQueryClient()

  const unmarked = useMemo(() => items.filter((i) => !(i.mark || '').trim()), [items])
  const prompt = useMemo(() => buildMarkPrompt(unmarked), [unmarked])
  const byCode = useMemo(() => new Map(items.map((i) => [i.code, i])), [items])

  const parsed = useMemo(() => {
    const rows = parseMarkJson(importText)
    return rows
      .map((r) => {
        const code = String(r?.code ?? r?.股票代码 ?? '').trim()
        const mark = String(r?.mark ?? r?.标记 ?? '').trim()
        const hit = byCode.get(code)
        return {
          key: `${code}-${mark}`,
          code,
          name: hit?.name || r?.name || '-',
          mark: mark.slice(0, MARK_MAX_LEN),
          tooLong: mark.length > MARK_MAX_LEN,
          exists: !!hit,
          current: hit?.mark || '',
        }
      })
      .filter((r) => r.code || r.mark)
  }, [importText, byCode])

  const validRows = parsed.filter((r) => r.exists && r.mark)

  const close = () => {
    setStep(0)
    setImportText('')
    onClose?.()
  }

  const copyAndNext = async () => {
    try {
      await navigator.clipboard.writeText(prompt)
      message.success('提示词已复制，去 DeepSeek 生成后回来粘贴 JSON')
    } catch (e) {
      message.warning('复制失败，请手动全选复制')
    }
    setStep(1)
  }

  const handleImport = async () => {
    if (!validRows.length) {
      message.warning('没有可导入的有效标记')
      return
    }
    setImporting(true)
    try {
      const res = await watchlistApi.batchSetMarks(
        validRows.map((r) => ({ code: r.code, mark: r.mark })),
      )
      const updated = res?.data?.updated ?? validRows.length
      const skipped = res?.data?.skipped || []
      message.success(`已为 ${updated} 只标的写入标记${skipped.length ? `，跳过 ${skipped.length} 条` : ''}`)
      queryClient.invalidateQueries({ queryKey: ['watchlist'] })
      close()
    } catch (e) {
      message.error(e?.response?.data?.detail || '导入失败')
    } finally {
      setImporting(false)
    }
  }

  const previewColumns = [
    { title: '代码', dataIndex: 'code', width: 90 },
    { title: '名称', dataIndex: 'name', width: 120 },
    {
      title: '新标记',
      dataIndex: 'mark',
      width: 180,
      render: (v, r) => (v ? <Tag color={r.tooLong ? 'orange' : 'blue'}>{v}</Tag> : <span className="text-gray-400">空</span>),
    },
    {
      title: '原标记',
      dataIndex: 'current',
      width: 150,
      render: (v) => (v ? <span className="text-gray-500">{v}</span> : <span className="text-gray-300">-</span>),
    },
    {
      title: '状态',
      key: 'status',
      width: 110,
      render: (_, r) => {
        if (!r.exists) return <Tag color="red">不在关注列表</Tag>
        if (!r.mark) return <Tag>跳过</Tag>
        if (r.tooLong) return <Tag color="orange">超 12 字已截断</Tag>
        return <Tag color="green">可导入</Tag>
      },
    },
  ]

  return (
    <Modal
      title="批量标记助手"
      open={open}
      onCancel={close}
      footer={null}
      width={900}
      destroyOnHidden
    >
      <Steps
        size="small"
        current={step}
        className="mb-4"
        items={[{ title: '复制提示词' }, { title: '导入 JSON' }]}
      />

      {step === 0 && (
        <div>
          <Alert
            type="info"
            showIcon
            title={`把下面这段发给 DeepSeek，让它为 ${unmarked.length} 只未标记标的生成标记`}
            description="规则已写进提示词：≤12 字、「概念名-短词」、同概念统一前缀（按标记排序时同概念会聚在一起）。"
            className="mb-3"
          />
          {unmarked.length === 0 ? (
            <Alert type="success" showIcon title="所有标的都已标记，无需再生成" />
          ) : (
            <Typography.Paragraph copyable={{ text: prompt, tooltips: ['复制', '已复制'] }} className="mb-2 text-xs text-gray-500">
              提示词全文（{prompt.length} 字，也可点右侧图标直接复制）
            </Typography.Paragraph>
          )}
          <TextArea value={prompt} readOnly autoSize={{ minRows: 12, maxRows: 20 }} className="font-mono text-xs" />
          <Space className="mt-3">
            <Button type="primary" icon={<CopyOutlined />} onClick={copyAndNext} disabled={!unmarked.length}>
              复制文案并下一步
            </Button>
            <Button onClick={close}>取消</Button>
          </Space>
        </div>
      )}

      {step === 1 && (
        <div>
          <Alert
            type="info"
            showIcon
            title="粘贴 DeepSeek 返回的 JSON（数组或 {items:[...]} 都认，带 ``` 围栏也没关系）"
            className="mb-3"
          />
          <TextArea
            value={importText}
            onChange={(e) => setImportText(e.target.value)}
            placeholder={'[{"code":"688795","name":"摩尔线程","mark":"AI芯片-算力龙头"}]'}
            autoSize={{ minRows: 8, maxRows: 16 }}
            className="font-mono text-xs"
          />
          {parsed.length > 0 && (
            <>
              <div className="mt-3 mb-1 text-xs text-gray-500">
                解析到 {parsed.length} 条，可导入 {validRows.length} 条
              </div>
              <Table
                size="small"
                columns={previewColumns}
                dataSource={parsed}
                pagination={false}
                scroll={{ y: 240 }}
              />
            </>
          )}
          <Space className="mt-4">
            <Button onClick={() => setStep(0)}>上一步</Button>
            <Button onClick={close}>取消</Button>
            <Button
              type="primary"
              icon={<ImportOutlined />}
              loading={importing}
              disabled={!validRows.length}
              onClick={handleImport}
            >
              导入 {validRows.length} 条标记
            </Button>
          </Space>
        </div>
      )}
    </Modal>
  )
}
