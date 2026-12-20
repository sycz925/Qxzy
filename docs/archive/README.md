# 历史资料归档

`porting/` 保存 YuQuant → YuQuant Desktop 移植期间的文件，属于项目历史记录：

- `SOURCE_MAP.md`：移植期“上游文件 ↔ 桌面文件”映射与差异台账
- `electron-porting-contract.md`：移植期边界、取证与验收契约
- `parity/`：各模块对拍报告、上游版本台账与基线证据
- `plans/`：移植阶段的暂停检查点与数据分批导入计划
- `agents/`：移植期的 ProjectManagerAgent / ImplementationAgent / ParityAgent 角色配置
- `schema-mapping.md`：移植期 MongoDB → SQLite 字段映射与核对台账
- `upstream-version.json`：移植期使用的上游 tag 配置（已不再作为当前配置）

这些文件已归档，**不是当前开发规范，也不再更新**。当前开发请看：

- [项目 README](../../README.md)
- [AGENTS.md](../../AGENTS.md)
- [文档索引](../README.md)
- [架构说明](../architecture.md)
- [数据库说明](../database.md)
- [测试说明](../testing.md)

> 说明：部分源码注释仍可能写着 `SOURCE_MAP.md`、`docs/parity/...` 或 `docs/architecture/electron-porting-contract.md`，它们指向的是上述移植期历史记录或当时的文档布局，不影响当前运行与测试。
