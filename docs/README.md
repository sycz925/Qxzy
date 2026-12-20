# 启行智研 文档索引

本目录只保留当前有效的工程文档。移植期的契约、对拍台账和计划已归档到 [docs/archive/porting/](archive/porting/)，仅作历史溯源，不再作为开发规范。

## 当前文档

| 文档 | 内容 |
|---|---|
| [项目 README](../README.md) | 功能、技术栈、快速开始、项目结构 |
| [开发约定（AGENTS.md）](../AGENTS.md) | AI 与贡献者的开发规则、代码边界、验收命令 |
| [应用开发手册](../yuquant-electron/README.md) | 环境安装、开发/构建/打包命令、数据目录、排障 |
| [架构说明](architecture.md) | 进程模型、IPC、Python 侧车、SQLite 与源码边界 |
| [数据库说明](database.md) | SQLite 位置、表结构约定、日期/空值规则与校验 |
| [测试说明](testing.md) | 测试分层、质量卡口与运行方式 |
| [配置说明](../config/README.md) | `config/` 目录下的连接默认参数与数据库配置 |
| [历史资料归档](archive/README.md) | 已完成的移植期资料说明 |

品牌资产见 [图标预览](assets/icon-preview.png)；图标生成脚本位于 [yuquant-electron/scripts/generate-icon.py](../yuquant-electron/scripts/generate-icon.py)。

## 文档约定

- 当前代码、`shared/ipc-contract.json` 与测试是行为的事实依据；文档描述应随代码同步更新。
- 新增功能或调整接口时，优先更新本目录对应文档和 [AGENTS.md](../AGENTS.md)，再检查示例命令是否仍可运行。
- 历史移植资料中的旧路径（例如 `SOURCE_MAP.md`、`docs/parity/...`）仅对应归档内容，不代表当前目录结构。
