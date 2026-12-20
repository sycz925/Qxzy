import React, { useEffect, useState } from 'react'
import { Modal, Button, Input, Alert, Tag, Space, Typography, message } from 'antd'
import { CheckCircleOutlined, ReloadOutlined } from '@ant-design/icons'
import { factorApi } from '../../api'

const { Text } = Typography

const SOURCE_LABEL = {
  config: '设置页 Token',
  env: '.env 配置',
  auto: '自动（每日）',
}

/**
 * 乐咕乐股 Token 配置弹窗：查看配置状态 / 输入测试 / 保存 / 清除
 * 读取顺序：设置页配置 → .env LEGULEGU_TOKEN → 当天自动生成（与 akshare 一致）
 */
export default function LeguleguTokenDialog({ open, onClose, onSaved }) {
  const [status, setStatus] = useState({ configured: false, source: '', token_masked: '' })
  const [loading, setLoading] = useState(false)
  const [token, setToken] = useState('')
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [testResult, setTestResult] = useState(null)

  const load = async () => {
    setLoading(true)
    try {
      const res = await factorApi.getLeguleguToken()
      if (res?.success) setStatus(res)
      else message.error(res?.message || '加载配置失败')
    } catch (e) {
      message.error(e?.response?.data?.detail || '加载配置失败')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (open) {
      setToken('')
      setTestResult(null)
      load()
    }
  }, [open])

  const handleTest = async () => {
    setTesting(true)
    setTestResult(null)
    try {
      const res = await factorApi.testLeguleguToken(token.trim() || null)
      setTestResult(res)
    } catch (e) {
      setTestResult({ success: false, valid: false, message: e?.response?.data?.detail || '测试失败' })
    } finally {
      setTesting(false)
    }
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      const res = await factorApi.saveLeguleguToken(token.trim())
      if (res?.success) {
        message.success(res.message || '已保存')
        setStatus(res)
        setToken('')
        setTestResult(null)
        if (onSaved) onSaved(res)
      } else {
        message.error(res?.message || '保存失败')
      }
    } catch (e) {
      message.error(e?.response?.data?.detail || '保存失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title="乐咕乐股 Token 配置"
      footer={[
        <Button key="test" onClick={handleTest} loading={testing} icon={<CheckCircleOutlined />}>
          测试 Token
        </Button>,
        <Button key="save" type="primary" onClick={handleSave} loading={saving}>
          保存
        </Button>,
        <Button key="close" onClick={onClose}>关闭</Button>,
      ]}
      width={560}
    >
      <Space direction="vertical" size="middle" className="w-full">
        <Alert
          type="info"
          showIcon
          message="用途：更新指数 PE_TTM（主要大盘指数涨跌幅页面）"
          description="保存后优先使用设置页的 Token；未保存则使用 .env 的 LEGULEGU_TOKEN；两者都没有时自动使用按当天日期生成的 Token（每天变化，与 akshare 一致）。"
        />

        <div className="rounded-lg border border-gray-200 p-3">
          <Space className="flex-wrap">
            <Text strong>当前来源：</Text>
            <Tag color={status.source === 'config' ? 'green' : status.source === 'env' ? 'blue' : 'default'}>
              {SOURCE_LABEL[status.source] || '未加载'}
            </Tag>
            {status.token_masked && (
              <Text code className="text-xs">{status.token_masked}</Text>
            )}
            {!loading && (
              <Button size="small" type="text" icon={<ReloadOutlined />} onClick={load}>
                刷新
              </Button>
            )}
          </Space>
        </div>

        <div>
          <Text className="text-sm block mb-1">输入 Token</Text>
          <Input.Password
            value={token}
            onChange={(e) => { setToken(e.target.value); setTestResult(null) }}
            placeholder="粘贴乐咕乐股（legulegu.com）token；留空测试/保存则使用当前已保存或自动 Token"
            allowClear
          />
          <Text type="secondary" className="text-xs block mt-1">
            测试按钮会验证输入框里的 Token（留空则验证当前生效的 Token）；保存留空表示清除设置页 Token。
          </Text>
        </div>

        {testResult && (
          <Alert
            type={testResult.valid ? 'success' : 'error'}
            showIcon
            message={testResult.valid ? 'Token 有效' : 'Token 无效'}
            description={testResult.message || ''}
          />
        )}
      </Space>
    </Modal>
  )
}
