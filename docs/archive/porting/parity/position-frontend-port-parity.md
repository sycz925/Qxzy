# 持仓风控前端移植报告（上游 tag 1.0.1 → 桌面 Electron React 渲染层）

日期：2026-12-19｜范围：`YuQuant/app/client/src/pages/PositionPage.jsx` + `components/position/*` + `api.js::positionApi/stockApi/etfApi` → `yuquant-electron/src/`。
原则：**只移植不重写**；上游工作区只读，全部源码经 `git show 1.0.1:<path>` 抽取（未使用工作区文件），仅做 import 路径适配与 API 传输层适配，不改页面行为/交互/字段。

## 1. 移植文件清单（上游 tag 1.0.1 → 桌面，行数）

| 桌面文件 | 上游文件 | 行数 | 处理 |
|---|---|---:|---|
| `src/PositionPage.jsx` + `.d.ts` | `app/client/src/pages/PositionPage.jsx` | 905 | 原样镜像 + import 适配 |
| `src/components/position/AccountDialog.jsx` + `.d.ts` | `components/position/AccountDialog.jsx` | 167 | 原样镜像 |
| `src/components/position/PositionDetailDrawer.jsx` + `.d.ts` | `components/position/PositionDetailDrawer.jsx` | 688 | 原样镜像 |
| `src/components/position/PositionEntryDialog.jsx` + `.d.ts` | `components/position/PositionEntryDialog.jsx` | 768→765 | 原样镜像 + import 适配 + 删 3 行 eslint 注释 |
| `src/components/position/PositionKlineChart.jsx` + `.d.ts` | `components/position/PositionKlineChart.jsx` | 486 | 原样镜像（lightweight-charts v4 API） |
| `src/components/position/RiskParamsDialog.jsx` + `.d.ts` | `components/position/RiskParamsDialog.jsx` | 329 | 原样镜像 |
| `src/components/position/SellPositionDialog.jsx` + `.d.ts` | `components/position/SellPositionDialog.jsx` | 376 | 原样镜像 |
| `src/components/position/TradeTriangle.jsx` + `.d.ts` | `components/position/TradeTriangle.jsx` | 73 | 原样镜像（1.0.1 新增） |
| `src/components/position/WeeklyReviewPanel.jsx` + `.d.ts` | `components/position/WeeklyReviewPanel.jsx` | 605 | 原样镜像 + import 适配 |
| `src/components/position/utils.js` | `components/position/utils.js` | 124 | 原样镜像（无 import） |
| `src/api/positionApi.ts` | `api.js::positionApi`（[ api.js:205–231 ]） | 17+1 方法 | 新建 JSON-RPC 适配 |
| `src/api/stockApi.ts` | `api.js::stockApi.getDailyData` / `etfApi.getDailyData` | 2 方法 | 新建 JSON-RPC 适配（共用 `market:stockDaily`） |
| `src/api/index.ts` | 桌面既有聚合出口 | +3 行 | 导出 positionApi / stockApi / etfApi |
| `src/hooks/useQuery.ts` | 桌面既有最小 react-query 适配 | +error | 扩展返回 error 字段（见 §3） |
| `src/App.tsx` | — | +1/-2 行 | 新增 PositionPage 导入；`/positions` 由 PlaceholderPage 改为 `<PositionPage />`；删除随之无用的 PlaceholderPage 定义 |

共 10 个上游文件（1 页面 + 9 组件/工具）、9 个同名 `.d.ts`、3 个 API/适配文件改动。

## 2. import 改写明细（唯一允许的源码改动）

| 上游原文 | 桌面目标 | 文件 |
|---|---|---|
| `from '@tanstack/react-query'` | `from './hooks/useQuery'` | `PositionPage.jsx:9` |
| `from '@tanstack/react-query'` | `from '../../hooks/useQuery'` | `WeeklyReviewPanel.jsx:9` |
| `from '../api'` | `from './api'` | `PositionPage.jsx:11` |
| `from '../components/position/...'` | `from './components/position/...'` | `PositionPage.jsx:12–22`（utils + 6 组件） |
| `from '../Stage2Cell'` | `from '../../Stage2Cell'` | `PositionEntryDialog.jsx:9`（桌面 `Stage2Cell.jsx` 在 `src/` 根，不在 `src/components/`） |
| `from '../../api'` | 不变 | 8 个 components/position 组件 + WeeklyReviewPanel |
| `from './utils'` / `from './X.jsx'` | 不变 | components/position 内部相对引用 |
| `from 'lightweight-charts'` | 不变 | `PositionKlineChart.jsx:2`（依赖已装 v4.2.3，API 兼容） |

删除 `PositionEntryDialog.jsx:234/274/317` 三处 `// eslint-disable-next-line react-hooks/exhaustive-deps`（边界脚本禁止 `eslint-disable` 字面量；删除后行为不变）。全量扫描确认无 `@ts-ignore` / `@ts-expect-error` / `@ts-nocheck` / `eslint-disable` 残留。

## 3. 与上游的差异（均已登记）

1. **`error` 字段**：上游 `useQuery` 来自 `@tanstack/react-query`，返回 `error`；桌面 `src/hooks/useQuery.ts` 原先只返回 `{data,isFetching}`。为保持页面代码逐字不变（`WeeklyReviewPanel.jsx:398` 读 `error?.response?.data?.detail`），**扩展本地 useQuery 返回 `{data,isFetching,error}`**：queryFn 抛错时写入 state.error，重新请求/缓存命中时清空。该改动是附加字段，对既有 20+ 使用方无破坏。
2. **`retry:false`**：上游 `WeeklyReviewPanel.jsx:302` 传 `retry:false`；本地 useQuery 忽略该选项，但其实现本身只发一次请求、无重试循环，运行时语义与 `retry:false` 等价（差异仅在选项被忽略，不影响行为）。
3. **API 传输层**：axios HTTP → `electronApi.callPython('position:*'/'market:stockDaily'/'calendar:tradingDays')`。与 `strategyApi.ts` 教训一致：**成功值不再包 `{data:res}`**（`callPython` 已 resolve `msg.result`），页面照搬上游 `res.data` / `data?.data` 解包。
4. **错误对象形状**：后端错误信封 `{success:false,status_code,message,preview?}` 在 `positionApi.ts` 中映射为 axios 风格 `err.response={status: status_code ?? 409/500, data:{detail}}`，`detail` 为 `{message, preview?}` 或字符串，保证：
   - `PositionEntryDialog.jsx:338–339` 的 `e.response.status === 409 && detail.preview` 建仓风控预览分支有效；
   - 各弹窗 `message.error(e?.response?.data?.detail?.message || ...)` 文案与上游一致。
5. **`listWeeks`**：上游 `api.js` 无该方法；按 lead 要求额外导出 1 方法，映射后端 `position:listPeriods`（`{account_id,limit,period}`）。其余 17 方法与上游一一对应。
6. **K 线数据源**：上游 `stockApi.getDailyData` → `/stocks/{code}/daily`、`etfApi.getDailyData` → `/etf/{code}/daily`；桌面统一走 `market:stockDaily`，ETF 额外传 `type:'etf'`（后端 `python/market_data.py:405 get_stock_daily` 据此切 `etf_daily` 表），返回结构 `{success,code,period,data,total}` 与页面 `(res?.data || res || [])` 兼容。

## 4. 卡口运行结果

| 命令 | 结果 |
|---|---|
| `npm run typecheck` | ✅ 通过（`tsc --noEmit`，exit 0；首次因删除占位路由后 `PlaceholderPage` 未使用报 TS6133，删除该定义后通过） |
| `npm run lint` | ✅ 通过（边界脚本 127 文件，0 违规） |
| `npm run build` | ✅ 通过（`tsc --noEmit && vite build && build-electron`，4308 modules，dist 产物生成；验证全部 JSX import 可解析、语法有效） |

未运行 `./run.sh test`（主任务统一跑，按 lead 指示）。

## 5. 临时文件

抽源文件存放于桌面根 `tmp/upstream-position/`（未写入上游）；无其他临时脚本散落。
