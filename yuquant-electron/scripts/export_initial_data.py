#!/usr/bin/env python3
"""导出精简初始数据文件（SQLite 裸文件，供新用户首次导入）

设计：
- 基础表（股票/板块/指数/ETF 基础信息、配置、节假日、策略、解禁计划等）全量导出；
- 行情类表按日期截断，只保留近 2 年（默认 2025-01-01 起），避免初始数据文件过大；
- 导出的是标准 SQLite 裸文件，表/列/索引与目标库完全一致，导入时直接覆盖目标库即可。

用法：
    resources/python/.venv/bin/python scripts/export_initial_data.py \
        --source "$HOME/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db" \
        --output dist-electron/yuquant-initial-data.db \
        --since 20250101
"""
import argparse
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

# 全量导出的表：基础信息 / 配置 / 计划性数据（体量小，且补全算法需要完整历史）
FULL_TABLES = [
    "stock_basics", "sector_basics", "index_basics", "etf_basics",
    "stock_xdxr", "index_pe_daily", "holidays", "system_config",
    "tdx_servers", "watchlist", "positions", "industry_map",
    "weekly_summary", "monthly_summary", "weekly_reviews",
    "backfill_progress", "accounts", "factor_meta",
    "stock_restricted_release",  # 解禁计划含未来日期，全量
]

# 按日期截断的表：只保留近 2 年，减少体积
DATE_TABLES = {
    "stock_daily": "trade_date",
    "sector_daily": "trade_date",
    "etf_daily": "trade_date",
    "index_daily": "trade_date",
    "etf_share_daily": "trade_date",
    "stock_status_daily": "trade_date",
    "strong_sector_daily": "trade_date",
    "strong_stock_daily": "trade_date",
    "base_data_daily": "date",
    "market_daily": "trade_date",
    "etf_alerts": "trade_date",
    "watchlist_alerts": "trade_date",
    "stock_alerts": "trade_date",
    "pipeline_timings": "trade_date",
    "index_pe_daily": "date",  # 同时也是基础表，按日期截断即可
}

# index_pe_daily 同时出现在两个列表，去重：优先按日期截断
FULL_TABLES = [t for t in FULL_TABLES if t not in DATE_TABLES]

SKIP_TABLES = {"sqlite_sequence"}


def table_exists(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def export(source: str, output: str, since: str):
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row

    out = Path(output)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    dst = sqlite3.connect(str(out))

    # 复制表结构（含索引）：用 .schema 精确重建，保证与目标库一致
    schemas = src.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL "
        "AND name NOT LIKE 'sqlite_%' ORDER BY type DESC, name"
    ).fetchall()
    for row in schemas:
        try:
            dst.execute(row["sql"])
        except sqlite3.Error as e:
            print(f"  ⚠️ 跳过 {row['type']} {row['name']}: {e}")
    dst.commit()

    totals = []
    all_tables = [r[0] for r in src.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )]
    for table in all_tables:
        if table in SKIP_TABLES:
            continue
        if not table_exists(dst, table):
            continue
        cols_src = [r[1] for r in src.execute(f'PRAGMA table_info("{table}")')]
        cols_dst = [r[1] for r in dst.execute(f'PRAGMA table_info("{table}")')]
        cols = [c for c in cols_src if c in cols_dst]
        if not cols:
            continue
        col_sql = ", ".join(f'"{c}"' for c in cols)
        if table in DATE_TABLES:
            date_col = DATE_TABLES[table]
            if date_col in cols:
                cur = src.execute(
                    f'SELECT {col_sql} FROM "{table}" WHERE "{date_col}" >= ?', (since,)
                )
            else:
                cur = src.execute(f"SELECT {col_sql} FROM \"{table}\"")
        else:
            cur = src.execute(f"SELECT {col_sql} FROM \"{table}\"")

        batch = []
        n = 0
        for row in cur:
            batch.append(tuple(row[c] for c in cols))
            if len(batch) >= 5000:
                dst.executemany(
                    f'INSERT OR IGNORE INTO "{table}" ({col_sql}) VALUES ({",".join(["?"] * len(cols))})',
                    batch,
                )
                n += len(batch)
                batch = []
        if batch:
            dst.executemany(
                f'INSERT OR IGNORE INTO "{table}" ({col_sql}) VALUES ({",".join(["?"] * len(cols))})',
                batch,
            )
            n += len(batch)
        dst.commit()
        totals.append((table, n))

    dst.execute("VACUUM")
    dst.close()
    src.close()

    size_mb = out.stat().st_size / 1024 / 1024
    print(f"✅ 导出完成: {out} ({size_mb:.1f} MB)")
    for table, n in sorted(totals, key=lambda x: -x[1]):
        print(f"  {n:>10}  {table}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True, help="源应用库路径")
    ap.add_argument("--output", required=True, help="输出精简数据文件路径")
    ap.add_argument("--since", default="20250101", help="行情表保留起始日期（默认 20250101，近2年）")
    args = ap.parse_args()
    export(args.source, args.output, args.since)


if __name__ == "__main__":
    main()
