#!/usr/bin/env python3
"""
ETF 预警查询 —— 照搬上游 app/engine/ene_alert.py（tag 1.0.0 @ 4625565）
    ALERT_CATEGORY_REASONS / get_alerts

上游 MongoDB → 桌面 SQLite（表名/字段名保持不变），查询口径完全一致：
- 排序：trade_date DESC → created_at DESC → code ASC（全序，分页稳定）
- 分类：red/green/ene → reason IN（固定常量集合）
- 日期：trade_date >= start_date / <= end_date（YYYYMMDD 定宽字符串字典序安全）
- 返回：{total, page, page_size, items}
"""

from typing import Any, Dict, List, Optional

import db as db_module

# 上游 ene_alert.py:31-35
REASON_ENE = '击穿ENE下轨'
REASON_WEEK_RED = '首次周线转红'
REASON_WEEK_GREEN = '首次周线转绿'
REASON_MONTH_GREEN = '首次月线转绿'
REASON_MONTH_RED = '首次月线转红'

# 上游 ene_alert.py:606-611
ALERT_CATEGORY_REASONS = {
    'red': [REASON_WEEK_RED, REASON_MONTH_RED],
    'green': [REASON_WEEK_GREEN, REASON_MONTH_GREEN],
    'ene': [REASON_ENE],
}

# 上游 ene_alert.py:52 ALERT_SORT = [('trade_date', -1), ('created_at', -1), ('code', 1)]
ALERT_SQL_ORDER = 'trade_date DESC, created_at DESC, code ASC'


def get_alerts(start_date: Optional[str] = None, end_date: Optional[str] = None,
               page: int = 1, page_size: int = 50,
               category: Optional[str] = None) -> Dict[str, Any]:
    """照搬上游 ene_alert.get_alerts（:613-664）。"""
    where: List[str] = []
    params: List[Any] = []

    if start_date:
        where.append('trade_date >= ?')
        params.append(start_date)
    if end_date:
        where.append('trade_date <= ?')
        params.append(end_date)
    if category:
        reasons = ALERT_CATEGORY_REASONS.get(category)
        if reasons is None:
            raise ValueError(f'未知的筛选分类: {category}')
        where.append('reason IN (%s)' % ','.join('?' for _ in reasons))
        params.extend(reasons)

    where_sql = ' WHERE ' + ' AND '.join(where) if where else ''
    count_rows = db_module.query(
        'SELECT COUNT(*) AS n FROM etf_alerts' + where_sql, params)
    total = int(count_rows[0]['n']) if count_rows else 0

    p = max(1, int(page))
    size = max(1, min(int(page_size), 200))  # 上游 Query(page_size le=200)
    rows = db_module.query(
        'SELECT * FROM etf_alerts' + where_sql +
        ' ORDER BY ' + ALERT_SQL_ORDER + ' LIMIT ? OFFSET ?',
        params + [size, (p - 1) * size])

    return {'total': total, 'page': p, 'page_size': size, 'items': rows}
