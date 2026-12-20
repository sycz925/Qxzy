#!/usr/bin/env python3
"""ETF 列表查询（照搬 YuQuant tag 1.0.0 app/server/api/etf.py::get_etf_list 语义）。

- keyword：代码/名称模糊（大小写不敏感）
- rps_red：one/two/three → 统计 rps_10/rps_50/rps_120 中 >87 的个数 >=1/2/3
  （注意：上游 ETF 只用这 3 个周期，不是个股的 5 周期）
- min_amount：成交额下限（单位亿元，amount 单位为元）
- start_date/end_date：区间模式 → end_date 对齐到 <= 的最大交易日；
  range_chg_pct = 区间起点收盘 → 终点收盘涨跌幅；start==end 不算区间（按日显示）。
- sort_by：白名单排序；无 sort_by 不排序（保持 ETF 代码顺序）
返回字段 1:1 对齐上游 EtfListItem。
"""
from typing import Any, Dict, List

import db as db_module

SORTABLE = (
    'change_pct', 'range_chg_pct', 'chg_5d', 'chg_10d', 'chg_20d', 'chg_50d',
    'chg_120d', 'close', 'amount', 'rps_10', 'rps_50', 'rps_120',
)
RPS_RED_THRESHOLD = 87
RPS_FIELDS = ('rps_10', 'rps_50', 'rps_120')


def _norm_date(d):
    s = str(d or '').strip()
    for fmt in ('%Y%m%d', '%Y-%m-%d', '%Y/%m/%d'):
        try:
            from datetime import datetime
            return datetime.strptime(s, fmt).strftime('%Y%m%d')
        except ValueError:
            continue
    return s


def _latest_trade_date() -> str:
    r = db_module.query('SELECT MAX(trade_date) AS d FROM etf_daily WHERE close>0')
    return r[0]['d'] if r and r[0]['d'] else ''


def _trade_date_leq(d: str) -> str:
    r = db_module.query('SELECT MAX(trade_date) AS d FROM etf_daily WHERE trade_date<=?', (d,))
    return r[0]['d'] if r and r[0]['d'] else ''


def get_etf_list(params: Dict = None) -> Dict:
    p = params or {}
    keyword = (p.get('keyword') or '').strip()
    rps_red = p.get('rps_red') or ''
    stage2 = p.get('stage2') or ''
    min_amount = p.get('min_amount')
    start_date = _norm_date(p.get('start_date'))
    end_date = _norm_date(p.get('end_date'))
    sort_by = p.get('sort_by') or ''
    sort_order = p.get('sort_order') or 'desc'

    # ETF 基础列表（代码/名称），对应上游 dm.get_etf_list()
    basics = db_module.query('SELECT code, name FROM etf_basics ORDER BY code')
    if keyword:
        kw = f'%{keyword.lower()}%'
        basics = [b for b in basics
                  if kw.strip('%') in str(b['code']).lower()
                  or kw.strip('%') in str(b['name'] or '').lower()]

    # 终点对齐到 <= end_date 的实际交易日
    as_of = _trade_date_leq(end_date) if end_date else _latest_trade_date()
    # 起点（区间模式）
    single_day = bool(start_date and end_date and start_date == end_date)
    range_start = ''
    if start_date and end_date and not single_day:
        range_start = _trade_date_leq(start_date)
        if range_start and as_of and range_start > as_of:
            range_start = as_of

    # 终点行情（一次性批量取），缺的逐只回查
    quotes = {}
    if as_of:
        for r in db_module.query(
                'SELECT * FROM etf_daily WHERE trade_date=?', (as_of,)):
            quotes[r['stock_code']] = r

    items = []
    for b in basics:
        code, name = b['code'], b['name']
        latest = quotes.get(code)
        if not latest:
            rr = db_module.query(
                'SELECT * FROM etf_daily WHERE stock_code=? AND trade_date<=? '
                'ORDER BY trade_date DESC LIMIT 1', (code, as_of))
            latest = rr[0] if rr else None
        item = {
            'code': code, 'name': name,
            'close': latest.get('close') if latest else None,
            'change_pct': latest.get('chg_pct') if latest else None,
            'chg_5d': latest.get('chg_5d') if latest else None,
            'chg_10d': latest.get('chg_10d') if latest else None,
            'chg_20d': latest.get('chg_20d') if latest else None,
            'chg_50d': latest.get('chg_50d') if latest else None,
            'chg_120d': latest.get('chg_120d') if latest else None,
            'amount': latest.get('amount') if latest else None,
            'trade_date': latest.get('trade_date') if latest else None,
            'rps_10': latest.get('rps_10') if latest else None,
            'rps_50': latest.get('rps_50') if latest else None,
            'rps_120': latest.get('rps_120') if latest else None,
            'is_stage2': bool(latest.get('is_stage2')) if latest and latest.get('is_stage2') is not None else None,
            'range_chg_pct': None,
        }
        items.append(item)

    # RPS 红筛选（3 周期）
    if rps_red in ('one', 'two', 'three'):
        need = {'one': 1, 'two': 2, 'three': 3}[rps_red]
        kept = []
        for it in items:
            vals = [it[f] for f in RPS_FIELDS if it.get(f) is not None]
            red = sum(1 for v in vals if v > RPS_RED_THRESHOLD)
            if red >= need:
                kept.append(it)
        items = kept

    # 二阶段筛选（「否」= 非二阶段，含未计算的新 ETF）——照上游 etf.py:126-131
    if stage2 in ('yes', 'no'):
        if stage2 == 'yes':
            items = [it for it in items if it.get('is_stage2') is True]
        else:
            items = [it for it in items if it.get('is_stage2') is not True]

    # 成交额筛选（亿元 → 元）
    if min_amount is not None and float(min_amount) > 0:
        threshold = float(min_amount) * 1e8
        items = [it for it in items
                 if it.get('amount') is not None and it['amount'] > threshold]

    # 区间涨幅：起点收盘 → 终点收盘
    if range_start and as_of:
        start_closes = {}
        for r in db_module.query(
                'SELECT stock_code, close FROM etf_daily WHERE trade_date=?', (range_start,)):
            start_closes[r['stock_code']] = r['close']
        for it in items:
            c0 = start_closes.get(it['code'])
            c1 = it.get('close')
            if c0 and c1:
                it['range_chg_pct'] = round((c1 - c0) / c0 * 100, 2)
            else:
                it['range_chg_pct'] = None

    # 排序：白名单，无 sort_by 则不排序（保持代码顺序）
    if sort_by in SORTABLE:
        reverse = sort_order != 'asc'
        items.sort(key=lambda x: (x.get(sort_by) or 0), reverse=reverse)

    return {
        'total': len(items), 'data': items,
        'start_date': range_start or None, 'end_date': as_of or None,
        'single_day': single_day,
    }
