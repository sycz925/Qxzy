#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/engine/watchlist_alert.py 的指数状态计算段（_calc_tdx_status 起至 get_index_week_status_map 止，逐字未改逻辑）。"""
from typing import List, Dict, Optional

MONTHLY_LOOKBACK_BARS = 700

def _calc_tdx_status(closes: list) -> str:
    """根据收盘价序列计算通达信MA7变色线状态：红/绿/蓝
    
    规则：
    - 红：EMA7↑ 且 EMA21↑ 且 MACD↑（不能卖/观望/能买）
    - 绿：(EMA7↓ 或 EMA21↓) 且 MACD↓（不能买/观望/能卖）
    - 蓝：其他情况（观望/能买/能卖）
    """
    def ema(arr, period):
        k = 2 / (period + 1)
        prev = arr[0]
        res = [prev]
        for i in range(1, len(arr)):
            prev = arr[i] * k + prev * (1 - k)
            res.append(prev)
        return res

    emad = ema(closes, 7)
    emac = ema(closes, 14)

    ema_fast = ema(closes, 12)
    ema_slow = ema(closes, 26)
    dif = [f - s for f, s in zip(ema_fast, ema_slow)]
    dea = ema(dif, 9)
    macd_arr = [(d - de) * 2 for d, de in zip(dif, dea)]

    n = len(closes)
    cur, prev = n - 1, n - 2
    emad_up = emad[cur] > emad[prev]
    emac_up = emac[cur] > emac[prev]
    macd_up = macd_arr[cur] > macd_arr[prev]

    kd = emad_up and emac_up and macd_up
    kk = (not emad_up or not emac_up) and not macd_up
    if kd:
        return '红'
    elif kk:
        return '绿'
    return '蓝'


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

    默认 start=0；批量算长跨度状态时按日期传 start，
    让每个日期都只看自己最近 700 根（与逐日调用 get_index_tdx_status 一致）。
    """
    daily_docs = docs[max(start, end - 30):end]
    if len(daily_docs) < 22:
        daily_status = '蓝'
    else:
        daily_status = _calc_tdx_status([d['close'] for d in daily_docs])

    w_start = max(start, end - 150)
    if end - w_start < 50:
        weekly_status = '蓝'
    else:
        closes_weekly = _closes_by_keys(docs, week_keys, w_start, end)
        weekly_status = _calc_tdx_status(closes_weekly) if len(closes_weekly) >= 22 else '蓝'

    closes_monthly = _closes_by_keys(docs, month_keys, start, end)
    monthly_status = _calc_tdx_status(closes_monthly) if len(closes_monthly) >= 22 else '蓝'

    return f'日{daily_status}周{weekly_status}月{monthly_status}'


def _compute_index_status(docs: list) -> str:
    """由「已按 trade_date 升序、且已截断到目标日期」的日线计算 日X周X月X。

    - 日：最近 30 根，≥22 根才计算
    - 周：最近 150 根聚合周线，≥50 根才聚合，聚合后 ≥22 周才计算
    - 月：全部（调用方已按 MONTHLY_LOOKBACK_BARS 截断）聚合月线，≥22 个月才计算
    数据不足的维度回退「蓝」，不影响其它维度。
    """
    dates = [d['trade_date'] for d in docs]
    return _status_from_prefix(
        docs, _period_keys(dates, 'week'), _period_keys(dates, 'month'), len(docs))


def _fetch_index_closes(code: str, before_or_on: str = None) -> list:
    """取该指数 <= before_or_on 的最近 MONTHLY_LOOKBACK_BARS 根日线（时间升序）"""
    from calendar_repos import get_db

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

    口径：
    - 日：最近 30 个交易日的日线收盘价
    - 周：最近 150 个交易日聚合出的周线收盘价（取每周最后一个交易日）
    - 月：最近 700 个交易日聚合出的月线收盘价（取每月最后一个交易日）
      月线需要 ≥22 个月才能计算，数据不足时返回「蓝」。

    Args:
        code: 指数代码
        trade_date: 指定日期（可选），不传则取最新数据
    """
    return _compute_index_status(_fetch_index_closes(code, trade_date))


def get_index_tdx_status_map(code: str, dates: List[str]) -> Dict[str, str]:
    """批量计算多个交易日各自的「日X周X月X」。

    对每个日期 D 都取 <= D 的最近 MONTHLY_LOOKBACK_BARS 根日线独立计算，
    结果与逐日调用 get_index_tdx_status(D) 完全一致（日期跨度超过 700 根也一样）。
    供日历页一次性补齐整月的月线状态。

    注意：旧实现只按 wanted[-1] 取一次 700 根再切片，跨度超 700 根后早期日期
    月线不足 22 个月会被误判成「蓝」；2026-12-14 修正为按日期取窗口。
    """
    from bisect import bisect_right

    from calendar_repos import get_db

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
    # 只保留覆盖最早日期 700 根窗口之后的部分，避免对长历史做无谓切片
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

    周段只看最近 150 根日线；长跨度回测按日筛「周蓝/周绿」时比整串状态轻得多。
    """
    from bisect import bisect_right

    from calendar_repos import get_db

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
    keep_from = max(0, first_end - 150)
    docs = docs[keep_from:]
    trade_dates = trade_dates[keep_from:]
    week_keys = _period_keys(trade_dates, 'week')

    result = {}
    for date in wanted:
        end = bisect_right(trade_dates, date)
        w_start = max(0, end - 150)
        if end <= 0 or end - w_start < 50:
            result[date] = '蓝'
            continue
        closes_weekly = _closes_by_keys(docs, week_keys, w_start, end)
        result[date] = _calc_tdx_status(closes_weekly) if len(closes_weekly) >= 22 else '蓝'
    return result

