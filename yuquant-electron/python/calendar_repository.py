#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/repositories/calendar_repository.py（仅 get_db/BaseRepository 改为 calendar_db 适配，count_limit_moves_by_date 改等价 SQL）。"""
"""
Calendar Repository - 日历复盘数据访问层
封装 base_data_daily / market_daily / index_daily / stock_daily / sector_* 的查询
（供 services/calendar_service.py 快照生成 + 每日总结使用）
"""
from typing import Dict, List, Optional

import db as db_module
from calendar_db import BaseRepository, get_db


class CalendarRepository(BaseRepository):
    """日历复盘数据访问（快照 + 每日总结的多集合查询）"""

    def __init__(self):
        super().__init__('base_data_daily')

    def _db(self):
        return get_db()

    # ---- 快照生成读取 ----

    def get_base_snapshot(self, date: str) -> Optional[Dict]:
        """读 base_data_daily 单日涨跌家数/成交额/is_final"""
        return self.collection.find_one(
            {'date': date},
            {'_id': 0, 'up_count': 1, 'down_count': 1, 'total_amount': 1, 'is_final': 1}
        )

    def get_market_snapshot(self, date: str) -> Optional[Dict]:
        """读 market_daily 单日新高集群 + 指数状态"""
        return self._db()['market_daily'].find_one(
            {'trade_date': date},
            {'_id': 0, 'new_high': 1, 'ai_analysis': 1, 'overview.indices': 1}
        )

    def get_index_chg_pct(self, code: str, date: str) -> Optional[Dict]:
        """读 index_daily 单日涨跌幅"""
        return self._db()['index_daily'].find_one(
            {'stock_code': code, 'trade_date': date},
            {'_id': 0, 'chg_pct': 1}
        )

    def get_last_index_trade_date(self, code: str, before_or_on: str) -> Optional[str]:
        """读该指数 <= before_or_on 的最后一个有数据的交易日（月度状态取数用）"""
        doc = self._db()['index_daily'].find_one(
            {'stock_code': code, 'close': {'$gt': 0}, 'trade_date': {'$lte': before_or_on}},
            sort=[('trade_date', -1)],
            projection={'_id': 0, 'trade_date': 1},
        )
        return doc['trade_date'] if doc else None

    def get_sector_code(self, name: str, tdx_first: bool = False) -> Optional[Dict]:
        """按板块名查 code（tdx_first=True 时优先 880 通达信代码）"""
        if tdx_first:
            doc = self._db()['sector_basics'].find_one(
                {'name': name, 'code': {'$regex': '^880'}}, {'_id': 0, 'code': 1}
            )
            if doc:
                return doc
        return self._db()['sector_basics'].find_one({'name': name}, {'_id': 0, 'code': 1})

    def get_sector_chg_pct(self, code: str, date: str) -> Optional[Dict]:
        """读 sector_daily 单日涨跌幅"""
        return self._db()['sector_daily'].find_one(
            {'stock_code': code, 'trade_date': date},
            {'_id': 0, 'chg_pct': 1}
        )

    # ---- 快照写入 ----

    def save_snapshot(self, date: str, snapshot: Dict) -> None:
        """写 calendar_snapshot 到 base_data_daily（upsert）"""
        self.collection.update_one(
            {'date': date},
            {'$set': {'calendar_snapshot': snapshot}},
            upsert=True
        )

    def has_snapshot(self, date: str) -> Optional[Dict]:
        """检查某日是否已有快照"""
        return self.collection.find_one(
            {'date': date, 'calendar_snapshot': {'$exists': True}},
            {'_id': 0, 'date': 1}
        )

    def patch_snapshot_fields(self, date: str, fields: Dict) -> bool:
        """
        只更新 calendar_snapshot 下的指定字段（不动其余快照内容）。

        用于给已存在的历史快照补算新字段（如周线转折 / 主涨主跌标签），
        避免 save_snapshot 整体覆盖时把别处已写入的字段清掉。
        返回是否命中已有快照。
        """
        if not fields:
            return False
        res = self.collection.update_one(
            {'date': date, 'calendar_snapshot': {'$exists': True}},
            {'$set': {f'calendar_snapshot.{k}': v for k, v in fields.items()}},
        )
        return bool(res.matched_count)

    def clear_snapshots(self, dates: List[str]):
        """清除指定日期列表的 calendar_snapshot 字段，返回 UpdateResult"""
        return self.collection.update_many(
            {'date': {'$in': dates}, 'calendar_snapshot': {'$exists': True}},
            {'$unset': {'calendar_snapshot': ''}}
        )

    # ---- 每日总结读取 ----

    def get_snapshots_range(self, start: str, end: str):
        """读日期范围内的快照（按 date 升序）"""
        return self.collection.find(
            {
                'date': {'$gte': start, '$lt': end},
                'calendar_snapshot': {'$exists': True}
            },
            {'_id': 0, 'date': 1, 'calendar_snapshot': 1}
        ).sort('date', 1)

    def get_ai_analysis_range(self, start: str, end: str):
        """读日期范围内的 AI 分析"""
        return self._db()['market_daily'].find(
            {'trade_date': {'$gte': start, '$lt': end}},
            {'_id': 0, 'trade_date': 1, 'ai_analysis': 1}
        )

    def get_base_daily_bulk(self, dates: List[str]):
        """按日期列表读 base_data_daily 基础字段"""
        return self.collection.find(
            {'date': {'$in': dates}},
            {
                '_id': 0, 'date': 1, 'up_count': 1, 'down_count': 1,
                'total_amount': 1, 'cr5_pct': 1, 'ma50_pct': 1, 'is_final': 1
            }
        )

    def get_market_daily_bulk(self, dates: List[str]):
        """按日期列表读 market_daily 新高集群 + 指数状态"""
        return self._db()['market_daily'].find(
            {'trade_date': {'$in': dates}},
            {'_id': 0, 'trade_date': 1, 'new_high': 1, 'overview.indices': 1}
        )

    def get_new_high_industries_bulk(self, dates: List[str], top_n: int = 3) -> Dict[str, List[str]]:
        """按日期读 market_daily 新高强力板块的行业名（按近新高股数倒序取前 N）

        日历在没有 AI 推荐板块时用它兜底，所以只要行业名 + 数量，不带 stocks 明细。
        """
        cursor = self._db()['market_daily'].find(
            {'trade_date': {'$in': list(dates)}},
            {'_id': 0, 'trade_date': 1,
             'new_high.clusters.industry': 1, 'new_high.clusters.count': 1}
        )
        result: Dict[str, List[str]] = {}
        for doc in cursor:
            clusters = (doc.get('new_high') or {}).get('clusters') or []
            ranked = sorted(
                (c for c in clusters if c.get('industry')),
                key=lambda c: (-(c.get('count') or 0), c.get('industry'))
            )
            result[doc['trade_date']] = [c['industry'] for c in ranked[:top_n]]
        return result

    def get_index_daily_bulk(self, code: str, dates: List[str]):
        """按指数代码 + 日期列表读 index_daily 收盘/涨跌幅"""
        return self._db()['index_daily'].find(
            {'stock_code': code, 'trade_date': {'$in': dates}},
            {'_id': 0, 'trade_date': 1, 'close': 1, 'chg_pct': 1,
             'ma20': 1, 'ma50': 1, 'ma200': 1}
        )

    def count_stock_daily(self, date: str, is_final: Optional[bool] = None) -> int:
        """统计某日 stock_daily 收盘价>0 的股票数（可选 is_final 过滤）"""
        query = {'trade_date': date, 'close': {'$gt': 0}}
        if is_final is not None:
            query['is_final'] = is_final
        return self._db()['stock_daily'].count_documents(query)

    # ---- 周/月总结输入构建 ----

    def list_enabled_sectors(self) -> List[Dict]:
        """读所有未禁用板块的 code+name"""
        return list(self._db()['sector_basics'].find(
            {'is_disable': {'$ne': True}}, {'_id': 0, 'code': 1, 'name': 1}
        ))

    def get_sector_chg_bulk(self, codes: List[str], dates: List[str]):
        """按板块代码列表 + 日期列表读 sector_daily 涨跌幅（含 RPS 三值，供周内变化摘要使用）"""
        return self._db()['sector_daily'].find(
            {'stock_code': {'$in': codes}, 'trade_date': {'$in': dates}},
            {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'chg_pct': 1,
             'rps_10': 1, 'rps_20': 1, 'rps_50': 1}
        )

    def get_sector_rps_by_dates(self, dates: List[str]) -> Dict[str, List[Dict]]:
        """按交易日批量读启用板块的五档 RPS（供日历「满分板块」判定，与 MarketSignals 同源）"""
        if not dates:
            return {}
        enabled = {
            d['code']: d.get('name')
            for d in self._db()['sector_basics'].find(
                {'is_disable': {'$ne': True}, 'stock_count': {'$gt': 0}},
                {'_id': 0, 'code': 1, 'name': 1},
            )
        }
        out: Dict[str, List[Dict]] = {}
        if not enabled:
            return out
        for doc in self._db()['sector_daily'].find(
            {'trade_date': {'$in': list(dates)}, 'stock_code': {'$in': list(enabled.keys())}},
            {'_id': 0, 'stock_code': 1, 'trade_date': 1,
             'rps_10': 1, 'rps_20': 1, 'rps_50': 1, 'rps_120': 1, 'rps_250': 1},
        ):
            out.setdefault(doc['trade_date'], []).append({
                'code': doc['stock_code'],
                'name': enabled.get(doc['stock_code']),
                'rps_10': doc.get('rps_10'),
                'rps_20': doc.get('rps_20'),
                'rps_50': doc.get('rps_50'),
                'rps_120': doc.get('rps_120'),
                'rps_250': doc.get('rps_250'),
            })
        return out

    def get_displayed_sector_names_by_dates(self, dates: List[str]) -> Dict[str, List[str]]:
        """读若干交易日 market_daily 快照里三张板块卡片展示的板块名（新高/低位/活跃）。

        日历「满分板块」角标要与 /review 页「A股运行状态与板块效应」的卡片一致，
        因此只认当天卡片里出现过的板块，不对全市场板块扫描。
        """
        if not dates:
            return {}
        out: Dict[str, List[str]] = {}
        for doc in self._db()['market_daily'].find(
            {'trade_date': {'$in': list(dates)}},
            {'_id': 0, 'trade_date': 1,
             'new_high.clusters.industry': 1,
             'low_position_sectors.name': 1,
             'active_sectors.name': 1},
        ):
            names = []
            for c in (doc.get('new_high') or {}).get('clusters') or []:
                nm = c.get('industry') or c.get('name')
                if nm:
                    names.append(nm)
            for key in ('low_position_sectors', 'active_sectors'):
                for c in doc.get(key) or []:
                    if isinstance(c, dict):
                        nm = c.get('name') or c.get('industry')
                        if nm:
                            names.append(nm)
                    elif isinstance(c, str):
                        names.append(c)
            out[doc['trade_date']] = sorted(set(names))
        return out

    def get_strong_sectors(self, date: str, rps_key: str):
        """读某日 RPS>85 的板块（stock_code + rps + chg_pct）"""
        return self._db()['sector_daily'].find(
            {'trade_date': date, rps_key: {'$gt': 85}},
            {'_id': 0, 'stock_code': 1, rps_key: 1, 'chg_pct': 1}
        )

    def get_strong_sectors_range(self, dates: List[str]):
        """读区间内任一日「RPS10/20/50 至少一项 >85」的板块行情（一次查询，替代逐日三榜查询）"""
        if not dates:
            return []
        return list(self._db()['sector_daily'].find(
            {
                'trade_date': {'$in': list(dates)},
                '$or': [
                    {'rps_10': {'$gt': 85}},
                    {'rps_20': {'$gt': 85}},
                    {'rps_50': {'$gt': 85}},
                ],
            },
            {'_id': 0, 'stock_code': 1, 'trade_date': 1,
             'rps_10': 1, 'rps_20': 1, 'rps_50': 1, 'chg_pct': 1}
        ))

    def get_base_metrics_between(self, start_date: str, end_date: str) -> List[Dict]:
        """读区间内 base_data_daily 的市场广度指标（升序），用于周/月总结的定量锚点"""
        if not start_date or not end_date:
            return []
        return list(self._db()['base_data_daily'].find(
            {'date': {'$gte': start_date, '$lte': end_date}},
            {'_id': 0, 'date': 1, 'up_count': 1, 'down_count': 1, 'total_amount': 1,
             'bti': 1, 'ma20_pct': 1, 'ma50_pct': 1, 'ma250_pct': 1,
             'nh': 1, 'nl': 1, 'cr5_pct': 1,
             'calendar_snapshot.market_difficulty': 1}
        ).sort('date', 1))

    def count_limit_moves_by_date(self, dates: List[str]) -> Dict[str, Dict[str, int]]:
        """按日统计涨停/跌停家数（板块阈值区分，一次聚合），返回 {date: {'limit_up','limit_down'}}

        桌面适配：上游用 Mongo aggregate 管道（app/data/limit_rules.build_limit_pipeline），
        这里用等价 SQL；阈值口径照搬上游 app/data/limit_rules.py：
        (688|689|300|301)→19.9，(4|8|92)→29.9，其余 9.9；close>0，chg_pct>=阈值记涨停，<=-阈值记跌停。
        """
        if not dates:
            return {}
        placeholders = ','.join('?' for _ in dates)
        thr = ("(CASE WHEN stock_code LIKE '688%' OR stock_code LIKE '689%' "
               "OR stock_code LIKE '300%' OR stock_code LIKE '301%' THEN 19.9 "
               "WHEN stock_code LIKE '4%' OR stock_code LIKE '8%' "
               "OR stock_code LIKE '92%' THEN 29.9 ELSE 9.9 END)")
        sql = (
            "SELECT trade_date, "
            f"SUM(CASE WHEN chg_pct >= {thr} THEN 1 ELSE 0 END) AS limit_up, "
            f"SUM(CASE WHEN chg_pct <= -{thr} THEN 1 ELSE 0 END) AS limit_down "
            f"FROM stock_daily WHERE close > 0 AND trade_date IN ({placeholders}) "
            "GROUP BY trade_date"
        )
        rows = db_module.query(sql, list(dates))
        out: Dict[str, Dict[str, int]] = {}
        for row in rows or []:
            key = row.get('trade_date')
            if not key:
                continue
            out[str(key)] = {
                'limit_up': int(row.get('limit_up') or 0),
                'limit_down': int(row.get('limit_down') or 0),
            }
        return out

    def get_sector_momentum_bubble(self, date: str):
        """读某日板块四维动量气泡图数据（RPS20>85 的强势板块）"""
        return list(self._db()['sector_daily'].find(
            {'trade_date': date, 'rps_20': {'$gt': 85}},
            {'_id': 0, 'stock_code': 1, 'rps_10': 1, 'rps_20': 1, 'rps_50': 1, 
             'chg_pct': 1, 'chg_5d': 1, 'chg_20d': 1, 'amount': 1}
        ).sort('rps_20', -1))

    def list_enabled_indices(self) -> List[Dict]:
        """读所有未禁用指数的 code+name"""
        return list(self._db()['index_basics'].find(
            {'is_disable': {'$ne': True}}, {'_id': 0, 'code': 1, 'name': 1}
        ))

    def list_all_index_names(self) -> Dict[str, str]:
        """读全部指数 code→name 映射（含已禁用但有历史数据的指数，避免提示词里出现裸代码）"""
        return {
            d['code']: d.get('name', d['code'])
            for d in self._db()['index_basics'].find({}, {'_id': 0, 'code': 1, 'name': 1})
            if d.get('code')
        }

    def get_index_close_by_date(self, date: str) -> List[Dict]:
        """读某日所有指数收盘价"""
        return list(self._db()['index_daily'].find(
            {'trade_date': date}, {'_id': 0, 'stock_code': 1, 'close': 1}
        ))

    def get_prev_index_trade_date(self, before_date: str) -> Optional[str]:
        """读 before_date 之前的最近一个指数交易日"""
        doc = self._db()['index_daily'].find_one(
            {'trade_date': {'$lt': before_date}},
            sort=[('trade_date', -1)],
            projection={'trade_date': 1, '_id': 0}
        )
        return doc['trade_date'] if doc else None

    def get_index_status_by_date(self, date: str) -> Optional[Dict]:
        """读某日 market_daily 的指数状态（overview.indices）"""
        return self._db()['market_daily'].find_one(
            {'trade_date': date}, {'_id': 0, 'overview.indices': 1}
        )

    def get_index_trade_dates_before(self, code: str, before_date: str,
                                     count: int = 10) -> List[str]:
        """读该指数 < before_date 的最近 count 个交易日（升序）。

        用于状态「转折」判定：月初第一天的前值落在上个月，
        所以要多取几天做回溯比对。
        """
        cursor = self._db()['index_daily'].find(
            {'stock_code': code, 'close': {'$gt': 0}, 'trade_date': {'$lt': before_date}},
            {'_id': 0, 'trade_date': 1},
        ).sort('trade_date', -1).limit(max(1, int(count)))
        return sorted(d['trade_date'] for d in cursor)

    # ---- AI 补全任务 ----

    def get_stock_trade_dates(self) -> List[str]:
        """读 stock_daily 所有交易日（升序）"""
        return sorted(self._db()['stock_daily'].distinct('trade_date'))

    def get_market_ai_analysis(self, date: str) -> Optional[Dict]:
        """读 market_daily 某日 ai_analysis"""
        return self._db()['market_daily'].find_one(
            {'trade_date': date}, {'_id': 0, 'ai_analysis': 1}
        )

    def get_market_full(self, date: str) -> Optional[Dict]:
        """读 market_daily 某日全字段"""
        return self._db()['market_daily'].find_one({'trade_date': date}, {'_id': 0})
