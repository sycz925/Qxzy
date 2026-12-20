/**
 * factorApi —— 照搬上游 web/src/services/api/factor.js
 *
 * 上游走 axios（Vite proxy → FastAPI /factors/*）；桌面端经 preload 暴露的
 * python.call 走 JSON-RPC（backend.py maintenance:* 方法），路径一一对应：
 *   POST /factors/compare-stocks         → maintenance:compareStart {kind:'stocks'}
 *   POST /factors/compare-sectors        → maintenance:compareStart {kind:'sectors'}
 *   GET  /factors/compare-status/{id}    → maintenance:compareStatus {task_id}
 *   POST /factors/diagnose-stock-basics  → maintenance:diagnoseStart
 *   POST /factors/sectors/import-excel   → maintenance:importSectorCodes {filename,content_b64,preview}
 *   POST /factors/import-stocks          → maintenance:importStocks {stocks}
 *   POST /factors/import-sectors         → maintenance:importSectors {sectors}
 *
 * 上传文件是已批准的进程适配差异：multipart → base64（业务字段与预览语义不变）。
 * 导入板块带成分股（.txt）与导入板块（Excel）共用 import-excel 端点（后端按扩展名解析）。
 */

import { electronApi } from '../hooks/useElectronAPI'

async function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      // 去掉 data:xxx;base64, 前缀
      const result = String(reader.result || '')
      resolve(result.slice(result.indexOf(',') + 1))
    }
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

export interface FactorApiResponse {
  success: boolean
  message?: string
  task_id?: string
  [key: string]: any
}

export const factorApi = {
  // 对比（次新股 / 板块）
  compareStocksStart: (): Promise<FactorApiResponse> =>
    electronApi.callPython('maintenance:compareStart', { kind: 'stocks' }),

  compareSectorsStart: (): Promise<FactorApiResponse> =>
    electronApi.callPython('maintenance:compareStart', { kind: 'sectors' }),

  compareStatus: (taskId: string): Promise<FactorApiResponse> =>
    electronApi.callPython('maintenance:compareStatus', { task_id: taskId }),

  // 个股诊断
  diagnoseStockBasics: (): Promise<FactorApiResponse> =>
    electronApi.callPython('maintenance:diagnoseStart', {}),

  // 导入板块（Excel/CSV/xls/txt；preview=true 只预览不落库）
  importSectorCodes: (file: File, preview: boolean): Promise<FactorApiResponse> =>
    fileToBase64(file).then(content_b64 =>
      electronApi.callPython('maintenance:importSectorCodes',
        { filename: file.name, content_b64, preview })),

  // 导入次新股 / 导入待更新板块
  importStocks: (stocks: any[]): Promise<FactorApiResponse> =>
    electronApi.callPython('maintenance:importStocks', { stocks }),

  importSectors: (sectors: any[]): Promise<FactorApiResponse> =>
    electronApi.callPython('maintenance:importSectors', { sectors }),

  // 列表页（照搬上游 api.js：GET /factors/stocks、/factors/sectors、/factors/sectors/strong、/factors/sectors/{code}/stocks）
  getStocks: (params: any = {}): Promise<FactorApiResponse & { items: any[]; total: number }> =>
    electronApi.callPython('factor:getStocks', params),

  getSectors: (params: any = {}): Promise<FactorApiResponse & { items: any[]; total: number }> =>
    electronApi.callPython('factor:getSectors', params),

  getStrongSectors: (params: any = {}): Promise<FactorApiResponse & { items: any[] }> =>
    electronApi.callPython('factor:getStrongSectors', params),

  // 1.0.1 强势股票：优先读每日快照，无快照时回退实时筛选（照搬 factors.py:179 /api/factors/stocks/strong）
  getStrongStocks: (params: any = {}): Promise<FactorApiResponse & { items: any[]; total: number }> =>
    electronApi.callPython('factor:getStrongStocks', params),

  getSectorStocks: (code: string, params: any = {}): Promise<FactorApiResponse & { stocks: any[] }> =>
    electronApi.callPython('factor:getSectorStocks', { code, ...params }),

  // 上游 GET /factors/indices（桌面走 market:indices；调用方兼容 items/indices/data 三种键）
  getIndices: (params: any = {}): Promise<FactorApiResponse & { items?: any[] }> =>
    electronApi.callPython('market:indices', params),

  // 2026-12-20 上游新增：乐咕乐股 Token（GET/POST /factors/config/legulegu-token[/test]）
  getLeguleguToken: (): Promise<FactorApiResponse & { configured?: boolean; source?: string; token_masked?: string }> =>
    electronApi.callPython('factor:leguleguTokenGet', {}),

  saveLeguleguToken: (token: string): Promise<FactorApiResponse & { configured?: boolean; source?: string; token_masked?: string }> =>
    electronApi.callPython('factor:leguleguTokenSave', { token }),

  testLeguleguToken: (token?: string | null): Promise<FactorApiResponse & { valid?: boolean }> =>
    electronApi.callPython('factor:leguleguTokenTest', { token: token ?? null }),

  // 上游 GET /factors/config/deepseek-time-limit（照搬 factors.py:831-841 返回 available）
  getDeepseekTimeLimit: (): Promise<FactorApiResponse & { enabled?: boolean; available?: boolean }> =>
    electronApi.callPython('settings:deepseekGet', {}),
}

export default factorApi
