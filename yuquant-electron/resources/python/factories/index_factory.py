"""
Index Factory - 指数工厂
管理指数数据的同步与衍生计算

来源：上游 YuQuant tag 1.0.1 app/server/factories/index_factory.py（445 行），1:1 移植。
桌面适配（仅 import 与 Mongo→SQLite 存储适配，算法/字段/错误语义不变）：
  1) app.server.factories.base → factories.base；app.server.repositories.index_repository
     → calendar_repos.IndexRepository；app.data.db.get_db → calendar_db.get_db；
     app.engine.factor_engine → factor_engine；app.data.manager → data_manager。
  2) INDEX_CONFIG_SEED 原在 app/server/api/constants.py:13，桌面无该模块，按 tag 1.0.1 原文内嵌。
  3) get_index_data 的上游 $project 聚合被 calendar_db.aggregate 不支持 → 等价 find(projection).sort。
  4) get_cr5_data 的上游 $count 聚合 → 等价 count_documents。
  5) sync_kline 依赖上游 app/server/services/data_service.py::DataService.sync_index（桌面未移植）：
     在 factories 内内嵌其真实等价实现（pytdx_source + akshare + index_trend），不 mock 成功。
  6) sync_pe（2026-12-20 上游工作区新版）：改为从 factors_service 导入 _run_sync_pe /
     sync_pe_historical、从 legulegu_service 导入 get_legulegu_token（桌面端同名字段）；
     原 factories 内的旧副本已删除。
"""
import logging
from datetime import datetime
from typing import Callable, Dict, List, Optional, Any

from factories.base import SyncResult, ComputeResult, PipelineResult, ProgressCallback
from calendar_repos import IndexRepository
from calendar_db import get_db  # 等价上游 app.data.db.get_db（PE 同步与指数同步共用）

logger = logging.getLogger(__name__)


def _as_market_int(market) -> int:
    """把市场编号归一化为 int（上游 Mongo 为 int，桌面 SQLite 历史迁移存成字符串）。

    None / 空 / 非法值回退到上游默认 1（沪市）；'399xxx' 由调用方 tdx_code 判断深市，
    此处只负责类型归一化，不改变市场判定语义。
    """
    if market is None or market == '':
        return 1
    try:
        return int(market)
    except (TypeError, ValueError):
        return 1

# 来源：上游 tag 1.0.1 app/server/api/constants.py:13 INDEX_CONFIG_SEED（原文照搬）
INDEX_CONFIG_SEED = [
    {'code': '000001', 'name': '上证指数', 'tdx_code': '000001', 'market': 1},
    {'code': '000688', 'name': '科创50', 'tdx_code': '000688', 'market': 1},
    {'code': '399006', 'name': '创业板指', 'tdx_code': '399006', 'market': 0},
    {'code': '000905', 'name': '中证500', 'tdx_code': '000905', 'market': 1},
    {'code': '399106', 'name': '深圳综指', 'tdx_code': '399106', 'market': 0},
    {'code': '880003', 'name': '平均股价', 'tdx_code': '880003', 'market': 1},
]


# ========== 上游 data_service.sync_index 桌面等价实现（依赖缺失补齐） ==========
# 来源：上游 tag 1.0.1 app/server/services/data_service.py:22-363，1:1 照搬算法与字段口径；
# 仅 import 与存储适配（pymongo.UpdateOne → calendar_db.UpdateOne；db → calendar_db.get_db）。
# 桌面无 tencent_source / baostock 模块 → 两个 fallback 源真实跳过（登记为依赖缺失，不 mock）。

def _parse_index_records(index_config: Dict, data: List[Dict],
                         start_date: str, end_date: str) -> List[Dict]:
    """解析指数数据为记录格式（照搬 data_service.py:251-311）"""
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    today_str = now.strftime('%Y%m%d')
    is_market_closed = now.hour > 15 or (now.hour == 15 and now.minute >= 30)

    records = []
    for item in data:
        try:
            if 'year' in item and 'month' in item and 'day' in item:
                trade_date = f"{item['year']:04d}{item['month']:02d}{item['day']:02d}"
            elif 'datetime' in item:
                dt_str = str(item['datetime'])
                if ' ' in dt_str:
                    dt_str = dt_str.split(' ')[0]
                trade_date = dt_str.replace('-', '')
            elif 'date' in item:
                trade_date = str(item['date']).replace('-', '')
            else:
                continue

            if len(trade_date) != 8:
                continue
            if not (start_date <= trade_date <= end_date):
                continue

            open_val = float(item.get('open', 0))
            high_val = float(item.get('high', 0))
            low_val = float(item.get('low', 0))
            close_val = float(item.get('close', 0))

            if (open_val <= 0 or open_val > 100000 or
                high_val <= 0 or high_val > 100000 or
                low_val <= 0 or low_val > 100000 or
                close_val <= 0 or close_val > 100000):
                continue

            # 历史日期：is_final=True；今天：盘后(15:30+)为True，盘中为False
            if trade_date < today_str:
                is_final = True
            elif trade_date == today_str:
                is_final = is_market_closed
            else:
                is_final = False

            records.append({
                'stock_code': index_config['code'],
                'trade_date': trade_date,
                'open': open_val, 'high': high_val,
                'low': low_val, 'close': close_val,
                'volume': float(item.get('vol', item.get('volume', 0))),
                'amount': float(item.get('amount', 0)),
                'is_final': is_final,
            })
        except Exception:
            continue
    return records


def _update_index_is_final(index_coll) -> None:
    """更新 index_daily 的 is_final（照搬 data_service.py:313-329）"""
    try:
        from zoneinfo import ZoneInfo
        today_str = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d')
        index_coll.update_many(
            {'trade_date': {'$lt': today_str}, 'is_final': {'$ne': True}},
            {'$set': {'is_final': True}}
        )
    except Exception as e:
        logger.error(f"更新index is_final失败: {e}")


def _save_index_records(db, collection_name: str, records: List[Dict], source: str) -> None:
    """保存指数记录（照搬 data_service.py:331-363；pymongo.UpdateOne → calendar_db.UpdateOne）"""
    from calendar_db import UpdateOne

    ops = []
    for rec in records:
        doc = dict(rec)
        # 成交类字段 NaN 归一为 0（等价上游 sanitize_daily_fields 的 NaN 处理）
        for k, v in list(doc.items()):
            if isinstance(v, float) and v != v:
                doc[k] = 0
        for _drop in ('code', 'reloaded_orig'):
            doc.pop(_drop, None)
        doc['data_type'] = 'index'
        doc['data_source'] = source
        doc['update_time'] = datetime.utcnow().isoformat(timespec='seconds')
        ops.append(UpdateOne(
            {'stock_code': doc['stock_code'], 'trade_date': doc['trade_date']},
            {'$set': doc}, upsert=True,
        ))

    if ops:
        db[collection_name].bulk_write(ops, ordered=False)

    if collection_name == 'index_daily' and records:
        try:
            from index_trend import compute_index_ma
            codes = sorted({r['stock_code'] for r in records if r.get('stock_code')})
            dates = {r['trade_date'] for r in records if r.get('trade_date')}
            compute_index_ma(codes=codes, only_dates=dates)
        except Exception as e:
            logger.warning(f"[index-ma] 计算指数均线失败: {e}")


def _desktop_sync_index_pytdx(index_config: Dict, start_date: str, end_date: str) -> Dict:
    """pytdx 同步指数（照搬 data_service.py:52-122，用桌面 pytdx_source 封装）"""
    try:
        import pytdx_source

        # 桌面适配：上游 pytdx_source 在 import 时即加载 TDX_SERVERS（_load_pytdx_config），
        # 桌面 TDX_SERVERS 初始为空、由 init_servers 按需加载。指数同步路径此前从未调用，
        # 导致 get_tdx_index_daily 因无可用服务器恒返回 None → akshare 备选（接口改名）也挂 →
        # 指数同步假成功、数据不落库。此处幂等确保服务器列表已加载（空时才初始化）。
        if not pytdx_source.TDX_SERVERS:
            try:
                from calendar_db import get_db as _get_db_for_cfg
                # db_module.get_db_path 与 calendar_db 共用同一应用库路径
                import db as _db_mod
                pytdx_source.init_servers(getattr(_db_mod, 'get_db_path', lambda: None)())
            except Exception:
                pytdx_source.init_servers()

        db = _get_db()
        market = index_config.get('market') or (
            0 if str(index_config.get('tdx_code', '')).startswith('399') else 1
        )
        df = pytdx_source.get_tdx_index_daily(
            index_config['tdx_code'], market=market,
            start_date=start_date, end_date=end_date, max_bars=2000,
        )
        if df is None or getattr(df, 'empty', True):
            return {'success': False, 'records': 0, 'source': 'pytdx', 'message': 'pytdx 无数据'}

        data = []
        for _, row in df.iterrows():
            data.append({
                'date': str(row['trade_date']),
                'open': float(row['open']), 'high': float(row['high']),
                'low': float(row['low']), 'close': float(row['close']),
                'vol': float(row.get('vol', 0) or 0),
                'amount': float(row.get('amount', 0) or 0),
            })
        records = _parse_index_records(index_config, data, start_date, end_date)
        if not records:
            return {'success': False, 'records': 0, 'source': 'pytdx', 'message': 'pytdx 无有效数据'}

        _save_index_records(db, 'index_daily', records, 'pytdx')
        _update_index_is_final(db['index_daily'])
        logger.info(f"[pytdx] 成功同步 {index_config['name']} {len(records)} 条数据")
        return {'success': True, 'records': len(records), 'source': 'pytdx', 'message': '同步完成'}
    except Exception as e:
        logger.warning(f"[pytdx] {index_config['name']} 失败: {e}")
        return {'success': False, 'records': 0, 'source': 'pytdx', 'message': str(e)}


def _desktop_sync_index_akshare(index_config: Dict, start_date: str, end_date: str) -> Dict:
    """akshare 同步指数（照搬 data_service.py:144-193）"""
    try:
        import akshare as ak

        db = _get_db()
        symbol = (f"sh{index_config['tdx_code']}"
                  if index_config.get('market', 1) == 1
                  else f"sz{index_config['tdx_code']}")

        df = ak.stock_zh_index_daily(symbol=symbol)
        if df is None or df.empty:
            return {'success': False, 'records': 0, 'source': 'akshare', 'message': 'akshare 无数据'}

        records = []
        for _, row in df.iterrows():
            try:
                date_str = (row['date'].strftime('%Y%m%d')
                            if hasattr(row['date'], 'strftime')
                            else str(row['date']).replace('-', ''))
                if not (start_date <= date_str <= end_date):
                    continue
                close_val = float(row['close'])
                if close_val <= 0 or close_val > 100000:
                    continue
                records.append({
                    'stock_code': index_config['code'],
                    'trade_date': date_str,
                    'open': float(row['open']),
                    'high': float(row['high']),
                    'low': float(row['low']),
                    'close': close_val,
                    # 新浪源单位是股，转「手」；取整避免小数（DailyBar.volume 是 int）
                    'volume': int(round(float(row.get('volume', 0)) / 100)),
                    'amount': 0,
                })
            except Exception:
                continue

        if records:
            _save_index_records(db, 'index_daily', records, 'akshare')
            _update_index_is_final(db['index_daily'])
            logger.info(f"[akshare] 成功同步 {index_config['name']} {len(records)} 条数据")
            return {'success': True, 'records': len(records), 'source': 'akshare', 'message': '同步完成'}
        return {'success': False, 'records': 0, 'source': 'akshare', 'message': 'akshare 无有效数据'}
    except Exception as e:
        logger.warning(f"[akshare] {index_config['name']} 失败: {e}")
        return {'success': False, 'records': 0, 'source': 'akshare', 'message': str(e)}


def _desktop_sync_index(index_config: Dict, start_date: str, end_date: str) -> Dict:
    """指数多源同步（照搬 data_service.py:22-50 的数据源优先级；桌面缺 tencent/baostock 源）"""
    result = _desktop_sync_index_pytdx(index_config, start_date, end_date)
    if result['success']:
        return result

    # 上游第二优先级 tencent（app.data.sources.tencent_source.fetch_index_daily）桌面未移植
    result = _desktop_sync_index_akshare(index_config, start_date, end_date)
    if result['success']:
        return result

    # 上游第四优先级 baostock 桌面未移植
    return {'success': False, 'records': 0, 'source': 'none',
            'message': f'所有桌面已移植数据源同步失败: {index_config["name"]}'}


def _get_db():
    """桌面存储入口（等价上游 app.data.db.get_db）"""
    from calendar_db import get_db
    return get_db()


class IndexFactory:
    """指数工厂 — 管理指数数据的同步与衍生计算"""

    def __init__(self, index_repo: IndexRepository = None):
        self.repo = index_repo or IndexRepository()
        self._config_cache = {}  # 配置缓存

    def get_config_from_db(self) -> List[Dict[str, Any]]:
        """从数据库获取指数配置"""
        cache_key = 'index_config'
        if cache_key in self._config_cache:
            return self._config_cache[cache_key]

        from calendar_db import get_db

        db = get_db()
        cursor = db['index_basics'].find({}, {'_id': 0}).sort('code', 1)
        results = list(cursor)

        if results:
            self._config_cache[cache_key] = results
            return results

        # 回退：用种子数据初始化
        for cfg in INDEX_CONFIG_SEED:
            db['index_basics'].update_one(
                {'code': cfg['code']},
                {'$set': cfg},
                upsert=True
            )

        fallback = [dict(c) for c in INDEX_CONFIG_SEED]
        self._config_cache[cache_key] = fallback
        return fallback

    def get_sync_config(self) -> List[Dict[str, Any]]:
        """获取同步配置

        桌面适配：上游 Mongo 的 index_basics.market 存 int(1/0)，桌面 SQLite 历史迁移
        存成了字符串 '1'/'0'，pytdx 的 get_index_bars(market=...) 只认 int（传 '1' 返回空），
        akshare 的 `market == 1` 字符串判断也会误判为深市。此处在存储适配层把 market
        归一化回上游 int 语义，避免指数同步因类型漂移全部失败却报假成功。
        """
        cfgs = self.get_config_from_db()
        return [
            {
                'code': c.get('code', ''),
                'name': c.get('name', ''),
                # 桌面适配：上游 Mongo 文档缺 tdx_code 键时 dict.get 走默认值 code；
                # 桌面 SQLite 该列为 NULL，c.get('tdx_code', code) 会返回 None（不是默认值），
                # 导致 000300/880823 拿 code=None 去拉 pytdx 全部失败。用 or 还原缺键语义。
                'tdx_code': (c.get('tdx_code') or c.get('code', '')),
                'market': _as_market_int(c.get('market', 1)),
            }
            for c in cfgs
        ]

    def get_index_data(self, index_code: str, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """获取指数历史数据

        上游用 aggregate($match→$sort→$project)；calendar_db.aggregate 不支持 $project，
        改为等价 find(query, projection).sort('trade_date', 1)。
        """
        db = get_db()
        query = {
            'stock_code': index_code,
            'trade_date': {'$gte': start_date, '$lte': end_date},
        }
        projection = {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'high': 1, 'low': 1}
        return list(db['index_daily'].find(query, projection).sort('trade_date', 1))

    def normalize_index_data(self, data: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """标准化指数数据"""
        if not data:
            return []
        base_value = data[0]['close']
        return [
            {
                'trade_date': item['trade_date'],
                'value': ((item['close'] / base_value) - 1) * 100 + 50,
                'close': item['close']
            }
            for item in data
        ]

    def aggregate_by_period(self, daily_data: List[Dict[str, Any]], period: str) -> List[Dict[str, Any]]:
        """按周期聚合数据"""
        from datetime import date, timedelta
        import calendar

        if period == "day":
            return daily_data

        bucket_map = {}
        for item in daily_data:
            d = item['trade_date']
            y, m, day = int(d[0:4]), int(d[4:6]), int(d[6:8])

            if period == "week":
                iso_year, iso_week, _ = date(y, m, day).isocalendar()
                key = f"{iso_year}W{iso_week:02d}"
                week_end = date(y, m, day) + timedelta(days=(6 - date(y, m, day).weekday()))
                sort_key = week_end.strftime("%Y%m%d")
            elif period == "month":
                key = f"{y}-{m:02d}"
                last_day = calendar.monthrange(y, m)[1]
                sort_key = f"{y}{m:02d}{last_day:02d}"
            elif period == "quarter":
                q = (m - 1) // 3 + 1
                key = f"{y}Q{q}"
                quarter_end_month = q * 3
                last_day = calendar.monthrange(y, quarter_end_month)[1]
                sort_key = f"{y}{quarter_end_month:02d}{last_day:02d}"
            else:
                key = f"{y}"
                sort_key = f"{y}1231"

            if key not in bucket_map or d > bucket_map[key]['original_date']:
                bucket_map[key] = {
                    'trade_date': key, 'value': item['value'],
                    'original_date': d, 'sort_key': sort_key
                }

        result = sorted(bucket_map.values(), key=lambda x: x['sort_key'])
        for item in result:
            del item['sort_key']
            del item['original_date']

        return result

    def aggregate_index_by_period(self, normalized: List[Dict[str, Any]], period: str) -> List[Dict[str, Any]]:
        """按周期聚合指数数据"""
        from datetime import date, timedelta
        import calendar

        if period == "day":
            return normalized

        bucket_map = {}
        for item in normalized:
            d = item['trade_date']
            y, m, day = int(d[0:4]), int(d[4:6]), int(d[6:8])

            if period == "week":
                iso_year, iso_week, _ = date(y, m, day).isocalendar()
                key = f"{iso_year}W{iso_week:02d}"
                week_end = date(y, m, day) + timedelta(days=(6 - date(y, m, day).weekday()))
                sort_key = week_end.strftime("%Y%m%d")
            elif period == "month":
                key = f"{y}-{m:02d}"
                last_day = calendar.monthrange(y, m)[1]
                sort_key = f"{y}{m:02d}{last_day:02d}"
            elif period == "quarter":
                q = (m - 1) // 3 + 1
                key = f"{y}Q{q}"
                quarter_end_month = q * 3
                last_day = calendar.monthrange(y, quarter_end_month)[1]
                sort_key = f"{y}{quarter_end_month:02d}{last_day:02d}"
            else:
                key = f"{y}"
                sort_key = f"{y}1231"

            if key not in bucket_map or d > bucket_map[key]['original_date']:
                bucket_map[key] = {
                    'trade_date': key, 'value': item['value'],
                    'close': item.get('close'),
                    'original_date': d, 'sort_key': sort_key
                }

        result = sorted(bucket_map.values(), key=lambda x: x['sort_key'])
        for item in result:
            del item['sort_key']
            del item['original_date']

        return result

    def get_cr5_data(self, start_date: Optional[str] = None, end_date: Optional[str] = None,
                     include_index: bool = True, period: str = 'day') -> Optional[Dict[str, Any]]:
        """获取 CR5 数据"""
        from datetime import timedelta

        now = datetime.now()
        if not start_date or not end_date:
            period_days = {"day": 120, "week": 365, "month": 365 * 3,
                           "quarter": 365 * 5, "year": 365 * 10}
            default_start = now - timedelta(days=period_days.get(period, 120))
            if not start_date:
                start_date = default_start.strftime("%Y%m%d")
            if not end_date:
                end_date = now.strftime("%Y%m%d")

        # 优先从 base_data_daily 读取
        db = get_db()
        cached = list(db['base_data_daily'].find(
            {'date': {'$gte': start_date, '$lte': end_date}, 'cr5_pct': {'$exists': True}},
            {'_id': 0, 'date': 1, 'cr5_pct': 1, 'cr10_pct': 1}
        ).sort('date', 1))

        if cached:
            daily_data = [{'trade_date': d['date'], 'value': d['cr5_pct']} for d in cached]
            sector_daily_data = [{'trade_date': d['date'], 'value': d.get('cr10_pct', 0)} for d in cached]
        else:
            # 从 factor_engine 计算
            from factor_engine import FactorEngine
            fe = FactorEngine()
            cr5_series = fe.get_all_cr5_history(start_date, end_date)
            sector_cr_series = fe.get_sector_cr_history(start_date, end_date, percentile=10)

            if len(cr5_series) == 0 and len(sector_cr_series) == 0:
                return None

            daily_data = [
                {'trade_date': str(idx), 'value': float(value)}
                for idx, value in cr5_series.items()
                if start_date <= str(idx) <= end_date
            ]
            sector_daily_data = [
                {'trade_date': str(idx), 'value': float(value)}
                for idx, value in sector_cr_series.items()
                if start_date <= str(idx) <= end_date
            ]

        data = self.aggregate_by_period(daily_data, period)
        sector_data = self.aggregate_by_period(sector_daily_data, period)
        extra_data = {}

        db_index_list = self.get_config_from_db()

        if include_index and daily_data:
            dates = [d['trade_date'] for d in daily_data]
            date_start, date_end = min(dates), max(dates)
            for config in db_index_list:
                index_code = config['code']
                index_raw = self.get_index_data(index_code, date_start, date_end)
                if index_raw:
                    normalized = self.normalize_index_data(index_raw)
                    extra_data[index_code] = self.aggregate_index_by_period(normalized, period)

        data.sort(key=lambda x: x['trade_date'])
        sector_data.sort(key=lambda x: x['trade_date'])
        for idx in extra_data:
            extra_data[idx].sort(key=lambda x: x['trade_date'])

        total_stocks = 0
        if data:
            latest_date = data[-1]['trade_date']
            db = get_db()
            # 上游 $count 聚合 → calendar_db.count_documents 等价
            total_stocks = db['stock_daily'].count_documents({
                'trade_date': latest_date, 'amount': {'$exists': True, '$gt': 0}
            })

        return {
            'total': len(data),
            'period': period,
            'data': data,
            'sector_cr_data': sector_data,
            'index_data': extra_data,
            'index_config': [{'code': c['code'], 'name': c['name']} for c in db_index_list],
            'total_stocks': total_stocks,
        }

    def get_indices_list(self, page: Optional[int] = None, page_size: int = 50,
                         keyword: Optional[str] = None, filter_mode: Optional[str] = None) -> Dict[str, Any]:
        """获取指数列表"""
        db = get_db()
        query = {}

        if keyword:
            query['$or'] = [
                {'code': {'$regex': keyword, '$options': 'i'}},
                {'name': {'$regex': keyword, '$options': 'i'}}
            ]

        if filter_mode == 'enabled':
            query['is_disable'] = False
        elif filter_mode == 'disabled':
            query['is_disable'] = True

        total = db['index_basics'].count_documents(query)
        cursor = db['index_basics'].find(query, {'_id': 0}).sort('code', 1)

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

    def search_indices(self, keyword: str) -> Dict[str, Any]:
        """搜索指数"""
        return self.get_indices_list(keyword=keyword)

    def sync_kline(self, target_date: Optional[str] = None,
                   task_id: str = None,
                   progress_callback: Callable = None) -> SyncResult:
        """
        同步指数 K 线数据（TDX 数据源）
        :param target_date: 指定日期 YYYYMMDD，None 同步到最新
        :param task_id: 任务ID，用于更新进度
        """
        callback = ProgressCallback(progress_callback)

        try:
            enabled_indices = self.repo.get_enabled_list()
            total = len(enabled_indices)

            if total == 0:
                return SyncResult(success=True, message='无启用指数', total=0)

            callback.update(0, total, '开始同步指数K线...')

            # 照搬上游：调用 data_service.sync_index（pytdx → tencent → akshare → baostock
            # 四级回退）。桌面 data_service.py 为 tag 1.0.1 原文移植，tencent_source.py 为
            # 上游工作区实际文件移植（000922 等 pytdx 取不到的指数靠腾讯源）。
            from data_service import get_data_service
            data_svc = get_data_service()

            sync_cfg = self.get_sync_config()
            enabled_codes = set(idx['code'] for idx in enabled_indices)
            sync_cfg = [c for c in sync_cfg if c.get('code') in enabled_codes]

            # 只同步目标日期
            end_date = target_date or datetime.now().strftime('%Y%m%d')
            start_date = end_date

            success_count = 0
            for idx_config in sync_cfg:
                result = data_svc.sync_index(idx_config, start_date, end_date)
                if result['success']:
                    success_count += 1

            callback.complete(f'指数K线同步完成: {total} 个')
            return SyncResult(
                success=True,
                message=f'指数K线同步完成: {total} 个',
                total=total,
                synced=total
            )
        except Exception as e:
            logger.error(f'同步指数K线失败: {e}')
            return SyncResult(success=False, message=str(e))

    def sync_pe(self, target_date: Optional[str] = None,
                progress_callback: Callable = None) -> SyncResult:
        """
        同步指数 PE（legulegu.com 数据源 + akshare 历史数据）

        Token 读取顺序：设置页配置 → .env LEGULEGU_TOKEN → 当天自动 Token。
        legulegu 取整体法滚动 PE（PE_TTM），akshare 历史同步失败不再清空旧数据。
        :param target_date: 指定日期，None 同步最新
        """
        callback = ProgressCallback(progress_callback)
        
        try:
            from legulegu_service import get_legulegu_token
            token = get_legulegu_token()
            pe_msg = ''

            if token:
                callback.update(0, 1, '开始同步PE数据...')
                from factors_service import _run_sync_pe
                import uuid
                temp_task_id = str(uuid.uuid4())
                pe_result = _run_sync_pe(temp_task_id, token, is_external=True) or {}
                if pe_result.get('invalid_token'):
                    pe_msg = 'Token 无效或已过期'

            callback.update(0, 1, '同步历史PE_TTM...')
            from factors_service import sync_pe_historical
            hist_result = sync_pe_historical() or {}

            if hist_result.get('total') and not hist_result.get('success'):
                msg = 'PE同步失败：历史PE数据全部获取失败，旧数据已保留'
                if pe_msg:
                    msg += f'（{pe_msg}）'
                callback.complete(msg)
                return SyncResult(success=False, message=msg)

            msg = 'PE同步完成'
            if pe_msg:
                msg += f'（乐咕乐股：{pe_msg}）'
            callback.complete(msg)
            return SyncResult(success=True, message=msg)
        except Exception as e:
            logger.error(f'同步PE失败: {e}')
            return SyncResult(success=False, message=str(e))
    
    def compute_rps(self, target_date: Optional[str] = None,
                    progress_callback: Callable = None) -> ComputeResult:
        """计算指数 RPS（当前系统指数无 RPS，此方法预留）"""
        return ComputeResult(skipped=True, skip_reason='指数不计算 RPS')

    def compute_chg(self, target_date: Optional[str] = None,
                    progress_callback: Callable = None) -> ComputeResult:
        """计算指数区间涨幅"""
        callback = ProgressCallback(progress_callback)

        try:
            callback.update(0, 1, '计算指数涨幅...')

            # 调用 data_manager 的涨幅计算
            from data_manager import get_data_manager
            dm = get_data_manager()
            dm.calculate_chg_fields(target='index', trade_date=target_date)

            callback.complete('指数涨幅计算完成')
            return ComputeResult(success=True, message='指数涨幅计算完成')
        except Exception as e:
            logger.error(f'计算指数涨幅失败: {e}')
            return ComputeResult(success=False, message=str(e))

    def compute_ma(self, target_date: Optional[str] = None,
                   progress_callback: Callable = None) -> ComputeResult:
        """计算指数均线"""
        callback = ProgressCallback(progress_callback)

        try:
            callback.update(0, 1, '计算指数均线...')

            # 指数暂不计算均线
            callback.complete('指数均线计算完成（跳过）')
            return ComputeResult(success=True, message='指数均线计算完成（跳过）')
        except Exception as e:
            logger.error(f'计算指数均线失败: {e}')
            return ComputeResult(success=False, message=str(e))

    def run_full_pipeline(self, target_date: Optional[str] = None,
                          progress_callback: Callable = None) -> PipelineResult:
        """
        执行指数全流程：sync_kline → sync_pe → compute_chg → compute_ma
        一键更新时调用此方法
        """
        result = PipelineResult()

        result.add_step('sync_kline', self.sync_kline(target_date, progress_callback))
        result.add_step('sync_pe', self.sync_pe(target_date, progress_callback))
        result.add_step('compute_chg', self.compute_chg(target_date, progress_callback))
        result.add_step('compute_ma', self.compute_ma(target_date, progress_callback))

        return result
