#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""股票列表 / 板块列表 / 强势板块 / 板块成分股 / 板块详情 RPC

严格照搬上游 YuQuant tag 1.0.0 / commit 4625565 的实际代码口径：
- app/server/factories/stock_factory.py : get_stock_list_with_quotes
- app/server/factories/sector_factory.py : get_sector_list
- app/server/services/strong_sector_service.py : _compute_all / snapshot_strong_sectors /
  _recent_trade_dates / _ensure_snapshot / get_strong_sectors
- app/server/api/factors.py : get_sector_stocks
- app/server/api/market_review.py : get_sector_detail
- app/server/repositories/{stock,sector,strong_sector,calendar}_repository.py

MongoDB → SQLite 的唯一适配点：Repository 的 find/sort/limit 改写为等价 SQL；
字段名、返回结构、排序（None 值始终末尾）、阈值（RPS > 87）、分页、空值语义一律不变。
日期语义：trade_date 为定宽 8 位 YYYYMMDD 字符串，SQL 直接字符串比较。
sector_basics.stock_codes / sector_daily.pioneer|main_force|followers 在桌面为 JSON 文本，
读写时按上游 list 语义转换（已登记 schema-mapping.md）。
"""

import json
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import db as db_module

logger = logging.getLogger(__name__)

# 上游 strong_sector_service.py 常量
RPS_RED_THRESHOLD = 87
RPS_RED_LEVELS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5}
RPS_PERIOD_FIELDS = ('rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250')
SECTOR_RPS_FIELDS = ('rps_10', 'rps_50', 'rps_120')
STOCK_RPS_FIELDS = ('rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250')
TWO_LINE_MIN = 2
SNAPSHOT_KEEP_DAYS = 90
_CACHE_TTL_SECONDS = 300
_cache: Dict[str, Any] = {}


# 上游 pypinyin 依赖（桌面 venv 已安装；缺失时降级为空串，不伪造拼音结果）
try:
    from pypinyin import lazy_pinyin, Style
    _HAS_PYPINYIN = True
except ImportError:  # pragma: no cover - 取决于运行环境
    lazy_pinyin = None
    Style = None
    _HAS_PYPINYIN = False


# ===========================================================================
# 通用工具（与 market_data.py 同一套语义）
# ===========================================================================
def _norm_date(value: Any) -> str:
    """照搬上游 app/data/db.py::_norm_date：三种格式 → 定宽 YYYYMMDD。"""
    text = str(value).strip()
    for fmt in ('%Y%m%d', '%Y-%m-%d', '%Y/%m/%d'):
        try:
            return datetime.strptime(text, fmt).strftime('%Y%m%d')
        except ValueError:
            continue
    raise ValueError(f'无法识别的日期格式: {value!r}')


def _normalize_trade_date(value: Any) -> Optional[str]:
    """照搬上游 app/data/db.py::normalize_trade_date（None/空串返回 None）。"""
    if value is None or str(value).strip() == '':
        return None
    return _norm_date(value)


def _b(value: Any) -> Optional[bool]:
    """SQLite 0/1(NULL) → Mongo bool/None 语义。"""
    if value is None:
        return None
    return bool(value)


def _f(value: Any) -> Optional[float]:
    if value is None or value == '':
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _decode_list(value: Any) -> List:
    """sector_basics.stock_codes / sector_daily pioneers 桌面存 JSON 文本（上游为 list）。"""
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []
    return []


def _maybe_json(value: Any) -> Any:
    """stage2_detail 桌面存 JSON 文本；上游为 dict/None。"""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return value
    return value


def _pinyin(name: str) -> str:
    """照搬上游 get_pinyin：拼音首字母小写；pypinyin 缺失时返回空串。"""
    if not _HAS_PYPINYIN or not name:
        return ''
    try:
        return ''.join(lazy_pinyin(name, style=Style.FIRST_LETTER)).lower()
    except Exception:
        return ''


def _in(values: List[str]) -> str:
    return ','.join('?' * len(values))


# ===========================================================================
# Repository 等价查询（stock_repository / sector_repository / status / strong）
# ===========================================================================
def _stock_trade_date_leq(codes: Optional[List[str]], date: Optional[str]) -> Optional[str]:
    """StockRepository.get_trade_date_leq：close>0，可按 codes[:1] 探测。"""
    where = ['close > 0']
    args: List[Any] = []
    if date is not None:
        where.append('trade_date <= ?')
        args.append(date)
    if codes:
        where.append('stock_code = ?')
        args.append(codes[0])
    rows = db_module.query(
        'SELECT trade_date FROM stock_daily WHERE ' + ' AND '.join(where) +
        ' ORDER BY trade_date DESC LIMIT 1', args)
    return rows[0]['trade_date'] if rows else None


def _stock_latest_trade_date(codes: Optional[List[str]] = None) -> Optional[str]:
    """StockRepository.get_latest_trade_date：close>0，可按 codes[:1] 探测。"""
    return _stock_trade_date_leq(codes, None)


def _stock_status_map(trade_date: Optional[str]) -> Dict[str, Dict[str, Any]]:
    """StockStatusRepository.get_map(kind='stock')：当日各股 day/week/month/tdx_status。"""
    date = trade_date
    if not date:
        rows = db_module.query(
            "SELECT trade_date FROM stock_status_daily WHERE type = 'stock' "
            'ORDER BY trade_date DESC LIMIT 1')
        date = rows[0]['trade_date'] if rows else None
    if not date:
        return {}
    rows = db_module.query(
        "SELECT code, day, week, month, tdx_status FROM stock_status_daily "
        "WHERE type = 'stock' AND trade_date = ?", [date])
    return {r['code']: r for r in rows}


def _sector_trade_date_leq(date: Optional[str]) -> Optional[str]:
    """SectorRepository.get_trade_date_leq：close>0，trade_date<=date。"""
    where = ['close > 0']
    args: List[Any] = []
    if date is not None:
        where.append('trade_date <= ?')
        args.append(date)
    rows = db_module.query(
        'SELECT trade_date FROM sector_daily WHERE ' + ' AND '.join(where) +
        ' ORDER BY trade_date DESC LIMIT 1', args)
    return rows[0]['trade_date'] if rows else None


def _sector_latest_trade_date() -> Optional[str]:
    return _sector_trade_date_leq(None)


# ===========================================================================
# 1. 股票列表（上游 factorApi.getStocks → GET /api/factors/stocks）
# ===========================================================================
def get_stock_list(params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    p = params or {}
    page = p.get('page')
    page_size = int(p.get('page_size') or 50)
    keyword = p.get('keyword')
    filter_mode = p.get('filter_mode', 'enabled')
    sort_by = p.get('sort_by')
    sort_order = p.get('sort_order') or 'desc'
    rps_red = p.get('rps_red')
    end_date = p.get('end_date')
    tdx_day = p.get('tdx_day')
    tdx_week = p.get('tdx_week')
    tdx_month = p.get('tdx_month')
    stage2 = p.get('stage2')
    min_amount = p.get('min_amount')
    min_chg_pct = p.get('min_chg_pct')
    min_turnover = p.get('min_turnover')
    max_turnover = p.get('max_turnover')

    try:
        end_norm = _normalize_trade_date(end_date)
        as_of = _stock_trade_date_leq(None, end_norm) if end_norm else _stock_latest_trade_date()

        where = []
        if filter_mode == 'enabled':
            where.append('(is_disable IS NULL OR is_disable != 1)')
        elif filter_mode == 'disabled':
            where.append('is_disable = 1')
        basics = db_module.query(
            'SELECT stock_code, stock_name, market, liutongguben FROM stock_basics' +
            (' WHERE ' + ' AND '.join(where) if where else ''))

        quotes: Dict[str, Dict[str, Any]] = {}
        if as_of:
            rows = db_module.query(
                'SELECT stock_code, close, chg_pct, chg_5d, rps_10, rps_20, rps_50, '
                'rps_120, rps_250, is_stage2, amount, vol FROM stock_daily '
                'WHERE trade_date = ? AND close > 0', [as_of])
            quotes = {r['stock_code']: r for r in rows}

        _ALIAS = {'red': '红', 'green': '绿', 'blue': '蓝'}
        wanted = {
            'day': _ALIAS.get((tdx_day or '').lower(), tdx_day),
            'week': _ALIAS.get((tdx_week or '').lower(), tdx_week),
            'month': _ALIAS.get((tdx_month or '').lower(), tdx_month),
        }
        try:
            status_map = _stock_status_map(as_of)
        except Exception:  # noqa: BLE001 - 上游同样静默降级
            status_map = {}

        items: List[Dict[str, Any]] = []
        for b in basics:
            code = b.get('stock_code')
            if not code:
                continue
            q = quotes.get(code, {})
            st = status_map.get(code) or {}
            _vol = q.get('vol')
            _ltgb = b.get('liutongguben')
            turnover = (round(_vol * 100 / _ltgb * 100, 2)
                        if _vol and _ltgb and _ltgb > 0 else None)
            items.append({
                'code': code,
                'name': b.get('stock_name') or code,
                'market': b.get('market'),
                'close': q.get('close'),
                'change_pct': q.get('chg_pct'),
                'chg_5d': q.get('chg_5d'),
                'rps_10': q.get('rps_10'),
                'rps_20': q.get('rps_20'),
                'rps_50': q.get('rps_50'),
                'rps_120': q.get('rps_120'),
                'rps_250': q.get('rps_250'),
                'is_stage2': _b(q.get('is_stage2')),
                'amount': q.get('amount'),
                'turnover': turnover,
                'tdx_status': st.get('tdx_status'),
                'tdx_day': st.get('day'),
                'tdx_week': st.get('week'),
                'tdx_month': st.get('month'),
            })

        for key, val in wanted.items():
            if val:
                field = f'tdx_{key}'
                items = [i for i in items if i.get(field) == val]

        if keyword:
            kw = keyword.lower()
            items = [i for i in items if
                     kw in i.get('code', '').lower() or
                     kw in i.get('name', '').lower() or
                     kw in _pinyin(i.get('name', ''))]

        if sort_by in ('code', 'name', 'close', 'change_pct', 'chg_5d',
                       'amount', 'turnover') + RPS_PERIOD_FIELDS:
            reverse = sort_order == 'desc'
            items.sort(
                key=lambda i: (i.get(sort_by) if i.get(sort_by) is not None
                               else (float('-inf') if reverse else float('inf'))),
                reverse=reverse,
            )

        need_red = RPS_RED_LEVELS.get((rps_red or '').lower())
        if need_red:
            items = [
                i for i in items
                if sum(1 for f in RPS_PERIOD_FIELDS
                       if i.get(f) is not None and i[f] > RPS_RED_THRESHOLD) >= need_red
            ]

        if stage2 in ('yes', 'no'):
            if stage2 == 'yes':
                items = [i for i in items if i.get('is_stage2') is True]
            else:
                items = [i for i in items if i.get('is_stage2') is not True]

        if min_amount is not None and float(min_amount) > 0:
            threshold = float(min_amount) * 1e8
            items = [i for i in items
                     if i.get('amount') is not None and i['amount'] > threshold]

        if min_chg_pct is not None:
            items = [i for i in items
                     if i.get('change_pct') is not None and i['change_pct'] > float(min_chg_pct)]

        if min_turnover is not None:
            items = [i for i in items
                     if i.get('turnover') is not None and i['turnover'] >= float(min_turnover)]

        if max_turnover is not None:
            items = [i for i in items
                     if i.get('turnover') is not None and i['turnover'] <= float(max_turnover)]

        total = len(items)
        if page is not None:
            start = (int(page) - 1) * page_size
            items = items[start:start + page_size]

        return {'success': True, 'total': total, 'items': items, 'end_date': as_of}
    except Exception as e:  # noqa: BLE001 - 上游端点同形错误结构
        logger.error(f'获取个股列表失败: {e}')
        return {'success': False, 'message': str(e), 'total': 0, 'items': []}


# ===========================================================================
# 2. 板块列表（上游 factorApi.getSectors → GET /api/factors/sectors）
# ===========================================================================
def get_sector_list(params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    p = params or {}
    page = p.get('page')
    page_size = int(p.get('page_size') or 50)
    keyword = p.get('keyword')
    filter_mode = p.get('filter_mode')
    limit = p.get('limit')
    min_stock_count = p.get('min_stock_count') or 0
    sort_by = p.get('sort_by')
    sort_order = p.get('sort_order') or 'desc'
    rps_red = p.get('rps_red')
    stage2 = p.get('stage2')
    start_date = p.get('start_date')
    end_date = p.get('end_date')

    try:
        where: List[str] = []
        args: List[Any] = []
        if min_stock_count:
            where.append('stock_count >= ?')
            args.append(int(min_stock_count))
        if filter_mode == 'enabled':
            where.append('is_disable = 0')
        elif filter_mode == 'disabled':
            where.append('is_disable = 1')
        rows = db_module.query(
            'SELECT code, name, source, stock_count, is_disable FROM sector_basics' +
            (' WHERE ' + ' AND '.join(where) if where else ''), args)
        items = []
        for r in rows:
            item = dict(r)
            item['is_disable'] = _b(item.get('is_disable'))
            items.append(item)

        end_norm = _normalize_trade_date(end_date)
        as_of = _sector_trade_date_leq(end_norm) if end_norm else _sector_latest_trade_date()

        if as_of:
            daily_rows = db_module.query(
                'SELECT stock_code, close, chg_pct, chg_5d, chg_10d, chg_20d, chg_50d, '
                'chg_120d, rps_10, rps_50, rps_120, is_stage2 FROM sector_daily '
                'WHERE trade_date = ?', [as_of])
            daily_map = {d['stock_code']: d for d in daily_rows}
            for item in items:
                daily = daily_map.get(item['code'], {})
                item['close'] = daily.get('close')
                item['change_pct'] = daily.get('chg_pct')
                item['chg_5d'] = daily.get('chg_5d')
                item['chg_10d'] = daily.get('chg_10d')
                item['chg_20d'] = daily.get('chg_20d')
                item['chg_50d'] = daily.get('chg_50d')
                item['chg_120d'] = daily.get('chg_120d')
                item['rps_10'] = daily.get('rps_10')
                item['rps_50'] = daily.get('rps_50')
                item['rps_120'] = daily.get('rps_120')
                item['is_stage2'] = _b(daily.get('is_stage2'))
                item['exclude_sync'] = item.get('is_disable', False)

        range_start_date = None
        start_norm = _normalize_trade_date(start_date)
        if start_norm and end_norm and start_norm == end_norm:
            start_norm = None
        if start_norm and as_of:
            range_start_date = _sector_trade_date_leq(start_norm)
            if range_start_date and range_start_date > as_of:
                range_start_date = as_of
            start_rows = db_module.query(
                'SELECT stock_code, close FROM sector_daily '
                'WHERE trade_date = ? AND close > 0', [range_start_date])
            start_closes = {r['stock_code']: r['close'] for r in start_rows if r.get('close')}
            for item in items:
                c_start = start_closes.get(item['code'])
                c_end = item.get('close')
                if c_start and c_end:
                    item['range_chg_pct'] = round((c_end - c_start) / c_start * 100, 2)
                else:
                    item['range_chg_pct'] = None

        if keyword:
            kw = keyword.lower()
            items = [i for i in items if
                     kw in (i.get('code') or '').lower() or
                     kw in (i.get('name') or '').lower() or
                     kw in _pinyin(i.get('name') or '')]

        if sort_by and sort_by in ('code', 'name', 'close', 'change_pct', 'range_chg_pct',
                                   'chg_5d', 'chg_10d', 'chg_20d', 'chg_50d', 'chg_120d',
                                   'rps_10', 'rps_50', 'rps_120'):
            reverse = sort_order == 'desc'
            items.sort(
                key=lambda i: (i.get(sort_by) if i.get(sort_by) is not None
                               else (float('-inf') if reverse else float('inf'))),
                reverse=reverse)

        if rps_red in ('one', 'two', 'three'):
            rps_threshold = 87
            filtered = []
            for item in items:
                rps_values = [v for v in (item.get('rps_10'), item.get('rps_50'), item.get('rps_120'))
                              if v is not None]
                red_count = sum(1 for v in rps_values if v > rps_threshold)
                if rps_red == 'one' and red_count >= 1:
                    filtered.append(item)
                elif rps_red == 'two' and red_count >= 2:
                    filtered.append(item)
                elif rps_red == 'three' and red_count >= 3:
                    filtered.append(item)
            items = filtered

        if stage2 in ('yes', 'no'):
            if stage2 == 'yes':
                items = [i for i in items if i.get('is_stage2') is True]
            else:
                items = [i for i in items if i.get('is_stage2') is not True]

        total = len(items)
        if limit and page is None:
            items = items[:int(limit)]
        elif page is not None:
            start = (int(page) - 1) * page_size
            items = items[start:start + page_size]

        return {
            'success': True,
            'total': total,
            'items': items,
            'end_date': as_of,
            'start_date': range_start_date,
        }
    except Exception as e:  # noqa: BLE001 - 上游端点同形错误结构
        logger.error(f'获取板块列表失败: {e}')
        return {'success': False, 'message': str(e), 'total': 0, 'items': []}


# ===========================================================================
# 3. 板块成分股（上游 factorApi.getSectorStocks → GET /api/factors/sectors/{code}/stocks）
# ===========================================================================
def get_sector_stocks(code: Optional[str] = None,
                      params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    p = params or {}
    code = code or p.get('code')
    rps_red = p.get('rps_red')
    start_date = p.get('start_date')
    end_date = p.get('end_date')

    sector_rows = db_module.query(
        'SELECT code, name, stock_codes FROM sector_basics WHERE code = ?', [code])
    if not sector_rows:
        raise ValueError('未找到该板块')
    sector_doc = sector_rows[0]
    sector_name = sector_doc.get('name') or code
    stock_codes = _decode_list(sector_doc.get('stock_codes'))

    if not stock_codes:
        return {'success': True, 'sector_name': sector_name, 'stock_count': 0,
                'trade_date': None, 'stocks': []}

    end_norm = _normalize_trade_date(end_date)
    trade_date = (_stock_trade_date_leq(stock_codes, end_norm) if end_norm
                  else _stock_latest_trade_date(stock_codes))
    if not trade_date:
        return {'success': True, 'sector_name': sector_name,
                'stock_count': len(stock_codes), 'trade_date': None, 'stocks': []}

    placeholders = _in(stock_codes)
    quote_rows = db_module.query(
        'SELECT stock_code, close, chg_pct, chg_5d, chg_10d, chg_20d, chg_50d, chg_120d, '
        'rps_10, rps_20, rps_50, rps_120, rps_250, is_stage2, stage2_detail, amount, vol '
        f'FROM stock_daily WHERE stock_code IN ({placeholders}) AND trade_date = ? '
        'AND close > 0', list(stock_codes) + [trade_date])

    name_rows = db_module.query(
        f'SELECT stock_code, stock_name FROM stock_basics WHERE stock_code IN ({placeholders})',
        list(stock_codes))
    names = {r['stock_code']: r.get('stock_name', '') for r in name_rows}

    liutong_rows = db_module.query(
        'SELECT stock_code, liutongguben, stock_name FROM stock_basics '
        f'WHERE liutongguben > 0 AND stock_code IN ({placeholders})', list(stock_codes))
    liutong = {r['stock_code']: {'liutongguben': r.get('liutongguben', 0),
                                 'name': r.get('stock_name', '')}
               for r in liutong_rows}

    stocks: List[Dict[str, Any]] = []
    for doc in quote_rows:
        doc = dict(doc)
        stock_code = doc.get('stock_code')
        # 上游 Mongo 投影语义：字段在文档中不存在 → 响应里没有该键（SQLite 列恒存在，NULL 丢弃）
        doc = {k: v for k, v in doc.items() if v is not None}
        doc['name'] = names.get(stock_code, stock_code)
        doc['change_pct'] = doc.pop('chg_pct') if 'chg_pct' in doc else None
        vol = doc.pop('vol', None)
        ltgb = (liutong.get(stock_code) or {}).get('liutongguben') or 0
        doc['turnover'] = round(vol * 100 / ltgb * 100, 2) if vol and ltgb > 0 else None
        if 'is_stage2' in doc:
            doc['is_stage2'] = _b(doc.get('is_stage2'))
        if 'stage2_detail' in doc:
            doc['stage2_detail'] = _maybe_json(doc.get('stage2_detail'))
        stocks.append(doc)

    stocks.sort(key=lambda s: s.get('name'))

    range_start_date = None
    start_norm = _normalize_trade_date(start_date)
    if start_norm:
        range_start_date = _stock_trade_date_leq(stock_codes, start_norm)
        if range_start_date and range_start_date >= trade_date:
            range_start_date = trade_date
        start_rows = db_module.query(
            'SELECT stock_code, close FROM stock_daily WHERE stock_code IN ('
            f'{placeholders}) AND trade_date = ? AND close > 0',
            list(stock_codes) + [range_start_date])
        start_closes = {r['stock_code']: r['close'] for r in start_rows if r.get('close')}
        for doc in stocks:
            c_start = start_closes.get(doc.get('stock_code'))
            c_end = doc.get('close')
            if c_start and c_end:
                doc['range_chg_pct'] = round((c_end - c_start) / c_start * 100, 2)
            else:
                doc['range_chg_pct'] = None

    need_red = RPS_RED_LEVELS.get((rps_red or '').lower())
    if need_red:
        stocks = [
            s for s in stocks
            if sum(1 for f in RPS_PERIOD_FIELDS
                   if s.get(f) is not None and s[f] > RPS_RED_THRESHOLD) >= need_red
        ]

    return {
        'success': True,
        'sector_name': sector_name,
        'stock_count': len(stock_codes),
        'trade_date': trade_date,
        'start_date': range_start_date,
        'end_date': trade_date,
        'stocks': stocks,
    }


# ===========================================================================
# 4. 强势板块（上游 strong_sector_service.py）
# ===========================================================================
def _shift_days(date: str, delta: int) -> Optional[str]:
    try:
        d = datetime.strptime(str(date), '%Y%m%d') + timedelta(days=delta)
        return d.strftime('%Y%m%d')
    except Exception:
        return None


def _red_count(doc: Dict[str, Any], fields) -> int:
    return sum(1 for f in fields if doc.get(f) is not None and doc[f] > RPS_RED_THRESHOLD)


def _has_rps(doc: Dict[str, Any], fields) -> bool:
    return any(doc.get(f) is not None for f in fields)


def _compute_all(date: str) -> Dict[str, Any]:
    """照搬上游 _compute_all：算某交易日全部「两线红板块」的占比并排序，带 rank。"""
    sector_rows = db_module.query(
        'SELECT stock_code, rps_10, rps_50, rps_120, close, chg_pct, is_stage2 '
        'FROM sector_daily WHERE trade_date = ?', [date])
    sector_map = {row['stock_code']: row for row in sector_rows}
    two_line_codes: List[str] = [
        code for code, row in sector_map.items()
        if _red_count(row, SECTOR_RPS_FIELDS) >= TWO_LINE_MIN
    ]

    basics = db_module.query('SELECT code, name, stock_codes FROM sector_basics')
    members = {b['code']: (b.get('name') or '', _decode_list(b.get('stock_codes')))
               for b in basics}

    needed: set = set()
    for code in two_line_codes:
        needed.update(members.get(code, ('', []))[1])

    stock_map: Dict[str, Dict[str, Any]] = {}
    if needed:
        placeholders = _in(list(needed))
        stock_rows = db_module.query(
            'SELECT stock_code, rps_10, rps_20, rps_50, rps_120, rps_250 FROM stock_daily '
            f'WHERE stock_code IN ({placeholders}) AND trade_date = ? AND close > 0',
            list(needed) + [date])
        stock_map = {row['stock_code']: row for row in stock_rows}

    items: List[Dict[str, Any]] = []
    for code in two_line_codes:
        name, codes = members.get(code, ('', []))
        total = 0
        red = 0
        for stock_code in codes:
            doc = stock_map.get(stock_code)
            if not doc or not _has_rps(doc, STOCK_RPS_FIELDS):
                continue
            total += 1
            if _red_count(doc, STOCK_RPS_FIELDS) >= TWO_LINE_MIN:
                red += 1
        if total <= 0:
            continue
        row = sector_map[code]
        items.append({
            'code': code,
            'sector_code': code,
            'name': name,
            'sector_name': name,
            'red_count': red,
            'total_count': total,
            'red_ratio': round(red / total * 100, 1),
            'rps_10': row.get('rps_10'),
            'rps_50': row.get('rps_50'),
            'rps_120': row.get('rps_120'),
            'rps_sum': sum(v or 0 for v in (row.get('rps_10'), row.get('rps_50'), row.get('rps_120'))),
            'chg_pct': row.get('chg_pct'),
            'close': row.get('close'),
            'is_stage2': _b(row.get('is_stage2')),
        })

    items.sort(key=lambda i: (-i['red_ratio'], -i['red_count'], -i['rps_sum']))
    for idx, item in enumerate(items, start=1):
        item['rank'] = idx

    return {
        'trade_date': date,
        'threshold': RPS_RED_THRESHOLD,
        'total_sectors': len(sector_rows),
        'two_line_sectors': len(two_line_codes),
        'items': items,
    }


def _strong_bulk_upsert(trade_date: str, rows: List[Dict[str, Any]]) -> int:
    """StrongSectorRepository.bulk_upsert：按 (trade_date, sector_code) 覆盖写入。"""
    if not rows:
        return 0
    now = datetime.now().isoformat(timespec='seconds')
    written = 0
    cols = ['trade_date', 'sector_code', 'sector_name', 'code', 'name', 'red_count',
            'total_count', 'red_ratio', 'rps_10', 'rps_50', 'rps_120', 'rps_sum',
            'chg_pct', 'close', 'is_stage2', 'rank', 'update_time']
    for row in rows:
        doc = dict(row)
        code = doc.pop('sector_code', None) or doc.pop('code', None)
        if not code:
            continue
        doc['sector_code'] = code
        doc['trade_date'] = trade_date
        doc['update_time'] = now
        values = [doc.get(c) for c in cols]
        if isinstance(doc.get('is_stage2'), bool):
            values[cols.index('is_stage2')] = 1 if doc['is_stage2'] else 0
        db_module.execute(
            f"INSERT INTO strong_sector_daily ({', '.join(cols)}) "
            f"VALUES ({', '.join('?' * len(cols))}) "
            'ON CONFLICT(trade_date, sector_code) DO UPDATE SET ' +
            ', '.join(f'{c}=excluded.{c}' for c in cols if c not in ('trade_date', 'sector_code')),
            values)
        written += 1
    return written


def _strong_ranks(trade_dates: List[str]) -> Dict[str, Dict[str, int]]:
    dates = [d for d in (trade_dates or []) if d]
    if not dates:
        return {}
    out: Dict[str, Dict[str, int]] = {d: {} for d in dates}
    rows = db_module.query(
        'SELECT trade_date, sector_code, rank FROM strong_sector_daily '
        f'WHERE trade_date IN ({_in(dates)}) AND rank IS NOT NULL', dates)
    for row in rows:
        out.setdefault(row['trade_date'], {})[row['sector_code']] = int(row['rank'])
    return out


def _strong_existing_dates(trade_dates: List[str]) -> set:
    dates = [d for d in (trade_dates or []) if d]
    if not dates:
        return set()
    rows = db_module.query(
        'SELECT DISTINCT trade_date FROM strong_sector_daily '
        f'WHERE trade_date IN ({_in(dates)})', dates)
    return {r['trade_date'] for r in rows}


def _strong_purge_before(cutoff: str) -> int:
    if not cutoff:
        return 0
    result = db_module.execute('DELETE FROM strong_sector_daily WHERE trade_date < ?', [cutoff])
    return result.get('changes', 0)


def _prev_index_trade_date(before_date: str) -> Optional[str]:
    """CalendarRepository.get_prev_index_trade_date：index_daily 中 < before_date 的最近交易日。"""
    rows = db_module.query(
        'SELECT trade_date FROM index_daily WHERE trade_date < ? '
        'ORDER BY trade_date DESC LIMIT 1', [before_date])
    return rows[0]['trade_date'] if rows else None


def _recent_trade_dates(end_date: str, count: int) -> List[str]:
    """end_date 之前（不含）的最近 count 个交易日，按时间升序。"""
    out: List[str] = []
    cursor = end_date
    for _ in range(max(0, count)):
        prev = _prev_index_trade_date(cursor)
        if not prev:
            break
        out.append(prev)
        cursor = prev
    return list(reversed(out))


def snapshot_strong_sectors(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """照搬上游 snapshot_strong_sectors：把某交易日全部两线红板块排名落库。"""
    date = trade_date or _sector_latest_trade_date()
    if not date:
        return {'trade_date': None, 'written': 0, 'sectors': 0}
    data = _compute_all(date)
    written = _strong_bulk_upsert(date, data['items'])
    cutoff = _shift_days(date, -SNAPSHOT_KEEP_DAYS)
    purged = _strong_purge_before(cutoff) if cutoff else 0
    logger.info('[强势板块] %s 快照写入 %s 条（两线红板块 %s 个），清理 %s 前的 %s 行',
                date, written, len(data['items']), cutoff, purged)
    return {'trade_date': date, 'written': written, 'purged': purged,
            'cutoff': cutoff, 'sectors': len(data['items'])}


def _ensure_snapshot(date: str, dates: List[str]) -> None:
    """缺快照的日期补算一次（每天最多写一次，自愈，避免 API 读到空）。"""
    missing = [d for d in dates if d and d not in _strong_existing_dates(dates)]
    if not missing:
        return
    latest = _sector_latest_trade_date()
    for day in missing:
        if latest and day > latest:
            continue
        try:
            snapshot_strong_sectors(day)
        except Exception as e:  # noqa: BLE001 - 补算失败不影响主列表
            logger.warning('[强势板块] 补算 %s 快照失败: %s', day, e)


def get_strong_sectors(params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """照搬上游 get_strong_sectors：两线红板块中个股两线红占比 Top N + 排名变化。"""
    p = params or {}
    try:
        limit = int(p.get('limit') or 20)
    except (TypeError, ValueError):
        limit = 20
    trade_date = p.get('trade_date')
    if isinstance(trade_date, str) and trade_date.strip() == '':
        trade_date = None

    try:
        date = trade_date or _sector_latest_trade_date()
        if not date:
            return {'success': True, 'trade_date': None, 'items': [],
                    'two_line_sectors': 0, 'total_sectors': 0}

        cache_key = f'{date}:{limit}'
        hit = _cache.get(cache_key)
        if hit and time.time() - hit['at'] < _CACHE_TTL_SECONDS:
            return {'success': True, **hit['data']}

        data = _compute_all(date)
        recent = _recent_trade_dates(date, 10)
        refs: Dict[str, Optional[str]] = {}
        if recent:
            refs['prev'] = recent[-1]
            refs['5d'] = recent[-5] if len(recent) >= 5 else None
            refs['10d'] = recent[-10] if len(recent) >= 10 else None
        wanted = [d for d in refs.values() if d]
        _ensure_snapshot(date, [date] + wanted)
        ranks = _strong_ranks(wanted)
        current_ranks = _strong_ranks([date]).get(date, {})

        for item in data['items']:
            code = item['code']
            item['rank'] = current_ranks.get(code) or item['rank']
            for key, label in (('prev', 'rank_prev'), ('5d', 'rank_5d'), ('10d', 'rank_10d')):
                day = refs.get(key)
                item[label] = (ranks.get(day) or {}).get(code) if day else None

        data['items'] = data['items'][:limit]
        data['rank_refs'] = refs
        _cache[cache_key] = {'at': time.time(), 'data': data}
        return {'success': True, **data}
    except Exception as e:  # noqa: BLE001 - 上游端点：HTTPException(500, "获取强势板块失败")
        logger.error(f'获取强势板块失败: {e}')
        raise ValueError('获取强势板块失败')


# ===========================================================================
# 5. 板块详情：先锋 / 中军 / 后排（上游 /api/market-review/sector-detail）
# ===========================================================================
def get_sector_detail(code: Optional[str] = None,
                      params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    sector_code = code or (params or {}).get('code') or (params or {}).get('sector_code')
    sector_rows = db_module.query(
        'SELECT code, name, stock_codes FROM sector_basics WHERE code = ?', [sector_code])
    if not sector_rows:
        raise ValueError('未找到该板块')
    sector_doc = sector_rows[0]
    sector_name = sector_doc.get('name', sector_code)
    stock_codes = _decode_list(sector_doc.get('stock_codes'))

    latest_rows = db_module.query('SELECT MAX(trade_date) AS d FROM stock_daily')
    trade_date = latest_rows[0]['d'] if latest_rows else None
    if not trade_date:
        raise ValueError('无数据')

    cached_rows = db_module.query(
        'SELECT pioneer, main_force, followers FROM sector_daily '
        'WHERE stock_code = ? AND trade_date = ?', [sector_code, trade_date])
    if cached_rows and cached_rows[0].get('pioneer') is not None:
        cached = cached_rows[0]
        return {
            'success': True,
            'trade_date': trade_date,
            'sector_name': sector_name,
            'pioneer': _decode_list(cached.get('pioneer')),
            'main_force': _decode_list(cached.get('main_force')),
            'followers': _decode_list(cached.get('followers')),
        }

    empty = {'success': True, 'trade_date': trade_date, 'sector_name': sector_name,
             'pioneer': [], 'main_force': [], 'followers': []}
    if not stock_codes:
        return empty

    lt_rows = db_module.query(
        'SELECT stock_code, liutongguben, stock_name FROM stock_basics WHERE liutongguben > 0')
    liutong_map = {r['stock_code']: {'liutongguben': r.get('liutongguben', 0),
                                     'name': r.get('stock_name', '')}
                   for r in lt_rows}

    placeholders = _in(stock_codes)
    quote_rows = db_module.query(
        'SELECT stock_code, close, chg_50d, chg_pct FROM stock_daily '
        f'WHERE stock_code IN ({placeholders}) AND trade_date = ? AND close > 0',
        list(stock_codes) + [trade_date])
    if not quote_rows:
        return empty

    stocks: List[Dict[str, Any]] = []
    for row in quote_rows:
        s = dict(row)
        lt = liutong_map.get(s['stock_code'], {})
        s['name'] = lt.get('name', '')
        s['_float_mv'] = 0
        if lt:
            liutong = lt.get('liutongguben', 0)
            close = s.get('close', 0)
            s['_float_mv'] = liutong * close / 1e8 if liutong and close else 0
        stocks.append(s)

    missing_codes = [s['stock_code'] for s in stocks if not s.get('name')]
    if missing_codes:
        name_rows = db_module.query(
            f'SELECT stock_code, stock_name FROM stock_basics WHERE stock_code IN ({_in(missing_codes)})',
            missing_codes)
        basics_map = {b['stock_code']: b.get('stock_name', '') for b in name_rows}
        for s in stocks:
            if not s.get('name'):
                s['name'] = basics_map.get(s['stock_code'], s['stock_code'])

    by_chg50 = sorted(stocks, key=lambda x: -(x.get('chg_50d', 0) or 0))[:3]
    pioneer = [f"{s['name']}(50日{s.get('chg_50d', 0) or 0:+.1f}%, 今日{s.get('chg_pct', 0) or 0:+.1f}%)"
               for s in by_chg50]

    by_mv = sorted(stocks, key=lambda x: -(x.get('_float_mv', 0) or 0))[:10]
    by_mv_chg50 = sorted(by_mv, key=lambda x: -(x.get('chg_50d', 0) or 0))[:3]
    main_force = [f"{s['name']}(50日{s.get('chg_50d', 0) or 0:+.1f}%, 今日{s.get('chg_pct', 0) or 0:+.1f}%)"
                  for s in by_mv_chg50]

    non_st = [s for s in stocks if 'ST' not in (s.get('name') or '').upper()]
    by_mv_asc = sorted(non_st, key=lambda x: x.get('_float_mv', 0) or 0)[:20]
    by_mv_asc_chg = sorted(by_mv_asc, key=lambda x: -(x.get('chg_pct', 0) or 0))[:2]
    followers = [f"{s['name']}({s.get('chg_pct', 0) or 0:+.1f}%)" for s in by_mv_asc_chg]

    db_module.execute(
        'UPDATE sector_daily SET pioneer = ?, main_force = ?, followers = ? '
        'WHERE stock_code = ? AND trade_date = ?',
        [json.dumps(pioneer, ensure_ascii=False),
         json.dumps(main_force, ensure_ascii=False),
         json.dumps(followers, ensure_ascii=False), sector_code, trade_date])

    return {
        'success': True,
        'trade_date': trade_date,
        'sector_name': sector_name,
        'pioneer': pioneer,
        'main_force': main_force,
        'followers': followers,
    }
