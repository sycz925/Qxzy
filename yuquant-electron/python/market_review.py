#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/api/market_review.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""
市场复盘数据 API
提供全栈量化复盘报告所需的数据
盘后预计算落库，后续直接读取
"""
import logging
import threading
from typing import Dict, Any, List, Optional
from datetime import datetime as _dt, timedelta

from calendar_repos import APIRouter, HTTPException, Query

from calendar_repos import get_index_repo, get_market_review_repo, get_sector_repo, get_stock_repo
from calendar_repos import get_task_manager
from list_pages import _normalize_trade_date as normalize_trade_date
from market_data_service import (
    get_latest_trade_date,
    precompute_market_daily,
    _compute_realtime,
    _aggregate_base_data,
)
from market_signals import (
    generate_market_overview,
    calc_market_signals,
)
from market_sectors import analyze_new_high_blocks, is_full_score_rps
from market_ai import call_deepseek

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/market-review", tags=["market-review"])

# MABTI 信号线窗口：BTI 的 20 日简单均线
MABTI_WINDOW = 20

# 各周期图表的**日历跨度**。注意 Mongo 的 limit 是「文档条数」不是日历天，
# 所以这里按 245 个交易日/年 换算成条数（以前直接把 365 当条数用，导致
# week 实际只有 75 周、month 4.5 年，与「周/月/季/年」的直觉不符）。
PERIOD_CALENDAR_DAYS = {
    'day': 250,          # 约 1 年
    'week': 3 * 365,     # 3 年
    'month': 10 * 365,   # 10 年
    'quarter': 15 * 365, # 15 年
    'year': 30 * 365,    # 全部
}
TRADING_DAYS_PER_YEAR = 245


def _period_limit(period: str) -> int:
    """把日历跨度换算成 MongoDB limit（文档条数）"""
    cal_days = PERIOD_CALENDAR_DAYS.get(period)
    if not cal_days:
        return 120
    return int(cal_days * TRADING_DAYS_PER_YEAR / 365) + 1


def _enrich_sector_full_score(items: List[Dict], trade_date: str, repo) -> List[Dict]:
    """给旧快照里的板块条目补齐 rps_120/rps_250 并标注 full_score。

    2026-12-14 之前的 market_daily 快照只存 rps_10/20/50，且部分条目连 code
    都没有（只有板块名），无法直接判「满分板块」。这里按需回查一次
    sector_daily 当日数据（按代码/板块名双索引），补齐 rps 字段后再算。
    """
    if not items:
        return items
    need_lookup = any(
        it.get('rps_120') is None or it.get('rps_250') is None
        for it in items
    )
    rps_map = repo.get_sector_rps_for_date(trade_date) if need_lookup else {}
    for it in items:
        key = it.get('code') or it.get('industry') or it.get('name')
        src = rps_map.get(key) or {}
        for field in ('rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250'):
            if it.get(field) is None and src.get(field) is not None:
                it[field] = src[field]
        it['full_score'] = is_full_score_rps(
            it.get('rps_10'), it.get('rps_20'), it.get('rps_50'),
            it.get('rps_120'), it.get('rps_250'),
        )
    return items


# ========== 指数比值（风格）API ==========

@router.get("/index-ratio")
def get_index_ratio_endpoint(
    numerator: str = Query('399006', description="分子指数代码，默认 399006（创业板指）"),
    denominator: str = Query('000922', description="分母指数代码，默认 000922（中证红利）"),
    index_code: str = Query('000001', description="叠加的大盘指数，默认 000001（上证指数）"),
    period: str = Query('day', description="day/week/month/quarter/year"),
    end_date: Optional[str] = Query(None, description="截止交易日 YYYYMMDD"),
):
    """指数比值走势（默认 创业板指/中证红利），叠加所选的宽基指数"""
    from index_ratio_service import (
        SUPPORTED_PERIODS,
        get_index_ratio,
    )

    if period not in SUPPORTED_PERIODS:
        raise HTTPException(400, f"不支持的周期 {period}，可选：{'/'.join(SUPPORTED_PERIODS)}")
    end_norm = None
    if end_date:
        try:
            end_norm = normalize_trade_date(end_date)
        except ValueError:
            raise HTTPException(400, f"无法识别的日期: {end_date}")
    try:
        return get_index_ratio(
            numerator=numerator,
            denominator=denominator,
            index_code=index_code,
            period=period,
            end_date=end_norm,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))


# ========== 基础数据 API ==========

@router.get("/base-data")
def get_base_data(
    type: str = Query(..., description="数据类型: cr5/ma/nh-nl/bti"),
    period: str = Query("day", description="聚合周期: day/week/month/quarter/year"),
    index_code: Optional[str] = Query(None, description="叠加指数代码"),
    warmup: int = Query(0, ge=0, le=60, description="额外预热的周期数（供 MABTI 等派生指标计算，前端可自行裁剪掉）"),
    end_date: Optional[str] = Query(None, description="截止交易日 YYYYMMDD，用于 /review/:date 历史页；不传=最新")
):
    """统一基础数据接口：从 base_data_daily 读取，支持周期聚合"""
    try:
        repo = get_market_review_repo()

        # 根据周期决定数据量（按日历跨度换算成条数）
        days = _period_limit(period)

        # 预热：额外多取 warmup 个周期的数据，供派生指标（如 MABTI）计算后再裁剪
        if warmup > 0:
            per_period_days = {'day': 1, 'week': 7, 'month': 30, 'quarter': 91, 'year': 365}
            days += warmup * per_period_days.get(period, 1)

        # 选择查询字段
        if type == 'cr5':
            fields = {'_id': 0, 'date': 1, 'cr5_pct': 1, 'cr10_pct': 1}
            filter_q = {'cr5_pct': {'$exists': True}}
        elif type == 'ma':
            fields = {'_id': 0, 'date': 1, 'ma50_pct': 1, 'ma20_pct': 1, 'ma250_pct': 1}
            filter_q = {'ma50_pct': {'$exists': True}}
        elif type == 'nh-nl':
            fields = {'_id': 0, 'date': 1, 'nh': 1, 'nl': 1, 'nh_3m': 1, 'nl_3m': 1, 'nh_1m': 1, 'nl_1m': 1}
            filter_q = {'nh': {'$exists': True}}
        elif type == 'bti':
            # BTI 广度指标（含当日广度比；MABTI 信号线由后端按日线 MA20 计算，见下）
            fields = {'_id': 0, 'date': 1, 'bti': 1, 'up_count_ratio': 1}
            filter_q = {'bti': {'$exists': True}}
        else:
            raise HTTPException(status_code=400, detail=f"未知type: {type}")

        # 截止日过滤（历史复盘页）：date 是定宽零填充 YYYYMMDD，字典序即日期序
        end_norm = None
        if end_date:
            try:
                end_norm = normalize_trade_date(end_date)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"无法识别的日期: {end_date}")
            filter_q['date'] = {'$lte': end_norm}

        # 读取数据（BTI 多取 MABTI_WINDOW-1 天做均线预热）
        fetch_days = days + (MABTI_WINDOW - 1 if type == 'bti' else 0)
        data = repo.get_base_data_list(filter_q, fields, fetch_days)
        data.reverse()

        # 检查是否需要补充最新日期（base_data_daily 比 stock_daily 滞后）
        # 指定 end_date 时是历史视图，不做盘中补充
        latest_stock_date = None if end_norm else repo.get_latest_stock_date()
        latest_base = data[-1]['date'] if data else ''
        if latest_stock_date and latest_stock_date > latest_base:
            # 补充缺失日期的实时计算并落库
            from calendar_db import UpdateOne
            missing_dates = [d for d in repo.get_stock_trade_dates() if d > latest_base][:5]
            bulk_ops = []
            for md in missing_dates:
                row = _compute_realtime(type, md)
                if row:
                    data.append(row)
                    bulk_ops.append(UpdateOne({'date': md}, {'$set': row}, upsert=True))
            if bulk_ops:
                repo.bulk_write_base(bulk_ops)
                logger.info(f"[base-data] 盘中补充{len(bulk_ops)}天数据到base_data_daily")
            data.sort(key=lambda x: x['date'])

        # MABTI 信号线：BTI 的 20 日简单均线。**始终基于日线序列计算**，
        # 与图表周期无关（否则切到周/月线会变成 MA20 周/月，指标含义被悄悄改掉）。
        # 算完再裁掉预热段，保证首点就有完整的 20 日窗口。
        if type == 'bti' and data:
            bti_vals = [d.get('bti') for d in data]
            for i, item in enumerate(data):
                start = max(0, i - MABTI_WINDOW + 1)
                window = [v for v in bti_vals[start:i + 1] if v is not None]
                if len(window) == MABTI_WINDOW:
                    item['mabti'] = round(sum(window) / MABTI_WINDOW, 2)
            if len(data) > days:
                data = data[-days:]

        # 叠加指数数据（放在周期聚合之前，便于一并按周期聚合，长周期也能显示）
        if index_code and data:
            idx_dates = [d['date'] for d in data]
            idx_map = repo.get_index_daily(index_code, idx_dates)
            if idx_map:
                vals = list(idx_map.values())
                min_v, max_v = min(vals), max(vals)
                rng = max_v - min_v or 1
                for item in data:
                    if item['date'] in idx_map:
                        item['index_value'] = round(20 + (idx_map[item['date']] - min_v) / rng * 60, 1)
                        item['index_raw'] = idx_map[item['date']]

        # 周期聚合（非日线时）
        if period != 'day' and data:
            data = _aggregate_base_data(data, type, period)

        return {'success': True, 'data': data}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取基础数据失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取基础数据失败: {str(e)}")


# ========== 市场概览 API ==========

@router.get("/overview")
def get_market_overview_endpoint(date: Optional[str] = Query(None)):
    """主要大盘指数涨跌幅"""
    try:
        repo = get_market_review_repo()
        
        # 确定日期
        if not date:
            date = repo.get_latest_base_date() or get_latest_trade_date()
        
        if not date:
            raise HTTPException(status_code=404, detail="无交易数据")
        
        # 直接从 index_daily 实时计算，不依赖 market_daily 缓存
        result = generate_market_overview(latest_date=date)
        if not result.get('success'):
            raise HTTPException(status_code=404, detail=result.get('message', '无数据'))
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取市场概览失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取市场概览失败: {str(e)}")


@router.get("/signals")
def get_market_signals_endpoint(date: Optional[str] = Query(None)):
    """A股运行状态量化指标"""
    try:
        result = calc_market_signals(latest_date=date)
        if not result.get('success'):
            raise HTTPException(status_code=404, detail=result.get('message', '无数据'))
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取市场信号失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取市场信号失败: {str(e)}")


# ========== 板块分析 API ==========

@router.get("/new-high-blocks")
def get_new_high_blocks_endpoint(date: Optional[str] = Query(None)):
    """新高强力板块

    返回 `source`：'cache'（读当日快照）/ 'computed'（实时计算），
    前端据此区分「快照口径」与「现算口径」。
    """
    try:
        repo = get_market_review_repo()
        if not date:
            date = get_latest_trade_date()

        # 优先从 market_daily 缓存读取
        cached = repo.get_cached(date, 'new_high')
        if cached and cached.get('new_high'):
            nh = cached['new_high']
            clusters = nh.get('clusters', [])
            # 旧快照（2026-12-14 之前生成）的 pct 是「占全市场近新高股比例」，
            # 新口径是「板块内近新高股占比」。存量数据不改写，只在这里标注口径，
            # 让前端 Tooltip 不至于张冠李戴。
            for c in clusters:
                c.setdefault('pct_basis', 'market_share')
            _enrich_sector_full_score(clusters, date, repo)
            return {
                'success': True,
                'trade_date': date,
                'source': 'cache',
                'total_new_high_count': nh.get('total_count', 0),
                'industry_clusters': clusters,
                'interpretation': nh.get('interpretation'),
            }

        # 缓存未命中，实时计算
        result = analyze_new_high_blocks(latest_date=date)
        if not result.get('success'):
            # 非交易日/无行情时不抛 404：前端会把 404 渲染成红色错误块，
            # 看起来像「全市场没有新高股」，其实只是这天没有快照。
            return {
                'success': True,
                'trade_date': date,
                'source': 'missing',
                'total_new_high_count': 0,
                'industry_clusters': [],
                'message': result.get('message', '该日无快照'),
                'interpretation': '该日无交易数据，没有新高强力板块快照。',
            }
        result['source'] = 'computed'
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取新高板块分析失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取新高板块分析失败: {str(e)}")


@router.get("/low-position-sectors")
def get_low_position_sectors(date: Optional[str] = Query(None)):
    """低位潜力板块（只读 market_daily）

    `cached=False` 表示该日没有快照（历史日期不回溯计算），与
    「当天跑过筛选但 0 个板块达标」是两回事，前端要分开提示。
    """
    try:
        repo = get_market_review_repo()
        if not date:
            date = get_latest_trade_date()
        cached = repo.get_cached(date, 'low_position_sectors')
        has_snapshot = bool(cached) and 'low_position_sectors' in cached
        sectors = (cached.get('low_position_sectors') or []) if has_snapshot else []
        _enrich_sector_full_score(sectors, date, repo)
        return {
            'success': True,
            'trade_date': date,
            'cached': has_snapshot,
            'source': 'cache' if has_snapshot else 'missing',
            'sectors': sectors,
        }
    except Exception as e:
        logger.error(f"获取低位潜力板块失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取低位潜力板块失败: {str(e)}")


@router.get("/active-sectors")
def get_active_sectors(date: Optional[str] = Query(None)):
    """异动活跃板块（只读 market_daily），`cached` 语义同低位潜力板块"""
    try:
        repo = get_market_review_repo()
        if not date:
            date = get_latest_trade_date()
        cached = repo.get_cached(date, 'active_sectors')
        has_snapshot = bool(cached) and 'active_sectors' in cached
        sectors = (cached.get('active_sectors') or []) if has_snapshot else []
        _enrich_sector_full_score(sectors, date, repo)
        return {
            'success': True,
            'trade_date': date,
            'cached': has_snapshot,
            'source': 'cache' if has_snapshot else 'missing',
            'sectors': sectors,
        }
    except Exception as e:
        logger.error(f"获取异动活跃板块失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取异动活跃板块失败: {str(e)}")


@router.get("/group-stats")
def get_group_stats(date: Optional[str] = Query(None, description="交易日期 YYYYMMDD")):
    """获取分组统计数据（从 market_daily 缓存读取）"""
    try:
        repo = get_market_review_repo()
        if not date:
            date = get_latest_trade_date()
        if not date:
            raise HTTPException(status_code=404, detail="无交易数据")

        cached = repo.get_cached(date, 'group_stats')
        if cached and cached.get('group_stats'):
            return {
                'success': True,
                'trade_date': date,
                'stats': cached['group_stats'],
            }

        return {
            'success': True,
            'trade_date': date,
            'stats': {},
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取分组统计失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取分组统计失败: {str(e)}")


# ========== AI 分析 API ==========

@router.get("/ai-analysis")
def get_ai_analysis(date: Optional[str] = Query(None, description="交易日期 YYYYMMDD")):
    """获取 AI 分析结果
    盘后数据(is_final=True)：有缓存直接返回
    盘中数据(is_final=False)：30分钟内返回缓存，超过30分钟需重新生成
    无缓存：返回 need_generate
    """
    try:
        repo = get_market_review_repo()

        # 优先从 base_data_daily 确定日期
        if not date:
            date = repo.get_latest_base_date() or get_latest_trade_date()
        
        # 从 market_daily 读取 AI 缓存
        cached = repo.get_cached(date)
        existing_ai = cached.get('ai_analysis') if cached else None
        is_final = cached.get('is_final', False) if cached else False

        if existing_ai and existing_ai.get('market_phase_diagnosis') and existing_ai.get('source') != 'failed':
            generated_at = existing_ai.get('generated_at', '')

            # 有缓存的AI分析数据，直接返回（不再限制30分钟）
            return {
                'success': True,
                'trade_date': date,
                'is_final': is_final,
                'is_cached': True,
                'generated_at': generated_at,
                **existing_ai,
            }

        # 检查是否有失败记录
        if existing_ai and existing_ai.get('source') == 'failed':
            return {
                'success': True,
                'trade_date': date,
                'is_final': is_final,
                'is_cached': False,
                'need_generate': True,
                'last_error': existing_ai.get('error', '未知错误'),
                'failed_at': existing_ai.get('generated_at', ''),
            }

        # 无缓存
        return {
            'success': True,
            'trade_date': date,
            'is_final': is_final,
            'is_cached': False,
            'need_generate': True,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"AI分析查询失败: {e}")
        return {
            'success': True,
            'trade_date': date or 'unknown',
            'is_cached': False,
            'need_generate': True,
        }


@router.post("/ai-analysis/generate")
def generate_ai_analysis(date: Optional[str] = Query(None, description="交易日期 YYYYMMDD")):
    """启动 AI 分析后台任务"""
    try:
        repo = get_market_review_repo()
        tm = get_task_manager()

        # 优先从 base_data_daily 读取指标（快）
        if not date:
            date = repo.get_latest_base_date() or get_latest_trade_date()
        
        base_data = repo.get_base_data(date)
        if not base_data:
            raise HTTPException(status_code=404, detail=f"无 {date} 的基础数据，请先同步数据")

        trade_date = date

        # 检查是否已有缓存
        cached = repo.get_cached(trade_date)
        existing_ai = cached.get('ai_analysis') if cached else None

        def _is_after_market(gen_time_str):
            """判断生成时间是否在盘后（15:30之后）"""
            if not gen_time_str:
                return False
            try:
                gen_time = _dt.fromisoformat(gen_time_str)
                return gen_time.hour > 15 or (gen_time.hour == 15 and gen_time.minute >= 30)
            except Exception:
                return False

        if existing_ai and existing_ai.get('market_phase_diagnosis') and existing_ai.get('source') != 'failed':
            generated_at = existing_ai.get('generated_at', '')

            if _is_after_market(generated_at):
                return {
                    'success': True,
                    'task_id': None,
                    'trade_date': trade_date,
                    'is_cached': True,
                    'generated_at': generated_at,
                    **existing_ai,
                }

            if generated_at:
                try:
                    gen_time = _dt.fromisoformat(generated_at)
                    if (_dt.now() - gen_time).total_seconds() < 1800:
                        return {
                            'success': True,
                            'task_id': None,
                            'trade_date': trade_date,
                            'is_cached': True,
                            'generated_at': generated_at,
                            **existing_ai,
                        }
                except Exception:
                    pass

        if existing_ai and existing_ai.get('source') == 'failed':
            repo.unset_cached_field(trade_date, 'ai_analysis')

        # 创建后台任务
        task_id = tm.create_task(name='AI 综合研判')
        tm.update_task_progress(task_id, current_stock_name="准备生成 AI 分析...")

        def _run():
            try:
                # 1. 预计算 overview/signals/new_high 并落库
                tm.update_task_progress(task_id, current_stock_name="预计算市场数据...")
                precompute_market_daily(trade_date)

                # 2. 从 market_daily 读取完整数据
                tm.update_task_progress(task_id, current_stock_name="读取预计算数据...")
                cached = repo.get_cached(trade_date)
                if not cached:
                    tm.fail_task(task_id, "预计算失败，无 market_daily 数据")
                    return

                market_data = {
                    'trade_date': trade_date,
                    'overview': cached.get('overview', {}),
                    'new_high': cached.get('new_high', {}),
                    'low_position_sectors': cached.get('low_position_sectors', []),
                    'active_sectors': cached.get('active_sectors', []),
                }

                if not market_data['overview'].get('indices'):
                    tm.fail_task(task_id, f"{trade_date} 预计算数据不完整（无指数数据），请先同步指数")
                    return

                # 3. 调用 DeepSeek
                tm.update_task_progress(task_id, current_stock_name="调用 DeepSeek 分析...")
                ai_result = call_deepseek(trade_date, market_data)

                msg = f"AI分析完成 (来源: {ai_result.get('source', 'unknown')})"
                logger.info(f"[AI分析] 准备完成任务 {task_id}: {msg}")
                tm.complete_task(task_id, msg)
                logger.info(f"[AI分析] 任务 {task_id} 已标记完成")
            except Exception as e:
                logger.error(f"AI分析任务失败: {e}")
                try:
                    repo.set_cached_field(trade_date, 'ai_analysis', {
                        'source': 'failed',
                        'error': str(e)[:500],
                        'generated_at': _dt.now().isoformat(),
                    })
                except Exception:
                    pass
                try:
                    tm.fail_task(task_id, str(e)[:200])
                except Exception:
                    pass

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()

        return {
            'success': True,
            'task_id': task_id,
            'trade_date': trade_date,
            'is_cached': False,
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"启动AI分析任务失败: {e}")
        raise HTTPException(status_code=500, detail=f"启动失败: {str(e)[:100]}")


@router.get("/ai-analysis/input-data")
def get_ai_input_data(date: str = Query(..., description="交易日期 YYYYMMDD")):
    """获取传给DeepSeek的输入数据。

    点评/形态部分**现算**（与 /overview 表格同一个 `generate_market_overview`），
    不再直接吃缓存：缓存可能是旧口径写的，会出现「AI 输入里的点评和列表里不一样」。
    """
    try:
        repo = get_market_review_repo()

        cached = repo.get_cached(date)
        if not cached:
            raise HTTPException(status_code=404, detail=f"日期 {date} 无预计算数据")

        overview = cached.get('overview', {}) or {}
        try:
            from market_signals import generate_market_overview
            live = generate_market_overview(latest_date=date) or {}
            if live.get('success') and live.get('indices'):
                overview = live
        except Exception as e:  # 现算失败就用缓存，别把整个弹窗打挂
            logger.warning(f"AI输入数据: {date} 现算 overview 失败，退回缓存: {e}")

        market_data = {
            'trade_date': date,
            'overview': overview,
            'new_high': cached.get('new_high', {}),
            'low_position_sectors': cached.get('low_position_sectors', []),
            'active_sectors': cached.get('active_sectors', []),
        }

        from deepseek_analyst import get_deepseek_analyst
        analyst = get_deepseek_analyst()
        input_data = analyst._build_user_message(market_data)

        return {
            'success': True,
            'trade_date': date,
            'input_data': input_data
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取AI输入数据失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取AI输入数据失败: {str(e)}")


@router.get("/sector-detail")
def get_sector_detail(sector_code: str = Query(..., description="板块代码")):
    """获取板块详情：先锋、中军、后排（懒加载：查询时检查并计算）"""
    try:
        sector_repo = get_sector_repo()
        stock_repo = get_stock_repo()
        repo = get_market_review_repo()
        
        sector_doc = sector_repo.get_by_code(sector_code)
        if not sector_doc:
            raise HTTPException(status_code=404, detail="未找到该板块")
        
        sector_name = sector_doc.get('name', sector_code)
        stock_codes = sector_doc.get('stock_codes', [])
        
        trade_date = repo.get_latest_stock_date()
        if not trade_date:
            raise HTTPException(status_code=404, detail="无数据")
        
        sector_daily_doc = sector_repo.get_sector_daily_field(
            sector_code, trade_date,
            {'_id': 0, 'pioneer': 1, 'main_force': 1, 'followers': 1}
        )
        
        if sector_daily_doc and sector_daily_doc.get('pioneer') is not None:
            return {
                'success': True,
                'trade_date': trade_date,
                'sector_name': sector_name,
                'pioneer': sector_daily_doc.get('pioneer', []),
                'main_force': sector_daily_doc.get('main_force', []),
                'followers': sector_daily_doc.get('followers', []),
            }
        
        if not stock_codes:
            return {
                'success': True,
                'trade_date': trade_date,
                'sector_name': sector_name,
                'pioneer': [],
                'main_force': [],
                'followers': [],
            }
        
        liutong_map = stock_repo.get_liutong_map()
        
        stocks = stock_repo.get_daily_quotes(stock_codes, trade_date,
            {'_id': 0, 'stock_code': 1, 'close': 1, 'chg_50d': 1, 'chg_pct': 1})
        
        if not stocks:
            return {
                'success': True,
                'trade_date': trade_date,
                'sector_name': sector_name,
                'pioneer': [],
                'main_force': [],
                'followers': [],
            }
        
        # 构建股票名称缓存（liutong_map 可能缺少无流通股本的股票）
        stock_name_map = {}
        for s in stocks:
            lt = liutong_map.get(s['stock_code'], {})
            s['name'] = lt.get('name', '')
            s['_float_mv'] = 0
            if lt:
                liutong = lt.get('liutongguben', 0)
                close = s.get('close', 0)
                s['_float_mv'] = liutong * close / 1e8 if liutong and close else 0
        
        # 对无名称的股票，从 stock_basics 补充
        missing_codes = [s['stock_code'] for s in stocks if not s.get('name')]
        if missing_codes:
            basics = list(stock_repo.collection.find(
                {'stock_code': {'$in': missing_codes}},
                {'_id': 0, 'stock_code': 1, 'stock_name': 1}
            ))
            basics_map = {b['stock_code']: b.get('stock_name', '') for b in basics}
            for s in stocks:
                if not s.get('name'):
                    s['name'] = basics_map.get(s['stock_code'], s['stock_code'])
        
        by_chg50 = sorted(stocks, key=lambda x: -(x.get('chg_50d', 0) or 0))[:3]
        pioneer = [f"{s['name']}(50日{s.get('chg_50d', 0) or 0:+.1f}%, 今日{s.get('chg_pct', 0) or 0:+.1f}%)" for s in by_chg50]
        
        by_mv = sorted(stocks, key=lambda x: -(x.get('_float_mv', 0) or 0))[:10]
        by_mv_chg50 = sorted(by_mv, key=lambda x: -(x.get('chg_50d', 0) or 0))[:3]
        main_force = [f"{s['name']}(50日{s.get('chg_50d', 0) or 0:+.1f}%, 今日{s.get('chg_pct', 0) or 0:+.1f}%)" for s in by_mv_chg50]
        
        non_st = [s for s in stocks if 'ST' not in (s.get('name') or '').upper()]
        by_mv_asc = sorted(non_st, key=lambda x: x.get('_float_mv', 0) or 0)[:20]
        by_mv_asc_chg = sorted(by_mv_asc, key=lambda x: -(x.get('chg_pct', 0) or 0))[:2]
        followers = [f"{s['name']}({s.get('chg_pct', 0) or 0:+.1f}%)" for s in by_mv_asc_chg]
        
        sector_repo.update_daily(sector_code, trade_date, {
            'pioneer': pioneer,
            'main_force': main_force,
            'followers': followers,
        })
        
        return {
            'success': True,
            'trade_date': trade_date,
            'sector_name': sector_name,
            'pioneer': pioneer,
            'main_force': main_force,
            'followers': followers,
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取板块详情失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取失败: {str(e)[:200]}")


# ========== 辅助函数 ==========

def calc_ma_breadth_history(period: str = 'day', index_code: str = None) -> Dict[str, Any]:
    """
    计算近N个周期的MA50和MA20占比历史数据 + 叠加指数数据
    支持 day/week/month/quarter/year 聚合
    """
    from datetime import date as _date
    import calendar
    repo = get_market_review_repo()

    all_dates = repo.get_stock_trade_dates()
    if not all_dates:
        return {'success': False, 'message': '无交易数据'}

    now = _dt.now()
    period_days = {'day': 120, 'week': 365, 'month': 365 * 3, 'quarter': 365 * 5, 'year': 365 * 10}
    cal_days = period_days.get(period, 120)
    start_date = (now - timedelta(days=cal_days)).strftime('%Y%m%d')

    target_dates = [d for d in all_dates if d >= start_date]

    pipeline = [
        {'$match': {'trade_date': {'$in': target_dates}, 'close': {'$gt': 0}, 'ma50': {'$gt': 0}}},
        {'$group': {
            '_id': '$trade_date',
            'total': {'$sum': 1},
            'above_ma50': {'$sum': {'$cond': [{'$gt': ['$close', '$ma50']}, 1, 0]}},
            'above_ma20': {'$sum': {'$cond': [{'$gt': ['$close', '$ma20']}, 1, 0]}}
        }},
        {'$sort': {'_id': 1}}
    ]
    results = repo.aggregate_stock_daily(pipeline)

    daily_data = {}
    for r in results:
        if r['total'] > 0:
            daily_data[r['_id']] = {
                'ma50_pct': round(r['above_ma50'] / r['total'] * 100, 1),
                'ma20_pct': round(r['above_ma20'] / r['total'] * 100, 1),
            }

    def _agg_key(d):
        y, m, day = int(d[0:4]), int(d[4:6]), int(d[6:8])
        if period == 'week':
            iso_year, iso_week, _ = _date(y, m, day).isocalendar()
            return f"{iso_year}W{iso_week:02d}"
        elif period == 'month':
            return f"{y}-{m:02d}"
        elif period == 'quarter':
            q = (m - 1) // 3 + 1
            return f"{y}Q{q}"
        elif period == 'year':
            return f"{y}"
        return d

    if period == 'day':
        result_data = [{'date': d, **daily_data[d]} for d in sorted(daily_data.keys())]
    else:
        buckets = {}
        for d in sorted(daily_data.keys()):
            key = _agg_key(d)
            buckets[key] = {'date': key, **daily_data[d]}
        result_data = list(buckets.values())

    if index_code and result_data:
        idx_start = start_date
        idx_end = all_dates[0]

        idx_raw = repo.get_index_daily_range(index_code, idx_start, idx_end)

        if idx_raw:
            vals = list(idx_raw.values())
            min_v, max_v = min(vals), max(vals)
            rng = max_v - min_v or 1
            if period == 'day':
                for item in result_data:
                    if item['date'] in idx_raw:
                        item['index_value'] = round(20 + (idx_raw[item['date']] - min_v) / rng * 60, 1)
                        item['index_raw'] = idx_raw[item['date']]
            else:
                agg_idx = {}
                for d, v in idx_raw.items():
                    key = _agg_key(d)
                    agg_idx[key] = v
                for item in result_data:
                    if item['date'] in agg_idx:
                        item['index_value'] = round(20 + (agg_idx[item['date']] - min_v) / rng * 60, 1)
                        item['index_raw'] = agg_idx[item['date']]

    return {
        'success': True,
        'data': result_data,
    }

# ---------------------------------------------------------------------------
# 全局状态徽标（导航栏 slogan「时而持股，时而持票」的配色来源）
# ---------------------------------------------------------------------------

_STATUS_BADGE_CACHE: Dict[str, Any] = {'at': 0.0, 'payload': None}

_STATUS_BADGE_TTL = 300  # 秒；导航栏每个页面都会请求，短缓存避免重复算周线


@router.get("/status-badge")
def get_status_badge(code: str = Query('880003', description="基准指数代码，默认平均股价")):
    """最新交易日的「日X周X月X」状态，给导航栏 slogan 上色用。

    基准默认用 **平均股价 880003**（全市场均价，比权重股主导的上证更能代表个股体感）。
    口径与大盘表格 / 日历完全一致（`get_index_tdx_status`）：
    周线 EMA7/EMA21 上行且 MACD 上行且（MA10 上行或收盘 > MA50）→ 红；周线 EMA7/EMA21 任一向下且 MACD 下行 → 绿；震荡/数据不足 → 蓝。
    """
    import time

    now = time.time()
    cached = _STATUS_BADGE_CACHE.get('payload')
    if cached and cached.get('code') == code and now - _STATUS_BADGE_CACHE.get('at', 0) < _STATUS_BADGE_TTL:
        return cached

    try:
        from watchlist_alert import get_index_tdx_status
        from trading_status import parse_status_text

        idx_repo = get_index_repo()
        trend = idx_repo.get_trend_at(code) or {}
        meta = idx_repo.get_by_code(code) or {}
        trade_date = trend.get('trade_date')
        status_text = get_index_tdx_status(code, trade_date)
        day, week, month = parse_status_text(status_text)

        payload = {
            'success': True,
            'code': code,
            'name': meta.get('name') or code,
            'trade_date': trade_date,
            'close': trend.get('close'),
            'tdx_status': status_text,
            'day': day,
            'week': week,
            'month': month,
        }
        _STATUS_BADGE_CACHE['at'] = now
        _STATUS_BADGE_CACHE['payload'] = payload
        return payload
    except Exception as e:
        logger.error(f"获取状态徽标失败: {e}")
        raise HTTPException(status_code=500, detail=f"获取状态徽标失败: {str(e)[:200]}")
