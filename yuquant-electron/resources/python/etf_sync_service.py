"""ETF 数据同步流水线（阶段实现）

来源：上游 YuQuant tag 1.0.1 · app/server/services/etf_sync_service.py
移植适配：仅做 import 适配（上游懒加载 app.* → 桌面平级 import；
上游 app.server.services.etf_share_service.sync_missing → 桌面 market_data.sync_shares_missing）。
函数算法、字段名、错误语义与阶段顺序均与上游 1:1 保持一致。

供两处共用，保证口径与行为一致：
- ``POST /api/etf/sync``（ETF 页「同步数据」按钮，独立 5 步任务）
- 一键更新第 1 步（同步数据）的 ETF 日线阶段（失败不阻塞整体，保留独立按钮）

阶段顺序：ETF 日线 → ETF RPS（含均线/二阶段）→ 均线补全 → ENE 预警 → 宽基份额。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from data_manager import get_data_manager
from ene_alert import backfill_missing, check_latest
from factor_engine import FactorEngine
from market_data import sync_shares_missing as sync_missing

logger = logging.getLogger(__name__)

# (阶段 key, 显示名) —— 两个调用方共用同一顺序与名称
STAGES = [
    ('daily', '同步ETF日线'),
    ('rps', '计算ETF RPS'),
    ('derive', '补全ETF均线'),
    ('alert', '计算ENE预警'),
    ('share', '同步宽基份额'),
]

STAGE_KEYS = [k for k, _ in STAGES]


def sync_etf_daily_stage(dates: list | None = None, max_workers: int | None = None) -> dict:
    """阶段 1：同步 ETF 日线（可指定要处理的交易日列表；None 走内部近 10 日检查）"""
    if dates is not None:
        if max_workers is not None:
            return get_data_manager().sync_etf_daily(dates=dates, max_workers=max_workers)
        return get_data_manager().sync_etf_daily(dates=dates)
    if max_workers is not None:
        return get_data_manager().sync_etf_daily(max_workers=max_workers)
    return get_data_manager().sync_etf_daily()


def daily_failure_message(result: dict) -> str | None:
    """日线同步全部失败时返回可展示的错误消息，否则返回 None"""
    success = result.get('success', 0)
    fail = result.get('fail', 0)
    if success == 0 and fail > 0:
        return f'ETF日线同步全部失败({fail}只)，请检查数据源pytdx连接'
    return None


def sync_etf_rps_stage() -> dict:
    """阶段 2：计算 ETF RPS，并刷新 ETF 均线 + 二阶段（含前复权兜底）"""
    engine = FactorEngine()
    rps_result = engine.calculate_rps(data_type='etf', max_dates=50)
    try:
        engine.calculate_daily_factors(data_type='etf')
    except Exception as e:  # noqa: BLE001
        logger.warning(f'[ETF] 均线与二阶段计算失败: {e}')
    return {'dates': rps_result.get('dates', 0)}


def sync_etf_derive_stage() -> dict:
    """阶段 3：补全 ETF 均线（只为缺字段的历史补齐，已有数据不再全量重算）"""
    return FactorEngine().calculate_derived_fields(data_type='etf', missing_only=True)


def sync_etf_alerts_stage() -> int:
    """阶段 4：计算 ENE 预警（近期增量 + 仅对新增 ETF 做历史回刷）"""
    return check_latest(max_dates=5) + backfill_missing()


def sync_etf_share_stage() -> dict:
    """阶段 5：宽基 ETF 份额（四大宽基，补最近 15 个自然日内缺失的日期）"""
    return sync_missing(
        (datetime.now() - timedelta(days=15)).strftime('%Y%m%d'),
        datetime.now().strftime('%Y%m%d'),
    )


STAGE_FUNCS = {
    'daily': sync_etf_daily_stage,
    'rps': sync_etf_rps_stage,
    'derive': sync_etf_derive_stage,
    'alert': sync_etf_alerts_stage,
    'share': sync_etf_share_stage,
}


def stage_summary(stage_key: str, result) -> str:
    """统一各阶段完成消息，两个调用方共用"""
    if stage_key == 'daily':
        return f"日线: 成功{result.get('success', 0)} 失败{result.get('fail', 0)}"
    if stage_key == 'rps':
        return f"RPS: {result.get('dates', 0)}天"
    if stage_key == 'derive':
        return f"均线补全: {result.get('dates', 0)}天 {result.get('updates', 0)}条"
    if stage_key == 'alert':
        return f"新增{result}条ENE预警"
    if stage_key == 'share':
        return f"宽基份额: {result.get('written', 0)}条"
    return ''
