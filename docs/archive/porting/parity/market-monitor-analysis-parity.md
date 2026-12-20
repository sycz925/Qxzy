# 市场监控 / 市场分析移植对拍报告（2026-12-19）

## 1. 范围与基准

用户 m04567「日历每日详情市场监控和市场分析……还没有做」、m04653 goal 第 2/30 轮要求补齐。
唯一基准 = 上游工作区实际源码（tag `1.0.0` 未跟踪的新增/修改文件，已按用户指示批准为例外），上游只读，桌面只做 Electron 适配（import 重写、Mongo→SQLite、FastAPI→JSON-RPC）。

| 桌面文件 | 上游实际文件 | 行数 |
| :--- | :--- | ---: |
| `yuquant-electron/python/market_data_service.py` | `app/server/services/market_data.py` | 1145 |
| `yuquant-electron/python/market_signals.py` | `app/server/services/market_signals.py` | 1145 |
| `yuquant-electron/python/market_sectors.py` | `app/server/services/market_sectors.py` | 803 |
| `yuquant-electron/python/market_ai.py` | `app/server/services/market_ai.py` | 71 |
| `yuquant-electron/python/index_ratio_service.py` | `app/server/services/index_ratio_service.py` | 129 |
| `yuquant-electron/python/market_review.py` | `app/server/api/market_review.py` | 917 |
| `yuquant-electron/python/market_analysis.py` | `app/server/api/market_analysis.py` | 482 |
| `yuquant-electron/python/deepseek_analyst.py` | `app/server/services/deepseek_analyst.py` | 871 |
| `yuquant-electron/python/stock_repository.py` | `app/server/repositories/stock_repository.py` | 243 |
| `yuquant-electron/python/sector_repository.py` | `app/server/repositories/sector_repository.py` | 178 |
| `yuquant-electron/python/market_analysis_repository.py` | `app/server/repositories/market_analysis_repository.py` | 117 |
| `yuquant-electron/python/trading_status.py` / `limit_rules.py` / `cache.py` / `factor_engine.py` / `factors_service.py` | 上游同名或对应函数 | 25 / 57 / 62 / — / — |

移植脚本：`yuquant-electron/tmp/port_market_services.py`（一次性，`git show`/只读读文件 → 字符串替换 import → 写桌面 python/）。

## 2. 真实应用库只读冒烟

只读路径 `/Users/yubo/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db`（`db_module._db_path` 注入）：

| 端点/函数 | 结果 |
| :--- | :--- |
| `get_latest_trade_date()` | `20261216` |
| `overview()` | 成功 2.2s，返回 trade_date `20261215` |
| `signals()` | 成功：5,221 只，above_ma50_pct 26.4，new_high 248 |
| `new_high_blocks()` | 成功（source=cache） |
| `low_position_sectors()` / `active_sectors()` | `cached=True`，sectors=[] |
| `group_stats()` | 成功 |
| `status_badge('880003')` | 成功：日蓝周蓝月绿 |
| `index_ratio()` | 成功：36,626 字节 |
| `ai_analysis()` | `need_generate=True`（未命中缓存，不伪造 AI 结果） |
| `ai_input_data()` | 成功：4,429 字节 |
| `bubble(stock)` / `active_pool()` | 成功（active_pool=0 stocks） |

沙箱下 `base-data(cr5/bti)` 与 `sector-detail` 报 `attempt to write a readonly database`：属沙箱只读限制（代码路径需 upsert `base_data_daily`/update `sector_daily.pioneer`），非业务缺陷；写路径需在 danger-full-access 下复核（见 §5）。

## 3. 固定夹具测试

`yuquant-electron/tests/test_market_review.py`（固定夹具库 `tmp/market-review-test/test.db`）：**36/36 通过**。
- 纯函数 17 项：`limit_rules` 管道、`parse_limit_rows`、`trading_status.parse_status_text`/`weekly_tone`、`_period_limit`（day=168/week=736/未知=120）、`_bucket_of`（15 档、2.0→7、-15→14）、`build_chg_distribution`（15 档计数）、`_quantile_groups`。
- calendar_db 适配 6 项：bool 列 True/False 还原、`amount_pct` 数值化、REAL 列声明（PRAGMA）、`aggregate($cond/$gt)` 输出 `[{'_id': None, 'total': 1, 'above': 1}]`。
- 固定夹具 RPC 13 项：overview 参数透传、HTTPException→ValueError、ai-analysis 命中/未命中结构、status-badge、index-ratio、base-data(cr5)、get_analysis 参数回退、`generate_ai_analysis` 真实创建后台任务（success True + task_id，非 mock）。

## 4. 已登记差异

| 差异 | 原因 | 影响 |
| :--- | :--- | :--- |
| 模块名 `market_data_service.py`（避开桌面 `market_data.py` 行情 RPC） | 两者同名会覆盖 | 仅 import 路径，无业务影响 |
| `from pymongo import UpdateOne` → `from calendar_db import UpdateOne` | 桌面无 pymongo；`bulk_write` 已实现 UpdateOne/InsertOne/DeleteOne | 无 |
| `deepseek_analyst._limit_counts` 聚合 → 等价 SQL（19.9/29.9/9.9 阈值） | SQLite 无 `$switch` 管道 | 无（同阈值同口径） |
| `_TaskManagerAdapter.create_task(name, steps=None)` 补齐 | 上游 `generate_ai_analysis` 用该签名 | 无 |
| `market_analysis` `update_time` 加 `hasattr(isoformat)` 守卫 | 桌面仓储返回 ISO 字符串而非 datetime | 无（原样输出字符串） |
| `market_review` 生成器线程需要写库 | 沙箱只读时只测读路径 | 不 mock；写路径待 danger-full-access 复核 |
| 页面 import 路径改写 | Electron 渲染层页面在 `src/` 根，组件在 `src/components/` | `'../api'`→`'./api'`、`'../components'`→`'./components'`；`AiAnalysis` 截图 `fetch('/api/screenshot/compress')`→`compressScreenshot()`（同一 `screenshot:compress` RPC）；业务行为一致 |

## 5. 卡口

- `npm run check:mirror`：49 文件逐字节一致。
- `npm run typecheck`：exit 0；`npm run lint`：69 文件通过（2026-12-19）。
- `tests/test_market_review.py`：36/36。
- `./run.sh test`：全量 721 项（待末次全量执行确认，含 danger-full-access 下 livedb 写库层）。
- `npm run build`：待末次执行确认。

## 6. 复现

```bash
cd /Users/yubo/Desktop/work/study/YuQuant-Desktop/yuquant-electron
./resources/python/.venv/bin/python tests/test_market_review.py
npm run typecheck && npm run lint && npm run check:mirror
./run.sh test
npm run build
```
