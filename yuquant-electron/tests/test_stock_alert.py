#!/usr/bin/env python3
"""股票预警引擎测试（照上游 app/engine/stock_alert.py 语义；固定夹具库，确定性断言）。

覆盖：
- scan_alerts / check_latest：仅当日成交额 > 20 亿且 close > 0 的股票参与；击穿 ENE 下轨写入
  stock_alerts（字段齐全：code/name/type/trade_date/close/close_raw/chg_pct/amount/reason/
  week_status/month_status/created_at/status/ene_ma/ene_upper/ene_lower）；幂等
- amount == 2e9（阈值边界，$gt 严格）不参与扫描
- get_alerts：日期区间、category（red/green/ene）、未知分类报错、分页、排序
- recheck_after_close：收盘前跳过；收盘后复核 status=0 → 成立 status=1 / 不成立 status=2
- get_recent_alerts(since)

运行：resources/python/.venv/bin/python tests/test_stock_alert.py
"""
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module  # noqa: E402
import stock_alert as sa  # noqa: E402

PASS = 0
FAIL = 0

DATES = ['20261116', '20261117', '20261118', '20261119', '20261120',
         '20261123', '20261124', '20261125', '20261126', '20261127',
         '20261130', '20261201']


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


def build_fixture(db_path):
    db_module.init_db(db_path)
    # 交易日历（沪深300）
    for d in DATES:
        insert('index_daily', stock_code='000300', trade_date=d, close=4000.0)

    insert('stock_basics', stock_code='000001', stock_name='平安银行', market='SZ', is_disable=0)
    insert('stock_basics', stock_code='000002', stock_name='万科A', market='SZ', is_disable=0)
    insert('stock_basics', stock_code='000003', stock_name='国华网安', market='SZ', is_disable=0)

    def bar(code, date, close, open_, amount, chg_pct=0.0, update_time=None):
        cols = dict(stock_code=code, trade_date=date, open=open_, high=max(open_, close),
                    low=min(open_, close), close=close, chg_pct=chg_pct,
                    amount=amount, vol=1000.0, vol_ma5=0.0, vol_ma20=0.0)
        if update_time:
            cols['update_time'] = update_time
        insert('stock_daily', **cols)

    # 000001：前 11 天 10.0（成交额 10 亿，不达阈值），最后一天 8.0（成交额 25 亿）
    #   MA10 = (10*9 + 8)/10 = 9.8 → lower = round(9.8*0.91,4) = 8.918 → 8.0 < 8.918 击穿 ENE
    for d in DATES[:-1]:
        bar('000001', d, 10.0, 10.0, 1e9)
    bar('000001', DATES[-1], 8.0, 9.5, 2.5e9, chg_pct=-20.0,
        update_time='2026-12-01 07:30:00')
    # 000002：最后一天成交额恰为 20 亿（$gt 边界，不参与扫描）
    for d in DATES[:-1]:
        bar('000002', d, 10.0, 10.0, 1e9)
    bar('000002', DATES[-1], 8.0, 9.5, 2e9, chg_pct=-20.0)
    # 000003：最后一天收 10.0，不触发 ENE（供 recheck 失效分支用）
    for d in DATES[:-1]:
        bar('000003', d, 10.0, 10.0, 1e9)
    bar('000003', DATES[-1], 10.0, 10.0, 2e9)

    # 状态表：上周/当日状态一致（绿/蓝），避免触发周线转色；日状态绿
    for code in ('000001', '000002', '000003'):
        for d in ('20261130', '20261201'):
            insert('stock_status_daily', type='stock', code=code, trade_date=d,
                   day='绿', week='绿', month='蓝', tdx_status='日绿周绿月蓝')


def test_scan():
    print('\n[1] scan_alerts / check_latest')
    res = sa.check_latest(max_dates=1)
    check('候选仅成交额>20亿的 1 只', res['scanned'] == 1, str(res))
    check('新增 1 条 ENE 预警', res['new_alerts'] == 1, str(res))
    check('扫描日期 = 最新交易日', res['dates'] == [DATES[-1]], str(res))
    check('window_days=1', res['window_days'] == 1, str(res))

    page = sa.get_alerts()
    check('total=1', page['total'] == 1, str(page['total']))
    check('page=1/page_size=50 回显', page['page'] == 1 and page['page_size'] == 50)
    item = page['items'][0]
    check('reason=击穿ENE下轨', item['reason'] == '击穿ENE下轨', str(item))
    check('code/name/type', (item['code'], item['name'], item['type']) ==
          ('000001', '平安银行', 'stock'), str(item))
    check('close 复权口径 round4', item['close'] == 8.0 and item['close_raw'] == 8.0, str(item))
    check('chg_pct/amount', item['chg_pct'] == -20.0 and item['amount'] == 2.5e9, str(item))
    check('week_status/month_status', item['week_status'] == '绿' and item['month_status'] == '蓝')
    check('status=盘后(1)', item['status'] == 1, str(item['status']))
    check('ene_ma=9.8', item['ene_ma'] == 9.8, str(item.get('ene_ma')))
    check('ene_upper=round(9.8*1.11,4)=10.878', item['ene_upper'] == 10.878, str(item.get('ene_upper')))
    check('ene_lower=round(9.8*0.91,4)=8.918', item['ene_lower'] == 8.918, str(item.get('ene_lower')))
    check('created_at 为 ISO 文本（非当日触发→盘后）', isinstance(item['created_at'], str)
          and item['created_at'].startswith('2026-12-01T15:00:00'), str(item.get('created_at')))
    # 幂等
    res2 = sa.check_latest(max_dates=1)
    check('幂等：再次扫描新增 0', res2['new_alerts'] == 0, str(res2))
    check('幂等：总数仍为 1', sa.get_alerts()['total'] == 1)


def test_get_alerts_filters():
    print('\n[2] get_alerts 过滤/分页/排序')
    # 追加手工预警行（覆盖 red/green 分类与多日期/多代码）
    rows = [
        dict(code='000002', name='万科A', type='stock', trade_date='20260115',
             close=10.0, close_raw=10.0, chg_pct=1.0, amount=3e9,
             reason='首次周线转红', week_status='红', month_status='蓝',
             created_at='2026-01-15T15:00:00', status=1),
        dict(code='000001', name='平安银行', type='stock', trade_date='20260116',
             close=10.0, close_raw=10.0, chg_pct=2.0, amount=3e9,
             reason='首次周线转绿', week_status='绿', month_status='蓝',
             created_at='2026-01-16T15:00:00', status=1),
        dict(code='600000', name='浦发银行', type='stock', trade_date='20260116',
             close=10.0, close_raw=10.0, chg_pct=3.0, amount=3e9,
             reason='首次月线转绿', week_status='红', month_status='绿',
             created_at='2026-01-16T15:00:00', status=1),
        dict(code='600000', name='浦发银行', type='stock', trade_date='20260116',
             close=10.0, close_raw=10.0, chg_pct=3.0, amount=3e9,
             reason='首次月线转红', week_status='红', month_status='红',
             created_at='2026-01-16T15:00:00', status=1),
        dict(code='000002', name='万科A', type='stock', trade_date='20260116',
             close=10.0, close_raw=10.0, chg_pct=-1.0, amount=3e9,
             reason='击穿ENE下轨', week_status='绿', month_status='蓝',
             created_at='2026-01-16T15:00:00', status=1),
    ]
    for r in rows:
        insert('stock_alerts', **r)

    check('total=6', sa.get_alerts()['total'] == 6, str(sa.get_alerts()['total']))
    red = sa.get_alerts(category='red')
    check('red 分类 2 条', red['total'] == 2 and all(
        x['reason'].endswith('转红') for x in red['items']), str(red))
    green = sa.get_alerts(category='green')
    check('green 分类 2 条', green['total'] == 2 and all(
        x['reason'].endswith('转绿') for x in green['items']), str(green))
    ene = sa.get_alerts(category='ene')
    check('ene 分类 2 条', ene['total'] == 2 and all(
        x['reason'] == '击穿ENE下轨' for x in ene['items']), str(ene))
    try:
        sa.get_alerts(category='ma')
        check('未知分类报错', False)
    except ValueError as e:
        check('未知分类报错信息', str(e) == '未知的筛选分类: ma', str(e))

    r = sa.get_alerts(start_date='20260116')
    check('start_date=20260116 → 5 条', r['total'] == 5, str(r['total']))
    r = sa.get_alerts(end_date='20260115')
    check('end_date=20260115 → 1 条（20260115）', r['total'] == 1, str(r['total']))
    r = sa.get_alerts(start_date='20260116', end_date='20260116')
    check('区段 = 20260116 → 4 条', r['total'] == 4 and all(
        x['trade_date'] == '20260116' for x in r['items']), str(r))

    p1 = sa.get_alerts(page=1, page_size=2)
    p2 = sa.get_alerts(page=2, page_size=2)
    check('分页 total 保持 6', p1['total'] == 6 and p2['total'] == 6)
    check('分页两页共 4 条不重叠', len(p1['items']) == 2 and len(p2['items']) == 2 and
          not ({x['code'] + x['reason'] for x in p1['items']} &
               {x['code'] + x['reason'] for x in p2['items']}))
    order = [(x['trade_date'], x['code'], x['reason']) for x in sa.get_alerts()['items']]
    expected_order = [
        ('20261201', '000001', '击穿ENE下轨'),
        ('20260116', '000001', '首次周线转绿'),
        ('20260116', '000002', '击穿ENE下轨'),
        ('20260116', '600000', '首次月线转绿'),
        ('20260116', '600000', '首次月线转红'),
        ('20260115', '000002', '首次周线转红'),
    ]
    # 同一 (trade_date, code) 下 created_at 相同 → 按 reason 排序不保证次序；这里比对分组后集合
    check('排序：交易日倒序 → 代码升序', [o[:2] for o in order] == [e[:2] for e in expected_order],
          str(order))


def test_recheck_then_recent():
    print('\n[3] recheck_after_close / get_recent_alerts')
    before = sa.recheck_after_close(now=datetime(2026, 12, 1, 10, 0))
    check('收盘前跳过', before == {'checked': 0, 'skipped': 'before_close'}, str(before))

    # 盘中两条 status=0 预警：000002 仍成立（ENE 下轨），000003 不成立（收 10.0 高于下轨）
    insert('stock_alerts', code='000002', name='万科A', type='stock', trade_date='20261201',
           close=8.0, close_raw=8.0, chg_pct=-20.0, amount=2e9, reason='击穿ENE下轨',
           week_status='绿', month_status='蓝', created_at='2026-12-01T10:00:00', status=0)
    insert('stock_alerts', code='000003', name='国华网安', type='stock', trade_date='20261201',
           close=10.0, close_raw=10.0, chg_pct=0.0, amount=2e9, reason='击穿ENE下轨',
           week_status='绿', month_status='蓝', created_at='2026-12-01T10:00:00', status=0)

    # 000002 的日线需要 update_time（20261201 的最新写入时间需晚于 15:00）
    db_module.execute("UPDATE stock_daily SET update_time = ? WHERE stock_code = '000002' "
                      "AND trade_date = '20261201'", ['2026-12-01T07:30:00'])
    res = sa.recheck_after_close(now=datetime(2026, 12, 1, 16, 0))
    check('checked=2', res.get('checked') == 2, str(res))
    check('valid=1 / invalid=1', res.get('valid') == 1 and res.get('invalid') == 1, str(res))
    check('trade_date=20261201', res.get('trade_date') == '20261201', str(res))
    rows = db_module.query("SELECT code, status FROM stock_alerts WHERE trade_date='20261201' "
                           "AND code IN ('000002','000003') AND created_at LIKE '2026-12-01T10:00:00%'")
    sm = {r['code']: r['status'] for r in rows}
    check('000002 成立→status=1', sm.get('000002') == 1, str(sm))
    check('000003 失效→status=2', sm.get('000003') == 2, str(sm))

    recent = sa.get_recent_alerts(since=datetime(2026, 1, 1), limit=100)
    check('get_recent_alerts 返回 list', isinstance(recent, list) and len(recent) > 0, str(recent)[:80])
    check('get_recent_alerts 按 created_at 倒序', recent[0]['created_at'] >= recent[-1]['created_at'],
          f"{recent[0]['created_at']} {recent[-1]['created_at']}")


def test_backfill():
    print('\n[4] backfill_alerts')
    res = sa.backfill_alerts(max_dates=2, codes=['000001'])
    check('backfill 返回 by_reason', isinstance(res.get('by_reason'), dict), str(res))
    check('backfill window_start/window_end', res.get('window_start') == '20261201' and
          res.get('window_end') == '20261201', str(res))
    check('backfill 幂等（新增 0）', res.get('new_alerts') == 0, str(res))



def test_alert_time_output():
    """回归：预警 created_at 输出为 UTC naive ISO（上游格式），前端 `v + 'Z'` 不再 Invalid Date。"""
    print('\n[5] created_at 输出格式（上游 UTC naive ISO）')
    from backend import _alert_time_to_utc_naive, _normalize_alert_times
    check('带 +08:00 偏移 → 折算为 UTC naive',
          _alert_time_to_utc_naive('2026-12-21T20:37:58.773430+08:00') == '2026-12-21T12:37:58.773430',
          _alert_time_to_utc_naive('2026-12-21T20:37:58.773430+08:00'))
    check('Z 结尾 → 去时区',
          _alert_time_to_utc_naive('2026-12-21T12:37:58Z') == '2026-12-21T12:37:58',
          _alert_time_to_utc_naive('2026-12-21T12:37:58Z'))
    check('naive 原样（上游历史数据口径 UTC）',
          _alert_time_to_utc_naive('2019-05-06T07:00:00') == '2019-05-06T07:00:00')
    check('空值/None 原样', _alert_time_to_utc_naive(None) is None and _alert_time_to_utc_naive('') == '')
    res = _normalize_alert_times({'items': [{'created_at': '2026-12-21T20:37:58+08:00'}, {'code': 'x'}]})
    check('_normalize_alert_times 改写 items.created_at',
          res['items'][0]['created_at'] == '2026-12-21T12:37:58' and 'created_at' not in res['items'][1],
          str(res))
    out = _alert_time_to_utc_naive('2026-12-21T20:37:58+08:00')
    check('输出串无时区后缀（前端拼 Z 可解析）', out.endswith('Z') is False and '+' not in out, out)


def main():
    tmpdir = ROOT / 'tmp' / 'stock-alert-test'
    if tmpdir.exists():
        shutil.rmtree(tmpdir)
    tmpdir.mkdir(parents=True, exist_ok=True)
    db_path = str(tmpdir / 'test.db')
    try:
        build_fixture(db_path)
    except Exception as e:  # noqa: BLE001
        print('fixture 构建失败:', e)
        raise
    test_scan()
    test_get_alerts_filters()
    test_recheck_then_recent()
    test_backfill()
    test_alert_time_output()
    print(f'\n结果: {PASS} 通过, {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
