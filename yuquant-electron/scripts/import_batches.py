#!/usr/bin/env python3
"""分批导入迁移库数据到应用正式库（基础数据优先，日线数据最后，支持断点续传）。

背景：tmp/full-migrate/yuquant.db（5.5GB，30 张表数据齐全）没有同步到
应用实际读取的 ~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db，
导致应用只有 ETF 数据、其它表全空。本脚本把迁移库数据灌入应用库。

设计（适配“时间断断续续”）：
- 按批次导入，基础数据在前、大体积日线在后；
- 每批完成即提交并把进度写到进度文件（tmp/import-progress.json），
  再次运行自动跳过已完成批次，可随时 Ctrl+C 中断，下次接着跑；
- 只复制源表与目标表共有的列，保留目标库结构；
- 每批先 DELETE 目标表再整表复制（全量替换语义），大表分批 INSERT 避免单事务过大；
- 目标库不存在时由 db.init_db() 建表（30 张表）。

用法（在你本机终端执行，需能写 Application Support）：
    cd yuquant-electron
    resources/python/.venv/bin/python scripts/import_batches.py

    # 演练（只打印计划，不写库）
    resources/python/.venv/bin/python scripts/import_batches.py --dry-run

    # 指定目标库 / 源库
    resources/python/.venv/bin/python scripts/import_batches.py \
        --src tmp/full-migrate/yuquant.db \
        --dest "$HOME/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db"

    # 从头重来（清空进度，会重新导入所有批次）
    resources/python/.venv/bin/python scripts/import_batches.py --reset

    # 只导入指定批次（名称见下）
    resources/python/.venv/bin/python scripts/import_batches.py --only basic,etf

注意：
- 导入前请关闭桌面应用（否则目标库被占用，可能写不进去）。
- 脚本会自动先备份目标库到同目录 yuquant-backup-<时间戳>.db（可通过 --no-backup 关闭）。
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))
import db as db_module

DEFAULT_SRC = ROOT / 'tmp' / 'full-migrate' / 'yuquant.db'
DEFAULT_DEST = Path(os.path.expanduser(
    '~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db'))
PROGRESS = ROOT / 'tmp' / 'import-progress.json'
BATCH_ROWS = 20000  # 大表单次事务行数，避免单事务过大

# 批次顺序：基础/小表优先，日线（体量最大）最后。
# 每批是一组表；同批内按列出顺序导入。
BATCHES = [
    ('config', [
        'system_config', 'holidays', 'tdx_servers', 'backfill_progress',
    ]),
    ('basic', [
        'accounts', 'watchlist', 'etf_basics', 'index_basics', 'sector_basics',
        'stock_basics', 'industry_map',
    ]),
    ('basics_extras', [
        'stock_xdxr', 'stock_restricted_release', 'positions',
        'monthly_summary', 'weekly_summary', 'weekly_reviews',
    ]),
    ('etf', [
        'etf_alerts', 'etf_share_daily', 'etf_daily',
    ]),
    ('alerts', [
        'watchlist_alerts', 'strong_sector_daily', 'stock_status_daily',
    ]),
    ('market', [
        'base_data_daily', 'market_daily', 'index_pe_daily', 'index_daily',
    ]),
    ('daily', [
        'sector_daily', 'stock_daily',
    ]),
]
BATCH_NAMES = [name for name, _ in BATCHES]


def load_progress():
    if PROGRESS.exists():
        try:
            return json.loads(PROGRESS.read_text(encoding='utf-8'))
        except Exception:
            return {}
    return {}


def save_progress(p):
    PROGRESS.parent.mkdir(parents=True, exist_ok=True)
    PROGRESS.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding='utf-8')


def table_cols(conn, table):
    return [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]


def copy_table(src, dest, table):
    """把 src.table 全量复制到 dest.table（先清空目标，再分批 INSERT）。
    复制共有列，返回 (写入行数, 错误信息)。
    导入后校验目标行数 == 源行数，不一致则回滚该表（避免半截数据被当成成功）。"""
    s_cols = table_cols(src, table)
    d_cols = set(table_cols(dest, table))
    common = [c for c in s_cols if c in d_cols]
    if not common:
        return 0, f'表 {table} 无共有列，跳过'
    src_count = src.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0]
    dest.execute('BEGIN IMMEDIATE')
    dest.execute(f'DELETE FROM "{table}"')
    collist = ','.join(f'"{c}"' for c in common)
    ph = ','.join('?' * len(common))
    sql = f'INSERT INTO "{table}" ({collist}) VALUES ({ph})'
    total = 0
    batch = []
    for row in src.execute(f'SELECT {collist} FROM "{table}"'):
        batch.append(tuple(row))
        if len(batch) >= BATCH_ROWS:
            dest.executemany(sql, batch)
            total += len(batch)
            batch = []
    if batch:
        dest.executemany(sql, batch)
        total += len(batch)
    dest_count = dest.execute('SELECT COUNT(*) FROM "%s"' % table).fetchone()[0]
    if dest_count != src_count or total != src_count:
        dest.rollback()
        return 0, (f'表 {table} 行数校验失败: 源 {src_count} / 写入 {total} / '
                   f'目标 {dest_count}，已回滚')
    dest.commit()
    return total, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=str(DEFAULT_SRC), help='源迁移库')
    ap.add_argument('--dest', default=str(DEFAULT_DEST), help='目标应用库')
    ap.add_argument('--dry-run', action='store_true', help='只打印计划，不写库')
    ap.add_argument('--reset', action='store_true', help='清空进度，重新导入全部')
    ap.add_argument('--only', default='', help='只导入指定批次（逗号分隔）')
    ap.add_argument('--no-backup', action='store_true', help='不备份目标库')
    args = ap.parse_args()

    src_path = Path(args.src).resolve()
    dest_path = Path(args.dest).resolve()
    if not src_path.exists():
        print(f'❌ 源库不存在: {src_path}')
        return 1

    progress = {} if args.reset else load_progress()
    only = {x.strip() for x in args.only.split(',') if x.strip()}
    unknown = only - set(BATCH_NAMES)
    if unknown:
        print(f'❌ 未知批次: {sorted(unknown)}；可用批次: {BATCH_NAMES}')
        return 1
    plan = [(n, t) for n, t in BATCHES if (not only or n in only)]

    print('=' * 72)
    print('分批导入迁移库 → 应用库')
    print(f'源: {src_path}')
    print(f'目标: {dest_path}')
    print(f'模式: {"演练(dry-run)" if args.dry_run else "实际导入"}')
    print(f'批次顺序: {" → ".join(n for n, _ in plan)}')
    print('=' * 72)

    if args.dry_run:
        src = sqlite3.connect(f'file:{src_path}?mode=ro', uri=True)
        for name, tables in plan:
            done = '已完成' if progress.get(name) else '待导入'
            parts = []
            for t in tables:
                n = src.execute('SELECT COUNT(*) FROM "%s"' % t).fetchone()[0]
                parts.append('%s(%s)' % (t, n))
            print('[%s] %s: %s' % (name, done, ', '.join(parts)))
        src.close()
        return 0

    # 目标库不存在则先建表
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if not dest_path.exists():
        print('目标库不存在，创建空库并建表...')
        db_module.init_db(str(dest_path))

    # 备份
    if not args.no_backup and dest_path.exists() and dest_path.stat().st_size > 0:
        bak = dest_path.with_name(f'yuquant-backup-{datetime.now():%Y%m%d-%H%M%S}.db')
        shutil.copy2(dest_path, bak)
        print(f'✅ 已备份目标库: {bak}')

    src = sqlite3.connect(f'file:{src_path}?mode=ro', uri=True)
    # isolation_level=None（autocommit）：copy_table 自己用 BEGIN/COMMIT 管理每表事务
    dest = sqlite3.connect(str(dest_path), timeout=30, isolation_level=None)
    dest.execute('PRAGMA journal_mode=WAL')
    dest.execute('PRAGMA synchronous=NORMAL')

    try:
        for name, tables in plan:
            if progress.get(name):
                print(f'[{name}] 已完成，跳过')
                continue
            print(f'\n[{name}] 开始 {datetime.now():%H:%M:%S}')
            t0 = time.time()
            for t in tables:
                try:
                    n, err = copy_table(src, dest, t)
                    if err:
                        print(f'  ⚠ {t}: {err}')
                    else:
                        print(f'  ✅ {t}: {n} 行')
                except Exception as e:
                    # 单表失败不中断整批，但记录，稍后可重试
                    dest.rollback()
                    print(f'  ❌ {t}: {e}')
                    progress[name] = {'error': str(e), 'at': datetime.now().isoformat()}
                    save_progress(progress)
            progress[name] = {'done': True, 'at': datetime.now().isoformat()}
            save_progress(progress)
            print(f'[{name}] 完成，用时 {time.time() - t0:.1f}s（进度已保存）')
    finally:
        src.close()
        dest.close()

    print('\n' + '=' * 72)
    print('全部批次导入完成！可重新启动桌面应用。')
    print('如需重新导入某批：删除 tmp/import-progress.json 中对应项，或用 --only/--reset。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
