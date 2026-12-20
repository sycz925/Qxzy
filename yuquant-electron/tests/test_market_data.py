#!/usr/bin/env python3
"""行情数据 RPC 后端**真实桌面库**对拍验证（应用库只读）。

固定输入：stock 000001 / index 000001 / sector 880325 / ETF 510300，
区间 2025-07-01 ~ 2025-12-31；核对：
- build_daily_bars 停牌剔除 / vol×100 / vol_ma×100 / rps int / 升序
- aggregate_bars 开首收末、高低极值、量额累加、末日 RPS、均线重算
- indexDaily vol_ma5 滚动、volume=round(float)、chg_pct 映射
- sectorDaily vol→volume、change_pct 取 chg_pct
- stage2Status / quoteSnapshot 单批量 / search dedup / indices / sectors
- broadBaseMonitor 结构 + shares_yi/scale_yi/chg/inflow 口径
- broadBaseSync 真实抓取+落库（注入 mock 数据源，离线对拍 sync_missing 口径）

用 signal.alarm 做超时保护（macOS 无 timeout 命令）。
运行：resources/python/.venv/bin/python tests/test_market_data.py
"""
import json
import os
import signal
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))
import db as db_module
import market_data as md
import task_service

APP_DB = Path(os.path.expanduser(
    '~/Library/Application Support/yuquant-electron/yuquant-data/yuquant.db'))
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


def raw(sql, params=()):
    return db_module.query(sql, list(params))


def alarm_handler(signum, frame):
    raise TimeoutError('test_market_data 超时（signal.alarm）')


# ---------------------------------------------------------------------------
def test_stock_daily_day():
    print('\n[1] market:stockDaily 日线口径（stock，volume×100 / vol_ma×100 / rps int）')
    r = md.get_stock_daily({'code': '000001', 'start_date': '2025-07-01',
                            'end_date': '2025-07-31', 'limit': 5})
    check('success/code/period/total', r['success'] and r['code'] == '000001'
          and r['period'] == 'day' and r['total'] == 5, str(r.get('total')))
    bars = r['data']
    check('data 条数与升序日期', len(bars) == 5
          and [b['trade_date'] for b in bars] == sorted(b['trade_date'] for b in bars))
    check('DailyBar 字段集合与上游一致', set(bars[0]) == {
        'trade_date', 'open', 'high', 'low', 'close', 'volume', 'amount',
        'amplitude', 'change_pct', 'change', 'turnover', 'ma10', 'ma20',
        'ma50', 'ma120', 'vol_ma5', 'vol_ma10', 'vol_ma20', 'vol_ma50',
        'rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250'}, str(sorted(bars[0])))
    d = '20250725'
    source = raw('SELECT * FROM stock_daily WHERE stock_code=? AND trade_date=?',
                 ('000001', d))[0]
    bar = next(b for b in bars if b['trade_date'] == d)
    check('volume = vol×100（库内手→股）',
          bar['volume'] == int(source['vol'] * 100),
          f"{bar['volume']} vs {source['vol']}")
    check('vol_ma5 = round(库值×100,2)',
          bar['vol_ma5'] == round(source['vol_ma5'] * 100, 2),
          f"{bar['vol_ma5']} vs {source['vol_ma5']}")
    check('ma20 取库值', bar['ma20'] == source['ma20'])
    check('rps 转 int', all(isinstance(b[k], int) for b in bars
                            for k in ('rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250')))
    check('change_pct 取 chg_pct（change_pct 列全 NULL 的存储适配）',
          bar['change_pct'] == source['chg_pct'])
    check('日期语义：YYYY-MM-DD == YYYYMMDD',
          md.get_stock_daily({'code': '000001', 'start_date': '2025-07-01',
                              'end_date': '2025-07-31', 'limit': 5})['data'] == bars)


def test_stock_daily_week():
    print('\n[2] market:stockDaily 周线聚合（开首收末/高低极值/量额累加/末日 RPS）')
    r = md.get_stock_daily({'code': '000001', 'start_date': '2025-07-01',
                            'end_date': '2025-07-31', 'limit': 5, 'period': 'week'})
    check('period=week / total=5', r['period'] == 'week' and r['total'] == 5)
    bars = r['data']
    src = raw('SELECT * FROM stock_daily WHERE stock_code=? AND trade_date BETWEEN ? AND ? '
              'AND (vol > 0 OR volume > 0) ORDER BY trade_date ASC',
              ('000001', '20250701', '20250704'))
    week = bars[0]
    check('trade_date=末日 20250704', week['trade_date'] == '20250704')
    check('open=首日 / close=末日',
          week['open'] == src[0]['open'] and week['close'] == src[-1]['close'],
          f"{week['open']}/{week['close']}")
    check('high=max / low=min',
          week['high'] == max(float(x['high']) for x in src)
          and week['low'] == min(float(x['low']) for x in src))
    check('volume=sum(vol)×100',
          week['volume'] == int(sum(float(x['vol']) for x in src) * 100),
          str(week['volume']))
    check('amount=round(sum(amount),2)',
          week['amount'] == round(sum(float(x['amount']) for x in src), 2))
    check('RPS=末日日频值', week['rps_10'] == int(src[-1]['rps_10']))
    check('vol_ma5 不足 5 周为 None', week['vol_ma5'] is None)
    w2 = bars[1]
    check('次周 trade_date=20250711 / change_pct / amplitude 重算',
          w2['trade_date'] == '20250711' and w2['change_pct'] == 2.46
          and w2['amplitude'] == 5.78 and w2['change'] == 0.287,
          str((w2['trade_date'], w2['change_pct'], w2['amplitude'], w2['change'])))


def test_stock_daily_etf():
    print('\n[3] market:stockDaily type=etf（volume 不×100）')
    r = md.get_stock_daily({'code': '510300', 'type': 'etf',
                            'start_date': '2025-07-01', 'end_date': '2025-07-31',
                            'limit': 3})
    bar = r['data'][-1]
    src = raw('SELECT * FROM etf_daily WHERE stock_code=? AND trade_date=?',
              ('510300', bar['trade_date']))[0]
    # 上游 build_daily_bars：_normalize_volume 对 vol 一律 ×100，data_type 只影响均线系数
    check('ETF volume = vol×100（vol 存在时与 stock 一致）',
          bar['volume'] == int(src['vol'] * 100),
          f"{bar['volume']} vs {src['vol']}")
    check('ETF vol_ma5 = round(库值×100,2)（vol>0 → scale=100）',
          bar['vol_ma5'] == round(src['vol_ma5'] * 100, 2),
          f"{bar['vol_ma5']} vs {src['vol_ma5']}")
    check('ETF total == len(data) == 3', r['total'] == 3 and len(r['data']) == 3)


def test_index_daily():
    print('\n[4] market:indexDaily（volume=round / vol_ma5 滚动 / 无 total）')
    r = md.get_index_daily({'code': '000001', 'start_date': '2025-07-01',
                            'end_date': '2025-07-10', 'limit': 5})
    check('结构 success/code/period 且无 total',
          r['success'] and r['code'] == '000001' and r['period'] == 'day'
          and 'total' not in r)
    bars = r['data']
    check('data 5 根升序', len(bars) == 5
          and [b['trade_date'] for b in bars] == sorted(b['trade_date'] for b in bars))
    src = raw('SELECT * FROM index_daily WHERE stock_code=? AND trade_date=?',
              ('000001', '20250704'))[0]
    b0 = bars[0]
    check('volume=round(float(v))', b0['volume'] == int(round(float(src['volume']))))
    check('ma20/ma50 取库值', b0['ma20'] == src['ma20'] and b0['ma50'] == src['ma50'])
    check('change_pct 取 chg_pct', b0['change_pct'] == src['chg_pct'])
    check('vol_ma5 首根 None / 第 5 根滚动均值',
          bars[0]['vol_ma5'] is None
          and bars[4]['vol_ma5'] == round(sum(b['volume'] for b in bars[:5]) / 5, 2),
          str(bars[4]['vol_ma5']))
    check('DailyBar 无 ma200 字段', 'ma200' not in b0)


def test_sector_daily():
    print('\n[5] market:sectorDaily（vol→volume / chg_pct→change_pct / 无周期）')
    r = md.get_sector_daily({'code': '880325', 'start_date': '2025-07-01',
                             'end_date': '2025-07-10', 'limit': 3})
    check('success/code/total 且无 period', r['success'] and r['code'] == '880325'
          and r['total'] == 3 and 'period' not in r)
    items = r['data']
    src = raw('SELECT * FROM sector_daily WHERE stock_code=? AND trade_date=?',
              ('880325', '20250708'))[0]
    item = items[0]
    check('volume = vol（字段映射，仅 output）', item['volume'] == src['vol']
          and 'vol' not in item)
    check('change_pct = chg_pct', item['change_pct'] == src['chg_pct'])
    check('rps_* 取库值', item['rps_10'] == src['rps_10'])
    check('升序且长度等于 limit', len(items) == 3
          and items[0]['trade_date'] < items[-1]['trade_date'])


def test_stock_rps():
    print('\n[6] market:stockRps（date/trade_date 双键 + chg_Nd→chg_N 映射）')
    r = md.get_stock_rps({'code': '000001', 'start_date': '2025-07-01',
                          'end_date': '2025-07-31', 'limit': 2})
    check('success/code', r['success'] and r['code'] == '000001')
    data = r['data']
    check('limit=2 / date==trade_date', len(data) == 2
          and all(x['date'] == x['trade_date'] for x in data))
    check('rps_* 为 int', all(isinstance(x[k], int) for x in data
                              for k in ('rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250')))
    src = raw('SELECT * FROM stock_daily WHERE stock_code=? AND trade_date=?',
              ('000001', data[0]['trade_date']))[0]
    check('chg_20 映射 chg_20d（库内 chg_20 空壳）',
          data[0]['chg_20'] == src['chg_20d'],
          f"{data[0]['chg_20']} vs {src['chg_20d']}")
    check('chg_10 映射 chg_10d（库内无 chg_10 列）',
          data[0]['chg_10'] == src['chg_10d'])


def test_stage2_status():
    print('\n[7] market:stage2Status（按 kind 路由 + close>0 最新日）')
    for code, kind, table in [('000001', 'stock', 'stock_daily'),
                              ('510300', 'etf', 'etf_daily'),
                              ('880325', 'sector', 'sector_daily')]:
        r = md.get_stage2_status({'code': code, 'type': kind})
        row = raw(f'SELECT trade_date, is_stage2, stage2_detail FROM {table} '
                  'WHERE stock_code=? AND close>0 ORDER BY trade_date DESC LIMIT 1',
                  (code,))[0]
        check(f'{kind} {code} trade_date/is_stage2/detail 与库一致',
              r['success'] and r['type'] == kind
              and r['trade_date'] == row['trade_date']
              and r['is_stage2'] == row['is_stage2']
              and r['stage2_detail'] == row['stage2_detail'],
              str(r))
    r = md.get_stage2_status({'code': '999999', 'type': 'stock'})
    check('无数据 code → trade_date/is_stage2 均 None',
          r['trade_date'] is None and r['is_stage2'] is None)


def test_quote_snapshot():
    print('\n[8] market:quoteSnapshot（单标的扁平 + codes 批量）')
    one = md.get_quote_snapshot({'code': '000001', 'date': '2025-07-25'})
    check('单标的 close/prev_close/change_pct',
          one['close'] == 11.44 and one['prev_close'] == 11.44
          and one['change_pct'] == 0.0, str(one))
    check('单标的 name/volume/market_cap/date',
          one['name'] == '平安银行' and one['volume'] == 110826600.0
          and one['market_cap'] > 0 and one['date'] == '20250725', str(one))
    batch = md.get_quote_snapshot({'codes': [
        {'code': '000001', 'kind': 'stock'},
        {'code': '510300', 'kind': 'etf'}], 'date': '2025-07-25'})
    check('批量 data 双键且无 code/kind 内嵌',
          batch['success'] and set(batch['data']) == {'000001', '510300'}
          and 'code' not in batch['data']['000001']
          and 'kind' not in batch['data']['000001'])
    check('批量 ETF close>0', batch['data']['510300']['close'] > 0)


def test_indices_sectors_search():
    print('\n[9] indices / sectors / search / searchStocks（LIKE 子串 + dedupe）')
    all_idx = md.get_indices({'filter_mode': 'all'})['items']
    enabled = md.get_indices({'filter_mode': 'enabled'})['items']
    check('indices all 含 000300', any(x['code'] == '000300' for x in all_idx))
    check('indices enabled ⊆ all', len(enabled) <= len(all_idx)
          and all(x['code'] in {y['code'] for y in all_idx} for x in enabled))
    check('indices keyword 过滤', all('300' in (x['code'] + x['name'])
                                    for x in md.get_indices({'keyword': '300'})['items']))
    sec = md.get_sectors({'keyword': '半导体', 'limit': 3})['items']
    check('sectors keyword 命中 880608', any(x['code'] == '880608' for x in sec))

    s = md.get_search({'keyword': '000001', 'limit': 5})['data']
    check('search 代码命中 stocks 去重=1', len(s['stocks']) == 1
          and s['stocks'][0]['code'] == '000001', str(s['stocks']))
    check('search 代码命中 indices=1', len(s['indices']) == 1
          and s['indices'][0]['code'] == '000001')
    s2 = md.get_search({'keyword': '平安', 'limit': 5})['data']
    codes = [x['code'] for x in s2['stocks']]
    check('search 名称命中 stocks 含 000001/001359/601318',
          '000001' in codes and '601318' in codes, str(codes))
    check('search etfs 命中且无重复', len(s2['etfs']) == len({x['code'] for x in s2['etfs']}))
    ss = md.get_search_stocks({'keyword': '平安'})
    ss_codes = [x['code'] for x in ss['data']]
    check('searchStocks 平安 total=3 且去重',
          ss['total'] == 3 and ss_codes == list(dict.fromkeys(ss_codes)), str(ss_codes))
    check('searchStocks market 字段来自 basics',
          all(x['market'] in ('SZ', 'SH', 'BJ') for x in ss['data']))
    check('searchStocks 代码命中 total=1',
          md.get_search_stocks({'keyword': '000001'})['total'] == 1)
    # 拼音首字母（已安装 pypinyin，与上游 get_pinyin_initials 一致）
    check('pypinyin 已安装（恢复上游拼音搜索）',
          md._HAS_PYPINYIN is True and md._get_pinyin_initials('中国平安') == 'zgpa')
    py_ss = md.get_search_stocks({'keyword': 'zgpa'})
    check('拼音首字母 zgpa 命中平安银行/中国平安',
          py_ss['total'] >= 1 and any(x['code'] in ('000001', '601318')
                                      for x in py_ss['data']), str(py_ss))
    py_ss2 = md.get_search_stocks({'keyword': 'pa'})
    check('拼音子串 pa 命中含 pa 首字母的个股', py_ss2['total'] >= 1,
          str(py_ss2['data'][:3]))


def test_broad_base_monitor():
    print('\n[10] market:broadBaseMonitor（结构 + shares_yi/scale_yi/chg/inflow 口径）')
    m = md.get_broad_base_monitor({'start_date': '2025-07-01',
                                   'end_date': '2025-12-31'})
    codes = ['510300', '510500', '588000', '159915']
    check('四只宽基硬编码顺序', [x['code'] for x in m['codes']] == codes)
    check('series 时间轴=份额日期并集升序',
          len(m['series']) == 126
          and [p['trade_date'] for p in m['series']] == sorted(
              p['trade_date'] for p in m['series'])
          and m['series'][0]['trade_date'] == '20250701'
          and m['series'][-1]['trade_date'] == '20251231',
          f"len={len(m['series'])}")
    check('series 点含 shares/close/index 三字典',
          all(set(p) == {'trade_date', 'shares', 'close', 'index'} for p in m['series']))
    check('summary 4 项且字段齐全',
          len(m['summary']) == 4
          and all(all(k in s for k in ('shares_yi', 'scale_yi', 'benchmark_close',
                                       'benchmark_chg_20d', 'chg_1d', 'chg_5d',
                                       'chg_20d', 'chg_60d', 'inflow_1d', 'inflow_5d',
                                       'inflow_20d', 'inflow_60d')) for s in m['summary']))
    s0 = m['summary'][0]
    check('shares_yi = round(shares/1e8,2)',
          s0['shares_yi'] == round(s0['shares'] / 1e8, 2))
    check('scale_yi = round(shares×close/1e8,2)',
          s0['scale_yi'] == round(s0['shares'] * s0['close'] / 1e8, 2))
    shares = [p['shares'].get('510300') for p in m['series']]
    check('chg_5d = _pct_change(shares,5)',
          s0['chg_5d'] == md._pct_change(shares, 5))
    check('inflow_20d = _inflow_yi(shares,closes,20)',
          s0['inflow_20d'] == md._inflow_yi(
              shares, [p['close'].get('510300') for p in m['series']], 20))
    bench = [p['index'].get('000300') for p in m['series']]
    check('benchmark_chg_20d = _pct_change(bench,20)',
          s0['benchmark_chg_20d'] == md._pct_change(bench, 20))
    check('change_windows/index_code/updated_at',
          m['change_windows'] == [1, 5, 20, 60]
          and m['index_code'] == '000300' and bool(m['updated_at']))
    check('start/end 回显', m['start_date'] == '20250701' and m['end_date'] == '20251231')


def test_broad_base_sync_with_source():
    print('\n[11] market:broadBaseSync（真实抓取+落库，注入 mock 数据源）')
    old_path = db_module._db_path
    with tempfile.TemporaryDirectory(prefix='yuquant_market_test_') as td:
        target = os.path.join(td, 'test.db')
        conn = sqlite3.connect(target)
        conn.executescript('''
            CREATE TABLE sync_tasks (task_id TEXT PRIMARY KEY, name TEXT, status TEXT,
              steps TEXT, created_at TEXT, updated_at TEXT, current_step INTEGER,
              total_count INTEGER, completed_count INTEGER, failed_count INTEGER,
              skipped_count INTEGER, current_stock_name TEXT, message TEXT, error TEXT);
            CREATE TABLE index_daily (stock_code TEXT, trade_date TEXT, close REAL);
            CREATE TABLE etf_share_daily (code TEXT, trade_date TEXT, shares REAL,
              exchange TEXT, name TEXT, source TEXT, update_time TEXT,
              PRIMARY KEY(code, trade_date));
        ''')
        for i, d in enumerate(('20250701', '20250702', '20250703')):
            conn.execute('INSERT INTO index_daily VALUES (?,?,?)',
                         ('000300', d, 4000.0 + i))
        conn.commit()
        conn.close()
        db_module._db_path = target
        db_module._local.conn = None

        # mock 数据源：沪市按日给 3 只，深市按区间给创业板（口径照上游）
        sse_calls = []
        szse_calls = []

        def mock_sse(date_str, codes):
            sse_calls.append((date_str, list(codes)))
            return {c: 1000000.0 + i for i, c in enumerate(codes)}

        def mock_szse(code, start, end):
            szse_calls.append((code, start, end))
            return {'20250701': 500000.0, '20250702': 501000.0,
                    '20250703': 502000.0}

        try:
            # 直接测核心 sync_shares_missing（同步执行，避免后台线程时序）
            result = md.sync_shares_missing('20250701', '20250703',
                                            fetch_sse=mock_sse, fetch_szse=mock_szse)
            check('交易日识别为 3 天（沪深300日历）', result['trading_dates'] == 3)
            check('写入条数 = 沪市3日×3只 + 深市3日 = 12',
                  result['written'] == 12, str(result))
            check('沪市按日请求 3 次，每次覆盖 3 只沪市 ETF',
                  len(sse_calls) == 3 and all(len(c) == 3 for _, c in sse_calls))
            check('深市按代码区间请求', len(szse_calls) == 1
                  and szse_calls[0][0] == '159915')
            rows = db_module.query('SELECT code, trade_date, shares, exchange, source '
                                   'FROM etf_share_daily ORDER BY code, trade_date')
            check('落库 12 行、字段完整（exchange/source 非空）',
                  len(rows) == 12 and all(r['exchange'] and r['source'] for r in rows))
            sh_row = [r for r in rows if r['code'] == '510300' and r['trade_date'] == '20250701']
            check('沪市份额换算口径（1000000.0 份，source=sse）',
                  len(sh_row) == 1 and abs(sh_row[0]['shares'] - 1000000.0) < 1e-6
                  and sh_row[0]['source'] == 'sse')
            sz_row = [r for r in rows if r['code'] == '159915' and r['trade_date'] == '20250702']
            check('深市份额（501000.0 份，source=szse）',
                  len(sz_row) == 1 and abs(sz_row[0]['shares'] - 501000.0) < 1e-6
                  and sz_row[0]['source'] == 'szse')
            # 幂等：再次同步应跳过已补齐的日期，不再写入
            result2 = md.sync_shares_missing('20250701', '20250703',
                                             fetch_sse=mock_sse, fetch_szse=mock_szse)
            check('二次同步幂等（0 写入，断点续跑）', result2['written'] == 0,
                  str(result2))
            # 任务入口：monkeypatch 数据源为 mock，避免联网；验证真实任务流程
            class _MockSource:
                BROAD_BASE_CODES = md._share_source.BROAD_BASE_CODES
                fetch_sse_shares = staticmethod(mock_sse)
                fetch_szse_shares = staticmethod(mock_szse)

            original_source = md._share_source
            md._share_source = _MockSource
            r = md.get_broad_base_sync({'start_date': '2025-07-01',
                                        'end_date': '2025-07-03'})
            check('返回 task_id/日期/启动消息',
                  r['success'] and bool(r['task_id'])
                  and r['start_date'] == '20250701' and r['end_date'] == '20250703')
            status = {}
            for _ in range(60):
                status = task_service.get_status(r['task_id'])
                if status['status'] in ('completed', 'failed'):
                    break
                time.sleep(0.05)
            check('后台任务 completed（真实数据源已就绪）',
                  status.get('status') == 'completed', str(status))
            check('szse/sse 两步均 completed',
                  len(status.get('steps') or []) == 2
                  and all(s['status'] == 'completed' for s in status['steps']))
            md._share_source = original_source
        finally:
            md._share_source = original_source if 'original_source' in dir() else md._share_source
            db_module._db_path = old_path
            db_module._local.conn = None


def open_app_db_readonly():
    """只读打开真实应用库并注入 db 模块；沙箱下不可读则返回 None 让本验证跳过。

    关键：使用 mode=ro，绝不触发 init_db 的写库迁移。
    """
    if not APP_DB.exists():
        return None
    try:
        conn = sqlite3.connect(f'file:{APP_DB}?mode=ro', uri=True, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute('SELECT 1 FROM sqlite_master LIMIT 1').fetchone()
    except sqlite3.Error:
        return None
    db_module._db_path = str(APP_DB)
    db_module._local.conn = conn
    return conn


def main():
    if open_app_db_readonly() is None:
        print('⚠️ 应用库不可读（不存在或沙箱限制），跳过真实库验证')
        return 0
    signal.signal(signal.SIGALRM, alarm_handler)
    signal.alarm(90)
    try:
        test_stock_daily_day()
        test_stock_daily_week()
        test_stock_daily_etf()
        test_index_daily()
        test_sector_daily()
        test_stock_rps()
        test_stage2_status()
        test_quote_snapshot()
        test_indices_sectors_search()
        test_broad_base_monitor()
        test_broad_base_sync_with_source()
    finally:
        signal.alarm(0)
    print(f'\n结果：{PASS} 通过 / {FAIL} 失败')
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
