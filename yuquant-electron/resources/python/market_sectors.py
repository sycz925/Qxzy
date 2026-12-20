#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/market_sectors.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""
板块分析服务
提供新高板块聚类、低位潜力板块、异动活跃板块分析
从 api/market_review.py 迁移而来
"""
import math
import logging
from collections import defaultdict, Counter
from datetime import datetime as _dt, timedelta
from typing import Dict, Any, List, Optional

from calendar_db import get_db
from market_data_service import get_latest_trade_date

logger = logging.getLogger(__name__)

# ---- 新高强力板块筛选口径（2026-12-01 调整）----
MAX_CLUSTERS = 5               # 最多选几个板块（上限，不保证满）
SECTOR_NEAR_HIGH_RATIO = 0.85  # 板块指数收盘 ≥ 50 日最高 × 0.85 才有补位资格（原 0.9 太硬，差 0.1pct 就被刷掉）
STOCK_NEAR_HIGH_RATIO = 0.9    # 个股：收盘 ≥ 52 周最高收盘 × 0.9 算「近新高」
SECTOR_RPS_SUM_MIN = 250       # 板块补位的最低 RPS 和（RPS10+RPS20+RPS50）


def is_full_score_rps(rps_10, rps_20, rps_50, rps_120, rps_250) -> bool:
    """满分板块判定（2026-12-14 新增，用于板块数据左上角角标）。

    条件：(RPS10>99 OR RPS20>99) AND RPS50>99 AND (RPS120>99 OR RPS250>99)。
    缺字段/None 按不满足处理。
    """
    def _n(v):
        try:
            return float(v) if v is not None else 0.0
        except (TypeError, ValueError):
            return 0.0
    short_hot = _n(rps_10) > 99 or _n(rps_20) > 99
    mid_hot = _n(rps_50) > 99
    long_hot = _n(rps_120) > 99 or _n(rps_250) > 99
    return bool(short_hot and mid_hot and long_hot)


def select_top_sectors(all_100_result: Dict[str, list],
                       gt250_candidates: Dict[str, list],
                       sector_rps: Dict[str, Dict[str, Any]],
                       limit: int = MAX_CLUSTERS) -> List[tuple]:
    """按「全100优先 → RPS 和降序补位」挑出最多 limit 个板块。

    纯函数（不碰数据库），便于单测：
      - all_100_result: {sector_code: [近新高股]}，来自「RPS 三点全 100」的板块
      - gt250_candidates: {sector_code: [近新高股]}，通过 0.85 门槛且板块内有近新高股的板块
      - sector_rps: {sector_code: {'rps_sum': int, ...}}
    返回 [(sector_code, [近新高股]), ...]

    排序键都带板块代码兜底：Mongo 的返回顺序不保证稳定，同分时若只按数量/RPS 排，
    同一天刷新两次可能选出不同的 5 个板块（结果抖动）。加 code 后完全确定。
    """
    sorted_all_100 = sorted(
        all_100_result.items(),
        key=lambda x: (-len(x[1]), -(sector_rps.get(x[0], {}).get('rps_sum') or 0), x[0]),
    )[:limit]
    selected = list(sorted_all_100)
    if len(selected) >= limit:
        return selected

    chosen = {code for code, _ in selected}
    sorted_gt250 = sorted(
        ((code, stocks) for code, stocks in gt250_candidates.items() if code not in chosen),
        key=lambda x: (-(sector_rps.get(x[0], {}).get('rps_sum') or 0), x[0]),
    )
    for item in sorted_gt250:
        if len(selected) >= limit:
            break
        selected.append(item)
    return selected


# ---- 板块内「先锋 / 中军 / 后排」三档口径（三张卡片统一）----
MIN_AMOUNT = 1_000_000   # 成交额下限（元）：滤掉停牌/零成交的极端值（曾出现 amount=5.877e-39）
PIONEER_TOP = 3          # 先锋：50 日涨幅前 N
MAIN_FORCE_POOL = 10     # 中军：先取流通市值前 N
MAIN_FORCE_TOP = 3       #      再取 50 日涨幅前 M
SMALL_CAP_POOL = 20      # 后排：先取流通市值最小的 N 只
FOLLOWERS_TOP = 2        #      再取当日涨幅前 M


def _cluster_float_mv(stock: Dict[str, Any]) -> float:
    return float(stock.get('_float_mv') or stock.get('float_mv') or 0)


def build_cluster_roles(stocks: List[Dict[str, Any]],
                        min_amount: float = MIN_AMOUNT) -> Dict[str, List[str]]:
    """把板块成分股分成先锋 / 中军 / 后排三档（纯函数，便于单测）。

    三档统一口径（2026-12-01 用户 m13233 定）：
      1. 都剔除 ST（原来只有后排排 ST，先锋/中军会出现 ST 汇洲这种）
      2. 都剔除停牌/零成交（成交额 < min_amount）与流通市值算不出来的记录
      3. 后排从「成交额最小」改为「流通市值最小」——成交额升序会把停牌股排在最前面

    先锋：50 日涨幅前 PIONEER_TOP
    中军：流通市值前 MAIN_FORCE_POOL → 50 日涨幅前 MAIN_FORCE_TOP
    后排：流通市值最小 SMALL_CAP_POOL → 当日涨幅前 FOLLOWERS_TOP
    """
    def _fmt50(s: Dict[str, Any]) -> str:
        return (f"{s.get('name') or s.get('stock_code')}"
                f"(50日{s.get('chg_50d', 0) or 0:+.1f}%, 今日{s.get('chg_pct', 0) or 0:+.1f}%)")

    base = [
        s for s in stocks
        if 'ST' not in (s.get('name') or '').upper()
        and (s.get('amount') or 0) >= min_amount
        and _cluster_float_mv(s) > 0
    ]
    if not base:                      # 极端小板块兜底，不能把三列清空
        base = [s for s in stocks if 'ST' not in (s.get('name') or '').upper()] or list(stocks)

    pioneer = [_fmt50(s) for s in
               sorted(base, key=lambda x: -(x.get('chg_50d', 0) or 0))[:PIONEER_TOP]]

    by_mv = sorted(base, key=lambda x: -_cluster_float_mv(x))[:MAIN_FORCE_POOL]
    main_force = [_fmt50(s) for s in
                  sorted(by_mv, key=lambda x: -(x.get('chg_50d', 0) or 0))[:MAIN_FORCE_TOP]]

    small_cap = sorted(base, key=lambda x: _cluster_float_mv(x))[:SMALL_CAP_POOL]
    followers = [f"{s.get('name') or s.get('stock_code')}({s.get('chg_pct', 0) or 0:+.1f}%)"
                 for s in sorted(small_cap, key=lambda x: -(x.get('chg_pct', 0) or 0))[:FOLLOWERS_TOP]]

    return {'pioneer': pioneer, 'main_force': main_force, 'followers': followers}


def analyze_new_high_blocks(latest_date: Optional[str] = None) -> Dict[str, Any]:
    """
    新高强力板块分析与板块效应聚类

    筛选规则（宁缺毋滥：凑不满就少给，绝不用成分股占位）：
    1. 优先取 RPS10=RPS20=RPS50=100 的板块（必须入列，但**该板块当天必须有近新高股**）
    2. 不足 5 个时，从 RPS10+RPS20+RPS50>250 且当日收盘价 >= 50日最高*0.85 且板块内
       至少 1 只近新高股的板块中，按 RPS 和降序补齐到 5 个
    3. 个股筛选：当日收盘价 >= 52 周最高收盘价 * 0.9（接近新高）
       —— 52 周最高优先用预计算字段 high_52w，缺失时才回退 Mongo 聚合

    字段口径（前端 Tooltip 必须与此一致）：
    - count           : 板块内近新高股只数（真实计数，不反算）
    - component_count : 板块内当日有行情的成分股数（pct 的分母，停牌/退市不计）
    - pct             : count / component_count * 100，即「板块内近新高股占比」
    - market_share_pct: count / 全市场近新高股只数 * 100，即「占全市场近新高股比例」
    - pct_basis       : 'in_sector'（新口径）/ 'market_share'（旧快照，前端据此换文案）

    返回: 接近新高股池 + 行业聚类Top5（先锋/中军/后排）
    """
    db = get_db()

    if not latest_date:
        latest_date = get_latest_trade_date(db)
    if not latest_date:
        return {'success': False, 'message': '无交易数据'}

    today_docs = list(db['stock_daily'].find(
        {'trade_date': latest_date, 'close': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'close': 1, 'chg_pct': 1, 'chg_20d': 1, 'chg_50d': 1,
         'amount': 1, 'high_52w': 1}
    ))
    if not today_docs:
        return {'success': False, 'message': '今日无交易数据'}

    today_map = {d['stock_code']: d for d in today_docs}
    stock_codes = list(today_map.keys())

    try:
        date_obj = _dt.strptime(latest_date, '%Y%m%d')
        hist_start = (date_obj - timedelta(days=365)).strftime('%Y%m%d')
    except Exception:
        hist_start = latest_date

    # 近新高判定需要的「过去一年最高收盘价」：
    # 优先用预计算字段 `high_52w`（一次滚动算好，按日查询 <0.1s）；
    # 只有缺失该字段的标的才回退到 Mongo 聚合（单日 3~32 秒，是历史预计算的老瓶颈）。
    hist_max = {d['stock_code']: d['high_52w']
                for d in today_docs if d.get('high_52w')}
    fallback_codes = [d['stock_code'] for d in today_docs if not d.get('high_52w')]
    if fallback_codes:
        # ⚠ 必须带 $lte 上限：否则算「历史某天」的近新高时会把这天之后的全部行情都捞进来，
        #   既让 52 周最高算进未来价格（结果错误），又让查询量从 1 年变成 10+ 年。
        high_cursor = db['stock_daily'].aggregate([
            {'$match': {
                'stock_code': {'$in': fallback_codes},
                'trade_date': {'$gte': hist_start, '$lte': latest_date},
                'close': {'$gt': 0}
            }},
            {'$group': {'_id': '$stock_code', 'max_close': {'$max': '$close'}}}
        ])
        hist_max.update({d['_id']: d['max_close'] for d in high_cursor})

    new_high_stocks = []
    for code, doc in today_map.items():
        close = doc['close']
        max_close = hist_max.get(code, 0)
        if max_close > 0 and close >= max_close * STOCK_NEAR_HIGH_RATIO:
            new_high_stocks.append({'code': code, 'close': close})

    total_new_high_count = len(new_high_stocks)
    if total_new_high_count == 0:
        return {
            'success': True,
            'trade_date': latest_date,
            'total_new_high_count': 0,
            'industry_clusters': [],
            'interpretation': '今日无创新高个股。'
        }

    new_high_codes = {s['code'] for s in new_high_stocks}

    enabled_sector_docs = list(db['sector_basics'].find(
        {'is_disable': {'$ne': True}, 'stock_count': {'$gt': 0}},
        {'_id': 0, 'code': 1, 'name': 1, 'stock_codes': 1}
    ))
    enabled_sector_codes = {doc['code'] for doc in enabled_sector_docs}

    sector_rps_cursor = db['sector_daily'].find(
        {
            'trade_date': latest_date,
            'stock_code': {'$in': list(enabled_sector_codes)},
        },
        {'_id': 0, 'stock_code': 1, 'rps_10': 1, 'rps_20': 1, 'rps_50': 1,
         'rps_120': 1, 'rps_250': 1, 'close': 1}
    )
    all_sector_rps = {}
    for doc in sector_rps_cursor:
        rps_10 = doc.get('rps_10', 0) or 0
        rps_20 = doc.get('rps_20', 0) or 0
        rps_50 = doc.get('rps_50', 0) or 0
        rps_120 = doc.get('rps_120', 0) or 0
        rps_250 = doc.get('rps_250', 0) or 0
        rps_sum = rps_10 + rps_20 + rps_50
        is_all_100 = rps_10 == 100 and rps_20 == 100 and rps_50 == 100
        all_sector_rps[doc['stock_code']] = {
            'rps_10': rps_10, 'rps_20': rps_20, 'rps_50': rps_50,
            'rps_120': rps_120, 'rps_250': rps_250,
            'rps_sum': rps_sum, 'is_all_100': is_all_100,
            'full_score': is_full_score_rps(rps_10, rps_20, rps_50, rps_120, rps_250),
            'close': doc.get('close', 0) or 0,
        }

    all_100_sectors = {code for code, v in all_sector_rps.items() if v['is_all_100']}
    rps_sum_gt250_sectors = {
        code for code, v in all_sector_rps.items() if v['rps_sum'] > SECTOR_RPS_SUM_MIN
    }

    try:
        date_obj_50 = _dt.strptime(latest_date, '%Y%m%d')
        start_50 = (date_obj_50 - timedelta(days=70)).strftime('%Y%m%d')
    except Exception:
        start_50 = latest_date
    # 同样必须带 $lte 上限，否则历史日期会扫到今天的行情
    max_close_50_cursor = db['sector_daily'].aggregate([
        {'$match': {'stock_code': {'$in': list(rps_sum_gt250_sectors)},
                    'trade_date': {'$gte': start_50, '$lte': latest_date},
                    'close': {'$gt': 0}}},
        {'$group': {'_id': '$stock_code', 'max_close_50': {'$max': '$close'}}}
    ])
    max_close_50 = {d['_id']: d['max_close_50'] for d in max_close_50_cursor}

    eligible_gt250 = set()
    for code in rps_sum_gt250_sectors:
        cur_close = all_sector_rps[code]['close']
        hist50 = max_close_50.get(code, 0)
        if hist50 > 0 and cur_close >= hist50 * SECTOR_NEAR_HIGH_RATIO:
            eligible_gt250.add(code)

    sector_info_map = {}
    for doc in enabled_sector_docs:
        sector_info_map[doc['code']] = doc

    # 预先把每个板块的成分股转成 set（原来在内层循环里反复 set(...)，
    # 复杂度 O(近新高股 × 板块 × 成分股数)，历史日期近新高股一多就爆炸）
    sector_stock_sets = {
        code: set(info.get('stock_codes') or [])
        for code, info in sector_info_map.items()
    }

    today_sector_stocks = {}
    for s in new_high_stocks:
        code = s['code']
        for sector_code in all_sector_rps:
            if code in sector_stock_sets.get(sector_code, ()):
                today_sector_stocks.setdefault(sector_code, []).append(s)

    # 宁缺毋滥：没有近新高股的板块直接不入列。
    # 旧实现会在这里用「全成分股 + close=0」占位，导致 count 变成成分股总数、
    # pct 甚至 >100%，弹窗里还会出现 0 元价格 —— 那不是信号，是噪音。
    all_100_result = {}
    for code in all_100_sectors:
        stocks = today_sector_stocks.get(code, [])
        if stocks:
            all_100_result[code] = stocks

    gt250_candidates = {}
    for code in eligible_gt250 - all_100_sectors:
        stocks = today_sector_stocks.get(code, [])
        if stocks:
            gt250_candidates[code] = stocks
    sorted_sectors = select_top_sectors(all_100_result, gt250_candidates, all_sector_rps)
    logger.info(
        f"[新高板块] 全100 {len(all_100_result)} 个 / 过 {SECTOR_NEAR_HIGH_RATIO:.2f} 门槛且有新高股 "
        f"{len(gt250_candidates)} 个 → 入选 {len(sorted_sectors)} 个: "
        f"{[code for code, _ in sorted_sectors]}"
    )

    strong_sector_rps = {code: all_sector_rps[code] for code, _ in sorted_sectors}

    if total_new_high_count == 0 or not sorted_sectors:
        return {
            'success': True,
            'trade_date': latest_date,
            'total_new_high_count': total_new_high_count,
            'industry_clusters': [],
            'new_high_stocks': new_high_stocks,
            'interpretation': '今日无符合条件的新高强力板块（宁缺毋滥：不补空位）。'
        }

    name_cursor = db['stock_basics'].find(
        {'is_disable': {'$ne': True}}, {'_id': 0, 'stock_code': 1, 'stock_name': 1}
    )
    name_map = {d['stock_code']: d.get('stock_name', '') for d in name_cursor}

    liutong_cursor = db['stock_basics'].find(
        {'is_disable': {'$ne': True}, 'liutongguben': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'liutongguben': 1}
    )
    liutong_map = {d['stock_code']: d.get('liutongguben', 0) for d in liutong_cursor}

    for s in new_high_stocks:
        today_doc = today_map.get(s['code'], {})
        s['pct_chg'] = today_doc.get('chg_pct', 0) or 0
        s['chg_pct'] = s['pct_chg']
        s['chg_20d'] = today_doc.get('chg_20d', 0) or 0
        s['chg_50d'] = today_doc.get('chg_50d', 0) or 0
        amount = today_doc.get('amount', 0)
        s['amount'] = 0 if amount is None or math.isnan(amount) else amount
        s['name'] = name_map.get(s['code'], s['code'])

    clusters = []
    for sector_code, stocks in sorted_sectors:
        sector_info = sector_info_map.get(sector_code, {})
        sector_name = sector_info.get('name', sector_code)
        rps_data = strong_sector_rps.get(sector_code, {})
        count = len(stocks)
        # 占全市场近新高股的比例（保留原口径，但改名，避免与 pct 混淆）
        market_share_pct = round(count / total_new_high_count * 100, 1) if total_new_high_count else 0.0

        sec_data = db['sector_daily'].find_one(
            {'stock_code': sector_code, 'trade_date': latest_date},
            {'_id': 0, 'chg_pct': 1}
        )
        avg_chg = round(sec_data['chg_pct'], 2) if sec_data and sec_data.get('chg_pct') is not None else 0

        all_codes = sector_info.get('stock_codes', [])
        all_sector_stocks = []
        for code in all_codes:
            today_doc = today_map.get(code, {})
            if today_doc and (today_doc.get('close', 0) or 0) > 0:
                all_sector_stocks.append({
                    'code': code,
                    'name': name_map.get(code, code),
                    'close': today_doc.get('close', 0) or 0,
                    'chg_pct': today_doc.get('chg_pct', 0) or 0,
                    'chg_50d': today_doc.get('chg_50d', 0) or 0,
                    'amount': today_doc.get('amount', 0) or 0,
                })

        for s in all_sector_stocks:
            liutong = liutong_map.get(s['code'], 0)
            close = s.get('close', 0) or 0
            s['_float_mv'] = liutong * close / 1e8 if liutong and close else 0

        roles = build_cluster_roles(all_sector_stocks)
        representative = roles['pioneer']
        core_stocks = roles['main_force']
        followers = roles['followers']

        # pct = 板块内近新高股占比（分母用「当日有行情的成分股数」，停牌/退市的不算）
        component_count = len(all_sector_stocks)
        pct = round(count / component_count * 100, 1) if component_count else 0.0

        stocks_sorted = sorted(stocks, key=lambda x: (-(x.get('chg_pct', 0) or 0), x.get('code') or ''))

        clusters.append({
            'industry': sector_name,
            'code': sector_code,
            'count': count,
            'component_count': component_count,
            'pct': pct,
            'pct_basis': 'in_sector',
            'market_share_pct': market_share_pct,
            'chg_pct': avg_chg,
            'rps_10': rps_data.get('rps_10'),
            'rps_20': rps_data.get('rps_20'),
            'rps_50': rps_data.get('rps_50'),
            'rps_120': rps_data.get('rps_120'),
            'rps_250': rps_data.get('rps_250'),
            'full_score': is_full_score_rps(
                rps_data.get('rps_10'), rps_data.get('rps_20'), rps_data.get('rps_50'),
                rps_data.get('rps_120'), rps_data.get('rps_250')),
            'pioneer': representative,
            'main_force': core_stocks,
            'followers': followers,
            'stocks': stocks_sorted,
        })

    top1 = clusters[0] if clusters else None
    if top1 and top1['pct'] > 10:
        interpretation = (
            '【主线板块效应评估】：今日有 ' + top1['industry'] + ' 等板块呈现强烈的'
            '"新高个股成批涌现"特征。根据威廉·欧奈尔的 CANSLIM 理论，'
            '50% 以上的大牛股会跟随行业浪潮进行集团式冲锋。在指数震荡期，'
            '机构资金不计成本地将 ' + top1['industry'] + ' 的多只核心标的推向历史新高，'
            '这是极其明显的"机构板块化建仓(Institutional Crowding)"信号，'
            '该方向已确立为市场的绝对领头羊主线。'
        )
    elif top1:
        interpretation = (
            '今日新高股分布较为分散，' + top1['industry'] + ' 领先但集中度不足，'
            '暂未形成明显的板块集团效应。需观察后续几日是否出现行业聚拢。'
        )
    else:
        interpretation = '今日无明显板块效应。'

    return {
        'success': True,
        'trade_date': latest_date,
        'total_new_high_count': total_new_high_count,
        'industry_clusters': clusters,
        'interpretation': interpretation,
        'new_high_stocks': new_high_stocks,
    }


def analyze_low_position_sectors(trade_date: str) -> Dict[str, Any]:
    """
    低位潜力板块筛选
    条件：
    1. 板块当日涨幅 > 2%
    2. MA10 > MA20
    3. RPS10 > 85（短线爆发力）
    4. RPS50 < 70（长线趋势尚未走强，低位）
    5. 近3天有1天以上 >=15% 的股票创20日新高
    6. 近5天有4天净新高(20日新高-20日新低) > -10
    """
    from datetime import timedelta
    db = get_db()

    enabled_sector_codes = set(
        doc['code'] for doc in db['sector_basics'].find(
            {'is_disable': {'$ne': True}}, {'_id': 0, 'code': 1}
        )
    )

    candidates = list(db['sector_daily'].find(
        {
            'trade_date': trade_date,
            'stock_code': {'$in': list(enabled_sector_codes)},
            'chg_pct': {'$gt': 2},
            'ma10': {'$gt': 0}, 'ma20': {'$gt': 0},
            'rps_10': {'$gt': 85}, 'rps_50': {'$lt': 70},
        },
        {'_id': 0, 'stock_code': 1, 'ma10': 1, 'ma20': 1, 'rps_10': 1, 'rps_20': 1, 'rps_50': 1,
         'rps_120': 1, 'rps_250': 1, 'chg_pct': 1}
    ))
    candidates = [c for c in candidates if c['ma10'] > c['ma20']]

    if not candidates:
        return {'success': True, 'trade_date': trade_date, 'sectors': []}

    sector_map = {}
    for s in db['sector_basics'].find(
        {'is_disable': {'$ne': True}},
        {'_id': 0, 'code': 1, 'name': 1, 'stock_codes': 1}
    ):
        sector_map[s['code']] = s

    list_date_map = {}
    for b in db['stock_basics'].find(
        {'is_disable': {'$ne': True}}, {'_id': 0, 'stock_code': 1, 'list_date': 1}
    ):
        ld = b.get('list_date')
        if ld:
            list_date_map[b['stock_code']] = str(ld)

    liutong_map = {}
    for b in db['stock_basics'].find(
        {'is_disable': {'$ne': True}, 'liutongguben': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'liutongguben': 1}
    ):
        liutong_map[b['stock_code']] = b.get('liutongguben', 0)

    # ⚠ 必须带 $lte 上限：只缺 $gte 时，算 2015 年的日期会把 2015→今天 的全部交易日都取出来，
    #   下面的 $in 随之拉 1100 万条文档（实测 289 秒/天，是历史预计算的最后一个瓶颈）。
    #   后续只用到 trade_date 及更早的行情（近 20 日窗口），所以截到 trade_date 完全等价。
    all_dates = sorted(db['stock_daily'].distinct('trade_date', {
        'trade_date': {
            '$gte': (_dt.strptime(trade_date, '%Y%m%d') - timedelta(days=60)).strftime('%Y%m%d'),
            '$lte': trade_date,
        }
    }))

    cursor = db['stock_daily'].find(
        {'trade_date': {'$in': all_dates}, 'close': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'close': 1}
    )
    stock_data = {}
    for d in cursor:
        stock_data.setdefault(d['stock_code'], {})[d['trade_date']] = d['close']

    recent_dates = sorted(db['sector_daily'].distinct('trade_date', {'trade_date': {'$lte': trade_date}}), reverse=True)[:5]
    last3_dates = recent_dates[:3]

    results = []
    for c in candidates:
        code = c['stock_code']
        info = sector_map.get(code, {})
        name = info.get('name', code)

        stocks = info.get('stock_codes', [])
        total = len(stocks)
        if total < 5:
            continue

        daily_nets = []
        daily_pcts = []
        latest_new_high_codes = []
        for date in recent_dates:
            nh, nl = 0, 0
            for s in stocks:
                dm = stock_data.get(s, {})
                close = dm.get(date)
                if close is None:
                    continue
                hist = sorted([d for d in dm if d < date])[-20:]
                if len(hist) < 10:
                    continue
                mx = max(dm[d] for d in hist)
                mn = min(dm[d] for d in hist)
                if close >= mx:
                    nh += 1
                    if date == recent_dates[0]:
                        latest_new_high_codes.append(s)
                elif close <= mn:
                    nl += 1
            daily_nets.append(nh - nl)
            pct = round(nh / total * 100, 1) if total > 0 else 0
            daily_pcts.append(pct)

        last3_pcts = daily_pcts[:3]
        has15 = any(p >= 15 for p in last3_pcts)
        if not has15:
            continue

        days_above_minus10 = sum(1 for n in daily_nets if n > -10)
        if days_above_minus10 < 4:
            continue

        stock_daily_docs = list(db['stock_daily'].find(
            {'stock_code': {'$in': stocks}, 'trade_date': trade_date, 'close': {'$gt': 0}},
            {'_id': 0, 'stock_code': 1, 'close': 1, 'amount': 1, 'chg_50d': 1, 'chg_pct': 1}
        ))
        name_map = {}
        for s_doc in db['stock_basics'].find({'stock_code': {'$in': stocks}}, {'_id': 0, 'stock_code': 1, 'stock_name': 1}):
            name_map[s_doc['stock_code']] = s_doc.get('stock_name', s_doc['stock_code'])

        all_stocks = []
        for s_doc in stock_daily_docs:
            s_doc['name'] = name_map.get(s_doc['stock_code'], s_doc['stock_code'])
            s_doc['pct_chg'] = s_doc.get('chg_pct', 0) or 0
            s_doc['amount'] = s_doc.get('amount', 0) or 0
            all_stocks.append(s_doc)

        for s in all_stocks:
            liutong = liutong_map.get(s.get('stock_code'), 0)
            close = s.get('close', 0) or 0
            s['_float_mv'] = liutong * close / 1e8 if liutong and close else 0

        roles = build_cluster_roles(all_stocks)
        pioneer = roles['pioneer']
        main_force = roles['main_force']
        followers = roles['followers']

        # 结构化"符合条件近新高"个股列表（与新高强力板块 stocks 同构，供前端弹窗展示）
        new_high_code_set = set(latest_new_high_codes)
        # 真实只数直接用列表长度，不再用四舍五入后的 pct 反算（旧写法会 ±1 误差，
        # 甚至出现「count=1 但 stocks 为空」这种自相矛盾的组合）
        nh_count = len(new_high_code_set)
        latest_nh_pct = round(nh_count / total * 100, 1) if total > 0 else 0.0
        stocks_field = [
            {
                'code': s['stock_code'],
                'name': s.get('name', s['stock_code']),
                'close': s.get('close', 0),
                'pct_chg': s.get('pct_chg', 0) or 0,
                'chg_pct': s.get('chg_pct', 0) or 0,
                'chg_50d': s.get('chg_50d', 0) or 0,
                'amount': s.get('amount', 0) or 0,
            }
            for s in all_stocks if s['stock_code'] in new_high_code_set
        ]

        results.append({
            'name': name,
            'code': code,
            'count': nh_count,
            'component_count': total,
            'pct': latest_nh_pct,
            'pct_basis': 'in_sector',
            'chg_pct': round(c.get('chg_pct', 0) or 0, 2),
            'ma10': round(c['ma10'], 2),
            'ma20': round(c['ma20'], 2),
            'rps_10': c['rps_10'],
            'rps_20': c.get('rps_20'),
            'rps_50': c['rps_50'],
            'rps_120': c.get('rps_120'),
            'rps_250': c.get('rps_250'),
            'full_score': is_full_score_rps(
                c.get('rps_10'), c.get('rps_20'), c.get('rps_50'),
                c.get('rps_120'), c.get('rps_250')),
            'daily_nets': daily_nets,
            'daily_pcts': daily_pcts,
            'pioneer': pioneer,
            'main_force': main_force,
            'followers': followers,
            'stocks': stocks_field,
        })

    # 排序键带 code 兜底，避免同分时随 Mongo 返回顺序抖动
    results.sort(key=lambda x: (-x['rps_10'], -(x.get('rps_20') or 0), -x['pct'], x['code']))
    results = results[:5]

    return {'success': True, 'trade_date': trade_date, 'sectors': results}


def analyze_active_sectors(trade_date: str) -> Dict[str, Any]:
    """
    异动活跃板块筛选（V2）

    条件（严苛保留，不降门槛）：
    1. 板块内流通市值>200亿 且 当日涨幅>5% 的个股 >= 10 只（记为 total）
    2. 其中 RPS10+RPS20+RPS50>250 的个股占比 > 30%（记为 count / pct）
    3. 板块自身 RPS10+RPS20+RPS50 <= 250（板块中期趋势未过热）
    4. 板块当日涨幅 > 2%

    字段口径：count/strong_count = 满足强势阈值(RPS和>250)的核心异动股只数，
    total = 满足基础条件(市值>200亿且涨幅>5%)的个股总数，stocks 只含核心异动股。
    """
    db = get_db()

    enabled_sector_codes = set(
        doc['code'] for doc in db['sector_basics'].find(
            {'$or': [{'is_disable': {'$ne': True}}, {'is_disable': {'$exists': False}}]},
            {'_id': 0, 'code': 1}
        )
    )

    sector_map = {}
    for s in db['sector_basics'].find(
        {'$or': [{'is_disable': {'$ne': True}}, {'is_disable': {'$exists': False}}]},
        {'_id': 0, 'code': 1, 'name': 1, 'stock_codes': 1}
    ):
        sector_map[s['code']] = s

    stock_name_map = {}
    for b in db['stock_basics'].find(
        {'$or': [{'is_disable': {'$ne': True}}, {'is_disable': {'$exists': False}}]},
        {'_id': 0, 'stock_code': 1, 'stock_name': 1}
    ):
        stock_name_map[b['stock_code']] = b.get('stock_name', b['stock_code'])

    liutong_map = {}
    for b in db['stock_basics'].find(
        {'$or': [{'is_disable': {'$ne': True}}, {'is_disable': {'$exists': False}}], 'liutongguben': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'liutongguben': 1}
    ):
        liutong_map[b['stock_code']] = b['liutongguben']

    today_stocks = {d['stock_code']: d for d in db['stock_daily'].find(
        {'trade_date': trade_date, 'close': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'close': 1, 'chg_pct': 1, 'chg_50d': 1, 'amount': 1,
         'rps_10': 1, 'rps_20': 1, 'rps_50': 1}
    )}

    sector_daily_map = {}
    for doc in db['sector_daily'].find(
        {'trade_date': trade_date, 'stock_code': {'$in': list(enabled_sector_codes)}},
        {'_id': 0, 'stock_code': 1, 'chg_pct': 1, 'rps_10': 1, 'rps_20': 1, 'rps_50': 1,
         'rps_120': 1, 'rps_250': 1}
    ):
        sector_daily_map[doc['stock_code']] = doc

    if not today_stocks:
        return {'success': True, 'trade_date': trade_date, 'sectors': []}

    results = []
    for code in enabled_sector_codes:
        info = sector_map.get(code)
        if not info:
            continue
        sd = sector_daily_map.get(code)
        if not sd:
            continue

        sector_chg = sd.get('chg_pct', 0) or 0
        sector_rps_sum = (sd.get('rps_10', 0) or 0) + (sd.get('rps_20', 0) or 0) + (sd.get('rps_50', 0) or 0)
        # 板块级前置条件：RPS 和 <= 250 且 当日涨幅 > 2%
        if sector_rps_sum > 250 or sector_chg <= 2:
            continue

        name = info.get('name', code)
        stocks = info.get('stock_codes', [])
        if len(stocks) < 10:
            continue

        # 市值>200亿 且 涨幅>5% 的个股
        cond_stocks = []
        for s_code in stocks:
            d = today_stocks.get(s_code)
            if not d:
                continue
            liutong = liutong_map.get(s_code, 0)
            if liutong <= 0:
                continue
            close = d.get('close', 0) or 0
            if close <= 0:
                continue
            float_mv = liutong * close / 1e8
            chg = d.get('chg_pct', 0) or 0
            if float_mv <= 200 or chg <= 5:
                continue
            rps_sum = (d.get('rps_10', 0) or 0) + (d.get('rps_20', 0) or 0) + (d.get('rps_50', 0) or 0)
            cond_stocks.append({
                'stock_code': s_code,
                'name': stock_name_map.get(s_code, s_code),
                'close': close,
                'amount': d.get('amount', 0) or 0,
                'chg_pct': chg,
                'chg_50d': d.get('chg_50d', 0) or 0,
                'float_mv': float_mv,
                'rps_sum': rps_sum,
            })

        if len(cond_stocks) < 10:
            continue

        # RPS和>250 的个股占比 > 30%
        strong_stocks = [s for s in cond_stocks if s['rps_sum'] > 250]
        strong_pct = len(strong_stocks) / len(cond_stocks) * 100
        if strong_pct <= 30:
            continue

        roles = build_cluster_roles(cond_stocks)
        pioneer = roles['pioneer']
        main_force = roles['main_force']
        followers = roles['followers']

        avg_chg = sum(s['chg_pct'] for s in cond_stocks) / len(cond_stocks) if cond_stocks else 0

        stocks_field = [
            {
                'code': s['stock_code'],
                'name': s['name'],
                'close': s['close'],
                'pct_chg': s['chg_pct'],
                'chg_pct': s['chg_pct'],
                'chg_50d': s['chg_50d'],
                'amount': s['amount'],
            }
            for s in strong_stocks
        ]

        results.append({
            'name': name,
            'code': code,
            'count': len(strong_stocks),
            'total': len(cond_stocks),
            'strong_count': len(strong_stocks),
            'pct': round(strong_pct, 1),
            'pct_basis': 'strong_of_cond',
            'chg_pct': round(sector_chg, 2),
            'sector_chg_pct': round(sector_chg, 2),
            'avg_stock_chg_pct': round(avg_chg, 2),
            'rps_10': sd.get('rps_10'),
            'rps_20': sd.get('rps_20'),
            'rps_50': sd.get('rps_50'),
            'rps_120': sd.get('rps_120'),
            'rps_250': sd.get('rps_250'),
            'full_score': is_full_score_rps(
                sd.get('rps_10'), sd.get('rps_20'), sd.get('rps_50'),
                sd.get('rps_120'), sd.get('rps_250')),
            'pioneer': pioneer,
            'main_force': main_force,
            'followers': followers,
            'stocks': stocks_field,
        })

    # 排序键带 code 兜底，避免同分时随 Mongo 返回顺序抖动
    results.sort(key=lambda x: (-x['pct'], -x['count'], x['code']))
    results = results[:5]

    return {'success': True, 'trade_date': trade_date, 'sectors': results}
