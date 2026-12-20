/**
 * calendarApi / taskApi —— 照搬上游 app/client/src/api.js 的桌面 JSON-RPC 适配层
 *
 * 上游 HTTP 端点 → 桌面 Python RPC（python/calendar_data.py，路径一一对应）：
 *   GET  /api/calendar/daily-summary       → calendar:dailySummary {year,month}
 *   GET  /api/calendar/latest-trade-date   → calendar:latestTradeDate
 *   GET  /api/calendar/trading-days        → calendar:tradingDays {start_date,end_date}
 *   GET  /api/calendar/week-status         → calendar:weekStatus {year,month}
 *   GET  /api/calendar/weekly-cached       → calendar:weeklyCached {year,month,week_index}
 *   POST /api/calendar/weekly-summary      → calendar:weeklySummary {year,month,week_index}
 *   GET  /api/calendar/weekly-task/{id}    → calendar:weeklyTask {task_id}
 *   GET  /api/calendar/weekly-input-data   → calendar:weeklyInputData {year,month,week_index}
 *   GET  /api/calendar/monthly-cached      → calendar:monthlyCached {year,month}
 *   POST /api/calendar/monthly-summary     → calendar:monthlySummary {year,month}
 *   GET  /api/calendar/monthly-task/{id}   → calendar:monthlyTask {task_id}
 *   GET  /api/calendar/monthly-input-data  → calendar:monthlyInputData {year,month}
 *   POST /api/calendar/recalculate-month   → calendar:recalculateMonth {year,month}
 *   POST /api/calendar/fill-ai-analysis    → calendar:fillAiAnalysis {year,month}
 *   GET  /api/calendar/tasks/running       → task:getRunning
 *   GET  /api/calendar/task/{id}           → task:getStatus {task_id}
 *   POST /api/calendar/generate-snapshots  → calendar:generateSnapshots {year,month}
 *   POST /api/calendar/clear-snapshots     → calendar:clearSnapshots {year,month}
 *
 * 业务字段、枚举值、口径与上游一致，仅传输方式由 axios 改为 JSON-RPC。
 */
import { electronApi } from '../hooks/useElectronAPI'

export interface CalendarResponse {
  success?: boolean
  message?: string
  [key: string]: any
}

export const calendarApi = {
  getDailySummary: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:dailySummary', { year, month }),

  getLatestTradeDate: (): Promise<{ success?: boolean; latest_trade_date?: string | null }> =>
    electronApi.callPython('calendar:latestTradeDate', {}),

  getTradingDays: (startDate?: string, endDate?: string): Promise<{ success?: boolean; data?: string[]; total?: number }> =>
    electronApi.callPython('calendar:tradingDays', { start_date: startDate, end_date: endDate }),

  getWeekStatus: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:weekStatus', { year, month }),

  getWeeklyCached: (year: number, month: number, weekIndex: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:weeklyCached', { year, month, week_index: weekIndex }),

  getWeeklySummary: (year: number, month: number, weekIndex: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:weeklySummary', { year, month, week_index: weekIndex }),

  getWeeklyTask: (taskId: string): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:weeklyTask', { task_id: taskId }),

  getWeeklyInputData: (year: number, month: number, weekIndex: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:weeklyInputData', { year, month, week_index: weekIndex }),

  getMonthlyCached: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:monthlyCached', { year, month }),

  getMonthlySummary: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:monthlySummary', { year, month }),

  getMonthlyTask: (taskId: string): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:monthlyTask', { task_id: taskId }),

  getMonthlyInputData: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:monthlyInputData', { year, month }),

  // 月度重算
  recalculateMonth: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:recalculateMonth', { year, month }),

  // 获取运行中的任务
  getRunningTasks: (): Promise<CalendarResponse> =>
    electronApi.callPython('task:getRunning', {}),

  // AI分析补全
  fillAiAnalysis: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:fillAiAnalysis', { year, month }),

  // 日历快照（上游 fetch('/api/calendar/generate-snapshots') / clear-snapshots 的桌面适配）
  generateSnapshots: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:generateSnapshots', { year, month }),

  clearSnapshots: (year: number, month: number): Promise<CalendarResponse> =>
    electronApi.callPython('calendar:clearSnapshots', { year, month }),
}

// 通用任务查询（/calendar/task/:id 全项目唯一入口，勿在其他命名空间重复声明）
export const taskApi = {
  getStatus: (taskId: string): Promise<CalendarResponse> =>
    electronApi.callPython('task:getStatus', { task_id: taskId }),

  // 全局任务中心：列出后端仍在运行的任务（切页面/刷新后接管进度）
  getRunning: (): Promise<CalendarResponse> =>
    electronApi.callPython('task:getRunning', {}),

  // 取消运行中的任务（照搬上游 api/sync.py DELETE /api/sync/task/{task_id}）
  cancel: (taskId: string): Promise<CalendarResponse> =>
    electronApi.callPython('task:cancel', { task_id: taskId }),
}

// 市场复盘端点已统一在 ./marketReviewApi（本文件仅保留兼容 re-export）
export { marketReviewApi } from './marketReviewApi'

// 一键更新（照搬上游 tag 1.0.1 app/client/src/api.js oneClickUpdateApi；传输改为桌面 JSON-RPC）
export const oneClickUpdateApi = {
  start: (): Promise<CalendarResponse> =>
    electronApi.callPython('oneClickUpdate:start', {}),
  syncTimeCheck: (): Promise<{ allowed?: boolean; message?: string }> =>
    electronApi.callPython('oneClickUpdate:syncTimeCheck', {}),
  recalculateDate: (targetDate: string): Promise<CalendarResponse> =>
    electronApi.callPython('oneClickUpdate:recalculateDate', { target_date: targetDate }),
}

export default calendarApi
