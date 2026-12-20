# 列表页（股票/板块/强势/板块详情）与首页复盘日历 · 对拍报告

- **日期**：2026-12-18
- **用户指令**：m02732「开始做板块、股票和首页功能吧」
- **上游基准**：tag `1.0.0` @ `4625565590f5259febac1bfe9db49719ba38d1be`（`config/upstream-version.json` current=planned=1.0.0）
- **桌面工作区**：`/Users/yubo/Desktop/work/study/YuQuant-Desktop`

## 1. 范围

| 功能 | 上游实现 | 桌面实现 |
| :--- | :--- | :--- |
| 股票列表 | `app/client/src/pages/StockPage.jsx` + `app/server/factories/stock_factory.py::get_stock_list_with_quotes` | `src/StockPage.jsx` + `python/list_pages.py::get_stock_list` + RPC `factor:getStocks` |
| 板块列表 | `SectorPage.jsx` + `sector_factory.py::get_sector_list` | `src/SectorPage.jsx` + `list_pages.py::get_sector_list` + `factor:getSectors` |
| 强势板块 | `StrongSectorPage.jsx` + `strong_sector_service.py::get_strong_sectors/_compute_all/snapshot_strong_sectors` | `src/StrongSectorPage.jsx` + `list_pages.py::get_strong_sectors/_compute_all/snapshot_strong_sectors` + `factor:getStrongSectors` |
| 板块成分股 | `api/factors.py::get_sector_stocks` | `list_pages.py::get_sector_stocks` + `factor:getSectorStocks` |
| 板块详情（先锋/中军/后排） | `api/market_review.py::get_sector_detail` | `src/SectorDetail.jsx` + `list_pages.py::get_sector_detail` + `market:sectorDetail` |
| 首页复盘日历 | `app/client/src/pages/CalendarReview.jsx` + `api/calendar.py` + `services/calendar_service.py` | `src/CalendarReview.jsx` + `python/calendar_data.py` / `calendar_service.py` + 19 个 `calendar:*` RPC |
| 复盘详情 | `ReviewDetail.jsx` + `api/market_review.py::ai-analysis` | `src/ReviewDetail.jsx` + `calendar_data.py::get_ai_analysis_api` + `marketReview:aiAnalysis` |
| 截图压缩 | `api/screenshot.py`（Pillow） | `python/screenshot.py` + `screenshot:compress` + `src/utils/screenshot.ts` |

## 2. 对拍证据

### 2.1 列表页后端（同一固定输入，上游代码 vs 桌面）

- 脚本：`tmp/parity_list_pages.py`（同进程加载 `YuQuant/venv` 的上游代码与桌面 `python/list_pages.py`，固定输入逐值比较）
- 结果：**39/39 PASS**（股票 19 / 板块 14 / 强势计算 2 / 板块成分股 4）
- 已归一化项：`stock_basics.market` 脏数据 int 1 vs `'1'`（上游实际库同样 15 行 int 混合）；NULL 列不输出键（对齐 Mongo 投影无键语义）
- 固定用例覆盖：`filter_mode`、`keyword`（代码/名称/拼音首字母）、`rps_red` one~five（阈值 87）、`tdx_day/week/month`（red/green/blue 别名）、`stage2` yes/no、`min_amount`、`min_chg_pct`（严格 >）、`min_turnover/max_turnover`（含边界）、白名单排序 + None 值 -inf/+inf 口径、分页；板块区间涨幅（`start==end` 不算区间）、`range_chg_pct` 排序、`min_stock_count`、`limit`；强势板块 `_compute_all`（两线红板块筛选 / 成分股有 RPS 才计入分母 / 排序 / rank / 无数据跳过）；板块成分股字段改名与 turnover 口径
- 桌面实库冒烟（应用库 20261216）：`factor:getStocks(rps_red=two)` total 930；`getSectors` total 280；`getStrongSectors(20261216)` 28 个两线红板块，首名 880875 中小银行 16/28 57.1%；`getSectorStocks('880325')` 20 只；`getSectorDetail` 写入 pioneer/main_force/followers 缓存
- 夹具库测试：`tests/test_list_pages.py` **118/118**（固定夹具，未注册到上游验证的边界、错误分支、缓存与快照清理等）

### 2.2 首页复盘日历后端

- 夹具库测试：`tests/test_calendar_data.py` **40/40**（固定夹具确定性断言）
  - 最新交易日（stock_daily MAX）/ 交易日列表（index_daily 000001 close>0、区间过滤、排除 close=0）
  - 周/月缓存字段结构（命中/未命中）
  - 周状态 `ai_ready_count`/`is_complete`/`has_summary`（AI 有效性：有 `market_phase_diagnosis`、`source != 'failed'`、非 `is_fallback`）
  - AI 分析缓存：命中 / failed（need_generate + last_error）/ 无缓存 / 缺 date 取 base_data_daily 最新
  - 快照清理（calendar_snapshot `$unset` + modified_count）
  - 任务序列化字段 / tasks/running / running-tasks
  - calendar_db `$regex` 字面量交替（`周总结|周度`）
  - 未移植端点显式 `success:false`（不 mock）
  - 规则纯函数：`position_rule`（parse_position_range/format_range/tier_index）、`summary_rule`（extract_payload/payload_position/text_position）、`index_trend.classify_market_difficulty`
- 真实库只读冒烟（应用库最新交易日 20261216）：
  - `calendar:latestTradeDate` → `20261216`
  - `calendar:tradingDays(202612)` → 12 个交易日
  - `calendar:weeklyCached(2026,12,2)` → `summary:null`，带 `week_index/dates`
  - `calendar:monthlyCached(2026,11)` → 命中（`summary`、`prompt_version='2026-11-27.2'`、`sector_ranking` 5 项）
  - `calendar:dailySummary(2026,12)` → `{success,data(31 行),year,month,index_code,month_status,month_status_date,market_difficulty}`；行示例含 `is_trading_day/has_data/up_count/down_count/total_amount/market_change_pct/top_sector/tdx_status/recommended_position/market_risk_level/position_info/full_score_sectors/market_difficulty/dividend_week/dividend_turn/market_turn/matched_strategies`

### 2.3 前端

- 原样镜像（仅改 import 路径）：`StockPage.jsx`、`StrongStockPage.jsx`、`SectorPage.jsx`、`StrongSectorPage.jsx`、`SectorDetail.jsx`、`CalendarReview.jsx`、`ReviewDetail.jsx`、`components/calendar/*`（三弹窗），各配 `.d.ts` 类型声明
- 适配层：`src/api/calendarApi.ts`（calendar/task/marketReview/oneClickUpdate 四组 API → RPC）、`src/hooks/useTradingDays.ts`、`src/utils/screenshot.ts`（截图改 RPC base64，替代上游 multipart 上传）
- `src/App.tsx` 路由：`/` = CalendarReview（latestTradeDate 由 `calendar:latestTradeDate` 提供）、`/review/:date` = ReviewDetail、`/dashboard` = 原桌面概览（保留）、`/stocks` = StockPage、`/stocks/strong` = StrongStockPage、`/sectors` = SectorPage、`/sectors/strong` = StrongSectorPage、`/sector/:code` = SectorDetail、`/market-monitor`/`/market-analysis` = 显式占位

## 3. 差异与未移植（显式，不 mock）

| 项 | 上游 | 桌面 | 处理 |
| :--- | :--- | :--- | :--- |
| `MarketMonitor.jsx` / `MarketAnalysis.jsx`（大盘研判） | 依赖 `precompute_market_daily`/`call_deepseek` 与 10+ market_review 端点 | 未移植 | `src/MarketMonitor.jsx`、`src/MarketAnalysis.jsx` 显式「暂不可用」占位组件（不伪造数据），ReviewDetail 对应 Tab 仍可切换但内容为不可用提示 |
| `calendar:recalculateMonth`、`calendar:fillAiAnalysis`、`oneClickUpdate:recalculateDate` | 月度重算/一键更新/AI 补全 | 依赖大盘研判预计算与 one_click 编排，未移植 | 显式返回 `{success:false, message:'桌面端暂未移植：…依赖大盘研判预计算（待同步）'}`；不伪造成功 |
| `match_strategies_for_dates`（日历行 matched_strategies） | 策略匹配（依赖策略库/ETF 轮动） | 未移植 | `calendar_repos.match_strategies_for_dates` 返回 `{}`，日历行 `matched_strategies` 恒为 `[]`（无假数据） |
| `calendar_service` 中的策略/market_review 生成任务 | 同上 | 未移植 | 已在上表覆盖；`generate_snapshots`/`clear_snapshots` 已实现 |
| 截图上传 | HTTP `POST /api/screenshot/compress`（multipart） | Electron 无 HTTP 路由 | `screenshot:compress` 接收 base64，Pillow 压缩口径 1:1；`src/utils/screenshot.ts` 产 Blob |
| `electron/main.ts` `callPython` 超时 | — | 30s→180s | 桌面适配（日历快照/AI 输入构建等同步 RPC 可能 >30s）；已登记 SOURCE_MAP |
| `CalendarReview.jsx:308` `// eslint-disable-next-line react-hooks/exhaustive-deps` | 上游源码含绕过注释 | 项目卡口禁止绕过指令 | 删除该注释（行为不变） |
| `sector_daily.pioneer/main_force/followers` 数组 | Mongo 数组 | SQLite TEXT 存 JSON 文本 | 已登记 `docs/database/schema-mapping.md` §7；对外仍返回数组 |
| `stock_basics.market` 混合类型 | 上游实际库 5,227 str + 15 int | 迁移后同样混合 | 不转换（与上游一致）；对拍脚本归一化 |

## 4. 卡口结果（2026-12-18）

- `npm run typecheck` ✅
- `npm run lint` ✅（前端边界检查 56 文件）
- `npm run check:mirror` ✅（26 文件逐字节一致）
- `./run.sh test` ✅（十六层 642 项全通过，新增 `tests/test_calendar_data.py` 40 项）
- `npm run build` ✅（dist + dist-electron）

## 5. 复现方式

```bash
cd /Users/yubo/Desktop/work/study/YuQuant-Desktop/yuquant-electron
resources/python/.venv/bin/python tests/test_list_pages.py
resources/python/.venv/bin/python tests/test_calendar_data.py
/Users/yubo/Desktop/work/study/YuQuant/venv/bin/python ../tmp/parity_list_pages.py  # 旧对拍脚本（如保留）
```
