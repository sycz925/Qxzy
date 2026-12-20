"""
Stock Factory - 个股工厂
管理个股数据的同步与衍生计算

来源：上游 YuQuant tag 1.0.1 app/server/factories/stock_factory.py（511 行），1:1 移植。
桌面适配（仅 import，算法/字段/阈值/错误语义不变）：
  - app.server.factories.base → factories.base
  - app.server.repositories.stock_repository.StockRepository → stock_repository.StockRepository
  - app.data.db.normalize_trade_date → list_pages._normalize_trade_date（照搬上游语义）
  - app.server.repositories.get_stock_status_repo → stock_status_repository.get_stock_status_repo
  - app.data.manager.get_data_manager → data_manager.get_data_manager
  - app.engine.factor_engine.FactorEngine → factor_engine.FactorEngine
"""
import logging
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from factories.base import SyncResult, ComputeResult, PipelineResult, ProgressCallback
from stock_repository import StockRepository

logger = logging.getLogger(__name__)


class StockFactory:
    """个股工厂 — 管理个股数据的同步与衍生计算"""

    def __init__(self, stock_repo: StockRepository = None):
        self.repo = stock_repo or StockRepository()

    # RPS 红筛选：与板块/ETF 保持一致的阈值（RPS > 87 视为「红线」）
    RPS_RED_THRESHOLD = 87
    RPS_RED_LEVELS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5}
    RPS_PERIOD_FIELDS = ('rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250')

    def get_stock_list_with_quotes(self, page: Optional[int] = None, page_size: int = 50,
                                   keyword: Optional[str] = None,
                                   filter_mode: Optional[str] = 'enabled',
                                   sort_by: Optional[str] = None, sort_order: str = 'desc',
                                   rps_red: Optional[str] = None,
                                   end_date: Optional[str] = None,
                                   tdx_day: Optional[str] = None,
                                   tdx_week: Optional[str] = None,
                                   tdx_month: Optional[str] = None,
                                   stage2: Optional[str] = None,
                                   min_amount: Optional[float] = None,
                                   min_chg_pct: Optional[float] = None,
                                   min_turnover: Optional[float] = None,
                                   max_turnover: Optional[float] = None) -> Dict[str, Any]:
        """获取个股列表（含当日/5日涨幅与五周期 RPS）

        参数：
          - page/page_size：分页；不传 page 则返回全部
          - keyword：代码、名称或拼音首字母
          - filter_mode：enabled（默认）/disabled/None（全部）
          - end_date：数据基准日 YYYYMMDD，向下对齐到最近实际交易日；None 取全局最新
          - rps_red：one~five，五线红 = rps_10/20/50/120/250 全部 > 87
          - tdx_day/tdx_week/tdx_month：红/绿/蓝，按 stock_status_daily 当日状态筛选
          - stage2：yes/no，按当日 is_stage2 二阶段标记筛选
          - min_amount：成交额下限，单位「亿元」（如 20 表示 20 亿以上）
          - min_chg_pct：当日涨幅下限（%），严格大于（如 4 表示涨幅 > 4%）
          - min_turnover/max_turnover：换手率区间（%），含边界
        """
        from list_pages import _normalize_trade_date as normalize_trade_date

        query: Dict = {}
        if filter_mode == 'enabled':
            query['is_disable'] = {'$ne': True}
        elif filter_mode == 'disabled':
            query['is_disable'] = True

        basics = self.repo.find_many(
            query,
            {'_id': 0, 'stock_code': 1, 'stock_name': 1, 'market': 1, 'liutongguben': 1}
        )

        end_norm = normalize_trade_date(end_date)
        as_of = (self.repo.get_trade_date_leq(None, end_norm) if end_norm
                 else self.repo.get_latest_trade_date())

        quotes: Dict[str, Dict] = {}
        if as_of:
            projection = {
                '_id': 0, 'stock_code': 1, 'close': 1, 'chg_pct': 1, 'chg_5d': 1,
                'rps_10': 1, 'rps_20': 1, 'rps_50': 1, 'rps_120': 1, 'rps_250': 1,
                'is_stage2': 1, 'amount': 1, 'vol': 1,
            }
            quotes = {d['stock_code']: d
                      for d in self.repo.get_all_quotes_by_date(as_of, projection)}

        # 通达信状态（红/绿/蓝）映射，供列展示与筛选
        _ALIAS = {'red': '红', 'green': '绿', 'blue': '蓝'}
        wanted = {
            'day': _ALIAS.get((tdx_day or '').lower(), tdx_day),
            'week': _ALIAS.get((tdx_week or '').lower(), tdx_week),
            'month': _ALIAS.get((tdx_month or '').lower(), tdx_month),
        }
        status_map: Dict[str, Dict] = {}
        try:
            from stock_status_repository import get_stock_status_repo
            status_map = get_stock_status_repo().get_map(as_of)
        except Exception:  # noqa: BLE001
            status_map = {}

        items = []
        for b in basics:
            code = b.get('stock_code')
            if not code:
                continue
            q = quotes.get(code, {})
            st = status_map.get(code) or {}
            # 换手率(%) = 成交量(手)×100 / 流通股本 × 100
            _vol = q.get('vol')
            _ltgb = b.get('liutongguben')
            turnover = (round(_vol * 100 / _ltgb * 100, 2)
                        if _vol and _ltgb and _ltgb > 0 else None)
            items.append({
                'code': code,
                'name': b.get('stock_name') or code,
                'market': b.get('market'),
                'close': q.get('close'),
                'change_pct': q.get('chg_pct'),
                'chg_5d': q.get('chg_5d'),
                'rps_10': q.get('rps_10'),
                'rps_20': q.get('rps_20'),
                'rps_50': q.get('rps_50'),
                'rps_120': q.get('rps_120'),
                'rps_250': q.get('rps_250'),
                'is_stage2': q.get('is_stage2'),
                'amount': q.get('amount'),
                'turnover': turnover,
                'tdx_status': st.get('tdx_status'),
                'tdx_day': st.get('day'),
                'tdx_week': st.get('week'),
                'tdx_month': st.get('month'),
            })

        # 状态筛选（未入库的股票视为无状态，被筛掉）
        for key, val in wanted.items():
            if val:
                field = f'tdx_{key}'
                items = [i for i in items if i.get(field) == val]

        # 关键词搜索（代码 / 名称 / 拼音首字母）
        if keyword:
            from pypinyin import lazy_pinyin, Style
            kw = keyword.lower()

            def get_pinyin(name: str) -> str:
                try:
                    return ''.join(lazy_pinyin(name, style=Style.FIRST_LETTER)).lower()
                except Exception:
                    return ''

            items = [i for i in items if
                     kw in i.get('code', '').lower() or
                     kw in i.get('name', '').lower() or
                     kw in get_pinyin(i.get('name', ''))]

        # 排序（None 值始终排在末尾）
        if sort_by in ('code', 'name', 'close', 'change_pct', 'chg_5d', 'amount', 'turnover') + self.RPS_PERIOD_FIELDS:
            reverse = sort_order == 'desc'
            items.sort(
                key=lambda i: (i.get(sort_by) if i.get(sort_by) is not None
                               else (float('-inf') if reverse else float('inf'))),
                reverse=reverse,
            )

        # RPS 红筛选（1~5 线红）
        need_red = self.RPS_RED_LEVELS.get((rps_red or '').lower())
        if need_red:
            items = [
                i for i in items
                if sum(1 for f in self.RPS_PERIOD_FIELDS
                       if i.get(f) is not None and i[f] > self.RPS_RED_THRESHOLD) >= need_red
            ]

        # 二阶段筛选（is_stage2 当日标记）
        if stage2 in ('yes', 'no'):
            if stage2 == 'yes':
                items = [i for i in items if i.get('is_stage2') is True]
            else:
                items = [i for i in items if i.get('is_stage2') is not True]

        # 成交额筛选（min_amount 单位为亿元，amount 单位为元）
        if min_amount is not None and min_amount > 0:
            threshold = float(min_amount) * 1e8
            items = [i for i in items
                     if i.get('amount') is not None and i['amount'] > threshold]

        # 当日涨幅下限（严格大于）
        if min_chg_pct is not None:
            items = [i for i in items
                     if i.get('change_pct') is not None and i['change_pct'] > float(min_chg_pct)]

        # 换手率区间（%）含边界
        if min_turnover is not None:
            items = [i for i in items
                     if i.get('turnover') is not None and i['turnover'] >= float(min_turnover)]
        if max_turnover is not None:
            items = [i for i in items
                     if i.get('turnover') is not None and i['turnover'] <= float(max_turnover)]

        total = len(items)
        if page is not None:
            start = (page - 1) * page_size
            items = items[start:start + page_size]

        return {
            'success': True,
            'total': total,
            'items': items,
            'end_date': as_of,
        }

    def get_stock_rps(self, code: str, start_date: Optional[str] = None,
                      end_date: Optional[str] = None, period: str = 'day') -> Optional[Dict[str, Any]]:
        """获取个股/板块/指数的 RPS 数据"""
        from calendar_db import get_db

        db = get_db()

        # 根据代码前缀判断集合
        if code.startswith('88'):
            coll = db['sector_daily']
        elif code.startswith(('00', '30', '60', '68')):
            coll = db['stock_daily']
        else:
            coll = db['index_daily']

        query = {"stock_code": code}
        if start_date or end_date:
            query["trade_date"] = {}
            if start_date:
                query["trade_date"]["$gte"] = start_date
            if end_date:
                query["trade_date"]["$lte"] = end_date

        cursor = coll.find(
            query,
            {"_id": 0, "stock_code": 1, "trade_date": 1,
             "rps_10": 1, "rps_20": 1, "rps_50": 1, "rps_120": 1, "rps_250": 1,
             "chg_10": 1, "chg_20": 1, "chg_50": 1, "chg_120": 1, "chg_250": 1}
        ).sort("trade_date", 1)
        data = list(cursor)

        if not data:
            return None

        result = [
            {
                "date": item["trade_date"], "code": item["stock_code"],
                "rps_10": item.get("rps_10"), "rps_20": item.get("rps_20"),
                "rps_50": item.get("rps_50"), "rps_120": item.get("rps_120"),
                "rps_250": item.get("rps_250"),
                "chg_10": item.get("chg_10"), "chg_20": item.get("chg_20"),
                "chg_50": item.get("chg_50"), "chg_120": item.get("chg_120"),
                "chg_250": item.get("chg_250"),
            }
            for item in data
        ]

        # 按周期聚合
        if period == "week":
            result = self._aggregate_by_week(result)
        elif period == "month":
            result = self._aggregate_by_month(result)

        return {"code": code, "period": period, "total": len(result), "data": result}

    def _aggregate_by_week(self, data: List[Dict]) -> List[Dict]:
        """按周聚合 RPS 数据"""
        aggregated = []
        current_week = None
        week_items = []

        for item in data:
            dt = datetime.strptime(item["date"], "%Y%m%d")
            year, week_num, _ = dt.isocalendar()
            week_key = f"{year}-W{week_num:02d}"

            if current_week != week_key and week_items:
                last_rps = week_items[-1].copy()
                last_rps["date"] = week_items[0]["date"]
                aggregated.append(last_rps)
                week_items = []

            current_week = week_key
            week_items.append(item)

        if week_items:
            last_rps = week_items[-1].copy()
            last_rps["date"] = week_items[0]["date"]
            aggregated.append(last_rps)

        return aggregated

    def _aggregate_by_month(self, data: List[Dict]) -> List[Dict]:
        """按月聚合 RPS 数据"""
        aggregated = []
        current_month = None
        month_items = []

        for item in data:
            month_key = item["date"][:6]

            if current_month != month_key and month_items:
                last_rps = month_items[-1].copy()
                last_rps["date"] = month_items[0]["date"]
                aggregated.append(last_rps)
                month_items = []

            current_month = month_key
            month_items.append(item)

        if month_items:
            last_rps = month_items[-1].copy()
            last_rps["date"] = month_items[0]["date"]
            aggregated.append(last_rps)

        return aggregated

    def get_rps_by_date(self, trade_date: str, min_rps: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """获取指定日期的 RPS 数据"""
        from calendar_db import get_db

        db = get_db()
        query = {"trade_date": trade_date}
        rps_projection = {
            "_id": 0, "stock_code": 1, "trade_date": 1,
            "rps_10": 1, "rps_20": 1, "rps_50": 1, "rps_120": 1, "rps_250": 1,
            "chg_10": 1, "chg_20": 1, "chg_50": 1, "chg_120": 1, "chg_250": 1,
        }

        data = []
        for coll_name in ['stock_daily', 'sector_daily', 'index_daily']:
            cursor = db[coll_name].find(query, rps_projection)
            data.extend(list(cursor))

        if not data:
            return None

        result = []
        for item in data:
            rps_record = {
                "code": item["stock_code"], "date": item["trade_date"],
                "rps_10": item.get("rps_10"), "rps_20": item.get("rps_20"),
                "rps_50": item.get("rps_50"), "rps_120": item.get("rps_120"),
                "rps_250": item.get("rps_250"),
                "chg_10": item.get("chg_10"), "chg_20": item.get("chg_20"),
                "chg_50": item.get("chg_50"), "chg_120": item.get("chg_120"),
                "chg_250": item.get("chg_250"),
            }
            if min_rps is not None:
                has_valid_rps = any(
                    rps_record[r] is not None and rps_record[r] >= min_rps
                    for r in ["rps_10", "rps_20", "rps_50", "rps_120", "rps_250"]
                )
                if not has_valid_rps:
                    continue
            result.append(rps_record)

        return {"trade_date": trade_date, "total": len(result), "data": result}

    # 数据源优先级
    DATA_SOURCES = ['pytdx', 'akshare', 'baostock', 'yfinance']

    def sync_daily(self, target_date: Optional[str] = None,
                   max_workers: int = 16,
                   task_id: str = None,
                   progress_callback: Callable = None,
                   single_date: bool = False) -> SyncResult:
        """
        同步个股日线数据（多数据源备份）
        数据源优先级：pytdx → akshare → baostock → yfinance
        :param target_date: 指定日期 YYYYMMDD，None 同步到最新
        :param task_id: 任务ID，用于更新进度
        :param progress_callback: 进度回调函数 (current, total, message)
        :return: SyncResult，失败率超过5%则标记失败
        """
        callback = ProgressCallback(progress_callback)

        try:
            enabled_stocks = self.repo.get_enabled_codes()
            total = len(enabled_stocks)

            if total == 0:
                return SyncResult(success=True, message='无启用股票', total=0)

            callback.update(0, total, '开始同步个股日线...')

            # 调用 data_manager 的同步逻辑（已包含多数据源备份）
            from data_manager import get_data_manager
            dm = get_data_manager()

            end_date = target_date or datetime.now().strftime('%Y%m%d')

            # 创建内部回调，更新步骤进度而不是顶层进度
            def step_progress_callback(current, total, message=''):
                callback.update(current, total, message)

            # 传递 task_id 和 progress_callback 给 dm.sync_daily_data()
            result = dm.sync_daily_data(
                stock_codes=enabled_stocks,
                end_date=end_date,
                task_id=task_id,
                max_workers=max_workers,
                is_external=True,
                progress_callback=step_progress_callback,
                single_date=single_date,
            )

            success_count = result.get('success', 0)
            fail_count = result.get('fail', 0)
            skipped_count = result.get('skipped', 0)
            sources = result.get('sources', {})

            # 计算失败率
            if total > 0:
                fail_rate = fail_count / total
                if fail_rate > 0.05:
                    callback.complete(f'个股日线同步失败: 失败率 {fail_rate:.1%} 超过阈值')
                    return SyncResult(
                        success=False,
                        message=f'失败率 {fail_rate:.1%} 超过5%阈值',
                        total=total,
                        synced=success_count,
                        failed=fail_count,
                        skipped=skipped_count
                    )

            source_msg = ', '.join([f"{k}: {v}" for k, v in sources.items()])
            callback.complete(f'个股日线同步完成: 成功 {success_count}, 失败 {fail_count}, 跳过 {skipped_count}。数据源: {source_msg}')
            return SyncResult(
                success=True,
                message=f'个股日线同步完成: 成功 {success_count}, 失败 {fail_count}, 跳过 {skipped_count}。数据源: {source_msg}',
                total=total,
                synced=success_count,
                failed=fail_count,
                skipped=skipped_count
            )
        except Exception as e:
            logger.error(f'同步个股日线失败: {e}')
            return SyncResult(success=False, message=str(e))

    def compute_rps(self, target_date: Optional[str] = None,
                    progress_callback: Callable = None) -> ComputeResult:
        """
        计算个股 RPS
        :param target_date: 指定日期重算，None 从最新日期回溯
        """
        callback = ProgressCallback(progress_callback)

        try:
            callback.update(0, 1, '计算个股RPS...')

            # 调用 factor_engine 的 RPS 计算
            from factor_engine import FactorEngine
            engine = FactorEngine()
            result = engine.calculate_rps(data_type='stock', max_dates=None, target_date=target_date)

            callback.complete(f'个股RPS计算完成: {result}')
            return ComputeResult(success=True, message=f'个股RPS计算完成: {result}')
        except Exception as e:
            logger.error(f'计算个股RPS失败: {e}')
            return ComputeResult(success=False, message=str(e))

    def compute_chg(self, target_date: Optional[str] = None,
                    progress_callback: Callable = None) -> ComputeResult:
        """计算个股区间涨幅（5/10/20/50/120/250日）"""
        callback = ProgressCallback(progress_callback)

        try:
            callback.update(0, 1, '计算个股涨幅...')

            # 调用 data_manager 的涨幅计算
            from data_manager import get_data_manager
            dm = get_data_manager()
            dm.calculate_chg_fields(target='stock', trade_date=target_date)

            callback.complete('个股涨幅计算完成')
            return ComputeResult(success=True, message='个股涨幅计算完成')
        except Exception as e:
            logger.error(f'计算个股涨幅失败: {e}')
            return ComputeResult(success=False, message=str(e))

    def compute_ma(self, target_date: Optional[str] = None,
                   progress_callback: Callable = None) -> ComputeResult:
        """计算个股均线（MA10/20/50/120 + VOL_MA5/10/20/50）"""
        callback = ProgressCallback(progress_callback)

        try:
            callback.update(0, 1, '计算个股均线...')

            # 调用 data_manager 的均线计算
            from data_manager import get_data_manager
            dm = get_data_manager()
            dm.calculate_all_derived_fields(target='stock', trade_date=target_date)

            callback.complete('个股均线计算完成')
            return ComputeResult(success=True, message='个股均线计算完成')
        except Exception as e:
            logger.error(f'计算个股均线失败: {e}')
            return ComputeResult(success=False, message=str(e))

    def run_full_pipeline(self, target_date: Optional[str] = None,
                          progress_callback: Callable = None) -> PipelineResult:
        """
        执行个股全流程：sync_daily → compute_chg → compute_ma → compute_rps
        一键更新时调用此方法
        注意：compute_rps 依赖 compute_chg 的结果，顺序不可调换
        """
        result = PipelineResult()

        result.add_step('sync_daily', self.sync_daily(target_date, progress_callback=progress_callback))
        result.add_step('compute_chg', self.compute_chg(target_date, progress_callback))
        result.add_step('compute_ma', self.compute_ma(target_date, progress_callback))
        result.add_step('compute_rps', self.compute_rps(target_date, progress_callback))

        return result
