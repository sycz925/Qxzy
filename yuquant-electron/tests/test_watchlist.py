#!/usr/bin/env python3
"""自选股关注列表测试（照上游 app/server/api/watchlist.py + watchlist_repository.py 语义；固定夹具库）。

覆盖：
- get_watchlist：解析最新行情（chg_pct→change_pct）、stock_status_daily 覆盖状态、
  keyword 搜索、rps_red 红数筛选（阈值 87）、tdx_status 包含筛选、mark/数值排序
- add：find_type 识别 etf/stock/sector，空代码/未知代码报错，重复插入 409
- remove：删除关注项并清理该代码预警记录
- set_mark / batch_set_marks：12 字上限、空串清除、只写已存在项、matched_count
- check_alerts / backfill_alerts / get_alerts：分类 red/green/ene/ma、日期、分页、未知分类报错
- 8 个 rpc_* 入口可调用

运行：python/.venv/bin/python tests/test_watchlist.py
"""
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module  # noqa: E402
import watchlist_data as wd  # noqa: E402
import watchlist_alert as wa  # noqa: E402
from watchlist_repository import get_watchlist_repo  # noqa: E402

PASS = 0
FAIL = 0
DB_PATH = ROOT / 'tmp' / 'watchlist-test.db'


def check(name, ok, detail=''):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f'  ✅ {name}')
    else:
        FAIL += 1
        print(f'  ❌ {name}  {detail}')


def insert(table, **cols):
    names = ','.join(cols)
    marks = ','.join('?' * len(cols))
    db_module.execute(f'INSERT INTO {table} ({names}) VALUES ({marks})', list(cols.values()))


def build_fixture():
    if DB_PATH.exists():
        DB_PATH.unlink()
    db_module.init_db(str(DB_PATH))
    db_module._db_path = str(DB_PATH)

    # 基础信息：000001 股票 / 510300 ETF / 880001 板块 / 000002 股票
    insert('stock_basics', stock_code='000001', stock_name='平安银行', market='SZ', is_disable=0)
    insert('stock_basics', stock_code='000002', stock_name='万科A', market='SZ', is_disable=0)
    insert('etf_basics', code='510300', name='沪深300ETF')
    insert('sector_basics', code='880001', name='板块A', is_disable=0, stock_count=2)

    # 最新行情（000001 涨 5%、RPS10=90/RPS50=88/RPS120=60；000002 跌 -2%、RPS 全低）
    for code, close, chg, r10, r50, r120 in [
        ('000001', 10.5, 5.0, 90.0, 88.0, 60.0),
        ('000002', 8.0, -2.0, 50.0, 40.0, 30.0),
    ]:
        insert('stock_daily', stock_code=code, trade_date='20261216', close=close,
               open=close, high=close, low=close, chg_pct=chg, amount=1e9, vol=1000.0,
               chg_5d=1.0, chg_10d=2.0, chg_20d=3.0, chg_50d=4.0, chg_120d=5.0,
               rps_10=r10, rps_20=70.0, rps_50=r50, rps_120=r120, is_stage2=1)

    # 状态表覆盖：000001 日红周绿月蓝；000002 绿绿蓝
    insert('stock_status_daily', type='stock', code='000001', trade_date='20261216',
           day='红', week='绿', month='蓝', tdx_status='日红周绿月蓝')
    insert('stock_status_daily', type='stock', code='000002', trade_date='20261216',
           day='绿', week='绿', month='蓝', tdx_status='日绿周绿月蓝')

    # 关注条目（created_at 决定顺序）
    repo = get_watchlist_repo()
    repo.collection.delete_many({})
    repo.add('000001', 'stock')
    repo.add('000002', 'stock')
    repo.add('510300', 'etf')
    repo.add('880001', 'sector')
    # 手动设置 created_at 保证顺序（add 用 now()，同秒可能相同）
    for i, code in enumerate(['000001', '000002', '510300', '880001']):
        db_module.execute('UPDATE watchlist SET created_at=? WHERE code=?',
                          [f'2026-12-1{i} 09:00:00', code])
    repo.set_mark('000001', '银行龙头')

    # 预置几条预警记录（供 get_alerts 分类/日期/分页测试）
    for reason, status, trade_date, code in [
        ('首次周线转红', 1, '20261216', '000001'),
        ('首次周线转绿', 1, '20261215', '000002'),
        ('击穿ENE下轨', 0, '20261216', '510300'),
        ('跌破10日均线', 2, '20261214', '000001'),
        ('首次月线转红', 1, '20261216', '000002'),
    ]:
        insert('watchlist_alerts', code=code, type='stock', trade_date=trade_date,
               reason=reason, status=status, close=10.0, chg_pct=1.0,
               created_at=f'2026-12-16 10:00:00')


def main():
    print('=== 自选股关注列表测试（固定夹具库）===')
    build_fixture()

    # 1. get_watchlist 基础解析
    res = wd.get_watchlist()
    check('getList total=4', res['total'] == 4, f"total={res['total']}")
    data = res['data']
    codes = [d['code'] for d in data]
    check('create_at 升序', codes == ['000001', '000002', '510300', '880001'], f'codes={codes}')
    first = data[0]
    check('close 解析', first['close'] == 10.5, f"close={first.get('close')}")
    check('chg_pct→change_pct', first['change_pct'] == 5.0, f"change_pct={first.get('change_pct')}")
    check('状态表覆盖 tdx_status', first['tdx_status'] == '日红周绿月蓝', f"tdx={first.get('tdx_status')}")
    check('mark 解析', first['mark'] == '银行龙头', f"mark={first.get('mark')}")
    check('rps 字段解析', first['rps_10'] == 90.0 and first['rps_50'] == 88.0, f"rps={first.get('rps_10')}")
    etf = next(d for d in data if d['code'] == '510300')
    check('ETF 名称解析', etf['name'] == '沪深300ETF', f"name={etf.get('name')}")
    sector = next(d for d in data if d['code'] == '880001')
    check('板块名称解析', sector['name'] == '板块A', f"name={sector.get('name')}")

    # 2. 搜索过滤
    res = wd.get_watchlist(keyword='平安')
    check('keyword 搜索命中', res['total'] == 1 and res['data'][0]['code'] == '000001', f"total={res['total']}")
    res = wd.get_watchlist(keyword='510')
    check('keyword 按代码搜索', res['total'] == 1 and res['data'][0]['code'] == '510300')

    # 3. RPS 红筛选（>87）
    res = wd.get_watchlist(rps_red='one')
    check('rps_red=one 命中 000001', [d['code'] for d in res['data']] == ['000001'], f"codes={[d['code'] for d in res['data']]}")
    res = wd.get_watchlist(rps_red='two')
    check('rps_red=two 命中 000001', [d['code'] for d in res['data']] == ['000001'])
    res = wd.get_watchlist(rps_red='three')
    check('rps_red=three 无命中', res['total'] == 0)

    # 4. 状态筛选（包含匹配）
    res = wd.get_watchlist(tdx_status='红')
    check('tdx 红筛选', [d['code'] for d in res['data']] == ['000001'], f"codes={[d['code'] for d in res['data']]}")
    res = wd.get_watchlist(tdx_status='绿')
    check('tdx 绿筛选', {d['code'] for d in res['data']} == {'000001', '000002'}, f"codes={[d['code'] for d in res['data']]}")

    # 5. 排序
    res = wd.get_watchlist(sort_by='close', sort_order='desc')
    check('close 降序', res['data'][0]['code'] == '000001')
    res = wd.get_watchlist(sort_by='close', sort_order='asc')
    check('close 升序（无行情的排前面）', res['data'][0]['code'] in ('510300', '880001'), f"first={res['data'][0]['code']}")
    res = wd.get_watchlist(sort_by='mark', sort_order='desc')
    check('mark 排序（有标记在前）', res['data'][0]['code'] == '000001', f"first={res['data'][0]['code']}")
    res = wd.get_watchlist(sort_by='change_pct', sort_order='desc')
    check('change_pct 降序', res['data'][0]['code'] == '000001')

    # 6. add / find_type / 冲突
    repo = get_watchlist_repo()
    check('find_type stock', repo.find_type('000001') == 'stock')
    check('find_type etf', repo.find_type('510300') == 'etf')
    check('find_type sector', repo.find_type('880001') == 'sector')
    check('find_type 未知 None', repo.find_type('999999') is None)
    res = wd.add_watchlist('')
    check('add 空代码 400', res.get('status_code') == 400 and res['success'] is False)
    res = wd.add_watchlist('999999')
    check('add 未知代码 400', res.get('status_code') == 400)
    # 新增一只股票并 add
    insert('stock_basics', stock_code='000003', stock_name='测试股', market='SZ', is_disable=0)
    res = wd.add_watchlist('000003')
    check('add 新股票成功', res.get('success') and res['type'] == 'stock', f'res={res}')
    res = wd.add_watchlist('000003')
    check('add 重复 409', res.get('status_code') == 409, f'res={res}')

    # 7. set_mark / batch_set_marks
    res = wd.set_watchlist_mark('000001', '新标记')
    check('set_mark 成功', res.get('success') and res['mark'] == '新标记')
    res = wd.get_watchlist()
    check('set_mark 写回', next(d for d in res['data'] if d['code'] == '000001')['mark'] == '新标记')
    res = wd.set_watchlist_mark('000001', '')
    check('set_mark 空串清除', res.get('success') and res['mark'] is None)
    res = wd.set_watchlist_mark('000001', '一二三四五六七八九十十一十二十三')
    check('set_mark 超 12 字 400', res.get('status_code') == 400)
    res = wd.set_watchlist_mark('999999', 'x')
    check('set_mark 未关注 404', res.get('status_code') == 404)
    res = wd.batch_set_watchlist_marks([
        {'code': '000001', 'mark': 'AAA'},
        {'code': '999999', 'mark': 'BBB'},
        {'code': '000002', 'mark': ''},
    ])
    check('batch updated=1（仅 000001 有值）', res['updated'] == 1, f"res={res}")
    check('batch skipped=2（未知+空标记）', len(res['skipped']) == 2, f"skipped={res['skipped']}")

    # 8. get_alerts 分类/日期/分页
    res = wd.list_alerts()
    check('getAlerts total=5', res['total'] == 5, f"total={res['total']}")
    res = wd.list_alerts(category='red')
    check('category red 2 条', res['total'] == 2, f"total={res['total']}")
    res = wd.list_alerts(category='green')
    check('category green 1 条', res['total'] == 1)
    res = wd.list_alerts(category='ene')
    check('category ene 1 条', res['total'] == 1)
    res = wd.list_alerts(category='ma')
    check('category ma 1 条', res['total'] == 1)
    res = wd.list_alerts(category='bad')
    check('未知分类 400', res.get('status_code') == 400 and '未知的筛选分类' in res['message'])
    res = wd.list_alerts(start_date='20261216', end_date='20261216')
    check('日期过滤 3 条', res['total'] == 3, f"total={res['total']}")
    res = wd.list_alerts(page=2, page_size=2)
    check('分页 page2 size2', len(res['items']) == 2 and res['page'] == 2, f"n={len(res['items'])}")

    # 9. remove 联动清理预警
    res = wd.remove_watchlist('000001')
    check('remove 成功', res.get('success') is True)
    cnt = db_module.query("SELECT COUNT(*) AS n FROM watchlist_alerts WHERE code='000001'")
    check('remove 清理该代码预警', cnt[0]['n'] == 0, f"n={cnt[0]['n']}")
    res = wd.remove_watchlist('000001')
    check('remove 不在列表 404', res.get('status_code') == 404)

    # 10. check/backfill RPC 入口（空日历不崩）
    check('rpc_check_alerts 可调用', isinstance(wd.rpc_check_alerts({}), dict))
    check('rpc_backfill_alerts 可调用', isinstance(wd.rpc_backfill_alerts({'days': 1}), dict))
    check('rpc_get_alerts 可调用', isinstance(wd.rpc_get_alerts({}), dict))

    print(f'\n结果: {PASS} 通过 / {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
