/**
 * stockApi / etfApi —— 上游 app/client/src/api.js 同名对象的桌面 JSON-RPC 适配。
 *
 * 上游 GET /stocks/{code}/daily 与 GET /etf/{code}/daily → 桌面共用 market:stockDaily：
 * python/market_data.py get_stock_daily 支持 {code,start_date,end_date,limit,period,type}，
 * type='etf' 走 etf_daily 表，否则走 stock_daily 表，与上游两个端点的分别取数语义一致。
 * 成功返回 {success:true,code,period,data:[...],total}，页面照搬 `res?.data || res || []`。
 */
import { electronApi } from '../hooks/useElectronAPI'

function daily(code: string, startDate?: string, endDate?: string, limit?: number, period?: string, type?: string) {
  return electronApi.callPython('market:stockDaily', {
    code,
    start_date: startDate,
    end_date: endDate,
    limit,
    period,
    ...(type ? { type } : {}),
  })
}

export const stockApi = {
  getDailyData: (code: string, startDate?: string, endDate?: string, limit?: number, period?: string) =>
    daily(code, startDate, endDate, limit, period),
}

export const etfApi = {
  getDailyData: (code: string, startDate?: string, endDate?: string, limit?: number, period?: string) =>
    daily(code, startDate, endDate, limit, period, 'etf'),
}

export default stockApi
