# 启行智研

A股量化研究与复盘桌面应用。基于 Electron、React 和 TypeScript，量化计算与数据访问由随应用运行的 Python 引擎完成，数据保存在本地 SQLite，无需部署服务器或浏览器访问。

> 应用显示名为“启行智研”；源码目录 `yuquant-electron/`、包名 `yuquant-electron`、`appId: com.yuquant.desktop` 与用户数据目录沿用原值，以兼容已有数据和构建配置。

## 功能

- **复盘日历**：交易日历、复盘详情、周/月总结、AI 分析与截图。
- **ETF 分析**：列表筛选与排序、CSV 导出、日线同步、因子计算、宽基监控、预警记录。
- **股票与板块**：股票列表、强势股、板块列表、强势板块、板块详情。
- **自选股**：关注列表、标记、批量操作与自选股预警。
- **预警中心**：ETF 预警、股票预警记录、任务中心与后台同步进度。
- **持仓与策略**：持仓管理、仓位风控、周交易总结、策略回测、产业地图。
- **市场研判**：市场监控、市场分析、指数/板块/个股行情与图表。
- **数据与设置**：一键更新、数据恢复、限售股解禁、数据维护、通达信服务和系统配置。
- **本地优先**：无 HTTP 服务、无端口占用；SQLite 数据库位于用户数据目录。

## 技术栈

- **桌面壳**：Electron 28
- **渲染层**：React 18、TypeScript 5、Vite 5、Ant Design 5、ECharts、Lightweight Charts
- **业务层**：Python 3 子进程（`stdin/stdout` JSON-RPC）
- **存储**：SQLite（WAL），由 Python 内置 `sqlite3` 访问

## 架构

```text
Renderer (React + TypeScript)
        │  window.electronAPI
        ▼
Electron preload (contextBridge)
        │  IPC invoke
        ▼
Electron main (窗口 / 生命周期 / 路径 / 子进程)
        │  stdin/stdout，逐行 JSON-RPC
        ▼
Python backend.py (服务 / 仓储 / 算法 / 数据源)
        ▼
SQLite（本地用户数据目录）
```

- Electron 主进程只负责窗口、生命周期和桥接，不承载业务逻辑。
- Python 进程启动后向主进程发送 `ready`；主进程对请求按 id 匹配响应，并接收后台任务通知。
- 渲染层不直接访问 SQLite、文件系统或 Electron 模块，只使用 preload 暴露的 `window.electronAPI`。
- IPC 契约唯一清单在 [shared/ipc-contract.json](yuquant-electron/shared/ipc-contract.json)。

更详细的模块边界、进程模型与目录说明见 [docs/architecture.md](docs/architecture.md)。

## 快速开始

环境要求：Node.js 18+、npm、Python 3.10+。

```bash
cd yuquant-electron

# 1. 安装依赖
npm install
python3 -m venv resources/python/.venv
resources/python/.venv/bin/pip install -r python/requirements.txt

# 2. 启动开发模式（Vite + Electron）
./run.sh dev
```

也可以先构建再运行：

```bash
cd yuquant-electron
npm run build
./run.sh run
```

打包安装包：

```bash
cd yuquant-electron
./run.sh package   # 输出到 dist-electron/
```

本机环境自检：`./run.sh doctor`。

> `npm run dev` 只启动 Vite 开发服务器；启动完整桌面应用请使用 `./run.sh dev`。

## 数据与配置

- SQLite 数据库位于 Electron `app.getPath('userData')` 下的 `yuquant-data/yuquant.db`。macOS 开发模式通常为 `~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db`；打包版通常为 `~/Library/Application Support/YuQuant/yuquant-data/yuquant.db`（显示名已改为“启行智研”，数据目录沿用旧名）。以应用实际解析的路径为准。
- 首次启动若提示数据缺失，可在「数据恢复」页面查看状态，或通过设置页/ETF 页面导入与同步数据。
- 通达信服务器列表存储在 SQLite 的 `tdx_servers` 表，可在「设置 → 通达信服务」中维护；默认连接参数见 [config/pytdx_servers.json](config/pytdx_servers.json)，说明见 [config/README.md](config/README.md)。
- 历史 MongoDB 数据可用 `./run.sh migrate` 导入，需要本机可访问 `YuQuant` 的 MongoDB（只读）。
- 数据表、日期与空值约定见 [docs/database.md](docs/database.md)。

## 开发与测试

以下命令均在 `yuquant-electron/` 目录执行：

| 命令 | 说明 |
|---|---|
| `npm run typecheck` | TypeScript 严格检查（`tsc --noEmit`） |
| `npm run lint` | 前端导入边界与类型/Eslint 绕过指令检查 |
| `npm run check:mirror` | 校验 `python/` 与 `resources/python/` 逐字节一致 |
| `npm run build` | 类型检查 + Vite 渲染层构建 + Electron 主进程编译 |
| `./run.sh dev` | 开发模式（Vite + Electron） |
| `./run.sh test` | 全量自动化测试（详见 [docs/testing.md](docs/testing.md)） |
| `./run.sh gui-smoke` | GUI 冒烟测试（需要图形界面，建议本机运行） |
| `./run.sh clean` | 清理 `dist/`、`dist-electron/` 与 Python 构建产物 |

更多开发命令、打包与排障说明见 [yuquant-electron/README.md](yuquant-electron/README.md)。

## 项目结构

```text
YuQuant-Desktop/
├── AGENTS.md                  # AI / 贡献者开发约定
├── README.md                  # 项目说明（本文件）
├── config/                    # 连接默认参数
├── docs/
│   ├── README.md              # 文档索引
│   ├── architecture.md        # 架构与进程/IPC 边界
│   ├── database.md            # SQLite 结构约定
│   ├── testing.md             # 测试分层与运行方式
│   └── archive/porting/       # 移植期历史记录（只读归档）
└── yuquant-electron/          # Electron 应用源码
    ├── electron/              # 主进程、preload、IPC
    ├── src/                   # React 页面、组件、Hooks、API
    ├── python/                # Python 业务引擎与 SQLite 存储
    ├── resources/python/      # 运行时 Python 副本（镜像 python/）
    ├── resources/icon.*       # png / icns / ico 应用图标
    ├── public/icon.png        # 启动页与 favicon 使用
    ├── design/icon-source.jpg # 品牌图标源稿
    ├── shared/ipc-contract.json
    ├── scripts/               # 构建、边界检查、图标生成与导入脚本
    ├── tests/                 # 自动化测试
    ├── run.sh                 # 一键开发/测试/打包脚本
    └── package.json
```

## 文档

- [文档索引](docs/README.md)
- [架构说明](docs/architecture.md)
- [数据库说明](docs/database.md)
- [测试与质量卡口](docs/testing.md)
- [开发约定（AGENTS.md）](AGENTS.md)
- [历史移植资料归档](docs/archive/README.md)

## 许可证

MIT License
