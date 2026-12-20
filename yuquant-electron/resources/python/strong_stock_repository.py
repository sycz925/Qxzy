"""强势股票每日快照。

一张小表 `strong_stock_daily`，每个交易日按固定筛选口径
（涨幅 > 4%、三线红、日红、周红、成交额 > 10 亿、换手率 2%~12%）
落一份快照，页面/接口优先读快照，避免每次打开页面都现算全市场。

    {trade_date, code, name, market, close, change_pct, chg_5d, amount,
     turnover, rps_10, rps_20, rps_50, rps_120, rps_250, is_stage2,
     tdx_status, tdx_day, tdx_week, tdx_month, rank, update_time}
"""
from __future__ import annotations
"""照搬上游 tag 1.0.1 app/server/repositories/strong_stock_repository.py，仅做 import/Mongo→SQLite 适配；业务逻辑逐字保留。"""

from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from calendar_db import get_db

COLLECTION = 'strong_stock_daily'


class StrongStockRepository:
    @property
    def collection(self):
        return get_db()[COLLECTION]

    def ensure_indexes(self) -> None:
        try:
            self.collection.create_index([('trade_date', 1), ('code', 1)], unique=True, name='date_code_unique')
            self.collection.create_index([('trade_date', -1)], name='date_desc')
        except Exception:  # 索引已存在/权限问题都不影响读写
            pass

    def replace_date(self, trade_date: str, rows: Iterable[Dict[str, Any]]) -> int:
        """按日期先删后写，返回写入条数。"""
        rows = list(rows)
        now = datetime.now().isoformat(timespec='seconds')
        docs = []
        for rank, row in enumerate(rows, start=1):
            doc = dict(row)
            code = doc.pop('code', None)
            if not code:
                continue
            doc['code'] = code
            doc['trade_date'] = trade_date
            doc['rank'] = rank
            doc['update_time'] = now
            docs.append(doc)
        coll = self.collection
        coll.delete_many({'trade_date': trade_date})
        if docs:
            coll.insert_many(docs)
        return len(docs)

    def get_by_date(self, trade_date: str) -> List[Dict[str, Any]]:
        """按 rank 升序返回当日快照"""
        if not trade_date:
            return []
        return list(self.collection.find(
            {'trade_date': trade_date}, {'_id': 0}
        ).sort([('rank', 1), ('code', 1)]))

    def existing_dates(self, trade_dates: List[str]) -> set:
        dates = [d for d in (trade_dates or []) if d]
        if not dates:
            return set()
        return set(self.collection.distinct('trade_date', {'trade_date': {'$in': dates}}))

    def purge_before(self, cutoff_date: str) -> int:
        """删除 cutoff_date 之前的行（历史只留近 3 个月）。返回删除条数。"""
        if not cutoff_date:
            return 0
        res = self.collection.delete_many({'trade_date': {'$lt': cutoff_date}})
        return res.deleted_count

    def latest_date(self) -> Optional[str]:
        row = self.collection.find_one({}, {'_id': 0, 'trade_date': 1}, sort=[('trade_date', -1)])
        return row.get('trade_date') if row else None


_repo: Optional[StrongStockRepository] = None


def get_strong_stock_repo() -> StrongStockRepository:
    global _repo
    if _repo is None:
        _repo = StrongStockRepository()
    return _repo
