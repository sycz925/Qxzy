#!/usr/bin/env python3
"""日历复盘模块的仓储/服务单例与桌面适配（Mongo→SQLite / FastAPI shim / 任务管理器）。

上游对应：
- app/server/repositories/__init__.py 的 get_calendar_repo / get_market_review_repo / ...
- app/data/task_manager.py 的 TaskManager（桌面适配为 task_service.py 的 JSON-RPC 任务）
- app/data/task_repository（桌面适配为 sync_tasks 表）
- app/data/deepseek_analyst 的 get_deepseek_analyst / is_deepseek_available（桌面只读 env + system_config）
- app/server/services/market_sectors.is_full_score_rps
- app/server/services/strategy_service.match_strategies_for_dates（桌面暂未移植 → 返回 {}）
"""

import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import db as db_module
import task_service
from calendar_db import get_db

logger = logging.getLogger(__name__)

# ========== FastAPI 兼容 shim（calendar_data.py 直接沿用上游装饰器写法）==========


def Query(default: Any = None, **kwargs) -> Any:
    """FastAPI Query 参数的桌面替身：直接返回默认值（RPC 入口显式传参）。"""
    return default


class HTTPException(Exception):
    def __init__(self, status_code: int = 500, detail: Any = None, **kwargs):
        self.status_code = status_code
        self.detail = detail
        super().__init__(f'{status_code}: {detail}')


class APIRouter:
    """FastAPI APIRouter 的桌面替身：装饰器原样返回函数（路由由 calendar_data 的 RPC 入口调用）。"""

    def __init__(self, *args, **kwargs):
        pass

    def get(self, *args, **kwargs):
        def deco(fn):
            return fn
        return deco

    post = put = delete = patch = get


# ========== 指数仓储（calendar 模块只用到 get_trend_at / get_enabled_list）=====


class IndexRepository:
    """上游 app/server/repositories/index_repository.py 的最小子集（桌面 SQLite 适配）。"""

    def __init__(self):
        self._daily = None
        self._collection = None

    @property
    def daily(self):
        if self._daily is None:
            self._daily = get_db()['index_daily']
        return self._daily

    @property
    def collection(self):
        if self._collection is None:
            self._collection = get_db()['index_basics']
        return self._collection

    def get_trend_at(self, code: str, trade_date: Optional[str] = None) -> Optional[Dict]:
        """取该指数 <= trade_date 的最后一个交易日的 close/ma20/ma50/ma200（照搬上游）"""
        query: Dict[str, Any] = {'stock_code': code, 'close': {'$gt': 0}}
        if trade_date:
            query['trade_date'] = {'$lte': trade_date}
        return self.daily.find_one(
            query,
            {'trade_date': 1, 'close': 1, 'ma20': 1, 'ma50': 1, 'ma200': 1},
            sort=[('trade_date', -1)],
        )

    def get_enabled_list(self) -> List[Dict]:
        return list(self.collection.find(
            {'is_disable': {'$ne': True}},
            {'code': 1, 'name': 1, 'tdx_code': 1, 'market': 1},
        ))

    def list_daily_codes(self) -> List[str]:
        return list(self.daily.distinct('stock_code'))

    def get_daily_series(self, code: str) -> List[Dict]:
        return list(self.daily.find({'stock_code': code}).sort('trade_date', 1))

    def bulk_write_daily(self, operations, ordered: bool = False):
        raise NotImplementedError('桌面端未移植 compute_index_ma（index_trend.compute_index_ma 待同步）')

    def get_by_code(self, code: str) -> Optional[Dict]:
        """根据指数代码获取指数信息（照搬上游）"""
        return self.collection.find_one({'code': code}, {'_id': 0})

    def get_close_series(self, code: str, start_date: Optional[str] = None,
                         end_date: Optional[str] = None) -> List[Dict]:
        """收盘价序列（按日期升序），供宽基监控叠加基准指数（照搬上游）"""
        query: Dict[str, Any] = {'stock_code': code, 'close': {'$gt': 0}}
        if start_date or end_date:
            rng: Dict[str, Any] = {}
            if start_date:
                rng['$gte'] = start_date
            if end_date:
                rng['$lte'] = end_date
            query['trade_date'] = rng
        return list(self.daily.find(
            query, {'_id': 0, 'trade_date': 1, 'close': 1}
        ).sort('trade_date', 1))


# ========== 仓储单例 ==========

_calendar_repo = None
_market_review_repo = None
_weekly_summary_repo = None
_monthly_summary_repo = None
_index_repo = None


def get_calendar_repo():
    global _calendar_repo
    if _calendar_repo is None:
        from calendar_repository import CalendarRepository
        _calendar_repo = CalendarRepository()
    return _calendar_repo


def get_market_review_repo():
    global _market_review_repo
    if _market_review_repo is None:
        from market_review_repository import MarketReviewRepository
        _market_review_repo = MarketReviewRepository()
    return _market_review_repo


def get_weekly_summary_repo():
    global _weekly_summary_repo
    if _weekly_summary_repo is None:
        from summary_repository import WeeklySummaryRepository
        _weekly_summary_repo = WeeklySummaryRepository()
    return _weekly_summary_repo


def get_monthly_summary_repo():
    global _monthly_summary_repo
    if _monthly_summary_repo is None:
        from summary_repository import MonthlySummaryRepository
        _monthly_summary_repo = MonthlySummaryRepository()
    return _monthly_summary_repo


def get_index_repo():
    global _index_repo
    if _index_repo is None:
        _index_repo = IndexRepository()
    return _index_repo


_stock_repo = None
_sector_repo = None
_market_analysis_repo = None


def get_stock_repo():
    global _stock_repo
    if _stock_repo is None:
        from stock_repository import StockRepository
        _stock_repo = StockRepository()
    return _stock_repo


def get_sector_repo():
    global _sector_repo
    if _sector_repo is None:
        from sector_repository import SectorRepository
        _sector_repo = SectorRepository()
    return _sector_repo


def get_market_analysis_repo():
    global _market_analysis_repo
    if _market_analysis_repo is None:
        from market_analysis_repository import MarketAnalysisRepository
        _market_analysis_repo = MarketAnalysisRepository()
    return _market_analysis_repo


# ========== 任务仓储 / 任务管理器适配（sync_tasks 表 ↔ task_service）==========


class _TaskRepoAdapter:
    """上游 TaskRepository 的桌面适配（只读/查询；写操作走 task_service）。"""

    def __init__(self):
        self.collection = get_db()['sync_tasks']

    def get_by_task_id(self, task_id: str) -> Optional[Dict]:
        row = self.collection.find_one({'task_id': task_id})
        return row

    def find_running_by_stock_name(self, name_regex: str) -> Optional[Dict]:
        # 上游按 current_stock_name 正则匹配运行中的任务
        return self.collection.find_one(
            {'status': 'running', 'current_stock_name': {'$regex': name_regex}},
            sort=[('created_at', -1)],
        )

    def get_running_tasks(self) -> List[Dict]:
        return list(self.collection.find({'status': 'running'}).sort('created_at', -1))

    def get_running_task(self) -> Optional[Dict]:
        return self.collection.find_one({'status': 'running'}, sort=[('created_at', -1)])


_task_repo = None


def get_task_repo():
    global _task_repo
    if _task_repo is None:
        _task_repo = _TaskRepoAdapter()
    return _task_repo


class _TaskManagerAdapter:
    """上游 TaskManager（Mongo sync_tasks 文档）的桌面适配 → task_service（JSON-RPC 任务中心）。"""

    def get_task(self, task_id: str) -> Optional[Dict]:
        st = task_service.get_status(task_id)
        if not st or st.get('status') == 'not_found':
            return None
        return st

    def get_task_dict(self, task_id: str) -> Optional[Dict]:
        return self.get_task(task_id)

    def create_task_with_steps(self, steps: List[Dict], name: str = '') -> str:
        return task_service.create_task(name, steps)

    def create_task(self, name: str = '', steps: List[Dict] = None) -> str:
        """上游 task_manager.create_task 签名（market_review.generate_ai_analysis 用）"""
        return task_service.create_task(name, steps or [])

    def start_step(self, task_id: str, step_index: int):
        st = self.get_task(task_id) or {}
        steps = st.get('steps') or []
        step_name = (steps[step_index].get('name')
                     if step_index < len(steps) else f'步骤{step_index + 1}')
        task_service.start_step(task_id, step_index)
        task_service.update_progress(task_id, current_stock_name=f'正在执行: {step_name}')

    def complete_step(self, task_id: str, step_index: int, message: str = ''):
        st = self.get_task(task_id) or {}
        steps = st.get('steps') or []
        step_name = (steps[step_index].get('name')
                     if step_index < len(steps) else f'步骤{step_index + 1}')
        task_service.complete_step(task_id, step_index, message)
        task_service.update_progress(task_id, current_stock_name=f'完成: {step_name}')

    def fail_step(self, task_id: str, step_index: int, error: str):
        st = self.get_task(task_id) or {}
        steps = st.get('steps') or []
        step_name = (steps[step_index].get('name')
                     if step_index < len(steps) else f'步骤{step_index + 1}')
        task_service.update_progress(task_id, current_stock_name=f'失败: {step_name}', message=error)

    def update_task_progress(self, task_id: str, current_stock: Optional[str] = None,
                             current_stock_name: Optional[str] = None,
                             increment_completed: int = 0, increment_failed: int = 0,
                             increment_skipped: int = 0,
                             total_count: Optional[int] = None,
                             completed_count: Optional[int] = None,
                             sources: Optional[Dict[str, int]] = None,
                             failed_stock: Optional[Dict] = None,
                             **kwargs):
        task_service.update_progress(
            task_id,
            completed_count=completed_count,
            total_count=total_count,
            current_stock_name=current_stock_name or current_stock or None,
            message=kwargs.get('message'),
        )

    def complete_task(self, task_id: str, message: str = '', sources: Optional[Dict] = None):
        task_service.complete_task(task_id, message)

    def fail_task(self, task_id: str, error: str):
        task_service.fail_task(task_id, error)

    def is_cancelled(self, task_id: str) -> bool:
        return task_service.is_cancelled(task_id)


_task_manager = None


def get_task_manager():
    global _task_manager
    if _task_manager is None:
        _task_manager = _TaskManagerAdapter()
    return _task_manager


# ========== 评分/策略/指数状态辅助 ==========


def _n(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def is_full_score_rps(rps_10: Any, rps_20: Any, rps_50: Any,
                      rps_120: Any, rps_250: Any) -> bool:
    """照搬上游 app/server/services/market_sectors.py（满分板块：短/中/长 RPS 全 >99）。"""
    short_hot = _n(rps_10) > 99 or _n(rps_20) > 99
    mid_hot = _n(rps_50) > 99
    long_hot = _n(rps_120) > 99 or _n(rps_250) > 99
    return bool(short_hot and mid_hot and long_hot)


def match_strategies_for_dates(dates: List[str]) -> Dict[str, List[Any]]:
    """桌面暂未移植「策略推荐」（依赖上游 strategy_service / ETF 轮动数据）。

    返回空映射：日历页该列显示为空。已在 docs/parity/projects-calendar-parity.md
    与 SOURCE_MAP.md 登记为「待同步」。
    """
    return {}


def get_index_tdx_status_map(code: str, dates: List[str], **kwargs) -> Dict[str, str]:
    """照搬上游 app/engine/watchlist_alert.get_index_tdx_status_map（见 index_status.py）。"""
    from index_status import get_index_tdx_status_map as _impl
    return _impl(code, dates)


# ========== DeepSeek 分析师（照搬上游 get_deepseek_analyst 的最小属性集）=====


class _DeepSeekAnalyst:
    """只保留 upstream DeepSeekAnalyst 的配置属性（周/月总结只用到这几个）。"""

    def __init__(self):
        self.api_key = os.environ.get('DEEPSEEK_API_KEY', '')
        self.base_url = 'https://api.deepseek.com'
        self.model = 'deepseek-v4-pro'
        self.enable_thinking = True
        self.temperature = 0.3


_analyst: Optional[_DeepSeekAnalyst] = None


def get_deepseek_analyst():
    """优先用照搬上游的 deepseek_analyst.get_deepseek_analyst（含 analyze/完整方法）。"""
    try:
        from deepseek_analyst import get_deepseek_analyst as _impl
        return _impl()
    except Exception:
        pass
    global _analyst
    if _analyst is None:
        _analyst = _DeepSeekAnalyst()
    return _analyst


def is_peak_time(now: datetime) -> bool:
    """照搬上游 is_peak_time：周一至周五且非法定节假日 的 09:00-12:00、14:00-18:00"""
    today = now.strftime('%Y%m%d')
    t = now.hour * 60 + now.minute
    try:
        from holidays import is_workday
        trading_day = is_workday(today)
    except Exception:
        trading_day = now.weekday() < 5
    return trading_day and (540 <= t < 720 or 840 <= t < 1080)


def is_deepseek_available() -> tuple:
    """照搬上游 is_deepseek_available（system_config.deepseek_time_limit=False 时忽略时间窗口）。"""
    try:
        rows = db_module.query('SELECT value FROM system_config WHERE key = ?',
                               ['deepseek_time_limit'])
        if rows:
            raw = rows[0].get('value')
            try:
                import json as _json
                val = _json.loads(raw) if isinstance(raw, str) else raw
            except Exception:
                val = raw
            if val is False:
                return True, ''
    except Exception:
        pass
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    if is_peak_time(now):
        return False, (
            f"DeepSeek API 当前为高峰时段（工作日 9:00-12:00、14:00-18:00），"
            f"当前 {now.strftime('%H:%M')}，请在空闲时段使用"
        )
    return True, ''


# ========== 大盘研判预计算 / AI 分析（桌面已移植 market_data_service + market_ai + deepseek_analyst）==========


def precompute_market_daily(date_str: str):
    """照搬上游 calendar_service._run_fill_ai_task 的预计算调用（market_data_service 已移植 1.0.1）。"""
    from market_data_service import precompute_market_daily as _impl
    return _impl(date_str)


def call_deepseek(date_str: str, market_data: Dict):
    """照搬上游 market_ai.call_deepseek（已移植）。"""
    from market_ai import call_deepseek as _impl
    return _impl(date_str, market_data)


class _MonthlyRecalcOrchestrator:
    def execute(self, year: int, month: int) -> str:
        raise NotImplementedError('桌面端暂未移植：月度重算编排依赖大盘研判预计算（待同步）')


def get_monthly_recalc_orchestrator() -> _MonthlyRecalcOrchestrator:
    return _MonthlyRecalcOrchestrator()


# ========== 系统配置仓储（照搬上游 get_system_config_repo；桌面最小实现见 position_repository.SystemConfigRepository）==========
_system_config_repo = None


def get_system_config_repo():
    global _system_config_repo
    if _system_config_repo is None:
        from position_repository import SystemConfigRepository
        _system_config_repo = SystemConfigRepository()
    return _system_config_repo
