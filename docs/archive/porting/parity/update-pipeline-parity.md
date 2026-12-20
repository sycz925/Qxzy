# 六步更新管线移植对拍报告（2026-12-19）

## 1. 范围与来源

唯一真相源：上游 tag `1.0.1` commit `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（只读 `git show` 抽取）。桌面文件均带「照搬上游 tag 1.0.1」头注释。

| 桌面文件 | 上游对应 | 行数 | 状态 |
| :--- | :--- | :--- | :--- |
| `python/update_pipeline.py` | `app/server/services/update_pipeline.py` | 739 | 1:1（4 处显式降级，见 §3） |
| `python/orchestrators/{base,one_click_orchestrator,daily_recalc_orchestrator,monthly_recalc_orchestrator,__init__}.py` | `app/server/orchestrators/*` | 132+625+188+53+49 | 1:1（AST 比对除 `_check_xdxr_drift` 外方法体逐字一致） |
| `python/factories/{__init__,base,index_factory,market_aggregator,sector_factory,stock_factory}.py` | `app/server/factories/*` | 66+74+884+178+377+519 | 1:1（import/存储适配，见 §3） |
| `python/etf_sync_service.py` | `app/server/services/etf_sync_service.py` | ~110 | 1:1（import 适配） |
| `python/alert_recheck_service.py` | `app/server/services/alert_recheck_service.py` | ~50 | 1:1（import 适配） |
| `python/one_click_update_api.py` / `sync_window.py` | `app/server/api/one_click_update_v2.py` / `calendar.py` | — | RPC 入口适配 |
| `python/data_manager.py` / `factor_engine.py` / `perf_stats.py` / `pipeline_timing_service.py` / `task_repository_adapter.py` | 上游同名模块 | — | 前置依赖子集 |

## 2. 对拍结果

- **RPS 引擎 4 组全 PASS**：真实 5221 只×5 字段 26003 rank、合成边界 48 条、target_date 单日、递归边界；SQLite 冒烟 260 交易日全过。
- **PE 同步实测**（factories 子代理临时库 `tmp/factories_smoke.db`，不碰应用库）：`SyncResult(success=True, message='PE同步完成')`，`index_pe_daily` 真实写入 3596 行/8 代码（000001/000016/000300/000688/000852/000905/399006/399106），最新 20261218，样例 `{'code':'000852','date':'20261218','pe_ttm':24.01}`；非 mock、非 NotImplementedError。
- **六步管线测试 16/16 通过**（`tests/test_update_pipeline.py`，固定夹具库）：步骤定义/按日 calc_chg/calc_rps/calc_data/强势预警/多日顺序/耗时统计/漂移检查；`_desktop_index_factory()` 返回真实 `IndexFactory` 单例（非 mock/占位），`sync_pe` 签名与上游一致。
- **一键更新 RPC 实测**：`oneClickUpdate:start` 返回真实 `task_id`（非占位）。

## 3. 差异与降级（全部显式，禁止 mock 成功）

1. `stock_status_service.refresh` 桌面无 `progress_callback`/`collect_stats`：先按上游签名调用，仅对签名 TypeError 降级，补发 0/100 进度并记录真实墙钟耗时，**不伪造** by_kind_stats。
2. `stock_alert.scan_alerts` / `watchlist_alert.scan_alerts` 桌面缺 `dates`：最新交易日降级 `max_dates=1`；历史日显式 `NotImplementedError`（第 6 步非阻塞记录后继续）。
3. `precompute_base_data` → 真实 `factories.get_market_aggregator()`（内部 `market_data_service.precompute_market_daily`）；`timings` 子项回填缺失（已登记差异）。
4. **已解除**：原阻塞项 `sync_pe` 缺失——factories 1:1 移植后已改为真实 `factories.get_index_factory()`，PE 真实写入，不再抛 NotImplementedError；测试 `test_index_factory_not_mock_when_no_pe_impl` 已改为 `test_index_factory_uses_real_factories`。
5. **已解除**：2026-12-19 用户提供 `legulegu_token` 并接入桌面配置——`factories/index_factory._get_legulegu_token()` 改为优先环境变量 `LEGULEGU_TOKEN`、其次 `settings:_config_get('legulegu_token')`（由新增 `settings:leguleguGet/leguleguSet` 写入桌面 `system_config`）；已在该配置键写入 token 并验证工厂读到真实值，实时 PE 分支可用；历史 PE 仍走 akshare 真实补齐。
6. 桌面无 tencent_source/baostock → 指数同步 fallback 仅 pytdx + akshare，缺源真实返回失败（不伪造）。
7. `etf_sync_service.sync_etf_share_stage` 依赖 `etf_share_service.sync_missing` → `market_data.sync_shares_missing`（函数改名）；潜在行为差异：上游 workers 默认 4 vs 桌面 `_SSE_MAX_WORKERS=6`，调用点未显式传参（待评估，已登记）。
8. `alert_recheck_service` 动态 `__import__` → 静态 import（语义等价）；按上游原函数 `refresh_latest_if_stale`/`recheck_after_close` 直接使用，未用 refresh/scan_alerts 替代以免改变算法语义。
9. `syncTimeCheck` 按钮禁用未做（窗口由后端强制，已登记差异）。
10. `factor_meta` 表 `_id` 业务键在桌面 calendar_db 映射为 rowid，按业务键 find_one 退化为每次初始化（仅性能降级，清理结果正确）。
11. **已解除**：`data_recovery:recover` 原显式暂不可用——随六步更新管线移植，`data_gap_service.get_one_click_orchestrator()` 改为委托 `orchestrators.get_one_click_orchestrator()`，backend `dataRecovery:recover` 照上游 `api/data_recovery.py::start_recovery` 真实调用（取消运行任务→`execute_recovery()`）；无缺失交易日返回 `success=False`（不伪造）；测试 `test_data_recovery.py` 第 6 组改为 mock 验证真实管线接线（37/37）。App.tsx 同步补齐上游数据缺口锁定（checkDataGap 60s 轮询 + locked 时顶栏隐藏/缺失天数入口/设置页 Alert/其它页 Navigate 到 /data-recovery）。
12. **已批准差异（用户 m11172 明确要求）**：① 顶部入口隐藏范围——上游 `chromeHidden` 同时隐藏导航链接/搜索/TaskIndicator/一键更新，桌面此前只隐藏 slogan/缺失入口，本轮补齐（Logo 在 locked 时指向 /data-recovery，仅保留设置按钮 + 健康状态）；② 锁定阈值——`data_gap_service.get_status()['locked']` 由上游 `len(missing) > MAX_ALLOWED_MISSING_DAYS`（缺3天才锁）改为 `>=`（缺2天即锁），对外 `max_allowed=2` 语义保留；阈值经 ask_user_question 由用户明确选择「按我说的，缺2天就锁定」，`test_data_recovery.py` 补缺2天锁定断言（37→40）。非上游 bug 修正，属用户指令优先的已批准差异。
13. **已修复（用户 m11281 报障「同步数据失败: calendar_db 未知列: index.trade_date」）**：桌面 `data_manager.get_collection(data_type)` 此前直接 `get_db()[data_type]`，漏掉上游 `app/data/db.py:24-29 COLLECTION_MAP`（stock→stock_daily/sector→sector_daily/index→index_daily/etf→etf_daily）简写映射；orchestrator 同步步骤 `dm._count_final_records('index', date)` 传简写 'index' → 查表 'index' → calendar_db 报未知列 → 步骤1同步失败。本轮照搬上游 `:44-49` 映射与未知类型 `ValueError('未知数据类型: X')`；`tests/test_update_pipeline.py` 新增 `CollectionMapTest` 3 项回归（16→19）；四类型真实库计数验证正常（stock 5221/sector 280/index 8/etf 214 @20261216）。
14. **已修复（用户 m11446/m11451 报障「同步数据失败: sync_stocks 20261217 成功 0/5226（跳过 5226），疑似 pytdx 数据源故障」）**：实际 PyTdX 数据源正常（实测 000001 返回 20261215/16/17 三日数据），根因是桌面 `data_maintenance.py` 的 `bulk_upsert_daily_data`/`_calc_percentile_fields` 用到 `np.array/np.mean` 与 `pd.Series/pd.DataFrame` 但文件未 import numpy/pandas（上游 `app/data/db.py:310` 在函数内懒导入 numpy），抛 `NameError: name 'np' is not defined` 在线程池内被吞成 skipped → 5226 只全部跳过并被哨兵判为数据源故障；另 `data_manager._get_xdxr_fingerprint` 用 `MARKET_SH/MARKET_SZ`（上游 `manager.py:24` 从 pytdx_source 导入）桌面漏导入，xdxr 指纹获取 warning 后返回 None。本轮照上游补 `import numpy as np`/`import pandas as pd`（data_maintenance 顶部）与 `from pytdx_source import MARKET_SH, MARKET_SZ`（data_manager 顶部）；实测 `_sync_single_stock('000001')` 由 skipped 变 success 且三日数据落库（close 11.91/11.85/11.78, is_final=1）；`tests/test_update_pipeline.py` 新增 `SyncImportTest` 3 项（19→22）。**全量端到端验证（用户 m11527 要求「测试好了再交付」）：真实应用库 5191 只启用股票单日同步 20261217，耗时 197.6s，结果 success 5076 / fail 0 / skipped 10（数据源 pytdx），20261217 is_final 落库 5181 条；100 只小批量复核 96 success / 2 skipped；确认「为何只有个股报错」= ETF 20261217 已有 214 只完整数据直接跳过同步不触发该路径、板块/指数数量少（280/8）无 5226 并发规模。** 注意：Electron dev 模式 Python 后端为 `spawn` 常驻子进程（`electron/main.ts:60-68`，加载 `resources/python/backend.py`），源码改动后须**重启应用**才会加载修复后的代码；用户 9:39PM 启动的旧进程仍跑修复前代码，故界面仍报跳过——重启后即恢复。

15. **用户 m11584 重启后报「sync_stocks 20261218 成功 0/5226（跳过 5226），疑似 pytdx 数据源故障」诊断**：重启后 `np/pandas` 修复已生效——20261217 成功落库 5181 条（`chg-stock ['20261217'] 5181 条, 28秒`），报错日期已推进到 **20261218**（新的一天）。经取证：①PyTdX 数据源对 20261218 有数据（000001 返回 1 行），桌面 `tdx_servers` 表 29 个服务器加载正常；②`sync_daily_data` 同进程连续三天复现（16/17 因 count≥threshold 跳过、18 耗时 171.6s success 5088/skipped 5）与 100 只小批量（98 成功）均正常，**独立进程无法复现"0/5226 全跳过"**；③真正的数字来源是 `get_enabled_codes()` 返回 **5226**（`{'is_disable': {'$ne': True}}` 含 35 只 `is_disable=NULL`，而 orchestrator 的 expected 用 `{'is_disable': False}`=5191），且 `sync_daily_data` 用 `threshold=len(stock_codes)*0.95=4964` 与 orchestrator 的 `4931` 口径不一致；④核心 bug：**当 `sync_daily_data` 因"数据已完整"整体跳过时返回 `success=0/skipped=5226`，orchestrator 哨兵（`one_click_orchestrator.py:611` `_success==0 and _skipped/_total>0.9`）无法区分"数据已完整跳过"与"数据源故障"，误报为 pytdx 故障**。此口径错位为上游 tag 1.0.1 固有（`app/server/orchestrators/one_click_orchestrator.py:586` 同逻辑，仅 `drift_dates` 豁免），桌面未改动。**当前处置**：20261218 现已落库 5186 条（≥4931 orchestrator 阈值），`_count_final_records('stock', d)` 三日均≥threshold，用户再点「更新数据」时 orchestrator 会直接跳过同步、不再进入 sync_stocks、不再报错；20261218 数据已完整。登记为「上游固有边界 + 数据部分存在时触发」的观察项，未擅自改上游逻辑（遵循铁律 §0.8 上报）。

## 4. 卡口

- `np run check:mirror`：87 文件逐字节一致（含子目录）
- `./run.sh test`：24 层全绿（六步更新管线 22 项，含 CollectionMapTest 3 项 + SyncImportTest 3 项回归；`test_calendar_data.py` 的 fillAiAnalysis 断言由「显式失败」改为「真实 RPC 透传（桩验证）」）
- `npm run typecheck` / `npm run lint` / `npm run build`：见最终卡口记录

## 5. 复现

```bash
cd /Users/yubo/Desktop/work/study/YuQuant-Desktop/yuquant-electron
PYTHON_VENV=resources/python/.venv/bin/python
$PYTHON_VENV tests/test_update_pipeline.py           # 22/22
$PYTHON_VENV tests/test_calendar_data.py             # 40/40
./run.sh test                                        # 全量
bash scripts/check-python-mirror.sh                  # 87 文件一致
```
