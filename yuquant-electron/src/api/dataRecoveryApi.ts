/**
 * 数据恢复 API —— 照搬上游 app/client/src/api.js dataRecoveryApi
 * （getStatus/recover，api/data_recovery.py 两端点）。
 * 桌面端经 electronApi.callPython 走 JSON-RPC；对应 python/backend.py dataRecovery:* 方法。
 */
import { electronApi } from '../hooks/useElectronAPI'

export const dataRecoveryApi = {
  /** GET /data-recovery/status */
  getStatus() {
    return electronApi.callPython('dataRecovery:getStatus', {}) as Promise<{
      locked: boolean
      missing_count: number
      missing_dates: string[]
      latest_complete_date: string | null
      expected_latest_date: string | null
      details: Array<{ date: string; markets: Record<string, any> }>
      max_allowed: number
    }>
  },

  /** POST /data-recovery/recover */
  recover() {
    return electronApi.callPython('dataRecovery:recover', {}) as Promise<{
      success: boolean
      message: string
      task_id?: string
      already_running: boolean
    }>
  },
}

export default dataRecoveryApi
