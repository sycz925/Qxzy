/**
 * 照搬上游 app/client/src/hooks/useListQueryState.js（tag 1.0.0 @ 4625565）
 * 列表页「状态回到原处」：分页/排序/筛选放 URL，从详情页返回时保持；换筛选回到第 1 页；滚动位置恢复。
 */
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { getAppScrollEl } from '../utils/appScroll'

export const PAGE_SIZE_OPTIONS = [20, 50, 100, 200]

function readInt(params: URLSearchParams, key: string, fallback: number): number {
  const raw = params.get(key)
  if (!raw) return fallback
  const n = parseInt(raw, 10)
  return Number.isFinite(n) && n > 0 ? n : fallback
}

export function useListQueryState({ defaultPageSize = 50 }: { defaultPageSize?: number } = {}) {
  const [searchParams, setSearchParams] = useSearchParams()

  const page = readInt(searchParams, 'page', 1)
  const pageSize = readInt(searchParams, 'pageSize', defaultPageSize)
  const sortBy = searchParams.get('sortBy') || null
  const sortOrder = searchParams.get('sortOrder') || 'desc'

  const setParam = useCallback((key: string, value: string | null | undefined,
                                { resetPage = false }: { resetPage?: boolean } = {}) => {
    setSearchParams(prev => {
      const next = new URLSearchParams(prev)
      if (value === null || value === undefined || value === '') {
        next.delete(key)
      } else {
        next.set(key, value)
      }
      if (resetPage) next.delete('page')
      return next
    }, { replace: true })
  }, [setSearchParams])

  const onTableChange = useCallback((pg: any, _filters: any, sorter: any) => {
    const currentSorterField = sortBy || null
    const currentOrder = sortBy ? (sortOrder === 'asc' ? 'ascend' : 'descend') : null
    const sortChanged =
      (sorter?.field || null) !== currentSorterField || (sorter?.order || null) !== currentOrder

    setSearchParams(prev => {
      const next = new URLSearchParams(prev)
      const prevSize = readInt(prev, 'pageSize', defaultPageSize)
      const nextSize = pg?.pageSize || prevSize
      if (sortChanged) {
        if (sorter?.field) {
          next.set('sortBy', sorter.field as string)
          next.set('sortOrder', sorter.order === 'ascend' ? 'asc' : 'desc')
        } else {
          next.delete('sortBy')
          next.delete('sortOrder')
        }
        next.delete('page')
      } else if (nextSize !== prevSize) {
        next.set('pageSize', String(nextSize))
        next.delete('page')
      } else if (pg?.current) {
        if (pg.current > 1) next.set('page', String(pg.current))
        else next.delete('page')
      }
      return next
    }, { replace: true })
  }, [sortBy, sortOrder, defaultPageSize, setSearchParams])

  const pagination = useMemo(() => ({
    current: page,
    pageSize,
    showSizeChanger: true,
    pageSizeOptions: PAGE_SIZE_OPTIONS,
  }), [page, pageSize])

  return { searchParams, setSearchParams, page, pageSize, sortBy, sortOrder, setParam, onTableChange, pagination }
}

const SCROLL_PREFIX = 'list-scroll:'

export function useScrollRestore(key: string, ready = true) {
  const [restoring, setRestoring] = useState(true)

  useEffect(() => {
    setRestoring(true)
    if (!ready) return undefined
    let saved = 0
    try {
      saved = Number(sessionStorage.getItem(SCROLL_PREFIX + key) || 0)
    } catch {
      saved = 0
    }
    // 滚动发生在主内容区容器（#app-main-scroll）内，window 本身不再滚动
    const scroller = getAppScrollEl()
    if (!saved || !Number.isFinite(saved) || !scroller) {
      setRestoring(false)
      return undefined
    }
    let frames = 0
    let cancelled = false
    const tick = () => {
      if (cancelled) return
      const enough = scroller.scrollHeight >= saved + scroller.clientHeight - 4
      if (enough || frames > 90) {
        scroller.scrollTo(0, saved)
        setRestoring(false)
        return
      }
      frames += 1
      requestAnimationFrame(tick)
    }
    requestAnimationFrame(tick)
    return () => { cancelled = true }
  }, [key, ready])

  useEffect(() => {
    if (restoring) return undefined
    const scroller = getAppScrollEl()
    if (!scroller) return undefined
    let raf = 0
    let lastY = scroller.scrollTop
    const write = (y: number) => {
      try { sessionStorage.setItem(SCROLL_PREFIX + key, String(y)) } catch { /* 忽略 */ }
    }
    const onScroll = () => {
      lastY = scroller.scrollTop
      if (raf) return
      raf = requestAnimationFrame(() => { raf = 0; write(lastY) })
    }
    scroller.addEventListener('scroll', onScroll, { passive: true })
    return () => {
      scroller.removeEventListener('scroll', onScroll)
      if (raf) cancelAnimationFrame(raf)
      write(lastY)
    }
  }, [key, restoring])
}
