/**
 * positionApi —— 上游 app/client/src/api.js positionApi 的桌面 JSON-RPC 适配
 *
 * 上游 HTTP 端点 → 桌面 Python RPC（python/backend.py 注册 → python/position_data.py）：
 *   GET  /positions/settings            → position:settings
 *   PUT  /positions/settings            → position:saveSettings      {params:{...}}
 *   GET  /positions/accounts            → position:listAccounts
 *   POST /positions/accounts            → position:createAccount     {account_name,initial_capital,risk_ratio_per_trade}
 *   PUT  /positions/accounts/{id}       → position:updateAccount     {account_id,...}
 *   DELETE /positions/accounts/{id}     → position:deleteAccount     {account_id,force}
 *   GET  /positions/bar                 → position:getBar            {code,date}
 *   POST /positions/preview             → position:preview           {account_id,stock_code,buy_date,buy_price,buy_shares}
 *   POST /positions                     → position:create            {account_id,...,force,note}
 *   POST /positions/{id}/sell           → position:sell              {position_id,sell_date,sell_price,shares,reason,note}
 *   POST /positions/{id}/sells/{sid}/revoke → position:revokeSell    {position_id,sell_id}
 *   GET  /positions                     → position:list             {account_id,status,keyword}
 *   GET  /positions/{id}/trajectory     → position:trajectory        {position_id}
 *   POST /positions/{id}/refresh        → position:refresh           {position_id}
 *   POST /positions/refresh             → position:refreshAll        {account_id}
 *   DELETE /positions/{id}              → position:delete            {position_id}
 *   GET  /positions/weekly-review       → position:periodReview      {account_id,start,period,save}
 *   GET  /positions/weekly-review/weeks → position:listPeriods       {account_id,limit,period}（listWeeks）
 *
 * 与 strategyApi/industryMapApi 一致：成功路径直接返回后端原始结果（callPython 已 resolve msg.result），
 * 不再包一层 {data:res}；页面照搬上游 `res.data` / `data?.data` 解包。
 * 失败路径后端信封为 {success:false,status_code,message,preview?}，这里映射为 axios 风格错误对象，
 * 使页面既有的 `e.response.status === 409 && e.response.data.detail.preview` 等分支保持 1:1。
 */
import { electronApi } from '../hooks/useElectronAPI'

type Params = Record<string, any>

function call(method: string, params: Params = {}): Promise<any> {
  return electronApi.callPython(`position:${method}`, params).then((res: any) => {
    if (res && res.success === false) {
      const message = res.message || res.error || '请求失败'
      const err: any = new Error(message)
      // 上游 FastAPI detail 形态：字符串或 {message, preview?} 对象
      let detail: any = res.detail
      if (detail == null) {
        detail = res.preview != null ? { message, preview: res.preview } : message
      } else if (typeof detail === 'object' && res.preview != null && detail.preview == null) {
        detail = { ...detail, preview: res.preview }
      }
      err.response = {
        status: res.status_code ?? (res.preview != null ? 409 : 500),
        data: { detail },
      }
      err.status_code = res.status_code
      throw err
    }
    return res
  })
}

export const positionApi = {
  // ---- 风控参数 ----
  getSettings: () => call('settings'),
  saveSettings: (params: Params) => call('saveSettings', { params }),

  // ---- 账户 ----
  getAccounts: () => call('listAccounts'),
  createAccount: (payload: Params) => call('createAccount', payload),
  updateAccount: (accountId: string | number, payload: Params) =>
    call('updateAccount', { account_id: accountId, ...payload }),
  deleteAccount: (accountId: string | number, force = false) =>
    call('deleteAccount', { account_id: accountId, force }),

  // ---- 建仓 / 平仓 ----
  getBar: (code: string, date?: string) => call('getBar', { code, date }),
  preview: (payload: Params) => call('preview', payload),
  create: (payload: Params) => call('create', payload),
  sell: (positionId: string | number, payload: Params) =>
    call('sell', { position_id: positionId, ...payload }),
  revokeSell: (positionId: string | number, sellId: string | number) =>
    call('revokeSell', { position_id: positionId, sell_id: sellId }),

  // ---- 持仓 ----
  getList: (params: Params = {}) => call('list', params),
  getTrajectory: (positionId: string | number) =>
    call('trajectory', { position_id: positionId }),
  refreshOne: (positionId: string | number) =>
    call('refresh', { position_id: positionId }),
  refreshAll: (accountId: string | number) =>
    call('refreshAll', { account_id: accountId }),
  remove: (positionId: string | number) => call('delete', { position_id: positionId }),

  // ---- 周交易总结 ----
  getWeeklyReview: (accountId: string | number, start?: string, period = 'week') =>
    call('periodReview', { account_id: accountId, start, period, save: true }),
  listWeeks: (accountId: string | number, limit = 20, period = 'week') =>
    call('listPeriods', { account_id: accountId, limit, period }),
}

export default positionApi
