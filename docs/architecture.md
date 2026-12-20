# 架构说明

## 总览

启行智研（工程名 YuQuant Desktop）由三个运行部分组成：

1. **Renderer**：React + TypeScript 渲染层，运行在 Electron 窗口内。
2. **Electron 主进程 / preload**：窗口与生命周期管理、路径解析、Python 子进程管理，以及渲染层到 Python 的 IPC 桥。
3. **Python 侧车（sidecar）**：业务服务、因子计算、数据源同步和 SQLite 存储。由主进程启动，通过 `stdin/stdout` 的逐行 JSON 通信。**没有 HTTP 服务，也不监听端口。**

```text
Renderer（src/）
    │ window.electronAPI（preload contextBridge）
    ▼
Electron 主进程（electron/main.ts）
    │ IPC invoke
    ▼
Python 侧车（python/backend.py）
    ▼
SQLite（用户数据目录/yuquant-data/yuquant.db）
```

## 进程模型

### Electron 主进程

入口：`yuquant-electron/electron/main.ts`。

- 创建主窗口，加载 Vite 开发服务器（开发模式）或 `dist/index.html`（构建后）。
- 解析应用路径：用户数据目录、数据库路径、开发/打包环境下的 Python 可执行文件路径。
- 启动并管理 Python 子进程；等待其发送 `ready` 信号后接受请求；启动与数据库初始化在窗口创建后并行预热（见下文「启动顺序」）。
- 维护请求 id 与 pending promise 的映射，把 Python 的 stdout 响应回传给渲染层；同时转发后台任务通知。
- 通过 `ipcHandle` 包装注册渲染层可调用的 IPC 通道（通道清单见 `shared/ipc-contract.json`），只接受来自主窗口主 frame 的调用。
- 不承载量化算法、业务查询或 SQL。

安全设置：`contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`。

IPC 默认拒绝策略（`electron/ipc-policy.ts`，纯函数可单测）：

- `python:call` 的 `method` 必须命中 `shared/ipc-contract.json` 的 `pythonMethods`；`internalPythonMethods`（如 `db:init`）只供主进程内部调用；
- 主进程 → 渲染层事件频道只允许 `eventChannels`（当前仅 `sync:progress`），preload 的 `on` / `once` 同样校验；
- 外链只允许 `https:`，经 `shell.openExternal` 交给系统浏览器；`will-navigate` 只允许停留在应用自身页面（dev: `http://localhost:5173/`，生产: `dist/index.html`）；
- `app:getPath` 仅接受 `home / appData / userData / documents / downloads / desktop / temp`；`app:getResourcePath` 解析后的路径必须落在资源根内（拒绝 `..`、绝对路径、NUL）；`dialog:saveFile` 只透传已知字段；
- 启动 JSON-RPC 写请求带 180s 超时并在结算时清理定时器；Python 子进程退出时拒绝全部在途请求；启动后 10s 内未收到 `ready` 会 `SIGKILL` 子进程；退出时先关 stdin 等其自行退出（2s 超时再强杀）。

### Preload

入口：`yuquant-electron/electron/preload.ts`。

通过 `contextBridge.exposeInMainWorld('electronAPI', ...)` 暴露受控 API；内部只使用 `ipcRenderer.invoke`，不向渲染层暴露 `ipcRenderer` 或 Node 能力。API 形状与 `shared/ipc-contract.json` 中的 `rendererApis` 保持一致。

### Python 侧车

入口：`yuquant-electron/python/backend.py`。

- 启动后向 stdout 输出 `ready` 消息。
- 从 stdin 逐行读取 JSON-RPC 请求，按方法名分发到对应服务/数据层，再把响应写到 stdout。
- stdout 只承载 JSON-RPC 协议帧：唯一出口是 `backend.py` 的 `_write_message()`（线程锁 + 整行写出 + flush）；以 `__main__` 运行时 `sys.stdout` 被重定向到 stderr，业务与第三方库的 `print()` 全部进入 stderr，不会污染协议流。
- 长耗时任务（如同步、因子重算、预警检查）通过任务状态接口与通知消息与渲染层交互。
- 开发模式运行 `resources/python/backend.py`；打包版运行 PyInstaller 构建的 Python 后端（配置见 `python/backend.spec` 与 `electron-builder.yml`）。

### 启动顺序

- `app.whenReady()` 先 `setupIpcHandlers()` + `createWindow()`，随后并行调用 `ensureBackendBooted()`（spawn Python → `db:init`）预热后端，不再阻塞首屏创建。
- `ensureBackendBooted()` 是单例 promise：首次 `callPython` 会等待它就绪；失败后会被清空，下次调用自动重试（自愈）。主进程内部调用 `sendPythonRequest()`（如 `db:init`）不经过渲染层方法白名单。
- 首屏由 `index.html` 内联的 `#boot-splash` 开屏动画覆盖：`src/main.tsx` 在 React 首次提交后的下一帧开始淡出，最短展示 600ms 后从 DOM 移除；`prefers-reduced-motion` 下不做位移动画。
- 关闭窗口：macOS 保持应用与 Python 子进程常驻（Dock 激活时重建窗口）；其他平台退出应用。`will-quit` 会优雅关闭 Python 子进程（关 stdin → 等待退出 → 超时 `SIGKILL`）。

### Renderer

- `src/main.tsx` 为 React 入口，`src/App.tsx` 负责路由和整体布局。
- 页面与组件位于 `src/`（如 `ETFPage.tsx`、`WatchlistPage.jsx`、`pages/DataRecoveryPage.jsx`）。
- `src/api/` 封装各类业务接口；`src/hooks/` 封装 Electron API、数据库访问、查询状态、任务和交易日常用逻辑。
- 仅通过 `window.electronAPI` 访问主进程；导出/截图等浏览器能力使用 DOM API。

## 通信契约

`yuquant-electron/shared/ipc-contract.json` 是 IPC 通道与 Python 方法的单一清单，主要包含：

- `ipcChannels`：渲染层可调用的 Electron IPC 通道；
- `pythonMethods`：主进程转发给 Python 后端的方法；
- `internalPythonMethods`：主进程内部生命周期调用的方法；
- `eventChannels`：主进程 → 渲染层事件频道白名单（当前仅 `sync:progress`）；
- `rendererApis`：preload 暴露的 API 结构（含 `electronAPI.db` 的底层封装）。

修改通信的推荐顺序：

1. 修改 `shared/ipc-contract.json`；
2. 更新 `electron/main.ts`（通道处理器、方法转发）；
3. 更新 `electron/preload.ts`（暴露 API）与 TypeScript 类型声明（如 `src/types` / 现有 `.d.ts`）；
4. 更新 `python/backend.py` 的分发与服务方法；
5. 运行 `python3 tests/test_ipc_contract.py` 与 `./run.sh test`。

契约测试检查 main / preload / backend / hook 声明四处是否一致，以及注册的 Python 方法是否有真实实现、后端是否残留“模拟成功”。

## 数据访问与边界

| 层 | 允许做什么 | 不允许做什么 |
|---|---|---|
| Renderer | 调 `window.electronAPI`；通过 hooks 读取数据 | 导入 `electron/`、`node:*`、`fs`、数据库驱动；直接 `ipcRenderer`；组件内直接 `electronAPI.db` |
| Preload | 用 `contextBridge` 暴露受控 API | 暴露 Node/Electron 原始能力 |
| Main | 窗口、路径、子进程、IPC 转发 | 业务算法、SQL、数据库连接 |
| Python | 业务服务、数据源、因子、SQLite 访问 | 启动 HTTP 服务；变更业务语义 |
| SQLite | 由 `python/db.py` 及相关仓储访问 | 被渲染层直接连接 |

- `electronAPI.db` 与 `useDB` 只允许出现在 `src/hooks/` 中；页面使用 `useDesktopData` 或其他业务 hooks。
- `npm run lint`（`scripts/check-frontend-boundaries.mjs`）会检查越层导入、`ipcRenderer`、`electronAPI.db`/`useDB` 使用位置以及 `@ts-ignore`、`eslint-disable` 等绕过指令。
- `python/` 是 Python 源码的唯一编辑位置；`resources/python/` 是运行时副本，必须与 `python/` 逐字节一致。`npm run check:mirror` 会阻止漏同步。

## 存储

- 数据库：SQLite（WAL 模式），默认位于 `app.getPath('userData')/yuquant-data/yuquant.db`。
- Schema 与初始化：`python/db.py`（`init_db`、索引创建等）；仓储与业务模块位于 `python/`。
- 数据表命名、字段语义与日期约定见 [database.md](database.md)。
- 数据库只由 Python 侧车访问；渲染层通过 IPC 查询与服务调用获取数据。

## 打包

- `./run.sh package` 分两步：先用 `python/backend.spec` 以 PyInstaller **onedir** 方式构建到 `resources/python-dist/backend/`，再运行 `npm run electron:build`。
- `electron-builder.yml` 通过 `extraResources` 把 `resources/python-dist/backend` 放到 `python-bin`；生产环境 `getPythonExePath()` 指向 `process.resourcesPath/python-bin/backend(.exe)`，`resources/python` 源码资源会过滤掉 `.venv`、`__pycache__`、`*.pyc` 且不进入 asar。
- `npm run build` 时由 `vite.config.ts` 的 `contentSecurityPolicy()`（仅 `apply: 'build'`）向 `dist/index.html` 注入 CSP；开发模式不注入以保留 Vite HMR。`index.html` 不引用任何外部字体/脚本。
- `python/requirements.lock` 是运行时 venv 的 `pip freeze` 全量锁定（含 PyInstaller，用 `requirements.lock` 复现环境）；`python/requirements.txt` 保留为人类可读的直接依赖声明。
- `build/entitlements.mac.plist`、`build/installer.nsh` 为 electron-builder 打包所需的最小配置。

## 源码布局

```text
yuquant-electron/
├── electron/
│   ├── main.ts          # 主进程、窗口、Python 子进程、IPC
│   ├── preload.ts       # contextBridge API
│   └── ipc-policy.ts    # IPC 白名单纯函数（方法/频道/外链/路径/对话框）
├── src/
│   ├── api/             # 业务 API 封装
│   ├── components/      # 图表、行情、业务组件
│   ├── contexts/        # 任务中心等共享上下文
│   ├── hooks/           # Electron/DB/查询/通用逻辑 hooks
│   ├── pages/           # 页面（部分页面仍在 src 根目录，与组件并列）
│   ├── utils/           # ETF 逻辑、截图等
│   ├── App.tsx          # 路由、导航和布局
│   └── main.tsx         # React 入口
├── python/              # 业务层、数据源、算法、SQLite 访问、backend.py、backend.spec、requirements.lock
├── resources/python/    # 运行时 Python 源码镜像与 .venv
├── build/               # entitlements.mac.plist / installer.nsh
├── shared/ipc-contract.json
├── scripts/             # 构建、边界检查、数据导入
├── tests/               # 契约、集成、业务与对拍测试
├── run.sh               # 一键脚本
├── electron-builder.yml # 打包配置
└── package.json
```

## 扩展指引

- **新增页面**：在 `src/` 下添加页面组件，并在 `src/App.tsx` 注册路由；数据请通过 `src/api/` 或 hooks 获取。
- **新增后端能力**：在 `python/` 中实现并注册到 `backend.py`，同步到 `resources/python/`；同时更新 IPC 契约与测试。
- **修改数据库结构**：更新 `python/db.py` 与 [database.md](database.md)，运行 `test_schema_fidelity.py`（以及完整 `./run.sh test`）。
- **修改样式或交互**：保持现有页面信息架构和中文文案约定；不要在渲染层直接访问文件系统或数据库。
- **构建与发布**：先运行 `npm run typecheck`、`npm run lint`、`npm run check:mirror` 与 `./run.sh test`，再执行 `./run.sh package`。

## 与上游的有意差异（经用户批准）

- 持仓页进入时不自动刷新（`yuquant-electron/src/PositionPage.jsx`）：上游在进入页面/切换账户时都会静默调用 `positionApi.refreshAll`；桌面端按用户要求改为**仅切换账户时**静默刷新一次，进入页面只展示已有快照；「刷新监控」按钮的手动刷新保持不变。
