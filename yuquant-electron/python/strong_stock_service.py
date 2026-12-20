"""强势股票快照服务。

固定筛选口径与强势股票页一致：
  涨幅 > 4% · 三线红（RPS 五线中 ≥3 线 > 87） · 日红 · 周红 · 成交额 > 10 亿 · 换手率 2%~12%

- 第 6 步「计算强势和预警」调用 `snapshot_strong_stocks(trade_date)` 落快照；
- 页面 / GET /api/factors/stocks/strong 优先读快照（`get_strong_stocks`），
  快照不存在时回退实时筛选（保留原 /api/factors/stocks 筛选能力）。
"""
from __future__ import annotations
"""照搬上游 tag 1.0.1 app/server/services/strong_stock_service.py，仅做 import/Mongo→SQLite 适配；业务逻辑逐字保留。"""

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

from strong_stock_repository import get_strong_stock_repo

logger = logging.getLogger(__name__)

# 与前端 StrongStockPage.STRONG_STOCK_PARAMS 保持一致
STRONG_STOCK_PARAMS: Dict[str, Any] = {
    'filter_mode': 'enabled',
    'rps_red': 'three',
    'tdx_day': '红',
    'tdx_week': '红',
    'min_amount': 10,
    'min_chg_pct': 4,
    'min_turnover': 2,
    'max_turnover': 12,
}

SNAPSHOT_KEEP_DAYS = 90


def _shift_days(date_str: str, delta_days: int) -> str:
    try:
        dt = datetime.strptime(date_str, '%Y%m%d') + timedelta(days=delta_days)
        return dt.strftime('%Y%m%d')
    except Exception:
        return date_str


def _query_live(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """实时筛选（与 /api/factors/stocks 同口径）"""
    import list_pages

    class _StockFactory:
        def get_stock_list_with_quotes(self, **kw):
            return list_pages.get_stock_list(kw)

    def get_stock_factory():
        return _StockFactory()

    params = dict(STRONG_STOCK_PARAMS)
    result = get_stock_factory().get_stock_list_with_quotes(
        page=None,
        page_size=50,
        keyword=None,
        sort_by='change_pct',
        sort_order='desc',
        end_date=trade_date,
        **params,
    )
    items = result.get('items') or []
    return {
        'success': True,
        'total': result.get('total', len(items)),
        'items': items,
        'end_date': result.get('end_date'),
    }


def snapshot_strong_stocks(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """生成并落库某交易日的强势股票快照（按日期先删后写，幂等）。"""
    repo = get_strong_stock_repo()
    repo.ensure_indexes()

    result = _query_live(trade_date)
    eff_date = result.get('end_date') or trade_date
    items = result.get('items') or []
    if not eff_date:
        logger.warning('[强势股票快照] 无法确定快照交易日，跳过')
        return {'trade_date': None, 'written': 0, 'purged': 0}

    written = repo.replace_date(eff_date, items)
    cutoff = _shift_days(eff_date, -SNAPSHOT_KEEP_DAYS)
    purged = repo.purge_before(cutoff)
    logger.info(f'[强势股票快照] {eff_date} 写入 {written} 条，清理 {purged} 条历史')
    return {'trade_date': eff_date, 'written': written, 'purged': purged}


def get_strong_stocks(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """读取强势股票快照；没有快照的日期回退实时筛选。"""
    repo = get_strong_stock_repo()
    target = None
    if trade_date:
        try:
            target = list_pages._stock_trade_date_leq(None, trade_date)
        except Exception:
            target = trade_date
    else:
        target = repo.latest_date()

    if target:
        rows = repo.get_by_date(target)
        if rows:
            items = rows
            return {
                'success': True,
                'total': len(items),
                'items': items,
                'end_date': target,
                'from_snapshot': True,
            }

    live = _query_live(trade_date)
    live['from_snapshot'] = False
    return live
