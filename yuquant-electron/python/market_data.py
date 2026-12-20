#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""行情数据 RPC 服务（ETF详情 / StockAnalysis 后端）

严格照搬上游 YuQuant tag 1.0.0 / commit 4625565 的实际代码口径：
- app/server/services/daily_bar_service.py : build_daily_bars / aggregate_bars /
  build_period_bars / period_history_days / PERIOD_FACTOR / 停牌剔除 / 成交量换算
- app/server/api/stocks.py / factors.py / etf.py : 各日线端点返回结构
- app/server/services/quote_snapshot_service.py : get_quote_snapshot
- app/server/factories/stock_factory.py : get_stock_rps / get_pinyin_initials
- app/server/api/stocks.py + repositories/search_repository.py : 搜索口径
- app/server/services/etf_share_service.py : BROAD_BASE / get_monitor / CHANGE_WINDOWS

MongoDB → SQLite 的唯一适配点：Repository 层的 find/sort/limit 改写为等价 SQL；
字段名、返回结构、排序、单位换算、舍入、默认值一律不变。

日期语义：trade_date 为定宽 8 位 YYYYMMDD 字符串，SQL 直接字符串比较，
禁止 datetime()/strftime()/julianday() 改写列值（仅输入规范化用 Python strptime）。
"""

import logging
import math
import threading
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import db as db_module
import task_service as task_service_module

logger = logging.getLogger(__name__)

# 上游 pypinyin 依赖（桌面 venv 未安装时降级，不引入新依赖、不 mock 拼音结果）
try:
    from pypinyin import lazy_pinyin, Style
    _HAS_PYPINYIN = True
except ImportError:  # pragma: no cover - 取决于运行环境
    lazy_pinyin = None
    Style = None
    _HAS_PYPINYIN = False


# ===========================================================================
# 通用工具（NaN → None，保持 Pydantic Optional[float] 语义）
# ===========================================================================
def _f(value: Any) -> Optional[float]:
    if value is None or value == '':
        return None
    try:
        result = float(value)
        if math.isnan(result) or math.isinf(result):
            return None
        return result
    except (ValueError, TypeError):
        return None


def _i(value: Any) -> Optional[int]:
    result = _f(value)
    return None if result is None else int(result)


def _norm_date(value: Any) -> Optional[str]:
    """照搬上游 app/data/db.py::_norm_date：三种格式 → 定宽 YYYYMMDD。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    for fmt in ('%Y%m%d', '%Y-%m-%d', '%Y/%m/%d'):
        try:
            return datetime.strptime(text, fmt).strftime('%Y%m%d')
        except ValueError:
            continue
    raise ValueError(f'无法识别的日期格式: {value!r}')


def _change_pct(row: Dict) -> Optional[float]:
    """对外 change_pct 保持上游字段名；桌面库旧列常为空，真实值在 chg_pct。

    已登记的存储适配（schema-mapping.md）：sqlite stock_daily/etf_daily 的
    change_pct 列为空壳，写入侧实际写 chg_pct；Mongo 对外文档为 change_pct。
    """
    value = _f(row.get('change_pct'))
    return value if value is not None else _f(row.get('chg_pct'))


def _bar(trade_date: str, open: Optional[float] = None, high: Optional[float] = None,
         low: Optional[float] = None, close: Optional[float] = None,
         volume: Optional[int] = None, amount: Optional[float] = None,
         amplitude: Optional[float] = None, change_pct: Optional[float] = None,
         change: Optional[float] = None, turnover: Optional[float] = None,
         ma10: Optional[float] = None, ma20: Optional[float] = None,
         ma50: Optional[float] = None, ma120: Optional[float] = None,
         vol_ma5: Optional[float] = None, vol_ma10: Optional[float] = None,
         vol_ma20: Optional[float] = None, vol_ma50: Optional[float] = None,
         rps_10: Optional[int] = None, rps_20: Optional[int] = None,
         rps_50: Optional[int] = None, rps_120: Optional[int] = None,
         rps_250: Optional[int] = None) -> Dict[str, Any]:
    """与上游 app/server/models.py::DailyBar 完全一致的字段集合与顺序。"""
    return {
        'trade_date': trade_date,
        'open': open, 'high': high, 'low': low, 'close': close,
        'volume': volume, 'amount': amount, 'amplitude': amplitude,
        'change_pct': change_pct, 'change': change, 'turnover': turnover,
        'ma10': ma10, 'ma20': ma20, 'ma50': ma50, 'ma120': ma120,
        'vol_ma5': vol_ma5, 'vol_ma10': vol_ma10,
        'vol_ma20': vol_ma20, 'vol_ma50': vol_ma50,
        'rps_10': rps_10, 'rps_20': rps_20, 'rps_50': rps_50,
        'rps_120': rps_120, 'rps_250': rps_250,
    }


# ===========================================================================
# daily_bar_service.py：停牌剔除 / 成交量换算 / 日线构建 / 周期聚合
# ===========================================================================
def _effective_volume(row: Dict) -> Optional[float]:
    """照 app/data/daily_filters.py::effective_volume：vol 优先，缺失取 volume。"""
    vol = _f(row.get('vol'))
    if vol is not None:
        return vol
    return _f(row.get('volume'))


def _is_suspended(row: Dict) -> bool:
    """停牌判定：有效成交量缺失或 <= 0（amount 单独存在不算成交）。"""
    value = _effective_volume(row)
    return value is None or value <= 0


def _normalize_volume(row: Dict) -> Optional[int]:
    """库内 vol=手 → 对外股（×100）；历史 volume 字段本身即股。"""
    vol = _f(row.get('vol'))
    if vol is not None:
        try:
            return int(vol * 100)
        except (TypeError, ValueError, OverflowError):
            return None
    volume = _f(row.get('volume'))
    if volume is not None:
        try:
            return int(volume)
        except (TypeError, ValueError, OverflowError):
            return None
    return None


def _vol_ma_scale(row: Dict, data_type: str = 'stock') -> float:
    """照 _vol_ma_scale：手→股系数，ETF 在仅有 volume 时为 1。"""
    vol = _f(row.get('vol'))
    if vol is not None and vol > 0:
        return 100.0
    volume = _f(row.get('volume'))
    if volume is not None and volume > 0:
        return 1.0 if data_type == 'etf' else 100.0
    return 1.0 if data_type == 'etf' else 100.0


def _scale(value: Optional[float], factor: float) -> Optional[float]:
    return None if value is None else round(value * factor, 2)


def _build_daily_bars(rows: List[Dict], limit: int = 200, code: str = '',
                      data_type: str = 'stock') -> Tuple[List[Dict], int]:
    """照 build_daily_bars：从新到旧、剔停牌、凑满 limit 后反转为升序。"""
    if not rows:
        return [], 0
    ordered = sorted(rows, key=lambda r: str(r.get('trade_date') or ''), reverse=True)
    bars: List[Dict] = []
    skipped = 0
    for row in ordered:
        if _is_suspended(row):
            skipped += 1
            continue
        scale = _vol_ma_scale(row, data_type)
        bars.append(_bar(
            trade_date=str(row.get('trade_date')),
            open=_f(row.get('open')), high=_f(row.get('high')),
            low=_f(row.get('low')), close=_f(row.get('close')),
            volume=_normalize_volume(row),
            amount=_f(row.get('amount')),
            amplitude=_f(row.get('amplitude')),
            change_pct=_change_pct(row),
            change=_f(row.get('change')),
            turnover=_f(row.get('turnover')),
            ma10=_f(row.get('ma10')), ma20=_f(row.get('ma20')),
            ma50=_f(row.get('ma50')), ma120=_f(row.get('ma120')),
            vol_ma5=_scale(_f(row.get('vol_ma5')), scale),
            vol_ma10=_scale(_f(row.get('vol_ma10')), scale),
            vol_ma20=_scale(_f(row.get('vol_ma20')), scale),
            vol_ma50=_scale(_f(row.get('vol_ma50')), scale),
            rps_10=_i(row.get('rps_10')), rps_20=_i(row.get('rps_20')),
            rps_50=_i(row.get('rps_50')), rps_120=_i(row.get('rps_120')),
            rps_250=_i(row.get('rps_250')),
        ))
        if len(bars) >= limit:
            break
    if skipped:
        logger.info('%s 剔除 %s 条停牌日 K 线（当日无成交）', code, skipped)
    bars.reverse()
    return bars, skipped


PERIOD_FACTOR = {'week': 5, 'month': 21}
AGGREGATE_PERIODS = ('week', 'month')
SUPPORTED_PERIODS = ('day', 'week', 'month')


def _period_key(trade_date: str, period: str) -> str:
    if period == 'month':
        return str(trade_date)[:6]
    try:
        iso = datetime.strptime(str(trade_date), '%Y%m%d').isocalendar()
        return f'{iso[0]}-{iso[1]:02d}'
    except (ValueError, TypeError):
        return str(trade_date)


def _sma(values: List[float], period: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    total = 0.0
    for i, value in enumerate(values):
        total += value
        if i >= period:
            total -= values[i - period]
        if i >= period - 1:
            out[i] = total / period
    return out


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _aggregate_bars(bars: List[Dict], period: str) -> List[Dict]:
    """照 aggregate_bars：开首收末、高低极值、量额累加、末日 RPS、均线重算。"""
    if period not in AGGREGATE_PERIODS or not bars:
        return bars
    groups: List[List[Dict]] = []
    current: List[Dict] = []
    current_key = None
    for bar in bars:
        key = _period_key(bar['trade_date'], period)
        if key != current_key and current:
            groups.append(current)
            current = []
        current_key = key
        current.append(bar)
    if current:
        groups.append(current)

    closes: List[float] = []
    volumes: List[float] = []
    records: List[Dict] = []
    prev_close = None
    for members in groups:
        first, last = members[0], members[-1]
        highs = [b['high'] for b in members if b['high'] is not None]
        lows = [b['low'] for b in members if b['low'] is not None]
        vols = [b['volume'] for b in members if b['volume'] is not None]
        amounts = [b['amount'] for b in members if b['amount'] is not None]
        high = max(highs) if highs else None
        low = min(lows) if lows else None
        close = last['close']
        volume = int(sum(vols)) if vols else None
        amount = _round(sum(amounts), 2) if amounts else None
        change = change_pct = amplitude = None
        if close is not None and prev_close:
            change = _round(close - prev_close)
            change_pct = _round((close - prev_close) / prev_close * 100, 2)
        if high is not None and low is not None and prev_close:
            amplitude = _round((high - low) / prev_close * 100, 2)
        records.append(_bar(
            trade_date=last['trade_date'], open=first['open'], high=high, low=low,
            close=close, volume=volume, amount=amount, amplitude=amplitude,
            change_pct=change_pct, change=change, turnover=None,
            rps_10=last['rps_10'], rps_20=last['rps_20'], rps_50=last['rps_50'],
            rps_120=last['rps_120'], rps_250=last['rps_250'],
        ))
        if close is not None:
            closes.append(float(close))
            prev_close = close
        elif closes:
            closes.append(closes[-1])
        else:
            closes.append(0.0)
        volumes.append(float(volume) if volume is not None else 0.0)

    ma10, ma20 = _sma(closes, 10), _sma(closes, 20)
    ma50, ma120 = _sma(closes, 50), _sma(closes, 120)
    vma5, vma10 = _sma(volumes, 5), _sma(volumes, 10)
    vma20, vma50 = _sma(volumes, 20), _sma(volumes, 50)
    for i, record in enumerate(records):
        record.update({
            'ma10': _round(ma10[i]), 'ma20': _round(ma20[i]),
            'ma50': _round(ma50[i]), 'ma120': _round(ma120[i]),
            'vol_ma5': _round(vma5[i], 2), 'vol_ma10': _round(vma10[i], 2),
            'vol_ma20': _round(vma20[i], 2), 'vol_ma50': _round(vma50[i], 2),
        })
    return records


def _period_history_days(limit: int = 200, period: str = 'day') -> int:
    bars = max(1, int(limit or 200))
    trading_days = bars * PERIOD_FACTOR.get(period, 1) + 120
    return max(365, int(trading_days * 1.5))


def _build_period_bars(rows: List[Dict], limit: int = 200, period: str = 'day',
                       code: str = '', data_type: str = 'stock') -> Tuple[List[Dict], int]:
    """照 build_period_bars：非法周期回退 day；fetch_limit = limit × PERIOD_FACTOR。"""
    if period not in SUPPORTED_PERIODS:
        period = 'day'
    fetch_limit = limit * PERIOD_FACTOR.get(period, 1)
    bars, skipped = _build_daily_bars(rows, fetch_limit, code=code, data_type=data_type)
    if period in AGGREGATE_PERIODS and bars:
        bars = _aggregate_bars(bars, period)[-limit:]
    return bars, skipped


# ===========================================================================
# Repository → SQLite 查询适配（唯一允许执行 SQL 的层）
# ===========================================================================
def _query_daily(table: str, code: str, start: Optional[str] = None,
                 end: Optional[str] = None, desc: bool = True,
                 limit: Optional[int] = None,
                 columns: Optional[List[str]] = None) -> List[Dict]:
    cols = ', '.join(columns) if columns else '*'
    where = ['stock_code = ?']
    params: List[Any] = [code]
    if start:
        where.append('trade_date >= ?')
        params.append(start)
    if end:
        where.append('trade_date <= ?')
        params.append(end)
    sql = f'SELECT {cols} FROM {table} WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY trade_date ' + ('DESC' if desc else 'ASC')
    if limit:
        sql += ' LIMIT ?'
        params.append(int(limit))
    return db_module.query(sql, params)


def _rps_columns(table: str) -> List[str]:
    """照 get_stock_rps 投影；桌面把 chg_N 写在 chg_Nd（且无 chg_10 列）。

    已登记的存储适配：对外仍用上游字段名 chg_10/20/50/120/250，
    值优先无 d 列、为空则取 chg_Nd；列缺失时用 NULL AS（等价 Mongo 缺字段）。
    """
    existing = {r['name'] for r in db_module.query(f'PRAGMA table_info({table})')}
    cols = ['stock_code', 'trade_date',
            'rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250']
    for window in (10, 20, 50, 120, 250):
        plain, dated = f'chg_{window}', f'chg_{window}d'
        if plain in existing and dated in existing:
            cols.append(f'COALESCE({plain}, {dated}) AS {plain}')
        elif plain in existing:
            cols.append(plain)
        elif dated in existing:
            cols.append(f'{dated} AS {plain}')
        else:
            cols.append(f'NULL AS {plain}')
    return cols


def _resolve_range(params: Dict, default_days: int = 365) -> Tuple[str, str]:
    start = _norm_date(params.get('start_date')) if params.get('start_date') else None
    end = _norm_date(params.get('end_date')) if params.get('end_date') else None
    now = datetime.now()
    end = end or now.strftime('%Y%m%d')
    start = start or (now - timedelta(days=default_days)).strftime('%Y%m%d')
    return start, end


def _limit_of(value: Any, default: int, maximum: int = 2000) -> int:
    try:
        n = int(value) if value is not None else default
    except (TypeError, ValueError):
        n = default
    return max(1, min(n, maximum))


def _guess_kind(code: str) -> str:
    if code.startswith('88'):
        return 'sector'
    if code.startswith(('51', '15', '58', '52', '56')):
        return 'etf'
    return 'stock'


_TABLE_OF_KIND = {
    'stock': 'stock_daily', 'etf': 'etf_daily',
    'sector': 'sector_daily', 'index': 'index_daily',
}


# ===========================================================================
# 1. market:stockDaily（个股 / ETF 日线，含周/月聚合）
# ===========================================================================
def get_stock_daily(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    code = str(p.get('code') or '').strip()
    period = str(p.get('period') or 'day').lower()
    if period not in SUPPORTED_PERIODS:
        period = 'day'
    limit = _limit_of(p.get('limit'), 200)
    data_type = str(p.get('type') or '').lower() or _guess_kind(code)
    if data_type == 'sector':
        data_type = 'stock'
    table = 'etf_daily' if data_type == 'etf' else 'stock_daily'
    start, end = _resolve_range(p, _period_history_days(limit, period))
    rows = _query_daily(table, code, start, end, desc=True)
    bars, _ = _build_period_bars(rows, limit, period, code=code, data_type=data_type)
    return {'success': True, 'code': code, 'period': period,
            'data': bars, 'total': len(bars)}


# ===========================================================================
# 2. market:indexDaily（指数日线；volume/chg_pct/ma20/50/200 口径）
# ===========================================================================
def _int_volume(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError, OverflowError):
        return None


def _roll_vol_ma(values: List[Optional[int]], window: int) -> List[Optional[float]]:
    out: List[Optional[float]] = [None] * len(values)
    for i in range(len(values)):
        if i < window - 1:
            continue
        chunk = [v for v in values[i - window + 1:i + 1] if v is not None]
        out[i] = round(sum(chunk) / len(chunk), 2) if len(chunk) == window else None
    return out


def get_index_daily(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    code = str(p.get('code') or '').strip()
    period = str(p.get('period') or 'day').lower()
    if period not in SUPPORTED_PERIODS:
        period = 'day'
    limit = _limit_of(p.get('limit'), 500)
    start = _norm_date(p.get('start_date')) if p.get('start_date') else None
    end = _norm_date(p.get('end_date')) if p.get('end_date') else None
    if start:
        # get_daily_bars(code, start, end, None) → 升序全量
        rows = _query_daily('index_daily', code, start, end, desc=False)
    else:
        # get_daily_bars(code, None, end, fetch_limit) → 取最近 fetch_limit 根再 reverse
        fetch_limit = limit * PERIOD_FACTOR.get(period, 1) + 50
        rows = list(reversed(_query_daily('index_daily', code, None, end,
                                          desc=True, limit=fetch_limit)))

    bars = []
    for d in rows:
        # 注意：上游 DailyBar 模型没有 ma200 字段，端点虽传入但被 pydantic 忽略，
        # 因此对外输出不含 ma200（照实际运行行为）。
        bars.append(_bar(
            trade_date=str(d['trade_date']),
            open=_f(d.get('open')), high=_f(d.get('high')),
            low=_f(d.get('low')), close=_f(d.get('close')),
            volume=_int_volume(d.get('volume')),
            amount=_f(d.get('amount')),
            change_pct=_change_pct(d),
            ma20=_f(d.get('ma20')), ma50=_f(d.get('ma50')),
        ))
    if period != 'day':
        bars = _aggregate_bars(bars, period)
    else:
        vol_ma5 = _roll_vol_ma([b['volume'] for b in bars], 5)
        vol_ma50 = _roll_vol_ma([b['volume'] for b in bars], 50)
        for bar, v5, v50 in zip(bars, vol_ma5, vol_ma50):
            bar['vol_ma5'], bar['vol_ma50'] = v5, v50
    return {'success': True, 'code': code, 'period': period,
            'data': bars[-limit:]}


# ===========================================================================
# 3. market:sectorDaily（板块日线：vol→volume，无周期，不剔停牌）
# ===========================================================================
_SECTOR_COLUMNS = [
    'trade_date', 'open', 'high', 'low', 'close', 'vol', 'amount', 'chg_pct',
    'vol_ma5', 'vol_ma10', 'vol_ma20', 'vol_ma50',
    'rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250',
]


def get_sector_daily(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    code = str(p.get('code') or '').strip()
    limit = _limit_of(p.get('limit'), 200)
    start, end = _resolve_range(p, 365)
    rows = _query_daily('sector_daily', code, start, end, desc=True,
                        limit=limit, columns=_SECTOR_COLUMNS)
    items = []
    for d in rows:
        items.append({
            'trade_date': str(d['trade_date']),
            'open': _f(d.get('open')), 'high': _f(d.get('high')),
            'low': _f(d.get('low')), 'close': _f(d.get('close')),
            'amount': _f(d.get('amount')),
            'change_pct': _f(d.get('chg_pct')),
            'vol_ma5': _f(d.get('vol_ma5')), 'vol_ma10': _f(d.get('vol_ma10')),
            'vol_ma20': _f(d.get('vol_ma20')), 'vol_ma50': _f(d.get('vol_ma50')),
            'rps_10': _f(d.get('rps_10')), 'rps_20': _f(d.get('rps_20')),
            'rps_50': _f(d.get('rps_50')), 'rps_120': _f(d.get('rps_120')),
            'rps_250': _f(d.get('rps_250')),
            'volume': _f(d.get('vol')),  # item['volume'] = item.pop('vol')
        })
    items.reverse()
    return {'success': True, 'code': code, 'data': items, 'total': len(items)}


# ===========================================================================
# 4. market:stockRps（照 get_stock_rps；date / trade_date 双键兼容）
# ===========================================================================
_RPS_COLUMNS = [
    'stock_code', 'trade_date',
    'rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250',
    'chg_10', 'chg_20', 'chg_50', 'chg_120', 'chg_250',
]


def get_stock_rps(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    code = str(p.get('code') or '').strip()
    if code.startswith('88'):
        table = 'sector_daily'
    elif code.startswith(('00', '30', '60', '68')):
        table = 'stock_daily'
    elif code.startswith(('51', '15', '58', '52', '56')):
        table = 'etf_daily'  # 存储层路由适配：桌面 etf_daily 同有 rps_*/chg_* 列
    else:
        table = 'index_daily'
    start = _norm_date(p.get('start_date')) if p.get('start_date') else None
    end = _norm_date(p.get('end_date')) if p.get('end_date') else None
    columns = _rps_columns(table)
    limit = None
    if p.get('limit') is not None:
        limit = _limit_of(p.get('limit'), 2000)
        rows = list(reversed(_query_daily(table, code, start, end, desc=True,
                                          limit=limit, columns=columns)))
    else:
        rows = _query_daily(table, code, start, end, desc=False, columns=columns)
    data = []
    for item in rows:
        date = str(item['trade_date'])
        data.append({
            'date': date, 'trade_date': date, 'code': item.get('stock_code'),
            'rps_10': _i(item.get('rps_10')), 'rps_20': _i(item.get('rps_20')),
            'rps_50': _i(item.get('rps_50')), 'rps_120': _i(item.get('rps_120')),
            'rps_250': _i(item.get('rps_250')),
            'chg_10': _f(item.get('chg_10')), 'chg_20': _f(item.get('chg_20')),
            'chg_50': _f(item.get('chg_50')), 'chg_120': _f(item.get('chg_120')),
            'chg_250': _f(item.get('chg_250')),
        })
    return {'success': True, 'code': code, 'data': data}


# ===========================================================================
# 5. market:stage2Status
# ===========================================================================
def get_stage2_status(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    code = str(p.get('code') or '').strip()
    kind = str(p.get('type') or '').lower() or _guess_kind(code)
    if kind not in _TABLE_OF_KIND:
        raise ValueError(f'不支持的品种: {kind}')
    rows = db_module.query(
        f'SELECT trade_date, is_stage2, stage2_detail FROM {_TABLE_OF_KIND[kind]} '
        'WHERE stock_code = ? AND close > 0 ORDER BY trade_date DESC LIMIT 1', (code,))
    row = rows[0] if rows else {}
    return {
        'success': True, 'code': code, 'type': kind,
        'trade_date': row.get('trade_date'),
        'is_stage2': row.get('is_stage2'),
        'stage2_detail': row.get('stage2_detail'),
    }


# ===========================================================================
# 6. market:quoteSnapshot（单标的扁平 / codes 批量双形态）
# ===========================================================================
def _get_pinyin_initials(name: str) -> str:
    """照 get_pinyin_initials；pypinyin 缺失时返回空串（降级，不伪造）。"""
    if not _HAS_PYPINYIN or not name:
        return ''
    try:
        return ''.join(lazy_pinyin(name, style=Style.FIRST_LETTER)).lower()
    except Exception:
        return ''


def _quote_snapshot_one(code: str, kind: str = 'stock',
                        date: Optional[str] = None) -> Dict[str, Any]:
    kind = (kind or 'stock').lower()
    if kind not in _TABLE_OF_KIND:
        raise ValueError(f'不支持的品种: {kind}')
    where = ['stock_code = ?', 'close > 0']
    params: List[Any] = [code]
    if date:
        where.append('trade_date <= ?')
        params.append(date)
    rows = db_module.query(
        f'SELECT * FROM {_TABLE_OF_KIND[kind]} WHERE ' + ' AND '.join(where) +
        ' ORDER BY trade_date DESC LIMIT 2', params)
    row = rows[0] if rows else None
    if not row:
        return {
            'success': True, 'code': code, 'kind': kind, 'trade_date': None,
            'close': None, 'prev_close': None, 'change_pct': None, 'chg_pct': None,
            'high': None, 'open': None, 'low': None, 'avg': None, 'turnover': None,
            'volume': None, 'amount': None, 'market_cap': None, 'name': None,
        }

    close = _f(row.get('close'))
    high = _f(row.get('high'))
    open_price = _f(row.get('open'))
    low = _f(row.get('low'))
    amount = _f(row.get('amount'))
    raw_volume = _f(row.get('volume') if kind == 'index' else row.get('vol'))
    volume = raw_volume * 100 if raw_volume is not None and raw_volume > 0 else None

    total_shares = float_shares = None
    name = None
    if kind == 'stock':
        basics_rows = db_module.query(
            'SELECT stock_name, zongguben, liutongguben FROM stock_basics '
            'WHERE stock_code = ? LIMIT 1', (code,))
        basics = basics_rows[0] if basics_rows else {}
        name = basics.get('stock_name')
        total = _f(basics.get('zongguben'))
        floating = _f(basics.get('liutongguben'))
        total_shares = total if total and total > 0 else None
        float_shares = floating if floating and floating > 0 else None

    avg = None
    if kind != 'sector' and amount and volume and volume > 0:
        avg = round(amount / volume, 3)
    turnover = _f(row.get('turnover'))
    if turnover is None and volume and float_shares:
        turnover = round(volume / float_shares * 100, 2)
    market_cap = None
    if close and total_shares:
        market_cap = round(close * total_shares, 2)

    change_pct = _change_pct(row)
    prev_close = _f(rows[1].get('close')) if len(rows) > 1 else None
    if prev_close is None and close and change_pct is not None and change_pct > -100:
        prev_close = round(close / (1 + change_pct / 100), 3)

    return {
        'success': True, 'code': code, 'kind': kind,
        'trade_date': row.get('trade_date'),
        'close': close, 'prev_close': prev_close,
        'change_pct': change_pct, 'chg_pct': change_pct,
        'high': high, 'open': open_price, 'low': low, 'avg': avg,
        'turnover': turnover, 'volume': volume, 'amount': amount,
        'market_cap': market_cap, 'name': name,
    }


def get_quote_snapshot(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    date = _norm_date(p.get('date')) if p.get('date') else None
    if p.get('codes'):
        data: Dict[str, Any] = {}
        for item in p['codes']:
            if isinstance(item, dict):
                code = str(item.get('code') or '').strip()
                kind = item.get('kind') or item.get('marketType') or 'stock'
            else:
                code, kind = str(item).strip(), 'stock'
            snap = _quote_snapshot_one(code, kind, date)
            snap.pop('code', None)
            snap.pop('kind', None)
            data[code] = snap
        return {'success': True, 'date': date, 'data': data}
    if p.get('code'):
        snap = _quote_snapshot_one(
            str(p['code']).strip(),
            p.get('kind') or p.get('marketType') or 'stock', date)
        snap['date'] = date
        return snap
    return {'success': True, 'date': date, 'data': {}}


# ===========================================================================
# 7/8. market:indices / market:sectors
# ===========================================================================
def get_indices(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    mode = str(p.get('filter_mode') or 'all').lower()
    where: List[str] = []
    values: List[Any] = []
    keyword = p.get('keyword')
    if keyword:
        where.append('(code LIKE ? OR name LIKE ?)')
        kw = f'%{keyword}%'
        values.extend([kw, kw])
    if mode == 'enabled':
        where.append('(is_disable IS NULL OR is_disable = 0)')
    elif mode == 'disabled':
        where.append('is_disable = 1')
    sql = 'SELECT code, name, market, tdx_code FROM index_basics'
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY code ASC'
    return {'success': True, 'items': db_module.query(sql, values)}


def get_sectors(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    limit = _limit_of(p.get('limit'), 100)
    keyword = p.get('keyword')
    if keyword:
        rows = db_module.query(
            'SELECT code, name FROM sector_basics WHERE name LIKE ? '
            'ORDER BY code ASC LIMIT ?', (f'%{keyword}%', limit))
    else:
        rows = db_module.query(
            'SELECT code, name FROM sector_basics ORDER BY code ASC LIMIT ?', (limit,))
    return {'success': True, 'items': rows}


# ===========================================================================
# 9/10. market:search / market:searchStocks（SQL LIKE 模拟 $regex 子串匹配）
# ===========================================================================
def _search_basics(table: str, code_col: str, name_col: str, keyword: str,
                   code_limit: int, name_limit: int,
                   overall: Optional[int] = None) -> List[Dict]:
    kw = f'%{keyword}%'
    by_code = db_module.query(
        f'SELECT * FROM {table} WHERE {code_col} LIKE ? LIMIT ?', (kw, code_limit))
    by_name = db_module.query(
        f'SELECT * FROM {table} WHERE {name_col} LIKE ? LIMIT ?', (kw, name_limit))
    merged: List[Dict] = []
    seen = set()
    for row in by_code + by_name:
        code = row.get(code_col)
        if code in seen:
            continue
        seen.add(code)
        merged.append({'code': code, 'name': row.get(name_col)})
    return merged[:overall] if overall else merged


def get_search(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    keyword = str(p.get('keyword') or '').strip()
    limit = _limit_of(p.get('limit'), 15)
    if not keyword:
        return {'success': True, 'data': {'stocks': [], 'sectors': [],
                                          'etfs': [], 'indices': []}}
    return {
        'success': True,
        'data': {
            'stocks': _search_basics('stock_basics', 'stock_code', 'stock_name',
                                     keyword, 5, 10, limit),
            'sectors': _search_basics('sector_basics', 'code', 'name',
                                      keyword, 5, 10, min(limit, 10)),
            'etfs': _search_basics('etf_basics', 'code', 'name',
                                   keyword, 5, 10, limit),
            'indices': _search_basics('index_basics', 'code', 'name',
                                      keyword, 5, 10, min(limit, 10)),
        },
    }


def get_search_stocks(params: Dict = None) -> Dict[str, Any]:
    """照 api/stocks.py::search_stocks：代码/名称/拼音首字母，head(50)。"""
    p = params or {}
    keyword = str(p.get('keyword') or '').strip().lower()
    limit = _limit_of(p.get('limit'), 50, 50)
    rows = db_module.query(
        'SELECT stock_code, stock_name, market FROM stock_basics '
        'WHERE stock_code LIKE ? OR stock_name LIKE ? LIMIT ?',
        (f'%{keyword}%', f'%{keyword}%', limit))
    if _HAS_PYPINYIN and keyword:
        # 拼音首字母匹配：仅当本机装有 pypinyin 时生效（与上游依赖一致）。
        for row in db_module.query(
                'SELECT stock_code, stock_name, market FROM stock_basics'):
            if keyword in _get_pinyin_initials(row.get('stock_name') or ''):
                rows.append(row)
    seen = set()
    data = []
    for row in rows:
        code = row.get('stock_code')
        if code in seen:
            continue
        seen.add(code)
        data.append({'code': code, 'name': row.get('stock_name'),
                     'market': row.get('market')})
        if len(data) >= limit:
            break
    return {'success': True, 'total': len(data), 'data': data}


# ===========================================================================
# 11/12. 宽基份额监控 / 同步（照 etf_share_service.py）
# ===========================================================================
BROAD_BASE = [
    {'code': '510300', 'name': '沪深300ETF', 'exchange': 'SH',
     'benchmark': {'code': '000300', 'name': '沪深300'}},
    {'code': '510500', 'name': '中证500ETF', 'exchange': 'SH',
     'benchmark': {'code': '000905', 'name': '中证500'}},
    {'code': '588000', 'name': '科创50ETF', 'exchange': 'SH',
     'benchmark': {'code': '000688', 'name': '科创50'}},
    {'code': '159915', 'name': '创业板ETF', 'exchange': 'SZ',
     'benchmark': {'code': '399006', 'name': '创业板指'}},
]
BROAD_BASE_CODE_LIST = [item['code'] for item in BROAD_BASE]
CHANGE_WINDOWS = (1, 5, 20, 60)
_CALENDAR_INDEX = '000300'


def _share_series(codes: List[str], start: Optional[str],
                  end: Optional[str]) -> Dict[str, List[Dict]]:
    out: Dict[str, List[Dict]] = {c: [] for c in codes}
    if not codes:
        return out
    placeholders = ','.join('?' for _ in codes)
    sql = (f'SELECT code, trade_date, shares FROM etf_share_daily '
           f'WHERE code IN ({placeholders})')
    params: List[Any] = list(codes)
    if start:
        sql += ' AND trade_date >= ?'
        params.append(start)
    if end:
        sql += ' AND trade_date <= ?'
        params.append(end)
    sql += ' ORDER BY trade_date ASC'
    for row in db_module.query(sql, params):
        out.setdefault(row['code'], []).append({
            'trade_date': row['trade_date'], 'shares': _f(row.get('shares'))})
    return out


def _close_series(table: str, code: str, start: Optional[str],
                  end: Optional[str]) -> Dict[str, float]:
    sql = f'SELECT trade_date, close FROM {table} WHERE stock_code = ? AND close > 0'
    params: List[Any] = [code]
    if start:
        sql += ' AND trade_date >= ?'
        params.append(start)
    if end:
        sql += ' AND trade_date <= ?'
        params.append(end)
    sql += ' ORDER BY trade_date ASC'
    return {r['trade_date']: _f(r.get('close')) for r in db_module.query(sql, params)}


def _pct_change(values: List[Any], window: int) -> Optional[float]:
    if window <= 0 or len(values) <= window:
        return None
    last, prev = values[-1], values[-1 - window]
    if last is None or not prev:
        return None
    return round((last - prev) / prev * 100, 2)


def _inflow_yi(shares: List[Any], closes: List[Any], window: int) -> Optional[float]:
    if len(shares) <= window or len(closes) <= window:
        return None
    last, prev, price = shares[-1], shares[-1 - window], closes[-1]
    if last is None or prev is None or not price:
        return None
    return round((last - prev) * price / 1e8, 2)


def get_broad_base_monitor(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    start = _norm_date(p['start_date']) if p.get('start_date') else None
    end = _norm_date(p['end_date']) if p.get('end_date') else None
    ref_index = (str(p.get('index_code') or _CALENDAR_INDEX)).strip() or _CALENDAR_INDEX

    if not start or not end:
        probe = _share_series(BROAD_BASE_CODE_LIST, None, None)
        existing = sorted({r['trade_date'] for rows in probe.values() for r in rows})
        if not existing:
            return {
                'success': True, 'codes': BROAD_BASE, 'series': [], 'summary': [],
                'start_date': None, 'end_date': None, 'index_code': ref_index,
                'change_windows': list(CHANGE_WINDOWS),
                'updated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            }
        start = start or existing[0]
        end = end or existing[-1]

    shares_by_code = _share_series(BROAD_BASE_CODE_LIST, start, end)
    close_by_code = {code: _close_series('etf_daily', code, start, end)
                     for code in BROAD_BASE_CODE_LIST}
    index_codes: List[str] = []
    for item in BROAD_BASE:
        bench = item['benchmark']['code']
        if bench and bench not in index_codes:
            index_codes.append(bench)
    if ref_index not in index_codes:
        index_codes.append(ref_index)
    index_by_code = {bench: _close_series('index_daily', bench, start, end)
                     for bench in index_codes}

    all_dates = sorted({r['trade_date'] for rows in shares_by_code.values()
                        for r in rows})
    series: List[Dict] = []
    for trade_date in all_dates:
        point: Dict[str, Any] = {'trade_date': trade_date, 'shares': {},
                                 'close': {}, 'index': {}}
        for code in BROAD_BASE_CODE_LIST:
            for row in shares_by_code.get(code) or []:
                if row['trade_date'] == trade_date:
                    point['shares'][code] = row.get('shares')
                    break
            close = close_by_code.get(code, {}).get(trade_date)
            if close:
                point['close'][code] = close
        for bench, closes in index_by_code.items():
            value = closes.get(trade_date)
            if value:
                point['index'][bench] = value
        series.append(point)

    summary: List[Dict] = []
    for item in BROAD_BASE:
        code = item['code']
        shares = [pt['shares'].get(code) for pt in series]
        closes = [pt['close'].get(code) for pt in series]
        bench = item['benchmark']['code']
        bench_closes = [pt['index'].get(bench) for pt in series] if bench else []
        latest_shares = next((v for v in reversed(shares) if v), None)
        latest_close = next((v for v in reversed(closes) if v), None)
        entry: Dict[str, Any] = {
            'code': code, 'name': item['name'], 'exchange': item['exchange'],
            'benchmark': item['benchmark'],
            'shares': latest_shares, 'close': latest_close,
            'benchmark_close': next((v for v in reversed(bench_closes) if v), None),
            'shares_yi': round(latest_shares / 1e8, 2) if latest_shares else None,
            'scale_yi': (round(latest_shares * latest_close / 1e8, 2)
                         if latest_shares and latest_close else None),
            'benchmark_chg_20d': _pct_change(bench_closes, 20),
        }
        for window in CHANGE_WINDOWS:
            entry[f'chg_{window}d'] = _pct_change(shares, window)
            entry[f'inflow_{window}d'] = _inflow_yi(shares, closes, window)
        summary.append(entry)

    return {
        'success': True, 'codes': BROAD_BASE, 'series': series,
        'summary': summary, 'start_date': start, 'end_date': end,
        'index_code': ref_index, 'change_windows': list(CHANGE_WINDOWS),
        'updated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }


# --- 份额同步（1:1 照上游 etf_share_service.py::sync_missing）----------------
# 数据源 import 上游实际源码 app/data/sources/etf_share_source.py（工作区 untracked
# 但被 tag 1.0.0 的 etf_share_service.py 引用），已 1:1 移植为 python/etf_share_source.py。
try:
    import etf_share_source as _share_source
except ImportError:  # pragma: no cover - 打包缺失时降级为明确失败
    _share_source = None

_SSE_MAX_WORKERS = 6  # 上游 etf_share_service.py 默认值


def _share_meta(code: str) -> Dict:
    for item in BROAD_BASE:
        if item['code'] == code:
            return item
    codes = (_share_source.BROAD_BASE_CODES if _share_source else {})
    default = codes.get(code, ('', code))
    return {'code': code, 'name': default[1], 'exchange': default[0],
            'benchmark': {'code': '', 'name': ''}}


def _share_sse_codes(codes: List[str]) -> List[str]:
    table = (_share_source.BROAD_BASE_CODES if _share_source else {})
    return [c for c in codes if table.get(c, ('', ''))[0] == 'SH']


def _share_szse_codes(codes: List[str]) -> List[str]:
    table = (_share_source.BROAD_BASE_CODES if _share_source else {})
    return [c for c in codes if table.get(c, ('', ''))[0] == 'SZ']


def _share_rows_from_map(share_map: Dict[str, float], trade_date: str,
                         codes: List[str], source: str) -> List[Dict]:
    rows = []
    for code in codes:
        shares = share_map.get(code)
        if not shares:
            continue
        meta = _share_meta(code)
        rows.append({'code': code, 'trade_date': trade_date, 'shares': shares,
                     'exchange': meta['exchange'], 'name': meta['name'],
                     'source': source})
    return rows


def _share_bulk_upsert(rows: List[Dict]) -> int:
    """按 (code, trade_date) 幂等 upsert（上游 ETFShareRepository.bulk_upsert 的 SQLite 适配）。"""
    if not rows:
        return 0
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    ops = []
    for row in rows:
        code = str(row.get('code') or '').strip()
        trade_date = str(row.get('trade_date') or '').strip()
        shares = row.get('shares')
        if not code or len(trade_date) != 8 or not shares:
            continue
        ops.append({'sql': 'DELETE FROM etf_share_daily WHERE code=? AND trade_date=?',
                    'params': [code, trade_date]})
        ops.append({'sql': 'INSERT INTO etf_share_daily '
                           '(code,trade_date,shares,exchange,name,source,update_time) '
                           'VALUES (?,?,?,?,?,?,?)',
                    'params': [code, trade_date, float(shares), row.get('exchange') or '',
                               row.get('name') or '', row.get('source') or '', now]})
    if not ops:
        return 0
    db_module.execute_many(ops)
    return len(ops) // 2


def _share_missing_dates(code: str, dates: List[str]) -> List[str]:
    if not dates:
        return []
    have = {str(r['trade_date']) for r in db_module.query(
        'SELECT DISTINCT trade_date FROM etf_share_daily '
        'WHERE code=? AND trade_date>=? AND trade_date<=?',
        (code, min(dates), max(dates)))}
    return [d for d in dates if d not in have]


def _report_share_progress(progress_cb, phase: str, done: int, total: int):
    """照上游 _report_progress：回调异常不影响同步。"""
    if progress_cb is None:
        return
    try:
        progress_cb(phase, done, total)
    except Exception as exc:
        logger.warning('份额同步进度回调失败: %s', exc)


def sync_shares_missing(start_date: str, end_date: str,
                        codes: Optional[List[str]] = None,
                        workers: int = _SSE_MAX_WORKERS,
                        progress_cb=None,
                        fetch_sse=None, fetch_szse=None) -> Dict[str, Any]:
    """只补库内缺失的日期（可断点续跑）。1:1 照上游 etf_share_service.sync_missing。

    fetch_sse/fetch_szse 为可注入的数据源函数（默认 etf_share_source），便于离线对拍；
    签名与上游一致：fetch_sse(trade_date, codes)->{code:shares}；
    fetch_szse(code, start, end)->{'YYYYMMDD':shares}。
    """
    if _share_source is None and fetch_sse is None and fetch_szse is None:
        raise RuntimeError('etf_share_source 数据源不可用')
    sse_fn = fetch_sse or _share_source.fetch_sse_shares
    szse_fn = fetch_szse or _share_source.fetch_szse_shares

    code_list = list(codes or BROAD_BASE_CODE_LIST)
    dates = [str(r['trade_date']) for r in _query_daily(
        'index_daily', _CALENDAR_INDEX, start_date, end_date,
        desc=False, columns=['trade_date'])]
    if not dates:
        return {'trading_dates': 0, 'written': 0, 'per_code': {}}

    per_code: Dict[str, Dict] = {}
    written = 0

    # 深市：按缺失日期切块（每 30 天一块），逐块查询
    szse_codes = _share_szse_codes(code_list)
    szse_missing = {code: _share_missing_dates(code, dates) for code in szse_codes}
    szse_total = sum(len(v) for v in szse_missing.values())
    szse_done = 0
    _report_share_progress(progress_cb, 'szse', 0, szse_total)
    for code in szse_codes:
        missing = szse_missing.get(code) or []
        if not missing:
            per_code[code] = {'missing': 0, 'written': 0}
            continue
        written_code = 0
        cursor = 0
        while cursor < len(missing):
            chunk = missing[cursor:cursor + 30]
            cursor += 30
            try:
                series = szse_fn(code, chunk[0], chunk[-1])
            except Exception as exc:
                logger.warning('深市份额拉取失败 %s: %s', code, exc)
                szse_done += len(chunk)
                _report_share_progress(progress_cb, 'szse', szse_done, szse_total)
                continue
            rows = [{'code': code, 'trade_date': d, 'shares': series[d],
                     'exchange': 'SZ', 'name': _share_meta(code)['name'], 'source': 'szse'}
                    for d in chunk if d in series]
            written_code += _share_bulk_upsert(rows)
            szse_done += len(chunk)
            _report_share_progress(progress_cb, 'szse', szse_done, szse_total)
        written += written_code
        per_code[code] = {'missing': len(missing), 'written': written_code}

    # 沪市：缺失日期并集，逐日并发请求（一次覆盖多只沪市 ETF）
    sh_codes = _share_sse_codes(code_list)
    if sh_codes:
        missing_sets = {code: set(_share_missing_dates(code, dates)) for code in sh_codes}
        union_dates = sorted(set().union(*missing_sets.values())) if missing_sets else []
        for code in sh_codes:
            per_code[code] = {'missing': len(missing_sets.get(code, ())), 'written': 0}

        def _one(date_str):
            try:
                return date_str, sse_fn(date_str, sh_codes)
            except Exception as exc:
                logger.warning('上交所份额拉取失败 %s: %s', date_str, exc)
                return date_str, {}

        _report_share_progress(progress_cb, 'sse', 0, len(union_dates))
        sse_done = 0
        if union_dates:
            with __import__('concurrent.futures', fromlist=['ThreadPoolExecutor']).ThreadPoolExecutor(
                    max_workers=max(1, workers)) as pool:
                for date_str, share_map in pool.map(_one, union_dates):
                    sse_done += 1
                    _report_share_progress(progress_cb, 'sse', sse_done, len(union_dates))
                    if not share_map:
                        continue
                    rows = _share_rows_from_map(share_map, date_str, sh_codes, 'sse')
                    n = _share_bulk_upsert(rows)
                    written += n
                    for row in rows:
                        per_code.setdefault(row['code'], {'missing': 0, 'written': 0})
                        per_code[row['code']]['written'] += 1

    return {'trading_dates': len(dates), 'written': written, 'per_code': per_code}


def _run_broad_base_sync(task_id: str, start: str, end: str):
    """后台线程：真实抓取+落库，任务进度按 szse/sse 两步上报。"""
    try:
        def _cb(phase, done, total):
            idx = 0 if phase == 'szse' else 1
            task_service_module.update_progress(
                task_id, step_idx=idx, step_completed=done, step_total=max(1, total),
                current_stock_name=f'{phase} {done}/{total}')
            task_service_module.start_step(task_id, idx)

        result = sync_shares_missing(start, end, progress_cb=_cb)
        total = result['trading_dates']
        for idx in (0, 1):
            task_service_module.complete_step(task_id, idx,
                                              f'同步完成，共写入 {result["written"]} 条')
        task_service_module.complete_task(
            task_id, f'宽基份额同步完成：交易日 {total} 天，写入 {result["written"]} 条')
    except Exception as exc:
        logger.exception('宽基份额同步失败')
        task_service_module.fail_task(task_id, str(exc)[:200])


def get_broad_base_sync(params: Dict = None) -> Dict[str, Any]:
    p = params or {}
    end = _norm_date(p['end_date']) if p.get('end_date') else datetime.now().strftime('%Y%m%d')
    start = (_norm_date(p['start_date']) if p.get('start_date')
             else (datetime.now() - timedelta(days=15)).strftime('%Y%m%d'))
    steps = [
        {'key': 'szse', 'name': '同步深市份额', 'total_count': 1, 'completed_count': 0},
        {'key': 'sse', 'name': '同步沪市份额', 'total_count': 1, 'completed_count': 0},
    ]
    task_id = task_service_module.create_task('宽基份额同步', steps)
    threading.Thread(target=_run_broad_base_sync, args=(task_id, start, end),
                     daemon=True).start()
    return {
        'success': True, 'task_id': task_id, 'message': '宽基份额同步已启动',
        'start_date': start, 'end_date': end,
    }
