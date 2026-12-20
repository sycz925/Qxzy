/**
 * 关注列表 API —— 照搬上游 app/client/src/api.js watchlistApi
 * （getList/add/remove/setMark/batchSetMarks/checkAlerts/getAlerts）。
 * 桌面端经 electronApi.callPython 走 JSON-RPC；对应 python/backend.py watchlist:* 方法。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface WatchlistQuery {
  keyword?: string
  sort_by?: string
  sort_order?: string
  rps_red?: string
  tdx_status?: string
}

export const watchlistApi = {
  getList: (params: WatchlistQuery = {}) => electronApi.callPython('watchlist:getList', params),
  add: (code: string) => electronApi.callPython('watchlist:add', { code }),
  remove: (code: string) => electronApi.callPython('watchlist:remove', { code }),
  setMark: (code: string, mark: string) => electronApi.callPython('watchlist:setMark', { code, mark }),
  batchSetMarks: (items: { code: string; mark: string }[]) => electronApi.callPython('watchlist:batchSetMarks', { items }),
  checkAlerts: () => electronApi.callPython('watchlist:checkAlerts', {}),
  backfillAlerts: (days: number = 20) => electronApi.callPython('watchlist:backfillAlerts', { days }),
  getAlerts: (params: { page?: number; page_size?: number; start_date?: string; end_date?: string; category?: string } = {}) =>
    electronApi.callPython('watchlist:getAlerts', params),
}

export default watchlistApi
