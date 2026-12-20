# ETF 三页面前端移植对拍报告（tag `1.0.0` @ `4625565`）

## 目标
用户指令（m01866）："完善etf相关的吧，宽基监控、预警记录、etf详情"；澄清（m01898）："etf详情要参考之前YuQuant，这个页面要显示指数、板块、个股及画图之类的功能"。
三页面均照上游实际源码 1:1 移植；进程适配仅限 API 传输层（axios/REST → JSON-RPC），业务逻辑、筛选口径、字段、默认值、交互与上游一致。

## 前端 1:1 对照（源码逐项走查）

| 桌面文件 | 上游文件 | 对照结论 |
|---|---|---|
| `src/BroadBaseMonitor.tsx` | `app/client/src/pages/BroadBaseMonitor.jsx` | COLORS 四只宽基硬编码、MODES(chg/shares/scale)、RANGE_PRESETS、8 项指数基准、chartRows 摊平（区间起点归零、份额/规模/指数涨幅）、汇总表 1/5/20/60 日涨幅+净流入、1.5s 任务轮询 — 一致 |
| `src/ETFAlertPage.tsx` | `app/client/src/pages/ETFAlertPage.jsx` | 分类 Segmented(DatePicker 区间)、服务端分页、状态/原因/触发时间列、URL 状态保持 + 滚动恢复 — 一致。`alertApi.getAlerts` → `etf:alertList`（返回结构 1:1） |
| `src/AlertReasonTag.tsx` | `app/client/src/components/AlertReasonTag.jsx` | reasonColor（转绿/转红/击穿/跌破），只显示原因本身；上游 `weekStatus/monthStatus` 冗余传参组件忽略，桌面省略行为一致 |
| `src/SearchPage.tsx` | `app/client/src/pages/SearchPage.jsx` | URL 参数恢复(code/sector/etf/index/name/keyword)、300ms 防抖搜索、四类结果分组、Stage2Cell + 板块情况跳转 — 一致 |
| `src/StockAnalysis.tsx` | `app/client/src/pages/StockAnalysis.jsx` | 日/周/月切换（后端聚合）、左右翻页+早数据加载、快照条、叠加大盘指数(880003)、TradingViewChart — 一致；数据走 `market:*` RPC |
| `src/components/TradingViewChart.jsx` + `chart/*` + `Stage2Cell.jsx` | 上游同名组件 | 逐字节镜像；lightweight-charts 已装 |

## 后端 RPC 对拍（`python/market_data.py`，详见 market-data-parity.md）
12 个 `market:*` RPC 已注册，真实桌面库只读固定输入（000001 / 510300 / 880325 / 000300，2025-07~12）对拍 82/82：
- `stockDaily` day/week/month（vol×100、volume=sum(vol)×100、vol_ma5 滚动、ma20、rps int、change_pct=chg_pct、24 字段 DailyBar）；`type:'etf'` 显式优先。
- `indexDaily`（chg_pct→change_pct、无 ma200）、`sectorDaily`（vol→volume 仅 output）、`stockRps`（date/trade_date 双键）、`stage2Status`、`quoteSnapshot`（单标的扁平 + codes 批量双形态）、`indices`（8 项）、`sectors`、`search`/`searchStocks`（dedupe by code + 拼音首字母匹配，pypinyin 已装）、`broadBaseMonitor`（四只宽基固定、series 含 shares/close/index 三字典、shares_yi/scale_yi/_pct_change/_inflow_yi 重算一致）、`broadBaseSync`（真实份额数据源 `etf_share_source.py` 1:1 移植：SSE/SZSE 抓取落 `etf_share_daily`，`sync_shares_missing` 断点续跑幂等，两步任务 szse/sse）。

## 前后端字段核对（实测）
`market:broadBaseMonitor` 返回 `{codes, series, summary, start_date, end_date, index_code}`，前端 `chartRows` 消费 `point.shares[code]`/`point.close[code]`/`point.index[refIndex]`，字段完全匹配。summary 16 字段（shares_yi/scale_yi/chg_1d..60d/inflow_1d..60d/benchmark_chg_20d）齐全。

## 验证证据
- `./run.sh test`：15 个测试脚本 484 项全通过（含 market 层 82/82、ETF预警真实库 19/19、IPC 契约 21 项/58 方法一致）。
- `npm run build`：tsc --noEmit + vite build + 主进程编译，EXIT 0。
- 镜像：`python/` ↔ `resources/python/` 13 个文件 `cmp` 全一致。

## 已登记差异（不违反上游一致性铁律）
1. **宽基份额同步（2026-12-18 已修正）**：此前误判「上游 tag `1.0.0` 缺 `app/data/sources/etf_share_source.py`（发布缺陷）」。经用户 m02534 指出并核实：该文件在上游工作区实际存在（untracked，未被 tag 收录，但 tag `1.0.0` 的 `etf_share_service.py:18` 确实 import 它）。已照实际源码 1:1 移植为 `python/etf_share_source.py`，并按 `etf_share_service.sync_missing` 实现 `sync_shares_missing`；`broadBaseSync` 后台真实抓取并落库。
2. **拼音搜索（2026-12-18 已修正）**：两 venv 已装 `pypinyin` 0.55.0（上游依赖），`searchStocks` 恢复拼音首字母子串匹配（与上游 `get_pinyin_initials` 一致）。
3. 存储适配（对外字段不变）：`change_pct` 列全 NULL→读 `chg_pct`；`stock_daily` 无 `chg_10` 且 `chg_N` 列全 NULL→读 `chg_Nd`（COALESCE/NULL AS）；broadBaseMonitor 空库分支补 `index_code/change_windows/updated_at` 三键（非业务字段）。详见 schema-mapping.md §6。
