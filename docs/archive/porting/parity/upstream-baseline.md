# 上游 Git 基线台账（任务开始/结束记录）

> 强制规则：`AGENTS.md` §8（开工前必读 / Definition of Done）、§0.11（上游只读 + Tag 唯一真相源）。
> 上游工作区（只读）：`/Users/yubo/Desktop/work/study/YuQuant`
> 唯一可编辑版本入口：`config/upstream-version.json`
> 工作区**没有 `.git`**，本台账是上游提交/工作区状态的只读证据记录，不在桌面端执行 git 写操作。

## 1. 基线定义

| 项 | 值 |
| :--- | :--- |
| 当前开发 tag | `1.0.0`（annotated tag） |
| tag 对象 | `8ac45eec5f926ca3f94637f3ad4b3bb94e399dbc` |
| tag → commit（`1.0.0^{commit}`） | `4625565590f5259febac1bfe9db49719ba38d1be` |
| HEAD commit | `4625565590f5259febac1bfe9db49719ba38d1be`（与 tag 一致） |
| 提交时间 | 2026-12-15 22:06:30 +0800 |
| 提交标题 | `feat: 策略模块、语录轮播与管理、强板块/新高标记、提醒与多页面优化` |
| 仓库 tag 列表 | 仅 `1.0.0`（无其他 tag） |

> 解析 tag 时**必须**用 `git rev-parse "1.0.0^{commit}"` 剥掉 annotated tag 层；直接 `git rev-parse 1.0.0` 得到的是 tag 对象哈希，不是提交。

## 2. 任务记录

| 日期 | 任务 | 开始/结束 | tag→commit | 工作区状态 | 结论 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-12-15 | ETF 阶段 2 移植（数据同步/因子/列表/日历） | 开始 | `1.0.0` → `4625565` | 22 项 dirty（见历史记录） | 以 tag 为唯一基准，dirty 不纳入 |
| 2026-12-15 | 同上 | 结束 | `1.0.0` → `4625565` | 30 项 dirty（24 modified + 6 untracked） | 30 张表结构对拍 92/92 通过 |
| 2026-12-16 | `sync_tasks` 空集合字段补全（方案 A）续接 | 开始 | `1.0.0` → `4625565` | **59 项 dirty（42 modified + 17 untracked）** | 见 §3 与证据快照；dirty 均为 tag `1.0.0` 之外的新工作，不纳入本次移植 |
| 2026-12-16 | 同上 + 台账/脚本对齐 | 结束 | `1.0.0` → `4625565`（未变） | 同开始状态（只读核对，未写入上游） | 21 列 DDL + 类型对齐，Schema 对拍 92/92 通过 |

## 3. 2026-12-16 工作区状态（只读核对）

上游工作区相对 tag `1.0.0` 有 **59 个 porcelain 条目：42 个已跟踪文件修改 + 17 个未跟踪文件**。
这些改动全部发生在 2026-12-15 22:06 之后（tag 打完后），属于「股票预警 / 仓位三角 / 周月绿 / TDX 状态」等新功能开发，**不是 tag `1.0.0` 的组成部分**。按 `AGENTS.md` §0.11 / §0.8：

- 移植与验收**只按 tag `1.0.0` 的实际代码**（`git show 1.0.0:<path>`）与本任务已迁移的数据结构，不读取工作区未提交的算法/页面/集合作为基准；
- 不修改上游任何文件，不在上游目录写日志/缓存/构建产物，不新建/移动/删除 tag；
- 若将来要纳入这些新功能，必须先由上游打成真实新 tag，用户把 `config/upstream-version.json` 的 `planned_development_tag` 改为该 tag，再按 `<current>..<planned>` 增量流程移植；当前**无该 tag，禁止臆造或自行创建**。

### 3.1 已跟踪修改（42 个）

按目录分组（完整清单见 `baselines/2026-12-16-porcelain.txt`、`baselines/2026-12-16-numstat.txt`、`baselines/2026-12-16-diffstat.txt`）：

- `app/client/src/`（3）：`App.jsx`、`api.js`、`index.css`
- `app/client/src/components/`（2）：`AlertReasonTag.jsx`、`StatusSlogan.jsx`
- `app/client/src/components/chart/`（1）：`indicators.js`
- `app/client/src/components/position/`（5）：`PositionDetailDrawer.jsx`、`PositionEntryDialog.jsx`、`utils.js`、`WeeklyReviewPanel.jsx`、`TradeTriangle.jsx`
- `app/client/src/pages/`（9）：`ETFAlertPage.jsx`、`PositionPage.jsx`、`SearchPage.jsx`、`StockAnalysis.jsx`、`StockPage.jsx`、`StrongSectorPage.jsx`、`WatchlistAlertPage.jsx`、`WatchlistPage.jsx`、`StockAlertPage.jsx`
- `app/data/`（2）：`db.py`、`holidays.py`
- `app/engine/`（3 已跟踪）：`ene_alert.py`、`position_risk.py`、`watchlist_alert.py`
- `app/server/`（1）：`main.py`
- `app/server/api/`（4）：`alert.py`、`market_review.py`、`stocks.py`、`watchlist.py`
- `app/server/services/`（4）：`alert_recheck_service.py`、`period_review_service.py`、`position_service.py`、`stock_status_service.py`
- `docs/plans/`（2 已跟踪）：`2026-08-08-tdx-formula-overlay.md`、`2026-10-16-position-risk-management.md`
- `tests/`（8 已跟踪）：`test_alert_reason_tag.py`、`test_etf_alert_status.py`、`test_etf_week_red.py`、`test_status_consistency.py`、`test_stock_status.py`、`test_tdx_status_month.py`、`test_watchlist_alert_rules.py`、`test_watchlist_alert_status.py`

diffstat：`42 files changed, 1299 insertions(+), 321 deletions(-)`。

### 3.2 未跟踪文件（17 个）

| 文件 | SHA-256 |
| :--- | :--- |
| `app/client/src/components/position/TradeTriangle.jsx` | `b8bd60f1ec00b6e3d3f71ae950617c8fa6ab860b5886a9bd950727c439e18f91` |
| `app/client/src/pages/StockAlertPage.jsx` | `b151d05af013be22d5bcb5edcd28973ddb228544aa76a5cc2bff1778a17ab0e1` |
| `app/engine/stock_alert.py` | `9ae0c082da305126cd85a40bd09db887749d6930111b70b4dfc7a88f1fb76432` |
| `app/engine/tdx_status.py` | `ad56fd6213d2af83631118fb889fe3144c651286f4a56f93c297210206d083ae` |
| `docs/plans/2026-12-16-alert-week-month-green.md` | `ee986a53e91f7b012d36af7ff3f5a68cfdc2be6fff7e7abfce76801a7c8e9066` |
| `docs/plans/2026-12-16-stock-alert.md` | `6cbde9e644697c2bd90b2eb9d2c0798a08c33282a76e815d3b6060019c5be98d` |
| `docs/plans/2026-12-16-trade-triangle.md` | `798cd6b4eafa7cb5c844dee0b68d94213898eb4cffb3f47e6e1a52c605faa912` |
| `tests/test_alert_category_filter.py` | `294c17a86b24f5a9ebd8b2f5bfcac325f217159c4ee9cc4836b2d64cdee5f784` |
| `tests/test_alert_kline_period.py` | `5e1388a33edd95345940ac0cf9e07744d528fb15c67e84b50bc0a45ee177f60e` |
| `tests/test_period_review_realized_rr.py` | `d74e32f5ba348604aa713fb6b9513973ab0b8baca0ce6551807bd2256298444d` |
| `tests/test_position_row_highlight.py` | `04fae918d164228f2a8ad0de0458458f03ebfd950771986d5849002a64161504` |
| `tests/test_stock_alert.py` | `c0ec8c057855f37afac367be238b6b26d6d884fae8b25a5836b000f0c0bd9ebc` |
| `tests/test_tdx_status.py` | `785d98123ee6a8145a291b3b35dba445e407dea261f34bed20d2070faa7d11da` |
| `tests/test_trade_triangle.py` | `5a85c0e0f37f2c4857395798fca31fc78f454a241b683cb943bf0287740d40e0` |
| `板块指数20261018.xls` | `d8493db2a62de7fe2146e21edf9e54b9d2c8423a6b5cb1aa327cf721277018b2` |
| `概念板块.txt` | `6eb4fde0bf6a6d8c46d0038c2d44c3863e577a670f0e7d22261357cbab43d6f4` |
| `需求.txt` | `feee554bcc742a178a60f9e99f090bd72e6004365a3b9357eb57219d2fafe50c` |

聚合哈希（`git ls-files --others --exclude-standard -z | xargs -0 shasum -a 256 | shasum -a 256`）：
`8586bb2dd9c5caef5ca84ad187cc66559890f20c2368fdc2cbea049750e236b8`

> 哈希方法说明：必须先 `git ls-files --others --exclude-standard -z` 列出未跟踪文件，再逐个 `shasum -a 256` 并对结果整体再哈希；这与早期记录的 `4c2dc0f5…` 方法一致，但文件集合随时间变化，值必然不同。

### 3.3 对移植的影响

- `app/data/db.py`、`app/data/holidays.py` 的修改发生在 tag 之后：桌面端 `python/db.py`、`python/holidays.py` **只按 tag `1.0.0` 实现**，不吸收工作区新增字段/函数（例如 `holidays.py` 工作区新增的 `last_trade_day_of_month` 等）。
- 未跟踪的 `stock_alerts` 集合及 `app/engine/stock_alert.py` 属于 tag 之外：实际库中虽有 `stock_alerts`（约 6.5k 文档），桌面端**不登记、不迁移**，等待上游打新 tag。
- 本次 `sync_tasks` 方案 A 的证据全部来自 tag `1.0.0` 的 `app/data/task_manager.py` 与 `app/server/repositories/task_repository.py` 等，不引用工作区未提交内容。

## 4. 证据快照文件

归档于 `docs/parity/baselines/`（采集时间 2026-12-16 20:53）：

- `2026-12-16-porcelain.txt`：`git status --porcelain=v1` 完整输出（59 行）
- `2026-12-16-diffstat.txt`：`git diff --stat`（42 files changed, 1299 insertions(+), 321 deletions(-)）
- `2026-12-16-numstat.txt`：`git diff --numstat`
- `2026-12-16-untracked-hashes.txt`：17 个未跟踪文件的 SHA-256
- `2026-12-16-untracked-aggregate.txt`：未跟踪文件集合聚合哈希

采集命令（只读，均在 `/Users/yubo/Desktop/work/study/YuQuant` 执行，快照写入桌面工作区）：

```bash
U=/Users/yubo/Desktop/work/study/YuQuant
D=/Users/yubo/Desktop/work/study/YuQuant-Desktop/docs/parity/baselines
cd "$U"
git status --porcelain=v1 > "$D/2026-12-16-porcelain.txt"
git diff --stat       > "$D/2026-12-16-diffstat.txt"
git diff --numstat    > "$D/2026-12-16-numstat.txt"
git ls-files --others --exclude-standard -z | xargs -0 shasum -a 256 > "$D/2026-12-16-untracked-hashes.txt"
git ls-files --others --exclude-standard -z | xargs -0 shasum -a 256 | shasum -a 256 > "$D/2026-12-16-untracked-aggregate.txt"
```

## 5. 更新规则

- 每次任务开始/结束：重新执行上述只读采集，更新 §2 任务记录表；若工作区状态变化，新增一份带日期的 `baselines/YYYY-MM-DD-*.txt` 快照，不覆盖历史。
- 校验 tag 解析：`git -C "$U" rev-parse "1.0.0^{commit}"` 必须等于 `4625565590f5259febac1bfe9db49719ba38d1be`；不一致说明上游 tag 被移动，停止并上报（禁止修改/移动 tag）。
- 若 `config/upstream-version.json` 的 tag 变更，按新 tag 重新记录基线，并在 `docs/parity/upstream-version.md` 同步。
