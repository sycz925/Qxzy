/**
 * quotesApi —— 上游 app/client/src/api.js::quotesApi（GET/POST/PUT/DELETE /api/quotes）桌面适配
 *
 * 上游 quotesApi.list/add/update/remove → 桌面 settings:quotes* JSON-RPC
 * （后端 python/settings.py::quotes_list/quotes_add/quotes_update/quotes_delete 已 1:1 移植，
 * 返回 {success, data} 与上游 GET /quotes 同构）。仅 API 出口改写，不改业务语义。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface Quote {
  id: string
  text: string
  tag: string
  created_at: string
}

export interface QuotesResponse {
  success?: boolean
  data?: Quote[]
  total?: number
  max_len?: number
  tags?: string[]
  default_tag?: string
  message?: string
}

export const quotesApi = {
  list: (): Promise<QuotesResponse> => electronApi.callPython('settings:quotesList', {}),
  add: (text: string, tag?: string): Promise<QuotesResponse> =>
    electronApi.callPython('settings:quotesAdd', { text, tag: tag || null }),
  update: (quoteId: string, text: string, tag?: string): Promise<QuotesResponse> =>
    electronApi.callPython('settings:quotesUpdate', { quote_id: quoteId, text, tag: tag || null }),
  remove: (quoteId: string): Promise<QuotesResponse> =>
    electronApi.callPython('settings:quotesDelete', { quote_id: quoteId }),
}

export default quotesApi
