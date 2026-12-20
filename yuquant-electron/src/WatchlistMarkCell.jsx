import { useState } from 'react'
import { Button, Input, Tag, Tooltip, message } from 'antd'
import { EditOutlined } from '@ant-design/icons'
import { useQueryClient } from './hooks/useQuery'
import { watchlistApi } from './api/watchlistApi'

export const MARK_MAX_LEN = 12

/**
 * 重点关注列表的「标记」单元格：点一下就能改，回车/失焦保存，清空即删除标记。
 * 长度上限 12 字（后端 pydantic + 接口双重校验，这里只是提前挡住）。
 */
export default function WatchlistMarkCell({ code, mark }) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(mark || '')
  const [saving, setSaving] = useState(false)
  const queryClient = useQueryClient()

  const startEdit = () => {
    setDraft(mark || '')
    setEditing(true)
  }

  const save = async () => {
    if (saving) return
    const value = (draft || '').trim().slice(0, MARK_MAX_LEN)
    if (value === (mark || '')) {
      setEditing(false)
      return
    }
    setSaving(true)
    try {
      await watchlistApi.setMark(code, value)
      queryClient.invalidateQueries({ queryKey: ['watchlist'] })
      setEditing(false)
    } catch (e) {
      message.error(e?.response?.data?.detail || '保存标记失败')
    } finally {
      setSaving(false)
    }
  }

  if (editing) {
    return (
      <Input
        size="small"
        autoFocus
        allowClear
        maxLength={MARK_MAX_LEN}
        showCount
        value={draft}
        disabled={saving}
        placeholder={`最多 ${MARK_MAX_LEN} 字`}
        onChange={(e) => setDraft(e.target.value)}
        onPressEnter={save}
        onBlur={save}
      />
    )
  }

  if (!mark) {
    return (
      <Button
        type="link"
        size="small"
        className="px-0 text-xs"
        style={{ color: '#9ca3af' }}
        icon={<EditOutlined />}
        onClick={startEdit}
      >
        添加标记
      </Button>
    )
  }

  return (
    <Tooltip title="点击修改标记（清空即删除）">
      <Tag color="orange" className="cursor-pointer m-0" onClick={startEdit}>
        {mark}
      </Tag>
    </Tooltip>
  )
}
