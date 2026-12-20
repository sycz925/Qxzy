# AGENTS.md — 启行智研开发约定

本文件面向 AI 编程助手与贡献者。项目介绍、功能与快速开始见 [README.md](README.md)，架构细节见 [docs/architecture.md](docs/architecture.md)。

## 协作约定

- 回复开头先称呼「主人」。
- 默认使用中文；先读相关代码和文档再改，不凭猜测补字段、接口或算法。
- 保留已有业务语义；发现疑似 bug 或需求不明确时先说明，再动手修改。

## 项目速览

- **形态**：Electron + React 18 + TypeScript + Vite + Ant Design 桌面应用。
- **计算层**：Python 业务引擎作为 Electron 子进程运行，通过 `stdin/stdout` 的逐行 JSON-RPC 通信，**不启动 HTTP 服务、不占用端口**。
- **存储**：本地 SQLite（WAL），数据库文件位于 `app.getPath('userData')/yuquant-data/yuquant.db`。
- **应用源码根**：`yuquant-electron/`。
- **历史资料**：`docs/archive/porting/` 仅保存已完成的移植期记录，**不是当前规范，不再更新**。

## 关键入口

| 位置 | 作用 |
|---|---|
| `yuquant-electron/electron/main.ts` | 窗口、应用生命周期、Python 子进程、IPC 处理、路径解析 |
| `yuquant-electron/electron/preload.ts` | 通过 `contextBridge` 暴露 `window.electronAPI` |
| `yuquant-electron/shared/ipc-contract.json` | IPC 通道、Python 方法与渲染 API 的契约清单 |
| `yuquant-electron/src/` | React 渲染层：页面、组件、Hooks、API 封装 |
| `yuquant-electron/python/backend.py` | Python JSON-RPC 入口，负责方法分发与长任务通知 |
| `yuquant-electron/python/db.py` | SQLite 初始化与表结构 |
| `yuquant-electron/resources/python/` | 随应用运行的 Python 运行时副本（与 `python/` 逐字节一致） |
| `yuquant-electron/run.sh` | 开发、构建、测试、打包、迁移的一键脚本 |

## 开发命令

在 `yuquant-electron/` 目录执行：

| 目的 | 命令 |
|---|---|
| 安装 Node 依赖 | `npm install` |
| 开发模式（Vite + Electron） | `./run.sh dev` |
| 类型检查 | `npm run typecheck` |
| 前端边界检查 | `npm run lint` |
| Python 镜像校验 | `npm run check:mirror` |
| 完整测试 | `./run.sh test` |
| 完整构建 | `npm run build` |
| 启动已构建应用 | `./run.sh run` |
| 打包安装包 | `./run.sh package` |
| 环境自检 | `./run.sh doctor` |
| 清理构建产物 | `./run.sh clean` |

> `npm run dev` 只启动 Vite；完整开发模式请用 `./run.sh dev`。

## 架构边界（必须保持）

1. **Renderer 不越层**：`src/` 只能通过 `window.electronAPI` 经 preload/IPC 访问主进程；禁止导入 `electron/`、`node:*`、`fs`、`path`、`child_process` 或任何数据库驱动。`ipcRenderer` 不得出现在 `src/`。
2. **数据库只经封装的 Hook**：`electronAPI.db` 和 `useDB` 只允许出现在 `src/hooks/` 内（目前只在 `useElectronAPI.ts` 中暴露）；页面与业务组件不得直接执行 SQL。
3. **主进程只做壳与桥接**：不放量化算法、业务规则或 SQL；负责窗口生命周期、路径、Python 子进程与 IPC 转发。
4. **IPC 先改契约**：修改任何通信通道或 Python 方法前，先更新 `shared/ipc-contract.json`，再同步 `electron/main.ts`、`electron/preload.ts`、`python/backend.py` 与 `tests/test_ipc_contract.py`。
5. **Python 双份源码**：只改 `python/`，随后逐字节同步到 `resources/python/`；`npm run check:mirror`（含在 `./run.sh test`）会失败于任何缺失、孤儿或不一致文件。
6. **类型与检查不绕过**：禁止 `@ts-ignore`、`@ts-expect-error`、`@ts-nocheck`、`eslint-disable`。未迁移为 TypeScript 的 JSX/JS 模块用相邻 `.d.ts` 声明边界。
7. **安全设置**：`contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`；不要为图方便关闭。
8. **未实现能力显式不可用**：没有真实实现的接口返回 `status: unavailable` 或明确错误，不 mock 成功；仍然注册的兼容方法也不要静默返回假数据。

## 数据库约定

- 表名、列名与业务字段语义保持现有定义，不做批量重命名；结构以 `python/db.py` 为准，说明见 [docs/database.md](docs/database.md)。
- 日期字段（如 `trade_date`）使用定宽 `YYYYMMDD` 文本，写入前统一补零；范围比较可直接用 `>=`/`<=`/`BETWEEN`，不要用 `datetime()`/`strftime()` 改变比较语义。
- 缺失值保持 `null`；布尔值存 0/1；RPS 数据不足仍为 `-1`。
- 表结构、索引调整属于跨前后端的变更：同步更新 `python/db.py`、`docs/database.md` 并运行 `./run.sh test`（含 `test_schema_fidelity.py`）。
- 一次性数据脚本放 `yuquant-electron/scripts/` 或 `tmp/`；`tmp/`、`logs/` 不提交。

## 前端约定

- 页面、弹窗与共享组件放 `src/` 下对应位置；API 封装放 `src/api/`，通用数据逻辑放 `src/hooks/`。
- 派生状态优先用 `useMemo`，不要在 `useEffect` 里 `setState` 复制 props/state。
- 订阅、定时器、事件监听和异步轮询必须在 cleanup 中释放；页面卸载后不要再更新状态。
- 中文界面保持一致；业务不变量、安全边界和必要的兼容说明用简洁注释，避免逐行复述代码。

## 测试与验收

```bash
cd yuquant-electron
npm run typecheck
npm run lint
npm run check:mirror
./run.sh test
```

- `./run.sh test` 覆盖 IPC 契约、Python 镜像、前端边界、后端集成、业务模块回归、对拍和渲染纯逻辑。
- 两个对拍测试（ETF 因子、数据维护）需要只读访问同级 `YuQuant` 上游环境；上游 venv 不存在时脚本会提示并跳过，其余测试仍可运行。
- GUI 冒烟测试需在有图形界面的本机执行：`./run.sh gui-smoke`。
- 测试细节与分层见 [docs/testing.md](docs/testing.md)。改动完成前至少运行受影响的测试；涉及共享契约或存储时运行完整 `./run.sh test`。
