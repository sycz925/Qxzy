# 2026-12-18 目录/边界收敛与卡口审计

> 任务：保持移植契约与 IPC 契约不变，做治理文档去重、杂物与构建产物清理、Python 镜像与前端边界机器卡口、残余 IPC 分发审计、前端低风险 hooks/TS 边界优化。
>
> 上游基准：tag `1.0.0` @ `4625565590f5259febac1bfe9db49719ba38d1be`（只读，未修改）。
>
> 本次无数据库 Schema、业务算法、API 契约或 `shared/ipc-contract.json` 变更；只做适配层、类型边界、文档台账与卡口。

## 1. 审计发现

### 1.1 未登记 / 文档漂移
- `yuquant-electron/python/etf_alert.py` 实际被 `python/backend.py:349-353` 调用，但 `SOURCE_MAP.md` 未登记；已补登记并确认 `resources/python/etf_alert.py` 镜像一致。
- `yuquant-electron/README.md` 仍写 `akshare`、旧测试数量与“一键更新模拟实现”；`SOURCE_MAP.md` “ETF 因子引擎”仍写“纯标准库”。已改为 PyTdX 单源、numpy 数值路径、显式 unavailable。
- `SOURCE_MAP.md` 曾漏登记实际存在的 `docs/parity/etf-list-parity.md` 等对拍报告；已补充 `docs/parity/` 报告与计划台账（含历史 `upstream-baseline.md` 证据说明）。`docs/plans/2026-12-16-import-data-plan.md` 中的脚本路径已随 `import_batches.py` 迁移更新。
- `shared/ipc-contract.json` 未登记“已注册但暂不可用”的方法语义；已在 `yuquant-electron/README.md` 与源码注释/返回中明确：5 个方法仍保留契约注册，不删除、不 mock。

### 1.2 残留契约项与真实分发审计
- `etf:alertList`：真实调用方 `src/ETFAlertPage.tsx:68`，后端 `python/backend.py:75` 注册、`349-353` 调用 `etf_alert.get_alerts`。
- `settings:searchIndices`：`python/backend.py:96` 注册 `settings_search_indices`，由 `settings` 服务调用；无独立前端直接调用名。
- `sync_all`、`calculate_factors`、`check_alerts`、`fetch_stock_data`、`fetch_etf_data`：仍在 `shared/ipc-contract.json` 注册（契约不变），无真实业务实现；已改为统一返回 `{status:'unavailable', success:false}`，不 mock 成功。`App.tsx:192` 一键更新调用 `sync_all` 时会显示暂不可用。
- `db:*`：`useDB` 定义于 `src/hooks/useElectronAPI.ts:74`；组件直连调用已移除。`electronAPI.db` 仅经 hooks 暴露；`useDesktopData.ts` 收口 Dashboard/MainLayout 查询与状态轮询。
- `tests/test_ipc_contract.py` 保持并通过；新增 [4.1] 检查“注册方法均有实现函数”和“后端无（模拟）/模拟结果残留”。

### 1.3 前端边界与绕过点
- `src/SettingsPage.tsx:350` 的 `eslint-disable-next-line`、`src/components/TradingViewChart.jsx:1417` 的 `eslint-disable-next-line` 已移除/改为解释性注释。
- `src/SearchPage.tsx:15`、`src/StockAnalysis.tsx:23/25` 的 `@ts-ignore` 已移除，新增 `Stage2Cell.d.ts`、`components/TradingViewChart.d.ts`、`components/chart/snapshot.d.ts` 声明边界。
- `src/App.tsx` 中 Dashboard 的 `useEffect` 取数与 MainLayout 的 30s 轮询已收口到 `src/hooks/useDesktopData.ts`；轮询带 cleanup，组件卸载时清除 interval。
- `src/StockAnalysis.tsx` 的 `overlayName` 改为 `useMemo` 派生，移除冗余 `useEffect`。
- 新增 `scripts/check-frontend-boundaries.mjs`：禁止 `@ts-ignore`/`@ts-expect-error`/`@ts-nocheck`/`eslint-disable`、Renderer 导入 `electron/`/Node/数据库模块、`ipcRenderer`、hooks 外 `electronAPI.db`/`useDB`。

### 1.4 根目录与产物
- 保留 `yuquant-electron/etf.txt`：被 `python/backend.py`、`tests/test_backend.py:210`、`electron-builder.yml:111` 引用，且打包为资源。
- `yuquant-electron/import_batches.py` 移入 `scripts/import_batches.py` 并修正 `ROOT` 为项目根。
- 删除 `yuquant-electron/tree.md`、根 `归档.zip`、`.DS_Store`；删除 `dist/`、`dist-electron/`、`build/`、`python/build/`、`python/dist/`、`.electron-cache/`、`.npm-cache/`、`.pnpm-cache/` 与 `__pycache__`。
- 保留 `yuquant-electron/tmp/`（约 10G，含迁移/证据与临时测试库，已 gitignore）；`.mimocode/`、`.trae/` 保留（工具配置，已 gitignore）。
- 工作区无 git 仓库，无法验证“是否被跟踪”；已修正 `.gitignore`，新增 `dist-electron/`、`python/build/`、`python/dist/`、`.electron-cache/`、`.npm-cache/`、`.pnpm-cache/`、`.venv/`。

## 2. 实际运行结果

| 命令 | 结果 |
|---|---|
| `npm run typecheck` | ✅ 通过（`tsc --noEmit`，exit 0） |
| `npm run lint` | ✅ 通过：前端导入边界与绕过检查通过（31 个文件，exit 0） |
| `npm run check:mirror` | ✅ 通过：Python 镜像逐字节一致（13 个文件，exit 0） |
| `python3 tests/test_ipc_contract.py` | ✅ 21 通过 / 0 失败 |
| `./run.sh test` | ✅ exit 0；全部套件 0 失败 |

`./run.sh test` 分项结果：
- IPC 契约 21 / Python 镜像 13 文件 / 前端边界 31 文件
- 后端集成 23、pytdx 22、holidays 22、schema 92
- settings 20、ETF 列表 14、ETF 列表真实库 6、ETF 预警真实库 19
- 任务中心 25、行情 RPC 82、ETF 因子对拍 23、数据维护对拍 59
- Python 桥接 31、渲染层纯逻辑 25

> 测试日志保存在 `yuquant-electron/tmp/2026-12-18-run-test.log`（ignored）。上游 `venv` 存在，ETF 因子与数据维护对拍已实际运行通过。

## 3. 修改 / 新增 / 删除清单

### 修改
- `AGENTS.md`（§7 机器卡口规则、§8 DoD）
- `README.md`（文档去重，指向 AGENTS/契约/台账）
- `SOURCE_MAP.md`（etf_alert.py 登记、镜像/卡口/审计报告条目、失效引用与依赖描述修正）
- `.gitignore`（构建产物/缓存/venv）
- `agents/ProjectManagerAgent.md`、`agents/ImplementationAgent.md`、`agents/ParityAgent.md`（去重铁律，保留角色边界/决策矩阵/审计清单）
- `docs/architecture/electron-porting-contract.md`（§9 DoD 卡口）
- `docs/README.md`（索引与重复规则收敛）
- `yuquant-electron/README.md`（测试/Numpy/IPC 暂不可用/数据路径说明）
- `yuquant-electron/package.json`（typecheck/lint/check:mirror 脚本）
- `yuquant-electron/run.sh`（test 接入镜像/边界卡口；clean 清理 python/build、python/dist）
- `yuquant-electron/tests/test_ipc_contract.py`（[4.1] 注册实现与模拟残留检查）
- `yuquant-electron/python/backend.py` 与镜像 `resources/python/backend.py`（5 个未迁移方法改为显式 unavailable）
- `yuquant-electron/src/App.tsx`、`SettingsPage.tsx`、`SearchPage.tsx`、`StockAnalysis.tsx`、`components/TradingViewChart.jsx`
- `yuquant-electron/scripts/import_batches.py`（原根目录脚本迁入）

### 新增
- `yuquant-electron/scripts/check-python-mirror.sh`
- `yuquant-electron/scripts/check-frontend-boundaries.mjs`
- `yuquant-electron/src/hooks/useDesktopData.ts`
- `yuquant-electron/src/Stage2Cell.d.ts`
- `yuquant-electron/src/components/TradingViewChart.d.ts`
- `yuquant-electron/src/components/chart/snapshot.d.ts`
- `docs/parity/2026-12-18-audit-gates.md`（本报告）

### 删除 / 清理
- 根 `归档.zip`、`.DS_Store`
- `yuquant-electron/tree.md`
- 构建/缓存产物：`dist/`、`dist-electron/`、`build/`、`python/build/`、`python/dist/`、`.electron-cache/`、`.npm-cache/`、`.pnpm-cache/`、`__pycache__`

## 4. 未变更 / 风险声明

- `shared/ipc-contract.json`、`python/db.py` 表结构、量化算法、API 契约均未修改。
- 5 个未迁移 IPC 方法仍保留注册（避免破坏现有契约测试/调用方），但显式返回不可用；后续迁移时需按上游实现补全并更新 `SOURCE_MAP.md`。
- `tmp/` 保留大量迁移与证据数据，未删除；如需释放 10G 空间，可另行确认后清理。
- 未执行 git 跟踪审计（工作区无 `.git`）；已按忽略规则补齐，待接入版本库后验证。
