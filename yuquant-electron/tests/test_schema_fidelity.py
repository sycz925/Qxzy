#!/usr/bin/env python3
"""Schema 保真度测试：SQLite 表结构必须与 YuQuant MongoDB 集合完全一致。

校验三件事：
1. 表名集合 == 上游集合名集合（不允许多、不允许少）
2. 每张表的列集合 == 上游该集合的字段集合（逐字段比对）
3. 上游的唯一索引在 SQLite 中体现为主键

上游字段清单固化在 tests/upstream_schema.json，由
tests/gen_upstream_schema.py 从 MongoDB 导出，避免测试依赖 Mongo 连接。
"""
import json
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'resources' / 'python'))

UPSTREAM = ROOT / 'tests' / 'upstream_schema.json'

# 上游集合当前 0 条文档时，$objectToArray 全量扫描得到的字段集为空。
# 这类集合的字段集改由上游写入代码取证（用户已批准，登记为“已批准差异”，
# 见 docs/database/schema-mapping.md 与 docs/parity/schema-parity.md §4）。
# 注意：此处仅补“字段集”，唯一索引/主键仍以 upstream_schema.json 为准。
CODE_EVIDENCED_FIELDS = {
    # 上游 sync_tasks 当前 0 文档（2026-12-16 只读核对）。字段来自：
    # app/data/task_manager.py（create_task/create_task_with_steps/update_task_progress/
    # complete_task/fail_task/cancel_task）、app/server/repositories/task_repository.py
    # （create_task/update_task_progress/complete_task/fail_task/cancel_task）、
    # app/server/orchestrators/one_click_orchestrator.py（steps.<i>.* 直接更新）。
    'sync_tasks': {
        'cancelled_at', 'completed_at', 'completed_count', 'created_at', 'current_step',
        'current_stock', 'current_stock_name', 'error', 'failed_at', 'failed_count',
        'failed_stocks', 'message', 'name', 'result', 'skipped_count', 'sources',
        'status', 'steps', 'task_id', 'total_count', 'updated_at',
    },
}

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = ''):
    global passed, failed
    if cond:
        passed += 1
        print(f'  ✅ {name}')
    else:
        failed += 1
        print(f'  ❌ {name} {detail}')


def main():
    print('=' * 64)
    print('Schema 保真度测试（SQLite ↔ YuQuant MongoDB）')
    print('=' * 64)

    if not UPSTREAM.exists():
        print(f'  ⚠ 缺少 {UPSTREAM.name}，跳过（运行 tests/gen_upstream_schema.py 生成）')
        return 0

    upstream = json.loads(UPSTREAM.read_text(encoding='utf-8'))

    import db
    # 临时库必须落在项目根目录内（AGENTS.md §5），不得写系统临时目录。
    tmpdir = ROOT / 'tmp' / 'schema-test'
    if tmpdir.exists():
        shutil.rmtree(tmpdir)
    tmpdir.mkdir(parents=True, exist_ok=True)
    db_path = str(tmpdir / 'test.db')
    db.init_db(db_path)

    conn = sqlite3.connect(db_path)
    actual_tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
    expected_tables = set(upstream['collections'])

    print('\n[1] 表名集合')
    check('无缺失表', expected_tables - actual_tables == set(),
          f'缺少: {sorted(expected_tables - actual_tables)}')
    check('无多余表（不得擅自建表）', actual_tables - expected_tables == set(),
          f'多余: {sorted(actual_tables - expected_tables)}')

    print('\n[2] 逐表字段比对')
    for table in sorted(expected_tables & actual_tables):
        cols = {r[1] for r in conn.execute(f'PRAGMA table_info({table})')}
        expect = set(upstream['collections'][table]['fields'])
        # sync_tasks 是已批准差异（schema-mapping §5.1，方案 A 21 列）：
        # 上游该集合是运行时临时任务表，快照可能恰好拍到/拍不到某个时刻的
        # 完整字段集（2026-12-16 扫描为 0 文档，2026-12-18 重扫为 1 文档 11 字段），
        # 因此始终按 CODE_EVIDENCED_FIELDS 的已批准字段集核对，不以瞬时快照为准。
        if table in CODE_EVIDENCED_FIELDS:
            expect = set(CODE_EVIDENCED_FIELDS[table])
        miss = expect - cols
        extra = cols - expect
        check(f'{table} ({len(expect)} 字段)', not miss and not extra,
              f"{'缺:' + str(sorted(miss)) if miss else ''}"
              f"{' 多:' + str(sorted(extra)) if extra else ''}")

    print('\n[3] 唯一索引 → 主键（上游无唯一索引则不应有主键）')
    for table, info in upstream['collections'].items():
        if table not in actual_tables:
            continue
        uniq = [i['keys'] for i in info.get('indexes', []) if i['unique']]
        pk = [r[1] for r in conn.execute(f'PRAGMA table_info({table})') if r[5] > 0]
        if not uniq:
            check(f'{table} 无唯一索引→无主键', pk == [],
                  f'SQLite 主键={pk}（上游无唯一索引）')
        else:
            ok = any(sorted(pk) == sorted(k) for k in uniq)
            check(f'{table} 主键 = 上游唯一索引', ok,
                  f'SQLite 主键={pk}, 上游唯一索引={uniq}')

    print('\n[4] 非唯一索引照搬')
    for table, info in upstream['collections'].items():
        if table not in actual_tables:
            continue
        want = {tuple(i['keys']) for i in info.get('indexes', []) if not i['unique']}
        got_idx = set()
        for r in conn.execute(f'PRAGMA index_list({table})'):
            idx_name = r[1]
            cols = tuple(x[2] for x in conn.execute(f'PRAGMA index_info({idx_name})'))
            got_idx.add(cols)
        missing = want - got_idx
        check(f'{table} 非唯一索引覆盖', not missing,
              f'缺少: {sorted(missing)}' if missing else '')

    conn.close()
    print()
    print(f'结果: {passed} 通过, {failed} 失败')
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
