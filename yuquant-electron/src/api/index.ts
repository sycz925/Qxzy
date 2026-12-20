/**
 * src/api/index.ts —— 上游 app/client/src/api.js 聚合出口的桌面适配
 *
 * 上游页面/组件统一 `import { xxxApi } from '../api'`；桌面端各 api 文件拆分为
 * JSON-RPC 适配模块，本文件做统一聚合，页面/组件的 import 行可保持与上游一致。
 */
export { factorApi } from './factorApi'
export { marketApi } from './marketApi'
export { marketReviewApi, marketAnalysisApi, healthApi } from './marketReviewApi'
export { calendarApi, taskApi, oneClickUpdateApi } from './calendarApi'
export { stockAlertApi } from './stockAlertApi'
export { watchlistApi } from './watchlistApi'
export { quotesApi } from './quotesApi'
export { dataRecoveryApi } from './dataRecoveryApi'
export { restrictedReleaseApi } from './restrictedReleaseApi'
export { strategyApi } from './strategyApi'
export { industryMapApi } from './industryMapApi'
export { positionApi } from './positionApi'
export { stockApi, etfApi } from './stockApi'
