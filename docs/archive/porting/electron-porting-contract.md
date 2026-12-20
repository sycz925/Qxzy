# Electron 移植强制契约（Upstream Parity Contract）

> 适用：`/Users/yubo/Desktop/work/study/YuQuant-Desktop`
> 上游基准（只读）：`/Users/yubo/Desktop/work/study/YuQuant`
> 本文件与根 `AGENTS.md` 同等强制；如冲突，以根 `AGENTS.md` 和当前用户指令为准。

## 1. 目标与权威顺序

桌面端的目标是 **把上游 YuQuant 原样装进 Electron**：Electron 壳 + 复用上游 Python 业务层 + 本地 SQLite。
数据库结构、业务逻辑、指标口径、API 契约、页面行为都是**移植基准**，不是重新设计的对象。

权威顺序（越靠前越优先）：

1. 当前用户指令
2. 上游**实际代码**、**实际数据库**（集合/字段/索引/样本）、**实际运行行为**
3. 根 `AGENTS.md` 与本契约
4. `SOURCE_MAP.md`、`docs/database/schema-mapping.md`（台账，是证据摘要，不是新真相源）
5. 上游 `docs/`、本仓库 `docs/`、`README.md`（仅作背景；本仓库历史文档与旧计划已清理）
6. 历史计划与旧设计（仅作背景，不具备约束力）

> 上游与仓库里的说明文档**可能过期或写错**。禁止仅凭文档臆造字段名、接口、算法或行为；文档与实际代码/实际库冲突时，以实际为准，并立即修正台账。
>
> 每次移植的代码基准是 `config/upstream-version.json` 中当前/计划 tag 指向的上游提交；按 §12 使用 tag，不得以工作区 dirty 内容作为基线；没有校验版本不得开始实现。

## 2. 允许的改动 vs 禁止的改动

### 允许（仅 Electron 适配面）
- Electron 壳：主进程、preload、IPC、单实例、窗口生命周期、Python 侧车进程（sidecar）启停与健康检查
- 本地服务桥：FastAPI 回环 HTTP、端口与令牌、CORS/静态资源加载、启动就绪探测
- 存储适配：MongoDB 语义 → SQLite 实现（Repository/存储适配层落库、查询翻译、迁移导入）
- 路径与配置：用户数据目录、应用数据目录、日志目录、打包资源路径
- 打包与构建：PyInstaller/electron-builder、安装包、启动脚本
- 前端加载适配：`apiBase`、路由、Electron 桥接；**不改变页面行为**

### 禁止
- 用 Node/TS 重写量化算法或业务逻辑；“简化计算”“换库重写”“顺手优化”
- 改变公式、周期、窗口、阈值、排序、舍入、默认值、空值语义、错误语义、枚举值
- 重命名集合/表、字段/列、API 路径、参数名、响应字段
- 新造上游不存在的业务字段/表/接口/算法/状态机
- 删除、静默跳过或 mock 上游已有功能；未迁移功能必须明确提示“暂不可用”
- 修改 `/Users/yubo/Desktop/work/study/YuQuant` 或向其数据库写入（包括创建索引、缓存、日志、构建产物）
- 为“能跑起来”而未经用户批准改变上游默认行为（如启动时自动任务、缓存初始化、默认参数）

## 3. 开工前的上游取证（强制）

任何实现前，先完成并记录：

1. **记录/核对上游 Tag 版本（只读、强制）**：读取 `config/upstream-version.json`，校验 `current_development_tag` 与 `planned_development_tag` 并记录到 `docs/parity/upstream-version.md`；两者不同时先比较 `<current>..<planned>` 差异。版本未记录不得进入实现。
2. **定位上游实现**：给出实际文件 `path:line`（函数/类/常量/查询），确认是否还有调用方、配置开关、后台任务或测试。
3. **核对实际数据库（只读）**：对涉及的集合检查
   - 集合是否存在、实际集合名（`list_collection_names()`）
   - 实际字段全集、类型、缺失/null 比例（**字段全集必须用全量扫描/聚合**，如 `$objectToArray`；只抽样会漏掉 `stage2_detail`、`derived_skipped`、`main_force` 等少数文档字段；全程不修改任何数据）
   - 索引与唯一约束（`list_indexes()`）
   - 少量样本文档（**脱敏**后记录，不把凭据/个人数据写进文档）
   - 与上游代码写入路径交叉验证；**不能只信 `docs/database`**
4. **上游文档仅作参考**：如与代码/实际库不一致，记录冲突并以实际为准，更新台账。
5. 结论写入 `SOURCE_MAP.md` 与 `schema-mapping.md` 后再改代码。

> 上游库不可访问时：明确标注“实际库未核验”，不得编造字段/索引，不得宣称完成；向 PM/用户上报。

## 4. 数据库结构一致性

### 4.1 命名与形态
- **集合名 = 表名；字段名 = 列名**，不做任何重命名（禁止 `stock_code→code`、`chg_pct→change_pct`、`ma10→ma_10`）。
- 上游返回的嵌套结构/数组/对象，在桌面端读写后**对外返回结构必须一致**。
- 文档字段全集必须以“实际库 + 实际代码写入路径”并集核对；缺字段保持 `null`，不得用默认值填补。
- 布尔（Python bool）在 SQLite 以 0/1 存，读写语义仍为 bool；RPS 数据不足保持 `-1` 语义。
- 日期/时间：`trade_date` 等为定宽 8 位零填充字符串 `YYYYMMDD`（TEXT）；禁止混入 `YYYY-MM-DD`/`YYYY/MM/DD`。
  - 定宽零填充字符串的字典序 = 日期序，MongoDB `$gte/$lte/$lt/$gt` 与 SQLite `>=/<=/</>` 等价安全。
  - 禁止用 `datetime()/strftime()/julianday()` 等改写比较/排序语义；保持 `build_date_range_query()` 的规范化行为。
- 主键/唯一约束/更新语义：需要幂等的 upsert 必须对齐上游唯一键；唯一索引应与上游索引语义一致（登记无法等价之处）。

### 4.2 结构适配与规范化
- 允许的物理规范化：把嵌套数组/对象拆成子表（例如 `{year, dates:['MM-DD']}` → `holidays(year, month_day)`），但必须：
  1. 读写映射保持对外结构与语义一致；
  2. 在 `schema-mapping.md` 登记上游路径、子表结构、组装/拆解规则与对拍结果；
  3. 提供 round-trip 对拍（上游文档 → 桌面读写 → 等价上游结构）。
- Electron 独有基础设施表/配置必须以 `desktop_` 前缀，登记在 `schema-mapping.md`，不得改变业务字段/业务默认值。
- 项目若需要 `app_meta`/迁移版本表，同样按 `desktop_` 前缀登记。

### 4.3 索引/查询
- 上游按日期、代码、唯一键查询的路径在 SQLite 必须有等价索引支撑。
- SQL 查询结果集合、排序、空值处理必须与上游查询等价；不能仅“结果差不多”。
- 禁止在 API/Service/算法层直连 SQLite/Mongo；业务 SQL 只能出现在 Repository/存储适配层。

### 4.4 核对与验收
- 用“上游实际库 ↔ 桌面实际 SQLite 库”核对表名、列名、类型、唯一约束、索引与样本数据。
- 每个集合/表在 `schema-mapping.md` 必须有：上游集合、桌面表、状态、字段映射、约束/索引、核对结果、对拍报告链接。
- 未迁移/未核对：状态必须标“未迁移/待核对”，不得标完成。

## 5. 业务逻辑与接口一致性

- **算法**（因子/指标/RPS/信号/排序）：公式、输入输出、窗口、阈值、舍入、NaN/None 处理完全一致；仅允许存储访问与运行环境适配。
- **数据源同步**（akshare/东财/腾讯等）：数据源选择、参数、字段映射、更新频率、增量/全量语义、失败处理一致；上游无网/无源场景保持同一失败语义，禁止用假数据兜底。
- **API**：路径、方法、参数名、必填/默认值、响应结构/字段名、状态码、错误信息语义一致；不得新增或删除业务字段。
- **前端**：页面、组件、路由、交互、文案、状态提示与上游一致；只允许替换 `apiBase`/静态资源加载方式。
- **后台任务/启动行为**：调度、触发条件、并发与时间点一致；Electron 生命周期只做“启动/等待/退出”适配，不改变任务本身。
- **配置/默认值**：默认值、环境变量、缓存 TTL/键语义一致；路径可改但必须登记。

发现上游疑似 bug 或行为不明确：**停止并上报**，不得擅自“修复”；用户批准后作为“已批准差异”登记。

## 6. Electron 适配面的边界

| 位置 | 允许 | 禁止 |
| :--- | :--- | :--- |
| Electron main / preload | 窗口、单实例、进程启停与健康检查、端口/令牌、IPC、打包路径 | 业务逻辑、算法、数据库落库、缓存业务结果 |
| 本地服务桥 | 回环 HTTP、就绪探测、异常退出处理 | 改变 API 路由/返回结构、绕过 Repository |
| 存储适配层 | SQLite 连接、SQL、迁移导入、Repository 实现 | 改变方法签名/返回语义、在别处写 SQL |
| Renderer | 复用上游页面、加载适配 | 直连 SQLite/文件系统；改变交互与文案 |
| 打包/分发 | PyInstaller、electron-builder、启动脚本 | 改变业务默认行为、修改上游目录 |

Electron 外壳中的启动逻辑要避免“双重启动上游任务”或“绕过上游初始化直接读库”，必须与上游启动路径保持一致。

## 7. 强制流程（每个任务）

1. **记录/核对上游 Tag 版本**：按 §12 读取 `config/upstream-version.json`，校验当前/计划 tag 并写入 `docs/parity/upstream-version.md`；planned 与 current 不同时先列出增量文件。
2. **分类**：业务逻辑 / 数据库 / API / 前端 / Electron 壳 / 打包。
3. **跨层判断**：涉及 Schema、API 契约或多个模块 → 先报 `ProjectManagerAgent` 输出影响仪表盘，等待用户确认。
4. **上游取证**：实际代码 `file:line` + 实际库核对 + 现有测试；记录到台账。
5. **实现**：仅做允许的适配；每处改动映射到 `SOURCE_MAP.md`。
6. **对拍**：
   - 固定输入（样例/日期区间/参数），对比上游 vs 桌面输出；保存原始输出与差异摘要到 `docs/parity/`。
   - 数据库：结构核对 + 样本数据核对。
   - 前端/API：接口响应对比与关键交互回归（可自动化 + 截图/记录）。
7. **验收**：测试/构建通过；台账更新；未完成不宣称完成。

## 8. 对拍（Parity）要求

- 对拍必须使用**同一份固定数据/输入**，记录输入、期望输出、实际输出、差异与结论。
- 覆盖：正常值、边界（空集/单条/最大日期）、缺失字段、异常错误、分页/排序、时区/日期规范化。
- 算法类必须包含数值容差说明（若无容差则要求完全一致）。
- 对拍脚本放在桌面项目内（`yuquant-electron/scripts/` 或项目根 `tmp/`，按用途），报告在 `docs/parity/`；禁止写入上游。
- 上游无法运行时的替代：使用上游现有单测或已保存的真实输出（需标注来源与日期），不得用“目测差不多”替代。

## 9. 台账与文档更新（DoD）

- `SOURCE_MAP.md`：每个桌面文件对应上游文件/行、状态、差异理由；新增文件必须标记“新增”并说明为何不属于业务重写。
- `docs/database/schema-mapping.md`：每个集合/表的结构映射、约束/索引、核对与对拍结果。
- `docs/parity/`：对拍用例与报告。
- `docs/parity/upstream-version.md`：记录本任务开始/结束的上游 tag → commit 解析结果与增量核对结论。
- 已删除的旧历史文档不再作为实现依据；剩余历史文档仅作背景，示例字段名不得照抄。
- 项目说明（`README.md`、`docs/README.md`、`.mimocode/command/*.md`）必须与当前 Electron 模式和本契约一致。
- 机器卡口必须通过：`npm run typecheck`、`npm run lint`（导入边界与绕过标记）、`npm run check:mirror`（`python/*.py` 与 `resources/python/*.py` 逐字节镜像）、`./run.sh test`。

## 10. 停止条件（出现即停止并上报）

- 上游代码与文档冲突且无法用实际库/测试判定
- 上游行为不明确，存在多种等价或不等价实现
- 需要改 Schema/API 契约/跨层接口
- 需要新增上游没有的业务字段/表/接口/算法
- 实际库不可访问，无法核对结构
- 对拍失败或结果不一致
- 需要修改上游项目或上传游数据
- 无法读取/校验上游 tag（配置缺失、tag 不存在或无法解析为提交），或 planned 与 current 的差异未核对

## 11. 历史文档与已删除文档

已按用户批准删除旧 Electron 可行性分析、独立新项目方案、旧 Schema 说明、上游历史计划/功能/API/架构参考文档等，不再作为实现依据。需要背景或取证时，直接只读查看上游 `YuQuant` 的实际代码、实际数据库与 `YuQuant/docs/`；与契约或上游实际代码/实际库冲突时，以后者为准。

## 12. 上游 Tag 开发版本与增量移植（强制）

### 12.1 唯一配置入口

`config/upstream-version.json` 是唯一可编辑入口：

```json
{
  "upstream_repo": "/Users/yubo/Desktop/work/study/YuQuant",
  "current_development_tag": "1.0.0",
  "planned_development_tag": "1.0.0"
}
```

- `current_development_tag`：已完成移植的上游 tag。
- `planned_development_tag`：下一步要开发的上游 tag。
- 用户只需修改计划 tag；无新版本时两者保持相同。
- AI 不得擅自把 tag 改成不存在或未经用户指定的版本。

### 12.2 使用规则

1. 每个移植任务/里程碑开始前读取配置，并用只读命令校验两个 tag 均存在且可解析为提交。
2. `current_development_tag == planned_development_tag`：以该 tag 指向的提交为唯一代码基准，按它开发与验收。
3. `current_development_tag != planned_development_tag`：目标版本 = `planned_development_tag`；比较 `<current>..<planned>` 的增量，逐文件读取目标 tag 的实际代码与相关实际库，在 `SOURCE_MAP.md` 登记并补齐移植。
4. 按计划 tag 完成移植后，将 `config/upstream-version.json` 的 `current_development_tag` 更新为 `planned_development_tag`，并把 tag → commit、差异核对结论与台账更新记录到 `docs/parity/upstream-version.md`。
5. 每次任务开始/结束都记录 tag 解析结果与差异核对状态。
6. 上游工作区 dirty/untracked 文件不属于 tag；读取指定 tag 内容用 `git show <tag>:<path>` 或 `git ls-tree`，不得把未提交/未跟踪文件当作版本基线。
7. tag 不存在/无法解析/不是 tag 时停止并上报。

### 12.3 只读命令

```bash
U=/Users/yubo/Desktop/work/study/YuQuant
cat config/upstream-version.json

# 校验 tag 并解析到提交
git -C "$U" rev-parse "1.0.0^{commit}"
git -C "$U" log -1 --format='%H%n%ci%n%s' 1.0.0

# current 与 planned 不同时，比较增量（示例：1.0.0 -> 1.0.1）
git -C "$U" log --oneline 1.0.0..1.0.1
git -C "$U" diff --name-status 1.0.0..1.0.1

# 读取指定 tag 的代码（不依赖工作区 dirty 状态）
git -C "$U" show 1.0.1:app/server/main.py
```

### 12.4 与计划版本比较并补齐

1. 读取 `config/upstream-version.json`，校验 current/planned 两个 tag；当前与计划相同时直接按当前 tag 开发。
2. current != planned 时，比较增量：
   ```bash
   git -C "$U" log --oneline <current_tag>..<planned_tag>
   git -C "$U" diff --name-status <current_tag>..<planned_tag>
   ```
3. 对每个上游新增/修改文件：读取 planned tag 的实际代码与相关实际库，在 `SOURCE_MAP.md` 登记；未移植的标 `⏸ 待同步`，明确提示“暂不可用”，不得忽略或跳过。
4. 补齐移植后按 §8 重新对拍，把 tag 解析与增量结论记录到 `docs/parity/upstream-version.md`，并将 `current_development_tag` 更新为 `planned_development_tag`。
5. 上游在任务期间出现新 tag 时，必须重新核对受影响项，不得在未确认 planned 的情况下继续。

### 12.5 禁止

- 禁止在 `YuQuant` 执行 `git add/commit/checkout/stash/reset` 等写操作，或修改上游任何文件。
- 禁止移动、新建或删除上游 tag。
- 禁止把上游工作区的未提交/未跟踪文件当作 tag 基线。
- 禁止在 current != planned 时只核对 current 而跳过 planned 增量。
- 禁止把上游新增文件/字段/接口直接标为已移植而不读取实际代码、实际库并核对版本差异。
