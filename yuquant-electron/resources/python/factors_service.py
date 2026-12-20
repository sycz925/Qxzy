#!/usr/bin/env python3
"""桌面端 factors_service.py（部分移植）：照搬上游 app/server/services/factors_service.py
的 get_pe_ttm_by_date（市场信号/情绪温度用到）。

上游其余部分（预计算后台任务、对比任务、个股诊断 API 辅助）已在 data_maintenance.py /
list_pages.py / calendar_data.py 中按等价逻辑实现。
"""
import logging
from typing import Optional

from calendar_db import get_db

logger = logging.getLogger(__name__)


def get_pe_ttm_by_date(code: str, date: str) -> Optional[float]:
    """按日期查 PE_TTM，找不到则回退到最近月份的数据"""
    db = get_db()
    # 精确匹配
    doc = db['index_pe_daily'].find_one({'code': code, 'date': date}, {'_id': 0, 'pe_ttm': 1})
    if doc:
        return doc['pe_ttm']
    # 回退：取 <= date 的最近一条
    doc = db['index_pe_daily'].find_one(
        {'code': code, 'date': {'$lte': date}},
        sort=[('date', -1)],
        projection={'_id': 0, 'pe_ttm': 1},
    )
    return doc['pe_ttm'] if doc else None

# ========== PE 同步后台任务 ==========

def _run_sync_pe(task_id: str, token: str, is_external: bool = False):
    """用 legulegu token 更新指数最新 PE_TTM（整体法滚动市盈率 addTtmPe）

    同时写 index_basics.pe_ttm（兜底）与 index_pe_daily（当日值）。
    返回 {'total', 'success', 'invalid_token', 'results'}。
    """
    import time
    from calendar_repos import get_task_manager

    db = get_db()
    tm = get_task_manager()

    def _safe_update_progress(**kwargs):
        if is_external:
            kwargs.pop('total_count', None)
            kwargs.pop('completed_count', None)
        tm.update_task_progress(task_id, **kwargs)

    try:
        from legulegu_service import create_legulegu_session
        _safe_update_progress(current_stock_name="获取CSRF...")
        session = create_legulegu_session()

        # 指数类接口取 addTtmPe（整体法滚动市盈率，即标准 PE_TTM）；
        # 000001 / 399106 用市场整体平均市盈率，880003 用平均市盈率TTM
        PE_ENDPOINTS = {
            '000001': ('/api/stock-data/market-pe', {'marketId': 1}, 'pe'),
            '399106': ('/api/stock-data/market-pe', {'marketId': 2}, 'pe'),
            '399006': ('/api/stockdata/index-basic-pe', {'indexCode': '399006.SZ'}, 'addTtmPe'),
            '000688': ('/api/stockdata/index-basic-pe', {'indexCode': '000688.SH'}, 'addTtmPe'),
            '000922': ('/api/stockdata/index-basic-pe', {'indexCode': '000922.CSI'}, 'addTtmPe'),
            '880823': ('/api/stockdata/index-basic-pe', {'indexCode': '000901.LG'}, 'addTtmPe'),
            '000300': ('/api/stockdata/index-basic-pe', {'indexCode': '000300.SH'}, 'addTtmPe'),
            '000016': ('/api/stockdata/index-basic-pe', {'indexCode': '000016.SH'}, 'addTtmPe'),
            '000905': ('/api/stockdata/index-basic-pe', {'indexCode': '000905.SH'}, 'addTtmPe'),
            '000852': ('/api/stockdata/index-basic-pe', {'indexCode': '000852.SH'}, 'addTtmPe'),
            '000906': ('/api/stockdata/index-basic-pe', {'indexCode': '000906.SH'}, 'addTtmPe'),
            '000903': ('/api/stockdata/index-basic-pe', {'indexCode': '000903.SH'}, 'addTtmPe'),
            '000010': ('/api/stockdata/index-basic-pe', {'indexCode': '000010.SH'}, 'addTtmPe'),
            '000009': ('/api/stockdata/index-basic-pe', {'indexCode': '000009.SH'}, 'addTtmPe'),
            '000015': ('/api/stockdata/index-basic-pe', {'indexCode': '000015.SH'}, 'addTtmPe'),
            '399324': ('/api/stockdata/index-basic-pe', {'indexCode': '399324.SZ'}, 'addTtmPe'),
            '399330': ('/api/stockdata/index-basic-pe', {'indexCode': '399330.SZ'}, 'addTtmPe'),
            '399673': ('/api/stockdata/index-basic-pe', {'indexCode': '399673.SZ'}, 'addTtmPe'),
            '880003': ('/api/stock-data/market-ttm-lyr', {'marketId': 5}, 'averagePETTM'),
        }

        index_cursor = db['index_basics'].find({'is_disable': {'$ne': True}}, {'_id': 0, 'code': 1, 'name': 1})
        enabled_indices = {c['code']: c['name'] for c in index_cursor}

        to_sync = [(code, name) for code, name in enabled_indices.items() if code in PE_ENDPOINTS]
        total = len(to_sync)
        results = {}
        success_count = 0
        invalid_token = False

        for i, (code, name) in enumerate(to_sync):
            if tm.is_cancelled(task_id):
                break
            path, params, pe_field = PE_ENDPOINTS[code]
            tm.update_task_progress(
                task_id, current_stock=code,
                current_stock_name=f"同步 {name} PE...",
                total_count=total, completed_count=i,
            )
            time.sleep(1)
            try:
                r = session.get(
                    f'https://legulegu.com{path}',
                    params={**params, 'token': token},
                    timeout=15
                )
                if r.status_code == 401:
                    invalid_token = True
                    logger.warning('[PE] legulegu token 无效或已过期，停止本次指数 PE 更新')
                    break
                if r.status_code != 200 or not r.text.strip().startswith('{'):
                    continue
                data = r.json()
                d = data.get('data', {})
                pe_val = None
                pe_date = None
                if isinstance(d, dict):
                    pe_val = d.get(pe_field)
                    pe_date = d.get('date')
                elif isinstance(d, list) and d:
                    pe_val = d[-1].get(pe_field)
                    pe_date = d[-1].get('date')
                if pe_val and pe_date:
                    pe_val = round(float(pe_val), 2)
                    date_str = str(pe_date).replace('-', '')[:8]
                    db['index_basics'].update_one(
                        {'code': code},
                        {'$set': {'pe_ttm': pe_val}},
                        upsert=True,
                    )
                    db['index_pe_daily'].update_one(
                        {'code': code, 'date': date_str},
                        {'$set': {'code': code, 'date': date_str, 'pe_ttm': pe_val}},
                        upsert=True,
                    )
                    results[code] = {'name': name, 'pe_ttm': pe_val, 'date': date_str}
                    success_count += 1
            except Exception as e:
                logger.warning(f"[PE] {name}({code}) 同步失败: {e}")

        msg = f"PE同步完成 ({success_count}/{total})"
        if invalid_token:
            msg = f"PE同步：Token 无效或已过期 ({success_count}/{total})"
        tm.update_task_progress(
            task_id, current_stock_name=msg,
            total_count=total, completed_count=total,
        )
        if not is_external:
            tm.complete_task(task_id, msg)

        return {
            'total': total,
            'success': success_count,
            'invalid_token': invalid_token,
            'results': results,
        }

    except Exception as e:
        logger.error(f"PE同步失败: {e}")
        if not is_external:
            tm.fail_task(task_id, str(e)[:200])
        raise


# ========== 历史 PE_TTM 同步（akshare） ==========

# akshare 函数 → (index_code, akshare_symbol) 映射
# 仅保留 akshare 能拿到的指数；000688 科创50 / 399006 创业板指 改为由 legulegu
# index-basic-pe 的 addTtmPe 提供（akshare 的「科创版」「创业板」是板块整体市盈率，不是指数 PE）
_PE_AKSHARE_MAP = {
    '000001': ('stock_market_pe_lg', '上证'),
    '399106': ('stock_market_pe_lg', '深证'),
    '000300': ('stock_index_pe_lg', '沪深300'),
    '000016': ('stock_index_pe_lg', '上证50'),
    '000905': ('stock_index_pe_lg', '中证500'),
    '000852': ('stock_index_pe_lg', '中证1000'),
}


def sync_pe_historical(task_id: str = None, is_external: bool = False):
    """用 akshare 同步历史 PE_TTM 到 index_pe_daily 集合（月频数据）

    先抓取，抓取成功的数据按 (code, date) upsert；某个指数抓取失败不会清空
    其它指数或已有数据（旧实现是先 drop 整个集合再抓取，网络失败会把数据清零）。
    返回 {'total', 'success'}。
    """
    import akshare as ak
    from calendar_db import UpdateOne
    from calendar_repos import get_task_manager

    db = get_db()
    tm = get_task_manager() if task_id else None
    coll = db['index_pe_daily']

    try:
        coll.create_index([('code', 1), ('date', 1)], unique=True)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[PE历史] 创建索引失败: {e}")

    total = len(_PE_AKSHARE_MAP)
    success = 0

    for i, (code, (func_name, symbol)) in enumerate(_PE_AKSHARE_MAP.items()):
        if task_id and tm and tm.is_cancelled(task_id):
            break
        if tm:
            tm.update_task_progress(
                task_id,
                current_stock_name=f"同步 {symbol} PE历史...",
                total_count=total, completed_count=i,
            )
        try:
            fn = getattr(ak, func_name)
            df = fn(symbol=symbol)
            if df is None or df.empty:
                continue

            if func_name == 'stock_market_pe_lg':
                date_col = '日期'
                pe_col = '平均市盈率' if '平均市盈率' in df.columns else '市盈率'
            else:
                date_col, pe_col = '日期', '滚动市盈率'

            docs = []
            for _, row in df.iterrows():
                date_str = str(row[date_col]).replace('-', '')[:8]
                pe_val = row[pe_col]
                if pe_val and not (isinstance(pe_val, float) and pe_val != pe_val):
                    docs.append({
                        'code': code,
                        'date': date_str,
                        'pe_ttm': round(float(pe_val), 2),
                    })
            if docs:
                ops = [UpdateOne({'code': d['code'], 'date': d['date']},
                                 {'$set': d}, upsert=True) for d in docs]
                coll.bulk_write(ops, ordered=False)
                success += 1
        except Exception as e:
            logger.warning(f"[PE历史] {symbol}({code}) 同步失败: {e}")

    if tm:
        tm.update_task_progress(
            task_id,
            current_stock_name=f"PE历史同步完成 ({success}/{total})",
            total_count=total, completed_count=total,
        )
    if task_id and not is_external:
        tm.complete_task(task_id, f"PE历史同步完成，{success}/{total}个指数")
    logger.info(f"[PE历史] 同步完成: {success}/{total}")
    return {'total': total, 'success': success}


# ========== 上游 factors_service 预计算（照搬 tag 1.0.1 _exchange_amount_sums + _run_precompute_base_for_date）==========
# 桌面适配：仅 import 替换（app.data.db→calendar_db 等）；算法/字段/写库语义逐字保持。
# 这是写 base_data_daily.is_final 水位的关键路径（缺口检测 latest_complete_date 依赖它）。
def _exchange_amount_sums(db, trade_date: str):
    """按交易所前缀汇总个股成交额（沪=6*，深=0/1/2/3*）。

    用作「指数成交额缺失」时的兜底：实测正常日与 index_daily.amount 的误差约 0.02%
    （2026-11-05 沪 9795.3 vs 9797.1 亿、深 11380.3 vs 11382.4 亿）。
    """
    agg = list(db['stock_daily'].aggregate([
        {'$match': {'trade_date': trade_date, 'close': {'$gt': 0}}},
        {'$group': {'_id': {'$substrBytes': ['$stock_code', 0, 1]}, 'amt': {'$sum': '$amount'}}},
    ]))
    sh = sum(r.get('amt') or 0 for r in agg if r.get('_id') == '6')
    sz = sum(r.get('amt') or 0 for r in agg if r.get('_id') in ('0', '1', '2', '3'))
    return round(sh, 2), round(sz, 2)



def _run_precompute_base_for_date(task_id: str, target_date: str, is_external: bool = False,
                                  timings=None):
    """按指定日期预计算 base_data_daily + market_daily

    timings: 可选 StepTimings，回填各子项耗时（基础指标/涨跌家数/成交额/overview/...）
    """
    from calendar_repos import get_task_manager
    from market_data_service import _compute_realtime
    from market_signals import generate_market_overview
    from market_sectors import analyze_new_high_blocks
    from datetime import datetime as _dt
    from zoneinfo import ZoneInfo
    import time as _pt

    tm = get_task_manager()

    def _mark(name, started):
        if timings is not None:
            try:
                timings.record(name, _pt.perf_counter() - started, ok=True)
            except Exception:
                pass

    def _safe_update_progress(**kwargs):
        """安全更新进度，外部任务不更新total_count和completed_count"""
        if is_external:
            kwargs.pop('total_count', None)
            kwargs.pop('completed_count', None)
        tm.update_task_progress(task_id, **kwargs)
    try:
        db = get_db()

        # 判断是否是盘后：历史日期始终是盘后，今天根据当前时间判断
        now_bj = _dt.now(ZoneInfo('Asia/Shanghai'))
        today_str = now_bj.strftime('%Y%m%d')
        if target_date == today_str:
            is_market_closed = now_bj.hour > 15 or (now_bj.hour == 15 and now_bj.minute >= 30)
        else:
            is_market_closed = True  # 历史日期始终是盘后

        # ---- Step 1: base_data_daily ----
        _safe_update_progress( current_stock_name=f"计算 {target_date} CR5/CR10/MA/NH-NL...")

        merged_row = {'date': target_date, 'is_final': is_market_closed}
        for dtype in ['cr5', 'cr10', 'ma', 'nh-nl', 'bti']:
            _t_dtype = _pt.perf_counter()
            try:
                row = _compute_realtime(dtype, target_date)
                if row:
                    for k, v in row.items():
                        if k not in ('date', 'is_final'):
                            merged_row[k] = v
            except Exception as e:
                logger.warning(f"[预计算] {dtype} 失败: {e}")
            _mark(f'基础指标:{dtype}', _t_dtype)

        # ---- 涨跌家数 ----
        _safe_update_progress( current_stock_name=f"计算 {target_date} 涨跌家数...")
        _t_counts = _pt.perf_counter()
        try:
            stock_pipeline = [
                {'$match': {'trade_date': target_date, 'close': {'$gt': 0}}},
                {'$group': {
                    '_id': None,
                    'up_count': {'$sum': {'$cond': [{'$gt': ['$chg_pct', 0]}, 1, 0]}},
                    'down_count': {'$sum': {'$cond': [{'$lt': ['$chg_pct', 0]}, 1, 0]}},
                }}
            ]
            stock_stats = list(db['stock_daily'].aggregate(stock_pipeline))
            if stock_stats:
                merged_row['up_count'] = stock_stats[0]['up_count']
                merged_row['down_count'] = stock_stats[0]['down_count']
        except Exception as e:
            logger.warning(f"[预计算] 涨跌家数失败: {e}")
        _mark('涨跌家数', _t_counts)

        # ---- 总成交额（上证+深综）----
        _safe_update_progress( current_stock_name=f"计算 {target_date} 总成交额...")
        _t_amt = _pt.perf_counter()
        try:
            index_amounts = list(db['index_daily'].find(
                {'trade_date': target_date, 'stock_code': {'$in': ['000001', '399106']}},
                {'_id': 0, 'amount': 1}
            ))
            merged_row['total_amount'] = round(sum(d.get('amount', 0) for d in index_amounts), 2)
            # 兜底：指数成交额缺失（akshare 新浪源只给成交量、amount 恒为 0）时，
            # 用个股成交额按交易所前缀汇总近似，避免 total_amount=0 传到日历快照
            if not merged_row['total_amount']:
                sh, sz = _exchange_amount_sums(db, target_date)
                if sh or sz:
                    merged_row['total_amount'] = round(sh + sz, 2)
                    logger.warning(
                        f"[预计算] {target_date} 指数成交额缺失，已用个股成交额汇总兜底: "
                        f"沪 {sh / 1e8:.1f}亿 + 深 {sz / 1e8:.1f}亿"
                    )
        except Exception as e:
            logger.warning(f"[预计算] 总成交额失败: {e}")
        _mark('总成交额', _t_amt)

        # upsert 到 base_data_daily
        _t_base_write = _pt.perf_counter()
        db['base_data_daily'].update_one(
            {'date': target_date},
            {'$set': merged_row},
            upsert=True
        )
        _mark('写base_data', _t_base_write)

        _safe_update_progress( current_stock=50, current_stock_name=f"{target_date} base_data_daily 完成")

        # ---- Step 2: market_daily ----
        _safe_update_progress( current_stock=50, current_stock_name=f"计算 {target_date} overview/signals/new_high...")

        _t_overview = _pt.perf_counter()
        overview = generate_market_overview(target_date)
        overview_clean = {k: v for k, v in overview.items() if k not in ('style',)}
        _mark('overview', _t_overview)

        # 补充各指数成交额数据
        _t_idx_amt = _pt.perf_counter()
        try:
            indices = overview_clean.get('indices', [])
            if indices:
                index_codes = [idx['code'] for idx in indices if idx.get('code')]
                yesterday_candidates = [d for d in sorted(db['index_daily'].distinct('trade_date'), reverse=True) if d < target_date]
                yesterday = yesterday_candidates[0] if yesterday_candidates else None

                today_idx = {d['stock_code']: d for d in db['index_daily'].find(
                    {'stock_code': {'$in': index_codes}, 'trade_date': target_date},
                    {'_id': 0, 'stock_code': 1, 'amount': 1}
                )}
                yest_idx = {}
                if yesterday:
                    yest_idx = {d['stock_code']: d for d in db['index_daily'].find(
                        {'stock_code': {'$in': index_codes}, 'trade_date': yesterday},
                        {'_id': 0, 'stock_code': 1, 'amount': 1}
                    )}

                vol_map = {}
                for code in index_codes:
                    rows = list(db['index_daily'].find(
                        {'stock_code': code},
                        {'_id': 0, 'amount': 1}
                    ).sort('trade_date', -1).limit(20))
                    vol_map[code] = [d.get('amount', 0) or 0 for d in rows]

                for idx in indices:
                    code = idx.get('code', '')
                    today_amt = today_idx.get(code, {}).get('amount', 0) or 0
                    yest_amt = yest_idx.get(code, {}).get('amount', 0) or 0
                    amounts = vol_map.get(code, [])
                    ma5 = round(sum(amounts[:5]) / min(len(amounts), 5) / 1e8, 1) if amounts else 0
                    ma20 = round(sum(amounts[:20]) / min(len(amounts), 20) / 1e8, 1) if amounts else 0
                    idx['amount_today'] = round(today_amt / 1e8, 1) if today_amt else 0
                    idx['amount_yesterday'] = round(yest_amt / 1e8, 1) if yest_amt else 0
                    idx['amount_ma5'] = ma5
                    idx['amount_ma20'] = ma20
        except Exception as e:
            logger.warning(f"[预计算] 成交额补充失败: {e}")
        _mark('指数成交额补充', _t_idx_amt)

        _safe_update_progress( current_stock=60, current_stock_name=f"计算 {target_date} 新高板块...")

        _t_nh = _pt.perf_counter()
        nh_result = analyze_new_high_blocks(target_date)
        _mark('新高板块', _t_nh)
        _safe_update_progress( current_stock=75, current_stock_name=f"计算 {target_date} 低位潜力板块...")

        from market_sectors import analyze_low_position_sectors
        _t_lps = _pt.perf_counter()
        lps_result = analyze_low_position_sectors(target_date)
        _mark('低位潜力板块', _t_lps)
        _safe_update_progress( current_stock=80, current_stock_name=f"计算 {target_date} 异动活跃板块...")

        from market_sectors import analyze_active_sectors
        _t_act = _pt.perf_counter()
        active_result = analyze_active_sectors(target_date)
        _mark('异动活跃板块', _t_act)
        _safe_update_progress( current_stock=90, current_stock_name=f"落库 {target_date} market_daily...")

        # 计算分组统计
        group_stats = {}
        _t_grp = _pt.perf_counter()
        try:
            from market_analysis import _quantile_groups

            enabled_stock_codes = set(
                doc['stock_code'] for doc in db['stock_basics'].find(
                    {'is_disable': {'$ne': True}},
                    {'_id': 0, 'stock_code': 1}
                )
            )
            today_stocks = {d['stock_code']: d for d in db['stock_daily'].find(
                {'trade_date': target_date, 'close': {'$gt': 0}, 'amount': {'$gt': 0},
                 'stock_code': {'$in': list(enabled_stock_codes)}},
                {'_id': 0, 'stock_code': 1, 'close': 1, 'amount': 1, 'chg_pct': 1,
                 'rps_10': 1, 'rps_20': 1, 'rps_50': 1, 'rps_120': 1, 'rps_250': 1}
            )}

            float_mv_map = {}
            # ⚠ 腾讯接口给的是「当前」流通市值：
            #   - 对历史日期来说口径错误（会把今天的市值塞进 2014 年的分组统计）
            #   - 而且每天要发一次 2000+ 只的 HTTP 批量请求，是历史预计算的主要耗时（实测 ~13s/天）
            # 所以只有「当天」才走接口；历史日期统一用「流通股本 × 当日收盘」估算。
            use_live_mv = (target_date == today_str)
            try:
                if not use_live_mv:
                    raise RuntimeError('历史日期不走腾讯实时接口')
                from tencent_mv import get_float_mv_batch
                stock_codes = list(today_stocks.keys())
                float_mv_map = get_float_mv_batch(stock_codes)
            except Exception as e:
                if use_live_mv:
                    logger.warning(f"腾讯接口获取流通市值失败: {e}")
                for doc in db['stock_basics'].find(
                    {'stock_code': {'$in': list(today_stocks.keys())}},
                    {'_id': 0, 'stock_code': 1, 'liutongguben': 1}
                ):
                    if doc.get('liutongguben'):
                        row = today_stocks.get(doc['stock_code'], {})
                        if row.get('close'):
                            float_mv_map[doc['stock_code']] = round(doc['liutongguben'] * row['close'] / 1e8, 2)

            merged = []
            for code, row in today_stocks.items():
                chg_pct = row.get('chg_pct')
                if chg_pct is not None:
                    float_mv = float_mv_map.get(code, 0)
                    merged.append({
                        'chg_pct': chg_pct,
                        'close': row['close'],
                        'amount': row['amount'],
                        'rps': row.get('rps_20'),
                        'float_mv': float_mv,
                    })

            if merged:
                rps_data = [{'chg_pct': d['chg_pct'], 'sort_val': d['rps']} for d in merged if d.get('rps') is not None and d.get('rps') > 0]
                group_stats['rps_stats'] = _quantile_groups(rps_data, n_groups=20)

                amount_data = [{'chg_pct': d['chg_pct'], 'sort_val': d['amount']} for d in merged]
                group_stats['amount_stats'] = _quantile_groups(amount_data, n_groups=20)

                price_data = [{'chg_pct': d['chg_pct'], 'sort_val': d['close']} for d in merged]
                group_stats['price_stats'] = _quantile_groups(price_data, n_groups=20)

                mv_data = [{'chg_pct': d['chg_pct'], 'sort_val': d['float_mv']} for d in merged if d.get('float_mv', 0) > 0]
                group_stats['float_mv_stats'] = _quantile_groups(mv_data, n_groups=20)

        except Exception as e:
            logger.warning(f"计算分组统计失败: {e}")
        _mark('分组统计', _t_grp)

        # 落库 market_daily
        _t_mwrite = _pt.perf_counter()
        db['market_daily'].update_one(
            {'trade_date': target_date},
            {
                '$set': {
                    'overview': overview_clean,
                    'new_high': {
                        'total_count': nh_result.get('total_new_high_count', 0),
                        'clusters': nh_result.get('industry_clusters', [])[:10],
                        'interpretation': nh_result.get('interpretation'),
                    },
                    'low_position_sectors': lps_result.get('sectors', []),
                    'active_sectors': active_result.get('sectors', []),
                    'group_stats': group_stats,
                    'compute_time': _dt.now().isoformat(),
                    'is_final': is_market_closed,
                },
                '$unset': {
                    'signals': '',
                }
            },
            upsert=True,
        )
        _mark('写market_daily', _t_mwrite)

        _safe_update_progress( current_stock=100, current_stock_name=f"{target_date} 预计算完成")
        if not is_external:
            tm.complete_task(task_id, f"{target_date} 基础数据预计算完成")

    except Exception as e:
        logger.error(f"预计算失败: {e}")
        tm.fail_task(task_id, str(e)[:200])


