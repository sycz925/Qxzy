# 对拍报告：ETF详情行情数据后端（上游 tag `1.0.0` ↔ 桌面 SQLite）

- **日期**：2026-12-18
- **上游**：`commit 4625565` / tag `1.0.0`（全程 `git show` 只读）；`services/daily_bar_service.py`、`services/quote_snapshot_service.py`、`factories/stock_factory.py`、`api/stocks.py`、`api/factors.py`、`api/etf.py`、`services/etf_share_service.py`、`data/sources/etf_share_source.py`（工作区实际文件，untracked，但被 tag `1.0.0` 的 `etf_share_service.py:18` import 引用）、对应 repositories
- **桌面**：`yuquant-electron/python/market_data.py`（12 个 `market:*` RPC）+ `python/etf_share_source.py`（份额数据源 1:1 移植）+ `python/backend.py` 注册
- **测试**：`resources/python/.venv/bin/python tests/test_market_data.py` → **82 通过 / 0 失败**
- **结论**：✅ 日线/周线聚合/指数/板块/RPS/快照/搜索/宽基监控/宽基份额同步/拼音搜索口径与上游实际代码一致（2026-12-18 纠正此前「上游发布缺陷、数据源不存在」的错误结论：`etf_share_source.py` 上游实际存在且被 tag 的 service 引用，已照其源码 1:1 移植；两 venv 已装 `pypinyin` 0.55.0 恢复拼音首字母匹配）

## 1. RPC 契约对照

| 方法 | 上游对应 | 桌面返回 | 一致 |
| :--- | :--- | :--- | :--- |
| `market:stockDaily` | `daily_bar_service.build_daily_bars` / `build_period_bars` | `{success,code,period,data[DailyBar],total}` | ✅ |
| `market:indexDaily` | `api/factors.py` 指数日线端点 | `{success,code,period,data}`，无 `total` | ✅ |
| `market:sectorDaily` | `api/factors.py` 板块日线端点 | `{success,code,data,total}`，无周期 | ✅ |
| `market:stockRps` | `repositories/stock_repository.get_stock_rps` | `{success,code,data:[{date,trade_date,rps_*,chg_*}]}` | ✅（双键兼容） |
| `market:stage2Status` | 各 repository 最新 `close>0` 行 | `{success,trade_date,is_stage2,stage2_detail}` | ✅ |
| `market:quoteSnapshot` | `quote_snapshot_service.get_snapshot` | 单标的扁平 / `codes` 批量 `{data:{code:...}}` | ✅ |
| `market:indices` / `market:sectors` | `api/factors.py` 列表端点 | `{success,items}` | ✅ |
| `market:search` | 各 `*_repository.search_*` | `{success,data:{stocks,sectors,etfs,indices}}` | ✅ |
| `market:searchStocks` | `api/stocks.py::search_stocks` | `{success,total,data:[{code,name,market}]}`，`head(50)`；含拼音首字母子串匹配（pypinyin，与上游 `get_pinyin_initials` 一致） | ✅ |
| `market:broadBaseMonitor` | `services/etf_share_service.get_monitor` | 全字段 1:1（含 `shares_yi`/`scale_yi`/`benchmark_chg_20d`） | ✅ |
| `market:broadBaseSync` | `services/etf_share_service.sync_missing` + `data/sources/etf_share_source.py` | 后台任务两步 szse/sse；深市缺失日期 30 天切块、沪市缺失并集并发 6、`INSERT OR REPLACE` 落 `etf_share_daily`，断点续跑幂等 | ✅ |

## 2. 固定输入对拍证据（真实应用库只读）

| 用例 | 固定输入 | 实测结果 |
| :--- | :--- | :--- |
| stockDaily 日线 | 000001，20250701–20250731，limit=5 | 20250725：`volume=110826600`（库 `vol=1108266×100`）、`vol_ma5=149047820.0`（库值×100）、`ma20=11.67`、`rps_*` int、`change_pct=chg_pct=0.0`；5 根升序 |
| stockDaily 周线 | 同上，period=week | 首周 `20250704`：open=11.171(首)、close=11.672(末)、high=11.783、low=11.171、`volume=512417000`(=`sum(vol)×100`)、`amount=6341068864.0`、RPS10=64(末日)；次周 `change_pct=2.46`/`amplitude=5.78`；`vol_ma5=None`（不足5周） |
| indexDaily | 000001，20250701–20250710，limit=5 | `volume=round(float(v))`、`ma20/ma50` 取库值、`chg_pct→change_pct`、`vol_ma5` 首根 None/第5根滚动均值、无 `ma200`（DailyBar 模型无该字段） |
| sectorDaily | 880325，20250701–20250710，limit=3 | `volume=vol`（仅 output 改名）、`change_pct=chg_pct`、`rps_10=96.0`、无 `period` |
| stage2Status | 000001/510300/880325 + 未知码 | 三品种 `trade_date/is_stage2/stage2_detail` 与库内 `close>0` 最新行逐字段一致；未知码全 None |
| search | `000001` / `平安` / `zgpa` / `pa` | 代码查询 stocks、indices 各 1 且按 code dedupe；`平安` stocks 含 000001/001359/601318，etfs 2 条无重复；`searchStocks` total=3；拼音首字母 `zgpa` 命中 000001/601318，子串 `pa` 有命中；`_get_pinyin_initials('中国平安')=='zgpa'` |
| broadBaseMonitor | 20250701–20251231 | `series` 126 点升序；`summary` 4 项；`shares_yi=round(shares/1e8,2)`、`scale_yi=round(shares×close/1e8,2)`、`chg_5d`/`inflow_20d`/`benchmark_chg_20d` 与 `_pct_change`/`_inflow_yi` 重算一致；`change_windows=[1,5,20,60]` |
| broadBaseSync | 临时库 3 个指数交易日 + 注入 mock 数据源 | `sync_shares_missing`：`trading_dates=3`、`written=12`（沪市 3 日×3 只 + 深市 3 日）、沪市按日 3 次、深市按 code 区间 1 次、落库 12 行 `exchange/source` 非空、换算口径 `1000000.0/sse` 与 `501000.0/szse`、二次同步 `written=0` 幂等；`get_broad_base_sync` 后台 `status=completed`、两步 szse/sse `completed` |
| 真实数据源烟测 | 上交所 `20251204`（只读） | `fetch_sse_shares('20251204',['510300','510500','588000'])` → `{'510300': 89906887700.0, '510500': 18368968600.0, '588000': 51640168200.0}` |

## 3. 已登记差异 / 风险

1. **宽基份额同步（2026-12-18 已修正）**：此前误判「上游 tag `1.0.0` 缺 `app/data/sources/etf_share_source.py`（发布缺陷）」。经用户 m02534 指出并核实，该文件在上游工作区实际存在（untracked，未被 tag 收录，但 tag `1.0.0` 的 `etf_share_service.py:18` 明确 import 它）。已按实际源码 1:1 移植为 `python/etf_share_source.py`，并按 `services/etf_share_service.sync_missing` 实现 `sync_shares_missing`；RPC `market:broadBaseSync` 后台真实抓取并落库。
2. **拼音搜索（2026-12-18 已修正）**：两 venv 已安装 `pypinyin` 0.55.0（requirements.txt 已含），`searchStocks` 恢复与上游一致的拼音首字母子串匹配。
3. **存储适配（对外字段不变）**：`change_pct` 列全 NULL → 读 `chg_pct`；`chg_10` 列缺失、`chg_N` 列全 NULL → 读 `chg_Nd`；ETF `vol` 存在时 `volume=vol×100`（与上游 `_normalize_volume` 完全一致）。
4. **空库分支结构补齐**：上游 `get_monitor` 空库返回缺 `index_code/change_windows/updated_at`，桌面补齐三键以保持 RPC 固定结构（非业务字段）。
5. **测试隔离**：应用库只读（不调用会触发写库迁移的 `init_db`，直接绑定 `db._db_path`）；同步测试在 `tempfile.TemporaryDirectory` 临时库执行；后台任务测试用 `_MockSource` monkeypatch 数据源；`signal.alarm(90)` 超时保护。

## 4. 文件与一致性校验

- 新增：`yuquant-electron/python/market_data.py`、`yuquant-electron/python/etf_share_source.py`、`yuquant-electron/tests/test_market_data.py`、本文件
- 修改：`yuquant-electron/python/backend.py`（import + 12 方法注册 + 12 handler）
- 镜像：`yuquant-electron/resources/python/{backend.py,market_data.py,etf_share_source.py}` 与 `python/` 副本 `cmp` 逐字节一致
- 语法：`resources/python/.venv/bin/python -m py_compile backend.py market_data.py etf_share_source.py` 通过
- 依赖：`pypinyin>=0.49.0`（requirements.txt 已有）已装入 `python/.venv` 与 `resources/python/.venv`
