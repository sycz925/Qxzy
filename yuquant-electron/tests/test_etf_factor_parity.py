#!/usr/bin/env python3
"""ETF 因子**数据级**对拍：上游代码口径 ↔ 桌面 etf_engine（同一输入重算）。

强制依据 AGENTS.md 铁律 7：算法改动必须有“同一固定输入，上游 vs 桌面输出一致”的证据。
本测试从上游实际 MongoDB（只读）读取真实 ETF 日线作为**固定输入**，
分别用①上游 `factor_engine.py` 的实际计算口径（numpy 精确复刻）与
②桌面 `python/etf_engine.py` 重算，逐值比对。

为什么不与上游库里已落库的因子值直接比：
上游 ETf 历史存在数据源切换/增量计算残留（例如 510300 的 20200730 chg_pct=49.02，
但当前 close 序列重算为 -0.71），库内历史值并非全部由当前序列算出；
按铁律 1「以实际代码为准」，算法对拍应与代码口径比，库值仅作参考。

用法（需 pymongo 与 numpy，用 YuQuant venv）：
    /Users/yubo/Desktop/work/study/YuQuant/venv/bin/python tests/test_etf_factor_parity.py
"""
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))
import etf_engine as desk  # noqa: E402

MONGO_URI = os.getenv('MONGODB_URI', 'mongodb://localhost:27017/')
MONGO_DB = os.getenv('MONGODB_DB_NAME', 'yuquant')

PASS = 0
FAIL = 0


def check(name, ok, detail=''):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f'  ✅ {name}')
    else:
        FAIL += 1
        print(f'  ❌ {name}  {detail}')


def close(a, b, tol=1e-9):
    if a is None or b is None:
        return a is None and b is None
    try:
        return abs(float(a) - float(b)) <= tol
    except (ValueError, TypeError):
        return False


def upstream_derived(series):
    """上游 factor_engine.py:calculate_derived_fields 中纯计算部分的精确复刻。
    输入：同一 code 的日线（按 trade_date 升序）；返回 {date: 因子 dict}。
    """
    import numpy as np
    closes = np.asarray([float(r['close']) for r in series], dtype='float64')
    vols = np.asarray([float(r['vol']) if r.get('vol') is not None else 0.0
                       for r in series], dtype='float64')
    dates = [str(r['trade_date']) for r in series]
    out = {}
    for i in range(len(series)):
        rec = {}
        if i >= 1 and closes[i - 1] > 0:
            rec['chg_pct'] = round((closes[i] - closes[i - 1]) / closes[i - 1] * 100, 2)
        for p in desk.MA_PERIODS:
            if i >= p - 1:
                rec[f'ma{p}'] = round(float(np.mean(closes[i - p + 1:i + 1])), 3)
        for p in desk.VOL_MA_PERIODS:
            if i >= p - 1:
                rec[f'vol_ma{p}'] = round(float(np.mean(vols[i - p + 1:i + 1])), 2)
        for p in desk.CHG_PERIODS:
            if i >= p and closes[i - p] > 0:
                rec[f'chg_{p}d'] = round((closes[i] - closes[i - p]) / closes[i - p] * 100, 2)
        lo = max(0, i - 250 + 1)
        rec['high_52w'] = round(float(np.max(closes[lo:i + 1])), 3)
        rec['low_52w'] = round(float(np.min(closes[lo:i + 1])), 3)
        out[dates[i]] = rec
    return out


def main():
    try:
        from pymongo import MongoClient
        import numpy  # noqa: F401
    except ImportError as e:
        print(f'❌ 需要 pymongo/numpy，请用 YuQuant venv 运行: {e}')
        return 1

    coll = MongoClient(MONGO_URI, serverSelectionTimeoutMS=8000)[MONGO_DB]['etf_daily']

    # 固定样本：历史最长的 ETF（510300）完整历史
    code = '510300'
    raw = list(coll.find(
        {'stock_code': code, 'close': {'$gt': 0}},
        {'_id': 0, 'stock_code': 1, 'trade_date': 1, 'close': 1, 'vol': 1},
    ).sort('trade_date', 1))
    print(f'样本: {code}, {len(raw)} 条, {raw[0]["trade_date"]} ~ {raw[-1]["trade_date"]}')
    if len(raw) < 260:
        print('❌ 样本不足 260 条')
        return 1

    up = upstream_derived(raw)
    dres = desk.compute_etf_factors([dict(r) for r in raw])
    dby = {u['trade_date']: u for u in dres['updates']}

    fields = ['chg_pct', 'ma10', 'ma20', 'ma50', 'ma120', 'ma250',
              'vol_ma5', 'vol_ma10', 'vol_ma20', 'vol_ma50',
              'chg_5d', 'chg_10d', 'chg_20d', 'chg_50d', 'chg_120d', 'chg_250d',
              'high_52w', 'low_52w']
    print('\n[1] 派生字段逐值对拍（上游代码口径 vs 桌面重算）')
    for f in fields:
        mism = []
        for d, urec in up.items():
            uv = urec.get(f)
            if uv is None:
                continue  # 上游该日历史不足，本就不应计算
            dv = dby[d].get(f)
            if not close(uv, dv) and len(mism) < 3:
                mism.append((d, uv, dv))
        check(f'{f}: {len(up)} 个交易日', not mism, f'不一致样例: {mism}')

    print('\n[2] RPS 口径对拍（上游真实 _build_rps_ops vs 桌面同口径复刻）')
    target = raw[-1]['trade_date']
    day = list(coll.find({'trade_date': target, 'close': {'$gt': 0}},
                         {'_id': 0, 'stock_code': 1, 'trade_date': 1,
                          'chg_10d': 1, 'chg_20d': 1, 'chg_50d': 1,
                          'chg_120d': 1, 'chg_250d': 1}))
    print(f'  横截面 {target}: {len(day)} 只 ETF')
    sys.path.insert(0, '/Users/yubo/Desktop/work/study/YuQuant')
    try:
        from app.engine.factor_engine import FactorEngine
        for chg_field, rps_field in desk.RPS_MAP.items():
            ops = FactorEngine._build_rps_ops(day, {chg_field: rps_field}, target)
            up_map = {}
            for op in ops:
                rank = op._doc['$set'].get(rps_field)
                for c in op._filter['stock_code']['$in']:
                    up_map[c] = rank
            # 直接调用桌面 _apply_rps（已照搬上游 numpy 写法）
            import copy
            desk_day = [dict(d) for d in day]
            desk._apply_rps(desk_day)
            mine = {}
            for rec in desk_day:
                if rec.get(rps_field) is not None:
                    mine[rec['stock_code']] = rec[rps_field]
            diff = sum(1 for c, v in up_map.items() if mine.get(c) != v)
            check(f'{rps_field}: {len(up_map)} 只 rank 一致', diff == 0, f'差异 {diff}')
    except Exception as e:
        check('导入并调用上游 FactorEngine', False, str(e))

    print(f'\n结果: {PASS} 通过, {FAIL} 失败')
    return 0 if FAIL == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
