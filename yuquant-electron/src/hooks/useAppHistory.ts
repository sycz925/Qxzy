/**
 * 标题栏「后退 / 前进」状态（桌面端适配）。
 *
 * Electron 窗口没有浏览器的前进/后退按钮，改由应用标题栏提供。
 * react-router 会把当前历史下标写进 window.history.state.idx：
 *   - idx > 0                → 可以后退
 *   - idx < 本次会话最大 idx → 可以前进（后退之后还没被新的 push 截断）
 * 新的 PUSH 会截断前进历史，此时把最大下标重置为当前下标。
 * 快捷键：macOS 用 ⌘[ / ⌘]，其它平台用 Alt+← / Alt+→（与浏览器一致）。
 */
import { useCallback, useEffect, useState } from 'react'
import { useLocation, useNavigate, useNavigationType } from 'react-router-dom'

export const IS_MAC = typeof navigator !== 'undefined' && /Mac/i.test(navigator.platform)

let maxIdx = 0

function currentIdx(): number {
  const state = window.history.state as { idx?: number } | null
  return state && typeof state.idx === 'number' ? state.idx : 0
}

export function useAppHistory() {
  const navigate = useNavigate()
  const location = useLocation()
  const navigationType = useNavigationType()
  const [idx, setIdx] = useState(0)

  useEffect(() => {
    const cur = currentIdx()
    maxIdx = navigationType === 'PUSH' ? cur : Math.max(maxIdx, cur)
    setIdx(cur)
  }, [location.key, navigationType])

  const goBack = useCallback(() => {
    if (currentIdx() > 0) navigate(-1)
  }, [navigate])

  const goForward = useCallback(() => {
    if (currentIdx() < maxIdx) navigate(1)
  }, [navigate])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented) return
      const back = IS_MAC ? event.metaKey && event.key === '[' : event.altKey && event.key === 'ArrowLeft'
      const forward = IS_MAC ? event.metaKey && event.key === ']' : event.altKey && event.key === 'ArrowRight'
      if (!back && !forward) return
      const target = event.target as HTMLElement | null
      const tag = target?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || target?.isContentEditable) return
      event.preventDefault()
      if (back) goBack()
      else goForward()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [goBack, goForward])

  return {
    canGoBack: idx > 0,
    canGoForward: idx < maxIdx,
    goBack,
    goForward,
  }
}
