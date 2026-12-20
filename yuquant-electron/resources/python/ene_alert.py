"""
ENE 轨道线预警引擎（仅击穿ENE下轨）
照搬上游 tag 1.0.1 app/engine/ene_alert.py（788 行），仅做 import/Mongo→SQLite 适配。

ENE(10,11,9):
  - MA10 = 10日收盘价均线
  - UPPER = MA10 * 1.11
  - LOWER = MA10 * 0.91
  - 击穿预警: close < LOWER

自动前复权：从价格数据中检测除权除息跳空，计算复权因子并调整历史价格，确保 MA10 和 ENE 下轨计算不受除权影响。
"""
import logging
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict

import numpy as np
ASCENDING = 1  # sqlite 升序（照搬 pymongo.ASCENDING 语义）
from calendar_db import DuplicateKeyError

from holidays import is_last_trade_day_of_month, prev_month_last_trade_day

logger = logging.getLogger(__name__)

BJ_TZ = timezone(timedelta(hours=8))
ALERT_COLL = 'etf_alerts'
ENE_N = 10
ENE_P1 = 11
ENE_P2 = 9
XDXR_THRESHOLD = 0.15  # 开盘价/昨收偏离 >15% 视为除权
REASON_ENE = '击穿ENE下轨'
REASON_WEEK_RED = '首次周线转红'
REASON_WEEK_GREEN = '首次周线转绿'
REASON_MONTH_GREEN = '首次月线转绿'
REASON_MONTH_RED = '首次月线转红'
WEEK_RED_STATUS = '红'
WEEK_GREEN_STATUS = '绿'
MONTH_GREEN_STATUS = '绿'
MONTH_RED_STATUS = '红'

# 预警状态（与关注预警 watchlist_alerts 同一口径）：
#   0 盘中（盘中数据触发，待收盘后复核）/ 1 盘后（收盘后复核仍成立或盘后触发）/ 2 失效
ALERT_STATUS_INTRADAY = 0
ALERT_STATUS_AFTER_CLOSE = 1
ALERT_STATUS_INVALID = 2
ALERT_STATUS_LABELS = {0: '盘中', 1: '盘后', 2: '失效'}
CLOSE_HOUR = 15
# 复核时读取的日线根数（与关注预警口径一致：月线要 4200 根日线聚合 200 个月，留停牌余量）
STATUS_LOOKBACK_BARS = 4500

# 预警列表排序：交易日倒序 → 触发时间倒序 → 代码升序（末位 code 保证全序，分页稳定）
ALERT_SORT = [('trade_date', -1), ('created_at', -1), ('code', 1)]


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
    """将交易日字符串转为该日收盘时刻(15:00 北京时间)。

    回刷历史预警用此时间作为 created_at，避免历史击穿在 /recent 推送中被当作"新预警"。
    """
    try:
        return datetime.strptime(trade_date, '%Y%m%d').replace(hour=15, minute=0, second=0, tzinfo=BJ_TZ)
    except Exception:
        return _now_bj()


def _forward_adjust_closes(docs: List[Dict]) -> tuple:
    """从原始日线 detect 除权跳空，返回(前复权close数组, 最近除权索引)

    前复权（从最新往最旧扫描）：
      - 最新一天 close 不变（基准）
      - 往前遇到除权日时，将当天之前的 close 除以复权系数
      - factor = prev_close / open
    返回 (closes, newest_xdxr_idx)；最近 10 日内有除权时最后一项 > -1
    """
    n = len(docs)
    closes = np.array([d['close'] for d in docs], dtype=float)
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


def _check_one_etf(code: str, docs: list, name_map: dict, alert_coll) -> int:
    """计算单只ETF所有可用日期的ENE，插入新预警，返回新增数"""
    if len(docs) < ENE_N:
        return 0

    dates = [d['trade_date'] for d in docs]
    closes, newest_xdxr_idx = _forward_adjust_closes(docs)
    n = len(docs)
    name = name_map.get(code, code)
    new_count = 0

    for i in range(ENE_N - 1, n):
        if newest_xdxr_idx > i - ENE_N:
            trade_date = dates[i]
            logger.debug(f'[ENE跳过] {code} {trade_date} MA10窗口内含除权')
            continue
        ma10 = round(float(np.mean(closes[i - ENE_N + 1:i + 1])), 4)
        lower = round(ma10 * (1 - ENE_P2 / 100), 4)
        close = round(float(closes[i]), 4)
        if close >= lower:
            continue
        trade_date = dates[i]
        existing = alert_coll.find_one({'code': code, 'trade_date': trade_date})
        if existing:
            continue
        upper = round(ma10 * (1 + ENE_P1 / 100), 4)
        orig_close = docs[i]['close']
        try:
            alert_coll.insert_one({
                'code': code,
                'name': name,
                'trade_date': trade_date,
                'close': close,
                'close_raw': orig_close,
                'amount': docs[i].get('amount', 0) or 0,
                'chg_pct': docs[i].get('chg_pct'),
                'ene_ma': ma10,
                'ene_upper': upper,
                'ene_lower': lower,
                'reason': '击穿ENE下轨',
                'created_at': _alert_created_at(trade_date),
                'status': _alert_status_at(trade_date),
            })
            new_count += 1
            logger.info(f'[ENE预警] {code} {trade_date} 击穿下轨: '
                        f'close(adj)={close} < lower={lower}')
        except DuplicateKeyError:
            pass

    return new_count



def _period_state(db, code: str, dates: List[str]) -> Dict[str, Dict[str, str]]:
    """取这些交易日的 ETF 日/周/月状态。

    优先读 stock_status_daily（type='etf'，与 /etf 列表页同源）；库里没有这些日期时
    （ETF 状态只按最新日刷新，历史不满），用关注预警那套统一口径（`app/engine/tdx_status.py`：EMA7/EMA21/MACD + MA10↑或收盘>MA50）在本地现算，
    保证两处判定一致。
    """
    rows: Dict[str, Dict[str, str]] = {}
    if not dates:
        return rows
    try:
        from stock_status_repository import get_stock_status_repo
        for r in get_stock_status_repo().get_history(code, min(dates), max(dates), kind='etf'):
            if r.get('week'):
                rows[r['trade_date']] = {
                    'day': r.get('day'), 'week': r.get('week'), 'month': r.get('month')}
    except Exception as ex:  # noqa: BLE001
        logger.debug(f'[ENE预警] 读取落库状态失败 {code}: {ex}')

    missing = [d for d in dates if d not in rows]
    if missing:
        from calendar_db import get_db
        import watchlist_alert
        docs = list(get_db()['etf_daily'].find(
            {'stock_code': code, 'close': {'$gt': 0}},
            {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1},
        ).sort('trade_date', -1).limit(watchlist_alert.STATUS_LOOKBACK_BARS))
        docs.reverse()
        rows.update(watchlist_alert._status_by_date(get_db(), code, 'etf', docs, missing))
    return rows


def _insert_period_alert(alert_coll, code: str, name: str, doc: Dict,
                         state: Dict[str, str], reason: str) -> int:
    """插入一条周期状态预警（首次周线转红/转绿、首次月线转绿/转红）；已存在则跳过"""
    trade_date = doc['trade_date']
    if alert_coll.find_one({'code': code, 'trade_date': trade_date, 'reason': reason}):
        return 0
    try:
        alert_coll.insert_one({
            'code': code,
            'name': name,
            'trade_date': trade_date,
            'close': doc.get('close'),
            'close_raw': doc.get('close'),
            'amount': doc.get('amount', 0) or 0,
            'chg_pct': doc.get('chg_pct'),
            'reason': reason,
            'week_status': state.get('week'),
            'month_status': state.get('month'),
            'created_at': _alert_created_at(trade_date),
            'status': _alert_status_at(trade_date),
        })
        logger.info(f'[ENE预警] {code} {trade_date} {reason}')
        return 1
    except DuplicateKeyError:
        return 0


def _insert_week_red(alert_coll, code: str, name: str, doc: Dict,
                     state: Dict[str, str]) -> int:
    """兼容旧入口：插入「首次周线转红」预警"""
    return _insert_period_alert(alert_coll, code, name, doc, state, REASON_WEEK_RED)


def _period_alerts_for_dates(db, code: str, name: str, docs: list, alert_coll,
                             target_dates: List[str]) -> int:
    """只对指定交易日判定周/月状态切换（首次周红/周绿、月末月红/月绿），幂等。"""
    if len(docs) < 2:
        return 0
    dates = [d['trade_date'] for d in docs]
    index = {d: i for i, d in enumerate(dates)}
    target_set = {str(d) for d in target_dates}
    state_dates: List[str] = []
    for d in dates:
        if d not in target_set:
            continue
        i = index[d]
        if i < 1:
            continue
        prev_date = dates[i - 1]
        for x in (prev_date, d):
            if x not in state_dates:
                state_dates.append(x)
        if is_last_trade_day_of_month(d):
            prev_end = prev_month_last_trade_day(d)
            if prev_end and prev_end not in state_dates:
                state_dates.append(prev_end)
    if not state_dates:
        return 0
    state_map = _period_state(db, code, state_dates)
    new_count = 0
    for d in dates:
        if d not in target_set:
            continue
        i = index[d]
        if i < 1:
            continue
        prev_date = dates[i - 1]
        cur = state_map.get(d) or {}
        prev = state_map.get(prev_date) or {}
        cur_doc = docs[i]
        cur_week, prev_week = cur.get('week'), prev.get('week')
        if cur_week == WEEK_RED_STATUS and prev_week and prev_week != WEEK_RED_STATUS:
            new_count += _insert_period_alert(alert_coll, code, name, cur_doc, cur, REASON_WEEK_RED)
        if cur_week == WEEK_GREEN_STATUS and prev_week and prev_week != WEEK_GREEN_STATUS:
            new_count += _insert_period_alert(alert_coll, code, name, cur_doc, cur, REASON_WEEK_GREEN)
        if is_last_trade_day_of_month(d):
            prev_end = prev_month_last_trade_day(d)
            cur_month = cur.get('month')
            prev_month = (state_map.get(prev_end) or {}).get('month') if prev_end else None
            if cur_month == MONTH_GREEN_STATUS and prev_month and prev_month != MONTH_GREEN_STATUS:
                new_count += _insert_period_alert(alert_coll, code, name, cur_doc, cur, REASON_MONTH_GREEN)
            if cur_month == MONTH_RED_STATUS and prev_month and prev_month != MONTH_RED_STATUS:
                new_count += _insert_period_alert(alert_coll, code, name, cur_doc, cur, REASON_MONTH_RED)
    return new_count


def _week_red_alerts(db, code: str, name: str, docs: list, alert_coll,
                     max_dates: int = 1) -> int:
    """扫描最近 max_dates 个交易日周期状态切换，返回新增数。

    覆盖四条对称规则：
      - 首次周线转红（周 非红 → 红）
      - 首次周线转绿（周 非绿 → 绿）
      - 首次月线转绿（月 非绿 → 绿，仅当月最后一个交易日，与上月最后交易日比较）
      - 首次月线转红（月 非红 → 红，仅当月最后一个交易日，与上月最后交易日比较）
    周线比较前一交易日状态；月线只在月末确认，避免月中月线随行情反复误触。
    """
    if len(docs) < 2:
        return 0
    dates = [d['trade_date'] for d in docs]
    window = dates[-(max_dates + 1):]        # 多取一天用于比较「前一交易日状态」
    state_dates = list(window)
    for d in window:
        if is_last_trade_day_of_month(d):
            prev_end = prev_month_last_trade_day(d)
            if prev_end and prev_end not in state_dates:
                state_dates.append(prev_end)
    state_map = _period_state(db, code, state_dates)
    index = {d: i for i, d in enumerate(dates)}
    new_count = 0
    for j in range(1, len(window)):
        cur_date, prev_date = window[j], window[j - 1]
        cur = state_map.get(cur_date) or {}
        prev = state_map.get(prev_date) or {}
        cur_doc = docs[index[cur_date]]
        cur_week, prev_week = cur.get('week'), prev.get('week')
        if cur_week == WEEK_RED_STATUS and prev_week and prev_week != WEEK_RED_STATUS:
            new_count += _insert_period_alert(alert_coll, code, name, cur_doc, cur, REASON_WEEK_RED)
        if cur_week == WEEK_GREEN_STATUS and prev_week and prev_week != WEEK_GREEN_STATUS:
            new_count += _insert_period_alert(alert_coll, code, name, cur_doc, cur, REASON_WEEK_GREEN)
        if is_last_trade_day_of_month(cur_date):
            prev_end = prev_month_last_trade_day(cur_date)
            cur_month = cur.get('month')
            prev_month = (state_map.get(prev_end) or {}).get('month') if prev_end else None
            if cur_month == MONTH_GREEN_STATUS and prev_month and prev_month != MONTH_GREEN_STATUS:
                new_count += _insert_period_alert(alert_coll, code, name, cur_doc, cur, REASON_MONTH_GREEN)
            if cur_month == MONTH_RED_STATUS and prev_month and prev_month != MONTH_RED_STATUS:
                new_count += _insert_period_alert(alert_coll, code, name, cur_doc, cur, REASON_MONTH_RED)
    return new_count


def backfill_alerts() -> int:
    """回刷所有ETF所有历史日期的ENE击穿，返回总新增数"""
    from calendar_db import get_db
    import watchlist_alert
    db = get_db()
    etf_coll = get_db()['etf_daily']
    alert_coll = db[ALERT_COLL]
    basics_coll = db['etf_basics']

    codes = etf_coll.distinct('stock_code')
    name_map = {d['code']: d['name'] for d in basics_coll.find({}, {'code': 1, 'name': 1})}

    total_new = 0
    for code in codes:
        try:
            docs = list(etf_coll.find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1, 'amount': 1, 'chg_pct': 1}
            ).sort('trade_date', ASCENDING))
            new_count = _check_one_etf(code, docs, name_map, alert_coll)
            if new_count:
                logger.info(f'[ENE回刷] {code} 新增{new_count}条预警')
            total_new += new_count
        except Exception as e:
            logger.error(f'[ENE回刷] 处理{code}失败: {e}')

    logger.info(f'[ENE回刷] 完成，总新增{total_new}条预警')
    return total_new


def backfill_missing() -> int:
    """只为「尚未做过全量回刷」的 ETF 计算历史预警（新增标的），返回新增数。

    已回刷过的 ETF 由 check_latest() 做增量覆盖，避免每次同步都全量重算历史
    （全量回刷需读取每个 ETF 的全部日线，213 只约 50 万条，耗时一分钟以上）。
    回刷完成后在 etf_basics 写入 ene_backfilled 水位标记。
    """
    from calendar_db import get_db
    db = get_db()
    etf_coll = get_db()['etf_daily']
    alert_coll = db[ALERT_COLL]
    basics_coll = db['etf_basics']

    pending = [d['code'] for d in basics_coll.find(
        {'ene_backfilled': {'$ne': True}}, {'code': 1, '_id': 0})]
    if not pending:
        logger.info('[ENE补算] 无待补 ETF，跳过')
        return 0

    name_map = {d['code']: d['name'] for d in basics_coll.find({}, {'code': 1, 'name': 1})}

    total_new = 0
    for code in pending:
        try:
            docs = list(etf_coll.find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1, 'amount': 1, 'chg_pct': 1}
            ).sort('trade_date', ASCENDING))
            if len(docs) < ENE_N:
                basics_coll.update_one({'code': code}, {'$set': {'ene_backfilled': True}})
                continue
            new_count = _check_one_etf(code, docs, name_map, alert_coll)
            total_new += new_count
            basics_coll.update_one({'code': code}, {'$set': {'ene_backfilled': True}})
            if new_count:
                logger.info(f'[ENE补算] {code} 新增{new_count}条预警')
        except Exception as e:
            logger.error(f'[ENE补算] 处理{code}失败: {e}')

    logger.info(f'[ENE补算] 完成，待补 {len(pending)} 只，总新增{total_new}条预警')
    return total_new


def backfill_week_red(max_dates: int = 20, codes: Optional[List[str]] = None) -> int:
    """回补最近 max_dates 个交易日的周期预警（首次周线转红/转绿、首次月线转绿/转红，幂等）"""
    from calendar_db import get_db
    import watchlist_alert
    db = get_db()
    etf_coll = get_db()['etf_daily']
    alert_coll = db[ALERT_COLL]
    basics_coll = db['etf_basics']

    if codes:
        targets = list(codes)
    else:
        targets = etf_coll.distinct('stock_code')
    name_map = {d['code']: d['name'] for d in basics_coll.find({}, {'code': 1, 'name': 1})}

    total = 0
    for code in targets:
        try:
            docs = list(etf_coll.find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1,
                 'amount': 1, 'chg_pct': 1}
            ).sort('trade_date', -1).limit(max(
                max_dates + 60, ENE_N + max_dates + 5, watchlist_alert.STATUS_LOOKBACK_BARS)))
            docs.reverse()
            total += _week_red_alerts(db, code, name_map.get(code, code), docs, alert_coll, max_dates)
        except Exception as e:
            logger.error(f'[ENE预警] 回补{code}周线转红失败: {e}')
    logger.info(f'[ENE预警] 周线转红回补完成，新增{total}条')
    return total


def recheck_after_close(now: Optional[datetime] = None) -> Dict:
    """收盘后用收盘数据复核最新交易日的盘中ETF预警（status=0）。

    仍成立 → status=1（盘后）；不成立 → status=2（失效，保留记录）。
    只在「收盘后」且「当日 ETF 行情已盘后落库」时执行，避免用盘中数据误判失效。
    """
    now = now or _now_bj()
    if now.hour < CLOSE_HOUR:
        return {'checked': 0, 'skipped': 'before_close'}

    from calendar_db import get_db
    from stock_status_service import _calendar_upto, _to_local_naive

    cal = _calendar_upto()
    if not cal:
        return {'checked': 0, 'skipped': 'no_calendar'}
    trade_date = cal[-1]

    db = get_db()
    row = db['etf_daily'].find_one(
        {'trade_date': trade_date}, {'_id': 0, 'update_time': 1},
        sort=[('update_time', -1)])
    data_ts = _to_local_naive(row.get('update_time')) if row else None
    close_ts = datetime.strptime(trade_date, '%Y%m%d').replace(hour=CLOSE_HOUR)
    if data_ts is None or data_ts < close_ts:
        return {'checked': 0, 'skipped': 'no_post_close_data', 'trade_date': trade_date}

    alert_coll = db[ALERT_COLL]
    pending = list(alert_coll.find(
        {'trade_date': trade_date, 'status': ALERT_STATUS_INTRADAY},
        {'_id': 1, 'code': 1, 'reason': 1}))
    if not pending:
        return {'checked': 0, 'valid': 0, 'invalid': 0, 'trade_date': trade_date}

    etf_coll = get_db()['etf_daily']
    groups: Dict[str, List[Dict]] = {}
    for a in pending:
        groups.setdefault(a['code'], []).append(a)

    valid = invalid = 0
    for code, items in groups.items():
        try:
            docs = list(etf_coll.find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1,
                 'amount': 1, 'chg_pct': 1}
            ).sort('trade_date', -1).limit(STATUS_LOOKBACK_BARS))
            docs.reverse()
            dates = [d['trade_date'] for d in docs]
            if trade_date not in dates:
                continue
            i = dates.index(trade_date)
            closes, newest_xdxr_idx = _forward_adjust_closes(docs)
            hit = set()
            # 击穿ENE下轨
            if i >= ENE_N - 1 and newest_xdxr_idx <= i - ENE_N:
                ma10 = round(float(np.mean(closes[i - ENE_N + 1:i + 1])), 4)
                lower = round(ma10 * (1 - ENE_P2 / 100), 4)
                if round(float(closes[i]), 4) < lower:
                    hit.add(REASON_ENE)
            # 首次周线转红/转绿（前一交易日状态存在且不同）；月线仅月末确认、与上月最后交易日比较
            if i >= 1:
                prev_date = dates[i - 1]
                state_dates = [prev_date, trade_date]
                if is_last_trade_day_of_month(trade_date):
                    prev_end = prev_month_last_trade_day(trade_date)
                    if prev_end and prev_end not in state_dates:
                        state_dates.append(prev_end)
                state_map = _period_state(db, code, state_dates)
                cur_state = state_map.get(trade_date) or {}
                prev_state = state_map.get(prev_date) or {}
                cur, prev = cur_state.get('week'), prev_state.get('week')
                if cur == WEEK_RED_STATUS and prev and prev != WEEK_RED_STATUS:
                    hit.add(REASON_WEEK_RED)
                if cur == WEEK_GREEN_STATUS and prev and prev != WEEK_GREEN_STATUS:
                    hit.add(REASON_WEEK_GREEN)
                if is_last_trade_day_of_month(trade_date):
                    prev_end = prev_month_last_trade_day(trade_date)
                    cur_m = cur_state.get('month')
                    prev_m = (state_map.get(prev_end) or {}).get('month') if prev_end else None
                    if cur_m == MONTH_GREEN_STATUS and prev_m and prev_m != MONTH_GREEN_STATUS:
                        hit.add(REASON_MONTH_GREEN)
                    if cur_m == MONTH_RED_STATUS and prev_m and prev_m != MONTH_RED_STATUS:
                        hit.add(REASON_MONTH_RED)
            for a in items:
                still = a['reason'] in hit
                alert_coll.update_one(
                    {'_id': a['_id']},
                    {'$set': {'status': (ALERT_STATUS_AFTER_CLOSE if still
                                         else ALERT_STATUS_INVALID)}})
                if still:
                    valid += 1
                else:
                    invalid += 1
        except Exception as ex:  # noqa: BLE001
            logger.error(f'[ENE预警] 收盘后复核{code}失败: {ex}')

    if valid or invalid:
        logger.info(f'[ENE预警] 收盘后复核 {trade_date}: 成立 {valid} 条，失效 {invalid} 条')
    return {'checked': valid + invalid, 'valid': valid, 'invalid': invalid,
            'trade_date': trade_date}


def check_latest(max_dates: int = 5) -> int:
    """检查所有ETF最近N个交易日（击穿ENE下轨），返回新增预警数"""
    from calendar_db import get_db
    import watchlist_alert
    db = get_db()
    etf_coll = get_db()['etf_daily']
    alert_coll = db[ALERT_COLL]
    basics_coll = db['etf_basics']

    codes = etf_coll.distinct('stock_code')
    name_map = {d['code']: d['name'] for d in basics_coll.find({}, {'code': 1, 'name': 1})}

    new_count = 0
    for code in codes:
        try:
            raw_docs = list(etf_coll.find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1, 'amount': 1, 'chg_pct': 1}
            ).sort('trade_date', -1).limit(ENE_N + max_dates + 5))
            if len(raw_docs) < ENE_N:
                continue
            raw_docs.reverse()
            dates = [d['trade_date'] for d in raw_docs]
            closes, newest_xdxr_idx = _forward_adjust_closes(raw_docs)
            n = len(raw_docs)
            name = name_map.get(code, code)

            for offset in range(max_dates):
                i = n - 1 - offset
                if i < ENE_N - 1:
                    break
                if newest_xdxr_idx > i - ENE_N:
                    continue
                trade_date = dates[i]
                close = round(float(closes[i]), 4)
                doc = raw_docs[i]

                # 击穿ENE下轨
                ma10 = round(float(np.mean(closes[i - ENE_N + 1:i + 1])), 4)
                lower = round(ma10 * (1 - ENE_P2 / 100), 4)
                if close < lower:
                    existing = alert_coll.find_one({'code': code, 'trade_date': trade_date, 'reason': REASON_ENE})
                    if not existing:
                        upper = round(ma10 * (1 + ENE_P1 / 100), 4)
                        try:
                            alert_coll.insert_one({
                                'code': code,
                                'name': name,
                                'trade_date': trade_date,
                                'close': close,
                                'close_raw': doc['close'],
                                'amount': doc.get('amount', 0) or 0,
                                'chg_pct': doc.get('chg_pct'),
                                'ene_ma': ma10,
                                'ene_upper': upper,
                                'ene_lower': lower,
                                'reason': REASON_ENE,
                                'created_at': _alert_created_at(trade_date),
                                'status': _alert_status_at(trade_date),
                            })
                            new_count += 1
                            logger.info(f'[ENE预警] {code} {trade_date} 击穿下轨: '
                                        f'close(adj)={close} < lower={lower}')
                        except DuplicateKeyError:
                            pass

            # 首次周线转红/转绿、首次月线转绿/转红（独立规则，按 K 线主图窗口口径现算）
            cycle_docs = list(etf_coll.find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1, 'amount': 1, 'chg_pct': 1}
            ).sort('trade_date', -1).limit(watchlist_alert.STATUS_LOOKBACK_BARS))
            cycle_docs.reverse()
            new_count += _week_red_alerts(db, code, name, cycle_docs, alert_coll, max_dates)
        except Exception as e:
            logger.error(f'[ENE预警] 检查{code}失败: {e}')

    if new_count:
        logger.info(f'[ENE预警] 本轮新增{new_count}条预警')
    return new_count


def scan_alerts(dates: Optional[List[str]] = None, codes: Optional[List[str]] = None) -> int:
    """只扫描指定交易日（数据恢复按日重算用），返回新增预警数（幂等）

    dates 给定时日线只取到目标日（不引用未来数据）；否则不扫描。
    """
    from calendar_db import get_db
    import watchlist_alert
    target_dates = sorted({str(d) for d in (dates or []) if d})
    if not target_dates:
        return 0
    max_date = target_dates[-1]
    target_set = set(target_dates)
    db = get_db()
    etf_coll = get_db()['etf_daily']
    alert_coll = db[ALERT_COLL]
    basics_coll = db['etf_basics']
    if codes:
        wanted = set(codes)
        all_codes = [c for c in etf_coll.distinct('stock_code') if c in wanted]
    else:
        all_codes = etf_coll.distinct('stock_code')
    name_map = {d['code']: d['name'] for d in basics_coll.find({}, {'code': 1, 'name': 1})}

    new_count = 0
    for code in all_codes:
        try:
            raw_docs = list(etf_coll.find(
                {'stock_code': code, 'close': {'$gt': 0}, 'trade_date': {'$lte': max_date}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1, 'amount': 1, 'chg_pct': 1}
            ).sort('trade_date', -1).limit(ENE_N + len(target_dates) + 5))
            if len(raw_docs) < ENE_N:
                continue
            raw_docs.reverse()
            dates = [d['trade_date'] for d in raw_docs]
            index = {d: i for i, d in enumerate(dates)}
            closes, newest_xdxr_idx = _forward_adjust_closes(raw_docs)
            name = name_map.get(code, code)

            for trade_date in target_dates:
                i = index.get(trade_date)
                if i is None or i < ENE_N - 1:
                    continue
                if newest_xdxr_idx > i - ENE_N:
                    continue
                close = round(float(closes[i]), 4)
                doc = raw_docs[i]
                ma10 = round(float(np.mean(closes[i - ENE_N + 1:i + 1])), 4)
                lower = round(ma10 * (1 - ENE_P2 / 100), 4)
                if close < lower:
                    existing = alert_coll.find_one({'code': code, 'trade_date': trade_date, 'reason': REASON_ENE})
                    if not existing:
                        upper = round(ma10 * (1 + ENE_P1 / 100), 4)
                        try:
                            alert_coll.insert_one({
                                'code': code,
                                'name': name,
                                'trade_date': trade_date,
                                'close': close,
                                'close_raw': doc['close'],
                                'amount': doc.get('amount', 0) or 0,
                                'chg_pct': doc.get('chg_pct'),
                                'ene_ma': ma10,
                                'ene_upper': upper,
                                'ene_lower': lower,
                                'reason': REASON_ENE,
                                'created_at': _alert_created_at(trade_date),
                                'status': _alert_status_at(trade_date),
                            })
                            new_count += 1
                        except DuplicateKeyError:
                            pass

            cycle_docs = list(etf_coll.find(
                {'stock_code': code, 'close': {'$gt': 0}, 'trade_date': {'$lte': max_date}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1, 'amount': 1, 'chg_pct': 1}
            ).sort('trade_date', -1).limit(watchlist_alert.STATUS_LOOKBACK_BARS))
            cycle_docs.reverse()
            new_count += _period_alerts_for_dates(db, code, name, cycle_docs, alert_coll, target_dates)
        except Exception as e:
            logger.error(f'[ENE预警] 扫描{code}失败: {e}')

    if new_count:
        logger.info(f'[ENE预警] 指定日新增{new_count}条预警')
    return new_count


def get_recent_alerts(since: Optional[datetime] = None, limit: int = 20) -> list:
    """获取最近的预警（用于前端轮询推送）"""
    from calendar_db import get_db
    coll = get_db()[ALERT_COLL]
    query = {}
    if since:
        query['created_at'] = {'$gt': since}
    else:
        query['created_at'] = {'$gt': _now_bj() - timedelta(hours=1)}
    return list(coll.find(query, {'_id': 0}).sort('created_at', -1).limit(limit))


# 预警列表筛选分类 → 对应 reason 集合
ALERT_CATEGORY_REASONS = {
    'red': [REASON_WEEK_RED, REASON_MONTH_RED],
    'green': [REASON_WEEK_GREEN, REASON_MONTH_GREEN],
    'ene': [REASON_ENE],
}


def get_alerts(start_date: str = None, end_date: str = None,
               page: int = 1, page_size: int = 50,
               category: str = None) -> dict:
    """分页查询预警记录

    排序口径：交易日倒序 → 触发时间倒序 → 代码升序。

    - 只按 trade_date 排序时，同一交易日内是 MongoDB 自然（插入）顺序，
      created_at 会来回跳，所以「触发时间」列看起来是乱序的。
    - 预警存在事后补算：2026-11-20 的批次里既有 11/20 也有 6 条 11/19 的记录，
      因此 trade_date 与 created_at 本来就不保证一致 —— 按交易日分组、
      组内按触发时间倒序，补算记录会集中在该日组的最前面，语义最清晰。
    - `code` 作为末位键补足全序：同一天多条记录在所有排序字段上相等时，
      MongoDB 不保证 skip/limit 的顺序稳定，分页可能重复或漏行。
    - category 可选：red=转红（周/月）、green=转绿（周/月）、ene=击穿ENE下轨。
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
