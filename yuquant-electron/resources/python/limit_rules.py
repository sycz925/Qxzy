#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/data/limit_rules.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""涨跌停判定与统计

板块阈值定义集中在此处，供日/周/月 AI 分析与日历仓储复用，避免多处各写一套。
- 科创板/创业板（688/689/300/301）：±20%
- 北交所（4/8/92 开头）：±30%
- 其余主板：±10%
判定用「涨幅 >= 阈值」而阈值取 19.9/29.9/9.9，等于给四舍五入留 0.1 容差。
"""
from typing import Dict, List

LIMIT_RULES = (
    (r'^(688|689|300|301)', 19.9),
    (r'^(4|8|92)', 29.9),
)
LIMIT_DEFAULT = 9.9


def _switch(negate: bool = False) -> Dict:
    branches = []
    for regex, threshold in LIMIT_RULES:
        branches.append({
            'case': {'$regexMatch': {'input': '$stock_code', 'regex': regex}},
            'then': -threshold if negate else threshold,
        })
    return {'$switch': {'branches': branches, 'default': -LIMIT_DEFAULT if negate else LIMIT_DEFAULT}}


def build_limit_pipeline(date_match: Dict) -> List[Dict]:
    """构造按交易日分组统计涨停/跌停家数的聚合管道

    Args:
        date_match: 交易日过滤条件，如 {'trade_date': '20261126'} 或 {'trade_date': {'$in': [...]}}
    """
    match = {'close': {'$gt': 0}}
    match.update(date_match or {})
    return [
        {'$match': match},
        {'$group': {
            '_id': '$trade_date',
            'limit_up': {'$sum': {'$cond': [{'$gte': ['$chg_pct', _switch()]}, 1, 0]}},
            'limit_down': {'$sum': {'$cond': [{'$lte': ['$chg_pct', _switch(negate=True)]}, 1, 0]}},
        }},
    ]


def parse_limit_rows(rows: List[Dict]) -> Dict[str, Dict[str, int]]:
    """把聚合结果规整为 {trade_date: {'limit_up': n, 'limit_down': m}}"""
    out: Dict[str, Dict[str, int]] = {}
    for row in rows or []:
        key = row.get('_id')
        if not key:
            continue
        out[str(key)] = {
            'limit_up': int(row.get('limit_up', 0) or 0),
            'limit_down': int(row.get('limit_down', 0) or 0),
        }
    return out
