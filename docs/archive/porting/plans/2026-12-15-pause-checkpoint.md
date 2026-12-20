# 开发暂停节点 · 2026-12-15 夜

> 状态：**主动暂停**，明天继续。本文档是唯一的「续接入口」——明天从这里开始。
> 上游 Tag 版本：`1.0.0`（commit `4625565590f5259febac1bfe9db49719ba38d1be`），见 `config/upstream-version.json` 与 `docs/parity/upstream-version.md`
> 测试基线：**203 项全部通过**（IPC 19 / 后端 23 / PyTdX 22 / 渲染 25 / 日历 22 / Schema 92）

> **2026-12-16 续接进度（先看这里，下文为历史记录）**：
> - ✅ 疑问 3（`stock_restricted_release` 丢 1192 条）已修：脚本从 `DATE_FIELD` 移除，全量迁移；但 `tmp/full-migrate/yuquant.db` 是旧产物，需按 §4 重建。
> - ✅ `sync_tasks` 空集合问题已解决：方案 A（按写入代码补全 21 列 + 类型修正）经用户批准，已实现、镜像、Schema 对拍仍 92/92；登记见 `schema-mapping.md` §5.1 与 `schema-parity.md` §4.1。
> - ✅ 上游基线已建：`docs/parity/upstream-baseline.md` + `baselines/`，2026-12-16 工作区为 **59 项 dirty（42 修改 + 17 未跟踪）**，全部不属于 tag `1.0.0`。
> - ⚠️ 疑问 5 的旧结论「按当前工作区代码核对，不能看 HEAD」**已作废**——它违反 `AGENTS.md` §0.11；一律以 tag `1.0.0` 实际代码为准（详见下文疑问 5 的修正）。
> - ⚠️ §1.3 迁移行数是 2026-12-15 快照，已过期；当前上游行数见 `schema-mapping.md` §1 表「上游文档数」列。
> - ✅ ETF 因子**数据级**对拍完成（2026-12-16）：`tests/test_etf_factor_parity.py` 23/23 通过，发现并修正两处复刻偏差（MA/VOL_MA 改 `np.mean`、RPS 改 `np.argsort`+`rank_positions`），报告 `docs/parity/etf-factor-parity.md`；`./run.sh test` 现为 226 项全绿。
> - 🔧 `run.sh migrate` 默认路径已修正为 `~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db`（原误写 `YuQuant`）；迁移脚本在目标库不存在时自动建空库。
> - 仍未完成：疑问 1（GUI 验证，沙箱无法跑）、疑问 2（今日同步实测）、疑问 4（4GB 库交付策略，待主人拍板）、数据级逐行对拍、行数漂移清理（`backfill_progress` 翻倍等）。

---

## 1. 本轮做完的事

### 1.1 SQLite 结构完全对齐上游（核心成果）

桌面端 SQLite 现在是 **30 张表 = 上游 30 个 MongoDB 集合**，铁律级别的 1:1：

| 项目 | 结果 |
| :--- | :--- |
| 表数量 | 30 ↔ 30，无缺失、无多余 |
| 字段名 | 逐表 1:1，共 **约 500 个字段**，零重命名、零新增、零删减 |
| 主键 | 20 张表有主键（对应上游唯一索引）；**10 张表无主键**（上游本就没有唯一索引，不臆造） |
| 索引 | 12 个非唯一索引照搬上游 `list_indexes()` |
| 类型映射 | str→TEXT / int·bool→INTEGER / float→REAL / datetime→TEXT(ISO) / list·dict→TEXT(JSON) |

**关键教训（已写入对拍报告）**：字段集必须用**全量 `$objectToArray` 聚合扫描**，
抽样会系统性漏掉稀有字段——我曾因抽样 3000 条，漏了 `etf_daily.stage2_detail`、
`derived_skipped`、`ma150`、`ma200`，以及 `sector_daily.main_force`、`pioneer`、`followers`。

### 1.2 清理了我之前臆造的 3 张表 + 约 60 个臆造字段

- 删除表：`alerts`、`config`、`trade_dates`（上游不存在）
- 删除字段：`etf_basics.market/fund_type/...`、`stock_basics.pe_ttm/industry/...`、
  `tdx_servers.id/latency_ms`、`positions.volume/cost_price/...`、`watchlist.name/note/...` 等
- 主键列删不掉的表（`accounts`/`positions`/`watchlist`/`sync_tasks`/`tdx_servers`）
  改用**重建表**方式（建新表→搬同名列→删旧表→改名），数据无损保留

### 1.3 全量数据迁移完成

从上游 Mongo 迁移到 `yuquant-electron/tmp/full-migrate/yuquant.db`（约 4GB）：

```
迁移完成，共写入 13,892,979 条
stock_daily      12,323,047    sector_daily   533,609
etf_daily           241,011    index_daily     41,951
stock_status_daily  708,356    stock_restricted_release  13,881
etf_basics              214    stock_basics     5,242
（其余 22 个集合全部迁移）
今天（20261215）的数据按约定未迁移，留给明天测实时同步
```

迁移脚本 `tests/migrate_from_yuquant.py` 已重写为**30 集合通用**：按 SQLite 实际列自动取交集，
上游多出的字段会打警告，不再为每个集合手写字段映射。

### 1.4 新增的守卫工具（明天可以直接用）

| 文件 | 作用 |
| :--- | :--- |
| `yuquant-electron/tests/gen_upstream_schema.py` | 只读取证：全量扫上游字段 + `list_indexes()` → `upstream_schema.json` |
| `yuquant-electron/tests/test_schema_fidelity.py` | 92 项断言：表名集合 / 逐表字段 / 主键=唯一索引 / 非唯一索引覆盖 |
| `yuquant-electron/tests/migrate_from_yuquant.py` | 30 集合通用全量迁移 |
| `docs/parity/schema-parity.md` | 结构对拍报告（方法/结果/差异/待办） |
| `docs/database/schema-mapping.md` | 30 个集合逐个登记（已核对） |

上游更新后，**跑这两条命令就知道哪里跑偏了**：

```bash
/Users/yubo/Desktop/work/study/YuQuant/venv/bin/python tests/gen_upstream_schema.py
./python/.venv/bin/python tests/test_schema_fidelity.py
```

### 1.5 顺带修掉的问题

- `holidays` 改为上游 `{year, dates:[...]}` JSON 数组结构；因上游**无唯一索引**，
  读取改为「取并集」、写入改为「先删该年再写一条」
- `pytdx_source.py` 服务器排序 `id` → `name`（上游 `tdx_servers` 无 `id` 字段）
- `App.tsx` 中对已删除 `alerts` 表的引用 → `etf_alerts`
- 确认 `chg_pct` 是唯一权威涨跌幅字段（`change_pct` 上游全为 None，
  上游 `api/etf.py:93` 是 `change_pct=latest.get('chg_pct')`）

---

## 2. 存起来的疑问（明天要定）

### ❓ 疑问 1：ETF 列表页在真实 GUI 里到底对不对？

**为什么存疑**：我改了 12 列、改了排序白名单、改了 `chg_pct_calc` 计算、改了 `holidays` 结构，
但**沙箱跑不了 macOS GUI**（Electron 启动即 SIGTRAP），所有前端改动都只经过纯逻辑单测（25 项）。

**明天要做的**：主人本机 `./run.sh dev` 或 `./run.sh run`，看：
1. 12 列是否与 YuQuant 的 `ETFPage.jsx` 完全一致（列名、顺序、宽度）
2. 涨跌幅是否显示（现在依赖 `chg_pct` 列 + `LAG(close)` 兜底）
3. 排序点击是否正常（白名单：`chg_5d/10d/20d/50d/120d/close/amount/rps_10/50/120/change_pct/stock_code`）
4. 顶部交易日历提示是否正确显示「今日休市 / 最近交易日」

### ❓ 疑问 2：`etf_daily` 今天（20261215）的 3 行数据，同步时会不会重复插入？

**背景**：迁移时刻意跳过了今天，但上游 Mongo 里今天已有 3 条（`515880`/`588000`/`512000` 等）。
桌面端 `_is_etf_synced_for_date` 对「今天盘后」的判定是 `COUNT(is_final=1) >= expected`。

**存疑点**：如果这 3 条是测试残留（`is_final` 状态不确定），明天同步会怎样？需要实测。

### ❓ 疑问 3：`stock_restricted_release` 的迁移语义要不要重新跑一次？

**已发现的问题**：该表 `release_date` 是**未来解禁日**（实测 1192/15073 条为未来），
我最初按「今天之前」过滤，导致 15073 → 13881，**丢了 1192 条未来解禁计划**。

**已修**：迁移脚本已把该表从 `DATE_FIELD` 移除（改为全量迁移），但**已迁移的库还是少的**。
明天需要重跑该表（约 1 分钟）：

```bash
/Users/yubo/Desktop/work/study/YuQuant/venv/bin/python tests/migrate_from_yuquant.py \
    --db tmp/full-migrate/yuquant.db --collections stock_restricted_release
```

> 同类风险已排查：`etf_share_daily`（7259 全迁）、`stock_status_daily`（714074 全迁）都正常。

### ❓ 疑问 4：4GB 的库要不要瘦身 / 怎么交付给用户？

`stock_daily` 单独就 1232 万行，加上 `sector_daily` 53 万，整个库 4GB。
打包进安装包不现实。**明天要定策略**：
- 方案 A：首次启动时从上游库导入（需要用户能访问 Mongo，不现实）
- 方案 B：打包一个「精简历史库」（比如每张表只留最近 1~2 年），用户的完整历史靠增量同步补
- 方案 C：把库做成可选下载（首次启动提示「下载历史数据包」）

**这是产品决策，我不能自己定，明天请主人拍板。**

### ❓ 疑问 5：上游未提交改动里，有没有影响我已完成部分的？

**背景（2026-12-15 原始记录）**：当时记录「58 modified + 56 untracked」，数字已过期。
2026-12-16 只读复核：上游相对 tag `1.0.0` 有 **59 项 dirty（42 modified + 17 untracked）**，
完整证据见 `docs/parity/upstream-baseline.md`。

**已修正的结论（覆盖原「按当前工作区代码核对，不能看 HEAD」）**：原结论违反
`AGENTS.md` §0.11（上游 dirty/untracked 不属于 tag）与铁律 1（唯一真相源 = 上游实际代码 + 实际库 + 运行行为）。
正式口径：**一律以 tag `1.0.0` 指向的提交 `4625565` 的实际代码为准**（`git show 1.0.0:<path>`），
工作区未提交内容不得作为移植基线，也不得据此「修正」已对齐的算法。
若将来要纳入这些改动，必须先由上游打成真实新 tag，再由主人修改
`config/upstream-version.json` 的 `planned_development_tag` 后按 `<current>..<planned>` 增量流程移植。

### ❓ 疑问 6：`sqlite3` 的 `DROP COLUMN` 在有索引/主键依赖时会失败——当前兜底够不够？

现在的策略是「逐列删，删不掉的整表重建」。已实测通过（`accounts`/`positions`/`watchlist`/
`sync_tasks`/`tdx_servers` 五张表走了重建路径，数据无损）。
但**重建会丢掉该表原有的非主键索引**——目前只有 `positions`/`sync_tasks` 有附加索引，
且都由 `INDEX_SQL` 在补列后统一创建，所以没问题。**以后如果新增表要小心这个顺序**。

---

## 3. 明天的待办（按优先级）

| 优先级 | 事项 | 预计 |
| :--- | :--- | :--- |
| P0 | 主人本机跑 GUI，验证 ETF 12 列 + 交易日历（疑问 1） | 10 min |
| P0 | 重跑 `stock_restricted_release`（疑问 3） | 1 min |
| P1 | 定库交付策略（疑问 4）—— 需主人拍板 | — |
| P1 | ETF 实时同步实测：今天 20261215 的数据能否正确同步（疑问 2） | 30 min |
| P2 | 数据级对拍：同一日期区间，上游 Mongo 查询 vs 桌面 SQLite 查询逐行比对 | 2 h |
| P2 | 按当前工作区代码核对 ETF 因子算法（疑问 5） | 2 h |
| P3 | 打包：PyInstaller 塞 `pytdx` + `chinese_calendar`（`~/Library/Application Support/pyinstaller` 仍 EPERM） | 3 h |
| P3 | 下一阶段：股票/板块分析页 | — |

---

## 4. 明天的第一步（具体命令）

```bash
cd /Users/yubo/Desktop/work/study/YuQuant-Desktop/yuquant-electron

# 1. 先确认测试还是绿的
./run.sh test                      # 期望：203 通过

# 2. 补迁解禁表（疑问 3）
/Users/yubo/Desktop/work/study/YuQuant/venv/bin/python tests/migrate_from_yuquant.py \
    --db tmp/full-migrate/yuquant.db --collections stock_restricted_release

# 3. 把迁移库换成应用正式库（覆盖前先备份用户旧库）
cp ~/Library/Application\ Support/yuquant-electron/yuquant-data/yuquant.db \
   tmp/backup-app-db-$(date +%Y%m%d).db
cp tmp/full-migrate/yuquant.db \
   ~/Library/Application\ Support/yuquant-electron/yuquant-data/yuquant.db

# 4. 起 GUI 验证（疑问 1）
./run.sh dev
```

---

## 5. 当前文件状态

**已同步到 `resources/python/`**（运行时镜像，勿忘）：`db.py`、`holidays.py`、
`pytdx_source.py`、`backend.py`、`etf_engine.py`

**待确认是否同步**：无（本轮改动的 Python 文件都已镜像）

**构建产物**：`dist/` + `dist-electron/` 已是最新（`./run.sh build` 通过）
