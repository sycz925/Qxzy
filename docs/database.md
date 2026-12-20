# 数据库说明

## 存储位置

数据库是单个 SQLite 文件，由 Electron 主进程定位后传给 Python 侧车：

```text
<应用数据目录>/yuquant-data/yuquant.db
```

**应用数据目录按"便携模式"解析**（`electron/main.ts::getPortableDataDir`）：

- **开发模式**（未打包）：继续用 `app.getPath('userData')/yuquant-data/`，避免污染 `node_modules/electron`。
  - macOS：`~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db`
- **打包版**：数据目录放到**应用旁**（相对可执行文件），删除应用时数据一并可见可删：
  - macOS：`.app` 同级目录（如 `/Applications/yuquant-data/yuquant.db`）——跳到 bundle 外以免破坏代码签名；
  - Windows：exe 同级目录（如 `C:\Program Files\启行智研\yuquant-data\yuquant.db`）。
  - 便携目录不可写时（如 macOS 装在无写权限的 `/Applications`、或 Windows 无管理员权限），自动回退到 `app.getPath('userData')`。
- 首次启动时若便携目录无库而旧的 userData 目录有库，会自动迁移过去。

**首次导入初始数据**：新安装是空库，数据恢复页会引导导入随安装包提供的精简数据文件（近 2 年行情，SQLite 裸文件）；通过 `dataRecovery:importData` 用 SQLite backup API 覆盖当前库，随后 `db:init` 重建连接。导出脚本见 `yuquant-electron/scripts/export_initial_data.py`。

数据库使用 WAL 模式。备份或迁移数据时建议先退出应用，再复制数据库文件（以及同目录可能存在的 `-wal`/`-shm` 文件），或使用 SQLite 的备份接口。

## 结构来源

- 表结构与初始化逻辑在 `yuquant-electron/python/db.py`；
- 仓储与业务访问在 `yuquant-electron/python/`（如 `etf_*`、`watchlist_*`、`position_*`、`market_*`、`stock_*`、`sector_*` 等模块）；
- 应用启动时由主进程调用 `db:init`，Python 初始化数据库并创建表、字段与索引；
- 当前包含 31 张业务表，覆盖行情、ETF、板块、自选、预警、持仓、策略、任务与配置等模块。完整表名/字段/索引定义以 `python/db.py` 和测试快照为准。

历史上从 YuQuant MongoDB 迁移时，集合名与表名、字段名与列名保持一一对应；规范化存储的差异与已确认的例外记录在历史归档的 `docs/archive/porting/schema-mapping.md` 与 `docs/archive/porting/parity/schema-parity.md` 中。

## 字段与数据约定

- **日期**：`trade_date` 等日期列使用定宽 8 位字符串 `YYYYMMDD`，写入前统一补零。字典序与日期序一致，可直接使用 `>=`、`<=`、`BETWEEN` 比较；不要用 `datetime()`、`strftime()` 或 `julianday()` 改变原有比较与排序语义。
- **空值**：缺失字段保持 `NULL`，不要用空字符串、0 或默认日期替代。
- **布尔**：SQLite 中以 0/1 存储，读取/写入时保持布尔语义。
- **RPS 等计算字段**：数据不足时保持约定值（如 RPS 为 `-1`），不要改为 0 或 `NULL`。
- **JSON/嵌套数据**：如以文本列保存 JSON，读写时由 Python 层负责序列化与反序列化，保持对外结构调整一致。嵌套文档里的 `datetime`/`date`（上游 Mongo 的 BSON 日期，经 FastAPI 编码为 ISO 字符串）写入 JSON 文本时统一用 `.isoformat()`，读取时得到同形 ISO 字符串（如持仓 `snapshot.update_time`）。
- **任务表**：`sync_tasks` 为通用任务状态表，字段与上游写入代码保持一致（含 21 列）。任务状态更新需遵守已有状态流转与清理逻辑。

## 初始化与变更

1. 修改表或索引定义时，编辑 `python/db.py`，并同步 `resources/python/db.py`。
2. 更新本文件；如有结构性差异或兼容处理，记录在 `docs/` 下对应文档或测试注释中。
3. 运行：

```bash
cd yuquant-electron
npm run check:mirror
./run.sh test
```

`tests/test_schema_fidelity.py` 会校验表名集合、逐表字段、主键/唯一索引与非唯一索引（基于 `tests/upstream_schema.json` 快照）。`tests/gen_upstream_schema.py` 可在只读访问上游 MongoDB 时重新生成快照；没有上游环境时，至少确保 `python/db.py` 与现有测试通过。

## 数据访问规则

- 只有 Python 侧车访问 SQLite；Electron 主进程和 React 渲染层都不直接打开数据库。
- 渲染层通过 `src/hooks/useDB.ts` / `useDesktopData.ts` 与 `src/hooks/useElectronAPI.ts` 间接访问；业务 SQL 放在 Python 的仓储/数据模块中。
- 新增或修改数据库接口时，同步更新 `shared/ipc-contract.json` 与对应测试。

## 数据迁移与导入

- `./run.sh migrate`：从本机可访问的 YuQuant MongoDB 只读导入数据到当前 SQLite（需要可用的 `pymongo` 环境；安装包内不包含此依赖）。
- `scripts/import_batches.py`：把迁移库中的数据按批次导入应用正式库，支持断点续传与备份（见归档计划 `docs/archive/porting/plans/2026-12-16-import-data-plan.md`）。
- 应用首次运行只有空表结构与必要元数据；ETF 日线、股票日线、板块数据等需通过页面同步或迁移导入后才会出现。

## 数据校验

- 结构校验：`yuquant-electron/tests/test_schema_fidelity.py`
- 数据级对拍：`tests/test_etf_factor_parity.py`、`tests/test_data_maintenance.py`（需要只读访问上游 `YuQuant` 环境）
- 业务数据测试：`tests/test_market_data.py`、`tests/test_etf_list_livedb.py`、`tests/test_calendar_data.py` 等

完整运行入口与分层说明见 [testing.md](testing.md)。
