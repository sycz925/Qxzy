# 对拍报告：ETF 列表查询与页面（上游 tag 1.0.0 ↔ 桌面）

- **日期**：2026-12-17
- **上游**：`app/server/api/etf.py::get_etf_list` + `app/client/src/pages/ETFPage.jsx`（tag `1.0.0`，`git show` 只读）
- **桌面**：`python/etf_list.py`（RPC `etf:getList`）+ `src/ETFPage.tsx`
- **结论**：✅ 筛选/排序/字段语义一致，14 项语义断言全部通过（`tests/test_etf_list.py`）

## 1. 查询语义对照

| 维度 | 上游实际代码 | 桌面实现 | 一致 |
| :--- | :--- | :--- | :--- |
| 基础列表 | `dm.get_etf_list()` → code/name | `etf_basics` ORDER BY code | ✅ |
| keyword | code/name 小写 contains | 同（小写包含） | ✅ |
| 终点日期 | `normalize_trade_date(end_date)` → `get_trade_date_leq` | `_norm_date` → `MAX(trade_date<=)` | ✅ |
| 无 end_date | `get_latest_trade_date()` | `MAX(trade_date) where close>0` | ✅ |
| change_pct | `latest.get('chg_pct')` | 同（**权威字段 chg_pct**，不重算） | ✅ |
| rps_red | `rps_10/50/120` 中 `>87` 个数 >= 1/2/3 | 同（**3 周期**，非个股 5 周期） | ✅ |
| min_amount | 亿元 × 1e8 对比 amount | 同 | ✅ |
| 区间涨幅 | 起点收盘→终点收盘；start==end 不算区间 | 同 | ✅ |
| 排序 | 白名单 12 字段；无 sort_by 不排序 | 同（无排序保持代码序） | ✅ |
| 返回字段 | code/name/close/change_pct/chg_5d/10d/20d/50d/120d/amount/trade_date/rps_10/50/120/range_chg_pct | 同 1:1 | ✅ |

> 之前桌面端在前端用 `LAG(close)` 重算 `chg_pct_calc`、并用 5 周期算「几线红」，与上游不一致；
> 本次改为后端 RPC 照搬上游语义（权威 `chg_pct`、3 周期 RPS），已修正。

## 2. 页面对照（ETFPage.jsx）

| 元素 | 上游 | 桌面 |
| :--- | :--- | :--- |
| 操作栏 | RangePicker + RPS红(one/two/three) + 成交额(20/50/80/100/150亿) + 宽基监控 + 预警记录 + 同步数据(primary) | 同 ✅（宽基监控/预警记录显示“暂不可用”） |
| 列（12） | 代码/名称/最新价/日涨幅/成交额(亿)/5日/10日/50日/120日/RPS10/50/120 | 同 1:1 ✅ |
| 日涨幅列 | `change_pct`（区间时 `range_chg_pct`） | 同 ✅ |
| 成交额排序方向 | `['descend','ascend']` | 同 ✅ |
| 名称可点击 | 跳 `/search?etf=...` | 显示“暂不可用”（搜索页未移植） ⚠️ |
| 分页 | 50/页 + 服务端排序 | 同 ✅ |
| 区间标签 | 区间模式显示 `start ~ end`；否则显示最新交易日 | 同 ✅ |
| 进度 | 全局任务中心轮询 | 现有 `sync:progress` 推送（同步中进度条） ⚠️ |

⚠️ 为已登记的已知差异（未移植功能显式提示，符合 AGENTS.md 规则 7）。

### 2.1 涨跌幅口径：前收缺失导致算错（2026-12-17 修复）

现象：588170 今日(20261217) 桌面算出 -2.08%，YuQuant 为 -1.72%。
根因**不是算法**，而是**桌面迁移快照停在 20261215、缺 20261216 的前收**：
- 上游 Mongo stock_daily/etf_daily 最新 20261217，库里有 20261216 的 close=0.815；
- 桌面库最新 20261215 → 同步后序列 12-15(0.818)→12-17(0.801)，算出 -2.08%；
- 补齐 20261216（close=0.815）后 → (0.801-0.815)/0.815 = **-1.72%**，与上游一致。

修复：用 `migrate_from_yuquant.py --since 20261216` 增量补 12-16 各日线表到应用库
（etf_daily +214、stock_daily +5221 等）；端到端验证 588170@20261217 chg_pct=-1.72% ✓。
测试数据（12-17）已清理，12-16 前收保留。

> 预防：`_dates_to_sync` 照搬上游从 `latest_stock_daily` 往前回溯 10 天 + 今天，
> 隐含假设"latest 与今天之间无缺口"。桌面迁移快照落后时会打破该假设。
> 发现缺口时应先用 `--since <缺口日>` 补数据再同步，或重新全量迁移。

### 2.2 筛选"使用正常"验证（真实应用库）

`tests/test_etf_list_livedb.py`（6/6 通过）在真实库上验证每个筛选条件产生正确结果：

| 筛选 | 真实结果 |
| :--- | :--- |
| RPS红 one/two/three | 49 / 22 / 10 只（逐级递减） |
| 成交额 >20亿 / >100亿 | 12 / 2 只（阈值越高越少） |
| 区间 20261211~20261215 | 214 只都有区间涨幅 |
| 单日 start==end | 全部 range_chg_pct=None |
| 涨跌幅降序 | 3.55 → 2.68 → … → -2.33 |

> 之前桌面页面多了一个上游没有的「代码/名称搜索」Input，已删除（上游 API 虽支持 keyword，
> 但页面上无此控件）；现在页面控件/按钮与上游 1:1。
> 「同步数据」按钮经可写连接实测可用：同步今天(20261217) 5 只成功、1.7 秒；测试数据已清理，
> 列表默认恢复展示 20261215 的 214 只。

## 3. 复现

```bash
cd yuquant-electron
resources/python/.venv/bin/python tests/test_etf_list.py   # 14 通过, 0 失败
./run.sh test   # 含本测试，共 281 项全部通过
```
