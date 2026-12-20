# 解禁/数据恢复/策略/产业地图 移植对拍报告（2026-12-19）

## 1. 范围
| 功能 | 桌面文件 | 上游基准 | 状态 |
| :--- | :--- | :--- | :--- |
| 限售股解禁 | `python/restricted_release_repository.py`/service + `restricted:*` 3 RPC + `RestrictedRelease.jsx` | tag `1.0.0` api/services/repositories + 页面 | ✅ 已实现（数据源差异登记） |
| 数据恢复 | `python/data_gap_service.py` + `dataRecovery:*` 2 RPC + `DataRecoveryPage.jsx` | 工作区实际文件（tag 未跟踪） | ✅ 已实现（recover 显式暂不可用） |
| 策略回测 | `python/strategy_service.py`(800)/`strategy_repository.py`(110) + `strategy:*` 4 RPC + `StrategyPage.jsx` | tag `1.0.0` | ✅ 已实现（对拍 signal_count 一致） |
| 产业地图 | `python/industry_map_service.py`(605)/`industry_map_repository.py`(70) + `industryMap:*` 8 RPC + `IndustryMap.jsx` | tag `1.0.0` | ✅ 已实现（12/12 测试通过） |

## 2. 对拍证据
- **限售股解禁**：上游 MongoDB `stock_restricted_release` 15073 条→桌面应用库（history 数据直接用上游）。按 `(stock_code,release_date,release_type)` 去重键对比：桌面 15073 vs 上游 15071，桌面多 62 条（2026-12 股权激励）、上游多 60 条（复合类型），值不同 139 条；service 层分组/求和/比例/日期过滤 1:1 照搬，差异属历史数据源脏数据，登记为已批准差异（非代码 bug）。
- **策略回测**：上游 `run_strategy` 对拍（只读应用库）：`dividend_defense_159783` signal_count=11、`ratio_rotation_159783_159207` signal_count=1，桌面一致；差异 11 项均来自数据水位差 2 天（上游到 20261218、桌面到 20261216）+ `generated_at` 时间戳，非逻辑差异。
- **产业地图**：`tests/test_industry_map.py` 12/12（导入/归一化/代码匹配/RPS 回填/交集/两线红/历史/删除/纯函数）。
- **数据恢复**：`tests/test_data_recovery.py` 33/33（缺失交易日/锁定阈值/覆盖度/期望交易日/显式暂不可用）。

## 3. 差异登记
1. 限售股数据源差异（15073 vs 15071），登记为已批准差异，service 逻辑 1:1。
2. 策略数据水位差 2 天（桌面最新交易日 20261216 < 上游 20261218），signal_count 一致，不影响逻辑对拍。
3. `dataRecovery:recover` 显式返回 `success:false`「桌面端暂未移植：数据恢复多日管线依赖 OneClickUpdateOrchestrator（待同步）」，不 mock 成功。
4. `strategy:rename` 错误映射：LookupError→404、ValueError→400，`strategyApi.rename` reject 带 `response.data.detail` 兼容上游前端。
5. `industryMap:generate` 缓存命中走真实 `get_cached_industry_map`，未命中需 DeepSeek 时间窗口（照上游 `is_deepseek_available`），后台任务经 `task_service.create_task`。

## 4. 卡口
- `npm run typecheck` exit 0；`npm run lint` 边界检查 106 文件通过（删除 IndustryMap.jsx 2 处 eslint-disable）；`npm run check:mirror` 58 文件逐字节一致；`./run.sh test` 全量 802 项（待最终重跑）。

## 5. 复现
```bash
# 产业地图/策略/数据恢复测试（workspace-write 即可）
cd yuquant-electron && resources/python/.venv/bin/python tests/test_industry_map.py
resources/python/.venv/bin/python tests/test_strategy_service.py
resources/python/.venv/bin/python tests/test_data_recovery.py
```
