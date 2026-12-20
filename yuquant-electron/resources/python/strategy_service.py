"""策略服务：声明式策略注册表 + 条件求值 + 逐笔收益 / 累计曲线。

口径（2026-12-14 与用户确认）：
- 信号日收盘买入目标标的，持有 hold_days 个交易日（按标的自己的交易日历）；
- 连续信号延续：持有期内（含到期日）出现新信号，则从该新信号再续 hold_days 日，
  一条链上的每个信号都卖在链尾信号的 +hold_days 日收盘
  （例：20240130~0202 连续触发 → 四笔全部卖在 20240206）；
- 收益逐笔独立统计（每笔 = 各自买入收盘价 → 链尾卖出收盘价），累计曲线按成交顺序复利；
- 不计手续费；不存快照，实时计算（内存 TTL 缓存 300 秒，日历匹配缓存 60 秒）。
"""
import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from watchlist_alert import get_index_week_status_map
from strategy_repository import get_strategy_repo
from market_sectors import is_full_score_rps

logger = logging.getLogger(__name__)

NAME_CONFIG_KEY = 'strategy_names'
NAME_MAX_LEN = 30
DIVIDEND_INDEX_CODE = '000922'
AVG_PRICE_INDEX_CODE = '880003'
AVG_PRICE_CHG_MAX = 1.0
DROP_LOOKBACK_DAYS = 5
DROP_THRESHOLD_PCT = 5.0
_RESULT_TTL = 300.0
_MATCH_TTL = 60.0
_RESULT_CACHE: Dict[str, tuple] = {}
_MATCH_CACHE: Dict[tuple, tuple] = {}

# 声明式策略注册表：条件写死在前端页面能看到的位置，改策略只改这里
STRATEGIES: List[Dict[str, Any]] = [
    {
        'id': 'dividend_defense_159783',
        'name': '红利防守 · 满分板块 · 159783',
        'short_name': '红利防守 159783',
        'description': (
            '中证红利周线走弱（周蓝 / 周绿）、平均股价当日涨幅小于 1%，且新高强力板块出现「高股息股」'
            '或「中小银行」、其中至少一个 RPS 满分，同时 159783 近 5 日最高价到当日最低价跌幅超过 5%：'
            '当日收盘买入，持有 2 个交易日（持有期内再触发则顺延到该信号后第 2 日）。'
        ),
        'target': {'code': '159783', 'name': '科创创业50ETF华夏', 'asset_type': 'etf'},
        'hold_days': 2,
        'start_date': '20210705',
        'sector_names': ['高股息股', '中小银行'],
        'conditions': [
            {'key': 'dividend_week', 'label': '中证红利周线非红（周蓝 / 周绿）'},
            {'key': 'avg_price_chg', 'label': '平均股价当日涨幅 < 1%'},
            {'key': 'new_high_defensive', 'label': '新高强力板块出现 高股息股 / 中小银行'},
            {'key': 'defensive_full_score', 'label': '两者至少一个 RPS 满分'},
            {'key': 'target_drop5', 'label': '159783 近 5 日最高 → 当日最低 跌 > 5%'},
        ],
        'notes': '不需要平均股价下跌；不计手续费。',
    },
    {
        'id': 'ratio_rotation_159783_159207',
        'kind': 'rotation',
        'name': '创业红利比值轮动（159783 ⇄ 159207）',
        'short_name': '创业红利比值轮动',
        'description': (
            '创业红利比值（创业板指 399006 / 中证红利 000922）：比值 < 0.35 开始买入 159783（科创创业50ETF华夏），'
            '比值 ≤ 0.4 时按每 10 个交易日定投加买、> 0.4 只持有不买；比值 > 0.65 全部卖出 159783 并于当日建仓 159207'
            '（高股息ETF广发），比值 ≥ 0.65 时按每 10 个交易日定投加买、< 0.65 只持有不买；比值 < 0.4 全部卖出 159207，回到等待。'
        ),
        'target': {'code': '159783', 'name': '科创创业50ETF华夏', 'asset_type': 'etf'},
        'targets': [
            {'code': '159783', 'name': '科创创业50ETF华夏', 'asset_type': 'etf'},
            {'code': '159207', 'name': '高股息ETF广发', 'asset_type': 'etf'},
        ],
        'hold_days': 0,
        'start_date': '20210705',
        'rotation': {
            'numerator': '399006',
            'denominator': '000922',
            'buy_below': 0.35,
            'add_below': 0.4,
            'switch_above': 0.65,
            'add_above': 0.65,
            'sell_below': 0.4,
            'add_every_days': 10,
        },
        'conditions': [
            {'key': 'ratio_buy', 'label': '比值 < 0.35：开始买入 159783'},
            {'key': 'ratio_add_783', 'label': '比值 ≤ 0.4：每 10 个交易日等额定投加买 159783；> 0.4 只持有'},
            {'key': 'ratio_switch', 'label': '比值 > 0.65：全部卖出 159783，当日建仓 159207'},
            {'key': 'ratio_add_207', 'label': '比值 ≥ 0.65：每 10 个交易日等额定投加买 159207；< 0.65 只持有'},
            {'key': 'ratio_sell_207', 'label': '比值 < 0.4：全部卖出 159207，回到等待'},
        ],
        'notes': (
            '每笔定投按 1 份资金计；159783 全部卖出所得全额买入 159207；'
            '累计收益按各完整周期收益率复利；每轮的收益率 = 期末市值 / 该轮累计投入 - 1（含后续定投投入）。不计手续费。'
        ),
    },
]


def _lag_days(day: str, n: int) -> str:
    return (datetime.strptime(day, '%Y%m%d') - timedelta(days=n)).strftime('%Y%m%d')


def _name_overrides() -> Dict[str, str]:
    """手动重命名的策略名（system_config 里 strategy_names: {策略id: 名称}）"""
    try:
        import settings as _settings
        raw = _settings._config_get(NAME_CONFIG_KEY, {}) or {}
    except Exception as e:
        logger.warning(f'[策略] 读取策略名称失败: {e}')
        return {}
    return raw if isinstance(raw, dict) else {}


def _display_name(st: Dict[str, Any], names: Optional[Dict[str, str]] = None) -> str:
    names = names if names is not None else _name_overrides()
    return names.get(st['id']) or st['name']


def rename_strategy(strategy_id: str, name: str) -> Dict[str, Any]:
    """手动重命名策略（持久化到 system_config，非法名称抛 ValueError）"""
    st = _get_strategy(strategy_id)
    if st is None:
        raise LookupError(f'策略不存在: {strategy_id}')
    text = (name or '').strip()
    if not text:
        raise ValueError('策略名称不能为空')
    if len(text) > NAME_MAX_LEN:
        raise ValueError(f'策略名称不能超过 {NAME_MAX_LEN} 字')
    import settings as _settings
    names = dict(_settings._config_get(NAME_CONFIG_KEY, {}) or {})
    names[strategy_id] = text
    _settings._config_set(NAME_CONFIG_KEY, names)
    _RESULT_CACHE.clear()
    _MATCH_CACHE.clear()
    return {'id': strategy_id, 'name': text, 'short_name': text}


def _get_strategy(strategy_id: str) -> Optional[Dict[str, Any]]:
    for s in STRATEGIES:
        if s['id'] == strategy_id:
            return s
    return None


def _drop5_dates(dates: List[str], bars: List[Dict], lookback: int = DROP_LOOKBACK_DAYS,
                 threshold: float = DROP_THRESHOLD_PCT) -> List[str]:
    """保留「近 lookback 日最高价 → 当日最低价」回撤 > threshold% 的日期（纯函数）。"""
    idx = {b['trade_date']: i for i, b in enumerate(bars)}
    out: List[str] = []
    for d in dates:
        i = idx.get(d)
        if i is None or i < lookback - 1:
            continue
        hi = max((bars[k].get('high') or 0) for k in range(i - lookback + 1, i + 1))
        low = bars[i].get('low') or 0
        if hi > 0 and low > 0 and (hi - low) / hi * 100 > threshold:
            out.append(d)
    return out


def _evaluate_signals(strategy: Dict[str, Any], dates: List[str], repo,
                      bars: Optional[List[Dict]] = None,
                      week_map: Optional[Dict[str, str]] = None,
                      avg_chg_map: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """按漏斗顺序评估条件，返回 {'funnel': [...], 'signals': [...]}。

    漏斗顺序：周线非红 → 平均股价涨幅 < 1% → 新高含防守板块 → 至少一个满分 → 标的 5 日回撤 > 5%。
    """
    dates = sorted({d for d in (dates or []) if d})
    if not dates:
        return {'funnel': [], 'signals': []}
    code = strategy['target']['code']
    sector_names = strategy.get('sector_names') or []
    if bars is None:
        bars = repo.get_etf_bars(code, _lag_days(dates[0], 20), dates[-1])
    week = week_map if week_map is not None else get_index_week_status_map(DIVIDEND_INDEX_CODE, dates)

    s1 = [d for d in dates if week.get(d) in ('蓝', '绿')]
    avg_chg = (avg_chg_map if avg_chg_map is not None
               else repo.get_index_chg_pct(AVG_PRICE_INDEX_CODE, s1)) if s1 else {}
    s1b = [d for d in s1 if d in avg_chg and avg_chg[d] < AVG_PRICE_CHG_MAX]
    new_high = repo.get_new_high_industries(s1b) if s1b else {}
    s2 = [d for d in s1b if any(n in (new_high.get(d) or []) for n in sector_names)]

    codes = repo.get_sector_codes(sector_names) if s2 else {}
    rps = repo.get_sector_rps(list(codes.values()), s2) if (s2 and codes) else {}

    def _full(day: str) -> bool:
        day_rps = rps.get(day) or {}
        for c in codes.values():
            r = day_rps.get(c) or {}
            if is_full_score_rps(r.get('rps_10'), r.get('rps_20'), r.get('rps_50'),
                                  r.get('rps_120'), r.get('rps_250')):
                return True
        return False

    s3 = [d for d in s2 if _full(d)]
    s4 = _drop5_dates(s3, bars)
    funnel = [
        {'key': 'dividend_week', 'label': '中证红利周线非红', 'count': len(s1)},
        {'key': 'avg_price_chg', 'label': '平均股价涨幅 < 1%', 'count': len(s1b)},
        {'key': 'new_high_defensive', 'label': '新高强力板块含防守板块', 'count': len(s2)},
        {'key': 'defensive_full_score', 'label': '其中至少一个 RPS 满分', 'count': len(s3)},
        {'key': 'target_drop5', 'label': '标的 5 日最高→最低 回撤 > 5%', 'count': len(s4)},
    ]
    return {'funnel': funnel, 'signals': s4}


def _build_trades(signals: List[str], days: List[str], closes: Dict[str, float],
                  hold_days: int = 2) -> List[Dict[str, Any]]:
    """连续信号延续的逐笔交易（纯函数，单测覆盖）。

    - signals: 信号日（升序，都在 days 里）；
    - 对每个信号：初始卖出位 = 买入位 + hold_days；
      扫描 (买入位, 卖出位] 内的新信号，每出现一个就把卖出位顺延到该新信号 + hold_days；
    - 每个信号各自成一笔，买入价 = 信号日收盘，卖出价 = 链尾 + hold_days 日收盘。
    """
    sig_set = set(signals)
    idx = {d: i for i, d in enumerate(days)}
    n = len(days)
    out: List[Dict[str, Any]] = []
    for s in sorted(signals):
        j = idx.get(s)
        if j is None:
            continue
        base_exit = min(j + hold_days, n - 1)
        exit_j = base_exit
        k = j + 1
        while k <= exit_j and k < n:
            if days[k] in sig_set:
                nxt = min(k + hold_days, n - 1)
                if nxt > exit_j:
                    exit_j = nxt
            k += 1
        buy_p = closes.get(s)
        sell_p = closes.get(days[exit_j])
        if not buy_p or not sell_p:
            continue
        out.append({
            'signal_date': s,
            'buy_date': s,
            'buy_price': round(buy_p, 4),
            'sell_date': days[exit_j],
            'sell_price': round(sell_p, 4),
            'return_pct': round((sell_p / buy_p - 1) * 100, 2),
            'hold_days': exit_j - j,
            'extended': exit_j != base_exit,
        })
    return out


def _summarize(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    rets = [t['return_pct'] for t in trades]
    n = len(rets)
    if not n:
        return {'signal_count': 0, 'avg_return': None, 'median_return': None,
                'win_rate': None, 'best': None, 'worst': None,
                'latest_signal': None, 'latest_sell': None}
    s = sorted(rets)
    median = s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2
    return {
        'signal_count': n,
        'avg_return': round(sum(rets) / n, 2),
        'median_return': round(median, 2),
        'win_rate': round(100.0 * sum(1 for r in rets if r > 0) / n, 1),
        'best': max(rets),
        'worst': min(rets),
        'latest_signal': trades[-1]['signal_date'] if trades else None,
        'latest_sell': trades[-1]['sell_date'] if trades else None,
    }


def _build_curve(trades: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """累计收益曲线（按成交顺序复利，nav=1 起）"""
    if not trades:
        return []
    nav = 1.0
    curve = [{'index': 0, 'date': trades[0]['signal_date'], 'nav': 1.0, 'return_pct': 0.0}]
    for i, t in enumerate(trades, 1):
        nav *= 1 + t['return_pct'] / 100.0
        curve.append({'index': i, 'date': t['sell_date'], 'nav': round(nav, 4),
                      'return_pct': round((nav - 1) * 100, 2)})
    return curve


def _monthly_curve_from_daily(daily: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """把日度权益序列（{date, equity, contributed, flow}）抽样为月末点。

    - `return_pct` = 月末权益 / 累计外部投入 - 1（与轮动策略汇总口径一致）
    - `month_return_pct` = 当月时间加权收益：逐日 ((权益 - 当日新增投入) / 前日权益 - 1) 连乘，
      剔除定投带来的资金进出影响（新增投入按收盘价买入）。
    """
    by_month: Dict[str, List[Dict[str, Any]]] = {}
    for row in daily:
        by_month.setdefault(row['date'][:6], []).append(row)
    prev_equity = 0.0
    out: List[Dict[str, Any]] = []
    for ym in sorted(by_month):
        rows = by_month[ym]
        month_factor = 1.0
        for row in rows:
            e = row.get('equity') or 0.0
            f = row.get('flow') or 0.0
            if prev_equity > 0:
                # 新增投入按收盘价买入，剔除后即为存量资金的当日收益率
                month_factor *= (e - f) / prev_equity
            prev_equity = e
        last = rows[-1]
        contributed = last.get('contributed') or 0.0
        equity = last.get('equity') or 0.0
        ret = (equity / contributed - 1) * 100 if contributed else 0.0
        out.append({
            'date': last['date'],
            'year_month': f'{ym[:4]}-{ym[4:]}',
            'month_return_pct': round((month_factor - 1) * 100, 2),
            'return_pct': round(ret, 2),
            'equity': round(equity, 4),
            'contributed': round(contributed, 4),
        })
    return out


def _monthly_curve_from_trades(trades: List[Dict[str, Any]],
                               days: List[str]) -> List[Dict[str, Any]]:
    """信号策略按月曲线：卖出月份累计复利（无成交月保持水平），月末抽样。"""
    if not trades or not days:
        return []
    trades = sorted(trades, key=lambda t: (t['sell_date'], t['signal_date']))
    first_day = min(t['signal_date'] for t in trades)
    last_day = max(t['sell_date'] for t in trades)
    month_last: Dict[str, str] = {}
    for d in days:
        if first_day <= d <= last_day:
            month_last[d[:6]] = d
    by_month: Dict[str, List[Dict[str, Any]]] = {}
    for t in trades:
        by_month.setdefault(t['sell_date'][:6], []).append(t)
    nav = 1.0
    out: List[Dict[str, Any]] = []
    for ym in sorted(month_last):
        prev_nav = nav
        for t in by_month.get(ym, []):
            nav *= 1 + t['return_pct'] / 100.0
        out.append({
            'date': month_last[ym],
            'year_month': f'{ym[:4]}-{ym[4:]}',
            'month_return_pct': round((nav / prev_nav - 1) * 100, 2) if prev_nav else 0.0,
            'return_pct': round((nav - 1) * 100, 2),
        })
    return out


def _rotation_daily_series(days: List[str], orders: List[Dict[str, Any]],
                           closes: Dict[str, Dict[str, float]]) -> List[Dict[str, Any]]:
    """按 orders 回放持仓，得到日度权益序列（月末抽样用）。

    外部投入 = 非切换买入的每笔定投（1 份）；切换买入用上一腿卖出所得，不算新增投入。
    """
    by_date: Dict[str, List[Dict[str, Any]]] = {}
    for o in orders:
        by_date.setdefault(o['date'], []).append(o)
    shares: Dict[str, float] = {}
    last_price: Dict[str, float] = {}
    cash = 0.0
    contributed = 0.0
    out: List[Dict[str, Any]] = []
    for d in days:
        flow = 0.0
        for o in by_date.get(d, []):
            code = o['code']
            price = float(o.get('price') or 0)
            if price <= 0:
                continue
            if o['action'] == 'buy':
                if '切换' in (o.get('note') or ''):
                    amount = cash
                    cash = 0.0
                else:
                    amount = 1.0
                    contributed += 1.0
                    flow += 1.0
                shares[code] = shares.get(code, 0.0) + amount / price
            else:
                qty = shares.get(code, 0.0)
                shares[code] = 0.0
                cash += qty * price
        for code, series in closes.items():
            p = series.get(d)
            if p:
                last_price[code] = float(p)
        if contributed <= 0:
            continue
        equity = cash + sum(qty * last_price.get(c, 0.0) for c, qty in shares.items())
        out.append({'date': d, 'equity': equity, 'contributed': contributed, 'flow': flow})
    return out


def _simulate_rotation(days: List[str], ratio: Dict[str, float],
                       closes: Dict[str, Dict[str, float]],
                       targets: List[Dict[str, Any]],
                       rule: Dict[str, Any]) -> Dict[str, Any]:
    """创业红利比值轮动状态机（纯函数，单测覆盖）。

    - 比值 < buy_below：空仓时开始买入主标的（1 份资金）；
    - 持有主标的：比值 ≤ add_below 且距上次买入 ≥ add_every_days → 定投加买 1 份；比值 > switch_above →
      当日全部卖出主标的，并用全部卖出所得买入切换标的（占 1 个逻辑仓）；
    - 持有切换标的：比值 ≥ add_above 且距上次买入 ≥ add_every_days → 定投加买 1 份；比值 < sell_below →
      当日全部卖出，回到空仓。
    返回 {'cycles', 'legs', 'orders', 'funnel', 'state'}。
    """
    primary, secondary = targets[0], targets[1]
    p_code, p_name = primary['code'], primary.get('name') or primary['code']
    s_code, s_name = secondary['code'], secondary.get('name') or secondary['code']
    buy_below = float(rule.get('buy_below', 0.35))
    add_below = float(rule.get('add_below', 0.4))
    switch_above = float(rule.get('switch_above', 0.65))
    add_above = float(rule.get('add_above', 0.65))
    sell_below = float(rule.get('sell_below', 0.4))
    every = int(rule.get('add_every_days', 10))
    p_close = closes.get(p_code) or {}
    s_close = closes.get(s_code) or {}
    idx = {d: i for i, d in enumerate(days)}
    orders: List[Dict[str, Any]] = []

    def _order(day: str, action: str, code: str, name: str, price: float,
               r: float, note: str) -> None:
        orders.append({
            'date': day, 'action': action, 'code': code, 'name': name,
            'price': round(float(price), 4), 'ratio': round(float(r), 4), 'note': note,
        })

    def _new_leg(code: str, name: str, day: str, price: float, r: float,
                 units: float, note: str) -> Dict[str, Any]:
        _order(day, 'buy', code, name, price, r, note)
        return {
            'code': code, 'name': name,
            'buys': [{'date': day, 'price': round(float(price), 4),
                      'ratio': round(float(r), 4), 'units': round(float(units), 4)}],
            'contributed': float(units), 'shares': float(units) / float(price),
            'first_buy_date': day, 'sell_date': None, 'sell_price': None, 'sell_ratio': None,
        }

    def _add(leg: Dict[str, Any], day: str, price: float, r: float, note: str) -> None:
        _order(day, 'buy', leg['code'], leg['name'], price, r, note)
        leg['buys'].append({'date': day, 'price': round(float(price), 4),
                            'ratio': round(float(r), 4), 'units': 1.0})
        leg['contributed'] += 1.0
        leg['shares'] += 1.0 / float(price)

    cycles: List[Dict[str, Any]] = []
    cur: Optional[Dict[str, Any]] = None
    state = 'idle'
    last_buy_i: Optional[int] = None
    for i, d in enumerate(days):
        r = ratio.get(d)
        if r is None:
            continue
        if state == 'idle':
            if r < buy_below and p_close.get(d):
                cur = {'start_date': d, 'start_ratio': round(float(r), 4), 'legs': []}
                cur['legs'].append(_new_leg(p_code, p_name, d, p_close[d], r, 1.0,
                                            '首次建仓（比值 < 0.35）'))
                last_buy_i = i
                state = 'primary'
            continue
        if state == 'primary':
            if r > switch_above:
                p7, p2 = p_close.get(d), s_close.get(d)
                if p7 and p2:
                    leg = cur['legs'][-1]
                    leg['sell_date'], leg['sell_price'] = d, round(float(p7), 4)
                    leg['sell_ratio'] = round(float(r), 4)
                    _order(d, 'sell', p_code, p_name, p7, r, f'全部卖出（比值 > {switch_above:g}）')
                    leg2 = _new_leg(s_code, s_name, d, p2, r, leg['shares'] * p7,
                                    '全部买入并切换（159783 卖出所得）')
                    cur['legs'].append(leg2)
                    last_buy_i = i
                    state = 'secondary'
                continue
            if (r <= add_below and last_buy_i is not None and i - last_buy_i >= every
                    and p_close.get(d)):
                _add(cur['legs'][-1], d, p_close[d], r, '定投加买（比值 ≤ 0.4）')
                last_buy_i = i
            continue
        if state == 'secondary':
            if r < sell_below and s_close.get(d):
                leg = cur['legs'][-1]
                leg['sell_date'], leg['sell_price'] = d, round(float(s_close[d]), 4)
                leg['sell_ratio'] = round(float(r), 4)
                _order(d, 'sell', s_code, s_name, s_close[d], r, '全部卖出（比值 < 0.4）')
                cycles.append(cur)
                cur = None
                state = 'idle'
                continue
            if (r >= add_above and last_buy_i is not None and i - last_buy_i >= every
                    and s_close.get(d)):
                _add(cur['legs'][-1], d, s_close[d], r, f'定投加买（比值 ≥ {add_above:g}）')
                last_buy_i = i
            continue

    cycle_rows: List[Dict[str, Any]] = []
    leg_rows: List[Dict[str, Any]] = []
    closed = [c for c in cycles if c['legs'] and all(l.get('sell_date') for l in c['legs'])]
    for ci, c in enumerate(closed, 1):
        rows: List[Dict[str, Any]] = []
        external = 0.0
        for li, leg in enumerate(c['legs']):
            sell_p = leg['sell_price']
            value = leg['shares'] * sell_p
            avg = leg['contributed'] / leg['shares'] if leg['shares'] else 0.0
            ret = (value / leg['contributed'] - 1) * 100 if leg['contributed'] else 0.0
            ext = leg['contributed'] - (leg['buys'][0]['units'] if li > 0 else 0.0)
            external += ext
            rows.append({
                'code': leg['code'], 'name': leg['name'],
                'signal_date': leg['first_buy_date'], 'buy_date': leg['first_buy_date'],
                'buy_price': round(avg, 4), 'avg_price': round(avg, 4),
                'sell_date': leg['sell_date'], 'sell_price': round(sell_p, 4),
                'sell_ratio': leg['sell_ratio'],
                'return_pct': round(ret, 2),
                'hold_days': idx[leg['sell_date']] - idx[leg['first_buy_date']],
                'extended': False,
                'buy_count': len(leg['buys']),
                'contributed': round(leg['contributed'], 4),
                'final_value': round(value, 4),
                'buys': leg['buys'],
            })
        final_val = rows[-1]['final_value']
        cycle_ret = (final_val / external - 1) * 100 if external else 0.0
        cycle_rows.append({
            'index': ci,
            'start_date': c['start_date'], 'start_ratio': c['start_ratio'],
            'end_date': rows[-1]['sell_date'],
            'return_pct': round(cycle_ret, 2),
            'contributed_units': round(external, 4),
            'final_units': round(final_val, 4),
            'legs': rows,
        })
        leg_rows.extend(rows)

    def _count(code: str, action: str) -> int:
        return sum(1 for o in orders if o['code'] == code and o['action'] == action)

    funnel = [
        {'key': 'ratio_days', 'label': '比值可比交易日', 'count': len(days)},
        {'key': 'buy_primary', 'label': '159783 定投买入笔数（含首笔）', 'count': _count(p_code, 'buy')},
        {'key': 'switch_207', 'label': f'> {switch_above:g} 清仓 159783 并建仓 159207', 'count': _count(p_code, 'sell')},
        {'key': 'buy_secondary', 'label': '159207 定投买入笔数（含建仓）', 'count': _count(s_code, 'buy')},
        {'key': 'sell_207', 'label': '<0.4 清仓 159207', 'count': _count(s_code, 'sell')},
    ]
    latest_date = days[-1] if days else None
    latest_ratio = None
    if latest_date and ratio.get(latest_date) is not None:
        latest_ratio = round(float(ratio[latest_date]), 4)
    state_info = {'phase': state, 'date': latest_date, 'ratio': latest_ratio,
                  'buy_below': buy_below, 'add_below': add_below,
                  'switch_above': switch_above, 'add_above': add_above,
                  'sell_below': sell_below, 'add_every_days': every,
                  'primary_code': p_code, 'secondary_code': s_code}
    daily = _rotation_daily_series(days, orders, closes)
    monthly = _monthly_curve_from_daily(daily)
    return {'cycles': cycle_rows, 'legs': leg_rows, 'orders': orders,
            'funnel': funnel, 'state': state_info, 'monthly_curve': monthly}


def _rotation_state_label(state_info: Dict[str, Any]) -> str:
    phase = state_info.get('phase')
    if phase == 'primary':
        return (f"持有 {state_info['primary_code']}：比值 ≤ {state_info['add_below']:g} 时"
                f"每 {state_info['add_every_days']} 个交易日定投，> {state_info['switch_above']:g} 换 "
                f"{state_info['secondary_code']}")
    if phase == 'secondary':
        return (f"持有 {state_info['secondary_code']}：比值 ≥ {state_info['add_above']:g} 时"
                f"每 {state_info['add_every_days']} 个交易日定投，< {state_info['sell_below']:g} 清仓")
    return f"空仓等待：比值 < {state_info['buy_below']:g} 时建仓 {state_info['primary_code']}"


def _run_rotation_strategy(st: Dict[str, Any], repo) -> Dict[str, Any]:
    """创业红利比值轮动策略回测（多标的轮动状态机）。"""
    rule = st.get('rotation') or {}
    targets = st.get('targets') or [st['target']]
    start = st.get('start_date') or '20140101'
    num = repo.get_index_closes(rule.get('numerator', '399006'), start, None)
    den = repo.get_index_closes(rule.get('denominator', '000922'), start, None)
    days = sorted(d for d in (set(num) & set(den)) if num.get(d) and den.get(d))
    ratio = {d: round(float(num[d]) / float(den[d]), 4) for d in days}
    closes: Dict[str, Dict[str, float]] = {}
    for t in targets:
        bars = repo.get_etf_bars(t['code'], start, None)
        closes[t['code']] = {b['trade_date']: b['close'] for b in bars if b.get('close')}
    sim = _simulate_rotation(days, ratio, closes, targets, rule)
    cycles = sim['cycles']
    rows = [{'signal_date': c['start_date'], 'sell_date': c['end_date'],
             'return_pct': c['return_pct']} for c in cycles]
    summary = _summarize(rows)
    nav = 1.0
    for c in cycles:
        nav *= 1 + c['return_pct'] / 100.0
    summary['total_return'] = round((nav - 1) * 100, 2)
    summary['cycle_count'] = len(cycles)
    summary['leg_count'] = len(sim['legs'])
    summary['contributed_units'] = round(sum(c['contributed_units'] for c in cycles), 4)
    summary['final_units'] = round(sum(c['final_units'] for c in cycles), 4)
    summary['latest_ratio'] = sim['state'].get('ratio')
    summary['latest_date'] = sim['state'].get('date')
    last_buy = next((o['date'] for o in reversed(sim['orders']) if o['action'] == 'buy'), None)
    last_sell = next((o['date'] for o in reversed(sim['orders']) if o['action'] == 'sell'), None)
    summary['latest_signal'] = last_buy
    summary['latest_sell'] = last_sell
    summary['in_holding'] = sim['state'].get('phase') != 'idle'
    names = _name_overrides()
    state_info = dict(sim['state'])
    state_info['label'] = _rotation_state_label(state_info)
    return {
        'id': st['id'],
        'kind': 'rotation',
        'name': names.get(st['id']) or st['name'],
        'short_name': names.get(st['id']) or st.get('short_name') or st['name'],
        'description': st.get('description') or '',
        'target': st['target'],
        'targets': targets,
        'hold_days': 0,
        'start_date': days[0] if days else None,
        'end_date': days[-1] if days else None,
        'trade_day_count': len(days),
        'conditions': st.get('conditions') or [],
        'notes': st.get('notes') or '',
        'funnel': sim['funnel'],
        'summary': summary,
        'trades': sim['legs'],
        'orders': sim['orders'],
        'cycles': cycles,
        'curve': _build_curve(rows),
        'monthly_curve': sim.get('monthly_curve') or [],
        'state': state_info,
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


def run_strategy(strategy_id: str, repo=None) -> Optional[Dict[str, Any]]:
    """跑一个策略：逐笔交易 + 汇总 + 累计曲线（带 300 秒内存缓存）"""
    st = _get_strategy(strategy_id)
    if st is None:
        return None
    if repo is None:
        repo = get_strategy_repo()
    hit = _RESULT_CACHE.get(strategy_id)
    if hit and time.time() - hit[0] < _RESULT_TTL:
        return hit[1]

    if st.get('kind') == 'rotation':
        data = _run_rotation_strategy(st, repo)
    else:
        code = st['target']['code']
        bars = repo.get_etf_bars(code, st.get('start_date') or '20140101', None)
        dates = [b['trade_date'] for b in bars]
        ev = _evaluate_signals(st, dates, repo, bars=bars)
        closes = {b['trade_date']: b['close'] for b in bars if b.get('close')}
        trades = _build_trades(ev['signals'], dates, closes, st.get('hold_days', 2))
        summary = _summarize(trades)
        latest_day = dates[-1] if dates else None
        summary['in_holding'] = bool(trades and latest_day and trades[-1]['sell_date'] > latest_day)

        data = {
            'id': st['id'],
            'kind': 'signal',
            'name': _name_overrides().get(st['id']) or st['name'],
            'short_name': _name_overrides().get(st['id']) or st.get('short_name') or st['name'],
            'description': st.get('description') or '',
            'target': st['target'],
            'targets': [st['target']],
            'hold_days': st.get('hold_days', 2),
            'start_date': dates[0] if dates else None,
            'end_date': latest_day,
            'trade_day_count': len(dates),
            'conditions': st.get('conditions') or [],
            'notes': st.get('notes') or '',
            'funnel': ev['funnel'],
            'summary': summary,
            'trades': trades,
            'curve': _build_curve(trades),
            'monthly_curve': _monthly_curve_from_trades(trades, dates),
            'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        }
    if len(_RESULT_CACHE) > 32:
        _RESULT_CACHE.clear()
    _RESULT_CACHE[strategy_id] = (time.time(), data)
    return data


def list_strategies(repo=None) -> List[Dict[str, Any]]:
    """策略列表（不含逐笔与曲线，只带摘要与条件）"""
    out: List[Dict[str, Any]] = []
    for st in STRATEGIES:
        d = run_strategy(st['id'], repo=repo)
        if not d:
            continue
        out.append({k: d.get(k) for k in (
            'id', 'kind', 'name', 'short_name', 'description', 'target', 'targets', 'hold_days',
            'start_date', 'end_date', 'trade_day_count', 'conditions', 'notes',
            'funnel', 'summary', 'generated_at')})
    return out


def match_strategies_for_dates(dates: List[str], repo=None) -> Dict[str, List[Dict[str, Any]]]:
    """返回 {日期: [命中的策略摘要...]}（日历角标用，含买入日/卖出日）。

    买入日 = 信号日（label 策略Buy）；卖出日 = 该笔交易的卖出日（label 策略Sell）。
    实时计算不存快照；按日期列表做 60 秒内存缓存。
    """
    wanted = sorted({d for d in (dates or []) if d})
    if not wanted:
        return {}
    key = tuple(wanted)
    hit = _MATCH_CACHE.get(key)
    if hit and time.time() - hit[0] < _MATCH_TTL:
        return hit[1]

    if repo is None:
        repo = get_strategy_repo()
    out: Dict[str, List[Dict[str, Any]]] = {}
    wanted_set = set(wanted)
    names = _name_overrides()
    for st in STRATEGIES:
        try:
            if st.get('kind') == 'rotation':
                _match_rotation_for_dates(st, wanted, wanted_set, repo, names, out)
                continue
            code = st['target']['code']
            hold_days = st.get('hold_days', 2)
            # 往前多取 60 个自然日，覆盖月初前触发、当月才卖出的链
            bars = repo.get_etf_bars(code, _lag_days(wanted[0], 60), wanted[-1])
            if not bars:
                continue
            days = [b['trade_date'] for b in bars]
            ev = _evaluate_signals(st, days, repo, bars=bars)
            closes = {b['trade_date']: b['close'] for b in bars if b.get('close')}
            trades = _build_trades(ev['signals'], days, closes, hold_days)
            info = {
                'id': st['id'],
                'name': names.get(st['id']) or st.get('short_name') or st['name'],
                'target_code': code,
                'target_name': st['target'].get('name') or code,
                'hold_days': hold_days,
            }
            for t in trades:
                if t['signal_date'] in wanted:
                    out.setdefault(t['signal_date'], []).append(
                        {**info, 'action': 'buy', 'label': '策略Buy', 'sell_date': t['sell_date']})
                if t['sell_date'] in wanted:
                    out.setdefault(t['sell_date'], []).append(
                        {**info, 'action': 'sell', 'label': '策略Sell', 'sell_date': t['sell_date']})
        except Exception as e:
            logger.warning(f'[策略] 日历匹配 {st.get("id")} 失败: {e}')
            continue
    if len(_MATCH_CACHE) > 64:
        _MATCH_CACHE.clear()
    _MATCH_CACHE[key] = (time.time(), out)
    return out


def _match_rotation_for_dates(st: Dict[str, Any], wanted: List[str], wanted_set: set,
                              repo, names: Dict[str, str],
                              out: Dict[str, List[Dict[str, Any]]]) -> None:
    """轮动策略的日历匹配：状态依赖整段历史，需从 start_date 起完整模拟到 wanted[-1]。"""
    rule = st.get('rotation') or {}
    targets = st.get('targets') or [st['target']]
    start = st.get('start_date') or '20140101'
    end = wanted[-1]
    num = repo.get_index_closes(rule.get('numerator', '399006'), start, end)
    den = repo.get_index_closes(rule.get('denominator', '000922'), start, end)
    days = sorted(d for d in (set(num) & set(den)) if num.get(d) and den.get(d))
    if not days:
        return
    ratio = {d: round(float(num[d]) / float(den[d]), 4) for d in days}
    closes: Dict[str, Dict[str, float]] = {}
    for t in targets:
        bars = repo.get_etf_bars(t['code'], start, end)
        closes[t['code']] = {b['trade_date']: b['close'] for b in bars if b.get('close')}
    sim = _simulate_rotation(days, ratio, closes, targets, rule)
    name = names.get(st['id']) or st.get('short_name') or st['name']
    for o in sim['orders']:
        if o['date'] not in wanted_set:
            continue
        action = o['action']
        out.setdefault(o['date'], []).append({
            'id': st['id'],
            'name': name,
            'short_name': st.get('short_name') or st['name'],
            'target_code': o['code'],
            'target_name': o['name'],
            'hold_days': 0,
            'action': action,
            'label': '策略Buy' if action == 'buy' else '策略Sell',
            'sell_date': None,
            'ratio': o.get('ratio'),
            'note': o.get('note'),
        })
