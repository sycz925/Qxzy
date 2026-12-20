#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/summary_rule.py（仅仓储/规则导入改为桌面模块）。"""
"""周/月总结的仓位结构化与规则 9 对齐（W-C）

背景（详见 docs/plans/2026-11-27-weekly-monthly-wc-assessment.md）：
- 周/月总结是自由 Markdown，仓位建议藏在自然语言里（「总仓位严格控制在0-20%防守区间」
  「全月四周的仓位建议交集为三成底线」），机器无法可靠读取；实测 30 篇里 1 篇抽错、2 篇抽不到。
- 2026-06（平均股价 +6.91%）、2026-08（+14.38%）两个月 AI 都建议 ≤30%，明显过度保守，
  而规则 9 给出 50-70%。因此周/月维度采用**规则 9 为权威值**（可上可下），
  AI 原值保留在 `ai_position_range` 里以便回溯。

对外只暴露两个函数：
- `extract_payload(text)`：抽出正文末尾的 ```json 结构化块，返回（去块正文, payload）
- `build_position_fields(text, end_date)`：算出落库用的整组字段
"""
import json
import logging
import re
from typing import Any, Dict, Optional, Tuple

from calendar_repos import get_calendar_repo, get_market_review_repo
from position_rule import (
    POSITION_TIERS,
    compute_rule_position,
    parse_position_range,
)

logger = logging.getLogger(__name__)

# 正文末尾的结构化块（模型偶尔会包 ```json ... ```，也可能只给裸 JSON，两种都接）
JSON_BLOCK_RE = re.compile(r"```json\s*(\{.*?\})\s*```", re.S)
BARE_JSON_RE = re.compile(r"(\{\s*\"position_recommendation\".*?\})\s*$", re.S)

# 历史文本回填时的锚词：仓位建议通常出现在这些词附近
POSITION_ANCHORS = ('仓位红线', '仓位建议', '仓位管理', '最高仓位', '总仓位', '仓位上限')
WINDOW_CHARS = 120
PCT_RE = re.compile(r'(\d+)\s*[%％]')
RANGE_RE = re.compile(r'(\d+)\s*[%％]?\s*[-~～—–至到]\s*(\d+)\s*[%％]')


def _clamp_range(lo: Any, hi: Any) -> Optional[Tuple[int, int]]:
    try:
        lo_i, hi_i = int(round(float(lo))), int(round(float(hi)))
    except (TypeError, ValueError):
        return None
    if lo_i < 0 or hi_i > 100:
        return None
    if lo_i > hi_i:
        lo_i, hi_i = hi_i, lo_i
    return (lo_i, hi_i)


def extract_payload(text: str) -> Tuple[str, Optional[Dict[str, Any]]]:
    """抽出正文末尾的结构化 JSON 块。

    Returns:
        (clean_text, payload)：payload 为 None 表示没有结构化块（历史数据/模型未按格式输出）。
    """
    if not text:
        return (text or '', None)
    for pattern in (JSON_BLOCK_RE, BARE_JSON_RE):
        m = pattern.search(text)
        if not m:
            continue
        try:
            payload = json.loads(m.group(1))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        clean = (text[:m.start()] + text[m.end():]).strip()
        return (clean, payload)
    return (text, None)


def payload_position(payload: Optional[Dict[str, Any]]) -> Optional[Tuple[int, int]]:
    """从结构化块里取 (min, max) 仓位区间"""
    if not isinstance(payload, dict):
        return None
    rec = payload.get('position_recommendation')
    if isinstance(rec, dict):
        return _clamp_range(rec.get('min'), rec.get('max'))
    if isinstance(rec, (list, tuple)) and len(rec) >= 2:
        return _clamp_range(rec[0], rec[1])
    return None


def text_position(text: str) -> Optional[Tuple[int, int]]:
    """从自由文本里启发式抽取仓位区间（仅用于历史数据回填）。

    先按锚词定位到「仓位…」附近 120 字内找区间；找不到再退化为「附近第一个百分比」当上限。
    """
    if not text:
        return None
    for anchor in POSITION_ANCHORS:
        idx = text.find(anchor)
        if idx < 0:
            continue
        window = text[idx:idx + WINDOW_CHARS]
        m = RANGE_RE.search(window)
        if m:
            return _clamp_range(m.group(1), m.group(2))
        m = PCT_RE.search(window)
        if m:
            return _clamp_range(0, m.group(1))
    return None


def rule_position_for(end_date: Optional[str]) -> Dict[str, Any]:
    """按规则 9 复算某日（周期最后交易日）的仓位档位"""
    if not end_date:
        return {}
    try:
        market = get_market_review_repo().get_cached(end_date) or {}
        base_docs = list(get_calendar_repo().get_base_daily_bulk([end_date]))
        base_doc = base_docs[0] if base_docs else {}
        return compute_rule_position(
            (market.get('overview') or {}).get('indices') or [],
            base_doc,
            market.get('group_stats'),
        )
    except Exception as e:
        logger.warning(f"[SummaryRule] 规则9 复算失败 {end_date}: {e}")
        return {}


def _tier_of(rng: Optional[Tuple[int, int]]) -> Optional[int]:
    """仓位区间 → 规则 9 档位序号。

    优先精确匹配（规则 9 产出的区间一定在表内）；模型的区间常是 20-30 / 30-40 这种
    表外值，退化为「按区间中值找最近档位」，好让 delta_tiers 有意义。
    """
    if not rng:
        return None
    for i, tier in enumerate(POSITION_TIERS):
        if tuple(tier) == tuple(rng):
            return i
    mid = (rng[0] + rng[1]) / 2.0
    best, best_dist = None, None
    for i, tier in enumerate(POSITION_TIERS):
        dist = abs((tier[0] + tier[1]) / 2.0 - mid)
        if best_dist is None or dist < best_dist:
            best, best_dist = i, dist
    return best


def build_position_fields(
    text: str,
    end_date: Optional[str],
    payload: Optional[Dict[str, Any]] = None,
    with_position: bool = True,
) -> Dict[str, Any]:
    """算出周/月总结落库用的整组字段。

    口径（与用户确认）：
    - **周度以周为准**：AI 给的下周仓位区间为生效值，规则 9 只作对照、不覆盖。
      理由是月末/周末的规则 9 会误判：2026-06-30 规则 9 给 50-70%，其后 20 个交易日
      平均股价 −22.80%；2026-08-31 给 50-70%，后 20 日 −3.52%，而同期 AI 都给 30-50%。
      月中（06-15 / 08-17）规则 9 的 50-70% 才是对的，说明「月末不可做、月中可做」。
    - **月度只做总结、不推荐仓位**：`with_position=False` 时只返回正文与板块排名。
    """
    clean_text, block = extract_payload(text or '')
    payload = payload if isinstance(payload, dict) else block
    clean_text, _ = extract_payload(clean_text) if block else (clean_text, None)

    sector_ranking = payload.get('sector_ranking') if isinstance(payload, dict) else None
    if not isinstance(sector_ranking, list):
        sector_ranking = None

    if not with_position:
        return {
            'summary': clean_text,
            'sector_ranking': sector_ranking,
            'position_source': 'disabled',
        }

    ai_range = payload_position(payload) or text_position(clean_text)
    rule = rule_position_for(end_date)
    final = rule.get('final') or {}
    rule_range = _clamp_range(final.get('min'), final.get('max')) if final.get('min') is not None else None

    effective = ai_range or rule_range
    capped = raised = False
    delta = None
    if ai_range and rule_range:
        capped = ai_range[1] > rule_range[1]
        raised = ai_range[1] < rule_range[1] or ai_range[0] < rule_range[0]
        ai_tier, rule_tier = _tier_of(ai_range), _tier_of(rule_range)
        if ai_tier is not None and rule_tier is not None:
            delta = ai_tier - rule_tier

    consistency = {
        'has_ai': ai_range is not None,
        'has_rule': rule_range is not None,
        'compliant': bool(ai_range and rule_range and ai_range == rule_range),
        'capped': capped,
        'raised': raised and not capped,
        'delta_tiers': delta,
        'ai_range': list(ai_range) if ai_range else None,
        'rule_range': list(rule_range) if rule_range else None,
        'effective': list(effective) if effective else None,
        'rule_tier_label': rule.get('tier_label') or '',
        'overridden': False,
    }

    return {
        'summary': clean_text,
        'ai_position_range': {'min': ai_range[0], 'max': ai_range[1]} if ai_range else None,
        'rule_position': {
            'min': rule_range[0] if rule_range else None,
            'max': rule_range[1] if rule_range else None,
            'tier_label': rule.get('tier_label') or '',
            'status': rule.get('status') or {},
            'adjustments': rule.get('adjustments') or [],
        },
        'position_range': {'min': effective[0], 'max': effective[1]} if effective else None,
        'position_consistency': consistency,
        'sector_ranking': sector_ranking,
        'position_source': 'structured' if payload_position(payload) else ('text_heuristic' if ai_range else 'none'),
    }


def format_position_note(consistency: Optional[Dict[str, Any]]) -> str:
    """生成页面上的对照文案：`AI 0-30%｜规则9 50-70%｜取 AI（规则仅对照）`"""
    c = consistency or {}
    ai = c.get('ai_range')
    rule = c.get('rule_range')
    eff = c.get('effective')
    if not eff:
        return ''

    def _fmt(r):
        return f"{int(r[0])}-{int(r[1])}%" if r else '—'

    parts = [f"AI {_fmt(ai)}", f"规则9 {_fmt(rule)}", f"生效 {_fmt(eff)}"]
    if c.get('compliant'):
        parts.append('与规则一致')
    elif not c.get('has_rule'):
        parts.append('规则9缺数据')
    elif not c.get('has_ai'):
        parts.append('AI未给区间，取规则9')
    else:
        parts.append('取AI（月末规则仅对照）')
    return '｜'.join(parts)
