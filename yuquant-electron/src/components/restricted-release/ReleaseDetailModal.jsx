import { useState, useEffect, useMemo } from 'react'
import { Modal, Table, Select, Spin, Empty, Tag } from 'antd'
import { restrictedReleaseApi } from '../../api/restrictedReleaseApi'

/**
 * 「解禁类型」是东方财富的多值字段，常见「首发原股东限售股份,首发战略配售股份」这种组合，
 * 也有「其他类型」「追加承诺限售股份上市流通」「公开发行原股东限售股份」等。
 * 早期这里写死 5 个类型做精确匹配，导致组合类型和列表外类型被整条过滤掉：
 * 2026-12 少了 69 条 / 3468 亿（占当月 78%），摩尔线程(688795)、交通银行(601328) 都在被丢的里面。
 * 现在按「拆开后的原子类型」筛选，并在表里逐个小标签展示。
 */
const splitTypes = (value) =>
  String(value || '')
    .split(/[,，、;；]/)
    .map((t) => t.trim())
    .filter(Boolean)

export default function ReleaseDetailModal({ visible, year, month, onClose }) {
  const [loading, setLoading] = useState(false)
  const [stocks, setStocks] = useState([])
  const [selectedTypes, setSelectedTypes] = useState([])

  const loadData = async () => {
    if (!year || !month) return

    setLoading(true)
    try {
      const data = await restrictedReleaseApi.getDetail(year, month)
      setStocks(data.stocks || [])
    } catch (err) {
      console.error('加载详情失败:', err)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (visible) {
      loadData()
    }
  }, [visible, year, month])

  // 筛选项由「本月实际出现的原子类型」动态生成（带条数），默认全选
  const typeOptions = useMemo(() => {
    const counter = new Map()
    stocks.forEach((s) => {
      splitTypes(s.release_type).forEach((t) => counter.set(t, (counter.get(t) || 0) + 1))
    })
    return [...counter.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([t, n]) => ({ label: `${t}（${n}）`, value: t }))
  }, [stocks])

  useEffect(() => {
    setSelectedTypes(typeOptions.map((o) => o.value))
  }, [typeOptions])

  const filteredStocks = useMemo(() => {
    if (!selectedTypes.length) return stocks
    return stocks.filter((s) => {
      const tags = splitTypes(s.release_type)
      return tags.length === 0 || tags.some((t) => selectedTypes.includes(t))
    })
  }, [stocks, selectedTypes])

  const columns = [
    { title: '代码', dataIndex: 'stock_code', width: 80 },
    { title: '名称', dataIndex: 'stock_name', width: 100 },
    {
      title: '现价',
      dataIndex: 'close_price',
      width: 80,
      render: (v) => (v ? `¥${v.toFixed(2)}` : '---'),
    },
    {
      title: '解禁成本',
      dataIndex: 'close_price',
      width: 80,
      render: (v) => (v ? `¥${v.toFixed(2)}` : '---'),
    },
    {
      title: '解禁比例',
      dataIndex: 'float_ratio',
      width: 90,
      render: (v) => (v ? `${(v * 100).toFixed(2)}%` : '---'),
    },
    {
      title: '解禁股数(万)',
      dataIndex: 'release_shares',
      width: 110,
      render: (v) => (v ? v.toFixed(2) : '---'),
    },
    {
      title: '解禁金额(亿)',
      dataIndex: 'release_market_value',
      width: 110,
      sorter: (a, b) => (a.release_market_value || 0) - (b.release_market_value || 0),
      defaultSortOrder: 'descend',
      render: (v) => (v ? v.toFixed(2) : '---'),
    },
    {
      title: '解禁类型',
      dataIndex: 'release_type',
      width: 200,
      render: (v) => (
        <>
          {splitTypes(v).map((t) => (
            <Tag key={t} className="mr-1 mb-1" color="blue">
              {t}
            </Tag>
          ))}
        </>
      ),
    },
    {
      title: '解禁日期',
      dataIndex: 'release_date',
      width: 110,
      sorter: (a, b) => String(a.release_date || '').localeCompare(String(b.release_date || '')),
      render: (v) => v || '---',
    },
  ]

  return (
    <Modal
      title={`${year}年${month}月 限售股解禁详情`}
      open={visible}
      onCancel={onClose}
      footer={null}
      width={1000}
      styles={{ body: { maxHeight: '60vh', overflowY: 'auto' } }}
    >
      <div className="mb-4 p-3 bg-gray-50 rounded flex items-center flex-wrap gap-2">
        <span className="font-medium">解禁类型筛选：</span>
        <Select
          mode="multiple"
          allowClear
          showSearch
          optionFilterProp="label"
          options={typeOptions}
          value={selectedTypes}
          onChange={setSelectedTypes}
          placeholder="不选＝全部类型"
          style={{ minWidth: 520, maxWidth: 760 }}
          maxTagCount="responsive"
          listHeight={320}
        />
        <span className="text-xs text-gray-400">共 {filteredStocks.length}/{stocks.length} 条</span>
      </div>

      <Spin spinning={loading}>
        {filteredStocks.length > 0 ? (
          <Table
            dataSource={filteredStocks}
            columns={columns}
            rowKey={(r) => `${r.stock_code}-${r.release_date}-${r.release_type}`}
            size="small"
            pagination={{ defaultPageSize: 20, showTotal: (t) => `共 ${t} 条` }}
            scroll={{ x: 900 }}
          />
        ) : (
          <Empty description="暂无数据" />
        )}
      </Spin>
    </Modal>
  )
}
