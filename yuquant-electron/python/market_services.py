#!/usr/bin/env python3
"""桌面端市场复盘 / 市场分析 RPC 纪律（照搬上游 app/server/api/market_review.py 与
app/server/api/market_analysis.py 各端点的参数与返回值；仅去掉 FastAPI 路由层，
把 Query 默认值显式传给已移植的函数）。

命名与桌面 calendar_api 系列一致：marketReview:* / marketAnalysis:*。
上游以 HTTPException 返回的错误改为 ValueError（bridge 转成 JSON-RPC error message）。
"""
from typing import Any, Dict

from calendar_repos import HTTPException


def _call(fn, **kwargs):
    """调用上游端点函数，HTTPException → ValueError（保留 detail 原文）。"""
    try:
        return fn(**kwargs)
    except HTTPException as exc:
        raise ValueError(str(exc.detail if hasattr(exc, 'detail') else exc))


def _p(params, key, default=None):
    p = params or {}
    v = p.get(key)
    return default if v is None else v


def _rpc_date(params):
    p = params or {}
    d = p.get('date')
    return d if d else None


# ========== market-review ==========

def rpc_overview(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    return _call(mr.get_market_overview_endpoint, date=_rpc_date(params))


def rpc_signals(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    return _call(mr.get_market_signals_endpoint, date=_rpc_date(params))


def rpc_new_high_blocks(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    return _call(mr.get_new_high_blocks_endpoint, date=_rpc_date(params))


def rpc_low_position_sectors(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    return _call(mr.get_low_position_sectors, date=_rpc_date(params))


def rpc_active_sectors(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    return _call(mr.get_active_sectors, date=_rpc_date(params))


def rpc_base_data(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    p = params or {}
    return _call(
        mr.get_base_data,
        type=p.get('type'),
        period=_p(p, 'period', 'day'),
        index_code=p.get('index_code'),
        warmup=_p(p, 'warmup', 0),
        end_date=p.get('end_date'),
    )


def rpc_index_ratio(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    p = params or {}
    return _call(
        mr.get_index_ratio_endpoint,
        numerator=_p(p, 'numerator', '399006'),
        denominator=_p(p, 'denominator', '000922'),
        index_code=_p(p, 'index_code', '000001'),
        period=_p(p, 'period', 'day'),
        end_date=p.get('end_date'),
    )


def rpc_ai_analysis(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    return _call(mr.get_ai_analysis, date=_rpc_date(params))


def rpc_generate_ai_analysis(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    return _call(mr.generate_ai_analysis, date=_rpc_date(params))


def rpc_ai_input_data(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    p = params or {}
    return _call(mr.get_ai_input_data, date=p.get('date'))


def rpc_group_stats(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    return _call(mr.get_group_stats, date=_rpc_date(params))


def rpc_sector_detail(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    p = params or {}
    code = p.get('sector_code') or p.get('sectorCode') or p.get('code')
    return _call(mr.get_sector_detail, sector_code=code)


def rpc_status_badge(params: Dict = None) -> Dict[str, Any]:
    import market_review as mr
    p = params or {}
    return _call(mr.get_status_badge, code=_p(p, 'code', '000001'))


# ========== market_analysis ==========

def rpc_get_analysis(params: Dict = None) -> Dict[str, Any]:
    import market_analysis as ma
    p = params or {}
    rps_period = p.get('rps_period')
    try:
        rps_period = int(rps_period) if rps_period is not None else 20
    except (TypeError, ValueError):
        rps_period = 20
    return _call(
        ma.get_market_analysis,
        date=_rpc_date(p),
        mode=_p(p, 'mode', 'sector'),
        rps_period=rps_period,
    )


def rpc_get_bubble(params: Dict = None) -> Dict[str, Any]:
    import market_analysis as ma
    p = params or {}
    rps_period = p.get('rps_period')
    try:
        rps_period = int(rps_period) if rps_period is not None else 20
    except (TypeError, ValueError):
        rps_period = 20
    return _call(
        ma.get_market_bubble,
        date=_rpc_date(p),
        mode=_p(p, 'mode', 'sector'),
        rps_period=rps_period,
    )


def rpc_get_active_pool(params: Dict = None) -> Dict[str, Any]:
    import market_analysis as ma
    return _call(ma.get_active_stock_pool, date=_rpc_date(params))
