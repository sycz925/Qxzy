# 数据维护功能对拍报告

- 日期：2026-12-17
- 上游基线：tag `1.0.0` @ `4625565`（只读，dirty worktree 不纳入）
- 桌面实现：`yuquant-electron/python/data_maintenance.py`、`src/SettingsPage.tsx`、`src/{CompareDataModal,ImportSectorModal,StockDiagnoseDialog}.tsx`、`src/api/factorApi.ts`
- 对拍原则（AGENTS.md §0.7）：同一固定输入，上游实际代码 vs 桌面实现输出一致

## 1. 上游取证（实际代码 file:line）

| 功能 | 上游端点 / 实现 | 说明 |
|---|---|---|
| 次新股对比任务 | `app/server/api/factors.py:541` `compare_stocks` + `app/server/services/factors_service.py:494` `_run_compare_stocks_task` | pytdx 次新股板块 vs 本地 stock_basics，补全名称后写入任务 `result` |
| 板块对比任务 | `app/server/api/factors.py:554` `compare_sectors` + `app/server/services/factors_service.py:566` `_run_compare_sectors_task` | pytdx 概念板块 vs 本地 sector_basics，区分新增（无代码）/待更新（成分股 set 变化） |
| 对比结果 | `app/server/api/factors.py:799` `compare_status` | 返回 `{success,status,step,progress,result,error}` |
| 板块导入 | `app/server/api/factors.py:587` `import_excel`（含 `_parse_concept_txt`） | 预览：新增/重复/无成分股/无效代码；正式导入：pytdx 日线验证→insert→bulk upsert→派生字段 |
| 个股/板块导入 | `app/server/api/factors.py:845` `import_stocks` / `:942` `import_sectors` | 后台 pytdx 日线同步 / 成分股 set 比对更新 |
| 个股诊断 | `app/server/api/factors.py:1002` `diagnose_stock_basics` + `app/server/services/stock_diagnose_service.py`（478 行） | 四步：names / shares / delisted / basics |
| 日线写入与派生字段 | `app/data/db.py:298` `bulk_upsert_daily_data` + `app/engine/factor_engine.py:308` `_calc_*` | ON CONFLICT DO UPDATE，保持派生列语义 |

前端参照：`app/client/src/pages/Settings.jsx:45-157`（状态/回调）、`:239-273`（按钮区）、`:313-336`（弹窗挂载）；`components/settings/{CompareDataModal,ImportSectorModal,StockDiagnoseDialog}.jsx`；`api/factorApi.js`。

## 2. 桌面实现对照

### 2.1 Python 后端（`python/data_maintenance.py`）

- 对比：`compare_start(kind)` / `compare_status(task_id)` / `_run_compare_stocks_task` / `_run_compare_sectors_task`，任务结果存入既有 `sync_tasks.result`（21 列方案 A，已批准差异）。
- 诊断：`STEP_KEYS=('names','shares','delisted','basics')`、`SHARE_RECONNECT_EVERY=500`、`SHARE_BATCH_SIZE=500`、`SHARE_DIFF_RATIO=0.001` 照搬；`_normalize_name`/`_split_st`/`_decide_name_fix`/`classify_delist`/`diagnose_names`/`diagnose_shares`（6 线程 + 100 只/chunk）/`diagnose_delisted`/`diagnose_basics` 逐行移植。
- 进度：`task_service.update_progress` 扩展 `step_idx/step_completed/step_total`，实现上游「步骤进度 + 任务进度」两段式语义。
- 板块导入：`_parse_concept_txt` 照搬（txt 分号聚合 / xlsx openpyxl / xls xlrd+tab / 其他 sep=None，code/name 列名匹配，Excel `=".."` 剥壳，invalid/skipped/no_data 分类）；正式导入后台验证 pytdx 日线（250 根）后 insert + bulk upsert + 派生字段重算。
- 个股/板块导入：`import_stocks`（重复跳过 + 后台 pytdx 300 根日线同步）、`import_sectors`（成分股 set 比较决定 update/insert）。
- 复用 `bulk_upsert_daily_data` 与 `_calc_all_derived_fields`，保持写入列与派生口径一致。

### 2.2 前端

- `SettingsPage.tsx`：数据对比/诊断/导入板块按钮接 `maintenance:*` RPC；对比与诊断走 TaskCenter（`kind:'compare'` / `'stock-diagnose'`），`onDone` 调 `compareStatus` 填结果，`onFailed` 提示；`diagnosing` 从 `activeTasks` 派生。
- 三个弹窗组件与上游 1:1（控件、文案、统计项、列表、按钮条件）。
- 进程适配差异：multipart 上传 → base64（`factorApi.importSectorCodes(file, preview)` 用 FileReader）。

## 3. 对拍方法与结果

`tests/test_data_maintenance.py` 用上游 venv 运行，**同一进程同时加载上游实际代码与桌面实现**，对纯逻辑逐值比：

- 常量 7 项（STEP_KEYS/NAMES、SHARE_* ×3、DELIST_* ×2）
- `_normalize_name` 8 例、`_split_st` 6 例、`_decide_name_fix` 7 例（桌面 + 上游各比一次 = 14 断言）、`_market_of`/`_market_of_tdx` 6 code ×2、classify_delist 7 例、`_parse_concept_txt` 1 例
- 结果：**59 通过 / 0 失败**（含 4 项回归守卫）

桥接层 `tests/test_python_bridge.cjs` 增加 4 项 maintenance 参数矩阵（compareStatus / importStocks 空 / importSectors 空 / importSectorCodes 空预览），防止前端传参形态与后端 handler 不匹配（回归上次 `listIndices(keyword=)` 类问题）：31/31 通过。

全量 `./run.sh test`：381 项全部通过（IPC19 + 后端23 + pytdx22 + 日历22 + Schema92 + 设置20 + ETF列表14 + ETF真实库6 + 任务中心25 + ETF因子23 + 数据维护59 + 桥接31 + 渲染25）。

## 4. 已批准/记录差异

1. **multipart → base64**：Electron IPC 不支持 FormData 透传，`importSectorCodes` 用 FileReader base64；文件内容与解析语义不变。
2. **复用 sync_tasks.result**：桌面无独立任务表，对比结果存既有 `sync_tasks.result` 列（方案 A 已批准）；对外 `compareStatus` 返回结构 1:1。
3. **Alert `title` 怪癖**：上游 `StockDiagnoseDialog` 把提示写在 antd Alert 不存在的 `title` prop（实际渲染为根节点 title tooltip）；桌面用 `{...({title} as any)}` 复现同一可见行为。
4. **诊断进度两段式**：桌面用 `update_progress(step_idx=...)` 单调用实现上游 update_step_progress + update_task_progress 两段式；序列化 output 一致。

## 5. 外部服务依赖说明

- 个股诊断的 `baostock`（名称/退市/上市日期）已加入 `python/requirements.txt`（`baostock>=0.9.0`）并装入两处 venv；板块/次新股对比与板块导入依赖 pytdx 在线服务器，与上游同源。
- 这些任务依赖外网/行情服务器，无法固定输入离线对拍；对拍覆盖其**纯决策逻辑**，任务编排/状态流转由 `tests/test_task_center.py` + 桥接测试覆盖。

## 6. 结论

数据维护三功能按上游 tag `1.0.0` 实际代码移植完成，纯逻辑 59/59 对拍一致，桥接参数矩阵与全量测试通过。未新造业务字段/接口/算法；未修改上游项目/库。

## 7. 发现并修复的集成缺陷（非上游逻辑差异）

实现期发现 `compare_start` / `diagnose_start` 自行 `uuid4()` 作为 task_id 传给后台线程，但 `task_service.create_task()` 内部又生成另一个 task_id 写入 `sync_tasks` —— 两者不一致会导致前端轮询 `not_found`、进度与结果永远看不到（纯函数对拍覆盖不到，属集成层缺陷）。已改为使用 `create_task()` 返回值，并在 `tests/test_data_maintenance.py` 加 4 项回归守卫（patch Thread + create_task，断言返回 task_id 一致），防止复发。此修复不改变上游任何业务语义。
