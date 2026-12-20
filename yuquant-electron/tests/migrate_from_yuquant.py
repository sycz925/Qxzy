#!/usr/bin/env python3
"""从 YuQuant 的 MongoDB 迁移全量数据到桌面版 SQLite

设计原则（对齐「以旧项目为准」）：
- 表名 = 上游集合名，字段名 = 上游字段名，不做任何改名/映射
- 逐集合读取上游真实文档，按 SQLite 表的实际列自动取交集写入
- 上游没有的列一律不写；上游有而 SQLite 没有的列会打印警告
- ``--skip-today`` 跳过今天的数据（留给用户测试实时同步，默认开启）

用法：
    # 用 YuQuant 的 venv（需要 pymongo）
    /Users/yubo/Desktop/work/study/YuQuant/venv/bin/python tests/migrate_from_yuquant.py \
        --db tmp/etf-migrate/yuquant.db

    # 只迁移指定集合
    ... --collections etf_daily,etf_basics,holidays

    # 包含今天
    ... --no-skip-today
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

MONGO_URI = os.getenv('MONGODB_URI', 'mongodb://localhost:27017/')
MONGO_DB = os.getenv('MONGODB_DB_NAME', 'yuquant')

# 按依赖/体量排序：小表在前，便于看到进度；大表（stock_daily/sector_daily）在后
COLLECTION_ORDER = [
    'holidays', 'system_config', 'tdx_servers', 'accounts', 'watchlist',
    'etf_basics', 'index_basics', 'index_pe_daily', 'sector_basics', 'stock_basics',
    'industry_map', 'stock_xdxr', 'backfill_progress',
    'stock_restricted_release', 'stock_status_daily',
    'etf_share_daily', 'etf_alerts', 'watchlist_alerts',
    'base_data_daily', 'market_daily', 'strong_sector_daily',
    'monthly_summary', 'weekly_summary', 'weekly_reviews',
    'sync_tasks', 'positions',
    'index_daily', 'etf_daily', 'sector_daily', 'stock_daily',
]

# 这些集合用 trade_date 判定"今天之前"；基础信息表全量迁移
DATE_FIELD = {
    'etf_daily': 'trade_date', 'stock_daily': 'trade_date',
    'sector_daily': 'trade_date', 'index_daily': 'trade_date',
    'index_pe_daily': 'date', 'base_data_daily': 'date', 'market_daily': 'trade_date',
    'etf_share_daily': 'trade_date', 'etf_alerts': 'trade_date',
    'watchlist_alerts': 'trade_date', 'strong_sector_daily': 'trade_date',
    'stock_status_daily': 'trade_date',
}
# 注意：stock_restricted_release.release_date 是**未来解禁日**（实测 1192/15073 条为未来），
# 不能按 "今天之前" 过滤，否则会丢掉全部解禁计划 —— 该表全量迁移。

BATCH = 5000
CHECKPOINT = ROOT / 'tmp' / 'migrate-progress.json'


def serialize(value):
    """Mongo 值 → SQLite 可存值（保持语义：bool→int，dict/list→JSON）。"""
    if value is None or isinstance(value, (int, float, str)):
        return value
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, datetime):
        return value.isoformat(timespec='seconds')
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def get_columns(conn, table):
    return [r[1] for r in conn.execute(f'PRAGMA table_info({table})')]


def migrate_collection(db, conn, name, today, skip_today, limit=None, since=None):
    """迁移单个集合。返回 (迁移条数, 上游出现但 SQLite 没有的字段集合)。

    since: 只迁移日期 >= since 的文档（增量补历史用，如补被跳过的"当天"数据）。
    """
    if name not in {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}:
        return 0, {f'<表 {name} 不存在>'}

    cols = get_columns(conn, name)
    colset = set(cols)

    query = {}
    date_field = DATE_FIELD.get(name)
    if date_field:
        cond = {}
        if since:
            cond['$gte'] = since
        if skip_today:
            cond['$lt'] = today
        if cond:
            query[date_field] = cond

    cursor = db[name].find(query)
    if limit:
        cursor = cursor.limit(limit)

    total = 0
    unknown = set()
    batch = []
    placeholders = None

    for doc in cursor:
        doc.pop('_id', None)
        # 只保留 SQLite 表里真实存在的列
        unknown.update(k for k in doc if k not in colset)
        row = {k: serialize(v) for k, v in doc.items() if k in colset}
        if not row:
            continue
        batch.append(row)
        if len(batch) >= BATCH:
            total += _flush(conn, name, batch)
            batch = []
    if batch:
        total += _flush(conn, name, batch)
    return total, unknown


def _flush(conn, table, rows):
    # 同一批里各行的字段集合可能不同，补全为并集后统一 INSERT
    keys = set()
    for r in rows:
        keys.update(r)
    keys = sorted(keys)
    sql = (f'INSERT OR REPLACE INTO {table} ({",".join(keys)}) '
           f'VALUES ({",".join("?" * len(keys))})')
    conn.executemany(sql, [tuple(r.get(k) for k in keys) for r in rows])
    conn.commit()
    return len(rows)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True, help='目标 SQLite 路径')
    ap.add_argument('--collections', default='', help='逗号分隔，默认全部')
    ap.add_argument('--no-skip-today', action='store_true', help='包含今天的数据')
    ap.add_argument('--limit', type=int, default=0, help='每个集合最多迁移条数（调试用）')
    ap.add_argument('--since', default='', help='只迁移日期 >= since（YYYYMMDD，增量补历史用）')
    args = ap.parse_args()

    try:
        from pymongo import MongoClient
    except ImportError:
        print('❌ 需要 pymongo，请用 YuQuant 的 venv 运行本脚本：')
        print('   /Users/yubo/Desktop/work/study/YuQuant/venv/bin/python', __file__)
        return 1

    db_path = str(Path(args.db).resolve())
    # 目标库不存在时创建空库：init_db() 会建全 30 张表，
    # 让 `run.sh migrate` 成为真正的一键迁移（无需先启动一次桌面应用）。
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    if not Path(db_path).exists():
        Path(db_path).touch()

    # 先让 db.init_db 把 schema 建全（30 张表）
    import db as db_module
    db_module.init_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('PRAGMA synchronous=OFF')

    today = date.today().strftime('%Y%m%d')
    skip_today = not args.no_skip_today

    client = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)
    mongo = client[MONGO_DB]
    upstream = set(mongo.list_collection_names())

    wanted = [c.strip() for c in args.collections.split(',') if c.strip()]
    names = wanted or [c for c in COLLECTION_ORDER if c in upstream]
    # 补上 ORDER 里没列到的新集合（上游将来新增时自动纳入）
    names += sorted(upstream - set(COLLECTION_ORDER) - set(names))

    print('=' * 70)
    print(f'从 {MONGO_URI}{MONGO_DB} 迁移到 {db_path}')
    print(f'今天 {"不迁移" if skip_today else "迁移"}（today={today}）')
    if args.since:
        print(f'增量补历史：只迁移日期 >= {args.since} 的文档')
    print(f'待迁移集合 {len(names)} 个')
    print('=' * 70)

    grand = 0
    summary = []
    for i, name in enumerate(names, 1):
        before = mongo[name].estimated_document_count()
        print(f'[{i}/{len(names)}] {name}（上游 {before} 文档）...', end=' ', flush=True)
        try:
            n, unknown = migrate_collection(
                mongo, conn, name, today, skip_today, args.limit or None,
                args.since or None)
            grand += n
            summary.append((name, n, before))
            extra = f'  ⚠ 上游多出字段: {sorted(unknown)}' if unknown else ''
            print(f'写入 {n}' + extra)
        except Exception as e:
            print(f'❌ 失败: {e}')
            summary.append((name, 0, before))

    print()
    print('=' * 70)
    print(f'迁移完成，共写入 {grand} 条')
    print('=' * 70)
    print(f'{"集合":<28}{"上游":>10}{"SQLite":>10}')
    for name, n, before in summary:
        print(f'{name:<28}{before:>10}{n:>10}')

    # 校验
    print()
    print('校验：')
    for t, label in [('etf_daily', 'etf_daily'), ('stock_daily', 'stock_daily'),
                     ('sector_daily', 'sector_daily'), ('etf_basics', 'etf_basics')]:
        try:
            c = conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
        except sqlite3.OperationalError:
            continue
        print1 = f'  {label:<14} {c:>10} 条'
        if skip_today and t in DATE_FIELD:
            d = DATE_FIELD[t]
            tc = conn.execute(
                f'SELECT COUNT(*) FROM {t} WHERE {d}=?', (today,)).fetchone()[0]
            print1 += f'   今天({today}) {tc} 条'
        print(print1)

    conn.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
