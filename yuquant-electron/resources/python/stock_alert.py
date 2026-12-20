"""全市场股票预警引擎（仅当日成交额 > 20 亿的股票）

规则（首次触发，幂等）：
  1. 首次周线转红 / 首次周线转绿（前一交易日周状态不同则触发）
  2. 首次月线转红 / 首次月线转绿（只在当月最后一个交易日确认，对比上月最后一个交易日）
  3. 击穿 ENE 下轨（close < MA10 × 0.91）

范围：只有「当日成交额 > 20 亿」的股票参与扫描（`stock_daily.amount > 2e9`）。
条件判定、状态口径、预警文档结构均与关注列表预警
（`app/engine/watchlist_alert.py`）完全一致，便于跨页面核对：
  - 状态优先读 `stock_status_daily`（一键更新第 9 步落库，与 /stocks、/positions 同源），
    缺失日期才按统一口径从日线现算；
  - 日线前复权、ENE 除权窗口、首次转色/月线月末确认等复用 watchlist_alert 的纯函数。
"""
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from calendar_db import DuplicateKeyError

from holidays import is_last_trade_day_of_month, prev_month_last_trade_day
import watchlist_alert as wa

logger = logging.getLogger(__name__)

ALERT_COLL = 'stock_alerts'
AMOUNT_THRESHOLD = 2_000_000_000  # 当日成交额阈值：20 亿（元）
BASE_DOC_BARS = 80                # 计算 ENE/MA10 等至少需要的日线根数
LOOKBACK_EXTRA = 70               # 扫描窗口之前多取的日线根数（覆盖前一日/前月末）

REASON_WEEK_RED = wa.REASON_WEEK_RED
REASON_WEEK_GREEN = wa.REASON_WEEK_GREEN
REASON_MONTH_RED = wa.REASON_MONTH_RED
REASON_MONTH_GREEN = wa.REASON_MONTH_GREEN
REASON_ENE = wa.REASON_ENE

# 只保留 5 类周期/ENE 预警（不记录均线跌破）
STOCK_ALERT_REASONS = (
    REASON_WEEK_RED, REASON_WEEK_GREEN,
    REASON_MONTH_RED, REASON_MONTH_GREEN,
    REASON_ENE,
)

ALERT_CATEGORY_REASONS = {
    'red': [REASON_WEEK_RED, REASON_MONTH_RED],
    'green': [REASON_WEEK_GREEN, REASON_MONTH_GREEN],
    'ene': [REASON_ENE],
}

# 排序口径与 etf_alerts / watchlist_alerts 一致
ALERT_SORT = [('trade_date', -1), ('created_at', -1), ('code', 1)]


def _scan_trade_dates(max_dates: int) -> List[str]:
    """最近 max_dates 个交易日（来自 index_daily 的 000300 日历）"""
    from stock_status_service import _calendar_upto
    try:
        cal = _calendar_upto()
    except Exception as ex:  # noqa: BLE001
        logger.error(f'[股票预警] 读取交易日历失败: {ex}')
        return []
    if not cal:
        return []
    return list(cal[-max_dates:]) if max_dates > 0 else []


def _candidates(db, dates: List[str]) -> Dict[str, Dict[str, dict]]:
    """返回 {code: {trade_date: row}}，仅当日成交额 > 20 亿的股票"""
    if not dates:
        return {}
    rows = db['stock_daily'].find(
        {
            'trade_date': {'$in': dates},
            'amount': {'$gt': AMOUNT_THRESHOLD},
            'close': {'$gt': 0},
        },
        {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'amount': 1, 'chg_pct': 1},
    )
    out: Dict[str, Dict[str, dict]] = {}
    for r in rows:
        out.setdefault(r['stock_code'], {})[r['trade_date']] = r
    return out


def _statuses(db, code: str, needed_dates,
              kind: str = 'stock') -> Dict[str, Dict[str, str]]:
    """取指定交易日的 日/周/月 状态。

    优先读 stock_status_daily（与页面显示同源）；只有缺失的日期才回退到
    长窗口日线现算（`watchlist_alert._status_by_date` 内部复用同一口径）。
    """
    needed = set(needed_dates or ())
    if not needed:
        return {}
    out: Dict[str, Dict[str, str]] = {}
    try:
        from stock_status_repository import get_stock_status_repo
        lo, hi = min(needed), max(needed)
        for r in get_stock_status_repo().get_history(code, lo, hi, kind=kind):
            if r.get('week'):
                out[r['trade_date']] = {
                    'day': r.get('day'),
                    'week': r.get('week'),
                    'month': r.get('month'),
                }
    except Exception as ex:  # noqa: BLE001
        logger.debug(f'[股票预警] 读取落库状态失败 {code}: {ex}')

    missing = [d for d in needed if d not in out]
    if missing:
        try:
            long_docs = list(db['stock_daily'].find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1}
            ).sort('trade_date', -1).limit(wa.STATUS_LOOKBACK_BARS))
            long_docs.reverse()
            out.update(wa._status_by_date(db, code, kind, long_docs, missing))
        except Exception as ex:  # noqa: BLE001
            logger.debug(f'[股票预警] 现算状态失败 {code}: {ex}')
    return out


def _needed_status_dates(dates: List[str], cand_dates) -> List[str]:
    """本次要判定的日期 + 各日前一交易日（周线首次转色需跟前一日比）+ 上月最后交易日"""
    out: List[str] = []
    cand = set(cand_dates)
    for i, d in enumerate(dates):
        if d not in cand:
            continue
        if i >= 1 and dates[i - 1] not in out:
            out.append(dates[i - 1])
        if d not in out:
            out.append(d)
        if is_last_trade_day_of_month(d):
            prev_end = prev_month_last_trade_day(d)
            if prev_end and prev_end not in out:
                out.append(prev_end)
    return out


def _check_one(code: str, name: str, docs: list, cand_rows: Dict[str, dict],
               status_by_date: Dict[str, Dict[str, str]], alert_coll,
               now: Optional[datetime] = None) -> int:
    """对给定日线序列里的候选交易日计算预警并插入，返回新增条数"""
    if len(docs) < wa.ENE_N + 1:
        return 0
    dates = [d['trade_date'] for d in docs]
    closes, newest_xdxr_idx = wa._forward_adjust_closes(docs)
    new_count = 0
    for i, trade_date in enumerate(dates):
        if trade_date not in cand_rows:
            continue
        if i < 1 or closes[i] <= 0 or closes[i - 1] <= 0:
            continue
        doc = docs[i]
        conditions, meta = wa._eval_conditions(
            docs, closes, newest_xdxr_idx, i, status_by_date)
        if not conditions:
            continue
        week_status = meta['week_status']
        month_status = meta['month_status']
        ene_info = meta['ene_info']
        for reason, _ma_period, _cur_vol, _vol_min in conditions:
            if reason not in STOCK_ALERT_REASONS:
                continue
            existing = alert_coll.find_one(
                {'code': code, 'trade_date': trade_date, 'reason': reason})
            if existing:
                continue
            try:
                alert_doc = {
                    'code': code,
                    'name': name,
                    'type': 'stock',
                    'trade_date': trade_date,
                    'close': round(float(closes[i]), 4),
                    'close_raw': doc.get('close'),
                    'chg_pct': doc.get('chg_pct'),
                    'amount': cand_rows[trade_date].get('amount', doc.get('amount')),
                    'reason': reason,
                    'week_status': week_status,
                    'month_status': month_status,
                    'created_at': wa._alert_created_at(trade_date, now),
                    'status': wa._alert_status_at(trade_date, now),
                }
                if reason == REASON_ENE and ene_info:
                    alert_doc.update(ene_info)
                alert_coll.insert_one(alert_doc)
                new_count += 1
                logger.info(
                    f'[股票预警] {code} {trade_date} {reason} close={closes[i]}')
            except DuplicateKeyError:
                pass
    return new_count


def scan_alerts(max_dates: int = 1, codes: Optional[List[str]] = None) -> Dict:
    """扫描最近 max_dates 个交易日的「当日成交额 > 20 亿」股票，写入新预警

    codes 给定时只扫这些代码；幂等（同一 code+日期+原因 只存在一条）。
    """
    from calendar_db import get_db
    db = get_db()
    alert_coll = db[ALERT_COLL]
    dates = _scan_trade_dates(max_dates)
    if not dates:
        return {'new_alerts': 0, 'scanned': 0, 'dates': [], 'window_days': 0}

    cands = _candidates(db, dates)
    if codes:
        wanted = set(codes)
        cands = {c: v for c, v in cands.items() if c in wanted}

    limit = max(max_dates + LOOKBACK_EXTRA, BASE_DOC_BARS)
    total_new = 0
    scanned_dates = set()
    for code, cand_rows in cands.items():
        try:
            name = wa._resolve_name(code, 'stock', db)
            docs = list(db['stock_daily'].find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1,
                 'chg_pct': 1, 'vol': 1, 'vol_ma5': 1, 'vol_ma20': 1, 'amount': 1}
            ).sort('trade_date', -1).limit(limit))
            docs.reverse()
            doc_dates = [d['trade_date'] for d in docs]
            cand_in_docs = {d: r for d, r in cand_rows.items() if d in set(doc_dates)}
            if not cand_in_docs:
                continue
            scanned_dates.update(cand_in_docs.keys())
            needed = _needed_status_dates(doc_dates, cand_in_docs.keys())
            status_by_date = _statuses(db, code, needed)
            total_new += _check_one(
                code, name, docs, cand_in_docs, status_by_date, alert_coll)
        except Exception as ex:  # noqa: BLE001
            logger.error(f'[股票预警] 检查{code}失败: {ex}')

    logger.info(f'[股票预警] 检查完成，新增{total_new}条（候选 {len(cands)} 只）')
    return {
        'new_alerts': total_new,
        'scanned': len(cands),
        'dates': sorted(scanned_dates),
        'window_days': len(scanned_dates),
    }


def check_latest(max_dates: int = 1) -> Dict:
    """扫描最近 max_dates 个交易日（定时器 / 手动检查入口）"""
    return scan_alerts(max_dates=max_dates)


def backfill_alerts(max_dates: int = 20, codes: Optional[List[str]] = None) -> Dict:
    """回补最近 max_dates 个交易日的预警（按当前规则重算，幂等）"""
    from calendar_db import get_db
    result = scan_alerts(max_dates=max_dates, codes=codes)
    window = result.get('dates', [])
    db = get_db()
    by_reason: Dict[str, int] = {}
    if window:
        # 等价 SQL 替换上游 aggregate（$match trade_date $in window → $group by reason）：
        # calendar_db 不支持聚合管道，直接按同一口径用 SQL GROUP BY 统计
        import db as db_module
        marks = ','.join('?' for _ in window)
        rows = db_module.query(
            f'SELECT reason AS _id, COUNT(*) AS n FROM {ALERT_COLL} '
            f'WHERE trade_date IN ({marks}) GROUP BY reason', list(window))
        for r in rows:
            by_reason[r['_id']] = r['n']
    return {
        **result,
        'by_reason': by_reason,
        'window_start': window[0] if window else None,
        'window_end': window[-1] if window else None,
    }


def recheck_after_close(now: Optional[datetime] = None) -> Dict:
    """收盘后用收盘数据复核最新交易日的盘中预警（status=0）。

    仍成立 → status=1（盘后）；不成立 → status=2（失效，保留记录）。
    只在「收盘后」且「当日行情已盘后落库」时执行。
    """
    now = now or wa._now_bj()
    if now.hour < wa.CLOSE_HOUR:
        return {'checked': 0, 'skipped': 'before_close'}

    from calendar_db import get_db
    from stock_status_service import _calendar_upto, _latest_market_update

    cal = _calendar_upto()
    if not cal:
        return {'checked': 0, 'skipped': 'no_calendar'}
    trade_date = cal[-1]

    data_ts = _latest_market_update(trade_date)
    close_ts = datetime.strptime(trade_date, '%Y%m%d').replace(hour=wa.CLOSE_HOUR)
    if data_ts is None or data_ts < close_ts:
        return {'checked': 0, 'skipped': 'no_post_close_data', 'trade_date': trade_date}

    db = get_db()
    alert_coll = db[ALERT_COLL]
    pending = list(alert_coll.find(
        {'trade_date': trade_date, 'status': wa.ALERT_STATUS_INTRADAY},
        {'_id': 1, 'code': 1, 'reason': 1}))
    if not pending:
        return {'checked': 0, 'valid': 0, 'invalid': 0, 'trade_date': trade_date}

    groups: Dict[str, List[Dict]] = {}
    for a in pending:
        groups.setdefault(a['code'], []).append(a)

    limit = max(1 + 60, wa.STATUS_LOOKBACK_BARS)
    valid = invalid = 0
    for code, items in groups.items():
        try:
            docs = list(db['stock_daily'].find(
                {'stock_code': code, 'close': {'$gt': 0}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'open': 1, 'close_raw': 1,
                 'chg_pct': 1, 'vol': 1, 'vol_ma5': 1, 'vol_ma20': 1}
            ).sort('trade_date', -1).limit(limit))
            docs.reverse()
            dates = [d['trade_date'] for d in docs]
            if trade_date not in dates:
                continue
            i = dates.index(trade_date)
            needed_dates = dates[max(0, i - 1):i + 1]
            if is_last_trade_day_of_month(trade_date):
                prev_end = prev_month_last_trade_day(trade_date)
                if prev_end and prev_end not in needed_dates:
                    needed_dates = needed_dates + [prev_end]
            status_by_date = wa._status_by_date(db, code, 'stock', docs, needed_dates)
            closes, newest_xdxr_idx = wa._forward_adjust_closes(docs)
            conditions, _meta = wa._eval_conditions(docs, closes, newest_xdxr_idx, i, status_by_date)
            hit = {c[0] for c in conditions}
            for a in items:
                still = a['reason'] in hit
                alert_coll.update_one(
                    {'_id': a['_id']},
                    {'$set': {'status': (wa.ALERT_STATUS_AFTER_CLOSE if still
                                         else wa.ALERT_STATUS_INVALID)}})
                if still:
                    valid += 1
                else:
                    invalid += 1
        except Exception as ex:  # noqa: BLE001
            logger.error(f'[股票预警] 收盘后复核{code}失败: {ex}')

    if valid or invalid:
        logger.info(f'[股票预警] 收盘后复核 {trade_date}: 成立 {valid} 条，失效 {invalid} 条')
    return {'checked': valid + invalid, 'valid': valid, 'invalid': invalid,
            'trade_date': trade_date}


def get_recent_alerts(since: Optional[datetime] = None, limit: int = 20) -> list:
    """获取最近的预警（用于前端轮询推送）"""
    from calendar_db import get_db
    coll = get_db()[ALERT_COLL]
    query = {}
    query['created_at'] = {'$gt': since} if since else {
        '$gt': wa._now_bj() - timedelta(hours=1)}
    return list(coll.find(query, {'_id': 0}).sort('created_at', -1).limit(limit))


def get_alerts(start_date: Optional[str] = None, end_date: Optional[str] = None,
               page: int = 1, page_size: int = 50,
               category: Optional[str] = None) -> dict:
    """分页查询股票预警（排序口径：交易日倒序 → 触发时间倒序 → 代码升序）"""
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
