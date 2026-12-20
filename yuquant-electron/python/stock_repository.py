#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/repositories/stock_repository.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""
Stock Repository - 股票数据访问层
"""
from typing import Dict, List, Optional
from calendar_db import BaseRepository


class StockRepository(BaseRepository):
    """股票基础信息和日线数据仓库"""
    
    def __init__(self):
        super().__init__('stock_basics')
    
    @property
    def daily(self):
        """获取日线数据集合"""
        from calendar_db import get_db
        return get_db()['stock_daily']
    
    def get_enabled_codes(self) -> List[str]:
        """获取所有启用的股票代码"""
        return [
            doc['stock_code'] for doc in self.collection.find(
                {'is_disable': {'$ne': True}},
                {'_id': 0, 'stock_code': 1}
            )
        ]

    def get_disabled_codes(self) -> set:
        """获取所有禁用股票的代码集合"""
        return {
            doc['stock_code'] for doc in self.collection.find(
                {'is_disable': True},
                {'_id': 0, 'stock_code': 1}
            )
        }

    def get_all_codes(self) -> set:
        """获取所有股票代码集合"""
        return {
            doc.get('stock_code', '') for doc in self.collection.find(
                {}, {'_id': 0, 'stock_code': 1}
            )
        }
    
    def get_enabled_list(self) -> List[Dict]:
        """获取所有启用的股票列表"""
        return list(self.collection.find(
            {'is_disable': {'$ne': True}},
            {'_id': 0, 'stock_code': 1, 'stock_name': 1, 'market': 1}
        ))
    
    def get_by_code(self, stock_code: str) -> Optional[Dict]:
        """根据股票代码获取股票信息"""
        return self.collection.find_one(
            {'stock_code': stock_code},
            {'_id': 0}
        )
    
    def search(self, keyword: str) -> List[Dict]:
        """搜索股票（代码、名称）"""
        return list(self.collection.find(
            {'$or': [
                {'stock_code': {'$regex': keyword, '$options': 'i'}},
                {'stock_name': {'$regex': keyword, '$options': 'i'}}
            ]},
            {'_id': 0, 'stock_code': 1, 'stock_name': 1, 'market': 1}
        ).limit(50))
    
    def get_latest_bars(self, code: str, limit: int = 1) -> List[Dict]:
        """最近 N 根日线（含成交量/成交额，供行情快照用；倒序）"""
        return list(self.daily.find(
            {'stock_code': code, 'close': {'$gt': 0}},
            {'_id': 0},
        ).sort('trade_date', -1).limit(max(1, int(limit))))

    def get_latest_bar(self, code: str) -> Optional[Dict]:
        """最新一根日线"""
        rows = self.get_latest_bars(code, limit=1)
        return rows[0] if rows else None

    def get_daily_data(self, stock_code: str, start_date: Optional[str] = None,
                       end_date: Optional[str] = None, limit: int = 100) -> List[Dict]:
        """获取股票日线数据"""
        query = {'stock_code': stock_code, 'close': {'$gt': 0}}
        if start_date:
            query['trade_date'] = {'$gte': start_date}
        if end_date:
            query.setdefault('trade_date', {})['$lte'] = end_date
        
        return list(self.daily.find(
            query,
            {'_id': 0}
        ).sort('trade_date', -1).limit(limit))
    
    def get_latest_trade_date(self, codes: Optional[List[str]] = None) -> Optional[str]:
        """获取最新交易日（可按 codes 探测）"""
        query = {'close': {'$gt': 0}}
        if codes:
            query['stock_code'] = {'$in': list(codes[:1])}
        latest = self.daily.find_one(
            query, sort=[('trade_date', -1)], projection={'trade_date': 1, '_id': 0})
        return latest['trade_date'] if latest else None
    
    def get_daily_quotes(self, codes: List[str], trade_date: str, projection: Dict) -> List[Dict]:
        """获取指定交易日的成分股行情"""
        return list(self.daily.find(
            {'stock_code': {'$in': list(codes)}, 'trade_date': trade_date, 'close': {'$gt': 0}},
            projection
        ))

    def get_all_quotes_by_date(self, trade_date: str, projection: Dict) -> List[Dict]:
        """获取指定交易日的全市场行情（不限代码，过滤 close>0）"""
        return list(self.daily.find(
            {'trade_date': trade_date, 'close': {'$gt': 0}},
            projection
        ))

    def get_trade_date_leq(self, codes: Optional[List[str]], date: str) -> Optional[str]:
        """获取 <= date 的最近交易日（可按 codes 探测，区间终点对齐用）"""
        query: Dict = {'close': {'$gt': 0}, 'trade_date': {'$lte': date}}
        if codes:
            query['stock_code'] = {'$in': list(codes[:1])}
        latest = self.daily.find_one(
            query, sort=[('trade_date', -1)], projection={'trade_date': 1, '_id': 0})
        return latest['trade_date'] if latest else None

    def get_closes_by_date(self, codes: List[str], trade_date: str) -> Dict[str, float]:
        """获取指定交易日各成分股收盘价 {stock_code: close}"""
        return {
            d['stock_code']: d['close']
            for d in self.daily.find(
                {'stock_code': {'$in': list(codes)}, 'trade_date': trade_date,
                 'close': {'$gt': 0}},
                {'_id': 0, 'stock_code': 1, 'close': 1},
            )
            if d.get('close')
        }

    def get_stage2_codes(self, trade_date: str, is_stage2: bool = True) -> List[str]:
        """获取某交易日二阶段状态为 is_stage2 的股票代码"""
        return [
            d['stock_code'] for d in self.daily.find(
                {'trade_date': trade_date, 'is_stage2': is_stage2},
                {'_id': 0, 'stock_code': 1},
            )
        ]

    def get_latest_stage2_codes(self, is_stage2: bool = True) -> List[str]:
        """获取最新交易日二阶段状态为 is_stage2 的股票代码"""
        latest = self.get_latest_trade_date()
        if not latest:
            return []
        return self.get_stage2_codes(latest, is_stage2)

    def get_latest_stage2_map(self) -> Dict[str, bool]:
        """获取最新交易日的二阶段映射 {stock_code: is_stage2}"""
        latest = self.get_latest_trade_date()
        if not latest:
            return {}
        return {
            d['stock_code']: bool(d.get('is_stage2'))
            for d in self.daily.find(
                {'trade_date': latest, 'is_stage2': {'$exists': True}},
                {'_id': 0, 'stock_code': 1, 'is_stage2': 1},
            )
        }

    def get_latest_stage2(self, code: str) -> Optional[Dict]:
        """获取个股最新一根日线的二阶段标记与明细"""
        return self.daily.find_one(
            {'stock_code': code, 'close': {'$gt': 0}},
            sort=[('trade_date', -1)],
            projection={'_id': 0, 'trade_date': 1, 'close': 1,
                        'is_stage2': 1, 'stage2_detail': 1},
        )
    
    def get_stock_names(self, codes: List[str]) -> Dict[str, str]:
        """获取股票名映射 {stock_code: stock_name}"""
        return {
            b['stock_code']: b.get('stock_name', '') for b in self.collection.find(
                {'stock_code': {'$in': list(codes)}},
                {'_id': 0, 'stock_code': 1, 'stock_name': 1})
        }

    def get_liutong_map(self, codes: Optional[List[str]] = None) -> Dict[str, Dict]:
        """获取流通股本映射 {stock_code: {liutongguben, name}}（传 codes 时只查这些）"""
        query: Dict = {'liutongguben': {'$gt': 0}}
        if codes:
            query['stock_code'] = {'$in': list(codes)}
        result = {}
        for b in self.collection.find(
            query,
            {'_id': 0, 'stock_code': 1, 'liutongguben': 1, 'stock_name': 1}):
            result[b['stock_code']] = {
                'liutongguben': b.get('liutongguben', 0),
                'name': b.get('stock_name', ''),
            }
        return result
    
    def count_documents(self, query: Optional[Dict] = None) -> int:
        """计数（覆盖基类，使用 stock_basics）"""
        return self.collection.count_documents(query or {})
    
    def update_disable_status(self, stock_code: str, is_disable: bool) -> int:
        """更新禁用状态"""
        return self.update_one(
            {'stock_code': stock_code},
            {'$set': {'is_disable': is_disable}}
        )
    
    def get_stock_list(self, page: Optional[int] = None, page_size: int = 50,
                       keyword: Optional[str] = None, filter_mode: Optional[str] = None) -> Dict:
        """获取股票列表（支持分页、搜索、筛选）"""
        query = {}
        
        if keyword:
            query['$or'] = [
                {'stock_code': {'$regex': keyword, '$options': 'i'}},
                {'stock_name': {'$regex': keyword, '$options': 'i'}}
            ]
        
        if filter_mode == 'enabled':
            query['is_disable'] = {'$ne': True}
        elif filter_mode == 'disabled':
            query['is_disable'] = True
        
        total = self.collection.count_documents(query)
        
        cursor = self.collection.find(query, {'_id': 0, 'stock_code': 1, 'stock_name': 1, 'market': 1})
        
        if page is not None:
            skip = (page - 1) * page_size
            cursor = cursor.skip(skip).limit(page_size)
        
        data = list(cursor)
        
        return {
            'total': total,
            'data': data,
            'page': page,
            'page_size': page_size
        }
