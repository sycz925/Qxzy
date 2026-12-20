"""强势股票快照/回退固定夹具测试（照搬上游 tag 1.0.1 口径）。
不依赖应用库；用 tempfile 临时库搭建最小行情数据。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module  # noqa: E402

OK = 0
FAIL = 0


def check(label, cond, extra=''):
    global OK, FAIL
    if cond:
        OK += 1
        print(f'  ✅ {label}')
    else:
        FAIL += 1
        print(f'  ❌ {label} {extra}')


def main():
    tmp = tempfile.TemporaryDirectory(prefix='strong-stock-test-')
    db_path = Path(tmp.name) / 'test.db'
    db_module.init_db(str(db_path))
    import strong_stock_repository as ssr
    import strong_stock_service as sss

    dates = ['20261210', '20261211', '20261214', '20261215', '20261216']
    codes = ['000001', '000002', '300750', '600000', '002031']
    conn = db_module._get_conn()
    for i, code in enumerate(codes):
        conn.execute(
            "INSERT OR IGNORE INTO stock_basics (stock_code, stock_name, market, is_disable, liutongguben) VALUES (?,?,?,0,?)",
            (code, f'股票{i}', 1 if code.startswith('6') else 0, 1e8),
        )
    for d in dates:
        for i, code in enumerate(codes):
            conn.execute(
                '''INSERT OR IGNORE INTO stock_daily
                (stock_code, trade_date, close, open, high, low, chg_pct, amount, turnover,
                 rps_10, rps_20, rps_50, rps_120, rps_250, is_stage2, vol)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (code, d, 10 + i, 10 + i, 11 + i, 9 + i, 5.0 + i, 1.5e9 + i * 1e8,
                 3.0 + i, 99, 98, 97, 96, 95, 1, 50000),
            )
        for code in codes:
            conn.execute(
                "INSERT OR IGNORE INTO stock_status_daily (type, code, trade_date, day, week, month, tdx_status) VALUES ('stock',?,?,?,?,?,?)",
                (code, d, '红', '红', '蓝', '日红周红月蓝'),
            )
        conn.execute(
            "INSERT OR IGNORE INTO index_daily (stock_code, trade_date, close, chg_pct) VALUES ('000300',?,3500,0.5)",
            (d,),
        )
    conn.commit()

    print('--- 快照表结构 ---')
    cols = [r[1] for r in db_module._get_conn().execute('PRAGMA table_info(strong_stock_daily)').fetchall()]
    check('strong_stock_daily 21 列', len(cols) == 21, f'实际 {len(cols)}')
    check('含 amount/rps_10/tdx_status', all(c in cols for c in ('amount', 'rps_10', 'tdx_status')))

    print('--- 实时回退（无快照）---')
    r = sss.get_strong_stocks('20261216')
    check('success True', r.get('success') is True)
    check('from_snapshot False', r.get('from_snapshot') is False)
    check('items 非空', len(r.get('items', [])) > 0, f"total={r.get('total')}")
    check('end_date 20261216', r.get('end_date') == '20261216', str(r.get('end_date')))
    check('按 change_pct 降序', all(
        a.get('change_pct', -1e9) >= b.get('change_pct', -1e9)
        for a, b in zip(r['items'], r['items'][1:])
    ))

    print('--- 快照生成/读取/幂等 ---')
    snap = sss.snapshot_strong_stocks('20261216')
    check('written >= 1', snap.get('written', 0) >= 1, str(snap))
    check('trade_date 20261216', snap.get('trade_date') == '20261216')
    r2 = sss.get_strong_stocks('20261216')
    check('from_snapshot True', r2.get('from_snapshot') is True, str(r2.get('from_snapshot')))
    check('快照 items 数 == written', len(r2.get('items', [])) == snap['written'])
    snap2 = sss.snapshot_strong_stocks('20261216')
    check('重复快照幂等 written 相同', snap2.get('written') == snap['written'])
    check('重复快照 purged 0', snap2.get('purged', 0) == 0, str(snap2))

    print('--- 指定日期无快照回退 ---')
    r3 = sss.get_strong_stocks('20261215')
    check('无快照日 from_snapshot False', r3.get('from_snapshot') is False)

    print('--- 仓储最新日期 ---')
    check('latest_date 20261216', ssr.get_strong_stock_repo().latest_date() == '20261216')

    tmp.cleanup()
    print(f'\n结果: {OK} 通过 / {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
