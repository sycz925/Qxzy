/**
 * useQuery —— 最小 @tanstack/react-query 语义适配（桌面端未引入 react-query 依赖）
 *
 * 上游页面（StockPage/SectorPage/StrongSectorPage/StrongStockPage/SectorDetail 等）使用
 * `useQuery({ queryKey, queryFn, staleTime })` 获取数据。桌面端进程没有 react-query，
 * 这里提供等价的请求生命周期：
 *   - queryKey 序列化变化时重新执行 queryFn；
 *   - 返回 { data, isFetching, error }，data 在未完成前保留上一次结果（与 react-query 一致）；
 *   - queryFn 抛错时记录 error（上游 WeeklyReviewPanel 等页面读取 error.response.data.detail）；
 *   - staleTime 内命中同 key 缓存时跳过重复请求（如强势板块 60s 缓存）；
 *   - staleTime 为空时每次 key 变化都请求最新数据（上游默认 staleTime=0 行为）。
 *
 * 仅传输/状态层适配，不改页面业务语义。
 */
import { useEffect, useRef, useState } from 'react'

export interface UseQueryOptions {
  queryKey?: any[]
  queryFn: () => Promise<any>
  staleTime?: number
  enabled?: boolean
}

interface CacheEntry {
  data: any
  time: number
}

const queryCache = new Map<string, CacheEntry>()

type InvalidationListener = (queryKey: any[]) => void
const invalidationListeners = new Set<InvalidationListener>()

/**
 * useQueryClient —— 最小 react-query invalidateQueries 语义适配。
 * 上游关注列表页在新增/删除/改标记后调用 invalidateQueries({queryKey:['watchlist']})
 * 触发同前缀查询重新请求；这里清缓存并通知订阅的 useQuery 重新拉取。
 */
export function useQueryClient() {
  return {
    invalidateQueries({ queryKey }: { queryKey?: any[] } = {}) {
      if (!queryKey || queryKey.length === 0) {
        queryCache.clear()
      } else {
        const prefix = JSON.stringify(queryKey)
        for (const k of Array.from(queryCache.keys())) {
          if (k === prefix || k.startsWith(prefix.slice(0, -1) + ',')) {
            queryCache.delete(k)
          }
        }
      }
      invalidationListeners.forEach(fn => {
        try { fn(queryKey || []) } catch { /* 单个订阅失败不影响其他 */ }
      })
    },
  }
}

export function useQuery(options: UseQueryOptions) {
  const { queryKey, queryFn, staleTime, enabled = true } = options
  const key = JSON.stringify(queryKey || [])
  const fnRef = useRef(queryFn)
  fnRef.current = queryFn
  const seqRef = useRef(0)
  const [refreshSeq, setRefreshSeq] = useState(0)

  const [state, setState] = useState<{ data: any; isFetching: boolean; error: any }>(() => {
    const cached = queryCache.get(key)
    return { data: cached ? cached.data : undefined, isFetching: !!enabled && !cached, error: null }
  })

  useEffect(() => {
    const listener = (invalidated: any[]) => {
      const own = queryKey || []
      const match = invalidated.length === 0 ||
        invalidated.every((v, i) => JSON.stringify(v) === JSON.stringify(own[i]))
      if (match) setRefreshSeq(s => s + 1)
    }
    invalidationListeners.add(listener)
    return () => { invalidationListeners.delete(listener) }
  }, [key])

  useEffect(() => {
    if (!enabled) {
      setState(prev => ({ data: prev.data, isFetching: false, error: prev.error }))
      return
    }
    const cached = queryCache.get(key)
    if (cached && staleTime && Date.now() - cached.time < staleTime) {
      setState({ data: cached.data, isFetching: false, error: null })
      return
    }
    const seq = ++seqRef.current
    setState(prev => ({ data: prev.data, isFetching: true, error: null }))
    Promise.resolve()
      .then(() => fnRef.current())
      .then((res: any) => {
        if (seq !== seqRef.current) return
        queryCache.set(key, { data: res, time: Date.now() })
        setState({ data: res, isFetching: false, error: null })
      })
      .catch((e: any) => {
        if (seq === seqRef.current) setState(prev => ({ data: prev.data, isFetching: false, error: e }))
      })
  }, [key, enabled, staleTime, refreshSeq])

  return { data: state.data, isFetching: state.isFetching, error: state.error }
}

export default useQuery
