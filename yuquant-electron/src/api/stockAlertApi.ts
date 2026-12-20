/**
 * 股票预警 API（照搬上游 app/client/src/api.js 的 stockAlertApi）
 * 进程适配：axios → python.call；方法名与返回结构保持一致。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface StockAlertQuery {
  page?: number
  page_size?: number
  start_date?: string
  end_date?: string
  category?: string
}

export const stockAlertApi = {
  getAlerts: (params: StockAlertQuery = {}) =>
    electronApi.callPython('stock:alertList', params as Record<string, unknown>),
  check: (params: Record<string, unknown> = {}) =>
    electronApi.callPython('stock:alertCheck', params),
  backfill: (params: Record<string, unknown> = {}) =>
    electronApi.callPython('stock:alertBackfill', params),
}
