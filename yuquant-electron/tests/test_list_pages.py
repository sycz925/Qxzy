#!/usr/bin/env python3
"""列表页后端服务测试（照上游 tag 1.0.0 语义；固定夹具库，确定性断言）。

覆盖：
- get_stock_list：字段集合、keyword（代码/名称/拼音）、filter_mode、rps_red one/two/three、
  stage2 yes/no、min_amount、min_chg_pct（严格 >）、min_turnover/max_turnover（含边界）、
  tdx_day/week/month（含 red/green/blue 别名）、sort 白名单/未知排序忽略、分页、end_date 对齐
- get_sector_list：同上 + min_stock_count、区间涨幅（start==end 不算区间）、range_chg_pct 排序、limit
- get_sector_stocks：字段改名（chg_pct→change_pct）、turnover 口径、按 name 排序、
  NULL 列不输出键（对齐 Mongo 投影）、stage2_detail JSON 解析、区间涨幅、rps_red、缺板块/无数据
- _compute_all：两线红板块筛选、成分股红占比、排序、rank、无数据板块跳过
- snapshot_strong_sectors / get_strong_sectors：快照落库、排名引用日期、limit、缓存、90 天清理、空库
- get_sector_detail：先锋/中军/后排口径、缓存命中、ST 排除最低流通市值、缺板块/无数据

运行：resources/python/.venv/bin/python tests/test_list_pages.py
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module  # noqa: E402
import list_pages as lp  # noqa: E402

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


def insert(table, **cols):
    names = ','.join(cols)
    marks = ','.join('?' * len(cols))
    db_module.execute(f'INSERT INTO {table} ({names}) VALUES ({marks})', list(cols.values()))


def build_fixture(db_path):
    db_module.init_db(db_path)

    # ---- stock_basics ----
    insert('stock_basics', stock_code='000001', stock_name='平安银行', market='SZ', is_disable=0,
           liutongguben=1000000000.0, is_st=0)
    insert('stock_basics', stock_code='600000', stock_name='浦发银行', market='SH', is_disable=0,
           liutongguben=2000000000.0, is_st=0)
    insert('stock_basics', stock_code='000002', stock_name='万科A', market='SZ', is_disable=1,
           liutongguben=5000000000.0, is_st=0)
    insert('stock_basics', stock_code='300750', stock_name='宁德时代', market='SZ', is_disable=None,
           liutongguben=1000000000.0, is_st=0)

    # ---- stock_daily 20261214 / 20261215 / 20261216 / 20261217 ----
    def stock_row(code, date, **kw):
        cols = dict(stock_code=code, trade_date=date, close=10.0, chg_pct=1.0, chg_5d=2.0,
                    rps_10=50.0, rps_20=50.0, rps_50=50.0, rps_120=50.0, rps_250=50.0,
                    is_stage2=0, amount=1e8, vol=1000.0)
        cols.update(kw)
        insert('stock_daily', **cols)

    stock_row('000001', '20261214', close=9.0, chg_pct=2.0)
    stock_row('000001', '20261215', close=9.5, chg_pct=3.0)
    stock_row('000001', '20261216', close=10.0, chg_pct=5.0, chg_5d=8.0, chg_50d=20.0,
              rps_10=90.0, rps_20=80.0, rps_50=95.0, rps_120=88.0, rps_250=60.0,
              is_stage2=1, stage2_detail=json.dumps({'ma': True}), amount=3e9,
              vol=100000.0)
    stock_row('600000', '20261215', close=18.0, chg_pct=-2.0)
    stock_row('600000', '20261216', close=20.0, chg_pct=-1.0, chg_5d=2.0, chg_50d=10.0,
              rps_10=50.0, rps_20=50.0, rps_50=50.0, rps_120=50.0, rps_250=None,
              amount=5e8, vol=10000.0)
    stock_row('000002', '20261216', close=5.0, chg_pct=10.0, rps_10=100.0, rps_50=100.0,
              rps_120=100.0, amount=2e9, vol=10000.0)
    stock_row('300750', '20261216', close=100.0, chg_pct=6.0, chg_5d=12.0, rps_10=95.0,
              rps_20=50.0, rps_50=88.0, rps_120=60.0, rps_250=50.0, is_stage2=None,
              amount=1.5e9, vol=200000.0)

    # ---- stock_status_daily ----
    insert('stock_status_daily', type='stock', code='000001', trade_date='20261216',
           day='红', week='红', month='红', tdx_status='日红周红月红')
    insert('stock_status_daily', type='stock', code='600000', trade_date='20261216',
           day='绿', week='绿', month='红', tdx_status='日绿周绿月红')
    insert('stock_status_daily', type='stock', code='300750', trade_date='20261216',
           day='蓝', week='红', month='红', tdx_status='日蓝周红月红')

    # ---- sector_basics ----
    insert('sector_basics', code='880001', name='板块A', is_disable=0, source='通达信概念',
           stock_count=2, stock_codes=json.dumps(['000001', '600000']), block_type=2)
    insert('sector_basics', code='880002', name='板块B', is_disable=1, source='通达信概念',
           stock_count=1, stock_codes=json.dumps(['000002']), block_type=2)
    insert('sector_basics', code='880003', name='量子科技', is_disable=0, source='通达信概念',
           stock_count=3, stock_codes=json.dumps(['300750']), block_type=2)
    insert('sector_basics', code='880004', name='空板块', is_disable=0, source='手工导入',
           stock_count=0, stock_codes=json.dumps([]), block_type=2)
    insert('sector_basics', code='880005', name='无日线', is_disable=0, source='手工导入',
           stock_count=1, stock_codes=json.dumps(['999999']), block_type=2)
    insert('sector_basics', code='880006', name='混合板块', is_disable=0, source='手工导入',
           stock_count=2, stock_codes=json.dumps(['000002', '300750']), block_type=2)
    insert('sector_basics', code='880007', name='ST板块', is_disable=0, source='手工导入',
           stock_count=2, stock_codes=json.dumps(['000003', '000002']), block_type=2)

    # ---- sector_daily ----
    def sector_row(code, date, **kw):
        cols = dict(stock_code=code, trade_date=date, close=100.0, chg_pct=1.0, chg_5d=1.0,
                    chg_10d=1.0, chg_20d=1.0, chg_50d=5.0, chg_120d=-2.0, rps_10=50.0,
                    rps_50=50.0, rps_120=50.0, is_stage2=0)
        cols.update(kw)
        insert('sector_daily', **cols)

    sector_row('880001', '20261215', close=95.0, chg_pct=0.5)
    sector_row('880001', '20261216', close=100.0, chg_pct=2.5, chg_5d=1.1, chg_50d=10.0,
               rps_10=90.0, rps_50=50.0, rps_120=50.0)
    sector_row('880002', '20261215', close=40.0)
    sector_row('880002', '20261216', close=50.0, chg_pct=-1.0)
    sector_row('880003', '20261215', close=200.0, chg_pct=-0.5)
    sector_row('880003', '20261216', close=190.0, chg_pct=-1.0, chg_50d=20.0, rps_10=50.0,
               rps_50=90.0, rps_120=95.0, is_stage2=1)
    sector_row('880006', '20261216', close=80.0, rps_10=80.0, rps_50=81.0, rps_120=82.0)
    sector_row('880005', '20261216', close=70.0, rps_10=95.0, rps_50=96.0, rps_120=97.0)

    # ---- index_daily（供 _recent_trade_dates 使用）----
    for d in ('20261210', '20261211', '20261212', '20261213', '20261214', '20261215',
              '20261216'):
        insert('index_daily', stock_code='000001', trade_date=d, close=3000.0)

    # ---- 细节补充：ST 股票 000003（供 get_sector_detail followers 排除使用）----
    insert('stock_basics', stock_code='000003', stock_name='ST美克', market='SZ', is_disable=0,
           liutongguben=100000000.0, is_st=1)
    stock_row('000003', '20261216', close=5.0, chg_pct=3.0, chg_50d=30.0, amount=1e8,
              vol=20000.0)


def setup_db():
    tmpdir = ROOT / 'tmp' / 'list-pages-test'
    if tmpdir.exists():
        shutil.rmtree(tmpdir)
    tmpdir.mkdir(parents=True, exist_ok=True)
    db_path = str(tmpdir / 'test.db')
    db_module._db_path = db_path
    db_module._local.conn = None
    build_fixture(db_path)
    return db_path


def codes(res):
    return [i['code'] for i in res['items']]


# ---------------------------------------------------------------------------
def test_stock_list():
    print('\n[1] get_stock_list 股票列表')
    r = lp.get_stock_list({'end_date': '20261216', 'page_size': 50})
    check('默认 enabled 过滤（NULL is_disable 视为启用）', r['total'] == 4
          and codes(r) == ['000001', '600000', '300750', '000003'], str(codes(r)))
    check('end_date 回显为对齐交易日', r['end_date'] == '20261216')
    item = r['items'][0]
    check('item 字段集合与上游 1:1', set(item) == {
        'code', 'name', 'market', 'close', 'change_pct', 'chg_5d', 'rps_10', 'rps_20',
        'rps_50', 'rps_120', 'rps_250', 'is_stage2', 'amount', 'turnover',
        'tdx_status', 'tdx_day', 'tdx_week', 'tdx_month'}, str(sorted(item)))
    check('turnover = round(vol*100/ltgb*100,2)', item['turnover'] == 1.0, str(item['turnover']))
    check('tdx 状态来自 stock_status_daily', item['tdx_status'] == '日红周红月红'
          and item['tdx_day'] == '红' and item['tdx_month'] == '红')
    check('is_stage2 = True', item['is_stage2'] is True)
    check('未排序保持库内顺序（插入序）', codes(r) == ['000001', '600000', '300750', '000003'])

    r = lp.get_stock_list({'end_date': '20261216', 'filter_mode': 'disabled', 'page_size': 50})
    check('filter_mode disabled', codes(r) == ['000002'], str(codes(r)))

    r = lp.get_stock_list({'end_date': '20261216', 'keyword': '平安', 'page_size': 50})
    check('keyword 名称包含', codes(r) == ['000001'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'keyword': '600', 'page_size': 50})
    check('keyword 代码包含', codes(r) == ['600000'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'keyword': 'ndsd', 'page_size': 50})
    check('keyword 拼音首字母', codes(r) == ['300750'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'keyword': 'PAYH', 'page_size': 50})
    check('keyword 大小写不敏感', codes(r) == ['000001'], str(codes(r)))

    r = lp.get_stock_list({'end_date': '20261216', 'rps_red': 'one', 'page_size': 50})
    check('rps_red one（5 周期 >87 计数>=1）', set(codes(r)) == {'000001', '300750'},
          str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'rps_red': 'two', 'page_size': 50})
    check('rps_red two', set(codes(r)) == {'000001', '300750'}, str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'rps_red': 'three', 'page_size': 50})
    check('rps_red three（000001 三线红，300750 两线红被排除）', codes(r) == ['000001'],
          str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'rps_red': 'five', 'page_size': 50})
    check('rps_red five 无命中', r['total'] == 0)

    r = lp.get_stock_list({'end_date': '20261216', 'stage2': 'yes', 'page_size': 50})
    check('stage2 yes（is True）', codes(r) == ['000001'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'stage2': 'no', 'page_size': 50})
    check('stage2 no（is not True，NULL 命中）', set(codes(r)) == {'600000', '300750', '000003'},
          str(codes(r)))

    r = lp.get_stock_list({'end_date': '20261216', 'min_amount': 20, 'page_size': 50})
    check('min_amount 20 亿（amount > 20e8）', codes(r) == ['000001'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'min_chg_pct': 5, 'page_size': 50})
    check('min_chg_pct 严格大于（000001 涨幅 5.0 不命中）', codes(r) == ['300750'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'min_chg_pct': 5.9, 'page_size': 50})
    check('min_chg_pct 5.9 → 300750(6.0)', codes(r) == ['300750'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'min_turnover': 1, 'page_size': 50})
    check('min_turnover >= 1（000001 恰好 1.0 命中）', set(codes(r)) == {'000001', '300750', '000003'},
          str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'max_turnover': 1.5, 'page_size': 50})
    check('max_turnover <= 1.5', set(codes(r)) == {'000001', '600000'}, str(codes(r)))

    r = lp.get_stock_list({'end_date': '20261216', 'tdx_day': '红', 'page_size': 50})
    check('tdx_day 红', codes(r) == ['000001'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'tdx_week': 'green', 'page_size': 50})
    check('tdx_week 别名 green→绿', codes(r) == ['600000'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'tdx_month': 'blue', 'page_size': 50})
    check('tdx_month 别名 blue→蓝（无命中）', r['total'] == 0)

    r = lp.get_stock_list({'end_date': '20261216', 'sort_by': 'close', 'sort_order': 'asc',
                           'page_size': 50})
    check('sort close asc', codes(r) == ['000003', '000001', '600000', '300750'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'sort_by': 'close', 'sort_order': 'desc',
                           'page_size': 50})
    check('sort close desc', codes(r) == ['300750', '600000', '000001', '000003'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'sort_by': 'rps_50', 'sort_order': 'desc',
                           'page_size': 50})
    check('sort rps_50 desc', codes(r) == ['000001', '300750', '600000', '000003'], str(codes(r)))
    r = lp.get_stock_list({'end_date': '20261216', 'sort_by': 'bogus', 'sort_order': 'desc',
                           'page_size': 50})
    check('未知 sort_by 被忽略（保持原序）', codes(r) == ['000001', '600000', '300750', '000003'])

    r = lp.get_stock_list({'end_date': '20261216', 'page': 2, 'page_size': 2})
    check('分页 page2/size2', r['total'] == 4 and codes(r) == ['300750', '000003'], str(codes(r)))

    r = lp.get_stock_list({'end_date': '20261215', 'page_size': 50})
    check('end_date 20261215 → 取 <= 该日交易日', r['end_date'] == '20261215'
          and r['items'][0]['close'] == 9.5, str(r['items'][0].get('close')))
    r = lp.get_stock_list({'end_date': '20261220', 'page_size': 50})
    check('end_date 大于最新日 → 对齐到最新 20261216', r['end_date'] == '20261216'
          and r['items'][0]['close'] == 10.0, str(r['end_date']))
    r = lp.get_stock_list({'page_size': 50})
    check('不传 end_date → 最新交易日', r['end_date'] == '20261216')

    # 边界：查询参数全空
    r = lp.get_stock_list({})
    check('空参数也可用（默认 enabled/50 条）', r['success'] and r['total'] == 4)


def test_sector_list():
    print('\n[2] get_sector_list 板块列表')
    r = lp.get_sector_list({'end_date': '20261216', 'page_size': 50})
    check('默认无 filter_mode → 含禁用板块', set(codes(r)) == {
        '880001', '880002', '880003', '880004', '880005', '880006', '880007'},
        str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'filter_mode': 'enabled', 'page_size': 50})
    check('enabled 过滤（is_disable=0）', set(codes(r)) == {
        '880001', '880003', '880004', '880005', '880006', '880007'}, str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'filter_mode': 'disabled', 'page_size': 50})
    check('disabled 过滤', codes(r) == ['880002'], str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'filter_mode': 'enabled', 'page_size': 50,
                            'start_date': None})
    item = next(i for i in r['items'] if i['code'] == '880001')
    check('item 字段集合与上游 1:1', set(item) == {
        'code', 'name', 'source', 'stock_count', 'is_disable', 'close', 'change_pct',
        'chg_5d', 'chg_10d', 'chg_20d', 'chg_50d', 'chg_120d', 'rps_10', 'rps_50',
        'rps_120', 'is_stage2', 'exclude_sync'}, str(sorted(item)))
    check('exclude_sync = is_disable（False）', item['exclude_sync'] is False)
    check('is_disable 为 bool', item['is_disable'] is False)
    r2 = lp.get_sector_list({'end_date': '20261216', 'filter_mode': 'disabled', 'page_size': 50})
    check('disabled 板块 exclude_sync=True', r2['items'][0]['exclude_sync'] is True)

    r = lp.get_sector_list({'end_date': '20261216', 'keyword': '量子', 'page_size': 50})
    check('keyword 名称', codes(r) == ['880003'], str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'keyword': '880001', 'page_size': 50})
    check('keyword 代码', codes(r) == ['880001'], str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'keyword': 'lzkj', 'page_size': 50})
    check('keyword 拼音首字母', codes(r) == ['880003'], str(codes(r)))

    r = lp.get_sector_list({'end_date': '20261216', 'min_stock_count': 3, 'page_size': 50})
    check('min_stock_count>=3', codes(r) == ['880003'], str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'rps_red': 'two', 'page_size': 50})
    check('rps_red two（3 周期 >87 计数>=2）', set(codes(r)) == {'880003', '880005'},
          str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'rps_red': 'three', 'page_size': 50})
    check('rps_red three（仅 880005 三线红）', codes(r) == ['880005'], str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'stage2': 'yes', 'page_size': 50})
    check('stage2 yes', codes(r) == ['880003'], str(codes(r)))
    r = lp.get_sector_list({'end_date': '20261216', 'stage2': 'no', 'page_size': 50})
    check('stage2 no', len(codes(r)) == 6 and '880003' not in codes(r), str(codes(r)))

    r = lp.get_sector_list({'end_date': '20261216', 'start_date': '20261215', 'page_size': 50,
                            'filter_mode': 'enabled'})
    check('区间回显 start_date', r['start_date'] == '20261215')
    item = next(i for i in r['items'] if i['code'] == '880001')
    check('range_chg_pct = (100-95)/95*100 = 5.26', item['range_chg_pct'] == 5.26,
          str(item['range_chg_pct']))
    item3 = next(i for i in r['items'] if i['code'] == '880003')
    check('range_chg_pct (190-200)/200 = -5.0', item3['range_chg_pct'] == -5.0,
          str(item3['range_chg_pct']))
    r = lp.get_sector_list({'end_date': '20261216', 'start_date': '20261215', 'page_size': 50,
                            'sort_by': 'range_chg_pct', 'sort_order': 'desc',
                            'filter_mode': 'enabled'})
    check('sort range_chg_pct desc', codes(r)[:2] == ['880001', '880003'], str(codes(r)[:3]))

    r = lp.get_sector_list({'end_date': '20261215', 'start_date': '20261215', 'page_size': 50,
                            'filter_mode': 'enabled'})
    check('start == end 不算区间（start_date 回显 None）', r['start_date'] is None)
    item = next(i for i in r['items'] if i['code'] == '880001')
    check('start==end 时 range_chg_pct 不存在',
          'range_chg_pct' not in item or item.get('range_chg_pct') is None)

    r = lp.get_sector_list({'end_date': '20261216', 'sort_by': 'chg_50d', 'sort_order': 'desc',
                            'filter_mode': 'enabled', 'page_size': 50})
    check('sort chg_50d desc', codes(r)[0] == '880003', str(codes(r)[:3]))
    r = lp.get_sector_list({'end_date': '20261216', 'limit': 1, 'filter_mode': 'enabled'})
    check('limit=1 时不分页', len(r['items']) == 1 and r['total'] != 1, str(r.get('total')))
    r = lp.get_sector_list({'end_date': '20261216', 'page': 2, 'page_size': 2,
                            'filter_mode': 'enabled'})
    check('分页 page2/size2', r['total'] == 6 and len(r['items']) == 2)
    check('end_date 回显', r['end_date'] == '20261216')


def test_sector_stocks():
    print('\n[3] get_sector_stocks 板块成分股')
    r = lp.get_sector_stocks('880001', {'end_date': '20261216'})
    check('结构回显', r['success'] and r['sector_name'] == '板块A' and r['stock_count'] == 2
          and r['trade_date'] == '20261216' and r['start_date'] is None
          and r['end_date'] == '20261216')
    check('按 name 排序（平安银行 < 浦发银行）',
          [s['stock_code'] for s in r['stocks']] == ['000001', '600000'],
          str([s['stock_code'] for s in r['stocks']]))
    s0 = r['stocks'][0]
    check('chg_pct 改名 change_pct', 'chg_pct' not in s0 and s0['change_pct'] == 5.0)
    check('name 来自 stock_basics', s0['name'] == '平安银行')
    check('turnover 口径一致', s0['turnover'] == 1.0, str(s0.get('turnover')))
    check('stage2_detail JSON 解析为 dict', s0['stage2_detail'] == {'ma': True})
    check('is_stage2 bool', s0['is_stage2'] is True)
    s1 = r['stocks'][1]
    check('SQLite NULL 列 → 响应无该键（对齐 Mongo 投影）',
          'rps_250' not in s1 and 'stage2_detail' not in s1, str(sorted(s1)))
    check('600000 is_stage2=False 保留键', s1['is_stage2'] is False)

    r = lp.get_sector_stocks('880001', {'end_date': '20261216', 'rps_red': 'one'})
    check('rps_red one 过滤', [s['stock_code'] for s in r['stocks']] == ['000001'])
    r = lp.get_sector_stocks('880001', {'end_date': '20261216', 'rps_red': 'three'})
    check('rps_red three 过滤', [s['stock_code'] for s in r['stocks']] == ['000001'])

    r = lp.get_sector_stocks('880001', {'start_date': '20261215', 'end_date': '20261216'})
    check('区间涨幅回显', r['start_date'] == '20261215')
    s = next(x for x in r['stocks'] if x['stock_code'] == '000001')
    check('range_chg_pct 平安 (10-9.5)/9.5=5.26', s['range_chg_pct'] == 5.26,
          str(s.get('range_chg_pct')))
    s = next(x for x in r['stocks'] if x['stock_code'] == '600000')
    check('range_chg_pct 浦发 (20-18)/18=11.11', s['range_chg_pct'] == 11.11,
          str(s.get('range_chg_pct')))

    r = lp.get_sector_stocks('880004', {'end_date': '20261216'})
    check('空成分股板块短结构', r == {'success': True, 'sector_name': '空板块',
                                     'stock_count': 0, 'trade_date': None, 'stocks': []}, str(r))
    r = lp.get_sector_stocks('880005', {'end_date': '20261216'})
    check('成分股无日线 → trade_date None, stocks []',
          r['trade_date'] is None and r['stocks'] == [] and r['stock_count'] == 1)
    try:
        lp.get_sector_stocks('999999', {})
        check('缺板块抛错', False)
    except ValueError as e:
        check('缺板块抛错（未找到该板块）', str(e) == '未找到该板块', str(e))
    try:
        lp.get_sector_stocks('880001', {'end_date': '2026-13-99'})
        check('非法日期抛错', False)
    except ValueError as e:
        check('非法日期抛错', '无法识别的日期格式' in str(e), str(e))


def test_compute_all():
    print('\n[4] _compute_all 强势板块计算')
    data = lp._compute_all('20261216')
    check('trade_date/threshold', data['trade_date'] == '20261216'
          and data['threshold'] == 87)
    check('total_sectors = 当日 sector_daily 行数(5)', data['total_sectors'] == 5,
          str(data['total_sectors']))
    check('two_line_sectors = 2（880003/880005）', data['two_line_sectors'] == 2,
          str(data['two_line_sectors']))
    by_code = {i['code']: i for i in data['items']}
    check('880005 成分股无日线被跳过（total<=0）', '880005' not in by_code)
    check('880003：red_count=1,total_count=1,red_ratio=100.0',
          by_code['880003']['red_count'] == 1 and by_code['880003']['total_count'] == 1
          and by_code['880003']['red_ratio'] == 100.0, str(by_code.get('880003')))
    check('rps_sum = rps_10+50+120 = 50+90+95', by_code['880003']['rps_sum'] == 235.0,
          str(by_code['880003']['rps_sum']))
    check('items 只含 880003', [i['code'] for i in data['items']] == ['880003'],
          str(by_code.keys()))
    check('rank 从 1 递增', [i['rank'] for i in data['items']] == [1])
    it = data['items'][0]
    check('item 字段集合', set(it) == {
        'code', 'sector_code', 'name', 'sector_name', 'red_count', 'total_count',
        'red_ratio', 'rps_10', 'rps_50', 'rps_120', 'rps_sum', 'chg_pct', 'close',
        'is_stage2', 'rank'}, str(sorted(it)))
    check('sector_code/name 镜像字段', it['sector_code'] == it['code']
          and it['sector_name'] == it['name'] == '量子科技')
    check('is_stage2 bool', it['is_stage2'] is True)


def test_strong_sectors():
    print('\n[5] snapshot_strong_sectors / get_strong_sectors')
    lp._cache.clear()
    r = lp.snapshot_strong_sectors('20261216')
    check('snapshot 写入条数=items 数', r['trade_date'] == '20261216' and r['written'] == 1
          and r['sectors'] == 1, str(r))
    check('cutoff = date - 90 天', r['cutoff'] == '20260917'
          and r['purged'] == 0, str(r))
    rows = db_module.query(
        "SELECT * FROM strong_sector_daily WHERE trade_date='20261216' ORDER BY rank")
    check('strong_sector_daily 已落库（1 行）', len(rows) == 1)
    check('落库行含 code/name/sector_code/sector_name/update_time',
          rows[0]['code'] == '880003' and rows[0]['sector_code'] == '880003'
          and rows[0]['name'] == '量子科技' and rows[0]['sector_name'] == '量子科技'
          and rows[0]['rank'] == 1 and rows[0]['update_time'], str(rows[0]))
    check('is_stage2 布尔存 0/1', rows[0]['is_stage2'] == 1)
    check('重复 snapshot 覆盖写（仍 1 行）',
          len(db_module.query(
              "SELECT * FROM strong_sector_daily WHERE trade_date='20261216'")) == 1)

    insert('strong_sector_daily', trade_date='20260101', sector_code='880999', rank=1)
    r = lp.snapshot_strong_sectors('20261216')
    check('清理 90 天前快照', r['purged'] == 1 and not db_module.query(
        "SELECT * FROM strong_sector_daily WHERE trade_date='20260101'"))

    lp._cache.clear()
    r = lp.get_strong_sectors({'trade_date': '20261216', 'limit': 20})
    check('get_strong_sectors success + 数据', r['success'] and r['trade_date'] == '20261216'
          and len(r['items']) == 1 and r['two_line_sectors'] == 2
          and r['total_sectors'] == 5, str(r.get('two_line_sectors')))
    check('rank_refs 最近交易日', r['rank_refs'] == {
        'prev': '20261215', '5d': '20261211', '10d': None}, str(r.get('rank_refs')))
    it = r['items'][0]
    check('item 含 rank_prev/rank_5d/rank_10d', {'rank', 'rank_prev', 'rank_5d', 'rank_10d'}
          <= set(it), str(sorted(it)))
    check('880003 rank_prev=None（20261215 无成分股日线快照为空）',
          it['rank_prev'] is None, str(it.get('rank_prev')))
    check('20261215 快照无数据不落库',
          len(db_module.query("SELECT * FROM strong_sector_daily WHERE trade_date='20261215'")) == 0)
    check('rank_5d 引用日期无数据 → None', it['rank_5d'] is None and it['rank_10d'] is None)
    ref = lp.get_sector_list({'end_date': '20261216', 'filter_mode': 'enabled'})
    check('sector list 与 strong 数据互不影响', ref['total'] == 6)

    # 缓存命中（修改内存数据后仍返回缓存）
    lp._cache['20261216:20'] = {'at': __import__('time').time(),
                                'data': {'trade_date': '20261216', 'items': [{'code': 'CACHED'}],
                                         'two_line_sectors': 0, 'total_sectors': 0,
                                         'rank_refs': {}, 'threshold': 87}}
    r = lp.get_strong_sectors({'trade_date': '20261216', 'limit': 20})
    check('300s 缓存命中', r['items'] == [{'code': 'CACHED'}])
    lp._cache.clear()

    r = lp.get_strong_sectors({'trade_date': '20261216', 'limit': 1})
    check('limit 切片', len(r['items']) == 1 and r['items'][0]['code'] == '880003')
    lp._cache.clear()
    r = lp.get_strong_sectors({'trade_date': '20261215', 'limit': 5})
    check('trade_date=20261215 只算当日', r['trade_date'] == '20261215'
          and r['two_line_sectors'] == 0)
    check('当日无两线红板块有成分股 → items 为空', r['items'] == [])
    lp._cache.clear()


def test_sector_detail():
    print('\n[6] get_sector_detail 板块详情（先锋/中军/后排）')
    # 先把 880001 在 20261216 的 pioneer 置空，走计算路径
    db_module.execute("UPDATE sector_daily SET pioneer=NULL, main_force=NULL, followers=NULL "
                      "WHERE stock_code='880001' AND trade_date='20261216'")
    r = lp.get_sector_detail('880001', {})
    check('结构', r['success'] and r['trade_date'] == '20261216'
          and r['sector_name'] == '板块A')
    check('pioneer 按 chg_50d 降序取 3',
          r['pioneer'] == ['平安银行(50日+20.0%, 今日+5.0%)',
                           '浦发银行(50日+10.0%, 今日-1.0%)'],
          str(r['pioneer']))
    # 000001 liutong=1e9*10/1e8=100亿; 600000=2e9*20/1e8=400亿 → 中军按流通市值前 10
    check('main_force 按流通市值取前 10 后再按 chg_50d 排序',
          r['main_force'] == ['平安银行(50日+20.0%, 今日+5.0%)',
                              '浦发银行(50日+10.0%, 今日-1.0%)'],
          str(r['main_force']))
    check('followers 流通市值升序前 20 再按当日涨幅取前 2',
          r['followers'] == ['平安银行(+5.0%)', '浦发银行(-1.0%)'], str(r['followers']))
    row = db_module.query(
        "SELECT pioneer, main_force, followers FROM sector_daily "
        "WHERE stock_code='880001' AND trade_date='20261216'")[0]
    check('写回 sector_daily（JSON 文本）', json.loads(row['pioneer']) == r['pioneer']
          and json.loads(row['main_force']) == r['main_force'])
    # 命中缓存
    db_module.execute("UPDATE sector_daily SET pioneer=?, main_force=?, followers=? "
                      "WHERE stock_code='880001' AND trade_date='20261216'",
                      [json.dumps(['缓存先锋']), json.dumps(['缓存中军']),
                       json.dumps(['缓存后排'])])
    r = lp.get_sector_detail('880001', {})
    check('缓存命中读取 JSON 列', r['pioneer'] == ['缓存先锋']
          and r['main_force'] == ['缓存中军'] and r['followers'] == ['缓存后排'], str(r))
    # 缺板块
    try:
        lp.get_sector_detail('999999', {})
        check('缺板块抛错', False)
    except ValueError as e:
        check('缺板块抛错', str(e) == '未找到该板块', str(e))
    # 空成分股
    r = lp.get_sector_detail('880004', {})
    check('空成分股返回空列表', r['pioneer'] == [] and r['main_force'] == []
          and r['followers'] == [])
    # 无日线成分股
    r = lp.get_sector_detail('880005', {})
    check('成分股无日线返回空列表', r['pioneer'] == [] and r['followers'] == [])
    # ST 排除（followers）：880007 成员 000003 ST美克(5亿) / 000002 万科A(250亿)
    r = lp.get_sector_detail('880007', {})
    check('pioneer 包含 ST（只有 followers 排除 ST）', len(r['pioneer']) == 2,
          str(r['pioneer']))
    check('followers 排除 ST 个股', all('ST' not in x for x in r['followers'])
          and len(r['followers']) == 1 and '万科A' in r['followers'][0], str(r['followers']))


def main():
    db_path = setup_db()
    print(f'测试库: {db_path}')
    test_stock_list()
    test_sector_list()
    test_sector_stocks()
    test_compute_all()
    test_strong_sectors()
    test_sector_detail()
    print(f'\n结果：{PASS} 通过 / {FAIL} 失败')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
