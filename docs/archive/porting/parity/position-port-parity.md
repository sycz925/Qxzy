# 持仓风控后端移植报告（上游 tag 1.0.1 → 桌面 Electron）

日期：2026-12-19｜范围：`app/engine/position_risk.py`、`app/server/{repositories,services,api}` 持仓链路 → `yuquant-electron/python/`。
原则：**只移植不重写**；仅做 import 适配与 MongoDB→SQLite 存储适配，业务逻辑/字段/算法/API 语义保持不变（上游工作区只读，全部源码经 `git show 1.0.1:<path>` 抽取）。

## 1. 移植文件清单

| 桌面文件 | 上游文件（tag 1.0.1） | 行数 | 处理 |
|---|---|---:|---|
| `python/position_risk.py` | `app/engine/position_risk.py` | 1213 | 纯计算，原样照搬，无需改 import |
| `python/position_repository.py` | `app/server/repositories/position_repository.py` | 369 | import 适配 + 内嵌最小 SystemConfigRepository + 单例 |
| `python/position_service.py` | `app/server/services/position_service.py` | 1621 | import 适配 + data manager 降级（见 §5） |
| `python/period_review_service.py` | `app/server/services/period_review_service.py` | 573 | import 适配（含 `_realized_rr_metrics`） |
| `python/position_data.py` | `app/server/api/position.py` | 251 | import 适配 + 追加 23 个 `rpc_*` 入口 |
| `python/calendar_db.py` | 桌面既有存储适配层 | — | 扩展 `$inc` 与 `$first`（见 §3） |
| `python/backend.py` | `app/server/main.py` + `api/position.py` | — | 新增 23 个 `position:*` 注册与转发 |
| `shared/ipc-contract.json` | — | — | pythonMethods 130 → 153（+23） |

所有新文件头均标注「照搬上游 tag 1.0.1 …，仅做 import/Mongo→SQLite 适配」。7 个改动的 `.py` 已逐字节镜像到 `resources/python/`。

## 2. import 适配明细

- `position_repository.py`：
  - `from pymongo import ASCENDING, DESCENDING` → 顶部 `ASCENDING=1; DESCENDING=-1`
  - `from pymongo.errors import DuplicateKeyError` / `from app.data.db import get_db` / `from app.server.repositories.base import BaseRepository` → `from calendar_db import DuplicateKeyError, get_db, BaseRepository`
  - `from app.server.repositories.system_config_repository import SystemConfigRepository` → 文件内最小等价类（`system_config` 集合 get_config/set_config）
  - `from app.data.db import get_db as _get_db`（accounts property）→ `from calendar_db import get_db as _get_db`
  - `ensure_indexes()` 的 create_index → `return`（表/索引由 `db.py` SCHEMA_SQL/INDEX_SQL 建立）
  - 末尾追加 `get_position_repo()` 单例
- `position_service.py`：
  - `from app.engine import position_risk as pr` → `import position_risk as pr`
  - `from app.server.repositories import get_position_repo, get_stock_status_repo` → `from position_repository import get_position_repo` + `from stock_status_repository import get_stock_status_repo`
  - 懒导入 `get_stock_status_repo`、`watchlist_alert.{get_tdx_status,get_weekly_tdx_status,get_monthly_tdx_status}`、`holidays.is_workday`（3 处）→ 桌面同名模块
  - `app.data.manager.sync_codes_daily` → 显式降级（§5）
- `period_review_service.py`：`position_risk` / `position_repository` / `position_service` 三处 import 改桌面模块。
- `position_data.py`：`from fastapi import ...` → `from calendar_repos import APIRouter, HTTPException, Query`；`from pydantic import BaseModel, Field` → runtime 无 pydantic，文件内最小 shim（RPC 传 dict，模型仅保留类定义）；补 `Body` 占位 shim（上游文件未实际使用）；services import → `import position_service as svc` / `import period_review_service as prs`。

## 3. calendar_db 存储适配扩展

1. **`$inc`**：`_apply_update` 识别 `{$inc: {字段: delta}}`，SQL 为 `col = COALESCE(col, 0) + ?`；支持点号嵌套路径与 upsert 时的 incs 合并。上游唯一用法：`position_repository.adjust_account_cash` 的 `$inc {current_cash: delta}`。临时库实测 `100000 → 101234.56`。
2. **`$first` / `$$ROOT`**：`_run_aggregate` 检测到 `$first` 累加器转 `_run_aggregate_first`，用
   `ROW_NUMBER() OVER (PARTITION BY <$group._id> ORDER BY <$sort>)=1` + `json_object(全列)`
   精确等价上游 `$match → $sort → $group{$first:'$$ROOT'}`（SQLite 3.51 支持窗口函数）。上游唯一用法 `get_latest_bars`；临时库实测两只标的各返回最新交易日/收盘价。混合累加器、缺 `$sort`、表达式型 `$$ROOT` 均显式抛 `NotImplementedError`（上游未使用）。
3. **`status` 类型**：`positions.status` 列虽声明 INTEGER，但 SQLite 动态类型存储字符串；`calendar_db._BOOL_FIELDS` 不含 `positions.status`，读写不做类型转换。真实应用库核对输出为 `str:OPEN ×17`、`str:CLOSED ×23`，与上游一致。

## 4. 冒烟验证（真实应用库，只读绑定，未调用 init_db）

绑定 `db_module._db_path='/Users/yubo/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db'`：

| 调用 | 结果 |
|---|---|
| `svc.get_settings()` | OK：`{params:14键, defaults:14, bounds:10, choices:1, stored_keys:14}` |
| `svc.list_accounts()` | OK：1 个账户（account_id `a0080d6cd`） |
| `svc.list_positions()` | OK：40 条 |
| `svc.get_risk_alerts()` | OK：8 条 |
| `svc.get_dashboard(aid)` | OK：`{account:22键, positions:17, closed_count:23, alerts:8}` |
| `prs.list_periods(aid, 20, 'week')` | OK：3 个周期 |
| `prs.period_review(aid, None, False, 'week')` | OK：完整结算/质量/点评结构（save=False 未归档） |
| `repo.get_bar_ranges([...], 'stock')` | OK：`first/last/count`（3386/3355 根），`$min/$max/$sum` 通用聚合路径可用 |
| `rpc_settings/rpc_listAccounts/rpc_list/rpc_alerts/rpc_listPeriods` | OK，返回 svc/prs 原值 |
| `backend.JSONRPCServer().methods['position:settings']({})` | OK |

`import position_risk, position_repository, position_service, period_review_service, position_data, backend` 全部通过；7 个改动文件 `py_compile` 通过；临时库 `$inc`/`$first` 适配器测试通过。

## 5. NotImplementedError 与未移植依赖

- 新增 `NotImplementedError` 仅在 `calendar_db._run_aggregate_first` 的**不支持表达式型 `$group._id` / 混合累加器 / 缺 `$sort` / 非 `$$ROOT` 复杂表达式**分支；上游持仓链路未触发（实际只用字段型 `_id` + `$$ROOT` + 固定 `$sort`），全部读接口冒烟通过。
- `app.data.manager.get_data_manager` / `sync_codes_daily`（日线数据回填）：桌面无 data manager，**暂不可用**，不 mock 成功。`position_service.ensure_position_data` 改为显式 warning + 上游「初始化失败」分支同构返回（`failed` = 全部待补代码，`synced=[]`）。影响：建仓/卖出/刷新/看板/预警等读与计算链路不受影响；仅“自动补齐缺失日线”需要外部先完成数据同步（可用现有 `market:sync*` / 数据维护 RPC）。已在 SOURCE_MAP/schema-mapping 登记。
- 上游 `ensure_indexes` 用 pymongo `create_index`，桌面改为 no-op（索引由 DDL 建立），不涉及 `NotImplementedError`。

## 6. RPC 注册与契约

- `position_data.py` 定义 23 个 `rpc_*`，`backend.py` 注册 23 个 `position:*`（注册段与实现段各加，照 `watchlist_*` 模式），实测 `JSONRPCServer().methods` 中 `position:*` 数量 = 23。
- `shared/ipc-contract.json` 的 `pythonMethods` 实际原为 **130** 条（lead 预估 129），追加后 **153** 条，其中 position 23 条；JSON 解析校验通过。
- 成功返回约定：rpc_* 直接返回 svc/prs 原值（listAccounts/list/alerts 为裸数组，refreshAll 含 `data` 字段）；错误统一 `{success:false, status_code, message, preview?}`（保留上游 409/404 状态码与 `detail.preview` 语义），已同步前端代理 agent。

## 7. 对拍建议（尚未做逐值 upstream-vs-desktop 对拍）

1. **纯函数对拍**：用上游 venv 同时加载 `1.0.1:app/engine/position_risk.py` 与桌面 `position_risk.py`，固定 OHLC 夹具逐值比 `calc_atr`/止损止盈/建议股数/轨迹/执行质量评分等全部导出函数。
2. **仓储对拍**：同一固定账户/持仓/日线夹具，分别跑上游 Mongo 与桌面 SQLite 的 `list_accounts`/`list_positions`/`get_latest_bars`/`get_bar_ranges`/`adjust_account_cash`，逐字段比（含 None、`status` 字符串、浮点精度）。
3. **API 对拍**：同一真实账户 `a0080d6cd`、同一固定日期，上游 FastAPI 与桌面 23 个 `position:*` RPC 逐端点比响应结构与数值；重点 `dashboard`/`preview`/`periodReview(save=False)`/`getBar`/`trajectory`。
4. **写入路径**：在**桌面临时库**（非应用库）跑建仓→部分卖出→撤回→全平→删除全流程，核对 current_cash 与 positions 状态机；上游同样流程在只读取证环境下用固定夹具跑，比对最终集合快照。
5. **回归卡口**：`npm run typecheck`、`npm run lint`、`npm run check:mirror`、`./run.sh test`（本代理按指示未运行 `./run.sh test`，由主任务统一执行）。注意：`check:mirror` 当前在 `calendar_data.py`/`calendar_repos.py`/`db.py`/`strong_stock_*` 上存在**与本任务无关的历史不一致**，需由负责这些文件的代理同步后整体通过；本任务涉及的 7 个文件已逐字节镜像。

## 8. 2026-12-20 持仓数据对齐 + 实际库逐值对拍（用户 m13491）

用户 m13491：「持仓的数据及功能要保持一样，现在数据不一样」。核对上游实际 Mongo 与桌面应用库后，先对齐数据、再修 2 处存储适配缺陷，最后做同输入逐值对拍。

### 8.1 数据对齐（上游只读 → 桌面应用库，脚本留在 `yuquant-electron/tmp/`）

| 表 | 对齐前 | 对齐后 | 说明 |
|---|---:|---:|---|
| `accounts` | 1 | 6 | 上游多 5 个测试/主账户（af39cefe0/a5406e508/addbc0882/a76ffe692/a48087617），共享 a0080d6cd 余额也更新（158754.5） |
| `positions` | 40 | 52 | 缺 12 个 position_id、共享 40 条中 235 字段陈旧（快照/卖出门/时间戳） |
| `stock_status_daily` | 731345 | 731636 | 上游 2026-12-16 19:16:54 全量重算过；桌面为 12-14/12-15 旧值 → 买入评分「顺势」13 只持仓不同（如 600276@20261201 上游 蓝绿蓝 vs 桌面旧 蓝红蓝）。验证算法一致：桌面 `compute_status_for_dates(['20261201'],'stock')` → 600276 `('蓝','绿','蓝')` 同上游，故仅数据陈旧 |
| `weekly_reviews` | 12 | 13 | 桌面缺 `('a0080d6cd','week','20261207','20261213')`，其余 12 行内容陈旧 → `list_periods` 上游 5 桌面 4 |

- 同步脚本：`tmp/sync_positions_20261220.py`（accounts/positions 全量替换，备份 `tmp/backup_accounts_positions_20261220.json`）、`tmp/sync_status_reviews_20261220.py`（stock_status_daily + weekly_reviews，备份 `tmp/backup_status_reviews_20261220.json`）；写入后回读 rows 数与上游一致，accounts/positions 逐字段回读 0 差异。
- 口径：Mongo→SQLite 时 datetime→`isoformat()`、bool→0/1、dict/list→JSON 文本；stock_status_daily 的 `month` 列声明 INTEGER 实存文本（原有现象）。
- 同轮代码修复（见下）后 `list_periods` summary 与上游键集一致。

### 8.2 代码修复（均为 Mongo→SQLite 存储适配，不改业务逻辑）

1. `python/calendar_db.py::_run_aggregate_first`：`$first:'$$ROOT'` 的 `json_object` 结果里，根字段值为 dict 时逐项 `_value_out` 解码（与 `_row_dict` 同语义）→ 修复 `get_position_detail`/`get_trajectory` 的 `stage2_detail` 返回 str 而非 dict（334 → 222 失败）。
2. `python/calendar_db.py::_apply_nested_projection` / `_prune_nested`：`_Cursor._fetch` 支持 Mongo 子字段投影（`'summary.realized_pnl': 1` 等）→ 只保留被投影的子键（`list_period_reviews` 投影 summary 的 4 个字段）→ 修复 `list_periods` summary 键集（222 → 0 失败）。
3. `python/position_service.py::ensure_position_data`：桌面 `data_manager.sync_codes_daily` 已存在 → 恢复上游真实调用，不再走「未移植降级」分支。

### 8.3 逐值对拍（`tmp/parity_position_20261220.py`，上游 venv 同进程加载上游 Mongo 与桌面 SQLite）

- 覆盖：`list_accounts`（6）、`list_positions`（全量/OPEN/CLOSED/每个账户）、`get_dashboard`（每个账户）、`get_risk_alerts`、`get_settings`、抽样 4 个 `get_position_detail`+`get_trajectory`、`list_periods(a0080d6cd,20,'week')`。
- 归一化（不改语义）：datetime→isoformat；浮点容差 1e-6；dict 双方去掉值为 `None` 的键（SQLite 全列 NULL vs Mongo 缺键，已知语义差）；列表按 `position_id` 对齐后比（Mongo 与 SQLite 对 buy_date 并列顺序未定义）。
- 结果：**对拍断言 36007 项，失败 0 项**，EXIT=0；日志 `yuquant-electron/tmp/parity_position_20261220.log`。失败数收敛：修复前 334 → `$first` 嵌套 JSON 解码后 222 → 数据对齐后 5（余下均为 list_periods summary 键差）→ 子字段投影后 0。
- 复现：
  ```
  cd /Users/yubo/Desktop/work/study/YuQuant && PYTHONDONTWRITEBYTECODE=1 ./venv/bin/python \
      /Users/yubo/Desktop/work/study/YuQuant-Desktop/yuquant-electron/tmp/parity_position_20261220.py
  ```

### 8.4 卡口

- `npm run check:mirror`：90 文件逐字节一致（镜像 `calendar_db.py`/`position_service.py`）。
- `npm run typecheck` exit 0；`npm run lint` 通过（129 文件）；`npm run build` exit 0。
- `./run.sh test` EXIT=0，21 个测试脚本合计 917 项全通过、0 失败（日志 `yuquant-electron/tmp/fulltest_position_20261220.log`；run.sh usage 计数同步校准 967→917）。

### 8.5 范围外已知数据差（本轮未改，非持仓域）

同一时点上游 Mongo 与桌面应用库还有：`etf_alerts`(2030/1800)、`stock_alerts`(6575/57)、`watchlist`(19/18)、`watchlist_alerts`(122/100)、`weekly_summary`(28/27)、`industry_map`(15/14)、`pipeline_timings`(45/55)、`stock_daily`(12343931/12343932)、`index_pe_daily`(1216/1603)、`factor_meta`(3/35)。这些属于各自页面/任务运行后的数据状态差，本轮的「持仓一致」只处理 accounts/positions/stock_status_daily/weekly_reviews。
