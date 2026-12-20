"""
重点关注列表预警引擎（统一4种触发条件）

规则（首次跌破才触发，幂等）：
  1. 跌破10日均线且量能 < MIN(vol5, vol20)
  2. 跌破20日均线且量能 < MIN(vol5, vol20)
  3. 跌破50日均线且量能 < MIN(vol5, vol20)
  4. 击穿ENE下轨（close < MA10 × 0.91）

自动前复权：从价格数据中检测除权除息跳空，计算复权因子并调整历史价格。
"""
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, List, Tuple

import numpy as np
from calendar_db import DuplicateKeyError

from holidays import is_last_trade_day_of_month, prev_month_last_trade_day
from tdx_status import (
    DAY_WINDOW_BARS,
    WEEK_WINDOW_BARS,
    MONTH_WINDOW_BARS,
    calc_status,
)

logger = logging.getLogger(__name__)

BJ_TZ = timezone(timedelta(hours=8))
ALERT_COLL = 'watchlist_alerts'
ENE_N = 10
ENE_P1 = 11
ENE_P2 = 9
XDXR_THRESHOLD = 0.15  # 开盘价/昨收偏离 >15% 视为除权

# 周期状态窗口见 app/engine/tdx_status.py（日 500 / 周 200 / 月 200，
# 与 K 线主图 `calculateTDXOverlay` 加载序列的窗口一致）。
# 周/月线所需日线回溯根数：与 K 线图 `build_period_bars` 一致 ——
# 周线 = 最近 1000 根日线聚合（≈200 周），月线 = 最近 4200 根日线聚合（≈200 月）
WEEK_LOOKBACK_BARS = 1000
MONTHLY_LOOKBACK_BARS = 4200

REASON_MA10 = '跌破10日均线'
REASON_MA20 = '跌破20日均线'
REASON_MA50 = '跌破50日均线'
REASON_WEEK_RED = '首次周线转红'
REASON_WEEK_GREEN = '首次周线转绿'
REASON_MONTH_GREEN = '首次月线转绿'
REASON_MONTH_RED = '首次月线转红'

# 均线跌破只在「周线红 或 月线红」时提醒（2026-12 起，见 m13610）；
# ENE 下轨与「首次周线转红」不受此条件限制。
MA_GATE_STATUS = '红'
WEEK_GREEN_STATUS = '绿'
MONTH_GREEN_STATUS = '绿'
MONTH_RED_STATUS = '红'

# 读取日线时向后多取的根数（含停牌占位行，保证窗口内有效根数足够）
STATUS_LOOKBACK_BARS = 4500

# 预警列表排序：交易日倒序 → 触发时间倒序 → 代码升序（末位 code 保证全序，分页稳定）
ALERT_SORT = [('trade_date', -1), ('created_at', -1), ('code', 1)]
REASON_ENE = '击穿ENE下轨'

# 预警状态（2026-12-15）：
#   0 盘中 —— 交易时间内用盘中数据触发，收盘后需要用收盘数据复核
#   1 盘后 —— 收盘数据仍成立（或盘后/历史日期触发）
#   2 失效 —— 收盘后复核不成立，标记作废（保留记录，不删除）
ALERT_STATUS_INTRADAY = 0
ALERT_STATUS_AFTER_CLOSE = 1
ALERT_STATUS_INVALID = 2
ALERT_STATUS_LABELS = {
    ALERT_STATUS_INTRADAY: '盘中',
    ALERT_STATUS_AFTER_CLOSE: '盘后',
    ALERT_STATUS_INVALID: '失效',
}
# 收盘时刻（北京时间）：盘中触发的预警在此之后用收盘数据复核
CLOSE_HOUR = 15


def _now_bj() -> datetime:
    return datetime.now(BJ_TZ)


def _alert_created_at(trade_date: str, now: Optional[datetime] = None) -> datetime:
    """触发时间：当日触发的写真实触发时刻；历史日期（回补）沿用该日收盘 15:00"""
    now = now or _now_bj()
    if trade_date == now.strftime('%Y%m%d'):
        return now
    return _trade_date_close_time(trade_date)


def _alert_status_at(trade_date: str, now: Optional[datetime] = None) -> int:
    """当前触发该交易日预警时的状态：当日交易时间内→盘中(0)；收盘后或历史日期→盘后(1)"""
    now = now or _now_bj()
    if trade_date == now.strftime('%Y%m%d') and now.hour < CLOSE_HOUR:
        return ALERT_STATUS_INTRADAY
    return ALERT_STATUS_AFTER_CLOSE


def _trade_date_close_time(trade_date: str) -> datetime:
    """将交易日字符串转为该日收盘时刻(15:00 北京时间)作为 created_at"""
    try:
        return datetime.strptime(trade_date, '%Y%m%d').replace(hour=15, minute=0, second=0, tzinfo=BJ_TZ)
    except Exception:
        return _now_bj()


def _daily_coll(db, typ: str):
    """根据关注类型返回对应日线集合（etf/stock/sector）"""
    if typ == 'etf':
        return db['etf_daily']
    if typ == 'sector':
        return db['sector_daily']
    return db['stock_daily']


def _resolve_name(code: str, typ: str, db) -> str:
    if typ == 'etf':
        basic = db['etf_basics'].find_one({'code': code}, {'_id': 0, 'name': 1})
        return basic['name'] if basic else code
    if typ == 'sector':
        basic = db['sector_basics'].find_one({'code': code}, {'_id': 0, 'name': 1})
        return basic['name'] if basic else code
    basic = db['stock_basics'].find_one({'stock_code': code}, {'_id': 0, 'stock_name': 1})
    return basic['stock_name'] if basic else code


def _ma(closes: List[float], period: int, idx: int) -> Optional[float]:
    window = closes[idx - period + 1: idx + 1]
    if len(window) < period:
        return None
    return round(sum(window) / period, 4)


def _forward_adjust_closes(docs: List[Dict]) -> Tuple[np.ndarray, int]:
    """从原始日线 detect 除权跳空，返回(前复权close数组, 最近除权索引)

    前复权（从最新往最旧扫描）：
      - 最新一天 close 不变（基准）
      - 往前遇到除权日时，将当天之前的 close 除以复权系数
    返回 (closes, newest_xdxr_idx)；最近 ENE_N 日内有除权时最后一项 > -1
    """
    n = len(docs)
    closes = np.array([d.get('close', 0) or 0 for d in docs], dtype=float)
    if n < 2:
        return closes, -1

    # 数据已在同步层做过前复权（有 close_raw 字段）→ 从 close vs close_raw 推断除权边界
    if 'close_raw' in docs[-1]:
        newest_xdxr_idx = -1
        for i in range(n - 1, 0, -1):
            cr = docs[i].get('close_raw')
            if cr is not None and abs(docs[i]['close'] / cr - 1) < 0.001:
                continue
            newest_xdxr_idx = i + 1
            break
        return closes, newest_xdxr_idx

    cum_factor = 1.0
    xdxr_boundaries = []
    for i in range(n - 1, 0, -1):
        prev_close = closes[i - 1]
        curr_open = docs[i].get('open', docs[i]['close'])
        if prev_close <= 0 or curr_open <= 0:
            continue
        gap = abs(curr_open / prev_close - 1)
        if gap > XDXR_THRESHOLD:
            factor = prev_close / curr_open
            cum_factor *= factor
            xdxr_boundaries.append((i, cum_factor))
            logger.debug(f'  xdxr {docs[i]["trade_date"]}: '
                         f'prev_close={prev_close:.4f} open={curr_open:.4f} '
                         f'factor={factor:.4f} cum={cum_factor:.4f}')

    newest_xdxr_idx = xdxr_boundaries[0][0] if xdxr_boundaries else -1

    if not xdxr_boundaries:
        return closes, -1

    xdxr_boundaries.reverse()
    prev_idx = 0
    for idx, factor in xdxr_boundaries:
        if prev_idx < idx:
            closes[prev_idx:idx] /= factor
        prev_idx = idx
    return closes, newest_xdxr_idx


def _eval_conditions(docs: list, closes: np.ndarray, newest_xdxr_idx: int, i: int,
                     status_by_date: Dict[str, Dict[str, str]]):
    """计算索引 i 当日命中的全部预警条件（插入与收盘后复核共用同一口径）。

    返回 (conditions, meta)：conditions 元素为 (reason, ma_period, cur_vol, vol_min)，
    meta 含 week_status / month_status / ene_info。
    """
    dates = [d['trade_date'] for d in docs]
    doc = docs[i]
    trade_date = dates[i]
    cur_close = closes[i]
    prev_close = closes[i - 1]

    cur_vol = doc.get('vol', 0) or 0
    cur_vol_ma5 = doc.get('vol_ma5', 0) or 0
    cur_vol_ma20 = doc.get('vol_ma20', 0) or 0

    # 跳过除权窗口内的日期（ENE计算）
    skip_ene = newest_xdxr_idx > i - ENE_N

    st = status_by_date.get(trade_date) or {}
    week_status = st.get('week')
    month_status = st.get('month')
    # 均线跌破只在「周线红 或 月线红」时提醒
    weekly_red = week_status == MA_GATE_STATUS or month_status == MA_GATE_STATUS

    conditions = []
    ene_info = None

    # 规则1-3：跌破均线（10/20/50日）且量能 < MIN(vol5, vol20)，需周/月至少一红
    if weekly_red:
        for ma_period, reason in [(10, REASON_MA10), (20, REASON_MA20), (50, REASON_MA50)]:
            cur_ma = _ma(closes, ma_period, i)
            prev_ma = _ma(closes, ma_period, i - 1)
            if cur_ma is None or prev_ma is None:
                continue
            # 首次跌破：前一日在均线上方，当日跌破
            if prev_close >= prev_ma and cur_close < cur_ma:
                # 量能条件：当日成交量 < MIN(vol5, vol20)
                vol_min = min(cur_vol_ma5, cur_vol_ma20) if cur_vol_ma5 > 0 and cur_vol_ma20 > 0 else 0
                if vol_min > 0 and cur_vol < vol_min:
                    conditions.append((reason, ma_period, cur_vol, vol_min))

    # 规则4：击穿ENE下轨
    if not skip_ene:
        ma10 = _ma(closes, ENE_N, i)
        if ma10 is not None:
            lower = round(ma10 * (1 - ENE_P2 / 100), 4)
            if cur_close < lower:
                upper = round(ma10 * (1 + ENE_P1 / 100), 4)
                conditions.append((REASON_ENE, None, None, None))
                ene_info = {'ene_ma': ma10, 'ene_upper': upper, 'ene_lower': lower}

    # 规则5：首次周线转红（前一交易日不是红，当日变红）
    # 规则6：首次周线转绿（前一交易日不是绿，当日变绿）—— 与转红对称，独立于周/月红门槛
    prev_week = (status_by_date.get(dates[i - 1]) or {}).get('week') if i >= 1 else None
    if week_status == MA_GATE_STATUS and prev_week is not None and prev_week != MA_GATE_STATUS:
        conditions.append((REASON_WEEK_RED, None, None, None))
    if week_status == WEEK_GREEN_STATUS and prev_week is not None and prev_week != WEEK_GREEN_STATUS:
        conditions.append((REASON_WEEK_GREEN, None, None, None))
    # 规则7/8：首次月线转绿/转红 —— 只在当月最后一个交易日确认（月中月线用当月未走完的
    # 收盘价计算，会随行情频繁翻转），并与「上个月最后一个交易日」的月线状态比较。
    if is_last_trade_day_of_month(trade_date):
        prev_month_end = prev_month_last_trade_day(trade_date)
        prev_month = (status_by_date.get(prev_month_end) or {}).get('month') if prev_month_end else None
        if month_status == MONTH_GREEN_STATUS and prev_month is not None and prev_month != MONTH_GREEN_STATUS:
            conditions.append((REASON_MONTH_GREEN, None, None, None))
        if month_status == MONTH_RED_STATUS and prev_month is not None and prev_month != MONTH_RED_STATUS:
            conditions.append((REASON_MONTH_RED, None, None, None))

    meta = {'week_status': week_status, 'month_status': month_status, 'ene_info': ene_info}
    return conditions, meta


def _check_one(code: str, typ: str, docs: list, name: str, alert_coll,
               max_dates: int = 1, status_by_date: Dict[str, Dict[str, str]] = None,
               now: Optional[datetime] = None) -> int:
    """计算单只标的最近 max_dates 个交易日的预警，插入新预警，返回新增数

    规则（首次跌破才触发）：
      1. 跌破10日均线且量能 < MIN(vol5, vol20)  —— 需「周线红 或 月线红」
      2. 跌破20日均线且量能 < MIN(vol5, vol20)  —— 同上
      3. 跌破50日均线且量能 < MIN(vol5, vol20)  —— 同上
      4. 击穿ENE下轨                            —— 不限状态
      5. 首次周线转红（前一交易日不是红，当日变红）—— 不限状态
      6. 首次周线转绿（前一交易日不是绿，当日变绿）—— 不限状态
      7. 首次月线转绿（当月最后一个交易日，且上月最后交易日不是绿）—— 不限状态
      8. 首次月线转红（当月最后一个交易日，且上月最后交易日不是红）—— 不限状态

    docs 为升序（docs[-1] 最新）。status_by_date: {trade_date: {'day','week','month'}}，
    取不到时按「非红」处理（均线提醒会被跳过，避免在下跌趋势里刷屏）。
    触发时间 created_at 写真实触发时刻（当日触发）；status 标 0=盘中 / 1=盘后。
    """
    if len(docs) < max(ENE_N, 50) + 1:
        return 0

    status_by_date = status_by_date or {}
    dates = [d['trade_date'] for d in docs]
    closes, newest_xdxr_idx = _forward_adjust_closes(docs)
    n = len(docs)
    start = max(1, n - max_dates)
    new_count = 0

    for i in range(start, n):
        if closes[i] <= 0 or closes[i - 1] <= 0:
            continue

        trade_date = dates[i]
        cur_close = closes[i]
        doc = docs[i]

        conditions, meta = _eval_conditions(docs, closes, newest_xdxr_idx, i, status_by_date)
        if not conditions:
            continue

        week_status = meta['week_status']
        month_status = meta['month_status']
        ene_info = meta['ene_info']

        for reason, ma_period, cur_vol_val, vol_min_val in conditions:
            # 检查是否已存在相同预警
            existing = alert_coll.find_one({'code': code, 'trade_date': trade_date, 'reason': reason})
            if existing:
                continue

            try:
                alert_doc = {
                    'code': code,
                    'name': name,
                    'type': typ,
                    'trade_date': trade_date,
                    'close': round(float(cur_close), 4),
                    'close_raw': doc.get('close'),
                    'chg_pct': doc.get('chg_pct'),
                    'reason': reason,
                    'week_status': week_status,
                    'month_status': month_status,
                    'created_at': _alert_created_at(trade_date, now),
                    'status': _alert_status_at(trade_date, now),
                }
                # 跌破均线时记录成交量信息
                if ma_period is not None:
                    alert_doc['ma_period'] = ma_period
                    alert_doc['vol'] = cur_vol_val
                    alert_doc['vol_min'] = vol_min_val
                # ENE预警记录ENE信息
                if reason == REASON_ENE and ene_info:
                    alert_doc.update(ene_info)

                alert_coll.insert_one(alert_doc)
                new_count += 1
                logger.info(f'[Watchlist预警] {code} {trade_date} {reason} close={cur_close}')
            except DuplicateKeyError:
                pass

    return new_count


def recheck_after_close(now: Optional[datetime] = None) -> Dict:
    """收盘后用收盘数据复核最新交易日的盘中预警（status=0）。

    仍成立 → status=1（盘后）；不成立 → status=2（失效，保留记录）。
    只在「收盘后」且「当日行情已盘后落库」时执行，避免用盘中数据把预警误判失效。
    """
    now = now or _now_bj()
    if now.hour < CLOSE_HOUR:
        return {'checked': 0, 'skipped': 'before_close'}

    from calendar_db import get_db
    from stock_status_service import _calendar_upto, _latest_market_update

    cal = _calendar_upto()
    if not cal:
        return {'checked': 0, 'skipped': 'no_calendar'}
    trade_date = cal[-1]

    data_ts = _latest_market_update(trade_date)
    close_ts = datetime.strptime(trade_date, '%Y%m%d').replace(hour=CLOSE_HOUR)
    if data_ts is None or data_ts < close_ts:
        return {'checked': 0, 'skipped': 'no_post_close_data', 'trade_date': trade_date}

    db = get_db()
    alert_coll = db[ALERT_COLL]
    pending = list(alert_coll.find(
        {'trade_date': trade_date, 'status': ALERT_STATUS_INTRADAY},
        {'_id': 1, 'code': 1, 'type': 1, 'reason': 1}))
    if not pending:
        return {'checked': 0, 'valid': 0, 'invalid': 0, 'trade_date': trade_date}

    groups: Dict[Tuple[str, str], List[Dict]] = {}
    for a in pending:
        groups.setdefault((a['code'], a.get('type', 'stock')), []).append(a)

    limit = max(1 + 60, STATUS_LOOKBACK_BARS)
    valid = invalid = 0
    for (code, typ), items in groups.items():
        try:
            coll = _daily_coll(db, typ)
            docs = list(coll.find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1,
                 'chg_pct': 1, 'vol': 1, 'vol_ma5': 1, 'vol_ma20': 1}
            ).sort('trade_date', -1).limit(limit))
            docs.reverse()
            dates = [d['trade_date'] for d in docs]
            if trade_date not in dates:
                continue        # 当日行情还没落库，等下一轮
            i = dates.index(trade_date)
            needed_dates = dates[max(0, i - 1):i + 1]
            if is_last_trade_day_of_month(trade_date):
                prev_end = prev_month_last_trade_day(trade_date)
                if prev_end and prev_end not in needed_dates:
                    needed_dates = needed_dates + [prev_end]
            status_by_date = _status_by_date(db, code, typ, docs, needed_dates)
            closes, newest_xdxr_idx = _forward_adjust_closes(docs)
            conditions, _meta = _eval_conditions(docs, closes, newest_xdxr_idx, i, status_by_date)
            hit = {c[0] for c in conditions}
            for a in items:
                still = a['reason'] in hit
                alert_coll.update_one(
                    {'code': a['code'], 'trade_date': a.get('trade_date', trade_date),
                     'reason': a['reason']},
                    {'$set': {'status': (ALERT_STATUS_AFTER_CLOSE if still
                                         else ALERT_STATUS_INVALID)}})
                if still:
                    valid += 1
                else:
                    invalid += 1
        except Exception as ex:  # noqa: BLE001
            logger.error(f'[Watchlist预警] 收盘后复核{code}失败: {ex}')

    if valid or invalid:
        logger.info(f'[Watchlist预警] 收盘后复核 {trade_date}: 成立 {valid} 条，失效 {invalid} 条')
    return {'checked': valid + invalid, 'valid': valid, 'invalid': invalid,
            'trade_date': trade_date}


def _status_by_date(db, code: str, typ: str, docs: list,
                    needed_dates) -> Dict[str, Dict[str, str]]:
    """取指定交易日的 日/周/月 状态。

    优先读 stock_status_daily（一键更新第 9 步落库，与 /stocks、/positions 同源，
    周线红/月线红的判定不会和页面显示打架）；库里没有该日期（比如刚加自选、
    或还没跑一键更新）时，用统一口径（`app/engine/tdx_status.py`：EMA7/EMA21/MACD + MA10↑或收盘>MA50）在本地按日线现算。
    """
    needed = set(needed_dates or ())
    if not needed:
        return {}
    dates = [d['trade_date'] for d in docs]
    rows: Dict[str, Dict[str, str]] = {}
    try:
        from stock_status_repository import get_stock_status_repo
        for r in get_stock_status_repo().get_history(code, dates[0], dates[-1], kind=typ):
            if r.get('week'):
                rows[r['trade_date']] = {
                    'day': r.get('day'), 'week': r.get('week'), 'month': r.get('month')}
    except Exception as ex:  # noqa: BLE001
        logger.debug(f'[Watchlist预警] 读取落库状态失败 {code}: {ex}')

    out: Dict[str, Dict[str, str]] = {}
    week_keys = month_keys = None
    for i, d in enumerate(dates):
        if d not in needed:
            continue
        if d in rows:
            out[d] = rows[d]
            continue
        if week_keys is None:      # 只在真的需要现算时才构造周期键（750 根 × 每只标的）
            week_keys = _period_keys(dates, 'week')
            month_keys = _period_keys(dates, 'month')
        text = _status_from_prefix(docs, week_keys, month_keys, i + 1)
        out[d] = {'day': text[1], 'week': text[3], 'month': text[5]}
    return out


def scan_alerts(max_dates: int = 1, codes: Optional[List[str]] = None,
                update_status: bool = True) -> Dict:
    """扫描关注列表最近 max_dates 个交易日，写入新预警

    codes 给定时只扫这些代码（回补历史用）；update_status=False 时不动
    watchlist.tdx_status（回补不应该把「当前状态」改成历史状态）。
    """
    from calendar_db import get_db
    db = get_db()
    alert_coll = db[ALERT_COLL]
    query = {} if not codes else {'code': {'$in': list(codes)}}
    entries = list(db['watchlist'].find(query, {'_id': 0, 'code': 1, 'type': 1}).sort('created_at', 1))

    # 需要足够的历史数据算 MA50 / 前复权 / 周月状态
    limit = max(max_dates + 60, STATUS_LOOKBACK_BARS)
    total_new = 0
    statuses = {}
    scanned_dates = set()
    for e in entries:
        code = e['code']
        typ = e.get('type', 'stock')
        name = _resolve_name(code, typ, db)
        try:
            coll = _daily_coll(db, typ)
            docs = list(coll.find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1,
                 'chg_pct': 1, 'vol': 1, 'vol_ma5': 1, 'vol_ma20': 1}
            ).sort('trade_date', -1).limit(limit))
            docs.reverse()
            dates = [d['trade_date'] for d in docs]
            # 只给「本次要扫的交易日 + 各自前一交易日」准备状态（首次周红要跟前一天比）；
            # 月线还要上月最后交易日的状态做比较
            needed_dates = list(dates[max(0, len(dates) - max_dates - 1):])
            for d in dates[-max_dates:]:
                if is_last_trade_day_of_month(d):
                    prev_end = prev_month_last_trade_day(d)
                    if prev_end and prev_end not in needed_dates:
                        needed_dates.append(prev_end)
            needed = needed_dates
            scanned_dates.update(dates[-max_dates:])
            status_by_date = _status_by_date(db, code, typ, docs, needed)
            new_count = _check_one(code, typ, docs, name, alert_coll, max_dates, status_by_date)
            total_new += new_count
            status_text = _status_text_from_db(code, typ)
            statuses[code] = status_text
            if update_status:
                db['watchlist'].update_one({'code': code}, {'$set': {'tdx_status': status_text}})
        except Exception as ex:
            logger.error(f'[Watchlist预警] 检查{code}失败: {ex}')
            statuses[code] = '日蓝周蓝'

    logger.info(f'[Watchlist预警] 检查完成，新增{total_new}条')
    return {'new_alerts': total_new, 'statuses': statuses, 'scanned': len(entries),
            'dates': sorted(scanned_dates)}


def check_latest(max_dates: int = 1) -> Dict:
    """扫描重点关注列表全部标的最近 max_dates 个交易日，返回新增预警数和各标的TDX状态"""
    return scan_alerts(max_dates=max_dates, update_status=True)


def backfill_alerts(max_dates: int = 20, codes: Optional[List[str]] = None) -> Dict:
    """回补最近 max_dates 个交易日的预警（按当前规则重算，幂等）"""
    from calendar_db import get_db
    result = scan_alerts(max_dates=max_dates, codes=codes, update_status=False)
    window = result.pop('dates', [])
    db = get_db()
    by_reason: Dict[str, int] = {}
    if window:
        # SQLite 适配：等价于上游 aggregate $match trade_date in window + $group by reason
        import db as _db_module
        _ph = ','.join('?' for _ in window)
        for r in _db_module.query(
            f"SELECT reason, COUNT(*) AS n FROM watchlist_alerts WHERE trade_date IN ({_ph}) GROUP BY reason",
            list(window),
        ):
            by_reason[r['reason']] = r['n']
    return {**result, 'by_reason': by_reason,
            'window_start': window[0] if window else None,
            'window_end': window[-1] if window else None,
            'window_days': len(window)}


def _status_text_from_db(code: str, typ: str = 'stock') -> str:
    """从 stock_status_daily 读取「日X周X月X」；没有落库数据时回退实时计算。

    口径与 /stocks、/positions 完全一致（一键更新第 9 步写入）。
    """
    try:
        from stock_status_repository import get_stock_status_repo
        row = get_stock_status_repo().get_map(kind=typ).get(code)
        if row:
            return row.get('tdx_status') or f"日{row.get('day')}周{row.get('week')}月{row.get('month')}"
    except Exception as ex:  # noqa: BLE001
        logger.debug(f'[Watchlist预警] 读取落库状态失败 {code}: {ex}')
    # 兜底：库里还没有这只标的（新加自选且未跑一键更新）时实时算「日X周X月X」
    try:
        monthly = get_monthly_tdx_status(code, typ)
    except Exception:  # noqa: BLE001
        monthly = '蓝'
    return f'日{get_tdx_status(code, typ)}周{get_weekly_tdx_status(code, typ)}月{monthly}'


def get_tdx_status(code: str, typ: str) -> str:
    """根据最新日线数据计算通达信MA7变色线状态：红/绿/蓝

    停牌日（当日无成交）不参与状态计算：平盘占位价不是真实的收盘价，
    混进 EMA/MACD 会污染趋势判断。剔除后按「最近 500 个真实交易日」计算
    （与 K 线主图日线加载 500 根一致）。
    """
    from calendar_db import get_db
    from daily_filters import traded_filter
    db = get_db()
    coll = _daily_coll(db, typ)
    query = {'stock_code': code, 'close': {'$gt': 0}}
    query.update(traded_filter(typ))
    docs = list(coll.find(
        query,
        {'_id': 0, 'trade_date': 1, 'close': 1}
    ).sort('trade_date', -1).limit(DAY_WINDOW_BARS))
    docs.reverse()
    closes = [d['close'] for d in docs]
    return _calc_tdx_status(closes)


def get_weekly_tdx_status(code: str, typ: str) -> str:
    """根据最新周线数据计算通达信MA7变色线状态：红/绿/蓝

    同样剔除停牌日后再聚合成周线（见 get_tdx_status 的说明）：
    取最近 1000 根日线按 ISO 周聚合，再取最近 200 周（与 K 线主图周线一致）。
    """
    from calendar_db import get_db
    from daily_filters import traded_filter
    from datetime import datetime
    db = get_db()
    coll = _daily_coll(db, typ)
    query = {'stock_code': code, 'close': {'$gt': 0}}
    query.update(traded_filter(typ))
    docs = list(coll.find(
        query,
        {'_id': 0, 'trade_date': 1, 'close': 1}
    ).sort('trade_date', -1).limit(WEEK_LOOKBACK_BARS))
    docs.reverse()

    # 日线转周线：按ISO周分组，取每周最后一个交易日的收盘价
    weekly = {}
    for d in docs:
        td = d['trade_date']
        dt = datetime.strptime(td, '%Y%m%d')
        year, week, _ = dt.isocalendar()
        key = f'{year}-W{week:02d}'
        weekly[key] = d['close']

    closes = list(weekly.values())[-WEEK_WINDOW_BARS:]
    return _calc_tdx_status(closes)


def get_monthly_tdx_status(code: str, typ: str) -> str:
    """根据最新月线数据计算通达信MA7变色线状态：红/绿/蓝

    口径同周线：取最近 4200 根日线按自然月聚合，再取最近 200 个月（与 K 线主图月线一致）。
    """
    from calendar_db import get_db
    from daily_filters import traded_filter
    from datetime import datetime
    db = get_db()
    coll = _daily_coll(db, typ)
    query = {'stock_code': code, 'close': {'$gt': 0}}
    query.update(traded_filter(typ))
    docs = list(coll.find(
        query,
        {'_id': 0, 'trade_date': 1, 'close': 1}
    ).sort('trade_date', -1).limit(MONTHLY_LOOKBACK_BARS))
    docs.reverse()
    monthly = {}
    for d in docs:
        td = d['trade_date']
        dt = datetime.strptime(td, '%Y%m%d')
        monthly[(dt.year, dt.month)] = d['close']
    closes = list(monthly.values())[-MONTH_WINDOW_BARS:]
    return _calc_tdx_status(closes)


def _calc_tdx_status(closes: list) -> str:
    """根据收盘价序列计算通达信 MA7 变色线状态：红/绿/蓝。

    统一实现见 `app/engine/tdx_status.calc_status`（与 K 线主图 `calculateTDXOverlay` 一致）：
    - 红：EMA7↑ 且 EMA21↑ 且 MACD↑ 且（MA10↑ 或 收盘 > MA50）
    - 绿：(EMA7↓ 或 EMA21↓) 且 MACD↓
    - 蓝：其他
    保留本函数名作为薄封装，便于测试 mock / 旧调用方继续使用。
    """
    return calc_status(closes)


def _period_keys(trade_dates: list, period: str) -> list:
    """把 'YYYYMMDD' 列表映射为周期键（week: 'YYYY-Www'，month: 'YYYY-MM'）。

    比 datetime.strptime 快一个数量级：批量计算整月状态时会被调用几十万次。
    """
    from datetime import date

    if period == 'day':
        return list(trade_dates)

    out = []
    cache = {}
    for s in trade_dates:
        k = cache.get(s)
        if k is None:
            y, m, d = int(s[:4]), int(s[4:6]), int(s[6:8])
            if period == 'week':
                iso = date(y, m, d).isocalendar()
                k = f'{iso[0]}-W{iso[1]:02d}'
            elif period == 'month':
                k = f'{y}-{m:02d}'
            else:
                raise ValueError(f'不支持的周期: {period!r}')
            cache[s] = k
        out.append(k)
    return out


def _aggregate_period_closes(docs: list, period: str) -> list:
    """把升序日线 [{trade_date, close}] 聚合为指定周期的收盘价序列。

    - day: 原样返回
    - week: 按 ISO 周分组，取每周最后一个交易日的收盘价
    - month: 按自然月分组，取每月最后一个交易日的收盘价

    入参必须是按 trade_date 升序的列表，返回序列同样按时间升序。
    """
    if period == 'day':
        return [d['close'] for d in docs]

    keys = _period_keys([d['trade_date'] for d in docs], period)
    grouped = {}
    for i, k in enumerate(keys):
        grouped[k] = docs[i]['close']
    return list(grouped.values())


def _closes_by_keys(docs: list, keys: list, start: int, end: int) -> list:
    """按预计算的周期键聚合 docs[start:end]，取每周期最后一个收盘价（时间升序）。"""
    grouped = {}
    for i in range(start, end):
        grouped[keys[i]] = docs[i]['close']
    return list(grouped.values())


def _status_from_prefix(docs: list, week_keys: list, month_keys: list, end: int,
                        start: int = 0) -> str:
    """用「第 start..end-1 根日线」计算 日X周X月X，等价于 _compute_index_status(docs[start:end])。

    窗口与 K 线主图一致：日线最近 500 根、周线最近 1000 根日线聚合后取 200 周、
    月线最近 4200 根日线聚合后取 200 月；根数不足（<7 根算不出 MA7、<11 根算不出 MA10 上行、<50 根算不出 MA50）
    的维度回退「蓝」。
    """
    daily_docs = docs[max(start, end - DAY_WINDOW_BARS):end]
    daily_status = (_calc_tdx_status([d['close'] for d in daily_docs])
                    if len(daily_docs) >= 7 else '蓝')

    w_start = max(start, end - WEEK_LOOKBACK_BARS)
    closes_weekly = _closes_by_keys(docs, week_keys, w_start, end)[-WEEK_WINDOW_BARS:]
    weekly_status = (_calc_tdx_status(closes_weekly)
                     if len(closes_weekly) >= 7 else '蓝')

    m_start = max(start, end - MONTHLY_LOOKBACK_BARS)
    closes_monthly = _closes_by_keys(docs, month_keys, m_start, end)[-MONTH_WINDOW_BARS:]
    monthly_status = (_calc_tdx_status(closes_monthly)
                      if len(closes_monthly) >= 7 else '蓝')

    return f'日{daily_status}周{weekly_status}月{monthly_status}'


def _compute_index_status(docs: list) -> str:
    """由「已按 trade_date 升序、且已截断到目标日期」的日线计算 日X周X月X。

    - 日：最近 500 根
    - 周：最近 1000 根日线聚合周线，取最近 200 周
    - 月：最近 4200 根日线聚合月线，取最近 200 月
    与 K 线主图窗口一致；不足 7 根（算不出 MA7）的维度回退「蓝」。
    """
    dates = [d['trade_date'] for d in docs]
    return _status_from_prefix(
        docs, _period_keys(dates, 'week'), _period_keys(dates, 'month'), len(docs))


def _fetch_index_closes(code: str, before_or_on: str = None) -> list:
    """取该指数 <= before_or_on 的最近 MONTHLY_LOOKBACK_BARS 根日线（时间升序）"""
    from calendar_db import get_db

    query = {'stock_code': code, 'close': {'$gt': 0}}
    if before_or_on:
        query['trade_date'] = {'$lte': before_or_on}

    docs = list(get_db()['index_daily'].find(
        query,
        {'_id': 0, 'trade_date': 1, 'close': 1}
    ).sort('trade_date', -1).limit(MONTHLY_LOOKBACK_BARS))
    docs.reverse()  # 转为时间升序
    return docs


def get_index_tdx_status(code: str, trade_date: str = None) -> str:
    """根据指数日线数据计算通达信MA7变色线状态：日X周X月X

    口径（与 K 线主图一致）：
    - 日：最近 500 个交易日的日线收盘价
    - 周：最近 1000 个交易日聚合出的周线收盘价（取最近 200 周）
    - 月：最近 4200 个交易日聚合出的月线收盘价（取最近 200 个月）
      根数不足 7 根（算不出 MA7）的维度返回「蓝」。

    Args:
        code: 指数代码
        trade_date: 指定日期（可选），不传则取最新数据
    """
    return _compute_index_status(_fetch_index_closes(code, trade_date))


def get_index_tdx_status_map(code: str, dates: List[str]) -> Dict[str, str]:
    """批量计算多个交易日各自的「日X周X月X」。

    对每个日期 D 都取 <= D 的最近 MONTHLY_LOOKBACK_BARS 根日线独立计算，
    结果与逐日调用 get_index_tdx_status(D) 完全一致（日期跨度超过窗口也一样）。
    供日历页一次性补齐整月的月线状态。

    注意：旧实现只按 wanted[-1] 取一次窗口再切片，跨度超过窗口后早期日期
    月线不足会被误判成「蓝」；2026-12-14 修正为按日期取窗口。
    """
    from bisect import bisect_right

    from calendar_db import get_db

    wanted = sorted({d for d in (dates or []) if d})
    if not wanted:
        return {}

    docs = list(get_db()['index_daily'].find(
        {'stock_code': code, 'close': {'$gt': 0}, 'trade_date': {'$lte': wanted[-1]}},
        {'_id': 0, 'trade_date': 1, 'close': 1}
    ).sort('trade_date', 1))
    if not docs:
        return {d: '日蓝周蓝月蓝' for d in wanted}

    trade_dates = [d['trade_date'] for d in docs]
    # 只保留覆盖最早日期窗口之后的部分，避免对长历史做无谓切片
    first_end = bisect_right(trade_dates, wanted[0])
    keep_from = max(0, first_end - MONTHLY_LOOKBACK_BARS)
    docs = docs[keep_from:]
    trade_dates = trade_dates[keep_from:]
    # 周期键只算一次，逐日只做切片聚合
    week_keys = _period_keys(trade_dates, 'week')
    month_keys = _period_keys(trade_dates, 'month')

    result = {}
    for date in wanted:
        end = bisect_right(trade_dates, date)
        if end <= 0:
            result[date] = '日蓝周蓝月蓝'
            continue
        start = max(0, end - MONTHLY_LOOKBACK_BARS)
        result[date] = _status_from_prefix(docs, week_keys, month_keys, end, start)
    return result


def get_index_week_status_map(code: str, dates: List[str]) -> Dict[str, str]:
    """批量只算「周」状态（红/绿/蓝），口径与 get_index_tdx_status 的周段一致。

    周段取最近 1000 根日线聚合后的最近 200 周；长跨度回测按日筛「周蓝/周绿」时比整串状态轻得多。
    """
    from bisect import bisect_right

    from calendar_db import get_db

    wanted = sorted({d for d in (dates or []) if d})
    if not wanted:
        return {}

    docs = list(get_db()['index_daily'].find(
        {'stock_code': code, 'close': {'$gt': 0}, 'trade_date': {'$lte': wanted[-1]}},
        {'_id': 0, 'trade_date': 1, 'close': 1}
    ).sort('trade_date', 1))
    if not docs:
        return {d: '蓝' for d in wanted}

    trade_dates = [d['trade_date'] for d in docs]
    first_end = bisect_right(trade_dates, wanted[0])
    keep_from = max(0, first_end - WEEK_LOOKBACK_BARS)
    docs = docs[keep_from:]
    trade_dates = trade_dates[keep_from:]
    week_keys = _period_keys(trade_dates, 'week')

    result = {}
    for date in wanted:
        end = bisect_right(trade_dates, date)
        if end <= 0:
            result[date] = '蓝'
            continue
        w_start = max(0, end - WEEK_LOOKBACK_BARS)
        closes_weekly = _closes_by_keys(docs, week_keys, w_start, end)[-WEEK_WINDOW_BARS:]
        result[date] = _calc_tdx_status(closes_weekly) if len(closes_weekly) >= 7 else '蓝'
    return result


def delete_alerts(code: str) -> int:
    """删除指定代码的全部均线预警记录（配合移除关注列表），返回删除数"""
    from calendar_db import get_db
    return get_db()[ALERT_COLL].delete_many({'code': code}).deleted_count


# 预警列表筛选分类 → 对应 reason 集合
ALERT_CATEGORY_REASONS = {
    'red': [REASON_WEEK_RED, REASON_MONTH_RED],
    'green': [REASON_WEEK_GREEN, REASON_MONTH_GREEN],
    'ene': [REASON_ENE],
    'ma': [REASON_MA10, REASON_MA20, REASON_MA50],
}


def get_alerts(start_date: Optional[str] = None, end_date: Optional[str] = None,
               page: int = 1, page_size: int = 50,
               category: Optional[str] = None) -> Dict:
    """分页查询预警记录

    排序口径：交易日倒序 → 触发时间倒序 → 代码升序（与 ETF 预警保持一致）。
    只按 trade_date 排序时，同一交易日内是自然插入顺序，created_at 会来回跳；
    且预警存在事后补算，trade_date 与 created_at 本就不保证一致。
    category 可选：red=转红（周/月）、green=转绿（周/月）、ene=击穿ENE下轨、ma=跌破均线。
    """
    from calendar_db import get_db
    coll = get_db()[ALERT_COLL]
    query = {}
    date_query = {}
    if start_date:
        date_query['$gte'] = start_date
    if end_date:
        date_query['$lte'] = end_date
    if date_query:
        query['trade_date'] = date_query
    if category:
        reasons = ALERT_CATEGORY_REASONS.get(category)
        if reasons is None:
            raise ValueError(f'未知的筛选分类: {category}')
        query['reason'] = {'$in': reasons}
    total = coll.count_documents(query)
    items = list(coll.find(query, {'_id': 0})
                 .sort(ALERT_SORT)
                 .skip((page - 1) * page_size)
                 .limit(page_size))
    return {'total': total, 'page': page, 'page_size': page_size, 'items': items}
