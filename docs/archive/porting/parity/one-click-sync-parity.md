# 一键更新同步链路修复 对拍报告（2026-12-19）

## 1. 范围与背景

用户报障（m11680/m11715/m11761/m11827）：数据恢复任务显示「已完成」但页面仍锁定、无回首页途径、「更新数据」按钮常驻。用户明确要求「主要还是要看一键更新的逻辑，这个是复用了一键更新」（m11827），并要求「确认一下 YuQuant 对不对，思路是这个思路，实际那边改了也没测过」（m11852）—— 故先按铁律**只读**核对上游 tag 1.0.1 实际代码与实际库，再修桌面逻辑本身，不手动补数据掩盖。

**结论**：上游判定逻辑与桌面一致（同步步骤无条件 `success=True` 是上游同款语义，"假成功"非移植改错）；真正病根在 4 处**桌面存储/类型/初始化适配差异**，导致同步拿不到数据 + 水位不推进。

## 2. 上游只读核对（唯一真相源）

- `config/upstream-version.json`：current=planned=1.0.1。
- `git show 1.0.1:app/server/factories/index_factory.py::sync_kline`：无条件 `success=True, synced=total`（即使 success_count=0）—— 桌面逐字照搬，判定逻辑一致。
- `git show 1.0.1:app/server/orchestrators/one_click_orchestrator.py::_execute_sync_step`：失败率/跳过判定与桌面一致；桌面含 9 处 StepTimings 特征是 1.0.1 版（1.0.0 为 0 处）。
- `git show 1.0.1:app/data/services/data_service.py::sync_index`：4 数据源（pytdx→tencent→akshare→baostock），day-19 修复当时桌面只移植 pytdx→akshare（tencent/baostock 依赖缺失）；**2026-12-20 已补植 `data_service.py` + `tencent_source.py`，见 §7**。
- 上游 Mongo 实测：`index_basics.market` 为 int（1/0）；桌面 SQLite 历史迁移存成字符串 '1'/'0'。
- 上游实际库 20261218 指数 `data_source='pytdx'`（证明上游 pytdx 同步成功，桌面失败是适配问题）。

## 3. 四处根因与修复（均在 yuquant-electron/python/）

| # | 根因 | 修复 | 文件 |
| :-- | :--- | :--- | :--- |
| 1 | market 字符串 '1'/'0' 传给 pytdx 返回 0 行 | `_as_market_int()` 归一化 int；`get_sync_config()` 读出即归一化 | `factories/index_factory.py` |
| 2 | `TDX_SERVERS` 初始为空，指数同步路径从未 init（上游 import 即初始化） | `_desktop_sync_index_pytdx` 入口幂等 `init_servers()` | `factories/index_factory.py` |
| 3 | `compute_index_ma` 用 pymongo.UpdateOne+bulk_write（桌面不支持） | 等价 SQL `UPDATE index_daily SET ma20/50/200`；MA 算法与 updated 口径不变 | `index_trend.py` |
| 4 | precompute 误用 `market_data_service.precompute_market_daily`（不写 is_final 水位） | 照搬上游 `_run_precompute_base_for_date`（写 base_data_daily.is_final/up_count/down_count/total_amount + market_daily），`market_aggregator.precompute_base_data` 改调它 | `factors_service.py`、`factories/market_aggregator.py` |

附带适配：`calendar_db._apply_update` 的 `$unset` 未知列幂等 no-op（Mongo 语义）。前端（用户 m11715）：删除 DataRecoveryPage「刷新状态」按钮；App.tsx Logo 在 locked=false 时指向首页（恢复页也有回首页途径）。

## 4. 对拍与端到端验证

- **固定夹具回归**：`tests/test_one_click_sync.py` 22/22（market 归一化 / get_sync_config / compute_index_ma 落库+幂等 / _run_precompute_base_for_date 写 is_final 水位推进 / $unset 幂等 / init_servers 幂等）。
- **真实应用库端到端**（只读+授权写入路径）：16/17/18 三日跑完 `_run_precompute_base_for_date` 后 `base_data_daily.is_final=1`（up_count/down_count/total_amount 齐全），`latest_complete_date=20261218`、`locked=False`、`missing_count=0`、`missing_dates=[]`。
- **全量**：`./run.sh test` 23 层 909 项全绿（0 ❌）；typecheck/lint/check:mirror（87 文件一致）/npm build 全过。

## 5. 差异登记（非桌面新造，均为上游同款）

- `tencent`/`baostock` 数据源：2026-12-19 当时未移植；**2026-12-20 已补植 `tencent_source.py` + `data_service.py`（四级回退齐全），见 §7**。
- `tencent_mv` 流通市值接口桌面无：历史日期走流通股本×收盘估算（与上游 except 兜底同语义），仅当天日期缺实时接口。
- akshare 新浪源 amount 恒 0 时：`_exchange_amount_sums` 用个股成交额按交易所前缀汇总兜底（照搬上游）。
- 上游同步步骤本身无条件 success=True（判定逻辑一致，"假成功"是上游同款语义，非桌面 bug）。

## 6. 复现命令

```bash
cd /Users/yubo/Desktop/work/study/YuQuant-Desktop/yuquant-electron
resources/python/.venv/bin/python tests/test_one_click_sync.py   # 22/22
./run.sh test                                                    # 909 项全绿
npm run typecheck && npm run lint && npm run check:mirror && npm run build
```

## 7. 2026-12-20 追加：复盘日历 20261218 三项指标与上游不一致的根因（用户 m12512）

用户报障：一键更新后 `/review/20261218` 的 **NH-NL、市场指数概览、指数比价** 与上游不一致，问「是谁算错了」。

### 7.1 只读核对结论（上游 Mongo 为基准，桌面修前）

| 指标 | 桌面（修前） | 上游 | 根因 |
| :--- | :--- | :--- | :--- |
| NH-NL 18日 | nh 20 / **nl 139** / nh_1m 234 / nl_1m 208 / nl_3m 165 | nh 20 / **nl 140** / nh_1m 235 / nl_1m 209 / nl_3m 166 | 桌面 `stock_daily` 18 日 5216 只 vs 上游 5221：缺 5 只停牌股（301611/600180/603213/603359/688311，上游成交额=vol=5.877471754111438e-39、chg_pct 0.0）。16 日缺 6 只（多 603183），17/18 日缺 5 只 |
| 指数概览 18日 | 5 个指数（000001/000688/399006/399106/880003） | 8 个（多 000300 3990.7 / 000922 5565.11 / 880823 6052.44） | `index_daily` 桌面 16–18 日仅 5 行/日，上游 8 行/日；缺 3 个指数的 3 日数据 |
| 指数比价（默认 399006/000922） | 最新点 20261215，ratio 0.4155 | 最新点 20261218，ratio 0.4202（num 2338.39 / den 5565.11） | 比价取两序列日期交集；`000922` 缺 16–18 日 → 交集止于 15 日 |

派生差异（同一根因）：`base_data_daily` 16–18 日 `up_count/down_count/nl/nl_1m/nh_1m/nl_3m/cr5_pct/bti/ma50_pct` 与上游有差（如 18 日 down_count 3420 vs 3421、cr5_pct 42.2795 vs 42.3551）；`stock_daily` 16/17 日有 30/17 个字段值被改写、18 日 10 个（如 600132 16 日 close 43.637 vs 44.95、17 日 43.19 vs 44.49，18 日同为 43.17 但 chg_pct -0.05 vs -2.97；600519 16 日 1488.386 vs 1514.02，18 日同为 1516.44 但 chg_pct 2.02 vs 0.29）。

### 7.2 是谁算错了

- **公式/口径没有算错**：`market_review` / `market_signals` / `index_ratio_service` 均 tag 1.0.1 原文移植；同一输入下输出与上游一致（数据恢复后实测 18 日 NH-NL nh20/nl140/nh_1m235/nl_1m209/nl_3m166、overview 8 个指数、ratio 0.4202 全部对齐）。
- **错在桌面端的数据与同步链路**，三条：
  1. **指数同步**：桌面 `sync_kline` 原走内嵌两源回退（pytdx→akshare），缺上游的 tencent/baostock 两级；且 `get_sync_config` 的 `tdx_code` 用 `c.get('tdx_code', c.get('code',''))`，SQLite 该列为 NULL 时返回 None 而不是默认值 → 000300/880823 pytdx 参数为 None 直接失败；000922 pytdx 不提供、akshare 也失败 → 3 个指数 16–18 日无行。上游 000922 是 `data_source='tencent'` 写进来的。
  2. **停牌股回填不可复得**：曾对这 3 日做「重取重写」；pytdx 的日线对停牌股只把「最后一根」的日期随行情日推进（12-11 起每天 vol=2⁻¹²⁷），历史日期无法再取回当日那根 → 5–6 只股票 16–18 日行缺失 → NH-NL/涨跌家数等计数少 1。
  3. **前复权重算改了历史值**：18 日有除权除息事件（如 600132、600519）；重取 16/17 日时 `apply_forward_adjust` 用新事件把窗口内历史 bar 的价格整体乘因子改写（与上游「每日增量只写当日、历史行不再回改」的实际库不一致）→ 16/17 日 OHLC 变、18 日 chg_pct 变成复权口径（600132 -2.97% → -0.05%），并被 `base_data_daily` 重算放大到 up/down、cr5、bti。
- 另：`etf_daily/stock_status_daily/stock_alerts/etf_alerts/etf_share_daily/strong_stock_daily/strong_sector_daily/watchlist_alerts` 16–18 日在运行后也有缺行（其中 etf_daily 214×3、index_daily 8×3 在 09:41 备份里是完整的，运行后丢失），随本次恢复一并按上游写回。

### 7.3 修复与恢复

- 新增 `yuquant-electron/python/data_service.py`（tag 1.0.1 原文 + import 适配）、`yuquant-electron/python/tencent_source.py`（上游工作区实际文件，96 行；untracked 已批准例外）。
- `factories/index_factory.sync_kline` 改为直接 `from data_service import get_data_service; data_svc.sync_index(idx_config, start_date, end_date)`（与 tag 1.0.1 同）；`get_sync_config` 的 `tdx_code` 改 `c.get('tdx_code') or c.get('code', '')`；`market` 归一化保留。旧 `_desktop_sync_index*` 内嵌函数保留未删（不再被调用）。
- 实测 tencent 源网络可用：`fetch_index_daily('000922','20261216','20261218')` → 3 条，close 5575.57 / 5533.97 / 5565.11 与上游一致。
- 数据恢复：`tmp/restore_recent3days_from_mongo.py`（一次性脚本）把 20261216–18 的 15 张表（`stock_daily/index_daily/etf_daily/sector_daily/base_data_daily/market_daily/stock_status_daily/strong_sector_daily/strong_stock_daily/index_pe_daily/etf_share_daily/etf_alerts/stock_alerts/watchlist_alerts/pipeline_timings`）按上游 Mongo 原样写回桌面应用库；恢复后逐表行级比对 0 差异（stock_daily 15663、index_daily 24、etf_daily 642、stock_status_daily 17271、sector_daily 840、strong_sector_daily 90…）。
- 复测：`market_review.get_base_data(type='nh-nl', end_date='20261218')` 末三点 = 上游；`get_market_overview_endpoint(date='20261218')` 8 个指数；`get_index_ratio_endpoint(...)` 最新点 20261218 ratio 0.4202。
- 卡口：`./run.sh test` EXIT=0、0 ❌；`npm run typecheck`、`npm run lint`（127 文件）、`npm run check:mirror`（89 文件逐字节一致）、`npm run build` 全部通过。

### 7.4 备注（待观察）

- 一键更新每天的常规路径（当天同步）不受影响：停牌股当日最后一根 bar 的日期=当日，pytdx 当日可取；**不要再删除/重取最近交易日的历史行**（停牌股不可复得、且会按新除权事件重算前复权）。
- `index_pe_daily` 桌面 16–18 日原有 10 行（16 日 1 行 / 17 日 1 行 / 18 日 8 行，`sync_pe` 写入），上游 Mongo 该窗口 0 行；恢复时按上游删掉后，发现 akshare 的最新 PE 序列已更新到 2026-12-18（见 §7.5）→ 已 `sync_pe_historical()` 重新取回（3596 行，其中 12-16/17/18 各 1/1/8 行，20261218 8 个代码齐全），不再以「与上游库逐行一致」为准。

### 7.5 2026-12-20 追加：PE_TTM 与上游不一致（用户 m13061「到底谁是对的？」）

18 日 overview `indices[].pe_ttm` 两端口径一致（`market_signals.generate_market_overview` 同代码），差异全来自取数来源：

| code | 名称 | YuQuant 显示 | 桌面（修复后） | 说明 |
| :--- | :--- | ---: | ---: | :--- |
| 000001 | 上证指数 | 16.52 | 15.96 | akshare `stock_market_pe_lg('上证')` 2026-12-18 平均市盈率 |
| 000300 | 沪深300 | 36.49 | 12.73 | akshare `stock_index_pe_lg('沪深300')` 2026-12-18 滚动市盈率 |
| 000688 | 科创50 | 83.86 | 98.02 | akshare `stock_market_pe_lg('科创版')` 2026-12-18 最新 |
| 000922 | 中证红利 | None | None | 两源都无 PE（index_basics 无值、akshare 未覆盖） |
| 399006 | 创业板指 | 52.99 | 34.02 | akshare `stock_market_pe_lg('创业板')` 2026-12-18 |
| 399106 | 深圳综指 | 33.72 | 24.59 | akshare `stock_market_pe_lg('深证')` 2026-12-18 |
| 880003 | 平均股价 | 62.85 | 62.85 | 回退 `index_basics.pe_ttm`（修复 `$ne:None` 后一致） |
| 880823 | 微盘股 | 60.41 | 60.41 | 同上 |

- **上游的取数优先级（tag 1.0.1 `market_signals.py:637-654`）**：`get_pe_ttm_by_date(code, today)` 先 `index_pe_daily`（精确→`<=today` 最近一条），无值再回退 `index_basics.pe_ttm`。
- **上游 Mongo `index_pe_daily` 实库 0 文档**（`count_documents({})==0`）→ 上游所有有 PE 的指数全部走回退 `index_basics.pe_ttm`（16.52/36.49/83.86/52.99/33.72/62.85/60.41，快照级旧值：如 000300=36.49 在 akshare 沪深300 全历史序列里只在 2007–2008 年区间出现过，最新 12.73；000905=48.15 vs 序列最新 21.46）。
- **桌面 `index_pe_daily` 3596 行**：桌面 `sync_pe` 的 `sync_pe_historical()`（akshare 乐咕乐股）成功；`_get_legulegu_token()` 为空（上游 `.env` 无 `LEGULEGU_TOKEN`，`app/server/config.py:25` 默认空）→ 上游实时 legulegu 那半段两边都没跑，等价。
- **判断：桌面值是对的数据**——与 akshare 现场核对一致（`ak.stock_index_pe_lg('沪深300')` 末行 2026-12-18 滚动市盈率 12.73；`ak.stock_market_pe_lg('上证')` 末行 2026-12-18 16.19→15.96 等同桌面行）；上游显示的是「index_pe_daily 为空 → index_basics 旧快照」的兜底值，不是最新 PE。若上游把 `sync_pe_historical()` 跑通，它也会显示桌面这一组值。
- **桌面端另有一个真实 bug**：`calendar_db._where` 的 `$ne: None` 译成 `(col IS NULL OR col != ?)`，SQL 里 `col != NULL` 恒 NULL → 只匹配到 NULL 行；与 `$exists: True`（`col IS NOT NULL`）相与后恒假 → `market_signals.py:649` 的 `index_basics` PE 回退永远查不到 → 880003/880823 显示 `-`（上游 62.85/60.41）。已修：`$ne: None` → `col IS NOT NULL`（非 None 保持原语义）；`deepseek_analyst.py:485` 的 `bti: {$ne: None}` 同获修正。`tests/test_market_review.py` 增 3 个回归用例（36→39）。
- 处理：①修 `calendar_db` `$ne: None`；②重跑 `sync_pe_historical()` 取回 akshare 最新（含 12-18 的 8 行）；③不为了逐字一致去清桌面 `index_pe_daily`（那等于把真值降级成旧快照）。
- 复测（桌面 20261218）：`[(000001,15.96),(000300,12.73),(000688,98.02),(000922,None),(399006,34.02),(399106,24.59),(880003,62.85),(880823,60.41)]`。
- 20261217 的 000001/000300/399006/399106 仍为 11-30 的月值（akshare 序列本身在 12-01..12-17 无点，仅 12-18 一个点），属数据源节奏，不是缺数。

### 7.6 2026-12-20 追加：上游改 PE 口径（legulegu addTtmPe）→ 桌面按其新方案重做（以本节为准）

用户 m13228 指出上游也改了 PE，并让比较 `YuQuant/docs/plans/2026-12-20-index-pe-ttm-legulegu-token.md` 的设计。核实上游工作区（未提交，只读取证）后确认：**上游新方案比桌面原「akshare 最新值」更好**。

- 上游改动要点：`sync_pe` 换用乐咕乐股 `index-basic-pe` 的 **`addTtmPe`（整体法滚动市盈率 = 标准 PE_TTM）**；399006.SZ / 000688.SH 走**指数级** PE（akshare 的「创业板」「科创版」是**板块** PE，旧值 34.02/98.02 是错口径，正确 22.44/63.21）；000922.CSI=8.99、880823 用 000901.LG=29.68 新增；880003 用 market-ttm-lyr averagePETTM=52.64；000001/399106 仍 market-pe。新增 `legulegu_service`：token 按天 **md5(YYYY-MM-DD)** 自动生成（与 akshare `hash_code` 一致，实测 `md5('2026-12-20')=35bbd3b6052cf2f23317ac24e7511d6a` 可直连校验 12.73），优先级 设置页 `system_config.legulegu_token` → env `LEGULEGU_TOKEN` → 每日自动。`_PE_AKSHARE_MAP` 删除 000688/399006；`sync_pe_historical` 由 drop+insert 改为 `UpdateOne upsert`（抓取失败不再清空历史）。
- 桌面已 1:1 移植：新增 `python/legulegu_service.py`（164 行）；`python/factors_service.py` 换上游新版 `_run_sync_pe`/`sync_pe_historical`/`_PE_AKSHARE_MAP`；`python/factories/index_factory.py::sync_pe` 改调 `legulegu_service.get_legulegu_token()` + 新 factors_service；`calendar_repos.get_system_config_repo` + `position_repository.SystemConfigRepository.delete_config` + `calendar_db._Collection.create_index()` 空操作；`backend.py` 注册 `factor:leguleguTokenGet/Save/Test`（删 `settings:leguleguGet/Set`）；前端 `src/api/factorApi.ts` 3 方法 + `src/components/settings/LeguleguTokenDialog.jsx`（上游同文件复制 + `.d.ts`）+ `src/SettingsPage.tsx`「乐咕乐股 Token（指数 PE_TTM）」卡片。
- 桌面执行与结果：先删旧口径错值（`index_pe_daily` 000688 1799 行、399006 199 行）→ 用**自动每日 token**（无手工 token）调 `get_index_factory().sync_pe()` → success True「PE同步完成」。20261218 值：000001 15.96 / 000016 11.83 / 000300 12.73 / 000688 63.21 / 000852 24.01 / 000905 21.46 / 000922 8.99 / 399006 22.44 / 399106 24.59 / 880003 52.64 / 880823 29.68 —— 与上游新值逐项一致（000852/000905 桌面另有历史行，上游 akshare 抓取失败无此两行，同口径保留）。`validate_legulegu_token(None)` → `{'success':True,'valid':True,'message':'Token 有效（沪深300 PE_TTM 12.73，2026-12-18）'}`。
- 数据状态：桌面 `index_pe_daily` 共 12 个代码（原 8 个 akshare 历史 337/264/261/147/240/349 … + 新增 000922/880003/880823 各 1 行）；上游重扫 1216 行 = akshare 4/6 + legulegu 5。差异仅「抓取成功与否」，非代码差异。
- 清理：桌面 `system_config.legulegu_token` 曾有 2026-12-19 测试写入的过期 token（`ab92…673e`，上游无此配置）→ 已删除，回到自动 token（`35bb••••1d6a`）。
- 测试：`tests/test_legulegu_token.py` 38/38（mock，不联网；覆盖 md5 派生/优先级/脱敏/校验 401·200/新口径源码头/映射/ upsert 不 drop/全失败不清空/RPC+前端接线）；§7.5 的旧判断（「桌面 akshare 值是正确答案」）已按新口径作废，以本节为准。
