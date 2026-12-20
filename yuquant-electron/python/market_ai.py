#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/market_ai.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""
AI 分析服务
负责 DeepSeek 调用和 AI 分析结果落库
从 api/market_review.py 迁移而来
"""
import logging
from datetime import datetime as _dt

from calendar_db import get_db

logger = logging.getLogger(__name__)


def call_deepseek(trade_date: str, market_data: dict) -> dict:
    """调用 DeepSeek 并落库"""
    from deepseek_analyst import get_deepseek_analyst

    analyst = get_deepseek_analyst()

    if not analyst.api_key:
        raise ValueError("DEEPSEEK_API_KEY 未配置")

    db = get_db()
    ai_result = analyst.analyze(market_data)
    ai_result['generated_at'] = _dt.now().isoformat()

    # 规则 9 后处理（方案 C1）：结构化仓位 + 只封顶不抬底 + 板块池提示 + 提示词版本
    try:
        from position_rule import apply_position_rule, load_base_doc

        group_stats = None
        try:
            cached = db['market_daily'].find_one({'trade_date': trade_date}, {'_id': 0, 'group_stats': 1})
            group_stats = (cached or {}).get('group_stats')
        except Exception:
            group_stats = None

        ai_result, consistency = apply_position_rule(
            ai_result,
            market_data=market_data,
            base_doc=load_base_doc(trade_date),
            group_stats=group_stats,
        )
        if consistency.get('capped'):
            logger.info(
                "[AI分析] %s 仓位按规则9封顶: AI=%s → %s（规则 %s）",
                trade_date,
                consistency.get('ai_range'),
                consistency.get('effective_range'),
                consistency.get('rule_range'),
            )
    except Exception as exc:  # 后处理失败不影响主流程
        logger.warning("[AI分析] %s 规则9后处理失败: %s", trade_date, exc)

    # 检查是否是降级结果（API调用失败）
    diagnosis = ai_result.get('market_phase_diagnosis', '')
    is_fallback = (
        diagnosis == '系统分析服务暂时不可用，请稍后重试。' or
        '不可用' in diagnosis or
        '失败' in diagnosis or
        '未配置' in diagnosis or
        not diagnosis
    )
    ai_result['source'] = 'failed' if is_fallback else 'deepseek'

    # 落库
    db['market_daily'].update_one(
        {'trade_date': trade_date},
        {'$set': {'ai_analysis': ai_result}}
    )
    logger.info(f"[AI分析] {trade_date} 来源={ai_result['source']}")
    return ai_result