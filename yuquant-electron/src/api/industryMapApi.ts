/**
 * 产业地图 API —— 照搬上游 app/client/src/api.js industryMapApi
 * （8 端点，api/industry_map.py）。桌面端经 electronApi.callPython 走 JSON-RPC。
 * 直接返回后端信封（等价于上游 axios 拦截器 res.data = HTTP body）；错误包装为 reject。
 */
import { electronApi } from '../hooks/useElectronAPI'

function wrap(res: any) {
  if (res && res.success === false) {
    const err: any = new Error(res.error || '请求失败')
    err.response = { data: { detail: res.error } }
    err.status_code = res.status_code
    throw err
  }
  // 后端 RPC 返回值已与上游 HTTP body 一致（含 success/data/cached/task_id 等），
  // 页面照搬上游 res?.data / res.cached / res.task_id 直接消费，禁止再包一层。
  return res
}

export const industryMapApi = {
  /** POST /industry-map/generate —— cached=true 或 task_id */
  generate(keyword: string, refresh: boolean = false) {
    return electronApi.callPython('industryMap:generate', { keyword, refresh }).then(wrap)
  },

  /** GET /industry-map */
  getCached(keyword: string) {
    return electronApi.callPython('industryMap:get', { keyword }).then(wrap)
  },

  /** GET /industry-map/history */
  getHistory() {
    return electronApi.callPython('industryMap:history', {}).then(wrap)
  },

  /** DELETE /industry-map */
  remove(keyword: string) {
    return electronApi.callPython('industryMap:delete', { keyword }).then(wrap)
  },

  /** POST /industry-map/intersect */
  intersect(keywords: string[]) {
    return electronApi.callPython('industryMap:intersect', { keywords }).then(wrap)
  },

  /** GET /industry-map/deepseek-available */
  deepseekAvailable() {
    return electronApi.callPython('industryMap:deepseekAvailable', {}).then(wrap)
  },

  /** GET /industry-map/rps-red */
  rpsRed(threshold: number = 90) {
    return electronApi.callPython('industryMap:rpsRed', { threshold }).then(wrap)
  },

  /** POST /industry-map/import */
  importJson(jsonText: string, keyword?: string) {
    return electronApi.callPython('industryMap:import', {
      json_text: jsonText,
      keyword: keyword || null,
    }).then(wrap)
  },
}

export default industryMapApi
