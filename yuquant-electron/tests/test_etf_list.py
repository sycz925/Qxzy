#!/usr/bin/env python3
"""ETF 列表查询对拍测试（照搬上游 get_etf_list 语义，tag 1.0.0）。

验证：keyword / rps_red(one/two/three，仅3周期) / min_amount /
区间模式(start==end 不算区间) / 排序白名单 / 无排序保持代码序。
运行：resources/python/.venv/bin/python tests/test_etf_list.py
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))
import db as db_module
import etf_list

PASS = 0
FAIL = 0


def check(name, ok, detail=''):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f'  ✅ {name}')
    else:
        FAIL += 1
        print(f'  ❌ {name}  {detail}')


def main():
    tmpdir = ROOT / 'tmp' / 'etf-list-test'
    if tmpdir.exists():
        shutil.rmtree(tmpdir)
    tmpdir.mkdir(parents=True, exist_ok=True)
    dbp = str(tmpdir / 'test.db')
    db_module.init_db(dbp)
    # 固定样本：3 只 ETF，两日行情，RPS 与成交额可判定
    rows = [
        ('510300', '沪深300ETF', '20261214', 4.00, 1e9, 90, 90, 90),
        ('510300', '沪深300ETF', '20261215', 4.08, 2e9, 95, 95, 95),
        ('510500', '中证500ETF', '20261214', 6.00, 5e8, 50, 50, 50),
        ('510500', '中证500ETF', '20261215', 5.94, 8e8, 88, 40, 40),
        ('159915', '创业板ETF', '20261214', 2.00, 3e8, 10, 10, 10),
        ('159915', '创业板ETF', '20261215', 2.10, 4e8, 20, 20, 20),
    ]
    for code, name, d, close, amount, r10, r50, r120 in rows:
        db_module.execute('INSERT OR REPLACE INTO etf_basics(code,name) VALUES (?,?)', (code, name))
        db_module.execute(
            'INSERT OR REPLACE INTO etf_daily(stock_code,trade_date,close,amount,chg_pct,rps_10,rps_50,rps_120,is_final) '
            'VALUES (?,?,?,?,?,?,?,?,1)', (code, d, close, amount, 0, r10, r50, r120))
    db_module.execute('UPDATE etf_daily SET chg_pct=2 WHERE trade_date=?', ('20261215',))

    print('[1] 基础列表')
    r = etf_list.get_etf_list({})
    check('总数=3', r['total'] == 3, str(r['total']))
    check('end_date 对齐最新交易日', r['end_date'] == '20261215', str(r['end_date']))
    check('无排序保持代码序', [x['code'] for x in r['data']] == ['159915', '510300', '510500'],
          str([x['code'] for x in r['data']]))
    check('change_pct 来自 chg_pct 列', all(x['change_pct'] == 2 for x in r['data']),
          str([x['change_pct'] for x in r['data']]))

    print('[2] keyword（代码/名称模糊）')
    r = etf_list.get_etf_list({'keyword': '300'})
    check('关键词命中沪深300ETF', [x['code'] for x in r['data']] == ['510300'],
          str([x['code'] for x in r['data']]))

    print('[3] RPS 红筛选（3 周期 rps_10/50/120 > 87）')
    r = etf_list.get_etf_list({'rps_red': 'one'})
    check('一线红：510300(3红)+510500(1红)', {x['code'] for x in r['data']} == {'510300', '510500'},
          str([x['code'] for x in r['data']]))
    r = etf_list.get_etf_list({'rps_red': 'two'})
    check('二线红：仅510300', [x['code'] for x in r['data']] == ['510300'],
          str([x['code'] for x in r['data']]))
    r = etf_list.get_etf_list({'rps_red': 'three'})
    check('三线红：仅510300', [x['code'] for x in r['data']] == ['510300'],
          str([x['code'] for x in r['data']]))

    print('[4] 成交额筛选（亿元）')
    r = etf_list.get_etf_list({'min_amount': '15'})
    check('成交额>15亿：仅510300(20亿)', [x['code'] for x in r['data']] == ['510300'],
          str([x['code'] for x in r['data']]))

    print('[5] 区间涨幅')
    r = etf_list.get_etf_list({'start_date': '20261214', 'end_date': '20261215'})
    m = {x['code']: x for x in r['data']}
    check('510300 区间涨幅=+2%', abs(m['510300']['range_chg_pct'] - 2.0) < 1e-9,
          str(m['510300']['range_chg_pct']))
    check('510500 区间涨幅=-1%', abs(m['510500']['range_chg_pct'] + 1.0) < 1e-9,
          str(m['510500']['range_chg_pct']))

    print('[6] 单日（start==end）不算区间')
    r = etf_list.get_etf_list({'start_date': '20261215', 'end_date': '20261215'})
    check('单日模式 range_chg_pct=None', all(x['range_chg_pct'] is None for x in r['data']),
          str([x['range_chg_pct'] for x in r['data']]))

    print('[7] 排序白名单')
    r = etf_list.get_etf_list({'sort_by': 'close', 'sort_order': 'asc'})
    check('按最新价升序', [x['code'] for x in r['data']] == ['159915', '510300', '510500'],
          str([x['code'] for x in r['data']]))
    r = etf_list.get_etf_list({'sort_by': 'close', 'sort_order': 'desc'})
    check('按最新价降序', [x['code'] for x in r['data']] == ['510500', '510300', '159915'],
          str([x['code'] for x in r['data']]))

    print(f'\n结果: {PASS} 通过, {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
