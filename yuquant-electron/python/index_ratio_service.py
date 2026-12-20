#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/index_ratio_service.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""指数比值走势（如 创业板指 / 中证红利）+ 大盘指数叠加。

用于判断市场风格：比值上行 = 成长风格占优，下行 = 红利/价值占优。
只读索引日线，不做落库；周/月/季/年按「区间最后一个交易日」聚合，
与 /api/market-review/base-data 的口径保持一致。
"""
import logging
from datetime import date as _date
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# 与 base-data 一致：日 250、周 200、月 150、季 120、年 40 个点
PERIOD_POINTS = {'day': 250, 'week': 200, 'month': 150, 'quarter': 120, 'year': 40}
SUPPORTED_PERIODS = tuple(PERIOD_POINTS.keys())

DEFAULT_NUMERATOR = '399006'    # 创业板指
DEFAULT_DENOMINATOR = '000922'  # 中证红利
DEFAULT_INDEX = '000001'        # 上证指数


def _period_key(trade_date: str, period: str) -> str:
    s = str(trade_date)
    y, m, d = int(s[0:4]), int(s[4:6]), int(s[6:8])
    if period == 'week':
        iso_year, iso_week, _ = _date(y, m, d).isocalendar()
        return f'{iso_year}W{iso_week:02d}'
    if period == 'month':
        return f'{y}-{m:02d}'
    if period == 'quarter':
        return f'{y}Q{(m - 1) // 3 + 1}'
    if period == 'year':
        return f'{y}'
    return s


def _normalize_index_value(closes: List[float]) -> List[Optional[float]]:
    """把叠加指数归一化到 20~80，和页面其它图表（cr5/ma/bti）右边轴口径一致。"""
    valid = [c for c in closes if c is not None and c > 0]
    if not valid:
        return [None for _ in closes]
    lo, hi = min(valid), max(valid)
    if hi <= lo:
        return [50.0 for _ in closes]
    return [
        round(20 + (c - lo) / (hi - lo) * 60, 1) if c is not None and c > 0 else None
        for c in closes
    ]


def get_index_ratio(
    numerator: str = DEFAULT_NUMERATOR,
    denominator: str = DEFAULT_DENOMINATOR,
    index_code: str = DEFAULT_INDEX,
    period: str = 'day',
    end_date: Optional[str] = None,
    repo=None,
) -> Dict:
    """返回 {success, points, latest, range, ...}；任何一个指数缺数据时 points 为空。"""
    from calendar_repos import get_index_repo

    period = (period or 'day').strip().lower()
    if period not in PERIOD_POINTS:
        raise ValueError(f'不支持的周期 {period}')

    repo = repo or get_index_repo()
    num_rows = repo.get_close_series(numerator, end_date=end_date) or []
    den_rows = repo.get_close_series(denominator, end_date=end_date) or []
    idx_rows = repo.get_close_series(index_code, end_date=end_date) or [] if index_code else []

    num_map = {str(r['trade_date']): r['close'] for r in num_rows if r.get('close')}
    den_map = {str(r['trade_date']): r['close'] for r in den_rows if r.get('close')}
    idx_map = {str(r['trade_date']): r['close'] for r in idx_rows if r.get('close')}

    dates = sorted(set(num_map) & set(den_map))
    raw_points = []
    for trade_date in dates:
        n, dd = num_map[trade_date], den_map[trade_date]
        if not n or not dd:
            continue
        raw_points.append({
            'date': trade_date,
            'num_close': round(float(n), 4),
            'den_close': round(float(dd), 4),
            'ratio': round(float(n) / float(dd), 4),
            'index_raw': round(float(idx_map[trade_date]), 4) if trade_date in idx_map else None,
        })

    # 周期聚合：取区间最后一个交易日
    # date 字段统一换成周期键（2026W48 / 2026-11 / 2026Q4 / 2026），与新高低指数 X 轴口径一致；
    # 真实交易日保留在 trade_date 里。
    if period != 'day':
        buckets: Dict[str, Dict] = {}
        for point in raw_points:
            key = _period_key(point['date'], period)
            buckets[key] = {**point, 'date': key, 'trade_date': point['date']}
        points = [buckets[k] for k in sorted(buckets)]
        if period == 'week':
            # 周标签：直接用该周最后一个交易日（20261120），与 base-data 口径一致
            for point in points:
                if point.get('trade_date'):
                    point['date_label'] = point['trade_date']
    else:
        points = raw_points

    limit = PERIOD_POINTS[period]
    points = points[-limit:]

    if points:
        base = points[0]['ratio'] or 0
        for point in points:
            point['ratio_chg'] = (
                round((point['ratio'] - base) / base * 100, 2) if base else None
            )
        normalized = _normalize_index_value([p['index_raw'] for p in points])
        for point, value in zip(points, normalized):
            point['index_value'] = value

    latest = points[-1] if points else None
    return {
        'success': bool(points),
        'numerator': numerator,
        'denominator': denominator,
        'index_code': index_code,
        'period': period,
        'points': points,
        'latest': latest,
        'range': {'start': points[0]['date'], 'end': points[-1]['date']} if points else None,
    }
