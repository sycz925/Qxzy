/**
 * 限售股解禁 API —— 照搬上游 app/client/src/api.js restrictedReleaseApi
 * （getSummary/getDetail/sync，api/restricted_release.py 三端点）。
 * 桌面端经 electronApi.callPython 走 JSON-RPC；对应 python/backend.py restricted:* 方法。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface RestrictedMonthSummary {
  month: number
  total_value: number
  stock_count: number
  market_ratio: Record<string, number>
}

export interface RestrictedReleaseStock {
  stock_code: string
  stock_name: string
  release_date: string
  release_type: string
  release_shares: number
  release_market_value: number
  float_ratio: number
  close_price: number
}

export const restrictedReleaseApi = {
  /** GET /restricted-release/summary?year= */
  getSummary(year: number) {
    return electronApi.callPython('restricted:summary', { year }) as Promise<{
      year: number
      months: RestrictedMonthSummary[]
    }>
  },

  /** GET /restricted-release/detail?year=&month= */
  getDetail(year: number, month: number) {
    return electronApi.callPython('restricted:detail', { year, month }) as Promise<{
      year: number
      month: number
      stocks: RestrictedReleaseStock[]
    }>
  },

  /** POST /restricted-release/sync?year= */
  sync(year: number) {
    return electronApi.callPython('restricted:sync', { year }) as Promise<{
      success: boolean
      message: string
      year: number
      total_count: number
      inserted_count: number
    }>
  },
}

export default restrictedReleaseApi
