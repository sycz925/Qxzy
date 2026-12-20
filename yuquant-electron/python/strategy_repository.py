"""策略数据访问：指数日线、新高强力板块、板块 RPS、ETF 日线。

services 层不直连集合（AGENTS.md §7），策略回测所需的读取全部收敛在这里。
"""
from typing import Dict, List, Optional

ASCENDING = 1  # sqlite 升序（照搬 pymongo.ASCENDING 语义）

from calendar_db import get_db


class StrategyRepository:
    """策略回测用到的只读查询。"""

    def _db(self):
        return get_db()

    def get_etf_bars(self, code: str, start: str, end: Optional[str] = None) -> List[Dict]:
        """ETF 日线（升序，trade_date / high / low / close）"""
        query: Dict = {'stock_code': code, 'close': {'$gt': 0}, 'trade_date': {'$gte': start}}
        if end:
            query['trade_date']['$lte'] = end
        return list(self._db()['etf_daily'].find(
            query, {'_id': 0, 'trade_date': 1, 'high': 1, 'low': 1, 'close': 1},
        ).sort('trade_date', ASCENDING))

    def get_index_chg_pct(self, code: str, dates: List[str]) -> Dict[str, float]:
        """指数日涨跌幅（%）：{trade_date: chg_pct}"""
        if not dates:
            return {}
        out: Dict[str, float] = {}
        for doc in self._db()['index_daily'].find(
            {'stock_code': code, 'trade_date': {'$in': list(dates)}},
            {'_id': 0, 'trade_date': 1, 'chg_pct': 1},
        ):
            if doc.get('chg_pct') is not None:
                out[doc['trade_date']] = float(doc['chg_pct'])
        return out

    def get_index_closes(self, code: str, start: str, end: Optional[str] = None) -> Dict[str, float]:
        """指数日收盘价：{trade_date: close}（升序无关的 dict）"""
        query: Dict = {'stock_code': code, 'close': {'$gt': 0}, 'trade_date': {'$gte': start}}
        if end:
            query['trade_date']['$lte'] = end
        out: Dict[str, float] = {}
        for doc in self._db()['index_daily'].find(
            query, {'_id': 0, 'trade_date': 1, 'close': 1},
        ):
            if doc.get('close'):
                out[doc['trade_date']] = float(doc['close'])
        return out

    def get_new_high_industries(self, dates: List[str]) -> Dict[str, List[str]]:
        """按日期读 market_daily 新高强力板块的行业名（clusters 全量，按股数倒序）"""
        if not dates:
            return {}
        out: Dict[str, List[str]] = {}
        for doc in self._db()['market_daily'].find(
            {'trade_date': {'$in': list(dates)}},
            {'_id': 0, 'trade_date': 1,
             'new_high.clusters.industry': 1, 'new_high.clusters.count': 1},
        ):
            clusters = (doc.get('new_high') or {}).get('clusters') or []
            ranked = sorted(
                (c for c in clusters if c.get('industry')),
                key=lambda c: (-(c.get('count') or 0), c.get('industry')),
            )
            out[doc['trade_date']] = [c['industry'] for c in ranked]
        return out

    def get_sector_codes(self, names: List[str]) -> Dict[str, str]:
        """启用板块 name -> code"""
        if not names:
            return {}
        out: Dict[str, str] = {}
        for doc in self._db()['sector_basics'].find(
            {'is_disable': {'$ne': True}, 'stock_count': {'$gt': 0},
             'name': {'$in': list(names)}},
            {'_id': 0, 'code': 1, 'name': 1},
        ):
            out[doc.get('name') or doc['code']] = doc['code']
        return out

    def get_sector_rps(self, codes: List[str], dates: List[str]) -> Dict[str, Dict[str, Dict]]:
        """{日期: {板块代码: {rps_10..rps_250}}}"""
        if not codes or not dates:
            return {}
        out: Dict[str, Dict[str, Dict]] = {}
        for doc in self._db()['sector_daily'].find(
            {'trade_date': {'$in': list(dates)}, 'stock_code': {'$in': list(codes)}},
            {'_id': 0, 'stock_code': 1, 'trade_date': 1,
             'rps_10': 1, 'rps_20': 1, 'rps_50': 1, 'rps_120': 1, 'rps_250': 1},
        ):
            out.setdefault(doc['trade_date'], {})[doc['stock_code']] = {
                'rps_10': doc.get('rps_10'), 'rps_20': doc.get('rps_20'),
                'rps_50': doc.get('rps_50'), 'rps_120': doc.get('rps_120'),
                'rps_250': doc.get('rps_250'),
            }
        return out


_strategy_repo: Optional[StrategyRepository] = None


def get_strategy_repo() -> StrategyRepository:
    """获取策略仓库单例"""
    global _strategy_repo
    if _strategy_repo is None:
        _strategy_repo = StrategyRepository()
    return _strategy_repo
