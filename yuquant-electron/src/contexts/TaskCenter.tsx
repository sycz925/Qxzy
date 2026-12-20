/**
 * 全局任务中心（照搬 YuQuant app/client/src/contexts/TaskCenter.jsx，tag 1.0.0）
 *
 * 任务生命周期与页面无关：单一全局轮询（2s），切页面/刷新后自动接管仍在执行的任务
 * （task:getRunning）。进行中的进度由顶栏 TaskIndicator（可折叠）展示，antd notification
 * 仅用于任务结束（完成/失败/失效）的短暂结果提示，不再全程悬浮重复展示进度。
 */
import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { notification } from 'antd'
import { usePython } from '../hooks/useElectronAPI'

const TaskCenterContext = createContext<any>(null)
const POLL_INTERVAL = 2000
const ACTIVE_STATUS = new Set(['pending', 'running', 'idle'])

interface TaskMeta {
  title?: string
  kind?: string
  message?: string
  onDone?: (s: any) => void
  onFailed?: (s: any) => void
  onProgress?: (s: any) => void
}

export function TaskCenterProvider({ children }: { children: React.ReactNode }) {
  const { call } = usePython()
  const [tasks, setTasks] = useState<Record<string, any>>({})
  const tasksRef = useRef(tasks)
  const callbacksRef = useRef<Record<string, TaskMeta>>({})
  useEffect(() => { tasksRef.current = tasks }, [tasks])

  const callRef = useRef(call)
  callRef.current = call

  const titleOf = useCallback((id: string, fallback?: string) =>
    callbacksRef.current[id]?.title || fallback || '任务', [])

  const invoke = useCallback((id: string, name: keyof TaskMeta, payload: any) => {
    const fn = callbacksRef.current[id]?.[name]
    if (typeof fn === 'function') {
      try { (fn as any)(payload) } catch (e) { console.error('[TaskCenter] 回调异常', name, e) }
    }
  }, [])

  const dropTask = useCallback((id: string, delay = 0) => {
    const remove = () => setTasks(prev => {
      if (!prev[id]) return prev
      const next = { ...prev }; delete next[id]; return next
    })
    if (delay > 0) setTimeout(remove, delay)
    else remove()
    setTimeout(() => { delete callbacksRef.current[id] }, 1500)
  }, [])

  const startTask = useCallback((taskId: string, meta: TaskMeta = {}) => {
    if (!taskId) return
    callbacksRef.current[taskId] = { ...callbacksRef.current[taskId], ...meta }
    setTasks(prev => ({
      ...prev,
      [taskId]: {
        task_id: taskId, status: 'running',
        name: meta.title || '', kind: meta.kind || '',
        message: meta.message || '正在准备...',
        current_step: 0, steps: [],
      },
    }))
  }, [])

  const pollOne = useCallback(async (taskId: string) => {
    let status: any
    try { status = await callRef.current('task:getStatus', { task_id: taskId }) }
    catch { return }
    const title = titleOf(taskId, tasksRef.current[taskId]?.name)

    if (!status || status.status === 'not_found') {
      notification.warning({ key: taskId, message: `${title}已失效`,
        description: '后端任务不存在（可能服务已重启）', duration: 4, closable: true })
      dropTask(taskId, 1200)
      return
    }
    if (status.status === 'failed') {
      notification.error({ key: taskId, message: `${title}失败`,
        description: status.error || status.message || '未知错误', duration: 0, closable: true })
      invoke(taskId, 'onFailed', status)
      dropTask(taskId, 0)
      return
    }
    if (status.status === 'completed') {
      notification.success({ key: taskId, message: `${title}完成`,
        description: status.message || '', duration: 6, closable: true })
      invoke(taskId, 'onDone', status)
      dropTask(taskId, 0)
      return
    }
    // running / pending：进度由顶栏 TaskIndicator（可折叠）展示，不再全程悬浮通知
    invoke(taskId, 'onProgress', status)
    setTasks(prev => (prev[taskId] ? {
      ...prev, [taskId]: {
        ...prev[taskId], ...status,
        name: prev[taskId].name || status.name || '',
        kind: prev[taskId].kind || '',
      },
    } : prev))
  }, [dropTask, invoke, titleOf])

  // 单一全局轮询
  useEffect(() => {
    const timer = setInterval(() => {
      Object.values(tasksRef.current)
        .filter((t: any) => ACTIVE_STATUS.has(t.status))
        .forEach((t: any) => { pollOne(t.task_id) })
    }, POLL_INTERVAL)
    return () => clearInterval(timer)
  }, [pollOne])

  // 挂载时接管后端仍在运行的任务（刷新/切页面续进度）
  useEffect(() => {
    let cancelled = false
    ;(async () => {
      try {
        const res = await callRef.current('task:getRunning', {})
        const list = res?.data || []
        if (cancelled || !list.length) return
        const seeded: Record<string, any> = {}
        list.forEach((t: any) => {
          if (!t?.task_id) return
          seeded[t.task_id] = t
        })
        if (Object.keys(seeded).length) setTasks(prev => ({ ...seeded, ...prev }))
      } catch { /* 后端不可用时静默 */ }
    })()
    return () => { cancelled = true }
  }, [])

  const activeTasks = useMemo(
    () => Object.values(tasks).filter((t: any) => ACTIVE_STATUS.has(t.status)), [tasks])

  return (
    <TaskCenterContext.Provider value={{ tasks, activeTasks, startTask }}>{children}</TaskCenterContext.Provider>
  )
}

export function useTaskCenter() {
  const ctx = useContext(TaskCenterContext)
  if (!ctx) throw new Error('useTaskCenter 必须在 TaskCenterProvider 内使用')
  return ctx
}
