# 上游 Tag 开发版本台账

> 唯一可编辑入口：`config/upstream-version.json`
> 上游工作区（只读）：`/Users/yubo/Desktop/work/study/YuQuant`
> 桌面工作区：`/Users/yubo/Desktop/work/study/YuQuant-Desktop`
> 强制规则见根 `AGENTS.md` 与 `docs/architecture/electron-porting-contract.md` §12。

## 当前开发版本

| 配置项 | 值 | 含义 |
| :--- | :--- | :--- |
| `current_development_tag` | `1.0.1` | 已完成移植的上游 tag |
| `planned_development_tag` | `1.0.1` | 下一步要开发的上游 tag |

当前两者相同：按 `1.0.1` 开发/核对。`1.0.0..1.0.1` 增量（持仓功能、强股快照、数据恢复、六步更新管线 factories/orchestrators/update_pipeline、TradeTriangle 等）已全部补齐；2026-12-19 已将 `current_development_tag` 更新为 `1.0.1`。

## Tag 解析记录

| 日期 | tag | 指向提交（commit） | 提交时间 | 说明 |
| :--- | :--- | :--- | :--- | :--- |
| 2026-12-15 | `1.0.0` | `4625565590f5259febac1bfe9db49719ba38d1be` | 2026-12-15 22:06:30 +0800 | 当前开发 tag（annotated，tag 对象 `8ac45eec5f926ca3f94637f3ad4b3bb94e399dbc`；须用 `1.0.0^{commit}` 解析）；提交标题：`feat: 策略模块、语录轮播与管理、强板块/新高标记、提醒与多页面优化` |
| 2026-12-16 | `1.0.0` | `4625565590f5259febac1bfe9db49719ba38d1be`（未变） | 同上 | `sync_tasks` 空集合方案 A 续接：开始/结束均复核 tag 解析一致；工作区 dirty 59 项，证据见 `docs/parity/upstream-baseline.md` |
| 2026-12-18 | `1.0.0` | `4625565590f5259febac1bfe9db49719ba38d1be`（未变） | 同上 | ETF 三页面 + 行情数据 RPC 收尾；`config/upstream-version.json` 两 tag 均为 `1.0.0`（`<current>..<planned>` 无差异）。**经用户指示（m02534）例外读取工作区 untracked 文件 `app/data/sources/etf_share_source.py`**：该文件未被 tag 收录，但 tag `1.0.0` 的 `app/server/services/etf_share_service.py:18` 实际 import 它，属上游运行代码；按实际源码 1:1 移植为 `yuquant-electron/python/etf_share_source.py` 并在 `SOURCE_MAP.md` 登记。此项为已批准例外（偏离规则 5 的基线来源），非新增业务 |
| 2026-12-18 | `1.0.0` | `4625565590f5259febac1bfe9db49719ba38d1be`（未变） | 同上 | 股票/板块列表页 + 强势板块 + 板块详情 + 首页复盘日历/复盘详情（用户 m02732）：全部按 tag `1.0.0` 实际代码取证移植（`git show 1.0.0:...`）；`config/upstream-version.json` 两 tag 仍为 `1.0.0`；对拍/测试见 `docs/parity/list-pages-calendar-parity.md` |
| 2026-12-18 | `1.0.0` | `4625565590f5259febac1bfe9db49719ba38d1be`（未变） | 同上 | 股票预警记录 + 补齐遗漏功能（用户 m04567 / 目标 m04653）：上游工作区相对 tag 1.0.0 有 84 项未提交改动（55 修改 + 29 未跟踪），其中 `stock_alerts` 集合（实际库 6,566 文档）、`app/engine/stock_alert.py`、`watchlist_alert.py`、`tdx_status.py`、`daily_filters.py`、`stock_status_service.py`、`stock_status_repository.py`、`api/stocks.py` 预警端点、`StockAlertPage.jsx` 等属于工作区新增。**经用户 m04567 明确点出「股票预警记录还没有做」并按实际源码为准指示，作为已批准例外按工作区实际源码 1:1 移植**（与 2026-12-18 `etf_share_source.py` 例外同类）；登记于 `SOURCE_MAP.md`、`docs/database/schema-mapping.md` §5.2 与 `docs/parity/stock-alert-parity.md`。`config/upstream-version.json` 两 tag 仍为 `1.0.0` |
| 2026-12-19 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f` | 2026-12-19 19:59:22 +0800 | 新 tag `1.0.1`（annotated，tag 对象 `18f54c542c5b26f78949a107d19be69fd6ac30d1`；须用 `1.0.1^{commit}` 解析）；提交标题 `feat: 交易金三角、预警与数据恢复、六步更新管线及性能优化 (v1.0.1)`。`config/upstream-version.json` 已设 `current=1.0.0` / `planned=1.0.1`。`1.0.0..1.0.1` 共 113 文件变更（含交易金三角 TradeTriangle、持仓 PositionPage/position_service/position_risk 改动、StockAlertPage/StrongStockPage/DataRecoveryPage 新增、六步更新管线 update_pipeline/pipeline_timing/perf_stats、强股快照 strong_stock_*）。**关键发现：上游工作区 = tag 1.0.1（`git diff --name-only 1.0.1` 为 0）**，此前按「工作区实际源码 1:1」移植的股票预警/市场监控/解禁/数据恢复等均已是 1.0.1 内容；本轮按用户 m10072 指示补齐 1.0.1 增量（持仓功能 + 强股快照前缀 + 移除桌面自造预警中心），完成后更新 `current_development_tag=1.0.1` |
| 2026-12-19 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | legulegu 实时 PE 令牌接入 + 数据恢复一键恢复解锁 + App 数据缺口锁定（用户 m10932/m10956）：按 tag `1.0.1` 上游语义，`factories/index_factory._get_legulegu_token()` 由「未配置空串」改为优先环境变量 `LEGULEGU_TOKEN`/其次 `system_config.legulegu_token`（新增 `settings:leguleguGet/leguleguSet` 2 RPC，已写入用户提供 token 并验证工厂读到）；`data_gap_service.get_one_click_orchestrator()` 与 backend `dataRecovery:recover` 由显式暂不可用改为照上游 `api/data_recovery.py::start_recovery` 真实调用（取消运行任务→`execute_recovery()`，无缺失返回 success=False 不伪造）；App.tsx 补齐上游数据缺口锁定（checkDataGap 60s 轮询 + locked 时顶栏缺失天数入口/设置页 Alert/其它页 Navigate 到 /data-recovery，DataRecoveryPage 接 status/onRefresh）。真实库 getStatus 判定 locked=True（本地 base_data_daily 只到 20261215，缺 20261216-18 三天；上游库到 20261218 故 locked=False）——桌面端正确反映本地数据缺失，锁定为期望行为而非 bug。`pythonMethods` 155→157；测试 `test_data_recovery.py` 40→37（第 6 组改 mock 验证真实管线接线），全量 878 项全绿、五卡口全过。差异登记见 `docs/parity/update-pipeline-parity.md` 第 3 节第 5/11 条 |
| 2026-12-19 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | 六步更新管线收尾（用户 m10285「凡是1.0.1该过的要一并补齐，功能性的逻辑都要保持一致」）：`factories/`（6 文件，sync_pe 真实写 index_pe_daily 3596 行/8 代码）、`orchestrators/`（5 文件）、`update_pipeline.py`（739 行，原 sync_pe 阻塞项已解除，改为真实 `factories.get_index_factory()`）、`etf_sync_service.py`/`alert_recheck_service.py`、`data_manager.py`/`factor_engine.py`/`perf_stats.py`/`pipeline_timing_service.py`/`task_repository_adapter.py`、`one_click_update_api.py`/`sync_window.py`；`oneClickUpdate:*` 3 RPC 替换占位；新增 `pipeline_timings`/`factor_meta` 两表（上游实际集合）。RPS 对拍 4 组全 PASS、PE 真实写入、六步管线 16/16、全量 874 项全绿、卡口 typecheck/lint/mirror/build 全过。对拍见 `docs/parity/update-pipeline-parity.md`。**`config/upstream-version.json` 的 `current_development_tag` 已更新为 `1.0.1`，与 planned 一致**；差异（timings 未回填、LEGULEGU_TOKEN/tencent/baostock 缺失、历史日按日预警扫描缺失、factor_meta `_id` 性能降级、syncTimeCheck 按钮禁用未做）已登记待批准 |
| 2026-12-19 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | 数据缺口锁定顶部入口隐藏 + 阈值调整（用户 m11172「当缺失2个及以上交易日数据的时候，顶部入口应该是不出现的显示的。只能数据恢复和设置页面」）：上游 `app/client/src/App.jsx` 的 `chromeHidden` 控制原只照搬了 slogan/缺失入口，本轮补齐对**导航链接、搜索、TaskIndicator、一键更新**的隐藏，Logo 在 locked 时指向 /data-recovery，仅保留设置按钮 + 健康状态（1:1 照搬上游 :131-218）；**阈值已批准差异（用户明确要求）：`data_gap_service.get_status()['locked']` 由上游 `len(missing) > MAX_ALLOWED_MISSING_DAYS`（缺3天才锁）改为 `>=`（缺2天即锁），对外 `max_allowed=2` 语义保留**，`tests/test_data_recovery.py` 补缺2天锁定断言（37→40），全量 878→881 项。阈值差异经 ask_user_question 由用户明确选择「按我说的，缺2天就锁定」，登记为已批准差异，非上游 bug 修正 |
| 2026-12-19 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | 数据恢复「同步数据失败: calendar_db 未知列: index.trade_date」修复（用户 m11281 报障）：桌面 `data_manager.get_collection(data_type)` 此前直接 `get_db()[data_type]`，漏掉上游 `app/data/db.py:24-29 COLLECTION_MAP` 简写映射（stock/sector/index/etf→*_daily）；orchestrator `dm._count_final_records('index', date)` 传简写 'index' 查表 'index' 报未知列→步骤1失败。照搬上游 `:44-49` 映射与未知类型 `ValueError('未知数据类型: X')`；`test_update_pipeline.py` 新增 CollectionMapTest 3 项（16→19），全量 881→884。差异登记见 `docs/parity/update-pipeline-parity.md` 第 13 条 |
| 2026-12-19 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | 数据恢复「同步数据失败: sync_stocks 20261217 成功 0/5226（跳过 5226），疑似 pytdx 数据源故障」修复（用户 m11446/m11451 报障，换 IP 无效）：实测 PyTdX 数据源正常返回 000001 三日数据，根因是桌面 `data_maintenance.py` 用 `np.array/pd.Series` 等却未导入 numpy/pandas（`NameError` 在线程池吞成 skipped），及 `data_manager._get_xdxr_fingerprint` 用 `MARKET_SH/MARKET_SZ` 未导入。照上游 `app/data/db.py`/`app/data/manager.py` 补 `import numpy as np`/`import pandas as pd`/`from pytdx_source import MARKET_SH, MARKET_SZ`；实测单只同步由 skipped 变 success 且三日落库；`test_update_pipeline.py` 新增 SyncImportTest 3 项（19→22），全量 884→887。差异登记见 `docs/parity/update-pipeline-parity.md` 第 14 条 |
| 2026-12-19 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | 一键更新同步链路修复（用户 m11827「主要还是要看一键更新的逻辑，这个是复用了一键更新」+ m11852「确认一下YuQuant对不对，思路是这个思路，实际那边改了也没测过」）：先只读 `git show 1.0.1` 核对上游判定逻辑一致（同步步骤无条件 success=True 是上游同款语义），病根在 4 处桌面适配差异——①index_basics.market 字符串→`_as_market_int()` 归一化 int（pytdx 只认 int）②TDX_SERVERS 初始空→`_desktop_sync_index_pytdx` 入口幂等 init_servers()③compute_index_ma 的 pymongo.UpdateOne→等价 SQL UPDATE④precompute 误用 market_data_service.precompute_market_daily 不写水位→照搬上游 factors_service._run_precompute_base_for_date（写 base_data_daily.is_final/up_count/down_count/total_amount + market_daily），market_aggregator 改调它；calendar_db $unset 未知列幂等 no-op。前端（用户 m11715）：删 DataRecoveryPage「刷新状态」按钮、App.tsx Logo 在 locked=false 时指向首页。真实库端到端 16/17/18 跑完 latest_complete_date=20261218/locked=False/missing_count=0；新增 `tests/test_one_click_sync.py` 22/22，全量 909 项全绿、五卡口全过。对拍见 `docs/parity/one-click-sync-parity.md`；差异（tencent/baostock 缺源、tencent_mv 缺失走流通股本估算、akshare amount 恒 0 兜底）均为上游同款依赖/兜底，非桌面新造 |
| 2026-12-19 | `1.0.0` | `4625565590f5259febac1bfe9db49719ba38d1be`（未变） | 同上 | 市场监控/市场分析后端（用户 m04567 / 目标 m04653 第 2 轮）：`app/server/api/market_review.py`(917)、`market_analysis.py`(482)、`services/market_data.py`(1145)、`market_signals.py`(1145)、`market_sectors.py`(803)、`market_ai.py`(71)、`index_ratio_service.py`(129)、`deepseek_analyst.py`(868)、repositories 三个、engine/tdx_status.py 等均为**工作区实际源码（tag 未跟踪/已修改）**。经用户同一「补齐遗漏功能、按上游实际源码 1:1」指示，作为已批准例外移植（同类先例：stock_alerts/etf_share_source）。仅做 import/Mongo→SQLite/FastAPI→JSON-RPC 适配；`market_review.generate_ai_analysis` 的 `tm.create_task` 由桌面适配器补齐。对拍/测试见 `docs/parity/market-monitor-analysis-parity.md`；页面仍为占位（依赖组件待 1:1），不 mock。`config/upstream-version.json` 两 tag 仍为 `1.0.0` |
| 2026-12-20 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | 复盘日历 20261218 的 NH-NL / 指数概览 / 指数比价与上游不一致的根因修复（用户 m12512）：补植 `data_service.py`（tag 1.0.1 原文，import 适配）+ `tencent_source.py`（上游工作区实际文件 96 行，untracked，同 etf_share_source 已批准例外）；`factories/index_factory.sync_kline` 改调 `data_service.sync_index`（pytdx→tencent→akshare→baostock 四级回退，原为内嵌 pytdx+akshare 两源）、`get_sync_config` 的 `tdx_code` 改 `or c.get('code','')`（SQLite NULL 回退）；按上游 Mongo 把 16–18 日 15 张表原样写回桌面库。证据见 `docs/parity/one-click-sync-parity.md` §7 |
| 2026-12-20 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | 指数 PE_TTM 新方案（用户 m13228：上游也改了 PE，比较上游 `docs/plans/2026-12-20-index-pe-ttm-legulegu-token.md` 的设计）：上游工作区未提交改动（只读取证）——新增 `legulegu_service.py`（token=md5(日期) 自动，config→env→auto；UA+CSRF 校验）、`factors_service._run_sync_pe` 改 `addTtmPe` 整体法指数级 PE（399006.SZ/000688.SH/000922.CSI/000901.LG…）、`_PE_AKSHARE_MAP` 删 000688/399006 板块错口径、`sync_pe_historical` 改 `UpdateOne upsert` 不清空、`system_config_repository.delete_config`、3 端点 + `LeguleguTokenDialog.jsx` + Settings 卡片。桌面 1:1 移植：`python/legulegu_service.py` 新增；`factors_service.py`/`factories/index_factory.py` 换新；`calendar_repos.get_system_config_repo` + `SystemConfigRepository.delete_config` + `calendar_db.create_index` 空操作；`factor:leguleguTokenGet/Save/Test` 3 RPC 替换旧 `settings:leguleguGet/Set`（pythonMethods 158）；factorApi 3 方法 + `src/components/settings/LeguleguTokenDialog.jsx`(+.d.ts) + SettingsPage 卡片；requirements +beautifulsoup4。数据：删旧口径错值 index_pe_daily 000688 1799 行/399006 199 行，清 2026-12-19 过期 token，用自动每日 token 跑 `get_index_factory().sync_pe()` → success；20261218 值 000001 15.96 / 000016 11.83 / 000300 12.73 / 000688 63.21 / 000852 24.01 / 000905 21.46 / 000922 8.99 / 399006 22.44 / 399106 24.59 / 880003 52.64 / 880823 29.68 与上游新值逐项一致。新增 `tests/test_legulegu_token.py` 38/38（mock 不联网），全量 967 项全绿；证据 docs/parity/one-click-sync-parity.md §7.6、schema-mapping §13。tag 两值仍 1.0.1 |
| 2026-12-20 | `1.0.1` | `bc0b9d47ee0c7f982cc99ec3de69baa0fdd5941f`（未变） | 同上 | 持仓数据与功能对齐（用户 m13491「持仓的数据及功能要保持一样，现在数据不一样」）：按上游实际 Mongo 同步桌面应用库 accounts(1→6)/positions(40→52)/stock_status_daily(731345→731636，上游 12-16 全量重算)/weekly_reviews(12→13)；修 calendar_db 两处存储适配（`$first:'$$ROOT'` 嵌套 JSON 解码 → stage2_detail dict；Mongo 子字段投影 `'summary.realized_pnl':1` 裁剪 → list_periods 一致）；`position_service.ensure_position_data` 恢复上游 `data_manager.sync_codes_daily` 调用。逐值对拍 `tmp/parity_position_20261220.py` 36007 断言 0 失败；五卡口全过（typecheck/lint/check:mirror 90 文件/build/run.sh test 21 脚本 0 失败）；证据 `docs/parity/position-port-parity.md` §8 |

> **上游工作区 dirty 状态（2026-12-16 只读复核）**：相对 tag `1.0.0` 有 **59 个 porcelain 条目 = 42 个已跟踪修改 + 17 个未跟踪文件**（详见 `docs/parity/upstream-baseline.md`；已跟踪 diffstat：42 files changed, 1299 insertions(+), 321 deletions(-)）。其中 3 个是数据文件（`板块指数20261018.xls`、`概念板块.txt`、`需求.txt`），其余多为 2026-12-16 的「股票预警 / 仓位三角 / 周月绿 / TDX 状态 / stock_alerts 集合」等 tag 之后的新工作。这些**全部不属于 tag `1.0.0`**：按 tag 开发时不把它们当作基线，不修改/删除它们，也不在桌面端吸收未提交内容；若将来纳入，须先由上游打成真实新 tag 并修改 `planned_development_tag` 后按 `<current>..<planned>` 增量流程移植。

## 使用规则（强制）

1. 每次移植/里程碑/实现任务开始前读取 `config/upstream-version.json`，并确认两个 tag 都存在于上游；tag 不存在或无法解析时停止并上报。
2. `current_development_tag == planned_development_tag`：以该 tag 指向的提交为唯一代码基准，开发和验收都按它进行。
3. `current_development_tag != planned_development_tag`：目标版本 = `planned_development_tag`；用只读 git 比较 `current..planned`，逐文件读取目标 tag 的实际代码与相关实际数据库，补齐移植并更新 `SOURCE_MAP.md`；任务完成后把 `current_development_tag` 更新为 `planned_development_tag`，并记录到本台账。
4. 每次任务开始/结束记录 tag → commit 的解析结果、差异核对结论与 `SOURCE_MAP.md` 更新情况。
5. **上游工作区 dirty/untracked 文件不属于 tag**：读取指定 tag 的代码使用 `git show <tag>:<path>` / `git ls-tree`，不得把工作区未提交内容当作版本基线。
6. **上游只读**：禁止修改上游文件，禁止在上游执行 `git add/commit/checkout/stash/reset`，禁止移动/新建/删除上游 tag。

## 只读命令

```bash
U=/Users/yubo/Desktop/work/study/YuQuant
cat config/upstream-version.json

# 校验 tag 并解析到提交
git -C "$U" rev-parse "1.0.0^{commit}"
git -C "$U" log -1 --format='%H%n%ci%n%s' 1.0.0

# planned 与 current 不同时，比较增量（示例：1.0.0 -> 1.0.1）
git -C "$U" log --oneline 1.0.0..1.0.1
git -C "$U" diff --name-status 1.0.0..1.0.1

# 读取指定 tag 的代码（不依赖工作区 dirty 状态）
git -C "$U" show 1.0.1:app/server/main.py
```
