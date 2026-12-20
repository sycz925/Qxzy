# 数据级对拍报告：ETF 因子（上游代码口径 ↔ 桌面 etf_engine）

- **对拍日期**：2026-12-16
- **执行者**：ParityAgent / ImplementationAgent
- **上游**：tag `1.0.0` @ `4625565` 的 `app/engine/factor_engine.py`（只读）；Mongo `yuquant.etf_daily`（只读，固定输入）
- **桌面**：`yuquant-electron/python/etf_engine.py`（已镜像到 `resources/python/etf_engine.py`）
- **结论**：✅ **23 项逐值一致**（18 个派生字段 × 全历史 + 5 个 RPS 周期横截面）

## 1. 方法

强制依据 `AGENTS.md` 铁律 7：算法改动必须有「同一固定输入，上游 vs 桌面输出一致」证据。
固定输入 = 上游实际库 `etf_daily` 中 `510300` 的完整历史 2,470 条（20161019~20261216）。

| 维度 | 上游口径 | 桌面口径 | 取证方式 |
| :--- | :--- | :--- | :--- |
| 派生字段 | `calculate_derived_fields`：`np.mean` + `round` | 初版用 `sum()/p` | 与上游代码口径精确复刻逐值比对 |
| RPS | `_build_rps_ops`：`np.isnan`/`!=0` → `np.argsort` → `rank_positions` → `np.round(...).astype(int)` → clip 1..100 | 初版用 Python `sort`（稳定）+ `round` | 直接调用上游真实静态方法 vs 桌面 `_apply_rps` |

> 为什么不与上游库里已落库的因子值直接比：上游 ETF 历史存在数据源切换/增量计算残留
> （510300 的 `20200730 chg_pct=49.02`，当前序列重算为 `-0.71`），库内历史值并非全部由
> 当前序列算出。按铁律 1「以实际代码为准」，算法对拍与**代码口径**比，库值仅作参考。

## 2. 发现并修正的两处口径差异

| 项 | 初版桌面写法 | 上游实际写法 | 影响 | 修正 |
| :--- | :--- | :--- | :--- | :--- |
| MA/VOL_MA | `sum(closes[i-p+1:i+1])/p` | `np.mean(closes[i-p+1:i+1])` | 浮点累积顺序不同，ma10 49/2461、ma20 34/2451 等差 0.001 | `python/etf_engine.py` 改用 `np.asarray(float64)` + `np.mean` |
| RPS 并列排序 | `pairs.sort()`（Python 稳定排序） | `np.argsort`（quicksort，不稳定） | 同值并列时 rank 分配不同，rps_10 12/212 只不一致 | `_apply_rps` 照搬 `_build_rps_ops`：`valid_mask`/`argsort`/`rank_positions`/`np.round(...).astype(int)`/clip |

> 两处均为**复刻偏差**，非上游 bug：桌面端未照抄上游的 numpy 数值路径。修正后逐值一致，不涉及用户批准差异。

## 3. 对拍结果（23/23 通过）

| 字段 | 样本 | 结果 |
| :--- | :--- | :--- |
| `chg_pct` | 2,470 交易日 | ✅ 一致 |
| `ma10/ma20/ma50/ma120/ma250` | 各 2,470 交易日 | ✅ 一致 |
| `vol_ma5/vol_ma10/vol_ma20/vol_ma50` | 各 2,470 交易日 | ✅ 一致 |
| `chg_5d/10d/20d/50d/120d/250d` | 各 2,470 交易日 | ✅ 一致 |
| `high_52w/low_52w` | 各 2,470 交易日（250 日滚动窗口） | ✅ 一致 |
| `rps_10/20/50/120/250` | 20261216 横截面 208~214 只 ETF | ✅ 一致 |

复现命令：

```bash
cd yuquant-electron
./run.sh test   # 含本对拍（23 项）；全基线 226 项全部通过
# 或单独运行：
/Users/yubo/Desktop/work/study/YuQuant/venv/bin/python tests/test_etf_factor_parity.py
# 结果: 23 通过, 0 失败
```

## 4. 运行时保障

- `numpy>=1.24.0` 已在 `python/requirements.txt`；桌面两个 venv 均已装 numpy 2.5.5。
- `python/backend.spec` 的 `hiddenimports` 已含 `numpy`，PyInstaller 打包可携带。
- `python/backend.py:382` 的 `etf:calcFactors` 直接调用 `etf_engine.compute_etf_factors` → `build_update_ops`，实际链路走到已对齐代码。
- `python/etf_engine.py` 与 `resources/python/etf_engine.py` 逐字节一致（`cmp` 校验）。

## 5. 备注

- 上游工作区（未提交）的 `factor_engine` 相关改动不属于 tag `1.0.0`，不纳入本次对拍（见 `docs/parity/upstream-baseline.md`）。
- 本对拍覆盖**因子算法**（数据级）；ETF 列表 SQL/排序/CSV 的纯逻辑单测见 `tests/test_etf_logic.cjs`（25 项），数据同步语义（PyTdX 单源/跳过已同步）见 `tests/test_pytdx_source.py`（22 项）。
