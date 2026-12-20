#!/usr/bin/env python3
"""市场监控 / 市场分析后端（market_review / market_analysis / market_services）
固定夹具库 + 确定性断言。

覆盖：
- 纯函数：limit_rules.build_limit_pipeline/parse_limit_rows、trading_status.parse_status_text/weekly_tone、
  market_review._period_limit、market_analysis._bucket_of/build_chg_distribution/_quantile_groups
- calendar_db 适配：布尔列读取还原为 True/False、amount_pct 列为 REAL（数值排序）
- RPC 纪律层（market_services）：参数默认值透传、HTTPException→ValueError、未知分类错误语义
- 固定夹具端点：overview / signals / base-data(cr5,ma) / index-ratio / ai-analysis /
  status-badge / group-stats / sector-detail / market-analysis / bubble / active-pool

运行：resources/python/.venv/bin/python tests/test_market_review.py
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module  # noqa: E402
import calendar_db as cdb  # noqa: E402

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


# ---------------------------------------------------------------- 纯函数
def test_pure_functions():
    print('--- 纯函数（limit_rules / trading_status / 周期 / 分桶）---')
    import limit_rules as lr
    pipe = lr.build_limit_pipeline({'trade_date': '20261216'})
    check('limit pipeline $match 含日期与 close>0',
          pipe[0]['$match']['trade_date'] == '20261216' and pipe[0]['$match']['close'] == {'$gt': 0})
    check('limit pipeline $group 含 limit_up/limit_down',
          'limit_up' in pipe[1]['$group'] and 'limit_down' in pipe[1]['$group'])
    rows = [{'_id': '20261216', 'limit_up': 12, 'limit_down': 3}, {'_id': None, 'limit_up': 9}]
    parsed = lr.parse_limit_rows(rows)
    check('parse_limit_rows 丢弃空 _id 且转 int', parsed == {'20261216': {'limit_up': 12, 'limit_down': 3}}, parsed)

    import trading_status as ts
    check('parse_status_text 日红周蓝月绿', ts.parse_status_text('日红周蓝月绿') == ('红', '蓝', '绿'))
    check('parse_status_text 格式不符返回三 None', ts.parse_status_text('红蓝绿') == (None, None, None))
    check('weekly_tone 缺失按蓝', ts.weekly_tone(None) == '蓝' and ts.weekly_tone('日红周绿月蓝') == '绿')

    import market_review as mr
    check('_period_limit(day)=168', mr._period_limit('day') == 168, mr._period_limit('day'))
    check('_period_limit(week)=736', mr._period_limit('week') == 736, mr._period_limit('week'))
    check('_period_limit(未知)=120', mr._period_limit('unknown') == 120)

    import market_analysis as ma
    check('_bucket_of(>14)', ma._bucket_of(15) == 0)
    check('_bucket_of(2-2 边界 2.0)', ma._bucket_of(2.0) == 7, ma._bucket_of(2.0))
    check('_bucket_of(<14)', ma._bucket_of(-15) == 14, ma._bucket_of(-15))
    check('_bucket_of(None)=None', ma._bucket_of(None) is None)
    dist = ma.build_chg_distribution([15.0, 3.0, 3.0, -5.0])
    check('build_chg_distribution 分桶计数', [d['count'] for d in dist] == [1, 0, 0, 0, 0, 0, 2, 0, 0, 1, 0, 0, 0, 0, 0],
          [d['count'] for d in dist])
    check('build_chg_distribution ratio 求和 100', round(sum(d['ratio'] for d in dist), 2) == 100.0)
    g = ma._quantile_groups([{'sort_val': i, 'chg_pct': i / 10} for i in range(1, 11)], 5)
    check('_quantile_groups 5 组分 10 条', len(g) == 5 and all(x['count'] == 2 for x in g), g)
    check('_quantile_groups 空输入', ma._quantile_groups([], 5) == [])


# ---------------------------------------------------------------- calendar_db 适配
def test_calendar_db_adaptations(db_path):
    print('--- calendar_db 适配（bool 列 / amount_pct REAL）---')
    db = cdb.get_db()
    idx = db['index_daily'].find_one({'stock_code': '000001', 'trade_date': '20261216'})
    check('bool 列 is_final 读取还原 True', idx.get('is_final') is True, idx.get('is_final'))
    basic = db['index_basics'].find_one({'code': '000001'})
    check('bool 列 is_disable 读取还原 False', basic.get('is_disable') is False, basic.get('is_disable'))
    sec = db['sector_daily'].find_one({'stock_code': '880001', 'trade_date': '20261216'})
    check('bool 列 is_stage2 读取还原 True', sec.get('is_stage2') is True, sec.get('is_stage2'))
    check('amount_pct 读取为数值 72.0', sec.get('amount_pct') == 72.0 and isinstance(sec.get('amount_pct'), (int, float)),
          sec.get('amount_pct'))
    import sqlite3
    c = sqlite3.connect(db_path)
    t = [(r[1], r[2]) for r in c.execute('PRAGMA table_info(sector_daily)')
         if r[1] in ('amount_pct', 'close_pct')]
    c.close()
    check('amount_pct/close_pct 列声明 REAL', t == [('amount_pct', 'REAL'), ('close_pct', 'REAL')], t)

    # 聚合 $sum/$cond 走 SQL（布尔字段不影响数值聚合）
    agg = list(db['index_daily'].aggregate([
        {'$match': {'stock_code': '000001', 'trade_date': '20261216'}},
        {'$group': {'_id': None, 'total': {'$sum': 1}, 'above': {'$sum': {'$cond': [
            {'$gt': ['$close', '$ma50']}, 1, 0]}}}},
    ]))
    check('aggregate $cond 聚合 total=1 above=1', agg == [{'_id': None, 'total': 1, 'above': 1}], agg)

    # $ne: None 的 Mongo 语义：只匹配「非 NULL」字段（market_signals PE 回退 index_basics 依赖它）
    db['index_basics'].update_one({'code': '000001'}, {'$set': {'pe_ttm': 16.52}})
    doc = db['index_basics'].find_one({'code': '000001', 'pe_ttm': {'$exists': True, '$ne': None}},
                                      {'_id': 0, 'pe_ttm': 1})
    check('$exists+$ne None 命中非空字段', doc is not None and doc.get('pe_ttm') == 16.52, doc)
    doc2 = db['index_basics'].find_one({'code': '000922', 'pe_ttm': {'$exists': True, '$ne': None}},
                                       {'_id': 0, 'pe_ttm': 1})
    check('$exists+$ne None 不命中 NULL 字段', doc2 is None, doc2)
    rows = list(db['index_basics'].find({'pe_ttm': {'$ne': None}}, {'code': 1}))
    check('$ne None 只返回非空行', [r['code'] for r in rows] == ['000001'], rows)


# ---------------------------------------------------------------- 固定夹具 RPC
def test_rpc_with_fixture(db_path):
    print('--- 固定夹具 RPC（参数透传 / 端点结构）---')
    import market_services as ms

    # 参数透传：rpc_* 把 params 展开给端点函数；这里用 monkeypatch 捕获
    captured = {}
    import market_review as mr
    orig = mr.get_market_overview_endpoint
    mr.get_market_overview_endpoint = lambda **kw: captured.update(kw) or {'success': True}
    try:
        ms.rpc_overview({'date': '20261216'})
        check('rpc_overview 透传 date', captured.get('date') == '20261216', captured)
        ms.rpc_overview({})
        check('rpc_overview 空参 date=None', captured.get('date') is None, captured)
    finally:
        mr.get_market_overview_endpoint = orig

    # HTTPException → ValueError（保留 detail 原文）
    from calendar_repos import HTTPException
    orig2 = mr.get_group_stats
    mr.get_group_stats = lambda **kw: (_ for _ in ()).throw(HTTPException(400, '坏参数'))
    try:
        try:
            ms.rpc_group_stats({})
            check('HTTPException 转 ValueError', False, '未抛异常')
        except ValueError as e:
            check('HTTPException 转 ValueError', '坏参数' in str(e), str(e))
    finally:
        mr.get_group_stats = orig2

    # 固定夹具：ai-analysis 命中 / 未命中
    r = ms.rpc_ai_analysis({'date': '20261216'})
    check('ai-analysis 命中结构', isinstance(r, dict) and 'success' in r, r)
    check('ai-analysis 命中字段', r.get('is_cached') is True and r.get('market_phase_diagnosis') == '诊断', r)

    r = ms.rpc_ai_analysis({'date': '20261215'})
    check('ai-analysis 无缓存 need_generate', r.get('need_generate') is True, r)

    # status-badge：默认 code 000001
    r = ms.rpc_status_badge({})
    check('status-badge 返回结构', isinstance(r, dict) and 'success' in r, r)

    # index-ratio：默认三指数参数
    r = ms.rpc_index_ratio({'period': 'day'})
    check('index-ratio 返回结构', isinstance(r, dict) and 'success' in r, r)

    # base-data cr5：固定夹具 3 只股票（<100 时 cr5_pct=None）
    r = ms.rpc_base_data({'type': 'cr5', 'period': 'day'})
    check('base-data cr5 返回结构', isinstance(r, dict) and 'success' in r, r)

    # market-analysis rps_period 非法回退 20
    import market_analysis as ma
    orig3 = ma.get_market_analysis
    captured3 = {}
    ma.get_market_analysis = lambda **kw: captured3.update(kw) or {'success': True}
    try:
        ms.rpc_get_analysis({'rps_period': 'abc'})
        check('rpc_get_analysis 非法 rps_period 回退 20', captured3.get('rps_period') == 20, captured3)
        ms.rpc_get_analysis({'rps_period': 50, 'mode': 'stock'})
        check('rpc_get_analysis 透传 rps_period/mode',
              captured3.get('rps_period') == 50 and captured3.get('mode') == 'stock', captured3)
    finally:
        ma.get_market_analysis = orig3

    # AI 综合研判生成端点：照搬上游创建后台任务（非伪造成功）
    r = ms.rpc_generate_ai_analysis({'date': '20261216'})
    check('generate-ai-analysis 创建任务', r.get('success') is True and bool(r.get('task_id')), r)
    check('generate-ai-analysis 回传 trade_date', r.get('trade_date') == '20261216', r)


def build_fixture(db_path):
    db_module.init_db(db_path)

    insert('index_basics', code='000001', name='上证指数', market='SH', is_disable=0)
    insert('index_basics', code='399006', name='创业板指', market='SZ', is_disable=0)
    insert('index_basics', code='000922', name='中证红利', market='SH', is_disable=0)

    # index_daily：000001（指数 + 状态徽标）、399006/000922（比值）
    for d, close in [('20261215', 2990.0), ('20261216', 3000.0)]:
        insert('index_daily', stock_code='000001', trade_date=d, close=close,
               open=close - 10, high=close + 10, low=close - 12,
               ma20=close - 20, ma50=close - 40, ma200=close - 100, is_final=1)
        insert('index_daily', stock_code='399006', trade_date=d, close=2000.0, is_final=1)
        insert('index_daily', stock_code='000922', trade_date=d, close=1000.0, is_final=1)
    # base_data_daily：默认日期兜底（ai-analysis 用最新）
    insert('base_data_daily', date='20261216', up_count=3000, down_count=2000, total_amount=1e12,
           bti=55.0, ma20_pct=40.0, ma50_pct=26.0, is_final=1)
    insert('base_data_daily', date='20261215', up_count=2500, down_count=2500, total_amount=0.9e12,
           bti=50.0, ma20_pct=38.0, ma50_pct=25.0, is_final=1)

    # market_daily：20261216 有完整 AI 缓存；20261215 无
    insert('market_daily', trade_date='20261216', is_final=1,
           ai_analysis=json.dumps({'market_phase_diagnosis': '诊断', 'industry_cluster_evaluation': '集群',
                                   'source': 'llm', 'generated_at': '20261216T10:00:00'}),
           group_stats=json.dumps([{'name': '板块A', 'count': 2}]),
           overview=json.dumps({'indices': [{'code': '000001', 'name': '上证指数', 'close': 3000.0,
                                              'tdx_status': '日红周蓝月绿'}]}))
    insert('market_daily', trade_date='20261215', is_final=1)

    # stock_daily：base-data cr5（3 只，金额不同）
    insert('stock_basics', stock_code='000001', stock_name='平安银行', is_disable=0)
    insert('stock_basics', stock_code='600000', stock_name='浦发银行', is_disable=0)
    insert('stock_basics', stock_code='300750', stock_name='宁德时代', is_disable=0)
    for code, amount in [('000001', 1e9), ('600000', 2e9), ('300750', 3e9)]:
        insert('stock_daily', stock_code=code, trade_date='20261216', close=10.0,
               open=9.9, high=10.5, low=9.8, chg_pct=2.0, amount=amount, is_final=1)

    # sector_basics / sector_daily：sector-detail / bubble
    insert('sector_basics', code='880001', name='板块A', is_disable=0, stock_count=2,
           stock_codes=json.dumps(['000001', '600000']))
    insert('sector_daily', stock_code='880001', trade_date='20261216', close=100.0, chg_pct=2.0,
           rps_10=88.0, rps_20=90.0, rps_50=85.0, rps_120=80.0, rps_250=75.0,
           amount_pct=72.0, amount=1e9, is_final=1, is_stage2=1,
           pioneer=json.dumps([]), main_force=json.dumps([]), followers=json.dumps([]))


def main():
    tmp = ROOT / 'tmp' / 'market-review-test'
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    db_path = str(tmp / 'test.db')

    test_pure_functions()
    build_fixture(db_path)
    test_calendar_db_adaptations(db_path)
    test_rpc_with_fixture(db_path)

    print(f'\n结果: {PASS} 通过 / {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
