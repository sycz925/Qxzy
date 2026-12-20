# 数据库结构映射台账（MongoDB → SQLite）

> 强制规则见 `docs/architecture/electron-porting-contract.md` §4；本文件是**证据台账**，不是 Schema 设计稿。
> 唯一真相源：上游**实际 MongoDB 库**（集合/字段/索引/样本）+ 上游**实际代码**。上游/仓库文档可能过期，必须交叉核对。
> 当前状态：**31 个集合已全部按上游实际库核对并登记**（2026-12-18 增 `stock_alerts`）。字段集由全量 `$objectToArray` 聚合扫描得出，索引来自 `list_indexes()`；由 `tests/test_schema_fidelity.py`（95 项断言）持续守卫，上游更新后重跑即可发现偏离。
>
> 唯一例外：`sync_tasks` 在上游实际库中 2026-12-16 扫描为**空集合（0 文档）**，2026-12-18 重扫为 1 文档（11 字段，运行时瞬时任务）；字段集按上游写入代码补全为 21 列并登记为**已批准差异**（见 §5.1），`tests/test_schema_fidelity.py` 对该表始终按已批准字段集核对、不以瞬时快照为准；其余 30 个集合按实际库全量扫描。
>
> **不属于 tag `1.0.0` 的上游工作区新增（已批准例外）**：上游工作区（未提交，不属于 tag）新增了 `stock_alerts` 集合与 `app/engine/stock_alert.py`、`watchlist_alert.py`、`tdx_status.py`、`daily_filters.py`、`stock_status_service.py`、`stock_status_repository.py`、`api/stocks.py` 相关端点及 `StockAlertPage.jsx` 等文件，实际库中已存在 `stock_alerts`（6,566 文档，16 字段，索引 `code_1_trade_date_1_reason_1`(unique) + `trade_date_-1_created_at_-1_code_1`）。经用户 m04567/m04653 指示按工作区实际源码 1:1 移植，作为已批准例外登记于 `docs/parity/upstream-version.md`。

## 0. 核对记录要求

每个集合在登记前必须完成（只读，不得写入/建索引/改数据）：

| 核对项 | 方法 | 记录内容 |
| :--- | :--- | :--- |
| 集合名 | `list_collection_names()` | 实际名称、是否存在 |
| 字段全集/类型 | **全量 `$objectToArray` 扫描/聚合**（禁止只抽样）+ 字段存在率 | 字段名、BSON 类型、缺失/null 情况；漏字段视为未核对 |
| 索引/唯一约束 | `list_indexes()` | 键、唯一性、部分索引、TTL |
| 样本 | `findOne()`/少量样本（脱敏） | 代表性结构（不含凭据） |
| 写入路径 | 上游实际源码 `file:line` | Repository/业务写入字段、更新操作符、默认值 |
| 读取路径 | 上游实际源码 `file:line` | 查询条件、排序、投影、聚合 |
| 代码交叉验证 | 上述并集 | 文档与代码/实际库冲突记录 |

> 若上游库不可访问：状态写“实际库未核验”，暂停结构定稿并上报 PM/用户；不得编造字段。

## 1. 集合 → 表登记表

> 核对方式：上游实际库**全量 `$objectToArray` 聚合扫描**（非抽样）+ `list_indexes()` + `estimated_document_count()`。
> 上游证据快照：`yuquant-electron/tests/upstream_schema.json`（由 `tests/gen_upstream_schema.py` 生成）。
> 校验测试：`yuquant-electron/tests/test_schema_fidelity.py`（95 项断言：表名集合、逐表字段、主键=唯一索引、非唯一索引覆盖）。

状态枚举：`未迁移` / `已迁移待核对` / `已核对` / `已批准差异`。

| 上游集合 | 桌面表 | 状态 | 字段数 | 主键（=上游唯一索引） | 附加索引（照搬上游） | 上游文档数 |
| :--- | :--- | :--- | ---: | :--- | :--- | ---: |
| `accounts` | `accounts` | 已核对 | 9 | account_id | (_id) | 1 |
| `backfill_progress` | `backfill_progress` | 已核对 | 8 | 无 | (_id) | 18 |
| `base_data_daily` | `base_data_daily` | 已核对 | 19 | date | (_id) | 3,151 |
| `etf_alerts` | `etf_alerts` | 已核对 | 15 | code, trade_date, reason | (_id); (trade_date, created_at, code) | 2,006 |
| `etf_basics` | `etf_basics` | 已核对 | 4 | code | (_id) | 214 |
| `etf_daily` | `etf_daily` | 已核对 | 48 | stock_code, trade_date | (_id); (trade_date) | 241,439 |
| `etf_share_daily` | `etf_share_daily` | 已核对 | 7 | 无 | (_id) | 7,263 |
| `holidays` | `holidays` | 已核对 | 3 | 无 | (_id) | 15 |
| `index_basics` | `index_basics` | 已核对 | 7 | code | (_id) | 9 |
| `index_daily` | `index_daily` | 已核对 | 24 | stock_code, trade_date | (_id); (trade_date) | 41,967 |
| `index_pe_daily` | `index_pe_daily` | 已核对 | 3 | code, date | (_id) | 3,594 |
| `industry_map` | `industry_map` | 已核对 | 5 | 无 | (_id) | 14 |
| `market_daily` | `market_daily` | 已核对 | 9 | trade_date | (_id) | 3,151 |
| `monthly_summary` | `monthly_summary` | 已核对 | 8 | 无 | (_id) | 6 |
| `positions` | `positions` | 已核对 | 35 | position_id | (_id); (account_id, status); (stock_code) | 40 |
| `sector_basics` | `sector_basics` | 已核对 | 10 | 无 | (_id) | 430 |
| `sector_daily` | `sector_daily` | 已核对 | 46 | stock_code, trade_date | (_id); (trade_date) | 534,169 |
| `stock_basics` | `stock_basics` | 已核对 | 13 | stock_code | (_id); (market) | 5,242 |
| `stock_daily` | `stock_daily` | 已核对 | 55 | stock_code, trade_date | (_id); (trade_date) | 12,333,489 |
| `stock_restricted_release` | `stock_restricted_release` | 已核对 | 10 | 无 | (_id) | 15,073 |
| `stock_status_daily` | `stock_status_daily` | 已核对 | 8 | type, code, trade_date | (_id); (type, trade_date, day, week, month) | 720,122 |
| `stock_alerts` | `stock_alerts` | 已批准例外（工作区新增，用户已批准移植） | 16 | code, trade_date, reason | (_id); (code, trade_date, reason)(unique); (trade_date, created_at, code) | 6,566 |
| `stock_xdxr` | `stock_xdxr` | 已核对 | 3 | stock_code | (_id) | 5,230 |
| `strong_sector_daily` | `strong_sector_daily` | 已核对 | 17 | trade_date, sector_code | (_id); (trade_date) | 1,012 |
| `sync_tasks` | `sync_tasks` | **已批准差异** | 21 | task_id | (_id); (updated_at) | 0 |
| `system_config` | `system_config` | 已核对 | 3 | 无 | (_id) | 4 |
| `tdx_servers` | `tdx_servers` | 已核对 | 5 | 无 | (_id) | 14 |
| `watchlist` | `watchlist` | 已核对 | 5 | code, type | (_id) | 18 |
| `watchlist_alerts` | `watchlist_alerts` | 已核对 | 18 | code, trade_date, reason | (_id); (trade_date, created_at, code) | 120 |
| `weekly_reviews` | `weekly_reviews` | 已核对 | 22 | account_id, period, period_start | (_id) | 11 |
| `weekly_summary` | `weekly_summary` | 已核对 | 13 | 无 | (_id) | 27 |

**结论**：31 个集合 ↔ 31 张表，字段名 1:1，无缺失、无多余、无重命名；21 张表有主键（对应上游唯一索引），10 张表无主键（上游本就没有唯一索引，不臆造）；13 个非唯一索引全部照搬。`sync_tasks` 的 21 列是**已批准差异**（上游集合当前为空，按写入代码补全，见 §5.1），`stock_alerts` 为上游工作区未提交新增（用户已批准按实际源码移植，见 §5.2），其余 29 张表的字段集与实际库全量扫描一致。

> 注：上表「上游文档数」为 2026-12-16 只读复核的 `estimated_document_count()` 快照；上游每天都在同步，数值会随时间增长，结构核对以字段/索引为准。

## 5.2 已批准例外：`stock_alerts`（上游工作区未提交新增，用户 m04567/m04653 指示移植）

- 上游实际库 `stock_alerts` 6,566 文档，16 字段：`code, name, type, trade_date, close, close_raw, chg_pct, amount, reason, week_status, month_status, created_at, status, ene_ma, ene_upper, ene_lower`。
- 桌面 SQLite 表同名同列，主键 `(code, trade_date, reason)` 对应上游唯一索引；非唯一索引 `(trade_date, created_at, code)` 对应上游 `trade_date_-1_created_at_-1_code_1`。
- 写入方为 `python/stock_alert.py`（`scan_alerts`/`check_latest`/`backfill_alerts`/`recheck_after_close`），字段与上游 `app/engine/stock_alert.py` 一致；`close_raw` 来自 `stock_daily.close_raw`（上游同样缺键时取 None，与上游行为一致）。
- 测试：`tests/test_schema_fidelity.py` 以重新生成的 `tests/upstream_schema.json` 全量核对；`tests/test_stock_alert.py` 40/40。

## 5.1 已批准差异：`sync_tasks`（方案 A，用户已批准）

- **批准日期**：2026-12-16（用户经问答工具选择「方案 A：按代码补全 21 列并修正类型」）
- **背景**：上游 `yuquant.sync_tasks` 集合在 2026-12-16 扫描时为**空集合（0 文档）**（2026-12-18 重扫为 1 文档 11 字段，运行时瞬时任务），仅能确认两个索引（`task_id` 唯一、`updated_at` 非唯一）。若严格按某次实际库快照，桌面端表只能有 0/11 列，无法支撑任务系统，也与上游写入代码不符。
- **证据（上游 tag `1.0.0` 实际代码，非工作区未提交内容）**：
  - `app/data/task_manager.py`：`create_task` / `create_task_with_steps` / `update_task_progress` / `complete_task` / `fail_task` / `cancel_task` / `_sync_task_to_doc`（字段 `task_id, name, status, steps, sources, message, error, created_at, updated_at, current_step, total_count, completed_count, failed_count, skipped_count, current_stock, current_stock_name, failed_stocks`）
  - `app/server/repositories/task_repository.py`：`create_task` / `update_task_progress` / `update_step_progress` / `complete_task` / `fail_task` / `cancel_task`（字段 `task_id, name, status, steps, created_at, updated_at, current_step, total_count, completed_count, failed_count, skipped_count, current_stock_name, completed_at, failed_at, cancelled_at`，`result` 经 `update_task_progress(**kwargs)` 写入）
  - `app/server/api/factors.py`、`app/server/services/factors_service.py`、`app/server/orchestrators/one_click_orchestrator.py`、`app/server/orchestrators/daily_recalc_orchestrator.py`、`app/server/api/etf.py`：写入 `result`、`current_step`、`current_stock_name` 等
  - `app/server/factories/market_aggregator.py`、`app/server/main.py`：`clear_all` / 启动清理（`delete_many({})`）
- **21 列并集**（17 个历史字段 + 4 个代码新增字段）：

  | 列 | SQLite 类型 | 依据 / 语义 |
  | :--- | :--- | :--- |
  | `task_id` | TEXT | 主键，对应上游唯一索引 `task_id` |
  | `name` | TEXT | 任务名 |
  | `status` | TEXT | 所有写入路径均为字符串枚举 `pending/running/completed/failed/cancelled`（旧 DDL 误为 INTEGER） |
  | `steps` | TEXT (JSON) | 步骤列表 |
  | `sources` | TEXT (JSON) | 数据源映射 |
  | `message` | TEXT | 进度/完成消息 |
  | `error` | TEXT | 失败原因 |
  | `created_at` | TEXT (ISO) | BSON datetime / ISO 字符串，统一存 TEXT |
  | `updated_at` | TEXT (ISO) | 同上 |
  | `current_step` | INTEGER | 当前步骤序号 |
  | `current_stock` | TEXT | 多态：int 百分比 / str 代码 / str 日期 / null，统一存 TEXT |
  | `current_stock_name` | TEXT | 当前标的名称 |
  | `total_count` | INTEGER | 总数 |
  | `completed_count` | INTEGER | 完成数 |
  | `failed_count` | INTEGER | 失败数 |
  | `skipped_count` | INTEGER | 跳过数 |
  | `completed_at` | TEXT (ISO) | TaskRepository 写入；旧 DDL 误为 REAL |
  | `failed_stocks` | TEXT (JSON) | `[{stock_code, stock_name, error, time}]` |
  | `failed_at` | TEXT (ISO) | TaskRepository 写入 |
  | `cancelled_at` | TEXT (ISO) | TaskRepository 写入 |
  | `result` | TEXT (JSON) | TaskRepository `update_task_progress(result=...)` 写入 |

- **差异内容**：① 字段集 17 → 21（补 `failed_stocks`、`failed_at`、`cancelled_at`、`result`）；② 类型修正 `status` INTEGER→TEXT、`current_stock` INTEGER→TEXT、`completed_at` REAL→TEXT。仅补字段/修类型，**不改字段名、不改主键、不改索引**。
- **桌面实现**：`yuquant-electron/python/db.py` 的 `sync_tasks` DDL（21 列）；`init_db()` 新增 `_sync_column_types()`（SQLite 不能 `ALTER COLUMN TYPE`，检测到声明类型与 `SCHEMA_SQL` 不一致时用 `_rebuild_table()` 重建并保留数据）。
- **测试基线**：`tests/test_schema_fidelity.py` 的 `CODE_EVIDENCED_FIELDS['sync_tasks']` 登记上述 21 列，仅对空集合生效；主键/索引仍来自 `tests/upstream_schema.json`。
- **上游更新后**：若 `sync_tasks` 有文档落库，重新生成 `tests/upstream_schema.json` 并用实际库字段复核，届时差异应可收窄或取消；在此之前保持已批准差异状态。

## 2. 单集合详细登记模板（复制使用）

### 集合：`<collection_name>` → 表：`<table_name>`（状态：<未迁移/已迁移待核对/已核对/已批准差异>）

- 上游实际库核对日期：
- 实际库核对结果：集合存在 ☐ / 不存在 ☐；字段数：___；索引数：___
- 上游代码写入路径：`<path:line>`、`<path:line>`
- 上游代码读取路径：`<path:line>`、`<path:line>`

| 上游字段 | BSON 类型 | SQLite 列 | SQLite 类型 | 约束/默认 | 空值语义 | 来源（实际库/代码/文档） |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| | | | | | | |

- 主键/唯一键：
- 上游索引 → SQLite 索引：
- 排序/分页/更新语义：
- 规范化拆分（如有）：上游路径 ↔ 子表 ↔ 组装规则：
- 差异与批准记录：
- 对拍报告：`docs/parity/<file>`（输入、期望、实际、结论）

## 3. 通用约定（绑定契约，细节以契约 §4 为准）

- 集合名 = 表名，字段名 = 列名，不重命名。
- 日期（`trade_date` 等）：TEXT，定宽零填充 `YYYYMMDD`；字典序 = 日期序；保持上游比较语义，禁止用日期函数改变语义。
- 布尔以 0/1 存储但读写语义为 bool；缺失值保持 `null`；RPS 数据不足保持 `-1`。
- 唯一约束/upsert 幂等键必须与上游一致；索引应覆盖上游高频查询路径。
- 允许的物理规范化（如 `{year, dates:['MM-DD']}` 拆为子表）必须登记读写映射并通过 round-trip 对拍。
- Electron 独有表/配置使用 `desktop_` 前缀并在此登记，不得改变业务字段或业务默认值。
- 业务 SQL 只允许出现在 Repository/存储适配层。

## 4. 结构核对清单（每个集合验收用）

- [ ] 表名与上游集合名一致
- [ ] 列名覆盖上游实际字段全集（含代码写入但当前样本缺失的字段）
- [ ] 类型映射正确（string/int/float/bool/datetime/array/object）
- [ ] 唯一键/主键语义一致
- [ ] 索引覆盖上游查询与唯一约束
- [ ] 空值/缺失语义一致（不填默认值）
- [ ] 日期为 `YYYYMMDD` 零填充
- [ ] 上游查询 ↔ SQLite 查询结果/排序一致
- [ ] 样本数据对拍一致
- [ ] 迁移/导入幂等（重复执行不产生重复或覆盖错误）
- [ ] 报告已写入 `docs/parity/` 并在此链接

## 5. 待办

- [x] 只读核对上游实际库集合清单并登记（30/30）
- [x] 按集合补全字段/索引核对（95 项断言通过）
- [ ] 为每个集合建立**数据级**对拍用例（当前完成的是结构级）
- [x] 处理历史文档中字段名与上游不一致的示例（已按实际库修正）
- [ ] 上游新增集合时重跑 `gen_upstream_schema.py` 并扩展 `migrate_from_yuquant.py` 的 `COLLECTION_ORDER`（`gen_upstream_schema.py` 按 `list_collection_names()` 动态扫描，无硬编码清单；`migrate_from_yuquant.py` 的 `COLLECTION_ORDER` 才需要手工加新集合）
- [x] 上游 dirty/untracked 的 `stock_alerts` 相关改动：用户 m04567/m04653 指示按工作区实际源码移植（已批准例外），已登记 §5.2 与 `docs/parity/upstream-version.md`

## 6. 行情数据读取适配（`python/market_data.py`，tag `1.0.0`）

SQLite 表/列名保持与上游集合/字段 1:1；以下只登记**读取侧**已登记适配，不新增业务字段、不写库：

| 上游语义 | 桌面实际情况 | 适配方式 | 对外契约影响 |
| :--- | :--- | :--- | :--- |
| `DailyBar.change_pct` 取 `chg_pct` | `stock_daily`/`etf_daily`/`index_daily` 的 `change_pct` 列全 NULL，真实值在 `chg_pct`；`sector_daily` 有 `chg_pct` 无 `change_pct` | `COALESCE(change_pct, chg_pct)`（先非空优先，等价上游权威字段）；板块直接取 `chg_pct` | 无，字段名保持 `change_pct` |
| `get_stock_rps` 投影 `chg_10/20/50/120/250` | `stock_daily` 无 `chg_10` 列、`chg_20/50/120/250` 列全 NULL，真实值在 `chg_10d/20d/50d/120d/250d`；其余日线表只有 `chg_*d` | `_rps_columns()`：`COALESCE(chg_N, chg_Nd) AS chg_N`；仅有 `chg_Nd` 时 `chg_Nd AS chg_N`；两者皆无时 `NULL AS chg_N`（等价 Mongo 缺字段） | 无，对外仍是上游字段名 `chg_N` |
| ETF `volume` = `vol×100` | 桌面 `etf_daily.vol` 同样以「手」计 | 与上游 `build_daily_bars::_normalize_volume` 一致：`vol×100`；`data_type` 只影响 `vol_ma` 系数（`vol>0` → 100，`vol` 缺失且 `volume>0` → ETF=1） | 无 |
| `search_stocks` 拼音首字母 | 上游 `get_pinyin_initials` 依赖 `pypinyin`；桌面两个 venv 均已安装 pypinyin 0.55.0 | 与上游一致：`_get_pinyin_initials` 缓存 lazy_pinyin(style=FIRST_LETTER) 拼接后子串匹配，拼音命中追加在 LIKE 结果之后并按 `code` 去重 | 无（与上游一致） |
| `broadBaseMonitor` 空库分支 | 上游空库返回无 `index_code/change_windows/updated_at` | 桌面补齐三字段以保持 RPC 固定结构 | ⚠️ 结构补齐（空库时多 3 键，非业务字段） |
| `broadBaseSync` 数据源 | 上游 `app/data/sources/etf_share_source.py`（工作区实际文件，tag `1.0.0` 的 `etf_share_service.py:18` import 引用；`sync_missing` 步骤照 `etf_share_service.py`） | 1:1 移植 `python/etf_share_source.py`（SSE `COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L` / SZSE `fund_jjgm` 翻页 / 万份×10000 / 代理绕过 / 重试）；`market_data.sync_shares_missing` 照 `sync_missing`：深市缺失日期 30 天切块、沪市缺失并集并发 6、`INSERT OR REPLACE` 落 `etf_share_daily`（delete+insert 幂等），两步任务 szse→sse | 无（与上游一致） |

对拍：`docs/parity/market-data-parity.md`，测试 `yuquant-electron/tests/test_market_data.py`（82/82）。

## 7. 日历/列表页读取适配（`python/calendar_db.py`、`list_pages.py`，tag `1.0.0`）

SQLite 表/列名与上游集合/字段 1:1；仅登记存储物理形态与 Mongo 查询语义的适配，不新增业务字段：

| 上游语义 | 桌面实际情况 | 适配方式 | 对外契约影响 |
| :--- | :--- | :--- | :--- |
| 数组字段（`sector_basics.stock_codes`、`sector_daily.pioneer/main_force/followers`、`weekly_summary.rule_position/position_consistency/sector_ranking` 等） | 列声明为 TEXT（部分声明为 REAL），实际以 JSON 文本存储 | `calendar_db` 读写时对以 `{`/`[` 开头的文本列 `json.loads` 解析，写时 `json.dumps`；`list_pages._decode_list`/`_maybe_json` 等价解析 | 无（对外仍为数组/对象）；`sector_daily.pioneer/main_force/followers` 三列的 JSON 文本形态在此登记 |
| 布尔（`is_disable`/`is_stage2`/`is_final`/`is_active` 等） | 0/1 INTEGER，少数列为 NULL（如 `stock_basics.is_disable` NULL 35 行） | `calendar_db` 写时 bool→1/0；查询 `$eq True/False` 按 1/0 比较；Mongo 的 `{is_disable:{$ne:True}}` 对 NULL 兼容（`is_disable IS NULL OR is_disable != 1`），`{field:False}` 不匹配缺失/NULL 行（等价 `= 0`） | 无 |
| `find(..., {'calendar_snapshot': {'$exists': True}})` | SQLite 无「字段存在」概念 | `calendar_db._where` 将 `$exists True` 译为 `col IS NOT NULL`（`$exists False` 译为 `col IS NULL`）；`calendar_repository.get_snapshots_range` 因此等价只返回有快照的行 | 无 |
| `find_running_by_stock_name('周总结\|周度')` 等 `$regex` 子串/交替匹配 | SQLite 无正则（未启用 regexp 函数） | `calendar_db._where` 对 `^前缀` 用 `LIKE '前缀%'`；对纯字面量 `a\|b` 交替用 `(col LIKE '%a%' OR col LIKE '%b%')` | 无（仅覆盖仓储实际使用的模式） |
| `update_one` 带点号路径（`steps.0.status`） | `steps`/`sources` 等列存 JSON 文本 | 任务进度更新走 `task_service`（`calendar_repos._TaskManagerAdapter` 适配 `update_task_progress`/`complete_step` 等语义）；`calendar_db` 对点号嵌套仅支持字面键名（含点列）与一层 dict，列表下标路径不支持（`steps.N.x` 由 `task_service` 直接改 JSON 完成） | 无 |
| `update_many` 返回 `modified_count` | `clear_snapshots` 依赖 `result.modified_count` | `calendar_db` 的 UpdateResult 提供 `modified_count/matched_count`（SQLite `changes`） | 无 |
| 涨跌停家数（`count_limit_moves_by_date` 用 Mongo `$switch` 管道） | SQLite 不支持管道 | `calendar_repository.count_limit_moves_by_date` 改写为等价 SQL：`CASE WHEN stock_code LIKE '688%' OR ... THEN 19.9 ...` + `SUM(CASE WHEN chg_pct >= thr THEN 1 ELSE 0 END)`，仅 `close>0` | 无（同一阈值：688/689/300/301→19.9%、4/8/92 前缀→29.9%、其余 9.9%；`calendar_repos` 中对应实现见 `python/calendar_repository.py`） |
| 交易日列表 `calendar:tradingDays` | 上游取 `index_daily(stock_code='000001', close>0)` distinct trade_date | `calendar_data` 直接用 SQL `SELECT DISTINCT trade_date ... WHERE stock_code='000001' AND close>0 [AND trade_date BETWEEN ? AND ?] ORDER BY trade_date` | 无 |
| `stock_daily.is_stage2` / `sector_daily.is_stage2` | 0/1 INTEGER，NULL 表示未计算（非 False） | `_b()`：NULL→None、0→False、1→True；`stage2 yes` 只匹配 1，`no` 匹配 0 与 NULL（等价 `is not True`） | 无 |
| `sector_daily` 无 `change_pct` 列 | 真实值在 `chg_pct` | `get_sector_list`/`get_sector_stocks`/`get_sector_detail` 直接取 `chg_pct`，对外键名 `change_pct`（照上游 `doc['change_pct'] = doc.pop('chg_pct')` 的输出形态） | 无 |
| `stock_basics.market` 类型 | 桌面迁移后多为 TEXT `'SH'/'SZ'`，少数脏值 int（与上游实际库一致：5,227 str + 15 int） | 不转换，按上游原样输出；对拍脚本 `tmp/parity_list_pages.py` 做类型归一化比较 | 无（上游实际库同样混合） |

## 8. 市场监控/分析读取适配（`python/calendar_db.py` aggregate 子集 + `market_*` 模块，工作区实际源码）

表/列名与上游集合/字段 1:1（无新增表、无重命名）；登记 Mongo 聚合与批量写语义的适配，测试 `tests/test_market_review.py`（39/39）：

| 上游语义 | 桌面实际情况 | 适配方式 | 对外契约影响 |
| :--- | :--- | :--- | :--- |
| `collection.aggregate([$match, $group, $sort, $limit])` | SQLite 无聚合管道 | `calendar_db._run_aggregate` 翻译：`$match`→WHERE（复用 `_where`）、`$group._id`（None/字段）→GROUP BY、累加器 `$sum`(1/`$列`/`$cond` 嵌套)/`$max`/`$min`/`$avg`/`$push`→SQL；`$sort`/`$limit` 照搬；`json_group_array` 解 JSON 为数组；表达式型 `$group._id` 抛 `NotImplementedError`（未用） | 无（同一输出结构；`$group._id: None` 保留 `_id: None` 键与上游一致） |
| `$cond`/`$gt`/`$gte`/`$lt`/`$lte`/`$eq`/`$ne`/`$and`/`$or`/`$not`/`$ifNull` | SQLite CASE WHEN | `_accum_expr_sql`/`_operand_sql`/`_field_expr_sql` 逐层翻译，SELECT 占位参数先于 WHERE 参数 | 无（数值口径不变） |
| `bulk_write([UpdateOne(..., upsert=True)], ordered=False)`（`market_review.bulk_write_base`） | SQLite 无批量 upsert 语义 | `calendar_db.bulk_write` 支持 UpdateOne/InsertOne/DeleteOne，逐条走 `update_one(upsert=True)` | 无 |
| `from pymongo import UpdateOne`（`market_review.py:179`） | 桌面无 pymongo | 改为 `from calendar_db import UpdateOne` | 无 |
| `deepseek_analyst._limit_counts` 的 `$switch` 涨跌停聚合 | SQLite 无 `$switch` | 等价 SQL：`CASE WHEN stock_code LIKE '688%' ... THEN 19.9 ...` + `SUM(CASE WHEN chg_pct >= thr THEN 1 ELSE 0 END)`（阈值同 §7），仅 `close>0` | 无 |
| `tm.create_task(name='AI 综合研判')`（`market_review.generate_ai_analysis:541`） | 桌面 `_TaskManagerAdapter` 原仅有 `create_task_with_steps` | 补 `create_task(name, steps=None)` → `task_service.create_task(name, steps or [])` | 无（任务结构/序列化与上游 `_serialize_task` 一致） |
| `sector_daily.amount_pct`/`close_pct` 列 | 早期 DDL 曾声明 TEXT | `db.init_db` 迁移时已对齐为 REAL（应用库迁移日志：sector_daily/stock_daily 列类型对齐）；`calendar_db` 读回数值 72.0 | 无 |
| `market_analysis` 的 `update_time` | `find_one(sort=[('update_time',-1)])` 返回 ISO 字符串 | `market_analysis.py:249` 用 `hasattr(_ut,'isoformat')` 守卫：字符串原样返回，datetime 才 `isoformat()`（修 `'str' object has no attribute 'isoformat'`） | 无 |
| `market_review` 实时补算写 `base_data_daily` | 沙箱下应用库只读 | 冒烟在只读应用库只测读路径；`base-data(cr5/bti)`/`sector-detail` 的写路径需在 danger-full-access 下验证（`attempt to write a readonly database` 为沙箱限制非代码缺陷） | 无 |
| `system_config.value` 的 bool（`deepseek_time_limit`，上游 Mongo 原生 bool） | 桌面 TEXT 列：旧版以 `str(bool)`→`'False'` 写入，`json.loads('False')` 失败读回字符串，导致 `settings:deepseekGet.enabled` 非 boolean | `python/settings.py`：`_config_set` 用 `json.dumps` 序列化 bool（写 `false`）；`_config_get` 兼容历史 `'True'/'False'` 字符串→bool | 无（对外恢复 boolean，与上游 `get_config` 原生 bool 一致） |
| `{'field': {'$ne': None}}`（Mongo：字段存在且非 null 才匹配；`market_signals.py:649` 的 `pe_ttm` 回退、`deepseek_analyst.py:485` 的 `bti` 查询） | `calendar_db._where` 原译成 `(col IS NULL OR col != ?)`，`col != NULL` 恒 NULL → 只匹配 NULL 行；与 `$exists:True`（`col IS NOT NULL`）相与恒假 → 桌面 880003/880823 `pe_ttm` 显示 `-` | `$ne` 且值 `None` 时译为 `col IS NOT NULL`；非 None 保持原式；`$exists:True` 维持 `col IS NOT NULL` | 无（恢复 Mongo 语义；`$exists/$ne` 过滤结果与上游 Mongo 一致） |

## 9. 解禁/数据恢复/策略/产业地图读取适配（2026-12-19）

表/列名与上游集合/字段 1:1（无新增表、无重命名）；登记 Mongo→SQLite 语义适配：

| 上游语义 | 桌面实际情况 | 适配方式 | 对外契约影响 |
| :--- | :--- | :--- | :--- |
| `stock_restricted_release.release_date` 为 `YYYY-MM-DD` 横杠格式 | 桌面同格式（future 解禁日） | `restricted_release_repository` 用 `substr(release_date,6,2)` 取月、`BETWEEN 'YYYY-MM-01'/'YYYY-MM-31'` 查详情；不套 `YYYYMMDD` 规范化 | 无 |
| `upsert_many`（去重键 stock_code+release_date+release_type） | 上游 Mongo 无唯一索引，先查后写 | 仓储手工去重（SELECT 存在则 UPDATE 否则 INSERT），上限 15073 条迁入 | 无 |
| `industry_map.keyword` 缓存 | 桌面 `industry_map` 5 列已存在（chain/generated_at/industry/keyword/overview） | `update_one(upsert=True)` 按 keyword 定位；JSON list/dict 由 `calendar_db` 自动序列化为 TEXT | 无 |
| `get_stock_code_by_name` 的 `$regex` 包含匹配 | `calendar_db.$regex` 字面量分支→`LIKE '%...%'` | 中文公司名按「包含」匹配（`$options:'i'` 被忽略，SQLite LIKE 默认大小写不敏感） | 无 |
| `strategy_names` 系统配置（`system_config` 集合） | 桌面 `system_config` 3 列（key/value/update_time） | `settings._config_get/_config_set`（bool/list/dict 用 json.dumps），`strategy_service` 重命名时清 `_RESULT_CACHE`/`_MATCH_CACHE` | 无 |
| `LEGULEGU_TOKEN` 实时 PE 令牌（上游 pydantic Settings 环境变量，不入 Mongo） | 桌面 `system_config` key=`legulegu_token`（value 为 token 字符串） | `settings:leguleguGet/leguleguSet`（`settings._config_set` 写 `system_config`，空串清除）；`factories/index_factory._get_legulegu_token()` 优先环境变量 `LEGULEGU_TOKEN`、其次该配置键；无配置返回空串（与上游未配置分支等价） | 无（Electron 配置适配，不改业务字段） |
| `data_gap_service` `iter_workdays`/`get_status` | 桌面 `holidays.filter_workdays` | 按上游口径：期望最新交易日=工作日16:00后取当天否则前一交易日；缺>2天锁定；`recover` 走 `execute_recovery()`（照上游，2026-12-19 起已接线） | 无 |

## 10. 持仓风控读写适配（tag 1.0.1，2026-12-19）

集合/表与字段 1:1（`accounts`/`positions`/`stock_daily`/`etf_daily`/`weekly_reviews`/`system_config`），无新增表、无改名。仅登记 Mongo→SQLite 语义适配：

| 上游语义 | 桌面实际情况 | 适配方式 | 对外契约影响 |
| :--- | :--- | :--- | :--- |
| `adjust_account_cash` 用 `$inc {current_cash: delta}` | SQLite 无 `$inc` | `calendar_db._apply_update` 识别 `$inc`，生成 `col = COALESCE(col, 0) + ?`（同时支持点号嵌套路径与 upsert 合并）；已用临时库验证 100000→101234.56 | 无（数值口径一致，None 按 0 起算与 Mongo `$inc` 对空字段行为一致） |
| `get_latest_bars` 用 `$sort{stock_code:1, trade_date:-1}` + `$group{_id:'$stock_code', doc:{$first:'$$ROOT'}}` | SQLite GROUP BY 无法表达“组内第一条” | `calendar_db._run_aggregate_first`：`ROW_NUMBER() OVER (PARTITION BY stock_code ORDER BY stock_code ASC, trade_date DESC)=1` + `json_object(所有列)` 还原 `$$ROOT`；`doc.pop('_id')` 后输出 `{code: bar}`；已用临时库验证两只标的各取最新日期 | 无（`$$ROOT` 全部字段原样返回，布尔字段按 `_BOOL_FIELDS` 还原） |
| `positions.status` 存字符串 `'OPEN'/'CLOSED'`，但列声明 INTEGER | SQLite 动态类型允许文本 | `calendar_db._BOOL_FIELDS` 不含 `positions.status`，读写均不做类型转换；真实应用库核对：17×str:OPEN、23×str:CLOSED | 无 |
| `ensure_indexes()` 运行时 `create_index(unique=True)` | 桌面在 `db.py` SCHEMA_SQL/INDEX_SQL 已建同名表与主键/索引 | `position_repository.ensure_indexes()` 直接 `return`（幂等，无重复建索引） | 无 |
| `SystemConfigRepository`（`system_config` 集合 get_config/set_config） | 桌面 `system_config(key, value, update_time)` 已存在 | 在 position_repository.py 内实现最小等价类，走 `get_db()['system_config']` 的 find_one/update_one(upsert)；键名与 value 序列化语义不变 | 无 |
| `app.data.manager.sync_codes_daily` 数据回填 | 桌面 `data_manager.sync_codes_daily` 已移植 | 2026-12-20 起 `position_service.ensure_position_data` 按上游真实调用（用户 m13491 要求持仓数据与功能同上游；不再走降级分支） | 无（数据补齐报告 `synced`/`failed` 同上游） |
| `find(..., {'summary.realized_pnl': 1, ...})` 子字段投影（`position_repository.list_period_reviews`） | SQLite 列为整份 JSON 文本，`_select_cols` 只能选整列 | `calendar_db._apply_nested_projection`/`_prune_nested`：对含 `.` 的投影键裁剪嵌套 dict 仅保留被投影子键（Mongo 子字段投影语义）；2026-12-20 使 `list_periods` 的 summary 键集与上游一致 | 无（只影响被投影的子字段，未投影列行为不变） |
| aggregate `$first:'$$ROOT'`（`position_repository.get_latest_bars`） | `json_object` 拼接的嵌套 JSON 文本列（`stage2_detail` 等）在 Mongo 是内嵌文档 | `calendar_db._run_aggregate_first` 对根字段值为 dict 时逐一 `_value_out` 解码（与 `_row_dict` 同语义）；2026-12-20 修 `get_position_detail`/`get_trajectory` 的 stage2_detail 由 str 还原 dict | 无（对外结构与 Mongo 一致） |

## 11. 六步更新管线读写适配（tag 1.0.1，2026-12-19）

集合/表与字段 1:1；本次新增 2 张上游集合对应表（`pipeline_timings`、`factor_meta`），均为上游实际存在集合，非桌面新造业务表。

| 上游集合 | 桌面表 | 字段/索引 | 核对结果 |
| :--- | :--- | :--- | :--- |
| `pipeline_timings`（tag 1.0.1 步骤耗时集合） | `pipeline_timings` | 10 列 task_id/task_name/step_key/step_name/trade_date/duration_seconds/timings/created_at/rss_mb/load；索引 created_at_desc/task_id_idx 照上游非唯一索引 | 上游快照 `tests/upstream_schema.json` 登记字段集一致 |
| `factor_meta`（stage2_detail 清理游标集合） | `factor_meta` | 2 列 pruned_before/updated_at；上游 3 文档（`stage2_prune:{etf_daily,sector_daily,stock_daily}`），无唯一索引 | 字段集一致；`_id` 业务键在桌面 calendar_db 映射为 rowid，按业务键 find_one 退化为每次初始化（仅性能降级，不影响清理正确性），已登记差异 |

| 上游语义 | 桌面实际情况 | 适配方式 | 对外契约影响 |
| :--- | :--- | :--- | :--- |
| `IndexFactory.sync_pe` 写 `index_pe_daily`（akshare PE_TTM） | 桌面 `index_pe_daily(code,date,pe_ttm)`，PK(code,date) | 上游 `drop()+create_index(unique)` → `delete_many({})`（PK 已保唯一）；`insert_many(ordered=False)` 照搬；factories 子代理临时库冒烟真实写入 3596 行/8 代码（000001/000016/000300/000688/000852/000905/399006/399106），最新 20261218 | 无（字段/口径一致） |
| `index_daily` 写入 `pymongo.UpdateOne` | 桌面 `calendar_db.UpdateOne` + bulk_write | NaN 归一、data_type='index'/data_source/update_time 语义照搬；`compute_index_ma` 走桌面 `index_trend.compute_index_ma` | 无 |
| `import_sector_codes` 按 Mongo `_id` 定位 | SQLite 无 `_id` 业务列 | 按业务主键 `code` 定位 | 无 |
| `factor_engine` stage2_detail 清理进度 `$set` 到 `factor_meta` | 桌面按 `_id` 业务键 find_one 退化为每次初始化 | 仅性能降级（每次从 keep 起算，只清上一交易日），清理结果正确；不 mock 成功 | 无 |

## 12. 一键更新同步链路修复（tag 1.0.1，2026-12-19）

数据恢复页复用一键更新链路；此前「报完成但数据未落库」导致 `base_data_daily.is_final` 水位不推进 → 缺口检测 `latest_complete_date` 停在旧日 → `locked` 恒 true（顶栏封锁 + 回首页途径消失 + 更新按钮常驻）。本次修复均为**类型/初始化/存储适配**，不改变指标口径与字段语义。

| 上游语义（tag 1.0.1） | 桌面实际情况 | 适配方式 | 对外契约影响 |
| :--- | :--- | :--- | :--- |
| `index_basics.market` 为 int（1/0），pytdx `get_tdx_index_daily` 只认 int | 桌面 SQLite 历史迁移把该列存成字符串 '1'/'0' | `_as_market_int()` 归一化（None/空/非法→1）；`get_sync_config()` 读出即归一化 | 无（上游本来就是 int） |
| `watchlist_alert` import 即初始化 TDX_SERVERS | 桌面 `TDX_SERVERS` 初始为空，指数同步路径从未 init | `_desktop_sync_index_pytdx` 入口幂等 `init_servers()`（try 回退无参） | 无（上游 import 即初始化，等价） |
| `index_trend.compute_index_ma` 用 `pymongo.UpdateOne` + `bulk_write_daily` 写 MA20/50/200 | 桌面无 pymongo bulk_write | 等价 SQL `UPDATE index_daily SET ma20/50/200 WHERE stock_code=? AND trade_date=?`；MA 算法、updated/skipped 口径照搬 | 无（列语义一致） |
| `factors_service._run_precompute_base_for_date` 写 `base_data_daily.is_final` 水位 + `market_daily` | 桌面此前误用 `market_data_service.precompute_market_daily`（只写 ma 占比+market_daily，不写 is_final） | 照搬上游 `_exchange_amount_sums`+`_run_precompute_base_for_date`（import 适配 calendar_db/get_task_manager/market_* 模块；tencent_mv 缺失→流通股本估算兜底同上游 except 语义）；`market_aggregator.precompute_base_data` 改调它 | 无（is_final/up_count/down_count/total_amount 字段与口径一致，水位恢复推进） |
| Mongo `$unset` 对不存在字段幂等 no-op | 桌面 market_daily 无 `signals` 列，此前抛 `NotImplementedError: 未知写入列` | `calendar_db._apply_update` 过滤未知列的 `$unset` | 无（Mongo 语义等价） |

对拍证据：`tests/test_one_click_sync.py`（22/22，固定夹具库，覆盖上述 5 处）；真实应用库端到端：16/17/18 三日跑完后 `latest_complete_date=20261218`、`locked=False`、`missing_count=0`。差异登记：`tencent/baostock` 数据源、akshare 新浪源 amount 恒 0（`_exchange_amount_sums` 兜底）均为上游同款依赖/兜底，非桌面新造。

## 13. 指数 PE_TTM 新方案（乐咕乐股 Token，2026-12-20 上游工作区实际源码）

用户 m13228 指示按上游当天工作区（未提交）的新设计同步移植；不改表结构，只登记存储适配。

| 上游语义 | 桌面实际情况 | 适配方式 | 对外契约影响 |
| :--- | :--- | :--- | :--- |
| Token 存 `system_config.key='legulegu_token'`（`get_config/set_config/delete_config`） | `system_config(key,update_time,value)` 无唯一索引；`position_repository.SystemConfigRepository` | 复用现有仓储，补 `delete_config(key)`→`collection.delete_one({'key':key})`（桌面上游 `calendar_repos.get_system_config_repo()` 单例） | 无 |
| 令牌优先级：设置页 config → `.env` `LEGULEGU_TOKEN` → `md5(YYYY-MM-DD)` 自动 | 桌面无 pydantic Settings | `legulegu_service._env_token()` 直接读进程环境变量 `LEGULEGU_TOKEN`（同名）；空串→自动 md5 | 无 |
| `index_pe_daily(code,date,pe_ttm)`：legulegu 实时写当日行、akshare 历史 `UpdateOne upsert` | 表 `index_pe_daily` PK(code,date)，列同上游 | `pymongo.UpdateOne`→`calendar_db.UpdateOne`；`coll.create_index(...unique=True)` → `calendar_db._Collection.create_index()` 空操作（桌面主键已保唯一，索引由 `db.py` SCHEMA_SQL/INDEX_SQL 建） | 无 |
| `index_basics.pe_ttm` 实时回填 | 同列已有 | 照搬 `update_one upsert=True` | 无 |
| `legulegu` 会话 UA/CSRF（bs4 解析 meta） | 桌面 venv 已装 bs4/requests | `requirements.txt` 追加 `beautifulsoup4>=4.12.0`；取不到 CSRF 仅告警不阻塞（同上游 try/except） | 无 |
| 前端 3 个 token 端点（GET/POST `/api/factors/config/legulegu-token`、POST .../test） | JSON-RPC | `factor:leguleguTokenGet` / `factor:leguleguTokenSave` / `factor:leguleguTokenTest`（取代 2026-12-19 临时加的 `settings:leguleguGet/leguleguSet`）；返回 `{success, configured, source, token_masked}` 等与上游一致 | 无（仅 RPC 名） |
