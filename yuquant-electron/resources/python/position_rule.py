#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/position_rule.py（仅 get_db 改为桌面 SQLite 适配）。"""
"""
仓位规则 9 的后处理（方案 C1）

目的：把 AI 输出的「推荐仓位」结构化，并与提示词里的规则 9 主轴复算结果对照。
原则（用户 2026-11-26 决策）：
1. 只在上界超出规则时**封顶**，绝不上抬（保守错成本远低于激进错）；
2. 规则结果只记录 + 供页面展示，不整体覆盖 AI 输出；
3. 板块名单只做「是否在当日板块池内」的提示，不纠错。

规则 9 主轴（deepseek_analyst.SYSTEM_PROMPT）：
    日红+周红            → 60~100%
    日红+周蓝 / 日蓝+周红 → 50~70%
    日蓝+周蓝            → 30~50%
    日蓝+周绿 / 日绿+周蓝 → 10~30%
    日绿+周绿            → 0~20%
微调（每命中一条 ±1 档，合计最多上下各一档）：
    月线多数绿 → -1；多数红 → +1
    ma50_pct < 20 → -1；> 70 → +1
    1个月新高-新低差 ≥ 500 且 头部核心资金组平均涨幅 > 3% → +1
    250日新高-新低差为负，或 CR5 > 45 且 日红周红 → -1
"""

import logging
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# 提示词版本号：换提示词时手动 bump，便于回溯「某天的分析出自哪版提示词」
PROMPT_VERSION = "2026-11-26.1"

# 主轴分档表（低 → 高）
POSITION_TIERS: Tuple[Tuple[int, int], ...] = (
    (0, 20),
    (10, 30),
    (30, 50),
    (50, 70),
    (60, 100),
)

TIER_LABELS: Tuple[str, ...] = (
    "日绿+周绿",
    "日绿+周蓝|日蓝+周绿",
    "日蓝+周蓝",
    "日红+周蓝|日蓝+周红",
    "日红+周红",
)

_COLOR_ORDER = {"红": 0, "蓝": 1, "绿": 2}
_TIER_BY_STATUS = {
    ("红", "红"): 4,
    ("红", "蓝"): 3,
    ("蓝", "红"): 3,
    ("蓝", "蓝"): 2,
    ("蓝", "绿"): 1,
    ("绿", "蓝"): 1,
    ("绿", "绿"): 0,
}

# 允许的区间写法：30-50% / 30%~50 / 30%－50% / 30 至 50 / 50%
_RANGE_RE = re.compile(r"(\d{1,3})\s*%?\s*[-~～—–－至到]\s*(\d{1,3})\s*%?")
_SINGLE_RE = re.compile(r"(\d{1,3})\s*%")


# --------------------------------------------------------------------------
# 解析 / 格式化
# --------------------------------------------------------------------------
def parse_position_range(text: Any) -> Optional[Tuple[int, int]]:
    """把 AI 输出的仓位字符串解析成 (min, max)；无法解析返回 None。

    兼容全角百分号、波浪号、破折号、`至/到`，以及单个百分比（视为 (v, v)）。
    """
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    m = _RANGE_RE.search(s)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if lo > hi:
            lo, hi = hi, lo
        if 0 <= lo <= 100 and 0 <= hi <= 100:
            return lo, hi
        return None
    m = _SINGLE_RE.search(s)
    if m:
        v = int(m.group(1))
        if 0 <= v <= 100:
            return v, v
    return None


def format_range(lo: Optional[int], hi: Optional[int]) -> str:
    if lo is None or hi is None:
        return ""
    return f"{lo}-{hi}%"


# --------------------------------------------------------------------------
# 指数状态 → 主轴档位
# --------------------------------------------------------------------------
def _status_colors(status: Any) -> Optional[Dict[str, str]]:
    """解析 `日X周X月X` 状态串，返回 {'day','week','month'}。"""
    if not status:
        return None
    s = str(status)
    out: Dict[str, str] = {}
    for key, flag in (("day", "日"), ("week", "周"), ("month", "月")):
        m = re.search(flag + r"([红绿蓝])", s)
        if m:
            out[key] = m.group(1)
    return out or None


def _majority(colors: Sequence[str]) -> Optional[str]:
    if not colors:
        return None
    counter = Counter(colors)
    best = max(counter.items(), key=lambda kv: (kv[1], -_COLOR_ORDER.get(kv[0], 9)))
    return best[0]


def majority_status(indices: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """统计主要指数的多数「日X / 周X / 月X」状态。"""
    days: List[str] = []
    weeks: List[str] = []
    months: List[str] = []
    for item in indices or []:
        colors = _status_colors(item.get("tdx_status"))
        if not colors:
            continue
        if colors.get("day"):
            days.append(colors["day"])
        if colors.get("week"):
            weeks.append(colors["week"])
        if colors.get("month"):
            months.append(colors["month"])
    return {
        "day": _majority(days),
        "week": _majority(weeks),
        "month": _majority(months),
        "counts": {
            "day": dict(Counter(days)),
            "week": dict(Counter(weeks)),
            "month": dict(Counter(months)),
        },
        "sample": len(days),
    }


def tier_index(day: Optional[str], week: Optional[str]) -> Optional[int]:
    if not day or not week:
        return None
    return _TIER_BY_STATUS.get((day, week))


def tier_of_range(lo: int, hi: int) -> Optional[int]:
    """AI 给出的区间若刚好等于某个档位，返回该档位下标。"""
    for idx, (tlo, thi) in enumerate(POSITION_TIERS):
        if (lo, hi) == (tlo, thi):
            return idx
    return None


def _clamp_tier(idx: int) -> int:
    return max(0, min(len(POSITION_TIERS) - 1, idx))


def _head_group_gain(group_stats: Any) -> Optional[float]:
    """从 group_stats 缓存里取「头部核心资金组平均涨幅」（成交额最高那一档）。

    兼容两种存储：dict（{组名: [rows]}）与 list（[{label, avg_chg}]）。
    """
    if not group_stats:
        return None
    try:
        if isinstance(group_stats, dict):
            amount_groups = group_stats.get("amount") or group_stats.get("成交额") or []
            if not amount_groups:
                return None
            first = amount_groups[0]
            if isinstance(first, dict):
                for key in ("avg_chg", "avg_change", "chg", "mean"):
                    if first.get(key) is not None:
                        return float(first[key])
            return None
        if isinstance(group_stats, list):
            for row in group_stats:
                if isinstance(row, dict) and str(row.get("group_type")) == "amount":
                    for key in ("avg_chg", "avg_change", "chg", "mean"):
                        if row.get(key) is not None:
                            return float(row[key])
            return None
    except Exception:  # pragma: no cover - 防御
        return None
    return None


# --------------------------------------------------------------------------
# 规则 9 复算
# --------------------------------------------------------------------------
def compute_rule_position(
    indices: Sequence[Dict[str, Any]],
    base_doc: Optional[Dict[str, Any]] = None,
    group_stats: Any = None,
) -> Dict[str, Any]:
    """按规则 9 复算仓位档位（主轴 + 微调）。"""
    base_doc = base_doc or {}
    status = majority_status(indices)
    base_idx = tier_index(status.get("day"), status.get("week"))
    result: Dict[str, Any] = {
        "status": {
            "day": status.get("day"),
            "week": status.get("week"),
            "month": status.get("month"),
            "sample": status.get("sample", 0),
        },
        "tier_index": base_idx,
        "tier_label": TIER_LABELS[base_idx] if base_idx is not None else "",
        "base": {"min": None, "max": None},
        "adjustments": [],
        "final": {"min": None, "max": None},
        "available": base_idx is not None,
    }
    if base_idx is None:
        return result

    base_lo, base_hi = POSITION_TIERS[base_idx]
    result["base"] = {"min": base_lo, "max": base_hi}

    adjustments: List[Dict[str, Any]] = []

    # 1. 月线多数色
    month = status.get("month")
    if month == "绿":
        adjustments.append({"reason": "月线多数为绿", "delta": -1})
    elif month == "红":
        adjustments.append({"reason": "月线多数为红", "delta": 1})

    # 2. 站上 50 日线占比
    ma50_pct = base_doc.get("ma50_pct")
    try:
        if ma50_pct is not None:
            ma50_pct = float(ma50_pct)
            if ma50_pct < 20:
                adjustments.append({"reason": f"ma50_pct={ma50_pct:.1f}<20", "delta": -1})
            elif ma50_pct > 70:
                adjustments.append({"reason": f"ma50_pct={ma50_pct:.1f}>70", "delta": 1})
    except (TypeError, ValueError):
        pass

    # 3. 1 个月新高-新低差 ≥ 500 且头部核心资金组均涨 > 3%
    try:
        nh_1m = base_doc.get("nh_1m")
        nl_1m = base_doc.get("nl_1m")
        if nh_1m is not None and nl_1m is not None and (float(nh_1m) - float(nl_1m)) >= 500:
            gain = _head_group_gain(group_stats)
            if gain is not None and gain > 3:
                adjustments.append(
                    {"reason": f"1个月新高-新低差{float(nh_1m) - float(nl_1m):.0f}≥500且头部组均涨{gain:.1f}%", "delta": 1}
                )
    except (TypeError, ValueError):
        pass

    # 4. 250 日新高-新低差为负，或 CR5 > 45 且日红周红
    try:
        nh = base_doc.get("nh")
        nl = base_doc.get("nl")
        negative = nh is not None and nl is not None and (float(nh) - float(nl)) < 0
        cr5_pct = base_doc.get("cr5_pct")
        crowded = (
            cr5_pct is not None
            and float(cr5_pct) > 45
            and status.get("day") == "红"
            and status.get("week") == "红"
        )
        if negative:
            adjustments.append({"reason": "250日新高-新低差为负", "delta": -1})
        elif crowded:
            adjustments.append({"reason": f"CR5={float(cr5_pct):.1f}>45且日红周红（抱团风险）", "delta": -1})
    except (TypeError, ValueError):
        pass

    # 合计最多上下各一档
    net = max(-1, min(1, sum(a["delta"] for a in adjustments)))
    final_idx = _clamp_tier(base_idx + net)
    final_lo, final_hi = POSITION_TIERS[final_idx]

    result["adjustments"] = adjustments
    result["net_tiers"] = net
    result["final_index"] = final_idx
    result["final"] = {"min": final_lo, "max": final_hi}
    return result


# --------------------------------------------------------------------------
# 应用到 AI 输出
# --------------------------------------------------------------------------
def check_sectors(sectors: Sequence[Any], pool: Sequence[str]) -> Dict[str, Any]:
    """板块名单校验（只提示，不纠错）。"""
    pool_set = {str(x).strip() for x in (pool or []) if str(x).strip()}
    names = [str(x).strip() for x in (sectors or []) if str(x).strip()]
    in_pool = [n for n in names if n in pool_set]
    not_in = [n for n in names if n not in pool_set]
    return {
        "total": len(names),
        "in_pool": len(in_pool),
        "not_in_today_pool": len(not_in),
        "not_in_names": not_in,
    }


def build_sector_pool(market_data: Optional[Dict[str, Any]]) -> List[str]:
    """当日板块池 = 新高强力 Top5 ∪ 低位潜力 ∪ 异动活跃。"""
    market_data = market_data or {}
    pool: List[str] = []

    new_high = market_data.get("new_high") or {}
    if isinstance(new_high, dict):
        for cluster in (new_high.get("clusters") or [])[:5]:
            if isinstance(cluster, dict) and cluster.get("industry"):
                pool.append(str(cluster["industry"]))

    for key in ("low_position_sectors", "active_sectors"):
        for item in market_data.get(key) or []:
            if isinstance(item, dict):
                name = item.get("name") or item.get("industry") or item.get("sector_name")
                if name:
                    pool.append(str(name))

    seen = set()
    out = []
    for name in pool:
        name = name.strip()
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def apply_position_rule(
    analysis: Optional[Dict[str, Any]],
    market_data: Optional[Dict[str, Any]] = None,
    base_doc: Optional[Dict[str, Any]] = None,
    group_stats: Any = None,
) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
    """给 AI 分析结果补 `position_range` / `rule_position` / `position_consistency` /
    `sector_check` / `prompt_version`，返回 (analysis, consistency)。

    只在上界超出规则时封顶，绝不上抬。
    """
    analysis = analysis or {}
    market_data = market_data or {}
    model = analysis.get("allocation_and_focus_model")
    if not isinstance(model, dict):
        return analysis, {}

    raw_text = model.get("recommended_position_range")
    parsed = parse_position_range(raw_text)

    indices = (market_data.get("overview") or {}).get("indices") or []
    rule = compute_rule_position(indices, base_doc=base_doc, group_stats=group_stats)

    ai_min, ai_max = parsed if parsed else (None, None)
    eff_min, eff_max = ai_min, ai_max
    action = "keep"
    capped = False

    if parsed and rule.get("available"):
        rule_hi = int(rule["final"]["max"])
        rule_lo = int(rule["final"]["min"])
        if ai_max > rule_hi:
            eff_max = rule_hi
            eff_min = min(ai_min, rule_hi)
            # AI 的下限已经顶到规则上限 → 整段压到规则区间，避免出现 30-30% 这种退化区间
            if eff_min >= eff_max:
                eff_min = rule_lo
            action = "capped"
            capped = True

    consistency: Dict[str, Any] = {
        "compliant": None,
        "capped": capped,
        "action": action,
        "ai_range": {"min": ai_min, "max": ai_max},
        "effective_range": {"min": eff_min, "max": eff_max},
        "rule_range": dict(rule.get("final") or {}),
        "rule_tier": rule.get("tier_label"),
        "parsed": parsed is not None,
    }

    if parsed and rule.get("available"):
        rule_lo = int(rule["final"]["min"])
        rule_hi = int(rule["final"]["max"])
        consistency["compliant"] = ai_min >= rule_lo and ai_max <= rule_hi
        ai_tier = tier_of_range(ai_min, ai_max)
        consistency["ai_tier"] = ai_tier
        if ai_tier is not None and rule.get("final_index") is not None:
            consistency["delta_tiers"] = ai_tier - int(rule["final_index"])
        if ai_min < rule_lo and ai_max <= rule_hi:
            consistency["below_rule"] = True

    # 写回（保留原 AI 文本方便回溯）
    model["ai_position_range"] = {
        "text": raw_text,
        "min": ai_min,
        "max": ai_max,
    }
    model["position_range"] = {"min": eff_min, "max": eff_max}
    if eff_min is not None:
        model["recommended_position_range"] = format_range(eff_min, eff_max)
    model["rule_position"] = rule
    model["position_consistency"] = consistency
    model["sector_check"] = check_sectors(model.get("core_target_sectors"), build_sector_pool(market_data))
    analysis["prompt_version"] = PROMPT_VERSION
    analysis["allocation_and_focus_model"] = model
    return analysis, consistency


def load_base_doc(trade_date: str) -> Dict[str, Any]:
    """读 base_data_daily 当日快照（失败返回空字典，不影响主流程）。"""
    try:
        from calendar_repos import get_db

        doc = get_db()["base_data_daily"].find_one({"date": trade_date}, {"_id": 0}) or {}
        return doc
    except Exception as exc:  # pragma: no cover - 防御
        logger.warning("读取 base_data_daily(%s) 失败: %s", trade_date, exc)
        return {}


__all__ = [
    "PROMPT_VERSION",
    "POSITION_TIERS",
    "TIER_LABELS",
    "parse_position_range",
    "format_range",
    "majority_status",
    "tier_index",
    "tier_of_range",
    "compute_rule_position",
    "check_sectors",
    "build_sector_pool",
    "apply_position_rule",
    "load_base_doc",
]
