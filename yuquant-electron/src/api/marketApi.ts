/**
 * marketApi —— 上游行情数据接口的桌面 JSON-RPC 适配层
 *
 * 上游 HTTP 端点 → 桌面 Python RPC（python/market_data.py）：
 *   GET  /api/stocks/{code}/daily?period=   → market:stockDaily
 *   GET  /api/indices/{code}/daily          → market:indexDaily
 *   GET  /api/sectors/{code}/daily          → market:sectorDaily
 *   GET  /api/stocks/{code}/rps             → market:stockRps
 *   GET  /api/stocks/{code}/stage2          → market:stage2Status
 *   GET  /api/market/quote-snapshot         → market:quoteSnapshot
 *   GET  /api/factors/indices               → market:indices
 *   GET  /api/sectors?keyword=              → market:sectors
 *   GET  /api/search?keyword=               → market:search
 *   GET  /api/stocks/search?keyword=        → market:searchStocks
 *   GET  /api/etf/broad-base-monitor        → market:broadBaseMonitor
 *   POST /api/etf/broad-base-monitor/sync-task → market:broadBaseSync
 *
 * 业务字段、枚举值、口径与上游一致，仅传输方式由 axios 改为 JSON-RPC。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface MarketResponse {
  success: boolean
  message?: string
  [key: string]: any
}

export interface DailyBar {
  trade_date: string
  open: number
  close: number
  high: number
  low: number
  volume: number
  amount: number
  ma10?: number | null
  ma20?: number | null
  ma50?: number | null
  ma120?: number | null
  vol_ma5?: number | null
  vol_ma10?: number | null
  vol_ma20?: number | null
  vol_ma50?: number | null
  rps_10?: number | null
  rps_20?: number | null
  rps_50?: number | null
  rps_120?: number | null
  rps_250?: number | null
  [key: string]: any
}

export interface DailyParams {
  code: string
  start_date?: string
  end_date?: string
  period?: 'day' | 'week' | 'month'
  limit?: number
}

export const marketApi = {
  stockDaily: (params: DailyParams): Promise<MarketResponse & { data: DailyBar[]; total: number }> =>
    electronApi.callPython('market:stockDaily', params),

  indexDaily: (params: DailyParams): Promise<MarketResponse & { data: DailyBar[] }> =>
    electronApi.callPython('market:indexDaily', params),

  sectorDaily: (params: DailyParams): Promise<MarketResponse & { data: DailyBar[]; total: number }> =>
    electronApi.callPython('market:sectorDaily', params),

  stockRps: (params: DailyParams): Promise<MarketResponse & { data: any[] }> =>
    electronApi.callPython('market:stockRps', params),

  stage2Status: (params: { code: string; type?: string }): Promise<MarketResponse> =>
    electronApi.callPython('market:stage2Status', params),

  // 单标的：{code, kind?} → 扁平快照对象；批量：{codes:[{code,kind}]} → {data:{[code]:快照}}
  quoteSnapshot: (params: { code?: string; kind?: string; codes?: Array<{ code: string; kind: string }>; date?: string }): Promise<MarketResponse> =>
    electronApi.callPython('market:quoteSnapshot', params),

  indices: (params?: { filter_mode?: string; keyword?: string }): Promise<MarketResponse & { items: any[] }> =>
    electronApi.callPython('market:indices', params || {}),

  sectors: (params?: { keyword?: string; limit?: number }): Promise<MarketResponse & { items: any[] }> =>
    electronApi.callPython('market:sectors', params || {}),

  search: (params: { keyword: string; limit?: number }): Promise<MarketResponse & { data: any }> =>
    electronApi.callPython('market:search', params),

  searchStocks: (params: { keyword: string; limit?: number }): Promise<MarketResponse & { total: number; data: any[] }> =>
    electronApi.callPython('market:searchStocks', params),

  broadBaseMonitor: (params: { start_date?: string; end_date?: string; index_code?: string }): Promise<MarketResponse> =>
    electronApi.callPython('market:broadBaseMonitor', params),

  broadBaseSync: (params: { start_date?: string; end_date?: string }): Promise<MarketResponse> =>
    electronApi.callPython('market:broadBaseSync', params),

  // 板块详情（先锋/中军/后排）：GET /api/market-review/sector-detail → market:sectorDetail
  getSectorDetail: (sectorCode: string): Promise<MarketResponse & { pioneer?: string[]; main_force?: string[]; followers?: string[] }> =>
    electronApi.callPython('market:sectorDetail', { sector_code: sectorCode }),
}

// 上游 marketReviewApi 端点已统一在 ./marketReviewApi（本文件仅保留兼容 re-export）
export { marketReviewApi } from './marketReviewApi'

export default marketApi
