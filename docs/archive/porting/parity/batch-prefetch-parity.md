# 一键更新批量预取加速对拍报告（2026-12-20）

## 1. 范围与动机

一键更新/数据恢复复用同一条六步更新管线。`sync_stocks` 步骤此前逐日同步
3 天 × 5191 只 ≈ 1.5 万次 pytdx 请求（实测 `sync_data` 662.6s）。

用户选定**方案 A（语义等价加速）**：每个 code 在逐日同步前只发**一次**网络请求
拉全 `[min(dates), max(dates)]` 窗口，逐日 `get_daily_data(code, day, day)`
命中缓存按 `trade_date` 切片返回；**失败率判定 / 跳过 / 进度上报逻辑一行未改**。
预取失败自动回退逐日网络路径。

## 2. 改动文件与行号

| 桌面文件 | 改动 | 说明 |
| :--- | :--- | :--- |
| `python/data_manager.py` | `_PytdxSourceAdapter` 加 `__init__`(:266)/`clear_prefetch()`(:270)/`prefetch()`(:276)/`get_daily_data()`(:320) 缓存命中分支 | 存储适配层，`_prefetch_cache`/`_prefetch_dates` |
| `python/orchestrators/one_click_orchestrator.py` | `_execute_sync_step` :581-592 批量预取 + :641 clear | 仅 `sync_stocks` 且 `len(dates_to_sync)>1` 时启用 |

两文件已逐字节镜像至 `resources/python/`（`npm run check:mirror` 校验通过）。

## 3. 等价性根因（方案 A 正确性的关键）

上游 `pytdx_source.get_stock_daily(code, sd, ed)`：
1. `max_bars` 由 `start_date` 算：`days_back=(today-sd).days`，`max_bars=max(20, int(days_back*1.6)+30)`；
2. 分页从最新往前拉 `max_bars` 根 bar；
3. **在整个 `max_bars` 窗口上先应用前复权**（`apply_forward_adjust`：事件日在窗口内才把事件日之前的 bar 乘因子）；
4. **最后才过滤** `df[trade_date >= sd & <= ed]`。

因此逐日查 `d` 的窗口虽只返回一天，但其复权窗口覆盖 `d` 到今天的所有 bar。
批量查询用最早日期算 `max_bars`（窗口最大、覆盖所有逐日窗口），对共同日期的
前复权值一致——因子只由事件日及其后的 bar 决定，两窗口都延伸到今天。

## 4. 对拍证据（tests/test_batch_prefetch.py，固定 mock 数据源，20/20）

- **第 1 组 等价性（12 项）**：带除权事件（000001 在 20261217 因子 0.9、600000 在
  20261216 因子 1.1）的 mock 数据源下，预取缓存逐日切片结果 == 逐日独立查询结果
  （OHLCV 全字段），覆盖两只股票 × 4 个交易日 + 无事件股票。
- **第 2 组 回退（4 项）**：预取抛异常的 code 不入缓存，逐日查询自动走网络；命中缓存
  的 code 零额外网络请求。
- **第 3 组 隔离（4 项）**：`clear_prefetch()` 清空缓存；非单日查询（`sd!=ed`）不走缓存。

首轮运行曾失败：mock 把「窗口」错建成「过滤后结果」，未复现真实「先复权后过滤」语义，
已修正 mock 为先在完整窗口复权再过滤，复跑 20/20 全绿。

## 5. 差异登记

- 无业务语义差异：失败率/跳过/进度判定、数据源瀑布、前复权算法、落库逻辑均未改动。
- 加速仅限 `sync_stocks` 多日路径；单日更新、指数/板块/ETF 同步仍走原路径。
- 批量预取失败的 code 回退逐日网络，正确性不变，仅该 code 失去加速。

## 6. 卡口

`npm run check:mirror`（87 文件逐字节一致）、`npm run typecheck`、`npm run lint`、
`./run.sh test`（全量 929 项）、`npm run build` 全部通过。

## 7. 复现

```bash
cd yuquant-electron
resources/python/.venv/bin/python tests/test_batch_prefetch.py
```
