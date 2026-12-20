/**
 * 策略 API —— 照搬上游 app/client/src/api.js strategyApi
 * （list/detail/rename，api/strategy.py 三端点）。
 * 桌面端经 electronApi.callPython 走 JSON-RPC；对应 python/backend.py strategy:* 方法。
 * 直接返回后端信封（等价于上游 axios 拦截器 res.data = HTTP body），页面 listQuery.data?.data 解包方式不变。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface StrategySummary {
  signal_count: number
  avg_return: number | null
  median_return: number | null
  win_rate: number | null
  best: unknown
  worst: unknown
  latest_signal: string | null
  latest_sell: string | null
  in_holding: boolean
  [key: string]: unknown
}

export interface StrategyDetail {
  id: string
  kind: string
  name: string
  short_name: string
  description: string
  summary: StrategySummary
  funnel: Array<{ key: string; label: string; count: number }>
  trades: unknown[]
  orders: unknown[]
  monthly_curve: Array<{ month: string; return_pct: number }>
  [key: string]: unknown
}

export const strategyApi = {
  /** GET /api/strategies */
  list() {
    return electronApi.callPython('strategy:list', {})
  },

  /** GET /api/strategies/{strategyId} */
  detail(strategyId: string) {
    return electronApi.callPython('strategy:detail', { strategy_id: strategyId })
  },

  /** PUT /api/strategies/{strategyId}/name */
  rename(strategyId: string, name: string) {
    return electronApi.callPython('strategy:rename', { strategy_id: strategyId, name })
      .then((res: any) => {
        if (res && res.success === false) {
          const err: any = new Error(res.error || '重命名失败')
          err.response = { data: { detail: res.error } }
          err.status_code = res.status_code
          throw err
        }
        return res
      })
  },
}

export default strategyApi
