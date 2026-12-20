/**
 * useQuery —— 最小 @tanstack/react-query 语义适配（桌面端未引入 react-query 依赖）
 *
 * 上游页面（StockPage/SectorPage/StrongSectorPage/StrongStockPage/SectorDetail 等）使用
 * `useQuery({ queryKey, queryFn, staleTime })` 获取数据。桌面端进程没有 react-query，
 * 这里提供等价的请求生命周期：
 *   - queryKey 序列化变化时重新执行 queryFn；
 *   - 返回 { data, isFetching, error, status, isPending, isLoading, isError, isSuccess }；
 *   - isLoading = isPending && isFetching（首次无数据且正在请求），对应 react-query v5 语义；
 *     同一 queryKey 重新请求（invalidateQueries）时保留旧 data，此时 isFetching=true 而 isLoading=false；
 *   - 切换 queryKey 时新 query 从自己的缓存取 data（无缓存则 pending），不沿用旧 key 的数据；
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

  const [state, setState] = useState<{ key: string; data: any; isFetching: boolean; error: any }>(() => {
    const cached = queryCache.get(key)
    return { key, data: cached ? cached.data : undefined, isFetching: !!enabled && !cached, error: null }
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
      setState(prev => prev.key === key
        ? { ...prev, isFetching: false }
        : { key, data: queryCache.get(key)?.data, isFetching: false, error: null })
      return
    }
    const cached = queryCache.get(key)
    if (cached && staleTime && Date.now() - cached.time < staleTime) {
      setState({ key, data: cached.data, isFetching: false, error: null })
      return
    }
    const seq = ++seqRef.current
    setState(prev => ({
      key,
      // 同 key 重新请求（invalidate / 依赖刷新）保留已有数据；换 key 时只认新 key 的缓存
      data: prev.key === key ? prev.data : cached?.data,
      isFetching: true,
      error: null,
    }))
    Promise.resolve()
      .then(() => fnRef.current())
      .then((res: any) => {
        if (seq !== seqRef.current) return
        queryCache.set(key, { data: res, time: Date.now() })
        setState({ key, data: res, isFetching: false, error: null })
      })
      .catch((e: any) => {
        if (seq === seqRef.current) setState({ key, data: cached?.data, isFetching: false, error: e })
      })
  }, [key, enabled, staleTime, refreshSeq])

  // 渲染期即可读到新 key 的同步状态（effect 还没跑完时不把旧 key 的 data 当成新 key 的结果）
  const sameKey = state.key === key
  const cached = sameKey ? null : queryCache.get(key)
  const data = sameKey ? state.data : cached?.data
  const error = sameKey ? state.error : null
  const isFetching = sameKey ? state.isFetching : (enabled && !cached)
  const status: 'pending' | 'error' | 'success' = data !== undefined ? 'success' : error ? 'error' : 'pending'
  const isPending = status === 'pending'
  return {
    data,
    isFetching,
    error,
    status,
    isPending,
    isLoading: isPending && isFetching,
    isError: status === 'error',
    isSuccess: status === 'success',
  }
}

export default useQuery
