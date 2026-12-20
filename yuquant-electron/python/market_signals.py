#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/market_signals.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""
市场信号分析服务
提供指数概览、MA50广度、强势股、新高信号等分析逻辑
从 api/market_review.py 迁移而来
"""
import logging
from collections import defaultdict, Counter
from typing import Dict, Any, List, Optional

from calendar_db import get_db
from market_data_service import get_latest_trade_date, _build_stock_industry_map
from index_trend import classify_market_difficulty
from watchlist_alert import get_index_tdx_status

logger = logging.getLogger(__name__)


VOLUME_MA_WINDOW = 50   # 辅助参考口径：50 日均量（用户 m14101）

# 量能分档：**以「较昨日」的环比变化为主**（用户 m14051：「量能肯定跟昨天比较呀」）。
# 阈值按近 250 个交易日上证/深综的环比分布定：|变化|<8% 占 56~61%、8~20% 占 36%、
# 20~50% 占 3~6%、>50% 极罕见。两侧对称，措辞也对称（小幅放量 / 小幅缩量）。
VOLUME_SURGE_CHG = 40.0           # ≥+40%  巨量
VOLUME_OBVIOUS_CHG = 20.0         # +20~40% 明显放量
VOLUME_MILD_CHG = 8.0             # +8~20%  小幅放量
# >-8% 持平；-8~-20% 小幅缩量；-20~-40% 明显缩量；<-40% 地量（同一阈值镜像）
# 20 日均量只作辅助参考：昨日数据缺失时用它兜底分档
VOLUME_HEAVY_RATIO = 1.5
VOLUME_OBVIOUS_RATIO = 1.2
VOLUME_MILD_RATIO = 1.05
VOLUME_FLAT_RATIO = 0.95
VOLUME_MILD_SHRINK_RATIO = 0.8
VOLUME_OBVIOUS_SHRINK_RATIO = 0.6
# A股收盘时间：15:00（北京时间）；盘中打开页面时当日成交量还没走完
MARKET_CLOSE_HOUR = 15


def format_volume_hand(value) -> str:
    """成交量（手）→ 人读文本"""
    try:
        n = float(value or 0)
    except (TypeError, ValueError):
        return '-'
    if n >= 1e8:
        return f'{n / 1e8:.2f} 亿手'
    if n >= 1e4:
        return f'{n / 1e4:.0f} 万手'
    return f'{n:.0f} 手' if n > 0 else '-'


def is_intraday_snapshot(trade_date: str) -> bool:
    """trade_date 是不是「今天且还没到收盘」——此时成交量只有半天"""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone(timedelta(hours=8)))
    return str(trade_date) == now.strftime('%Y%m%d') and now.hour < MARKET_CLOSE_HOUR


def build_volume_summary(volume, prev_volume, ma_volume,
                         intraday: bool = False) -> Dict[str, Any]:
    """成交量对比：主看较昨日的环比，辅助看 50 日均量，给出一句话点评。

    指数成交量的语义是「手」（1 手 = 100 股），只做相对比较，单位不影响结论。

    intraday=True 时（交易日盘中，当日成交量还没走完）不做分档：半天量必然偏小，
    按均量比会被判成「明显缩量/地量」，属于错误的描述。
    """
    try:
        v = float(volume) if volume is not None else 0.0
    except (TypeError, ValueError):
        v = 0.0
    try:
        prev = float(prev_volume) if prev_volume is not None else 0.0
    except (TypeError, ValueError):
        prev = 0.0
    try:
        ma50v = float(ma_volume) if ma_volume is not None else 0.0
    except (TypeError, ValueError):
        ma50v = 0.0

    chg_pct = round((v - prev) / prev * 100, 1) if prev > 0 and v > 0 else None
    ratio = round(v / ma50v, 2) if ma50v > 0 and v > 0 else None

    if v <= 0:
        return {'volume': 0, 'volume_chg_pct': None, 'volume_ma50': round(ma50v, 0) if ma50v else None,
                'volume_ratio_50d': None, 'volume_comment': '无成交量数据',
                'volume_label': '无数据', 'volume_text': '无成交量数据', 'volume_tone': 'flat'}

    if intraday:
        # 当日还没收盘：量只走了一半，任何分档都是错的，直接说明
        return {'volume': v, 'volume_chg_pct': None,
                'volume_ma50': round(ma50v, 0) if ma50v else None,
                'volume_ratio_50d': None, 'volume_comment': '盘中成交量未走完，不做对比',
                'volume_label': '盘中',
                'volume_text': f'盘中 {format_volume_hand(v)}（未收盘，不做对比）',
                'volume_tone': 'flat'}

    # 分档：主口径 = 较昨日的环比变化（量能本来就是「今天比昨天多还是少」）
    phrase, tone = '', 'flat'
    if chg_pct is not None:
        # 按「变化幅度」分档，放量与缩量共用同一套刻度（必然对称）
        mag = abs(chg_pct)
        sign = '放量' if chg_pct >= 0 else '缩量'
        if mag < VOLUME_MILD_CHG:
            phrase, tone = '量能持平', 'flat'
        elif mag < VOLUME_OBVIOUS_CHG:
            phrase, tone = f'小幅{sign}', 'up' if chg_pct >= 0 else 'down'
        elif mag < VOLUME_SURGE_CHG:
            phrase, tone = f'明显{sign}', 'up' if chg_pct >= 0 else 'down'
        elif chg_pct >= 0:
            phrase, tone = '巨量', 'up'
        else:
            phrase, tone = '地量', 'down'
    elif ratio is not None:
        # 昨日成交量缺失（新股/停牌后首日）→ 退回「相对 50 日均量」判档
        if ratio >= VOLUME_HEAVY_RATIO:
            phrase, tone = '巨量', 'up'
        elif ratio >= VOLUME_OBVIOUS_RATIO:
            phrase, tone = '明显放量', 'up'
        elif ratio >= VOLUME_MILD_RATIO:
            phrase, tone = '小幅放量', 'up'
        elif ratio > VOLUME_FLAT_RATIO:
            phrase, tone = '量能持平', 'flat'
        elif ratio >= VOLUME_MILD_SHRINK_RATIO:
            phrase, tone = '小幅缩量', 'down'
        elif ratio >= VOLUME_OBVIOUS_SHRINK_RATIO:
            phrase, tone = '明显缩量', 'down'
        else:
            phrase, tone = '地量', 'down'
    else:
        phrase, tone = '量能数据不足', 'flat'

    if chg_pct is not None:
        text = f'{phrase} {chg_pct:+.0f}%'
        if ratio is not None:
            text += f'，50日均量 {ratio:.2f}×'
    elif ratio is not None:
        text = f'{phrase} {ratio:.2f}×'
    else:
        text = phrase

    return {
        'volume': v,
        'volume_chg_pct': chg_pct,
        'volume_ma50': round(ma50v, 0) if ma50v else None,
        'volume_ratio_50d': ratio,
        # volume_label：页面上只显示这一句结论（不带数字）
        'volume_label': phrase,
        'volume_comment': text[len(phrase):],
        'volume_text': text,
        'volume_tone': tone,
    }


# 实体小于这个比例就当没有（0.15% 约等于分时噪音）
CANDLE_FLAT_PCT = 0.15
# 影线要长到这个比例才值得写进点评
CANDLE_SHADOW_PCT = 1.5


def build_candle_info(open_price, high, low, close, prev_close) -> Dict[str, Any]:
    """K 线形态：把「涨跌幅」「实体」「上下影线」拆成三件事。

    涨跌幅以昨收为基准，说明今天整体赚不赚钱；
    实体以开盘为基准，说明开盘之后资金是继续推还是往外砸；
    上下影线说明实体之外最高/最低打到哪。

    为什么必须拆：只用 (high - close) / prev_close 算「上影线」，会把
    「阴线实体回吐」也算成上影线。20241008 上证开盘即最高（O==H，上影线为 0），
    收盘 3489.78 低于开盘 3674.4，实体回吐 -5.53%，却被描述成「冲高回落 5.53%」，
    页面和 AI 都看不到「收绿柱」这件事。

    三者都以昨收为分母，可以直接相加比较。
    """
    try:
        pc = float(prev_close or 0)
        o = float(open_price or 0)
        h = float(high or 0)
        l = float(low or 0)
        c = float(close or 0)
    except (TypeError, ValueError):
        return {}

    if pc <= 0 or h <= 0 or l <= 0 or c <= 0:
        return {}
    if o <= 0:  # 缺开盘价时退化成一条只有收盘的线，不判形态
        o = c

    def _pct(v: float) -> float:
        return round(v / pc * 100, 2)

    body = c - o
    body_pct = _pct(body)
    upper_pct = _pct(max(0.0, h - max(o, c)))
    lower_pct = _pct(max(0.0, min(o, c) - l))
    gap_pct = _pct(o - pc)

    if abs(body_pct) < CANDLE_FLAT_PCT:
        shape = '十字星'
    else:
        shape = '阳线' if body > 0 else '阴线'

    return {
        'shape': shape,
        'body_pct': body_pct,
        'upper_shadow_pct': upper_pct,
        'lower_shadow_pct': lower_pct,
        'gap_pct': gap_pct,
        'open_pct': gap_pct,  # 兼容按「开盘涨跌幅」取名的地方
    }


def format_candle_text(candle: Dict[str, Any], pct_chg: float = 0.0) -> str:
    """把 K 线形态写成一句话，例如「高开低走收阴（实体-5.53%，下影3.52%）」。

    和涨跌幅方向冲突时（大涨但收阴、下跌但收阳）必须显式写「但」，
    否则「大涨」会把「收绿柱」盖住——这正是 20241008 漏掉的信息。
    """
    if not candle:
        return ''
    shape = candle.get('shape')
    body = float(candle.get('body_pct') or 0)
    upper = float(candle.get('upper_shadow_pct') or 0)
    lower = float(candle.get('lower_shadow_pct') or 0)
    gap = float(candle.get('gap_pct') or 0)

    if shape == '阴线':
        if gap >= 1.0:
            head = '高开低走收阴'
        elif gap <= -1.0:
            head = '低开走弱收阴'
        elif upper >= CANDLE_SHADOW_PCT:
            head = '冲高回落收阴'
        else:
            head = '收阴'
    elif shape == '阳线':
        if gap <= -1.0:
            head = '低开高走收阳'
        elif lower >= CANDLE_SHADOW_PCT:
            head = '下探回升收阳'
        else:
            head = '收阳'
    else:
        head = '十字星'

    bits = []
    if abs(body) >= 0.5:
        bits.append(f'实体{body:+.2f}%')
    if upper >= CANDLE_SHADOW_PCT:
        bits.append(f'上影{upper:.2f}%')
    if lower >= CANDLE_SHADOW_PCT:
        bits.append(f'下影{lower:.2f}%')
    if not bits:
        # 实体和影线都很小（平盘/十字星），没有值得说的形态，别硬写「收阴」
        return ''

    detail = f'（{"，".join(bits)}）'
    # 涨跌幅方向与 K 线颜色相反：必须点破，否则「大涨」掩盖「收绿柱」
    conflict = (float(pct_chg or 0) > 0 and shape == '阴线') or (float(pct_chg or 0) < 0 and shape == '阳线')
    return ('但' if conflict else '') + head + detail


RHYTHM_DAYS = 25


def build_recent_rhythm(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """近期节奏：连涨/连跌天数、近5日累计涨幅、距20日最高。

    单日涨跌幅看不出「已经涨了多久、离高点多远」，而这两件事决定了
    「大涨」到底是趋势中段还是情绪顶部。rows 需按 trade_date 倒序。

    20241008：连涨 6 日、近5日累计 +22.8%、当日高开 +10.13% 收阴 → 顶部特征。
    """
    if not rows or len(rows) < 2:
        return {}
    ordered = list(reversed(rows[:RHYTHM_DAYS]))
    closes = [float(r['close']) for r in ordered if r.get('close')]
    if len(closes) < 2 or closes[-2] <= 0:
        return {}

    chg = [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
    up = chg[-1] > 0
    streak = 0
    for c in reversed(chg):
        if (c > 0) == up:
            streak += 1
        else:
            break

    rhythm = {'streak': streak, 'streak_up': up}
    if len(closes) >= 6 and closes[-6] > 0:
        rhythm['cum5_pct'] = round((closes[-1] / closes[-6] - 1) * 100, 2)
    highs = [float(r['high']) for r in ordered[-21:] if r.get('high')]
    if highs and max(highs) > 0:
        rhythm['from_peak20_pct'] = round((closes[-1] / max(highs) - 1) * 100, 2)
    return rhythm


def generate_market_overview(latest_date: Optional[str] = None) -> Dict[str, Any]:
    """
    生成主要大盘指数涨跌幅 + 核心结论
    返回结构化 JSON 供前端渲染
    """
    import pandas as pd
    db = get_db()

    # 从 index_basics 读取启用的指数（排除禁用的）
    try:
        index_cursor = db['index_basics'].find(
            {'is_disable': {'$ne': True}},
            {'_id': 0, 'code': 1, 'name': 1}
        )
    except Exception:
        index_cursor = db['index_basics'].find({}, {'_id': 0, 'code': 1, 'name': 1})
    index_config = list(index_cursor)

    if not index_config:
        return {'success': False, 'message': '无指数配置'}

    # 获取交易日（使用共用方法）
    if not latest_date:
        latest_date = get_latest_trade_date(db)
    if not latest_date:
        return {'success': False, 'message': '无交易数据'}

    # 获取最新两个交易日
    dates = sorted(db['index_daily'].distinct('trade_date'), reverse=True)
    if len(dates) < 2:
        return {'success': False, 'message': '交易日数据不足'}

    if latest_date:
        today = latest_date
        yesterday_candidates = [d for d in dates if d < today]
        yesterday = yesterday_candidates[0] if yesterday_candidates else today
    else:
        today, yesterday = dates[0], dates[1]

    # 批量拉取指数数据
    index_codes = [c['code'] for c in index_config]
    cursor = db['index_daily'].find(
        {'stock_code': {'$in': index_codes}, 'trade_date': today},
        {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'open': 1, 'high': 1, 'low': 1, 'close': 1,
         'volume': 1, 'chg_pct': 1, 'ma20': 1, 'ma50': 1, 'ma200': 1}
    )
    rows = list(cursor)
    if not rows:
        return {'success': False, 'message': '无指数数据'}

    df = pd.DataFrame(rows)
    if df.empty:
        return {'success': False, 'message': '无有效指数数据'}

    # 合并配置名称
    config_map = {c['code']: c for c in index_config}
    df['code'] = df['stock_code']
    df['name'] = df['stock_code'].map(lambda c: config_map.get(c, {}).get('name', c))
    df['code_display'] = df['stock_code'].map(lambda c: config_map.get(c, {}).get('tdx_code', c))

    # 计算涨跌幅：优先用 chg_pct，缺失时从前一交易日 close 计算
    if 'chg_pct' in df.columns and df['chg_pct'].notna().any():
        df['pct_chg'] = df['chg_pct'].fillna(0)
    else:
        prev_close_map = {}
        for code in index_codes:
            prev_doc = db['index_daily'].find_one(
                {'stock_code': code, 'trade_date': {'$lt': today}},
                {'_id': 0, 'close': 1},
                sort=[('trade_date', -1)]
            )
            prev_close_map[code] = prev_doc['close'] if prev_doc and prev_doc.get('close') else 0
        df['pct_chg'] = df.apply(
            lambda r: round((r['close'] - prev_close_map.get(r['stock_code'], 0)) / prev_close_map.get(r['stock_code'], 1) * 100, 2)
            if prev_close_map.get(r['stock_code'], 0) > 0 else 0, axis=1
        )

    # 过滤掉无效数据
    df = df.dropna(subset=['close']).reset_index(drop=True)
    if df.empty:
        return {'success': False, 'message': '无有效指数数据'}

    # 排序（按涨跌幅降序）
    pivot = df.sort_values('pct_chg', ascending=False).reset_index(drop=True)

    # 查询各指数前一交易日收盘价（用于计算盘中最大涨幅/跌幅）
    prev_close_map = {}
    for code in index_codes:
        prev_doc = db['index_daily'].find_one(
            {'stock_code': code, 'trade_date': {'$lt': today}},
            {'_id': 0, 'close': 1},
            sort=[('trade_date', -1)]
        )
        prev_close_map[code] = prev_doc['close'] if prev_doc and prev_doc.get('close') else 0

    # 量能：与昨日、与近 20 个交易日（不含今日）均量对比
    volume_map = {}
    try:
        vol_docs = list(db['index_daily'].find(
            {'stock_code': {'$in': index_codes}, 'trade_date': {'$lte': today}},
            {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'volume': 1}
        ).sort([('stock_code', 1), ('trade_date', -1)]))
        grouped = {}
        for d in vol_docs:
            grouped.setdefault(d['stock_code'], []).append(d)
        for code, docs in grouped.items():
            prev_vol = docs[1]['volume'] if len(docs) > 1 else None
            history = [float(x['volume']) for x in docs[1:1 + VOLUME_MA_WINDOW]
                       if x.get('volume') is not None]
            ma20_vol = sum(history) / len(history) if history else None
            volume_map[code] = (prev_vol, ma20_vol)
    except Exception as e:  # 量能只是辅助信息，取不到不影响主表
        logger.warning(f'[量能] 读取指数成交量失败: {e}')

    # 近期节奏：连涨天数 / 近5日累计 / 距20日最高（判断「大涨」是趋势中段还是情绪顶部）
    rhythm_map = {}
    try:
        hist_docs = list(db['index_daily'].find(
            {'stock_code': {'$in': index_codes}, 'trade_date': {'$lte': today}},
            {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'close': 1, 'high': 1}
        ).sort([('stock_code', 1), ('trade_date', -1)]))
        grouped_hist = {}
        for d in hist_docs:
            grouped_hist.setdefault(d['stock_code'], []).append(d)
        for code, docs in grouped_hist.items():
            rhythm_map[code] = build_recent_rhythm(docs)
    except Exception as e:
        logger.warning(f'[节奏] 读取指数近期走势失败: {e}')

    # 自动生成点评
    # 口径：绝对涨跌幅 + 相对全场（中位数）的强弱，两者都讲才准确——
    # 平盘日里 +0.1% 也会是「第一」，只说「最强」是误导；跌 3% 但全场跌 5% 其实是抗跌。
    median_pct = float(pivot['pct_chg'].median())

    # 指数风格标签（点评里的前缀，说明它代表什么样的资金）
    INDEX_STYLE = {
        '上证指数': ('权重蓝筹', '沪市大盘蓝筹，代表权重股'),
        '沪深300': ('核心资产', '大中盘龙头，机构主要参考'),
        '中证500': ('中盘成长', '中盘股，弹性高于沪深300'),
        '科创50': ('硬科技', '科创板龙头，半导体/高端制造为主'),
        '创业板指': ('成长风格', '新能源+TMT 成长股'),
        '中证红利': ('红利防御', '高股息防守，避险时相对更强'),
        '深圳综指': ('中小盘', '深市中小市值'),
        '平均股价': ('全市场均价', '个股平均价格，反映赚钱效应'),
        '微盘股': ('微盘博弈', '小市值活跃度，投机情绪温度计'),
    }

    def _abs_phrase(pct: float) -> str:
        """绝对涨跌幅的白话描述（阈值按指数日常波动定，不按个股）"""
        if pct >= 2:
            return '大涨'
        if pct >= 1:
            return '上涨'
        if pct >= 0.3:
            return '小涨'
        if pct > -0.3:
            return '基本平盘'
        if pct > -1:
            return '小跌'
        if pct > -2:
            return '下跌'
        return '大跌'

    def _rel_phrase(pct: float, median: float, is_top: bool = False, is_bottom: bool = False):
        """相对全场的强弱：绝对值容易被个别指数带偏，相对值才说明结构分化。

        措辞要点：跌得最少不能说「领涨」，普跌里抗跌说「明显抗跌」；
        只有真的是当日第一/倒数第一才用「领涨全场 / 领跌全场」。
        """
        rel = round(pct - median, 2)
        # 全场的明确方向（中位数在 ±0.3% 以内视为平盘，「逆势」无从谈起）
        market_down = median <= -0.3
        market_up = median >= 0.3
        if rel >= 1.0:
            if pct < 0:
                return '明显抗跌', rel           # 全场下跌，它跌得最少
            return ('领涨全场' if is_top else '涨幅居前'), rel
        if rel >= 0.3:
            if pct < 0:
                return '相对抗跌', rel
            return ('逆势偏强' if market_down else '相对偏强'), rel
        if rel <= -1.0:
            if pct < 0 and is_bottom:
                return '领跌全场', rel
            if pct < 0:
                return '跌幅居前', rel
            return '明显落后', rel
        if rel <= -0.3:
            if pct < 0 and market_up:
                return '逆势偏弱', rel
            return '相对偏弱', rel
        return '', rel

    max_pct = float(pivot['pct_chg'].max())
    min_pct = float(pivot['pct_chg'].min())

    def _gen_comment(row):
        name = row['name']
        pct = float(row['pct_chg'])
        style, style_desc = INDEX_STYLE.get(name, ('', ''))

        code = row.get('stock_code', row.get('code', ''))
        prev_close = float(prev_close_map.get(code, 0) or 0)
        high = float(row.get('high', 0) or 0)
        low = float(row.get('low', 0) or 0)
        close_price = float(row.get('close', 0) or 0)

        open_price = float(row.get('open', 0) or 0)
        candle = build_candle_info(open_price, high, low, close_price, prev_close)

        # 点评只讲「涨跌幅列看不出来的东西」：风格标签 + 结构含义（相对强弱/大幅波动/长影线）
        # 常规的小涨小跌不重复播报，避免「小跌，相对偏弱，冲高回落」这种啰嗦串
        is_top = pct == max_pct
        is_bottom = pct == min_pct
        rel_text, rel = _rel_phrase(pct, median_pct, is_top=is_top, is_bottom=is_bottom)
        abs_text = _abs_phrase(pct)
        if abs_text in ('大涨', '大跌'):
            main = abs_text
        elif rel_text:
            main = rel_text
        else:
            main = abs_text

        # K 线形态是「涨跌幅列看不出来的东西」里最关键的一条：
        # 大涨但收阴（高开低走）和 大涨且收阳，后市含义完全不同
        candle_text = format_candle_text(candle, pct)
        rhythm = rhythm_map.get(code, {})

        # 点评只描述「看到了什么」：形态是事实，是不是风险/见顶交给 DeepSeek 判断
        text = f'{style}，{main}' if style else main
        if candle_text:
            text += candle_text if candle_text.startswith('但') else f'，{candle_text}'

        # 悬停详情：把判断依据摊开，避免「凭感觉」
        detail = [f'涨跌 {pct:+.2f}%', f'全场中位数 {median_pct:+.2f}%', f'相对 {rel:+.2f}pct']
        if style_desc:
            detail.append(style_desc)
        if rhythm:
            bits = []
            if rhythm.get('streak'):
                bits.append(f"{'连涨' if rhythm.get('streak_up') else '连跌'}{rhythm['streak']}日")
            if rhythm.get('cum5_pct') is not None:
                bits.append(f"近5日 {rhythm['cum5_pct']:+.2f}%")
            if rhythm.get('from_peak20_pct') is not None:
                bits.append(f"距20日最高 {rhythm['from_peak20_pct']:+.2f}%")
            if bits:
                detail.append('，'.join(bits))
        ma20 = row.get('ma20')
        ma50 = row.get('ma50')
        ma200 = row.get('ma200')
        if ma20 is not None and pd.notna(ma20) and close_price:
            pos = '站上' if close_price >= float(ma20) else '跌破'
            detail.append(f'{pos} MA20({float(ma20):.2f})')
        if ma50 is not None and pd.notna(ma50) and ma20 is not None and pd.notna(ma20):
            detail.append('MA20' + ('在' if float(ma20) >= float(ma50) else '低于') + f' MA50({float(ma50):.2f})')
        if ma200 is not None and pd.notna(ma200) and close_price:
            detail.append(('站上' if close_price >= float(ma200) else '跌破') + f' MA200({float(ma200):.2f})')

        # 颜色只跟涨跌方向走（红涨绿跌），强弱交给文字表达，避免「大跌」被染成红色
        if pct >= 0.3:
            tone = 'up'
        elif pct <= -0.3:
            tone = 'down'
        else:
            tone = 'flat'

        return {'text': text, 'detail': '；'.join(detail), 'tone': tone}

    _comments = pivot.apply(_gen_comment, axis=1)
    pivot['comment'] = [c['text'] for c in _comments]
    pivot['comment_detail'] = [c['detail'] for c in _comments]
    pivot['comment_tone'] = [c['tone'] for c in _comments]

    # 构建指数列表
    indices = []
    for _, row in pivot.iterrows():
        code = row.get('stock_code', row.get('code', ''))
        prev_close = prev_close_map.get(code, 0)
        high = float(row.get('high', 0) or 0)
        low = float(row.get('low', 0) or 0)
        open_price = float(row.get('open', 0) or 0)
        close_price = float(row.get('close', 0) or 0)

        # wick 保留旧口径（收盘到最高/最低），candle 是新口径（实体 + 上下影线）
        candle = build_candle_info(open_price, high, low, close_price, prev_close)

        wick = {'type': 'none', 'upper_pct': 0, 'lower_pct': 0}
        if prev_close and prev_close > 0 and high and low and close_price:
            upper_pct = round((high - close_price) / prev_close * 100, 2)
            lower_pct = round((close_price - low) / prev_close * 100, 2)
            wick['upper_pct'] = upper_pct
            wick['lower_pct'] = lower_pct
            is_upper = upper_pct > 3
            is_lower = lower_pct > 3
            if is_upper and is_lower:
                wick['type'] = 'both'
            elif is_upper:
                wick['type'] = 'upper'
            elif is_lower:
                wick['type'] = 'lower'

        # 均线（指数均线由 index_trend.compute_index_ma 随同步写入）
        ma20 = float(row['ma20']) if pd.notna(row.get('ma20')) else None
        ma50 = float(row['ma50']) if pd.notna(row.get('ma50')) else None
        ma200 = float(row['ma200']) if pd.notna(row.get('ma200')) else None

        indices.append({
            'code': code,
            'name': row['name'],
            'open': open_price,
            'high': high,
            'low': low,
            'close': close_price,
            'prev_close': round(prev_close, 2) if prev_close else 0,
            'pct_chg': float(row['pct_chg']),
            'ma20': ma20,
            'ma50': ma50,
            'ma200': ma200,
            # 市场难度：P / MA50 / MA200 的多空排列（规则见 index_trend.py）
            'market_difficulty': classify_market_difficulty(close_price, ma50, ma200),
            'wick': wick,
            # 实体 + 上下影线（阴线/阳线/十字星），AI 与前端都用它，别再靠 wick 猜
            'candle': candle,
            # 页面染色口径：按 K 线阴阳（不看涨跌幅）。阴线绿、阳线红、十字星灰。
            # 「大涨但高开低走收阴」应该是绿字，与 K 线图上的绿柱一致。
            'candle_tone': {'阳线': 'up', '阴线': 'down'}.get(candle.get('shape'), 'flat'),
            'comment': row['comment'],
            'comment_detail': row.get('comment_detail', ''),
            'comment_tone': row.get('comment_tone', 'flat'),
            # 近期节奏（连涨天数 / 近5日累计 / 距20日最高）是事实，喂给 AI 让它自己判断
            'rhythm': rhythm_map.get(code, {}),
            'volume_summary': build_volume_summary(
                row.get('volume'),
                *volume_map.get(code, (None, None)),
                intraday=is_intraday_snapshot(today),
            ),
            'tdx_status': get_index_tdx_status(code, today),
        })

    # 获取指数PE_TTM（按日期从 index_pe_daily 读取，回退到 index_basics）
    try:
        from factors_service import get_pe_ttm_by_date
        for idx in indices:
            code = idx.get('code', '')
            pe = get_pe_ttm_by_date(code, today)
            if pe is not None:
                idx['pe_ttm'] = pe
            else:
                doc = db['index_basics'].find_one(
                    {'code': code, 'pe_ttm': {'$exists': True, '$ne': None}},
                    {'_id': 0, 'pe_ttm': 1}
                )
                if doc:
                    idx['pe_ttm'] = round(float(doc['pe_ttm']), 2)
    except Exception as e:
        logger.warning(f"[PE] 读取指数PE失败: {e}")

    # NLP 核心结论
    leader = pivot.iloc[0]
    laggard = pivot.iloc[-1]

    kc50 = pivot[pivot['name'].str.contains('科创', na=False)]
    kc50_pct = float(kc50.iloc[0]['pct_chg']) if not kc50.empty else 0

    cyb = pivot[pivot['name'].str.contains('创业板', na=False)]
    cyb_pct = float(cyb.iloc[0]['pct_chg']) if not cyb.empty else 0

    sh_idx = pivot[pivot['code'] == '000001']
    sh_pct = float(sh_idx.iloc[0]['pct_chg']) if not sh_idx.empty else 0

    tech_strong = kc50_pct > 1.0 or cyb_pct > 1.0
    old_money_strong = sh_pct > 1.0
    all_up = all(pivot['pct_chg'] > 0)
    all_down = all(pivot['pct_chg'] < 0)

    if tech_strong and not old_money_strong:
        if kc50_pct > cyb_pct:
            style = '国产科技主导'
            detail = f'科创50涨{kc50_pct}%领涨，国产科技线受资金追捧'
        else:
            style = '海外链领涨'
            detail = f'创业板涨{cyb_pct}%领涨，海外市场映射效应明显'
    elif old_money_strong and not tech_strong:
        style = '价值回归'
        detail = f'上证指数涨{sh_pct}%，消费金融等老登股发力'
    elif all_up:
        style = '全面做多'
        detail = '全线上涨，市场做多情绪高涨'
    elif all_down:
        style = '全面承压'
        detail = '全线下跌，市场避险情绪升温'
    elif leader['pct_chg'] > 0.5 and laggard['pct_chg'] < -0.5:
        style = '结构分化'
        detail = f'{leader["name"]}领涨，但{laggard["name"]}明显拖累'
    else:
        style = '窄幅震荡'
        detail = '市场等待方向选择'

    conclusion = f"【{style}】{detail}。"
    conclusion += f"涨幅居前：{leader['name']}（+{leader['pct_chg']}%），"
    conclusion += f"表现最弱：{laggard['name']}（{laggard['pct_chg']:+.1f}%）"

    if kc50_pct > 2.0:
        conclusion += f"。科创50暴涨{kc50_pct}%，国产替代主线持续强势"
    elif cyb_pct > 2.0:
        conclusion += f"。创业板指大涨{cyb_pct}%，成长风格占优"
    elif sh_pct < -1.0:
        conclusion += f"。上证跌{sh_pct}%，权重股集体承压"

    # 添加长影线信息到 conclusion
    wick_indices = []
    for idx in indices:
        w = idx.get('wick', {})
        name = idx.get('name', '')
        if w.get('type') == 'upper':
            wick_indices.append(f"{name}回撤{w['upper_pct']}%")
        elif w.get('type') == 'lower':
            wick_indices.append(f"{name}反弹{w['lower_pct']}%")
        elif w.get('type') == 'both':
            wick_indices.append(f"{name}回撤{w['upper_pct']}%/反弹{w['lower_pct']}%")
    if wick_indices:
        conclusion += f"。{'、'.join(wick_indices)}，关注反弹和回撤力度"

    # 按代码排序
    indices.sort(key=lambda x: x.get('code', ''))

    return {
        'success': True,
        'trade_date': today,
        'indices': indices,
        'conclusion': conclusion,
    }


def _calc_market_summary(latest_date: str) -> Dict[str, Any]:
    db = get_db()

    total_pipeline = [
        {'$match': {'trade_date': latest_date}},
        {'$group': {'_id': None, 'count': {'$sum': 1}}}
    ]
    total_result = list(db['stock_daily'].aggregate(total_pipeline))
    total_stocks = total_result[0]['count'] if total_result else 0

    if total_stocks == 0:
        return {'total_stocks': 0, 'above_ma50_count': 0, 'above_ma50_pct': 0, 'new_high_count': 0}

    ma50_pipeline = [
        {'$match': {'trade_date': latest_date, 'close': {'$gt': 0}}},
        {'$lookup': {
            'from': 'stock_daily',
            'let': {'code': '$stock_code', 'date': '$trade_date'},
            'pipeline': [
                {'$match': {
                    '$expr': {'$eq': ['$stock_code', '$$code']},
                    'trade_date': {'$lte': '$$date'}
                }},
                {'$sort': {'trade_date': -1}},
                {'$limit': 50},
                {'$group': {'_id': None, 'avg_close': {'$avg': '$close'}}}
            ],
            'as': 'ma50_data'
        }},
        {'$addFields': {
            'ma50': {'$arrayElemAt': ['$ma50_data.avg_close', 0]}
        }},
        {'$match': {
            '$expr': {'$gt': ['$close', {'$ifNull': ['$ma50', 0]}]}
        }},
        {'$group': {'_id': None, 'count': {'$sum': 1}}}
    ]
    ma50_result = list(db['stock_daily'].aggregate(ma50_pipeline))
    above_ma50_count = ma50_result[0]['count'] if ma50_result else 0
    above_ma50_pct = round(above_ma50_count / total_stocks * 100, 1) if total_stocks > 0 else 0

    return {
        'total_stocks': total_stocks,
        'above_ma50_count': above_ma50_count,
        'above_ma50_pct': above_ma50_pct,
        'new_high_count': 0
    }


def _calc_market_summary_fast(latest_date: str) -> Dict[str, Any]:
    db = get_db()

    total_result = list(db['stock_daily'].aggregate([
        {'$match': {'trade_date': latest_date}},
        {'$group': {'_id': None, 'count': {'$sum': 1}}}
    ]))
    total_stocks = total_result[0]['count'] if total_result else 0

    if total_stocks == 0:
        return {'total_stocks': 0, 'above_ma50_count': 0, 'above_ma50_pct': 0, 'new_high_count': 0,
                'above_ma50_stocks': [], 'new_high_stocks': []}

    today_docs = list(db['stock_daily'].find(
        {'trade_date': latest_date, 'close': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'close': 1, 'high': 1, 'ma50': 1, 'chg_pct': 1}
    ))
    if not today_docs:
        return {'total_stocks': total_stocks, 'above_ma50_count': 0, 'above_ma50_pct': 0, 'new_high_count': 0,
                'above_ma50_stocks': [], 'new_high_stocks': []}

    stock_codes = [d['stock_code'] for d in today_docs]
    today_map = {d['stock_code']: d for d in today_docs}

    name_cursor = db['stock_basics'].find(
        {'is_disable': {'$ne': True}},
        {'_id': 0, 'stock_code': 1, 'stock_name': 1}
    )
    name_map = {d['stock_code']: d.get('stock_name', '') for d in name_cursor}

    above_ma50_stocks = []
    for d in today_docs:
        if d.get('ma50') and d['close'] > d['ma50']:
            above_ma50_stocks.append({
                'code': d['stock_code'],
                'name': name_map.get(d['stock_code'], d['stock_code']),
                'pct_chg': d.get('chg_pct', 0) or 0,
                'close': d.get('close', 0)
            })

    from datetime import datetime as _dt, timedelta
    try:
        date_obj = _dt.strptime(latest_date, '%Y%m%d')
        hist_start = (date_obj - timedelta(days=365)).strftime('%Y%m%d')
    except Exception:
        hist_start = latest_date

    high_cursor = db['stock_daily'].aggregate([
        {'$match': {
            'stock_code': {'$in': stock_codes},
            'trade_date': {'$gte': hist_start},
            'close': {'$gt': 0}
        }},
        {'$group': {'_id': '$stock_code', 'max_close': {'$max': '$close'}}}
    ])
    high_map = {d['_id']: d['max_close'] for d in high_cursor}

    new_high_stocks = []
    for code, d in today_map.items():
        if high_map.get(code, 0) > 0 and d.get('close', 0) >= high_map[code]:
            new_high_stocks.append({
                'code': code,
                'name': name_map.get(code, code),
                'pct_chg': d.get('chg_pct', 0) or 0,
                'close': d.get('close', 0)
            })

    above_ma50_count = len(above_ma50_stocks)
    new_high_count = len(new_high_stocks)
    above_ma50_pct = round(above_ma50_count / total_stocks * 100, 1) if total_stocks > 0 else 0

    above_ma50_stocks.sort(key=lambda x: x['pct_chg'], reverse=True)
    new_high_stocks.sort(key=lambda x: x['pct_chg'], reverse=True)

    name_cursor = db['stock_basics'].find(
        {'is_disable': {'$ne': True}},
        {'_id': 0, 'stock_code': 1, 'stock_name': 1}
    )
    name_map = {d['stock_code']: d.get('stock_name', '') for d in name_cursor}

    for s in above_ma50_stocks:
        s['name'] = name_map.get(s['code'], s['code'])
    for s in new_high_stocks:
        s['name'] = name_map.get(s['code'], s['code'])

    return {
        'total_stocks': total_stocks,
        'above_ma50_count': above_ma50_count,
        'above_ma50_pct': above_ma50_pct,
        'new_high_count': new_high_count,
        'above_ma50_stocks': above_ma50_stocks,
        'new_high_stocks': new_high_stocks
    }


def _calc_strong_stocks(latest_date: str) -> List[Dict[str, Any]]:
    db = get_db()

    from datetime import datetime as _dt, timedelta
    try:
        date_obj = _dt.strptime(latest_date, '%Y%m%d')
        hist_start = (date_obj - timedelta(days=365)).strftime('%Y%m%d')
    except Exception:
        hist_start = latest_date

    today_docs = list(db['stock_daily'].find(
        {'trade_date': latest_date, 'close': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'close': 1, 'high': 1, 'chg_pct': 1}
    ))
    if not today_docs:
        return []

    stock_codes = [d['stock_code'] for d in today_docs]
    today_map = {d['stock_code']: d for d in today_docs}

    high_cursor = db['stock_daily'].aggregate([
        {'$match': {
            'stock_code': {'$in': stock_codes},
            'trade_date': {'$gte': hist_start},
            'high': {'$gt': 0}
        }},
        {'$group': {'_id': '$stock_code', 'max_high': {'$max': '$high'}}}
    ])
    high_map = {d['_id']: d['max_high'] for d in high_cursor}

    name_cursor = db['stock_basics'].find(
        {'is_disable': {'$ne': True}}, {'_id': 0, 'stock_code': 1, 'stock_name': 1}
    )
    name_map = {d['stock_code']: d.get('stock_name', '') for d in name_cursor}

    industry_map = _build_stock_industry_map()

    strong_stocks = []
    for code in stock_codes:
        today = today_map.get(code)
        if not today or today['close'] <= 0:
            continue

        hhv_high = high_map.get(code, 0)
        if hhv_high <= 0:
            continue

        ratio = today['close'] / hhv_high
        if ratio < 0.9:
            continue

        pct_chg = today.get('chg_pct', 0) or 0

        strong_stocks.append({
            'code': code,
            'name': name_map.get(code, code),
            'close': today['close'],
            'pct_chg': pct_chg,
            'ratio_250h': round(ratio * 100, 1),
            'is_touch_250h': ratio >= 0.99,
            'industry': industry_map.get(code, '其他')
        })

    strong_stocks.sort(key=lambda x: x['pct_chg'], reverse=True)
    return strong_stocks[:50]


def _calc_industry_cluster(strong_stocks: List[Dict]) -> List[Dict[str, Any]]:
    industry_map = defaultdict(list)

    for s in strong_stocks:
        ind = s.get('industry') or '其他'
        industry_map[ind].append(s['name'])

    total = len(strong_stocks) if strong_stocks else 1
    clusters = []
    for ind, stocks in sorted(industry_map.items(), key=lambda x: -len(x[1])):
        clusters.append({
            'industry': ind,
            'count': len(stocks),
            'pct': round(len(stocks) / total * 100, 1),
            'stocks': stocks[:10]
        })

    return clusters[:10]


def calc_market_signals(latest_date: Optional[str] = None) -> Dict[str, Any]:
    """
    A股运行状态量化指标
    返回: MA50广度、强势股、历史新高 + 自动解读
    使用冗余字段 ma50, chg_pct 等，无需加载历史数据
    """
    from datetime import datetime as _dt, timedelta
    import numpy as np
    db = get_db()

    if not latest_date:
        latest_date = get_latest_trade_date(db)
    if not latest_date:
        return {'success': False, 'message': '无交易数据'}

    today_docs = list(db['stock_daily'].find(
        {'trade_date': latest_date, 'close': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'close': 1, 'high': 1, 'ma50': 1, 'chg_pct': 1,
         'rps_20': 1, 'rps_50': 1, 'rps_120': 1, 'rps_250': 1}
    ))
    if not today_docs:
        return {'success': False, 'message': '今日无交易数据'}

    total_stocks = len(today_docs)

    list_date_map = {}
    basics_cursor = db['stock_basics'].find(
        {'is_disable': {'$ne': True}}, {'_id': 0, 'stock_code': 1, 'list_date': 1}
    )
    for b in basics_cursor:
        ld = b.get('list_date')
        if ld:
            list_date_map[b['stock_code']] = str(ld)

    def _days_listed(code):
        ld = list_date_map.get(code)
        if not ld or len(ld) < 8:
            return 9999
        try:
            d = _dt.strptime(ld, '%Y%m%d')
            now = _dt.strptime(latest_date, '%Y%m%d')
            return (now - d).days
        except:
            return 9999

    above_ma50_count = 0
    strong_stocks = []
    cached_market = db['market_daily'].find_one({'trade_date': latest_date}, {'_id': 0, 'new_high': 1})
    new_high_count = cached_market.get('new_high', {}).get('total_count', 0) if cached_market else 0

    name_cursor = db['stock_basics'].find(
        {'is_disable': {'$ne': True}}, {'_id': 0, 'stock_code': 1, 'stock_name': 1}
    )
    name_map = {d['stock_code']: d.get('stock_name', '') for d in name_cursor}

    for d in today_docs:
        code = d['stock_code']

        ma50 = d.get('ma50')
        if ma50 and d['close'] > ma50:
            above_ma50_count += 1

        rps20 = d.get('rps_20') or 0
        rps50 = d.get('rps_50') or 0
        rps120 = d.get('rps_120') or 0
        rps250 = d.get('rps_250') or 0
        rps_sum = rps20 + rps50 + max(rps120, rps250)
        if rps_sum > 270 and _days_listed(code) > 30:
            strong_stocks.append({
                'code': code,
                'name': name_map.get(code, code),
                'pct_chg': d.get('chg_pct', 0) or 0,
                'close': d.get('close', 0),
            })

    above_ma50_pct = round(above_ma50_count / total_stocks * 100, 1) if total_stocks > 0 else 0
    strong_stocks.sort(key=lambda x: x['pct_chg'], reverse=True)
    strong_top50 = strong_stocks[:50]

    industry_map = _build_stock_industry_map()
    top_industry = '科技成长'
    if strong_top50:
        ind_counts = Counter()
        for s in strong_top50:
            ind = industry_map.get(s['code'], '其他')
            ind_counts[ind] += 1
        if ind_counts:
            top_industry = ind_counts.most_common(1)[0][0]

    cached_market = db['market_daily'].find_one({'trade_date': latest_date}, {'_id': 0, 'new_high': 1})
    if cached_market and cached_market.get('new_high', {}).get('clusters'):
        clusters = cached_market['new_high']['clusters']
        total_new_high = cached_market['new_high'].get('total_count', 0)
    else:
        base_doc = db['base_data_daily'].find_one({'date': latest_date}, {'_id': 0, 'nh': 1, 'nl': 1})
        total_new_high = (base_doc.get('nh', 0) if base_doc else 0)
        clusters = []
    top_cluster = clusters[0] if clusters else None

    interpretation = _generate_combined_interpretation(
        above_ma50_pct=above_ma50_pct,
        new_high_count=new_high_count,
        total_stocks=total_stocks,
        top_industry=top_industry,
        total_new_high=total_new_high,
        top_cluster=top_cluster
    )

    return {
        'success': True,
        'trade_date': latest_date,
        'total_stocks': total_stocks,
        'above_ma50_pct': above_ma50_pct,
        'new_high_count': new_high_count,
        'strong_count': len(strong_top50),
        'interpretation': interpretation,
    }


def _generate_combined_interpretation(above_ma50_pct: float, new_high_count: int,
                                       total_stocks: int, top_industry: str,
                                       total_new_high: int, top_cluster: dict) -> str:
    """生成智能整合的综合分析文案"""

    if above_ma50_pct >= 70:
        market_state = "强势"
        market_desc = "市场整体强势，多头氛围浓厚"
    elif above_ma50_pct >= 50:
        market_state = "偏强"
        market_desc = "市场分歧偏强，结构性机会明显"
    elif above_ma50_pct >= 35:
        market_state = "分化"
        market_desc = "市场分化明显，资金抱团主线"
    else:
        market_state = "弱势"
        market_desc = "大盘整体弱势，仅局部个股活跃"

    has_block_effect = top_cluster and top_cluster.get('pct', 0) > 10
    block_industry = top_cluster['industry'] if top_cluster else None
    block_count = top_cluster['count'] if top_cluster else 0

    parts = []

    parts.append(f"【市场状态】{market_desc}。站上50日线占比 {above_ma50_pct}%，{new_high_count} 只个股创历史新高。")

    if has_block_effect and block_industry:
        if market_state == "弱势":
            parts.append(
                f"【板块效应】尽管大盘弱势，但 {block_industry} 等板块呈现强烈的新高个股成批涌现特征"
                f"（{block_count}只新高），呈现典型的指数冰点+个股井喷背离。"
                f"这往往是先行者现象——机构正逆势建仓领头羊板块。"
            )
        else:
            parts.append(
                f"【板块效应】{block_industry} 等板块呈现新高个股成批涌现特征"
                f"（{block_count}只新高），根据欧奈尔CANSLIM理论，"
                f"这是机构板块化建仓信号，该方向已确立为市场主线。"
            )
    elif total_new_high > 100:
        if market_state == "弱势":
            parts.append(
                f"【板块效应】大盘弱势但有 {total_new_high} 只个股创新高，"
                f"呈现指数冰点+个股井喷背离。"
                f"米内尔维尼指出这是先行者现象——机构正集中建仓 {top_industry} 等领头羊板块。"
            )
        else:
            parts.append(
                f"【板块效应】{total_new_high} 只个股创新高，局部做多动能极强。"
                f"需关注领头羊板块 {top_industry} 的持续性。"
            )
    else:
        parts.append(f"【板块效应】新高股数量较少（{total_new_high}只），暂未形成明显板块效应。")

    if market_state == "弱势" and has_block_effect:
        parts.append("【策略建议】放弃弱势股，聚焦领头羊板块中距离250日高点<10%的强势品种，等待口袋突破信号。")
    elif market_state == "强势":
        parts.append("【策略建议】市场强势，可积极参与，关注领头羊板块的回调买入机会。")
    elif market_state == "分化":
        parts.append("【策略建议】市场分化明显，聚焦领头羊板块，回避弱势板块。")
    else:
        parts.append("【策略建议】控制仓位，等待市场企稳信号，关注逆势走强的板块。")

    return '\n'.join(parts)