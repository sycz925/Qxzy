"""
Watchlist Repository - 重点关注列表数据访问层

照搬上游 tag 1.0.0 app/server/repositories/watchlist_repository.py（工作区实际文件，tag 未跟踪）。
仅做 MongoDB→SQLite 存储适配：get_db/get_collection 由 calendar_db 提供，
pymongo.UpdateOne/DuplicateKeyError 由 calendar_db 同名替代类提供；表 watchlist 已由 db.py SCHEMA_SQL 建立。
"""
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from calendar_db import get_db, DuplicateKeyError, UpdateOne
from calendar_db import BaseRepository  # noqa: F401  （此处未直接用，保持与上游 import 结构一致）

# 与上游 app/data/db.py COLLECTION_MAP 一致
_COLLECTION_MAP = {
    'stock': 'stock_daily',
    'sector': 'sector_daily',
    'index': 'index_daily',
    'etf': 'etf_daily',
}


def _get_collection(data_type: str):
    coll_name = _COLLECTION_MAP.get(data_type)
    if not coll_name:
        raise ValueError(f"未知数据类型: {data_type}")
    return get_db()[coll_name]


# 列表行情字段投影（与 /etf 一致；路由层不再持有该常量）
_QUOTE_FIELDS = {
    'close': 1, 'chg_pct': 1, 'chg_5d': 1, 'chg_10d': 1, 'chg_20d': 1,
    'chg_50d': 1, 'chg_120d': 1, 'rps_10': 1, 'rps_50': 1, 'rps_120': 1,
    'is_stage2': 1, 'stage2_detail': 1, '_id': 0,
}


class WatchlistRepository(BaseRepository):
    """重点关注列表数据访问（watchlist 集合 + 行情解析）"""

    def __init__(self):
        super().__init__('watchlist')

    def list_entries(self) -> List[Dict]:
        """返回全部关注条目（按创建时间升序）"""
        return list(self.collection.find({}, {'_id': 0}).sort('created_at', 1))

    def resolve_entry(self, entry: Dict) -> Dict:
        """解析条目为基础信息 + 最新行情，返回字段名与 WatchlistItem 对齐的 dict"""
        code = entry['code']
        typ = entry.get('type', 'etf')
        if typ == 'etf':
            basic = get_db()['etf_basics'].find_one({'code': code}, {'_id': 0, 'name': 1})
            name = basic['name'] if basic else code
            coll = _get_collection('etf')
        elif typ == 'sector':
            basic = get_db()['sector_basics'].find_one({'code': code}, {'_id': 0, 'name': 1})
            name = basic['name'] if basic else code
            coll = _get_collection('sector')
        else:
            basic = get_db()['stock_basics'].find_one({'stock_code': code}, {'_id': 0, 'stock_name': 1})
            name = basic['stock_name'] if basic else code
            coll = _get_collection('stock')

        latest = coll.find_one(
            {'stock_code': code, 'close': {'$gt': 0}},
            sort=[('trade_date', -1)],
            projection=_QUOTE_FIELDS,
        )

        result = {'code': code, 'name': name, 'type': typ, 'tdx_status': entry.get('tdx_status'),
                  'mark': entry.get('mark') or None}
        if latest:
            result['close'] = latest.get('close')
            result['change_pct'] = latest.get('chg_pct')  # DB 字段 chg_pct → 模型字段 change_pct
            for k in ('chg_5d', 'chg_10d', 'chg_20d', 'chg_50d', 'chg_120d', 'rps_10', 'rps_50', 'rps_120',
                      'is_stage2', 'stage2_detail'):
                result[k] = latest.get(k)
        return result

    def find_type(self, code: str) -> Optional[str]:
        """识别代码类型（etf/stock/sector），未找到返回 None"""
        db = get_db()
        if db['etf_basics'].find_one({'code': code}, {'_id': 1}):
            return 'etf'
        if db['stock_basics'].find_one({'stock_code': code}, {'_id': 1}):
            return 'stock'
        if db['sector_basics'].find_one({'code': code}, {'_id': 1}):
            return 'sector'
        return None

    def add(self, code: str, typ: str):
        """插入一条关注记录"""
        return self.collection.insert_one({'code': code, 'type': typ, 'created_at': datetime.now()})

    def set_mark(self, code: str, mark: Optional[str]) -> bool:
        """写/清自定义标记（传空则删字段），返回是否命中该条目"""
        if mark:
            res = self.collection.update_one({'code': code}, {'$set': {'mark': mark}})
        else:
            res = self.collection.update_one({'code': code}, {'$unset': {'mark': ''}})
        return res.matched_count > 0

    def bulk_set_marks(self, pairs: List[Tuple[str, str]]) -> int:
        """批量写标记（只更新已存在的条目），返回实际写入条数"""
        if not pairs:
            return 0
        ops = [UpdateOne({'code': code}, {'$set': {'mark': mark}}) for code, mark in pairs if mark]
        if not ops:
            return 0
        res = self.collection.bulk_write(ops, ordered=False)
        return res.matched_count

    def remove(self, code: str) -> int:
        """删除一条关注记录，返回删除数"""
        return self.collection.delete_one({'code': code}).deleted_count


_repo = None


def get_watchlist_repo() -> WatchlistRepository:
    global _repo
    if _repo is None:
        _repo = WatchlistRepository()
    return _repo
