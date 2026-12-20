"""数据缺失检测与恢复状态服务 —— 照搬上游 app/server/services/data_gap_service.py
（仅存储适配：app.data.db → calendar_db；app.server.services.backfill_service.iter_workdays → holidays.filter_workdays）。
桌面端 recover 管线依赖未移植的 one_click_orchestrator，按契约显式返回「暂不可用」，get_status 必须真实实现。
"""
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_ALLOWED_MISSING_DAYS = 2
EXPECTED_CLOSE_HOUR = 16
COVERAGE_MIN_RATIO = 0.95

MARKETS = [
    ('index', '指数', 'index_daily', 'index_basics'),
    ('stock', '个股', 'stock_daily', 'stock_basics'),
    ('sector', '板块', 'sector_daily', 'sector_basics'),
    ('etf', 'ETF', 'etf_daily', 'etf_basics'),
]

from calendar_db import get_db  # 同步：SQLite 存储适配层（替代 app.data.db.get_db）


def _is_etf_market(market_key: str) -> bool:
    return market_key == 'etf'


def latest_trade_date(now: Optional[datetime] = None) -> str:
    """今天及之前最近的一个交易日（YYYYMMDD）。"""
    from holidays import is_workday

    now = now or datetime.now()
    day = datetime(now.year, now.month, now.day)
    for _ in range(400):
        date_str = day.strftime('%Y%m%d')
        if is_workday(date_str):
            return date_str
        day -= timedelta(days=1)
    return now.strftime('%Y%m%d')


def expected_latest_trade_date(now: Optional[datetime] = None) -> str:
    """预期最新「已收盘」交易日（YYYYMMDD）。"""
    from holidays import is_workday

    now = now or datetime.now()
    today = now.strftime('%Y%m%d')
    if is_workday(today) and now.hour >= EXPECTED_CLOSE_HOUR:
        return today
    prev = datetime(now.year, now.month, now.day) - timedelta(days=1)
    return latest_trade_date(prev)


def latest_complete_date(db=None) -> Optional[str]:
    """base_data_daily 中最后一个完整（is_final=True）日期。"""
    if db is None:
        db = get_db()
    latest = db['base_data_daily'].find_one(
        {'is_final': True},
        projection={'date': 1, '_id': 0},
        sort=[('date', -1)],
    )
    if latest and latest.get('date'):
        return latest['date']
    return None


def missing_trade_dates(now: Optional[datetime] = None, db=None,
                        last_complete: Optional[str] = None) -> List[str]:
    """返回「最后完整日期 + 1」到「预期最新交易日」之间缺失的交易日（升序）。"""
    if db is None:
        db = get_db()
    if last_complete is None:
        last_complete = latest_complete_date(db)
    expected = expected_latest_trade_date(now)
    if not last_complete or not expected or last_complete >= expected:
        return []

    start = (datetime.strptime(last_complete, '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
    # 复用 holidays.filter_workdays 作为 iter_workdays 的等价实现
    from holidays import filter_workdays
    return filter_workdays(start, expected)


def _market_expected(db) -> Dict[str, int]:
    """各市场基础信息数量（预期日线覆盖数）。"""
    expected: Dict[str, int] = {}
    for key, _label, _daily_coll, basics_coll in MARKETS:
        if _is_etf_market(key):
            expected[key] = db[basics_coll].count_documents({})
        else:
            expected[key] = db[basics_coll].count_documents({'is_disable': False})
    return expected


def _market_coverage(db, date_str: str, expected_map: Dict[str, int] = None) -> Dict[str, Dict]:
    """单日各市场日线覆盖情况（预期数 / 实际数 / 是否达标）。"""
    if expected_map is None:
        expected_map = _market_expected(db)
    coverage: Dict[str, Dict] = {}
    for key, label, daily_coll, _basics_coll in MARKETS:
        expected = expected_map[key]
        actual = db[daily_coll].count_documents(
            {'trade_date': date_str, 'is_final': True, 'close': {'$gt': 0}})
        coverage[key] = {
            'label': label,
            'expected': expected,
            'actual': actual,
            'ok': expected > 0 and actual >= int(expected * COVERAGE_MIN_RATIO),
        }
    return coverage


def get_status(now: Optional[datetime] = None, db=None) -> Dict:
    """查询数据缺失状态（是否锁定、缺失交易日列表、各市场覆盖情况）。"""
    if db is None:
        db = get_db()
    last_complete = latest_complete_date(db)
    expected = expected_latest_trade_date(now)
    missing = missing_trade_dates(now, db, last_complete)
    expected_map = _market_expected(db)

    details: List[Dict] = []
    if missing:
        for date_str in missing:
            details.append({
                'date': date_str,
                'markets': _market_coverage(db, date_str, expected_map),
            })

    expected_date = expected_latest_trade_date(now)
    return {
        # 已批准差异（用户明确要求）：上游为 len(missing) > MAX_ALLOWED_MISSING_DAYS（缺3天才锁定），
        # 桌面端按用户要求改为 >=，即缺失 2 个及以上交易日即锁定顶部入口（只剩数据恢复页与设置页）。
        # 空库（base_data_daily 无 is_final 行，latest_complete_date 为 None）→ 无法计算缺口区间
        # （missing_trade_dates 返回 []），但首次使用/数据被清空时同样必须进数据恢复页（导入初始数据），
        # 否则首页全是「无数据」。桌面适配：空库一律视为锁定。
        'locked': last_complete is None or len(missing) >= MAX_ALLOWED_MISSING_DAYS,
        'missing_count': len(missing),
        'missing_dates': missing,
        'latest_complete_date': last_complete,
        'expected_latest_date': expected_date,
        'details': details,
        'checked_at': datetime.now().isoformat(),
        'max_allowed': MAX_ALLOWED_MISSING_DAYS,
    }


def get_one_click_orchestrator():
    """桌面端一键更新多日管线（照搬上游 orchestrators/one_click_update.py）"""
    from orchestrators import get_one_click_orchestrator as _get
    return _get()
