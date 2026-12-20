# 照搬上游 tag 1.0.1 app/server/services/period_review_service.py，仅做 import/Mongo→SQLite 适配。
"""
Period Review Service - 统计分析（周 / 月 / 年）

口径（与用户确认）：
  1. 周期 = 自然周（周一~周日）/ 自然月 / 自然年内实际有行情的交易日
  2. 胜率按「一笔完整清仓」判胜负（部分卖出不计入胜负，只计入已实现盈亏）
  3. 胜率只用已平仓；区间收益率含浮动盈亏
  4. 与账户绑定（一份账户一份统计）
  5. 生成自动点评，并归档到 weekly_reviews 集合（period + period_start 唯一）

执行质量评分（Elder《以交易为生》）：
  买入分 / 卖出分相互独立，不做综合分；另给「过程-结果」四象限判定。
"""
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import position_risk as pr
from position_repository import get_position_repo
import position_service as ps

logger = logging.getLogger(__name__)

PASS_SCORE = 70          # 买入分/卖出分的达标线

# 违规持仓：期末仍挂着这些动作没处理
VIOLATION_ACTIONS = set(ps.HARD_STOP_ACTIONS) | {ps.ACTION_WEEKLY_BREAK}

PROCESS_ORDER = ('双优', '会买不会卖', '靠止损救命', '双差')
GRADE_ORDER = ('A', 'B', 'C', 'D')


# ==================== 基础工具 ====================

PERIODS = ('week', 'month', 'year')


def _period_range(period: str = 'week', day: Optional[str] = None) -> Tuple[str, str]:
    """返回所选统计周期的 (起始日, 结束日)，均为 YYYYMMDD

    week  = 自然周（周一~周日）
    month = 自然月（1 日~月末）
    year  = 自然年（1/1~12/31）
    """
    d = datetime.strptime(day, '%Y%m%d') if day else datetime.now()
    p = (period or 'week').lower()
    if p == 'month':
        first = d.replace(day=1)
        last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    elif p == 'year':
        first = d.replace(month=1, day=1)
        last = d.replace(month=12, day=31)
    else:
        first = d - timedelta(days=d.weekday())
        last = first + timedelta(days=6)
    return first.strftime('%Y%m%d'), last.strftime('%Y%m%d')


def _shift(day: str, n: int) -> str:
    return (datetime.strptime(day, '%Y%m%d') + timedelta(days=n)).strftime('%Y%m%d')


def _period_label(period: str, start: str, end: str) -> str:
    a = datetime.strptime(start, '%Y%m%d')
    b = datetime.strptime(end, '%Y%m%d')
    p = (period or 'week').lower()
    if p == 'month':
        return a.strftime('%Y-%m')
    if p == 'year':
        return a.strftime('%Y') + ' 年'
    return f'{a.strftime("%Y-%m-%d")} ~ {b.strftime("%m-%d")}'


def _bars_window(code: str, asset_type: str, start: str, end: str) -> List[Dict[str, Any]]:
    try:
        return get_position_repo().get_bars(code, asset_type, start_date=start, end_date=end) or []
    except Exception as e:  # noqa: BLE001
        logger.debug('[统计] 读取 %s 行情失败: %s', code, e)
        return []


def _price_on(bars: List[Dict[str, Any]], day: str, fallback: Optional[float]) -> Optional[float]:
    """取 <= day 的最后一根收盘价；没有则退化为第一根，再退化 fallback"""
    last = None
    for b in bars:
        if b['trade_date'] <= day:
            last = float(b['close'])
        else:
            break
    if last is not None:
        return last
    if bars:
        return float(bars[0]['close'])
    return fallback


def _shares_on(pos: Dict[str, Any], sells: List[Dict[str, Any]], day: str) -> int:
    held = int(pos.get('buy_shares') or 0)
    for x in sells:
        if str(x.get('sell_date') or '') <= day:
            held -= int(x.get('shares') or 0)
    return max(held, 0)


def _pct(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or not b:
        return None
    return round(float(a) / float(b), 6)


def _realized_rr_metrics(closed_week: List[Dict[str, Any]]) -> Dict[str, Any]:
    """真实盈亏比率：已平仓盈利单平均盈利率 ÷ 亏损单平均亏损率。

    与持仓页「交易金三角」的预计盈亏比率（预计盈利率 ÷ 预计亏损率）同口径，
    这里用真实平仓结果（realized_pnl_ratio = 已实现盈亏 / 买入成本）计算。
    所需成功率 = 1 ÷ (1 + 盈亏比率)。
    """
    win_pcts = [float(e.get('realized_pnl_ratio')) for e in closed_week
                if float(e.get('realized_pnl') or 0) > 0 and e.get('realized_pnl_ratio') is not None]
    loss_pcts = [float(e.get('realized_pnl_ratio')) for e in closed_week
                 if float(e.get('realized_pnl') or 0) < 0 and e.get('realized_pnl_ratio') is not None]
    avg_win_pct = round(sum(win_pcts) / len(win_pcts), 4) if win_pcts else None
    avg_loss_pct = round(sum(loss_pcts) / len(loss_pcts), 4) if loss_pcts else None
    ratio = None
    breakeven = None
    if avg_win_pct and avg_win_pct > 0 and avg_loss_pct and avg_loss_pct < 0:
        ratio = round(avg_win_pct / abs(avg_loss_pct), 2)
        if ratio > 0:
            breakeven = round(1 / (1 + ratio), 4)
    return {
        'avg_win_pct': avg_win_pct,
        'avg_loss_pct': avg_loss_pct,
        'realized_rr': ratio,
        'realized_breakeven_win_rate': breakeven,
    }


# ==================== 主流程 ====================

def period_review(account_id: str, start: Optional[str] = None,
                  save: bool = True, period: str = 'week') -> Dict[str, Any]:
    """生成（并归档）某账户某统计周期（周/月/年）的交易总结"""
    repo = get_position_repo()
    acct = repo.get_account(account_id)
    if not acct:
        raise ps.PositionError('账户不存在', 404)

    period = (period or 'week').lower()
    if period not in PERIODS:
        raise ps.PositionError('period 仅支持 week / month / year', 400)
    ws, we = _period_range(period, start)
    days = repo.market_trade_dates(ws, we)
    if not days:
        raise ps.PositionError(
            f'{_period_label(period, ws, we)} 内没有交易日行情，请先同步日线数据', 400)
    day_set = set(days)
    prev_day = repo.prev_trade_date(days[0]) or days[0]

    positions = repo.list_positions(account_id=account_id)
    params = ps._get_params()

    # ---- 只对与本期有关的持仓做完整回算（其余只用于历史已实现盈亏）----
    def _norm(p: Dict[str, Any]) -> List[Dict[str, Any]]:
        return ps._normalize_sells(p)

    relevant: List[Dict[str, Any]] = []
    for p in positions:
        sells = _norm(p)
        last_sell = sells[-1]['sell_date'] if sells else None
        if p.get('buy_date', '') > we:
            continue
        if (p.get('status') or 'OPEN').upper() == 'OPEN' or (last_sell and last_sell >= days[0]):
            relevant.append(p)

    enriched: List[Dict[str, Any]] = []
    win_start = _shift(prev_day, -15)
    for p in relevant:
        try:
            # 统一按「截至本期最后一个交易日」的口径回算
            e = ps._enrich(p, as_of=we)
        except Exception as ex:  # noqa: BLE001
            logger.debug('[统计] 回算 %s 失败: %s', p.get('stock_code'), ex)
            continue
        asset_type = p.get('asset_type') or 'stock'
        bars = _bars_window(p['stock_code'], asset_type, win_start, we)
        e['_bars'] = bars
        e['_sells'] = e.get('sells') or _norm(p)
        enriched.append(e)

    # ---- 卖出流水（本期）----
    week_sells: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for e in enriched:
        for x in e['_sells']:
            if str(x.get('sell_date') or '') in day_set:
                week_sells.append((e, x))

    realized_week = round(sum(float(x.get('realized_pnl') or 0) for _, x in week_sells), 2)

    # ---- 持仓集合分类 ----
    opened = [e for e in enriched if e.get('buy_date') in day_set]

    def _fully_sold(e: Dict[str, Any]) -> bool:
        return sum(int(x.get('shares') or 0) for x in e['_sells']) >= int(e.get('buy_shares') or 0)

    closed_week = [e for e in enriched
                   if _fully_sold(e) and str(e['_sells'][-1]['sell_date']) in day_set]
    # 期末仍在手（含部分卖出后剩余）
    held_end = [e for e in enriched
                if e.get('buy_date', '') <= we and _shares_on(e, e['_sells'], we) > 0]

    # 本期有动作的持仓（报入细节 + 参与评分分布统计）
    acted_ids = {e.get('position_id') for e, _x in week_sells} | {e.get('position_id') for e in opened}

    # ---- 权益曲线 ----
    eval_days = [prev_day] + days
    realized_flows: List[Tuple[str, float]] = []
    for p in positions:
        for x in _norm(p):
            realized_flows.append((str(x.get('sell_date') or ''), float(x.get('realized_pnl') or 0)))

    def _realized_upto(day: str) -> float:
        return sum(v for d, v in realized_flows if d and d <= day)

    def _unrealized_at(day: str) -> float:
        total = 0.0
        for e in enriched:
            if e.get('buy_date', '') > day:
                continue
            sh = _shares_on(e, e['_sells'], day)
            if sh <= 0:
                continue
            cost = float(e.get('buy_price_adj') or e.get('buy_price') or 0)
            px = _price_on(e['_bars'], day, cost)
            if px is None:
                continue
            total += (px - cost) * sh
        return total

    base = float(acct.get('initial_capital') or 0)
    curve: List[Dict[str, Any]] = []
    for d in eval_days:
        eq = base + _realized_upto(d) + _unrealized_at(d)
        curve.append({'date': d, 'equity': round(eq, 2)})

    eq_start = curve[0]['equity']
    eq_end = curve[-1]['equity']
    peak = None
    max_dd = 0.0
    peak_eq = None
    for pt in curve:
        if peak_eq is None or pt['equity'] > peak_eq:
            peak_eq = pt['equity']
        if peak_eq:
            max_dd = min(max_dd, (pt['equity'] - peak_eq) / peak_eq)
    for pt in curve:
        pt['return_ratio'] = _pct(pt['equity'] - eq_start, eq_start)
    unrealized_end = round(_unrealized_at(we), 2)

    # ---- 胜负 / 期望 ----
    wins = [float(e.get('realized_pnl') or 0) for e in closed_week if float(e.get('realized_pnl') or 0) > 0]
    losses = [float(e.get('realized_pnl') or 0) for e in closed_week if float(e.get('realized_pnl') or 0) < 0]
    n_closed = len(closed_week)
    win_rate = round(len(wins) / n_closed, 4) if n_closed else None
    avg_win = round(sum(wins) / len(wins), 2) if wins else 0.0
    avg_loss = round(sum(losses) / len(losses), 2) if losses else 0.0
    profit_factor = round(sum(wins) / abs(sum(losses)), 2) if losses and sum(losses) < 0 else None
    expectancy = (round(win_rate * avg_win + (1 - win_rate) * avg_loss, 2)
                  if win_rate is not None else None)

    r_values = [e['score']['realized_r'] for e in closed_week
                if (e.get('score') or {}).get('realized_r') is not None]
    expectancy_r = round(sum(r_values) / len(r_values), 2) if r_values else None

    # ---- 真实盈亏比率（基于已平仓实际盈利率 / 亏损率）----
    rr_metrics = _realized_rr_metrics(closed_week)

    # ---- 执行质量聚合（只统计本期有动作的持仓，避免把老仓位算进本期）----
    scored = [e for e in enriched
              if e.get('position_id') in acted_ids and (e.get('score') or {})]
    with_sell = [e for e in scored if e['score'].get('sell_score') is not None]
    buys = [e['score']['buy_score'] for e in scored if e['score'].get('buy_score') is not None]
    sells = [e['score']['sell_score'] for e in with_sell]
    avg_buy = round(sum(buys) / len(buys), 1) if buys else None
    avg_sell = round(sum(sells) / len(sells), 1) if sells else None

    def _dist(grades: List[Optional[str]]) -> Dict[str, int]:
        return {g: sum(1 for x in grades if x == g) for g in GRADE_ORDER}

    quadrants = [{
        'position_id': e.get('position_id'),
        'code': e.get('stock_code'),
        'name': e.get('stock_name'),
        'buy_score': e['score']['buy_score'],
        'sell_score': e['score']['sell_score'],
        'buy_grade': e['score']['buy_grade'],
        'sell_grade': e['score']['sell_grade'],
        'realized_r': e['score']['realized_r'],
        'process_label': e['score']['process_label'],
        'outcome_label': e['score']['outcome_label'],
    } for e in with_sell]

    process_counts = {k: sum(1 for q in quadrants if q['process_label'] == k) for k in PROCESS_ORDER}

    good, bad = [], []
    for e in with_sell:
        s = e['score']
        if s.get('buy_score') is None or s.get('sell_score') is None:
            continue
        avg = (s['buy_score'] + s['sell_score']) / 2
        (good if avg >= PASS_SCORE else bad).append(e)

    def _group_summary(group: List[Dict[str, Any]]) -> Dict[str, Any]:
        rs = [e['score']['realized_r'] for e in group
              if (e.get('score') or {}).get('realized_r') is not None]
        won = [e for e in group if float(e.get('realized_pnl') or 0) > 0]
        return {
            'count': len(group),
            'avg_r': round(sum(rs) / len(rs), 2) if rs else None,
            'win_rate': round(len(won) / len(group), 4) if group else None,
        }

    structural_rr = None
    try:
        k_init = float(params.get('k_initial') or 0)
        if k_init > 0:
            structural_rr = round(float(params.get('k_take_profit') or 3.0) / k_init, 2)
    except Exception:  # noqa: BLE001
        structural_rr = None

    # ---- 纪律执行 ----
    triggered = []
    for e in enriched:
        td = e.get('stop_trigger_date')
        if td and td in day_set:
            triggered.append(e)

    executed = 0
    slips: List[float] = []
    grace_end = _shift(we, 7)     # 期末触发、下一交易日才卖，仍算「本期触发已执行」
    for e in triggered:
        td = e['stop_trigger_date']
        sell_after = [x for x in e['_sells']
                      if td <= str(x.get('sell_date') or '') <= grace_end]
        if sell_after:
            executed += 1
            stop_px = e.get('stop_trigger_price')
            ratio = float(e.get('adjust_ratio') or 1.0)
            if stop_px and float(stop_px) > 0 and abs(ratio - 1.0) < 1e-6:
                for x in sell_after:
                    if str(x.get('sell_date') or '') in day_set:
                        slips.append((float(x['sell_price']) - float(stop_px)) / float(stop_px))

    violations = [{
        'position_id': e.get('position_id'),
        'code': e.get('stock_code'),
        'name': e.get('stock_name'),
        'action': e.get('action'),
        'date': e.get('trade_date'),
        'shares': e.get('remaining_shares'),
    } for e in held_end if e.get('action') in VIOLATION_ACTIONS]

    givebacks = [e['score']['giveback_ratio'] for e in with_sell
                 if e['score'].get('giveback_ratio') is not None]

    # ---- 交易明细 ----
    trade_rows = []
    seen = set()
    for e, x in week_sells:
        key = (e.get('position_id'), x.get('sell_id'))
        if key in seen:
            continue
        seen.add(key)
        s = e.get('score') or {}
        trade_rows.append({
            'position_id': e.get('position_id'),
            'code': e.get('stock_code'),
            'name': e.get('stock_name'),
            'asset_type': e.get('asset_type'),
            'buy_date': e.get('buy_date'),
            'sell_date': x.get('sell_date'),
            'sell_price': x.get('sell_price'),
            'shares': x.get('shares'),
            'realized_pnl': x.get('realized_pnl'),
            'reason': x.get('reason'),
            'reason_label': x.get('reason_label') or ps.SELL_REASON_LABEL.get(x.get('reason'), x.get('reason')),
            'fully_closed': _fully_sold(e),
            'holding_days': e.get('holding_days'),
            'buy_score': s.get('buy_score'),
            'buy_grade': s.get('buy_grade'),
            'sell_score': s.get('sell_score'),
            'sell_grade': s.get('sell_grade'),
            'realized_r': s.get('realized_r'),
            'process_label': s.get('process_label'),
            'outcome_label': s.get('outcome_label'),
        })
    trade_rows.sort(key=lambda r: (str(r.get('sell_date') or ''), str(r.get('code') or '')))

    # ---- 自动点评 ----
    commentary = _build_commentary({
        'n_closed': n_closed, 'win_rate': win_rate, 'profit_factor': profit_factor,
        'expectancy_r': expectancy_r, 'avg_win': avg_win, 'avg_loss': avg_loss,
        'exec_rate': (round(executed / len(triggered), 4) if triggered else None),
        'triggered': len(triggered), 'executed': executed,
        'avg_slip': (round(sum(slips) / len(slips), 4) if slips else None),
        'max_giveback': (round(max(givebacks), 4) if givebacks else None),
        'violations': len(violations),
        'process_counts': process_counts,
        'good': _group_summary(good), 'bad': _group_summary(bad),
        'structural_rr': structural_rr,
        'week_return': _pct(eq_end - eq_start, eq_start),
        'max_dd': round(max_dd, 6),
        'opened': len(opened), 'held': len(held_end),
    })

    week_return = _pct(eq_end - eq_start, eq_start)
    payload: Dict[str, Any] = {
        'account_id': account_id,
        'account_name': acct.get('account_name'),
        'period': period,
        'period_start': ws,
        'period_end': we,
        'period_label': _period_label(period, ws, we),
        # 兼容旧字段名（前端/归档沿用）
        'week_start': ws,
        'week_end': we,
        'week_label': _period_label(period, ws, we),
        'start_date': days[0],
        'end_date': days[-1],
        'prev_trade_day': prev_day,
        'trade_days': days,
        'trade_day_count': len(days),
        'summary': {
            'opened_count': len(opened),
            'closed_count': n_closed,
            'sell_count': len(week_sells),
            'held_count': len(held_end),
            'realized_pnl': realized_week,
            'unrealized_pnl': unrealized_end,
            'equity_start': eq_start,
            'equity_end': eq_end,
            'week_return': week_return,
            'max_drawdown': round(max_dd, 6),
            'win_rate': win_rate,
            'profit_factor': profit_factor,
            'avg_win': avg_win,
            'avg_loss': avg_loss,
            'expectancy': expectancy,
            'expectancy_r': expectancy_r,
            **rr_metrics,
        },
        'quality': {
            'avg_buy_score': avg_buy,
            'avg_sell_score': avg_sell,
            'buy_distribution': _dist([e['score']['buy_grade'] for e in scored]),
            'sell_distribution': _dist([e['score']['sell_grade'] for e in with_sell]),
            'process_counts': process_counts,
            'quadrants': quadrants,
            'split': {
                'good': _group_summary(good),
                'bad': _group_summary(bad),
                'available': len(good) + len(bad) >= 3,
                'sample': len(good) + len(bad),
            },
            'structural_rr': structural_rr,
            'pass_score': PASS_SCORE,
        },
        'discipline': {
            'stop_triggered': len(triggered),
            'stop_executed': executed,
            'exec_rate': (round(executed / len(triggered), 4) if triggered else None),
            'avg_slippage': (round(sum(slips) / len(slips), 4) if slips else None),
            'max_giveback': (round(max(givebacks), 4) if givebacks else None),
            'violations': violations,
        },
        'equity_curve': curve,
        'trades': trade_rows,
        'commentary': commentary,
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }

    if save:
        try:
            _archive(payload)
        except Exception as e:  # noqa: BLE001
            logger.warning('[统计] 归档失败: %s', e)
    return payload


# ==================== 自动点评 ====================

def _build_commentary(m: Dict[str, Any]) -> List[Dict[str, str]]:
    """规则驱动的自动点评，最多 6 条，按重要性排序"""
    items: List[Dict[str, str]] = []

    def add(level: str, text: str) -> None:
        items.append({'level': level, 'text': text})

    # 完全空仓空转的周期，不做无意义点评
    if not m.get('n_closed') and not m.get('opened') and not m.get('held'):
        return [{'level': 'info', 'text': '本期间无持仓、无交易动作，无需复盘。'}]

    er = m.get('expectancy_r')
    if er is not None and m.get('n_closed'):
        if er > 0.3:
            add('success', f'本期每笔期望 {er:+.2f}R，系统正期望，继续保持纪律。')
        elif er > 0:
            add('info', f'本期每笔期望 {er:+.2f}R，接近盈亏平衡，谨慎放大仓位。')
        else:
            add('warning', f'本期每笔期望 {er:+.2f}R，为负——先降仓位，不要试图靠加仓摊平。')

    wr, pf = m.get('win_rate'), m.get('profit_factor')
    if wr is not None and pf is not None and m.get('n_closed', 0) >= 2:
        if wr >= 0.5 and pf < 1:
            add('warning', f'胜率 {wr * 100:.0f}% 但盈利因子 {pf:.2f} < 1：赚小亏大，需要放大盈利单。')
        elif wr < 0.5 and pf >= 1.8:
            add('info', f'胜率仅 {wr * 100:.0f}%，靠 {pf:.2f} 的盈利因子取胜——这是趋势系统的正常形态。')

    ex = m.get('exec_rate')
    if ex is not None and m.get('triggered'):
        if ex >= 1:
            add('success', f'止损执行率 100%（{m["executed"]}/{m["triggered"]}），纪律到位。')
        elif ex >= 0.5:
            add('warning', f'止损执行率 {ex * 100:.0f}%（{m["executed"]}/{m["triggered"]}），有触发未离场的情况。')
        else:
            add('error', f'止损执行率仅 {ex * 100:.0f}%（{m["executed"]}/{m["triggered"]}），纪律已失效，必须复盘。')

    slip = m.get('avg_slip')
    if slip is not None and slip < -0.01:
        add('warning', f'平均滑点 {slip * 100:.1f}%，跳空代价明显——可考虑分批离场降低冲击。')

    gb = m.get('max_giveback')
    if gb is not None and gb > 0.4:
        add('warning', f'最大浮盈回吐 {gb * 100:.0f}%，存在「坐过山车」——注意移动止损的收紧节奏。')

    pc = m.get('process_counts') or {}
    if pc.get('会买不会卖', 0) >= 2:
        add('warning', f'本期 {pc["会买不会卖"]} 笔「会买不会卖」：入场达标、离场失分，优先打磨卖出规则。')
    if pc.get('靠止损救命', 0) >= 2:
        add('warning', f'本期 {pc["靠止损救命"]} 笔「靠止损救命」：入场质量偏低，靠止损兜底。')
    if pc.get('双优', 0) >= 2:
        add('success', f'本期 {pc["双优"]} 笔买点与卖点双达标，可作为模板复用。')

    good, bad = (m.get('good') or {}), (m.get('bad') or {})
    if (good.get('count') or 0) >= 2 and (bad.get('count') or 0) >= 2:
        ga, ba = good.get('avg_r'), bad.get('avg_r')
        if ga is not None and ba is not None and ga - ba > 0.3:
            add('success', f'过程好组平均 {ga:+.2f}R vs 过程差组 {ba:+.2f}R，评分体系有区分度。')
        elif ga is not None and ba is not None:
            add('info', f'过程好组 {ga:+.2f}R 与过程差组 {ba:+.2f}R 差异不明显，评分权重可能需要调整。')

    if m.get('violations'):
        add('error', f'期末仍有 {m["violations"]} 笔持仓处于止损/转弱状态未处理，属于违规持仓。')

    rr = m.get('structural_rr')
    if rr is not None and rr < 2 and m.get('n_closed'):
        add('info', f'当前参数隐含盈亏比 {rr:.2f}:1，低于《以交易为生》建议的 2:1——'
                    f'要么提高止盈倍数，要么收紧初始止损。')

    if not items:
        add('info', '本期没有触发任何规则项，交易按计划执行。')
    return items[:6]


# ==================== 归档 ====================

def _archive(payload: Dict[str, Any]) -> None:
    get_position_repo().save_period_review(payload)


def list_periods(account_id: str, limit: int = 20,
               period: str = 'week') -> List[Dict[str, Any]]:
    """已归档的周期列表（新的在前）"""
    return get_position_repo().list_period_reviews(account_id, limit, period)
