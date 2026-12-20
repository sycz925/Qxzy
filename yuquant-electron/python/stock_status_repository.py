"""
Stock Status Repository - 个股日/周/月通达信状态（红/绿/蓝）数据访问层
"""
from datetime import datetime as _dt
from typing import Dict, Iterable, List, Optional

from calendar_db import BaseRepository


class StockStatusRepository(BaseRepository):
    """个股通达信状态：每个 (code, trade_date) 一行，字段 day/week/month/tdx_status"""

    def __init__(self):
        super().__init__('stock_status_daily')

    # 分批上限：一次性 64 万条 upsert 会把连接堵死，且没有索引时退化成全表扫描
    BATCH_SIZE = 5000

    def ensure_indexes(self) -> None:
        """SQLite 端主键 (type, code, trade_date) 与筛选索引已由 db.py schema 建立"""
        return

    def bulk_upsert(self, rows: List[Dict]) -> int:
        """按 (code, trade_date) 幂等写入（SQLite 逐行 upsert），返回写入条数"""
        if not rows:
            return 0

        now = _dt.now()
        written = 0
        for row in rows:
            code = str(row.get('code') or '').strip()
            trade_date = str(row.get('trade_date') or '').strip()
            if not code or len(trade_date) != 8:
                continue
            day = row.get('day') or '蓝'
            week = row.get('week') or '蓝'
            month = row.get('month') or '蓝'
            kind = row.get('type') or 'stock'
            self.collection.update_one(
                {'type': kind, 'code': code, 'trade_date': trade_date},
                {'$set': {
                    'type': kind,
                    'code': code,
                    'trade_date': trade_date,
                    'day': day,
                    'week': week,
                    'month': month,
                    'tdx_status': f'日{day}周{week}月{month}',
                    'update_time': now,
                }},
                upsert=True,
            )
            written += 1
        return written

    def get_map(self, trade_date: Optional[str] = None, kind: str = 'stock') -> Dict[str, Dict]:
        """返回 {code: {day, week, month, tdx_status}}；trade_date 为空取最新一天"""
        if not trade_date:
            trade_date = self.get_latest_trade_date(kind=kind)
        if not trade_date:
            return {}
        cursor = self.collection.find(
            {'type': kind, 'trade_date': trade_date},
            {'_id': 0, 'code': 1, 'day': 1, 'week': 1, 'month': 1, 'tdx_status': 1},
        )
        return {d['code']: d for d in cursor}

    def get_codes_by_status(
        self,
        day: Optional[str] = None,
        week: Optional[str] = None,
        month: Optional[str] = None,
        trade_date: Optional[str] = None,
        kind: str = 'stock',
    ) -> set:
        """按日/周/月状态筛选代码集合（值取 红/绿/蓝）"""
        if not trade_date:
            trade_date = self.get_latest_trade_date(kind=kind)
        if not trade_date:
            return set()
        query: Dict[str, str] = {'type': kind, 'trade_date': trade_date}
        if day:
            query['day'] = day
        if week:
            query['week'] = week
        if month:
            query['month'] = month
        return {d['code'] for d in self.collection.find(query, {'_id': 0, 'code': 1})}

    def get_latest_trade_date(self, kind: str = 'stock') -> Optional[str]:
        doc = self.collection.find_one(
            {'type': kind}, {'_id': 0, 'trade_date': 1}, sort=[('trade_date', -1)]
        )
        return doc['trade_date'] if doc else None

    def existing_dates(self, start_date: str, end_date: str, kind: str = 'stock') -> set:
        """区间内已有状态的交易日集合"""
        return {
            d['trade_date']
            for d in self.collection.find(
                {'type': kind, 'trade_date': {'$gte': start_date, '$lte': end_date}},
                {'_id': 0, 'trade_date': 1},
            )
        }

    def count_on(self, trade_date: str, kind: str = 'stock') -> int:
        return self.collection.count_documents({'type': kind, 'trade_date': trade_date})

    def get_latest_update_time(self, trade_date: str, kinds=None):
        """该交易日状态行的最新写入时间（本地 naive datetime）；没有返回 None"""
        query = {'trade_date': str(trade_date)}
        if kinds:
            query['type'] = {'$in': list(kinds)}
        doc = self.collection.find_one(
            query, {'_id': 0, 'update_time': 1}, sort=[('update_time', -1)]
        )
        value = doc.get('update_time') if doc else None
        if isinstance(value, str):
            try:
                value = _dt.fromisoformat(value)
            except ValueError:
                return None
        return value

    def get_history(self, code: str, start_date: str, end_date: str,
                    kind: str = 'stock') -> List[Dict]:
        cursor = self.collection.find(
            {'type': kind, 'code': code, 'trade_date': {'$gte': start_date, '$lte': end_date}},
            {'_id': 0, 'trade_date': 1, 'day': 1, 'week': 1, 'month': 1, 'tdx_status': 1},
        ).sort('trade_date', 1)
        return list(cursor)

    def get_on(self, code: str, trade_date: str, kind: str = 'stock') -> Optional[Dict]:
        """取某只标的在某一天的状态 {day, week, month, tdx_status}；没有返回 None"""
        if not code or not trade_date:
            return None
        return self.collection.find_one(
            {'type': kind, 'code': code, 'trade_date': trade_date},
            {'_id': 0, 'day': 1, 'week': 1, 'month': 1, 'tdx_status': 1},
        )


_repo = None


def get_stock_status_repo() -> StockStatusRepository:
    """单例（对应上游 app/server/repositories/__init__.py:195）"""
    global _repo
    if _repo is None:
        _repo = StockStatusRepository()
    return _repo
