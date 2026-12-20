/**
 * marketReviewApi / marketAnalysisApi / healthApi —— 照搬上游 app/client/src/api.js 的桌面 JSON-RPC 适配层
 *
 * 上游 HTTP 端点 → 桌面 Python RPC（python/market_services.py，路径一一对应）：
 *   GET  /api/market-review/overview               → marketReview:overview {date}
 *   GET  /api/market-review/signals                → marketReview:signals {date}
 *   GET  /api/market-review/new-high-blocks        → marketReview:newHighBlocks {date}
 *   GET  /api/market-review/low-position-sectors   → marketReview:lowPositionSectors {date}
 *   GET  /api/market-review/active-sectors         → marketReview:activeSectors {date}
 *   GET  /api/market-review/base-data              → marketReview:baseData {type,period,index_code,end_date,warmup}
 *   GET  /api/market-review/index-ratio            → marketReview:indexRatio {numerator,denominator,index_code,period,end_date}
 *   GET  /api/market-review/ai-analysis            → marketReview:aiAnalysis {date}
 *   POST /api/market-review/ai-analysis/generate   → marketReview:generateAiAnalysis {date}
 *   GET  /api/market-review/ai-analysis/input-data → marketReview:aiInputData {date}
 *   GET  /api/market-review/group-stats            → marketReview:groupStats {date}
 *   GET  /api/market-review/sector-detail          → marketReview:sectorDetail {sector_code}
 *   GET  /api/market-review/status-badge           → marketReview:statusBadge {code}
 *   GET  /api/market_analysis                      → marketAnalysis:getAnalysis {date,mode,rps_period}
 *   GET  /api/market_analysis/bubble               → marketAnalysis:getBubble {date,mode,rps_period}
 *   GET  /api/market_analysis/active_pool          → marketAnalysis:getActivePool {date}
 *   GET  /health                                    → health:check
 *
 * 业务字段、枚举值、口径与上游一致，仅传输方式由 axios 改为 JSON-RPC。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface MarketReviewResponse {
  success?: boolean
  message?: string
  [key: string]: any
}

export const marketReviewApi = {
  getOverview: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:overview', date ? { date } : {}),

  getSignals: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:signals', date ? { date } : {}),

  getNewHighBlocks: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:newHighBlocks', date ? { date } : {}),

  getLowPositionSectors: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:lowPositionSectors', date ? { date } : {}),

  getActiveSectors: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:activeSectors', date ? { date } : {}),

  getBaseData: (params: Record<string, any> = {}): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:baseData', params),

  getIndexRatio: (params: Record<string, any> = {}): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:indexRatio', params),

  getAiAnalysis: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:aiAnalysis', date ? { date } : {}),

  generateAiAnalysis: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:generateAiAnalysis', date ? { date } : {}),

  getAiInputData: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:aiInputData', date ? { date } : {}),

  getGroupStats: (date?: string | null): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:groupStats', date ? { date } : {}),

  getSectorDetail: (sectorCode: string): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:sectorDetail', { sector_code: sectorCode }),

  getStatusBadge: (code = '000001'): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketReview:statusBadge', { code }),
}

export const marketAnalysisApi = {
  getAnalysis: (params: Record<string, any> = {}): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketAnalysis:getAnalysis', params),

  getBubble: (params: Record<string, any> = {}): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketAnalysis:getBubble', params),

  getActivePool: (params: Record<string, any> = {}): Promise<MarketReviewResponse> =>
    electronApi.callPython('marketAnalysis:getActivePool', params),
}

export const healthApi = {
  check: (): Promise<MarketReviewResponse> => electronApi.callPython('health:check', {}),
}

export default marketReviewApi
