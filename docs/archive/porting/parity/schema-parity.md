# 结构对拍报告：上游 MongoDB ↔ 桌面 SQLite

- **对拍日期**：2026-12-15（2026-12-16 复核：`sync_tasks` 空集合按代码补全 21 列，登记为已批准差异）
- **执行者**：ParityAgent（只读审计）
- **上游**：`mongodb://localhost:27017/yuquant`（只读访问，未做任何写入）
- **桌面**：SQLite（`yuquant-electron/resources/python/db.py` 的 `SCHEMA_SQL` / `INDEX_SQL`）
- **结论**：✅ **结构一致**（30/30 集合、字段 1:1、主键=唯一索引、非唯一索引全覆盖；唯一差异为 `sync_tasks` 的 21 列代码证据补全，属用户已批准差异，见 §4.1）

## 1. 对拍方法

| 维度 | 上游取证方式 | 桌面取证方式 |
| :--- | :--- | :--- |
| 集合/表清单 | `list_collection_names()` | `sqlite_master WHERE type='table'` |
| 字段全集 | **全量 `$objectToArray` 聚合扫描**（`$project`+`$unwind`+`$group`，不传输文档体） | `PRAGMA table_info()` |
| 唯一约束 | `list_indexes()` → `unique: true` | `PRAGMA table_info()` → `pk > 0` |
| 普通索引 | `list_indexes()` → 非唯一、非 `_id_` | `PRAGMA index_list()` + `PRAGMA index_info()` |
| 文档数 | `estimated_document_count()` | `COUNT(*)` |

> **关键教训**：最初用 `find({}, limit=3000)` 抽样，漏掉了 `etf_daily` 的 `stage2_detail`、
> `derived_skipped`、`ma150`、`ma200`，以及 `sector_daily` 的 `main_force`、`pioneer`、`followers`。
> 抽样会系统性低估稀有字段，**结构核对必须全量扫描**。

## 2. 结果汇总

| 核对项 | 断言数 | 通过 | 失败 |
| :--- | ---: | ---: | ---: |
| 集合数为 30 | 1 | 1 | 0 |
| 无缺失表 | 1 | 1 | 0 |
| 无多余表 | 1 | 1 | 0 |
| 逐表字段完全一致 | 30 | 30 | 0 |
| 主键 = 上游唯一索引 | 20 | 20 | 0 |
| 无唯一索引 → 无主键 | 10 | 10 | 0 |
| 非唯一索引照搬 | 30 | 30 | 0 |
| **合计** | **92** | **92** | **0** |

> 其中 `sync_tasks` 的字段断言用 `CODE_EVIDENCED_FIELDS` 的 21 列代码证据基线（上游集合为空，见 §4.1），其余 29 个集合的字段断言直接来自实际库全量扫描快照。

复现命令：

```bash
cd yuquant-electron
resources/python/.venv/bin/python tests/test_schema_fidelity.py   # 92 通过, 0 失败
./run.sh test   # 全量基线：IPC 19 / 后端 23 / PyTdX 22 / 日历 22 / Schema 92 / 渲染 25 = 203 全部通过
```

> 2026-12-16 复核：`./run.sh test` 六层共 **203 项全部通过**；Schema 92/92。`init_db()` 已在
> `tmp/full-migrate/yuquant.db`（历史迁移库）原地验证「旧 17 列 sync_tasks → 21 列 + 类型对齐」且幂等；
> 新一键迁移库 `tmp/fresh-migrate/yuquant.db` 验证空库自动建成 30 表、sync_tasks 21 列/类型正确。

## 3. 类型映射规则（已验证）

| BSON 类型 | SQLite 类型 | 示例字段 |
| :--- | :--- | :--- |
| string | TEXT | `stock_code`、`trade_date`、`name` |
| int32 / int64 | INTEGER | `is_final`、`is_stage2`、`total_count` |
| double | REAL | `close`、`chg_pct`、`rps_10` |
| bool | INTEGER (0/1) | `is_disable`、`done` |
| date / datetime | TEXT (ISO) | `update_time`、`created_at` |
| array / object | TEXT (JSON) | `dates`、`stage2_detail`、`snapshot` |

## 4. 差异与批准

除 §4.1 的已批准差异外，**其余 29 个集合与上游实际库结构一致**（字段 1:1、主键=唯一索引、非唯一索引照搬）。

### 4.1 已批准差异：`sync_tasks` 字段集与列类型（方案 A）

- **批准**：2026-12-16，用户经问答工具批准「方案 A：按代码补全 21 列并修正类型」。
- **原因**：上游 `yuquant.sync_tasks` 集合当前为**空集合（0 文档）**，实际库只能确认索引
  （`task_id` 唯一、`updated_at` 非唯一），无法得到字段集。桌面端若只建 0 列则任务系统无法工作。
- **证据**：上游 tag `1.0.0` 的写入代码 `app/data/task_manager.py`、`app/server/repositories/task_repository.py`，
  以及 `app/server/api/factors.py`、`app/server/services/factors_service.py`、
  `app/server/orchestrators/one_click_orchestrator.py`、`app/server/orchestrators/daily_recalc_orchestrator.py`、
  `app/server/api/etf.py` 的 `update_task_progress(**kwargs)` 调用点（`result`）。
- **差异内容**：
  1. 字段集 17 → 21：补 `failed_stocks`、`failed_at`、`cancelled_at`、`result`（均为 TEXT，JSON 存 list/dict）；
  2. 类型修正：`status` INTEGER→TEXT（枚举是字符串）、`current_stock` INTEGER→TEXT（多态：int 百分比/str 代码/str 日期/null）、`completed_at` REAL→TEXT（BSON datetime 与 ISO 字符串混写，统一 TEXT）。
- **未变**：字段名、主键 `task_id`、索引 `(updated_at)`、其余 17 列。
- **桌面实现与守卫**：
  - `yuquant-electron/python/db.py` `SCHEMA_SQL` 的 `sync_tasks` 21 列 DDL；
  - `init_db()` 的 `_sync_column_types()`：对已有旧库检测声明类型与 `SCHEMA_SQL` 不一致时用 `_rebuild_table()` 重建（SQLite 不能改列类型），已验证旧库 `status/current_stock/completed_at` 被修正且重复执行幂等；
  - `tests/test_schema_fidelity.py` 的 `CODE_EVIDENCED_FIELDS['sync_tasks']` 21 列基线（仅对空集合生效）；
  - 完整证据与字段逐列说明见 `docs/database/schema-mapping.md` §5.1。
- **收窄条件**：上游 `sync_tasks` 有文档落库后，重跑 `gen_upstream_schema.py` 并用实际库字段复核，届时取消或收窄此差异。

### 4.2 已纠正的历史误判

1. **`holidays` 无唯一索引** —— 早先我给 `holidays.year` 建了主键，属于臆造约束。
   上游同一年可以有多个文档，桌面端已放开主键，`_load_from_db` 改为按上游语义**取并集**，
   `_save_to_db` 改为「先删该年全部行，再写一行」，保证不累积重复。

2. **`stock_daily.amplitude` / `change_pct` 被误删** —— 早先我误判为臆造字段而加入删除清单，
   实际上游存在（存在率低但确实有）。已从删除清单移除并恢复建列。

## 5. 数据级对拍（未完成，下一步）

本次仅完成**结构级**对拍。数据级对拍（同一固定日期区间，上游查询结果 vs 桌面查询结果逐行比对）
对 `etf_daily` 已有迁移脚本可复现，但**尚未建立逐行数值比对断言**，列为本阶段待办。

已确认的口径：

- `etf_daily.chg_pct` 是涨跌幅的**唯一权威字段**（`app/server/api/etf.py:93` 以 `change_pct` 对外返回，DB 列为 `chg_pct`）；`change_pct` 不是需要对齐的列名。

仍需验证的点：

- 浮点精度（REAL 与 BSON double 均为 IEEE754 双精度，理论上无损，但字符串化输出可能不同）
- `stage2_detail` 等 JSON 字段的序列化顺序

### 5.1 行数对账（2026-12-16 完成）

对 `tmp/full-migrate/yuquant.db`（历史迁移产物）与上游实际库做 `COUNT(*)` 对账，结果见
`yuquant-electron/tmp/rowcount-compare.txt`：

- 已修正的结构问题：`sync_tasks` 残留 6 行清理为 0；`backfill_progress` 重复 36 行去重为 18；
  `weekly_summary` 旧 PK `(year,week_index)` 导致 27→5 覆盖，已重建为无 PK 并重迁回 27；
  9 张无唯一索引表（旧产物臆造 PK）全部重建为无 PK；`index_pe_daily` 清理 6 条历史残留。
- 剩余行数差异（如 `stock_daily` 12,328,268 vs 12,333,489、`stock_status_daily` 714,074 vs 720,122）
  来自**早期迁移脚本漏迁**，非结构问题；彻底对齐需 `./run.sh migrate` 全量重迁到新库。
  本次已验证新脚本一键建库（空库 → 30 表 + sync_tasks 21 列），全量重迁属产品/磁盘决策（见疑问 4）。
- `stock_alerts`（Mongo 6,547）属 tag `1.0.0` 之外的未提交新增集合，按 `AGENTS.md` §0.11 不迁移。

## 6. 附：上游证据快照

`yuquant-electron/tests/upstream_schema.json`，由以下命令生成（上游更新后重跑即可）：

```bash
/Users/yubo/Desktop/work/study/YuQuant/venv/bin/python tests/gen_upstream_schema.py
```

快照包含每个集合的：字段列表、索引（键 + 唯一性）、文档数。
