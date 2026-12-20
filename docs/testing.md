# 测试与质量卡口

以下命令均在 `yuquant-electron/` 目录执行。

## 快速入口

```bash
npm run typecheck       # TypeScript 严格检查（tsc --noEmit）
npm run lint            # 前端边界与绕过指令检查
npm run check:mirror    # Python 源码与运行时副本逐字节校验
./run.sh test           # 全量自动化测试（已包含上面三项）
```

`./run.sh test` 采用“失败即停止”的顺序：任何一步返回非零都会结束并返回该退出码。

## 四道静态/结构卡口

| 卡口 | 实现 | 检查内容 |
|---|---|---|
| 类型检查 | `npm run typecheck` → `tsc --noEmit` | 全项目 TypeScript 类型错误 |
| 前端边界 | `npm run lint` → `scripts/check-frontend-boundaries.mjs` | 禁止 `@ts-ignore` / `@ts-expect-error` / `@ts-nocheck` / `eslint-disable`；Renderer 禁止导入 `electron/`、Node 内置模块、`fs`/`path`/`child_process` 或数据库驱动；禁止 `ipcRenderer`；禁止 hooks 外使用 `electronAPI.db`/`useDB`；`electron/` 不得导入 `src/` |
| Python 镜像 | `npm run check:mirror` → `scripts/check-python-mirror.sh` | 递归比较 `python/` 与 `resources/python/` 下所有 `.py`（排除 `__pycache__`、`.venv`），缺失、孤儿或不一致都会失败 |
| IPC 契约 | `python3 tests/test_ipc_contract.py` | 检查 `shared/ipc-contract.json` 与 main / preload / backend / 渲染 hooks 的通道方法一致；注册的方法有实现；后端无“模拟成功”残留 |
| IPC 安全策略 | `node tests/test_ipc_policy.cjs` | 用 esbuild 编译 `electron/ipc-policy.ts` 后断言：Python 方法白名单（含 `db:init` 不对渲染层开放）、事件频道白名单、外链仅 https、`app:getPath` 白名单、资源路径防穿越、`saveFile` 选项过滤，以及 main/preload 的接线文本证据 |

## `./run.sh test` 的测试分层

| 层次 | 代表测试 | 说明 |
|---|---|---|
| 后端集成 | `test_backend.py` | 真实启动 Python 子进程走 JSON-RPC，验证 SQLite、事务、ETF 等能力 |
| 数据源与契约 | `test_pytdx_source.py`、`test_holidays.py`、`test_schema_fidelity.py` | 数据源适配、交易日历、表结构与索引 |
| 设置与账户 | `test_settings.py`、`test_task_center.py` | 系统配置、语录、实体列表、通达信服务器、任务状态 |
| ETF | `test_etf_list.py`、`test_etf_list_livedb.py`、`test_etf_alert.py` | ETF 列表查询语义、真实库端到端、预警记录 |
| 行情与页面后端 | `test_market_data.py`、`test_list_pages.py`、`test_market_review.py`、`test_calendar_data.py` | 行情 RPC、列表页、市场监控/分析、复盘日历 |
| 业务引擎 | `test_stock_alert.py`、`test_watchlist.py`、`test_strong_stock.py`、`test_strategy_service.py`、`test_industry_map.py`、`test_update_pipeline.py`、`test_one_click_sync.py`、`test_batch_prefetch.py`、`test_data_recovery.py` | 预警、自选、强势股、策略、产业地图、更新管线、批量预取、数据恢复 |
| 对拍 | `test_etf_factor_parity.py`、`test_data_maintenance.py` | 需要只读访问同级 `YuQuant` 的 Python 环境（路径见 `run.sh`）；环境不存在时脚本会提示并跳过 |
| 桥接与渲染逻辑 | `test_python_bridge.cjs`、`test_etf_logic.cjs`、`test_ipc_policy.cjs` | Node 侧加载实际模块，验证 Python 子进程桥接、ETF 纯逻辑与 IPC 安全策略白名单 |

`run.sh` 中实际测试清单是唯一入口；新增测试请加入相应分组并保持顺序可重复执行。

## GUI 冒烟与本地验证

```bash
./run.sh gui-smoke
```

- `tests/gui-smoke.cjs` 需要图形界面，在无显示环境的自动化沙箱中可能无法运行（Electron 可能因系统限制崩溃）。
- 可用 `npm run build` 后手动启动 `./run.sh run`，按主要页面做交互检查，并在提交前记录结果。
- 本机环境问题可用 `./run.sh doctor` 检查 Node、Electron、Python、venv 与依赖。

## 临时文件与测试数据

- 测试产生的临时数据库和日志位于 `yuquant-electron/tmp/`，已加入 `.gitignore`。
- `test_schema_fidelity.py` 使用 `tmp/schema-test/test.db`；对拍/集成测试也使用 `tmp/` 下的固定夹具库，不写应用正式数据库。
- 测试不得修改 `YuQuant` 上游目录或数据库；对拍脚本只读访问上游环境。
- 测试代码与文档中的业务约定变更时，同步更新本文件与 [AGENTS.md](../AGENTS.md)。

## 常见失败处理

1. **typecheck 失败**：按 `tsc` 输出修类型，不要加 `@ts-ignore` 跳过；为 JSX/JS 模块补充相邻 `.d.ts` 声明。
2. **lint 失败**：根据脚本输出的 `文件:行号` 调整导入或移除绕过指令；Renderer 需要的数据请走 `window.electronAPI` 或 hooks。
3. **镜像校验失败**：确认修改的是 `python/` 源文件，并把同名文件同步到 `resources/python/`（含子目录）。
4. **IPC 契约失败**：先核对 `shared/ipc-contract.json`，再同步 `electron/main.ts`、`electron/preload.ts`、`python/backend.py` 与 hooks 类型声明。
5. **对拍被跳过**：本机没有可读的 `YuQuant/venv` 时会跳过 ETF 因子与数据维护对拍，这是环境限制而非通过；需要完整验收时在有上游环境的机器上单独运行对应测试。
