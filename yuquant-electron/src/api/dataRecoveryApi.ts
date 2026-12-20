/**
 * 数据恢复 API —— 照搬上游 app/client/src/api.js dataRecoveryApi
 * （getStatus/recover，api/data_recovery.py 两端点）。
 * 桌面端经 electronApi.callPython 走 JSON-RPC；对应 python/backend.py dataRecovery:* 方法。
 */
import { electronApi } from '../hooks/useElectronAPI'

export const dataRecoveryApi = {
  /** 选择初始数据文件（桌面适配：Electron 文件对话框） */
  selectInitialDataFile(): Promise<string | null> {
    return (window as any).electronAPI.dialog.selectFile({
      title: '选择初始数据文件',
      filters: [{ name: 'SQLite 数据库', extensions: ['db'] }],
    })
  },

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

  /** POST /data-recovery/recover（可选 start_date / end_date：桌面端补全区间，YYYYMMDD） */
  recover(startDate?: string, endDate?: string) {
    const params: Record<string, string> = {}
    if (startDate) params.start_date = startDate
    if (endDate) params.end_date = endDate
    return electronApi.callPython('dataRecovery:recover', params) as Promise<{
      success: boolean
      message: string
      task_id?: string
      already_running: boolean
    }>
  },

  /** 首次导入初始数据文件（SQLite 裸文件）—— 桌面端适配能力 */
  importData(filePath: string) {
    return electronApi.callPython('dataRecovery:importData', { file_path: filePath }) as Promise<{
      success: boolean
      message: string
      path?: string
    }>
  },
}

export default dataRecoveryApi
