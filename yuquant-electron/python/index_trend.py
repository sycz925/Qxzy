#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/index_trend.py（仅 get_index_repo 改为桌面 SQLite 适配）。"""
"""大盘指数趋势难度：MA20 / MA50 / MA200 + 多空排列分级

规则（用户 2026-11-24 指定）。P = 收盘价，六种排列一一对应六个等级：

    P > MA50 > MA200    简单市场    全多头排列
    MA50 > P > MA200    偏易市场    多头回调
    P > MA200 > MA50    普通市场    空头修复
    MA200 > P > MA50    偏难市场    空头反弹
    MA50 > MA200 > P    困难市场    多头破位
    MA200 > MA50 > P    地狱市场    完全空头

口径约定：
- 均线由**前复权收盘价**的简单移动平均得出（round 2 位，与个股/板块一致）
- 指数不做成交量过滤（`index_daily.vol` 全为 null，套用会被全部当成停牌）
- 历史日期用「<= 该日的最后一个交易日」，与 /review 其他指标一致
"""
import logging
from typing import Dict, Any, List, Optional

from calendar_repos import get_index_repo

logger = logging.getLogger(__name__)

# 需要落库的均线周期（MA20/MA50/MA200）
MA_PERIODS = (20, 50, 200)

# 市场难度基准指数：平均股价 880003（与首页日历月 emoji 同源）
DEFAULT_DIFFICULTY_CODE = '880003'

# 等级定义：key -> (label, 走势描述, 语气)
DIFFICULTY_LEVELS = {
    'easy': ('简单', '全多头排列', 'easy'),
    'mild_easy': ('偏易', '多头回调', 'easy'),
    'normal': ('普通', '空头修复', 'normal'),
    'mild_hard': ('偏难', '空头反弹', 'hard'),
    'hard': ('困难', '多头破位', 'hard'),
    'hell': ('地狱', '完全空头', 'hell'),
}


def classify_market_difficulty(close, ma50, ma200) -> Dict[str, str]:
    """按 P / MA50 / MA200 的多空排列判定市场难度。

    返回 {'key', 'label', 'desc', 'tone'}；任一值缺失或存在相等值时 key='unknown'。
    """
    values = (close, ma50, ma200)
    if any(v is None for v in values):
        return {'key': 'unknown', 'label': '', 'desc': '均线数据不足', 'tone': 'unknown'}
    try:
        p, m50, m200 = float(close), float(ma50), float(ma200)
    except (TypeError, ValueError):
        return {'key': 'unknown', 'label': '', 'desc': '数据异常', 'tone': 'unknown'}
    if p <= 0 or m50 <= 0 or m200 <= 0:
        return {'key': 'unknown', 'label': '', 'desc': '均线数据不足', 'tone': 'unknown'}

    if p > m50 > m200:
        key = 'easy'
    elif m50 > p > m200:
        key = 'mild_easy'
    elif p > m200 > m50:
        key = 'normal'
    elif m200 > p > m50:
        key = 'mild_hard'
    elif m50 > m200 > p:
        key = 'hard'
    elif m200 > m50 > p:
        key = 'hell'
    else:
        # 两条线（或价格与线）相等，排列退化，不下结论
        return {'key': 'unknown', 'label': '', 'desc': '均线粘合', 'tone': 'unknown'}

    label, desc, tone = DIFFICULTY_LEVELS[key]
    return {'key': key, 'label': label, 'desc': desc, 'tone': tone}


def _moving_average(closes: List[float], period: int) -> List[Optional[float]]:
    """简单移动平均，前 period-1 位为 None；窗口内出现非正值则跳过该点"""
    out: List[Optional[float]] = []
    for i in range(len(closes)):
        if i < period - 1:
            out.append(None)
            continue
        window = closes[i - period + 1:i + 1]
        if any((c is None or c <= 0) for c in window):
            out.append(None)
            continue
        out.append(round(sum(window) / period, 2))
    return out


def compute_index_ma(codes: Optional[List[str]] = None,
                     only_dates: Optional[set] = None,
                     dry_run: bool = False) -> Dict[str, Any]:
    """计算并写入 index_daily 的 ma20 / ma50 / ma200。

    Args:
        codes: 只算这些指数（None = index_daily 里出现过的全部）
        only_dates: 只写这些交易日（日更时传本次同步的日期；None = 全量）
        dry_run: 只统计不写库
    Returns:
        {'codes': n, 'updated': 写入条数, 'skipped': 无变化的条数}
    """
    # 桌面适配：上游用 pymongo.UpdateOne + repo.bulk_write_daily（桌面不支持），
    # 改为等价 SQL UPDATE（按 (stock_code, trade_date) 定位，逐字段写 ma20/ma50/ma200）；
    # MA 计算算法与 updated/skipped 口径与上游逐字一致。
    import db as _db_module

    repo = get_index_repo()
    codes = codes or repo.list_daily_codes()
    updated = 0
    skipped = 0

    for code in codes:
        rows = repo.get_daily_series(code)
        if len(rows) < min(MA_PERIODS):
            continue
        closes = [float(r['close']) for r in rows]
        mas = {p: _moving_average(closes, p) for p in MA_PERIODS}

        updates = []
        for i, row in enumerate(rows):
            if only_dates is not None and row['trade_date'] not in only_dates:
                continue
            set_doc = {}
            for p in MA_PERIODS:
                v = mas[p][i]
                if v is None:
                    continue
                if row.get(f'ma{p}') != v:
                    set_doc[f'ma{p}'] = v
            if not set_doc:
                skipped += 1
                continue
            updates.append((code, row['trade_date'], set_doc))

        if updates and not dry_run:
            for _code, _date, _set in updates:
                cols = ', '.join(f'{k} = ?' for k in _set)
                _db_module.execute(
                    f'UPDATE index_daily SET {cols} WHERE stock_code = ? AND trade_date = ?',
                    list(_set.values()) + [_code, _date],
                )
        updated += len(updates)

    logger.info(f"[index-ma] codes={len(codes)} updated={updated} skipped={skipped} dry_run={dry_run}")
    return {'codes': len(codes), 'updated': updated, 'skipped': skipped}


def get_index_difficulty(code: str, trade_date: Optional[str] = None,
                         repo=None) -> Dict[str, Any]:
    """取某指数在指定日期（或最新）的均线与难度等级"""
    repo = repo or get_index_repo()
    doc = repo.get_trend_at(code, trade_date)
    if not doc:
        return {'date': '', 'close': None, 'ma20': None, 'ma50': None, 'ma200': None,
                **classify_market_difficulty(None, None, None)}

    info = classify_market_difficulty(doc.get('close'), doc.get('ma50'), doc.get('ma200'))
    return {
        'date': doc.get('trade_date', ''),
        'close': doc.get('close'),
        'ma20': doc.get('ma20'),
        'ma50': doc.get('ma50'),
        'ma200': doc.get('ma200'),
        **info,
    }

def compact_difficulty(info: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """把难度信息裁成快照/前端需要的最小集合"""
    if not info:
        return {'key': 'unknown', 'label': '未知', 'desc': '', 'tone': 'unknown'}
    return {
        'key': info.get('key', 'unknown'),
        'label': info.get('label', '未知'),
        'desc': info.get('desc', ''),
        'tone': info.get('tone', 'unknown'),
    }
