#!/usr/bin/env python3
"""
ETF 因子引擎（桌面端精简版）

从 SQLite 读取 ETF 日线，计算：
- MA（5/10/20/50/120/250）
- 成交量均线 vol_ma（5/10/20/50）
- 区间涨幅 chg_5d/10d/20d/50d/120d/250d
- RPS（10/20/50/120/250）百分位排名
- 52 周高低点

设计：纯 Python 标准库实现（无需 numpy/pandas），便于打包；
      移植自上游 app/engine/factor_engine.py，保持计算口径一致。
"""

import math
from typing import Dict, List, Any, Callable

# 照搬 YuQuant app/engine/factor_engine.py 的计算口径：
# MA/VOL_MA 用 numpy.mean（浮点累积顺序与 sum()/p 不同，逐值对拍会差 0.001），
# RPS 用 numpy.argsort + rank_positions（上游 _build_rps_ops 的精确写法；
# 同值并列时 argsort 的分配顺序与 Python 稳定排序不同，必须照搬）。
import numpy as np

MA_PERIODS = [10, 20, 50, 120, 250]  # 对齐 YuQuant factor_engine.py:45
VOL_MA_PERIODS = [5, 10, 20, 50]
CHG_PERIODS = [5, 10, 20, 50, 120, 250]
RPS_MAP = {'chg_10d': 'rps_10', 'chg_20d': 'rps_20', 'chg_50d': 'rps_50',
           'chg_120d': 'rps_120', 'chg_250d': 'rps_250'}
ROUND_DECIMALS = 3  # ETF 保留3位小数


def _r(val, nd=ROUND_DECIMALS):
    """安全四舍五入：None/NaN/Inf 返回 None"""
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, nd)
    except (ValueError, TypeError):
        return None


def compute_etf_factors(rows: List[Dict],
                        progress: Callable = None) -> Dict[str, Any]:
    """计算全部 ETF 因子，返回需要 UPDATE 的记录列表。

    rows: etf_daily 的记录（code, trade_date, close, vol），按 code+trade_date 升序
    返回: {"updates": [{"code","trade_date", <因子字段...>}...], "codes": n, "dates": n}
    """
    if progress:
        progress('加载数据', 0, 100)

    by_code: Dict[str, List[Dict]] = {}
    for r in rows:
        if r.get('close') is None or float(r['close']) <= 0:
            continue
        by_code.setdefault(r['stock_code'], []).append(r)

    for code in by_code:
        by_code[code].sort(key=lambda x: str(x['trade_date']))

    updates: List[Dict] = []
    total = len(by_code)
    for idx, (code, series) in enumerate(by_code.items()):
        if progress and idx % 20 == 0:
            progress(f'计算因子 {idx+1}/{total}', idx, total)

        n = len(series)
        closes = np.asarray([float(r['close']) for r in series], dtype='float64')
        vols = np.asarray([float(r['vol']) if r.get('vol') is not None else 0.0
                           for r in series], dtype='float64')
        dates = [r['trade_date'] for r in series]

        # 52 周滚动高低
        hi52 = _rolling_extreme(closes, 250, 'max')
        lo52 = _rolling_extreme(closes, 250, 'min')

        for i in range(n):
            rec: Dict[str, Any] = {'stock_code': code, 'trade_date': dates[i]}

            # 涨跌幅
            if i >= 1 and closes[i - 1] > 0:
                rec['chg_pct'] = _r((closes[i] - closes[i - 1]) / closes[i - 1] * 100, 2)

            # 均线（照搬上游 np.mean，不用 sum()/p）
            for p in MA_PERIODS:
                if i >= p - 1:
                    rec[f'ma{p}'] = _r(np.mean(closes[i - p + 1:i + 1]))

            # 成交量均线（照搬上游 np.mean）
            for p in VOL_MA_PERIODS:
                if i >= p - 1:
                    rec[f'vol_ma{p}'] = _r(np.mean(vols[i - p + 1:i + 1]), 2)

            # 区间涨幅
            for p in CHG_PERIODS:
                if i >= p and closes[i - p] > 0:
                    rec[f'chg_{p}d'] = _r((closes[i] - closes[i - p]) / closes[i - p] * 100, 2)

            # 52 周高低
            rec['high_52w'] = _r(hi52[i])
            rec['low_52w'] = _r(lo52[i])

            updates.append(rec)

    if progress:
        progress('计算 RPS', 90, 100)

    # RPS：按交易日对每个 chg_* 字段做横截面百分位排名
    _apply_rps(updates)

    dates_set = {u['trade_date'] for u in updates}
    return {
        'updates': updates,
        'codes': len(by_code),
        'dates': len(dates_set),
        'records': len(updates),
    }


def _rolling_extreme(values, window: int, mode: str) -> List[float]:
    """滚动极值（不足窗口时用已有数据）；照搬上游 factor_engine.rolling_extremes
    的 pandas rolling(window, min_periods=1).max()/min() 语义（用 np.max/np.min）。"""
    out = []
    for i in range(len(values)):
        lo = max(0, i - window + 1)
        seg = values[lo:i + 1]
        out.append(float(np.max(seg)) if mode == 'max' else float(np.min(seg)))
    return out


def _apply_rps(updates: List[Dict]):
    """横截面 RPS 百分位（1-100）——照搬上游 factor_engine._build_rps_ops：
    valid_mask = ~isnan(vals) & (vals != 0)；argsort → rank_positions →
    np.round(pos/count*100).astype(int) → clip(1,100)。
    同值并列必须用 np.argsort 的分配顺序（quicksort 不稳定），不能用 Python 稳定排序。
    """
    from collections import defaultdict
    by_date: Dict[str, List[Dict]] = defaultdict(list)
    for u in updates:
        by_date[u['trade_date']].append(u)

    for date, recs in by_date.items():
        for chg_field, rps_field in RPS_MAP.items():
            codes = [r['stock_code'] for r in recs]
            vals = np.array([r.get(chg_field) for r in recs], dtype=float)
            valid_mask = ~np.isnan(vals) & (vals != 0)
            valid_count = int(valid_mask.sum())
            if valid_count == 0:
                continue
            valid_indices = np.where(valid_mask)[0]
            valid_vals = vals[valid_mask]
            sorted_idx = np.argsort(valid_vals)
            rank_positions = np.empty_like(sorted_idx)
            rank_positions[sorted_idx] = np.arange(1, len(sorted_idx) + 1)
            ranks = np.round(rank_positions / valid_count * 100).astype(int)
            ranks = np.clip(ranks, 1, 100)
            for pos, i in enumerate(valid_indices):
                recs[i][rps_field] = int(ranks[pos])


def build_update_ops(updates: List[Dict]) -> List[Dict]:
    """把因子结果转成 db:transaction 需要的 SQL 操作列表"""
    fields = ['chg_pct', 'high_52w', 'low_52w']
    fields += [f'ma{p}' for p in MA_PERIODS]
    fields += [f'vol_ma{p}' for p in VOL_MA_PERIODS]
    fields += [f'chg_{p}d' for p in CHG_PERIODS]
    fields += list(RPS_MAP.values())

    ops = []
    for u in updates:
        sets = [f'{f}=?' for f in fields if f in u]
        if not sets:
            continue
        params = [u[f] for f in fields if f in u]
        params += [u['stock_code'], u['trade_date']]
        sql = f"UPDATE etf_daily SET {', '.join(sets)} WHERE stock_code=? AND trade_date=?"
        ops.append({'sql': sql, 'params': params})
    return ops
