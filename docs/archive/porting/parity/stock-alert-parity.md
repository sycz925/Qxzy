# 股票预警记录 · 对拍报告

- **日期**：2026-12-18
- **用户指令**：m04567「日历每日详情市场监控和市场分析、股票预警记录还没有做。看看还没有没有遗漏的」；目标 m04653
- **上游基准**：tag `1.0.0` @ `4625565590f5259febac1bfe9db49719ba38d1be`；本项依赖上游工作区未提交新增文件（`app/engine/stock_alert.py`、`watchlist_alert.py`、`tdx_status.py`、`daily_filters.py`、`stock_status_service.py`、`stock_status_repository.py`、`api/stocks.py` 预警端点、`app/client/src/pages/StockAlertPage.jsx`、`stock_alerts` 集合）——经用户指示按工作区实际源码为准移植，已批准例外（登记于 `docs/parity/upstream-version.md` 与 `docs/database/schema-mapping.md` §5.2）
- **桌面工作区**：`/Users/yubo/Desktop/work/study/YuQuant-Desktop`

## 1. 范围

| 层 | 上游 | 桌面 |
| :--- | :--- | :--- |
| 引擎 | `app/engine/stock_alert.py`（384 行）+ `watchlist_alert.py` + `tdx_status.py` + `daily_filters.py` | `yuquant-electron/python/stock_alert.py` + `watchlist_alert.py` + `tdx_status.py` + `daily_filters.py`（由原文件抽取，仅换 import；`backfill_alerts` 聚合改等价 SQL） |
| 服务/仓储 | `stock_status_service.py`、`stock_status_repository.py`、`holidays.py`（`last_trade_day_of_month`/`is_last_trade_day_of_month`/`prev_month_last_trade_day`） | `python/stock_status_service.py`、`stock_status_repository.py`、`holidays.py` 追加 |
| 表 | `stock_alerts`（16 字段，唯一索引 code+trade_date+reason，索引 trade_date/created_at/code） | 同名同列，PK `(code, trade_date, reason)`，索引 `(trade_date, created_at, code)`（`db.py` / `calendar_db.py` 适配） |
| RPC | `api/stocks.py` GET `/stocks/alerts`、POST `/alerts/check`、POST `/alerts/backfill` | `stock:alertList`/`stock:alertCheck`/`stock:alertBackfill`（`backend.py` → `stock_alert.get_alerts/check_latest/backfill_alerts`）；契约 85→88 |
| 页面 | `app/client/src/pages/StockAlertPage.jsx`（190 行）+ `api.js::stockAlertApi` | `src/StockAlertPage.jsx` + `.d.ts` + `src/api/stockAlertApi.ts`；路由 `/stocks/alerts` |

## 2. 对拍证据

### 2.1 引擎真实库对拍（上游 Mongo vs 桌面临时 SQLite）

- 脚本：`tmp/parity_stock_alert.py`（上游 venv 运行，`PYTHONDONTWRITEBYTECODE=1`；上游 `stock_alert.get_alerts` 读 Mongo `yuquant.stock_alerts`，桌面 `stock_alert.get_alerts` 读 `tmp/stock_alert_parity.db`，由上游文档全量灌入）
- 结果：**12/12 PASS**（分页 page 1/2/1000、日期区间 start/end、分类 red/green/ene/ma/全部、page_size 200）
- 总票数一致：6566；`20261101+` 807；`end_date=20261216` 6547；`20261201~20261216` 147；red 1886；green 1553；ene 3127
- 归一化（非逻辑差异）：①SQLite 全列 NULL vs Mongo 缺键 → 比较前去掉值为 None 的键；②同一 `(trade_date, created_at, code)` 并列次序在两端均不稳定 → 并列组内按 reason 排序后比；③`created_at` 截到秒比较

### 2.2 固定夹具库测试

- `tests/test_stock_alert.py`：**40/40**（12 个交易日夹具；000001 末日 close 8.0/成交额 25 亿 → ENE 下轨 8.918/上轨 10.878/ma 9.8；000002 成交额恰 20 亿 → 阈值 `$gt` 边界不参与；000003 不触发 ENE）
- 覆盖：`scan_alerts`/`check_latest`（候选筛选、字段齐全、幂等、`window_days`）、`get_alerts`（total/red/green/ene 分类/未知分类 ValueError `未知的筛选分类: ma`/日期过滤/分页/排序、page/page_size 回显）、`recheck_after_close`（收盘前 `{'checked':0,'skipped':'before_close'}`；收盘后 checked=2 valid=1 invalid=1 → 000002 成立 status=1、000003 失效 status=2）、`get_recent_alerts`（倒序）、`backfill_alerts`（by_reason/window_start/window_end=20261201/幂等新增 0）
- 已修正的桌面适配点：
  1. fixture `stock_daily` 无 `close_raw` 列（上游同样无）→ 夹具去掉该列；`close_raw` 取 None（与上游 Mongo 缺键一致）
  2. `calendar_db` 原不支持 `_id` 投影/过滤 → 显式投影 `{'_id': 1}` 时以 SQLite `rowid` 作为 `_id` 返回，`_where` 支持 `_id` → `rowid`（上游 `recheck_after_close` 按 `_id` 更新原样运行）
  3. `backfill_alerts` 中上游 aggregate（`$match trade_date $in → $group by reason`）在 `calendar_db` 抛 NotImplementedError → 等价 SQL `SELECT reason AS _id, COUNT(*) AS n FROM stock_alerts WHERE trade_date IN (...) GROUP BY reason`

### 2.3 结构对拍

- `tests/upstream_schema.json` 增 `stock_alerts`（16 字段 + 2 索引 + 6566 文档，全量 `$objectToArray` 扫描实际库）
- `tests/test_schema_fidelity.py`：**95/95**（原 92 项 + stock_alerts 相关）

## 3. 集成验证

- `stock:alertList` / `stock:alertCheck` / `stock:alertBackfill` 已注册（`backend.py`，契约 `shared/ipc-contract.json` 88 个 pythonMethods）；`test_ipc_contract.py` 21/21
- 桌面应用库 `stock_alerts` 表由 `db.init_db()` 建出（`python/db.py:1033-1052`）；应用库当前无该表是因为尚未迁移，应用启动 `db:init` 后建表
- 前端 `StockAlertPage.jsx` 由 `App.tsx` 路由 `/stocks/alerts` 渲染，`npm run typecheck` 通过

## 4. 差异与例外

| # | 项 | 说明 |
| :--- | :--- | :--- |
| 1 | 上游工作区未提交新增纳入移植 | 用户 m04567/m04653 指示按工作区实际源码为准（已批准例外），无自行新造业务 |
| 2 | `backfill_alerts` 聚合改等价 SQL | 桌面存储适配层不支持 aggregate 管道，同口径 GROUP BY 替换，返回值与上游一致 |
| 3 | `created_at` 时区 | 上游写入 BJ_TZ aware ISO（`+08:00`）；桌面 calendar_db 写 datetime→isoformat 保留 aware 文本，比较/排序一致 |

## 5. 剩余（不在本报告验收内）

- 市场监控 `MarketMonitor.jsx` / 市场分析 `MarketAnalysis.jsx`（大盘研判 `market_review` 其余端点 + `market_signals`/`market_sectors`/`market_ai` 服务）— 进行中
- 自选股页面/预警页、持仓、策略、解禁、产业地图、test-index、数据恢复、App 壳组件 — 待办（目标 m04653 后续轮次）
