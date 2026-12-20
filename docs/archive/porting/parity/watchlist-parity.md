# 自选股关注列表 1:1 对拍报告（2026-12-19）

## 1. 范围

| 层 | 上游（工作区实际文件，tag 1.0.0 未跟踪） | 桌面（yuquant-electron） | 状态 |
| --- | --- | --- | --- |
| 前端页 | `app/client/src/pages/WatchlistPage.jsx`(220)、`WatchlistAlertPage.jsx`(189) | `src/WatchlistPage.jsx`、`src/WatchlistAlertPage.jsx` | ✅ 1:1（仅 import 路径改写） |
| 标记组件 | `components/WatchlistMarkCell.jsx`、`components/watchlist/{MarkWizardModal.jsx,markPrompt.js}` | `src/WatchlistMarkCell.jsx`、`src/components/watchlist/*` | ✅ 1:1 |
| API | `api.js::watchlistApi`（8 方法） | `src/api/watchlistApi.ts` → `watchlist:*` RPC | ✅ 传输层 axios→callPython |
| 后端 | `app/server/api/watchlist.py` | `python/watchlist_data.py`（8 rpc_* 入口） | ✅ 1:1（HTTP→RPC 适配） |
| 仓储 | `app/server/repositories/watchlist_repository.py`(97) | `python/watchlist_repository.py` | ✅ 1:1（get_collection→calendar_db） |
| 引擎 | `app/engine/watchlist_alert.py`(912) | `python/watchlist_alert.py` | ✅ 已移植（见 stock-alert-parity.md） |
| 存储 | MongoDB `watchlist`/`watchlist_alerts` 集合 | SQLite 同名表（5/18 字段，PK code+type / code+trade_date+reason） | ✅ 已核对（schema-mapping.md §4） |

## 2. 对拍证据

### 2.1 固定夹具测试（tests/test_watchlist.py，49/49 通过）

夹具库 `tmp/watchlist-test.db`：stock_basics 000001/000002/000003、etf_basics 510300、sector_basics 880001；stock_daily 20261216（RPS/status）；stock_status_daily 覆盖状态；watchlist 4 条按 created_at 升序；预置 5 条 watchlist_alerts。

覆盖：
- `get_watchlist`：close/chg_pct→change_pct 解析、status 表覆盖 tdx_status、mark、RPS 字段、ETF/板块名称解析
- keyword 搜索（名称/代码）、rps_red one/two/three（阈值 87）、tdx_status 包含筛选（红/绿）
- 排序：close asc/desc、mark desc（无标记排后）、change_pct desc
- `add`/`find_type`（stock/etf/sector/未知）、空代码 400、未知 400、重复 409
- `set_mark` 写回、空串清除、超 12 字 400、未关注 404；`batch_set_marks` updated/skipped
- `get_alerts` 分类 red/green/ene/ma、未知分类 400、日期过滤、分页
- `remove` 联动清理该代码预警、重复 remove 404
- 8 个 RPC 入口可调用

### 2.2 语义照搬点

- `watchlist` 集合 5 字段、`watchlist_alerts` 18 字段，字段名 1:1（schema-mapping.md §4 已核对）。
- `chg_pct`→`change_pct` 投影重命名照上游 resolve_entry（对外字段保持上游契约，非桌面自造）。
- RPS 红阈值 87、mark 12 字上限、错误 status_code（400/404/409）与 message 语义照上游 api/watchlist.py。
- `useQuery` 扩展 `useQueryClient.invalidateQueries({queryKey})`：对应上游 React Query 的缓存失效语义，供标记/增删后立即刷新列表。

## 3. 差异与已批准例外

| 项 | 上游 | 桌面 | 登记 |
| --- | --- | --- | --- |
| HTTP 路由 | FastAPI `@router.get/post/patch/delete` | stdin/stdout JSON-RPC `watchlist:*` | Electron 适配层（AGENTS.md §7） |
| 存储访问 | `get_collection(typ)`（Mongo） | `_COLLECTION_MAP` + `calendar_db.get_db()`（SQLite） | Electron 存储适配（schema-mapping.md §6） |
| `bulk_set_marks` | pymongo `UpdateOne` + `bulk_write` matched_count | `calendar_db.bulk_write` 聚合 matched_count | 存储适配，语义一致 |
| 页面源文件 | 工作区未跟踪（不属于 tag 1.0.0） | 1:1 移植 | 用户 m04567/m04653 指示按实际源码移植，已批准例外（upstream-version.md） |

## 4. 卡口

- `python/.venv/bin/python tests/test_watchlist.py` → 49 通过 / 0 失败。
- `npm run check:mirror` → 51 文件逐字节一致（含 watchlist_repository.py/watchlist_data.py）。
- `npm run typecheck` / `npm run lint` → 通过。
- `./run.sh test` → 全量 770 项（含本层 49 项）。

## 5. 复现

```bash
cd yuquant-electron
python/.venv/bin/python tests/test_watchlist.py
./run.sh test
```
