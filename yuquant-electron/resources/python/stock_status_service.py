"""
Stock Status Service —— 个股「通达信 MA7 变色线」状态（日/周/月，红/绿/蓝）

口径统一收口在 `app/engine/tdx_status.py`（与 K 线主图 `calculateTDXOverlay`、
关注预警 `_calc_tdx_status` 完全一致）：
- 红：EMA7↑ 且 EMA21↑ 且 MACD↑ 且（MA10↑ 或 收盘 > MA50）
- 绿：(EMA7↓ 或 EMA21↓) 且 MACD↓
- 蓝：其它；样本不足 7 根（MA7 未成形）也记蓝；不足 11 根不能判 MA10↑、不足 50 根不能判 收盘 > MA50

实现要点：
1. 状态是「序列末端方向」的函数，所以每一根都需要它自己前面的 N 根；
2. 为了能一次算多天（历史回填），按「每只股票 × 每个目标日」取窗口后**跨股票向量化**做 EMA，
   避免 5000 只 × 120 天 × 3 周期的 Python 循环；
3. 停牌日先从序列里剔除（与 watchlist 口径一致）。
"""
import bisect
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from daily_filters import traded_filter
from calendar_db import get_db
from tdx_status import (
    MIN_BARS,
    MIN_BARS_RED,
    STATUS_BLUE,
    STATUS_GREEN,
    STATUS_RED,
    WINDOW_BARS,
    ema_series as _ema_series,
    status_from_window as _status_from_window,
    valid_counts as _valid_counts,
)

logger = logging.getLogger(__name__)

# 状态覆盖的品种 → 日线集合（个股/ETF/板块；指数状态已存在 index_daily.tdx_status，不重复存）
TYPE_COLLECTIONS = {'stock': 'stock_daily', 'etf': 'etf_daily', 'sector': 'sector_daily'}
DEFAULT_TYPES = ('stock', 'etf', 'sector')

# WINDOW_BARS / MIN_BARS / MIN_BARS_RED / STATUS_* 统一来自 app.engine.tdx_status
# 计算历史区间时需要向前多取的周期数（月线最长，200 个月末 ≈ 4200 个交易日）
CALENDAR_INDEX = '000300'


# --------------------------------------------------------------------------- #
# 交易日历与周期末日期
# --------------------------------------------------------------------------- #
def _calendar_upto(end_date: Optional[str] = None) -> List[str]:
    """沪深300 的交易日序列（升序，只到 end_date）"""
    db = get_db()
    query = {'stock_code': CALENDAR_INDEX}
    if end_date:
        query['trade_date'] = {'$lte': end_date}
    cursor = db['index_daily'].find(query, {'_id': 0, 'trade_date': 1}).sort('trade_date', 1)
    return [d['trade_date'] for d in cursor]


def _period_end_dates(dates: Sequence[str], kind: str) -> List[str]:
    """把交易日序列压成「每个周期最后一个交易日」（升序）"""
    last: Dict[str, str] = {}
    for d in dates:
        dt = datetime.strptime(d, '%Y%m%d')
        key = dt.strftime('%G-%V') if kind == 'week' else d[:6]
        last[key] = d
    return sorted(last.values())


# --------------------------------------------------------------------------- #
# 取数与向量化 EMA
# --------------------------------------------------------------------------- #
def _load_close_matrix(
    dates: Sequence[str], kind: str = 'stock', codes: Optional[Sequence[str]] = None
) -> Tuple[np.ndarray, List[str], Dict[str, int]]:
    """返回 (matrix[日期下标, 股票下标], codes, {date: idx})，缺失记 NaN

    codes 传入时按该顺序对齐列（多市场矩阵必须共用同一套列）；
    不传则按本批数据里的代码排序确定列。
    """
    if not dates:
        return np.empty((0, 0)), [], {}
    coll_name = TYPE_COLLECTIONS.get(kind)
    if not coll_name:
        raise ValueError(f'不支持的状态品种: {kind!r}')
    db = get_db()
    query = {'trade_date': {'$in': list(dates)}, 'close': {'$gt': 0}}
    query.update(traded_filter(kind))
    # 流式填矩阵：500 日 × 5200 只 ≈ 260 万行，list(cursor) 会占数百 MB
    if codes is None:
        codes = sorted(db[coll_name].distinct('stock_code', query))
    if not codes:
        return np.empty((len(dates), 0)), [], {d: i for i, d in enumerate(dates)}

    cursor = db[coll_name].find(
        query, {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'close': 1}
    )
    date_idx = {d: i for i, d in enumerate(dates)}
    code_idx = {c: i for i, c in enumerate(codes)}
    mat = np.full((len(dates), len(codes)), np.nan, dtype=float)
    for r in cursor:
        i = date_idx.get(r['trade_date'])
        j = code_idx.get(r['stock_code'])
        if i is not None and j is not None:
            mat[i, j] = float(r['close'])
    return mat, codes, date_idx


# _ema_series / _status_from_window / _valid_counts 统一来自 app.engine.tdx_status
# （此处以别名导入，保持函数名与既有调用方一致）

def _ffill(mat: np.ndarray) -> np.ndarray:
    """沿时间轴前向填充（停牌/未上市造成的空洞），开头仍空则后向填充"""
    out = mat.copy()
    for i in range(1, out.shape[0]):
        mask = np.isnan(out[i])
        out[i, mask] = out[i - 1, mask]
    for i in range(out.shape[0] - 2, -1, -1):
        mask = np.isnan(out[i])
        out[i, mask] = out[i + 1, mask]
    return out


# --------------------------------------------------------------------------- #
# 核心：给定一组目标交易日，算出所有股票的日/周/月状态
# --------------------------------------------------------------------------- #
def compute_status_for_dates(
    target_dates: Sequence[str], kind: str = 'stock'
) -> List[Dict]:
    """返回 [{type, code, trade_date, day, week, month, tdx_status}, ...]"""
    targets = sorted({str(d) for d in target_dates if d and len(str(d)) == 8})
    if not targets:
        return []

    cal = _calendar_upto(targets[-1])
    if not cal:
        return []
    cal_idx = {d: i for i, d in enumerate(cal)}

    # 目标日在日历中的位置（非交易日直接跳过）
    target_positions = [(d, cal_idx[d]) for d in targets if d in cal_idx]
    if not target_positions:
        return []

    day_span = WINDOW_BARS['day']
    week_span = WINDOW_BARS['week']
    month_span = WINDOW_BARS['month']

    first_pos = target_positions[0][1]
    day_dates = cal[max(0, first_pos - day_span + 1):target_positions[-1][1] + 1]

    week_all = _period_end_dates(cal, 'week')
    month_all = _period_end_dates(cal, 'month')
    first_date = cal[first_pos]
    # 周期窗口见 WINDOW_BARS（日 500 / 周 200 / 月 200，与 K 线主图一致）
    w_lo = bisect.bisect_left(week_all, first_date)
    week_dates = week_all[max(0, w_lo - week_span):]
    m_lo = bisect.bisect_left(month_all, first_date[:6] + '99')
    month_dates = month_all[max(0, m_lo - month_span):]

    day_mat, codes, day_idx = _load_close_matrix(day_dates, kind)
    if not codes:
        return []
    week_mat, _, _ = _load_close_matrix(week_dates, kind, codes)
    month_mat, _, _ = _load_close_matrix(month_dates, kind, codes)
    week_pos = {d: i for i, d in enumerate(week_dates)}
    month_pos = {d: i for i, d in enumerate(month_dates)}

    # 关键：EMA 用填充后的矩阵（停牌日沿用最后成交价，与逐股口径一致），
    # 但「样本是否够 MIN_BARS 根」必须数**填充前**的真实值，否则次新股/长期停牌股的空洞
    # 会被前向+后向填充补齐 → valid_counts 虚高到窗口长度 → 绕过 MIN_BARS(RED) 被判成红/绿。
    day_raw, week_raw, month_raw = day_mat, week_mat, month_mat

    day_mat = _ffill(day_mat)
    week_mat = _ffill(week_mat) if week_mat.size else week_mat
    month_mat = _ffill(month_mat) if month_mat.size else month_mat

    out: List[Dict] = []
    for trade_date, pos in target_positions:
        d_i = day_idx.get(trade_date)
        if d_i is None:
            continue
        row_raw = day_raw[d_i:d_i + 1]
        # 当日该品种完全没有原始行情（盘中行情还没同步）→ 直接跳过，
        # 不能拿经 _ffill 填充的前一日收盘「伪造」今日状态（2026-12-15 用户）。
        # 只跳过整日无数据；单只停牌（其它标的有当日行）仍照常写一行。
        if not np.any(~np.isnan(row_raw)):
            logger.info(f"[通达信状态] {trade_date} 无当日行情，跳过状态计算（避免用前一日收盘伪造）")
            continue
        # 日线窗口
        lo = max(0, d_i - day_span + 1)
        day_win = day_mat[lo:d_i + 1]
        day_status = _status_from_window(day_win, _valid_counts(day_raw[lo:d_i + 1]))

        row = day_mat[d_i:d_i + 1]
        # 「当日是否有行」沿用填充后的判定：停牌股仍写一行（用最后成交价算，与逐股口径一致），
        # 只是它能不能判红/绿由下面的 MIN_BARS 决定。
        row_counts = (~np.isnan(row)).astype(int).ravel()

        # 周线窗口：本周之前的周末收盘 + 当前日期作为本周（未收周）的收盘
        w_i = bisect.bisect_left(week_dates, trade_date)
        w_lo2 = max(0, w_i - week_span + 1)
        week_win = np.vstack([week_mat[w_lo2:w_i], row]) if week_mat.size else row
        week_status = _status_from_window(
            week_win, _valid_counts(np.vstack([week_raw[w_lo2:w_i], row_raw])))

        # 月线窗口：本月之前的月末收盘 + 当前日期作为本月（未收月）的收盘
        # 必须按 trade_date 定位：用 trade_date[:6]+'99' 会把「本月在日历里的
        # 最后一个交易日」也当成已收盘月末塞进窗口，再叠加 row 出现同月两根月线
        # （目标日早于该最后一日时还会混入未来收盘价）。
        m_i = bisect.bisect_left(month_dates, trade_date)
        m_lo2 = max(0, m_i - month_span + 1)
        month_win = np.vstack([month_mat[m_lo2:m_i], row]) if month_mat.size else row
        month_status = _status_from_window(
            month_win, _valid_counts(np.vstack([month_raw[m_lo2:m_i], row_raw])))

        for j, code in enumerate(codes):
            if row_counts[j] == 0:
                continue
            day_v = str(day_status[j])
            week_v = str(week_status[j])
            month_v = str(month_status[j])
            out.append({
                'type': kind,
                'code': code,
                'trade_date': trade_date,
                'day': day_v,
                'week': week_v,
                'month': month_v,
                'tdx_status': f'日{day_v}周{week_v}月{month_v}',
            })
    return out


# --------------------------------------------------------------------------- #
# 写入与查询
# --------------------------------------------------------------------------- #
def refresh(trade_dates: Sequence[str], kinds: Sequence[str] = DEFAULT_TYPES, repo=None) -> Dict:
    """计算并写入指定交易日（个股/ETF/板块）；返回 {dates, rows, written, by_type}"""
    from stock_status_repository import get_stock_status_repo

    repo = repo or get_stock_status_repo()
    dates = sorted({str(d) for d in trade_dates})
    by_type: Dict[str, int] = {}
    total = 0
    written = 0
    for kind in kinds:
        # 个股要全区间（/stocks 可按历史日期看）；ETF/板块只有「当前状态」语义，只算最新一天
        kind_dates = dates if (kind == 'stock' or len(dates) == 1) else dates[-1:]
        rows = compute_status_for_dates(kind_dates, kind)
        if not rows:
            by_type[kind] = 0
            continue
        total += len(rows)
        by_type[kind] = len(rows)
        written += repo.bulk_upsert(rows)
    logger.info(
        f"[通达信状态] {dates[0] if dates else '-'}~{dates[-1] if dates else '-'} "
        f"计算 {total} 行 {by_type}，写入 {written}"
    )
    return {'dates': dates, 'rows': total, 'written': written, 'by_type': by_type}


def refresh_latest(
    trade_date: Optional[str] = None, kinds: Sequence[str] = DEFAULT_TYPES, repo=None
) -> Dict:
    """刷新最近一个交易日（一键更新调用）"""
    from stock_status_repository import get_stock_status_repo

    repo = repo or get_stock_status_repo()
    if not trade_date:
        cal = _calendar_upto()
        trade_date = cal[-1] if cal else None
    if not trade_date:
        return {'dates': [], 'rows': 0, 'written': 0}
    return refresh([trade_date], kinds=kinds, repo=repo)


# --------------------------------------------------------------------------- #
# 收盘后覆盖：盘中状态是快照，收盘行情落库后需要重算覆盖
# --------------------------------------------------------------------------- #
# 收盘时间（北京时间）。盘中写入的状态预警照常使用（预警认盘中状态），
# 但收盘后行情收盘价落库（往往晚于状态写入）后必须重算覆盖，否则页面一直显示盘中值。
CLOSE_HOUR = 15
_MARKET_TZ_OFFSET_HOURS = 8   # 行情集合的 update_time 是 UTC-naive，状态表是本地（北京）naive


def _to_local_naive(value):
    """把行情集合的 update_time（UTC-naive）转成本地 naive，便于与状态表比较

    SQLite 适配：桌面端 update_time 以 ISO 文本存储，这里先解析为 datetime。
    """
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if getattr(value, 'tzinfo', None) is not None:
        return value.astimezone(timezone(timedelta(hours=_MARKET_TZ_OFFSET_HOURS))).replace(tzinfo=None)
    return value + timedelta(hours=_MARKET_TZ_OFFSET_HOURS)


def _latest_market_update(trade_date: str, kinds: Sequence[str] = DEFAULT_TYPES):
    """各品种日线集合在该交易日的最新写入时间（本地 naive）"""
    db = get_db()
    newest = None
    for kind in kinds:
        coll = db[TYPE_COLLECTIONS[kind]]
        doc = coll.find_one(
            {'trade_date': trade_date}, {'_id': 0, 'update_time': 1},
            sort=[('update_time', -1)],
        )
        ts = _to_local_naive(doc.get('update_time')) if doc else None
        if ts is not None and (newest is None or ts > newest):
            newest = ts
    return newest


def refresh_latest_if_stale(
    kinds: Sequence[str] = DEFAULT_TYPES, repo=None, now: Optional[datetime] = None
) -> Dict:
    """收盘后：当日行情（收盘价）比状态表写入更新时，重算并覆盖最新交易日状态。

    背景（2026-12-15，用户）：预警认盘中状态（盘中写入的日/周/月状态照常供预警使用），
    但收盘后必须用收盘数据覆盖最新状态 —— 此前盘中 12:10 写入的 513290 周线为红
    （盘中价 1.95+），收盘价 1.934 实际为蓝，状态表却一直停在盘中值。
    """
    from stock_status_repository import get_stock_status_repo

    repo = repo or get_stock_status_repo()
    now = now or datetime.now()
    if now.hour < CLOSE_HOUR:
        return {'refreshed': False, 'skipped': 'before_close'}

    cal = _calendar_upto()
    if not cal:
        return {'refreshed': False, 'skipped': 'no_calendar'}
    trade_date = cal[-1]

    data_ts = _latest_market_update(trade_date, kinds)
    if data_ts is None:
        return {'refreshed': False, 'skipped': 'no_market_data', 'trade_date': trade_date}

    status_ts = repo.get_latest_update_time(trade_date, kinds)
    if status_ts is not None and status_ts >= data_ts:
        return {'refreshed': False, 'skipped': 'fresh', 'trade_date': trade_date}

    result = refresh([trade_date], kinds=kinds, repo=repo)
    result.update({'refreshed': True, 'trade_date': trade_date})
    logger.info(
        f"[通达信状态] 收盘后覆盖 {trade_date}（行情 {data_ts} > 状态 {status_ts}）："
        f"写入 {result.get('rows')} 行"
    )
    return result


def get_status_map(
    trade_date: Optional[str] = None, kind: str = 'stock', repo=None
) -> Dict[str, Dict]:
    from stock_status_repository import get_stock_status_repo

    repo = repo or get_stock_status_repo()
    return repo.get_map(trade_date, kind=kind)


def get_codes_by_status(
    day: Optional[str] = None,
    week: Optional[str] = None,
    month: Optional[str] = None,
    trade_date: Optional[str] = None,
    kind: str = 'stock',
    repo=None,
) -> set:
    from stock_status_repository import get_stock_status_repo

    repo = repo or get_stock_status_repo()
    return repo.get_codes_by_status(
        day=day, week=week, month=month, trade_date=trade_date, kind=kind
    )
