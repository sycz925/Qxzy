# 启行智研 — 应用开发手册

本目录是 Electron 应用的源码根。项目功能、总体架构与数据说明见 [根 README](../README.md)，架构与测试细节见 [docs/architecture.md](../docs/architecture.md) 与 [docs/testing.md](../docs/testing.md)。

## 环境要求

- Node.js 18+ 与 npm
- Python 3.10+（开发环境使用 3.14）
- macOS / Linux / Windows 桌面环境（当前主要在 macOS 上开发与验证）

## 首次安装

```bash
cd yuquant-electron

npm install

python3 -m venv resources/python/.venv
resources/python/.venv/bin/pip install -r python/requirements.lock   # 锁定的基线环境（含 PyInstaller）；requirements.txt 保留为直接依赖声明

./run.sh doctor
```

- `resources/python/.venv/` 是开发模式下的 Python 运行环境；`resources/python/*.py` 是 `python/*.py` 的运行时副本，需保持逐字节一致。
- 安装或升级 Python 依赖后，先执行 `./run.sh doctor` 确认环境。
- `npm install` 会下载 Electron 二进制；若启动报 `SIGTRAP`，见下方「常见问题」。

## 开发与运行

```bash
# 开发模式：编译主进程，启动 Vite，再打开 Electron
./run.sh dev

# 完整构建（tsc + Vite + esbuild）
npm run build

# 启动已构建版本
./run.sh run

# 打包安装包
./run.sh package
```

> 直接运行 `npm run dev` 只会启动 Vite；`npm run electron:dev` 会用 `concurrently` 同时启动 Vite 和 Electron，也可作为开发入口。

### 常用命令

| 命令 | 说明 |
|---|---|
| `./run.sh dev` | 开发模式（Vite 热更新 + Electron） |
| `./run.sh build` | 完整构建，输出 `dist/` 与 `dist-electron/` |
| `./run.sh run` | 构建（如缺失）后启动 Electron |
| `./run.sh package` | 通过 electron-builder 生成当前平台安装包至 `dist-electron/` |
| `./run.sh test` | 运行全量自动化测试 |
| `./run.sh doctor` | 检查 Node、Electron、Python 与依赖 |
| `./run.sh clean` | 清理 `dist/`、`dist-electron/`、`python/build/`、`python/dist/` |
| `./run.sh gui-smoke` | GUI 冒烟测试（仅在有图形界面的本机执行） |
| `./run.sh migrate` | 从本机 `YuQuant` MongoDB 导入历史数据（只读上游） |
| `npm run typecheck` | `tsc --noEmit` |
| `npm run lint` | 前端导入边界与绕过指令检查 |
| `npm run check:mirror` | `python/` 与 `resources/python/` 逐字节校验 |
| `npm run build:electron` | 仅编译 Electron 主进程（esbuild） |

构建与检查脚本的入口：

- `scripts/build-electron.mjs`：把 `electron/main.ts`、`electron/preload.ts` 编译到 `dist-electron/`。
- `scripts/check-frontend-boundaries.mjs`：检查 `electron/` 与 `src/` 的越层导入和 `@ts-ignore` / `eslint-disable` 等绕过。
- `scripts/check-python-mirror.sh`：递归比对两份 Python 源码。
- `tests/`：契约、后端、数据源、业务回归、对拍与渲染逻辑测试。

## 进程模型

```text
┌──────────────────────────────┐
│ Renderer（React + Vite）      │
│  window.electronAPI           │
└──────────────┬───────────────┘
               │ contextBridge + IPC invoke
┌──────────────▼───────────────┐
│ Electron main（main.ts）      │
│ 窗口 / 单实例 / 用户数据路径   │
│ 管理 Python 子进程与 JSON-RPC │
└──────────────┬───────────────┘
               │ stdin/stdout，逐行 JSON
┌──────────────▼───────────────┐
│ Python backend.py             │
│ 服务 / 仓储 / 因子 / 数据源   │
└──────────────┬───────────────┘
               ▼
        SQLite（WAL）
```

- **无 HTTP 服务、无端口**：主进程 `spawn` Python，子进程输出 `ready` 后由主进程通过 `python:call` 发起请求；响应按 id 匹配，后台任务通过通知消息回传。
- **渲染层隔离**：`contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`；渲染层只通过 `window.electronAPI` 与主进程通信。
- **IPC 契约**：[shared/ipc-contract.json](shared/ipc-contract.json) 是通道、Python 方法与渲染 API 的唯一清单。改通信先改契约，再同步主进程、preload、Python 后端和测试。
- **数据库访问**：`src/hooks/useElectronAPI.ts` 封装 `electronAPI.db`；页面通过 `src/hooks/useDB.ts` 或 `useDesktopData.ts` 获取数据，不直接写 SQL。

## 数据目录与配置

- 数据库：`<应用数据目录>/yuquant-data/yuquant.db`，按"便携模式"解析：
  - **开发模式**：`app.getPath('userData')/yuquant-data/yuquant.db`（macOS 为 `~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db`），避免污染 `node_modules/electron`。
  - **打包版**：数据目录放在**应用旁**（相对可执行文件），删除应用时数据一并可见可删。macOS 为 `.app` 同级目录（如 `/Applications/yuquant-data/`，跳到 bundle 外以免破坏代码签名）；Windows 为 exe 同级目录（如 `C:\Program Files\启行智研\yuquant-data\`）。
  - 便携目录不可写时自动回退 `app.getPath('userData')`；老库会自动迁移到便携目录。
- 新安装是空库，数据恢复页会引导导入随安装包提供的精简数据文件（近 2 年行情）；导出脚本 `scripts/export_initial_data.py`，导入走 `dataRecovery:importData`（SQLite backup API 覆盖）。
- `./run.sh migrate` 可把 `YuQuant` 的 MongoDB 数据导入该库（只读上游，需可用的 `pymongo` 环境）。
- 通达信服务器：列表保存在数据库 `tdx_servers` 表，在「设置 → 通达信服务」中维护；连接默认值见 [config/pytdx_servers.json](../config/pytdx_servers.json)。
- 运行日志、临时测试库与迁移临时文件放在 `tmp/`（已 `gitignore`）；不要把日志写到上游或系统临时目录。

## 测试

```bash
npm run typecheck
npm run lint
npm run check:mirror
./run.sh test
```

`./run.sh test` 会按顺序运行 IPC 契约、镜像校验、前端边界、后端集成、数据源/日历/Schema、各业务模块和渲染逻辑测试。ETF 因子与数据维护两个对拍测试需要本机可读的 `YuQuant/venv`，缺失时会提示并跳过；其余测试仍可运行。完整分层与用例说明见 [docs/testing.md](../docs/testing.md)。

GUI 冒烟测试需要在有图形界面的本机运行：

```bash
./run.sh gui-smoke
```

## 打包

```bash
./run.sh package
```

- 配置位于 [electron-builder.cjs](electron-builder.cjs)：`appId: com.yuquant.desktop`，`productName` / `copyright` 等品牌信息从 [shared/app-brand.json](shared/app-brand.json) 读取。
- 打包前请先确认 `npm run build` 与 `./run.sh test` 通过。
- `./run.sh package` 先用 `python/backend.spec` 以 PyInstaller **onedir** 方式构建 Python 后端（产物 `resources/python-dist/backend/backend(.exe)`，约 90MB），再由 electron-builder 经 `extraResources` 放到安装包的 `Resources/python-bin/`；开发模式使用 `resources/python/.venv/bin/python` 运行 `resources/python/backend.py`。
- 打包使用 `python/requirements.lock` 对应的环境（含 PyInstaller）；`resources/python` 的源码副本会排除 `.venv` / `__pycache__` / `*.pyc` 且不进 asar。
- `./run.sh package` 最后会调用 `scripts/export_initial_data.py` 从本机应用库导出精简初始数据文件（近 2 年行情，SQLite 裸文件）到 `dist-electron/yuquant-initial-data.db`，供新用户首次导入；本机无应用库时跳过该步。
- macOS 仅打 dmg（x64 + arm64），Windows 仅打 exe（nsis），不生成 zip / portable / Linux 包；压缩级别 `normal`（见 `electron-builder.cjs`）。
- 需先 `resources/python/.venv/bin/python -m pip install -r python/requirements.lock`；`electron-builder.cjs` 的 mac entitlements 与 nsis include 位于 `build/`。

## 目录结构

```text
yuquant-electron/
├── electron/
│   ├── main.ts              # 主进程、窗口、Python 子进程、IPC
│   └── preload.ts           # contextBridge 暴露 window.electronAPI
├── src/
│   ├── api/                 # 渲染层 API 封装
│   ├── components/          # 图表、行情、业务组件
│   ├── contexts/            # 任务中心等上下文
│   ├── hooks/               # useElectronAPI、useDB、useDesktopData 等
│   ├── pages/               # 数据恢复等页面
│   ├── utils/               # ETF 逻辑、截图等工具
│   ├── App.tsx              # 路由、导航与布局
│   └── main.tsx             # React 入口
├── python/                  # Python 业务引擎与 SQLite 访问
├── resources/python/        # 运行时 Python 副本 + .venv
├── resources/icon.*         # png / icns / ico 应用图标
├── public/icon.png          # 启动页与 favicon 使用的图标副本
├── design/icon-source.jpg   # 品牌图标源稿
├── shared/ipc-contract.json # IPC 契约
├── shared/app-brand.json    # 品牌唯一真源：应用名/简称/副标题/关于面板/版权
├── scripts/                 # 构建、边界检查、图标生成、数据导入
├── tests/                   # 自动化测试与对拍
├── run.sh                   # 一键开发/测试/打包脚本
├── electron-builder.cjs     # 打包配置（品牌信息读 shared/app-brand.json）
└── package.json
```

## 品牌与图标

- 应用显示名、"关于"面板信息（名称/副标题/版权）、顶栏与启动屏的品牌文字统一在 [shared/app-brand.json](shared/app-brand.json) 配置，改这一个文件即可；主进程菜单、打包配置、Vite 注入的开发/生产 HTML 都从这里读取。包名 `yuquant-electron`、`appId: com.yuquant.desktop` 与用户数据目录沿用原值，避免已有数据失效。
- 图标源稿为 `design/icon-source.jpg`（红底白色“研”）。脚本只做高质量重绘（圆角、渐变、柔和投影、透明安全边距），不改字形与品牌文字。
- 重新生成图标：`python3 scripts/generate-icon.py`（需要 Pillow、numpy 与 macOS `iconutil`）。
- 产物：`resources/icon.png`（1024）、`resources/icon.icns`、`resources/icon.ico`、`public/icon.png`，以及预览 `docs/assets/icon-preview.png`。

## 常见问题

**Electron 启动报 `SIGTRAP` 或无法运行**

首次下载的 `Electron.app` 可能未签名，可执行：

```bash
codesign --force --deep --sign - node_modules/electron/dist/Electron.app
```

**提示缺少 Python 环境或 `.venv` 不存在**

```bash
python3 -m venv resources/python/.venv
resources/python/.venv/bin/pip install -r python/requirements.lock   # 锁定的基线环境（含 PyInstaller）；requirements.txt 保留为直接依赖声明
./run.sh doctor
```

**修改 Python 后运行时报旧逻辑**

检查是否同步了镜像：

```bash
npm run check:mirror
# 或直接复制对应文件到 resources/python/ 后再运行测试
```

**首次启动页面提示数据缺失**

这是数据完整性保护行为。进入「数据恢复」页面查看缺失交易日，或先通过「设置」导入数据 / 使用 `./run.sh migrate` 导入历史数据。

## 许可证

MIT License
