# 数据分批导入应用库执行计划（2026-12-16）

> **执行次序**：明天分三批跑（先关桌面应用）：
> ① `resources/python/.venv/bin/python scripts/import_batches.py --only config,basic,basics_extras`
> ② `resources/python/.venv/bin/python scripts/import_batches.py --only etf,alerts,market`
> ③ `resources/python/.venv/bin/python scripts/import_batches.py --only daily`
> 每批完成自动记进度，可中断续跑；第三批日线大表最久。

## 背景

迁移库 `yuquant-electron/tmp/full-migrate/yuquant.db`（5.5GB）里 **30 张表数据齐全**，
但桌面应用实际读取的库 `~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db`
只有 1.7MB、仅 ETF 相关数据，其它表全空。原因是之前迁移的数据从未同步到应用正式库。
所以设置页/股票/板块等页面看不到数据。

## 解决方式

用 `yuquant-electron/scripts/import_batches.py` 把迁移库数据**分批**导入应用库：

- **基础数据优先、日线数据最后**
- **断点续传**：每批完成写进度到 `tmp/import-progress.json`，再次运行自动跳过已完成批次；可随时 `Ctrl+C`，下次接着跑
- **自动备份**：导入前把应用库备份到同目录 `yuquant-backup-<时间戳>.db`
- 只复制源表与目标表共有列，保留目标库结构

## 批次顺序

| 批次 | 表 | 说明 |
| :--- | :--- | :--- |
| `config` | system_config, holidays, tdx_servers, backfill_progress | 配置/日历/服务器（最小） |
| `basic` | accounts, watchlist, etf_basics, index_basics, sector_basics, stock_basics, industry_map | 基础信息（优先，页面立刻有内容） |
| `basics_extras` | stock_xdxr, stock_restricted_release, positions, monthly_summary, weekly_summary, weekly_reviews | 补充基础数据 |
| `etf` | etf_alerts, etf_share_daily, etf_daily | ETF 数据 |
| `alerts` | watchlist_alerts, strong_sector_daily, stock_status_daily | 预警/状态 |
| `market` | base_data_daily, market_daily, index_pe_daily, index_daily | 大盘/指数日线 |
| `daily` | sector_daily, stock_daily | **最大的两张日线表，放最后** |

## 执行步骤（明天在你本机终端做）

### 0. 先关闭桌面应用
否则目标库被占用可能写不进去（应用运行时会持有 WAL）。

### 1. 确认迁移库存在
```bash
cd /Users/yubo/Desktop/work/study/YuQuant-Desktop/yuquant-electron
ls -lh tmp/full-migrate/yuquant.db   # 应有约 5.5G
```

### 2. 演练（可选，只打印计划不写库）
```bash
resources/python/.venv/bin/python scripts/import_batches.py --dry-run
```

### 3. 分批导入（可每天跑几批，随时中断）
```bash
# 第一次：配置和基础数据（很快，秒级）
resources/python/.venv/bin/python scripts/import_batches.py --only config,basic,basics_extras

# 第二次：ETF + 预警 + 大盘（几分钟）
resources/python/.venv/bin/python scripts/import_batches.py --only etf,alerts,market

# 第三次：日线大表（最久，1232 万行 stock_daily + 53 万行 sector_daily）
resources/python/.venv/bin/python scripts/import_batches.py --only daily

# 或者不分批，一次性跑完（会按上面顺序依次导入，可随时 Ctrl+C）
resources/python/.venv/bin/python scripts/import_batches.py
```

> 每批完成会打印"进度已保存"。重跑同一命令会显示"已完成，跳过"，不会重复导入。

### 4. 验证
```bash
resources/python/.venv/bin/python - <<'EOF'
import sqlite3, os
p = os.path.expanduser('~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db')
c = sqlite3.connect(p)
for t in ['stock_basics','sector_basics','index_basics','stock_daily','sector_daily','etf_daily']:
    print(t, c.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0])
c.close()
EOF
```

### 5. 重新启动桌面应用
数据即齐全（配置里实体管理/通达信/语录、股票/板块列表都会有数据）。

## 中断与恢复

- 中断：`Ctrl+C`。已完成的批次进度已保存。
- 恢复：直接重跑同样的命令，已完成批次自动跳过。
- 重跑某批：删除 `tmp/import-progress.json` 里对应键，或用 `--only <批次>` 配合 `--reset`（`--reset` 会清空全部进度）。
- 某批中途写坏：脚本会把该批标记为 error，删除进度文件中该键后重跑即可（会先 DELETE 该批各表再重灌）。

## 其它选项

```bash
--src <路径>        # 指定源迁移库（默认 tmp/full-migrate/yuquant.db）
--dest <路径>       # 指定目标库（默认应用库路径）
--no-backup         # 不备份目标库
--reset             # 清空进度重新导入全部
```

## 已在项目内临时库验证

- 前两批（config/basic）导入成功，行数正确（stock_basics 5242、sector_basics 430 等）；重跑正确跳过。
- 断点续传进度文件写入正确；未知批次名有校验提示。
- 日线大表（1232 万行）导入耗时较长，已按"分批 + 断点续传"设计，可单独放在最后一批随时中断续跑。
- **端到端验证**：临时库按 `config/basic/basics_extras/etf/alerts/market` 导入后，通过真实 JSON-RPC
  调用设置页所有接口，全部返回数据且无报错：指数 9、个股 50（库 5242）、板块 50（库 430）、
  ETF 214、通达信 14、语录 8、DeepSeek 配置正常。
- 耗时参考（M1 本机）：etf_daily 24 万行 ≈ 10s、stock_status_daily 71 万行 ≈ 21s、
  index_daily 4 万行 ≈ 5s；**最慢的是第三批 stock_daily 1232 万行**，其余批次很快。

## 页面数据映射（已确认）

| 页面 | 数据来源表 | 导入后 |
| :--- | :--- | :--- |
| 设置页-实体管理（指数/个股/板块/ETF） | index_basics / stock_basics / sector_basics / etf_basics | 有数据 ✓ |
| 设置页-通达信服务 | tdx_servers | 14 条 ✓ |
| 设置页-语录 / DeepSeek | system_config | 有数据 ✓ |
| ETF 列表页 | etf_basics / etf_daily | 有数据 ✓ |
| 顶栏「股票」「板块」页 | — | 当前为占位页（用户已确认暂不动） |

> 结论：按三批导完数据后，**设置页实体管理/通达信/语录有数据**即达标。
> 顶栏股票/板块列表页仍是占位页，本次不改动。

## 实际执行记录（2026-12-17）

三批数据**已实际导入应用库**（由 AI 在本机执行，含 danger-full-access 写 Application Support）：

- 应用库从 1.7MB（仅 ETF）变为约 5.3GB，30 张表数据齐全：
  stock_daily 12,328,268 / sector_daily 533,889 / etf_daily 241,225 /
  stock_basics 5,242 / sector_basics 430 / index_basics 9 / etf_basics 214 /
  tdx_servers 14 / system_config 4 等。
- 导入过程中发现并修复两个历史遗留问题：
  1. **`holidays` 表旧结构**（臆造的 `month_day NOT NULL + PRIMARY KEY(year,month_day)`）导致导入失败，
     已重建为上游 3 列无主键结构（`dates/update_time/year`）并导入 15 行；
     交易日历验证通过（20261205 周末 non-workday、20261216 workday、最近交易日 20261204）。
  2. **实体管理只显示 50 条**：后端 `list_stocks/list_sectors` 默认 `page_size=50`，
     前端管理弹窗原为客户端分页只拿到 50 条；已改为**服务端分页**（page/page_size/total，
     可翻页/切换每页条数），个股 5242/板块 430 全部可见。
- 注意：WAL 文件约 4.8GB 未自动 checkpoint，重启应用后 SQLite 会自动恢复；如需瘦身可重启后 checkpoint。
- 应用库备份：`yuquant-backup-20261217-123457.db`（导入前 1.8MB 旧库）。
- **2026-12-17 增量补数**：迁移快照停在 20261215，缺 20261216 前收，导致同步后
  588170 今日跌幅算成 -2.08%（应为 -1.72%）。用
  `migrate_from_yuquant.py --since 20261216` 补 12-16 各日线表（etf_daily +214、
  stock_daily +5221 等），端到端验证 588170@20261217 chg_pct=-1.72% ✓。
  测试数据（12-17）已清理，12-16 前收保留；应用库最新交易日现为 20261216。
- 提醒：迁移快照落后上游时，同步前先用 `--since <缺口日>` 补数，否则前收缺失会算错涨跌幅。
