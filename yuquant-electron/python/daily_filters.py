"""
日线「停牌」判定（统一口径）

停牌 = 当日没有成交。判定依据是**有效成交量缺失或 <= 0**：

- 库内 `vol` 单位是「手」，历史遗留字段 `volume` 单位是「股」。
- 部分数据源（如 baostock）只写 `volume` 不写 `vol`，所以**不能只看 `vol`**。
  实测近一年有 103 行 `vol=null` 但 `volume>0`，都是真实交易日，
  直接按 `vol > 0` 过滤会把它们误判成停牌。
- 指数（`index_daily`）没有成交量字段（`vol` 全为 null），本判定**不适用于指数**。

数据质量实测（2026 年，stock_daily）：
- `vol <= 0` 的行 317 条，其中 OHLC 不平（说明是真成交）的为 **0 条**
  → 「无成交量 ⇒ 停牌」这条推定在现有数据上是干净的。
"""
import logging
import math
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# 成交量字段候选：vol（手）优先，volume（股）兜底
VOLUME_FIELDS = ('vol', 'volume')

# 有成交量语义的品种；指数没有成交量字段，板块用板块指数自身涨跌
VOLUME_AWARE_TYPES = ('stock', 'etf')


def _to_number(value: Any) -> Optional[float]:
    """把字段值转成 float，None/NaN/非数值返回 None。"""
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number):
        return None
    return number


def effective_volume(record: Any) -> Optional[float]:
    """取有效成交量：优先 vol（手），缺失时回退 volume（股）。

    两个字段任一有正数就算有成交；都缺失或都 <= 0 返回 0.0 或 None。
    """
    for field in VOLUME_FIELDS:
        try:
            raw = record.get(field)
        except AttributeError:
            continue
        number = _to_number(raw)
        if number is not None and number > 0:
            return number
    # 没有正数：返回能找到的第一个数值（可能为 0），全缺失则 None
    for field in VOLUME_FIELDS:
        try:
            raw = record.get(field)
        except AttributeError:
            continue
        number = _to_number(raw)
        if number is not None:
            return number
    return None


def is_suspended(record: Any) -> bool:
    """当日是否停牌（无成交）。

    「成交数据全缺失」的僵尸行同样算停牌 —— 它本来就没有真实成交。
    """
    volume = effective_volume(record)
    return volume is None or volume <= 0


def traded_filter(data_type: str = 'stock') -> Dict[str, Any]:
    """Mongo 查询片段：当日有成交（未停牌）。

    无成交量语义的品种（指数/板块）返回空条件，调用方 `query.update()` 即可。
    返回的是 `$or`，调用方原有查询不能自带 `$or`，否则键会被覆盖。
    """
    if data_type not in VOLUME_AWARE_TYPES:
        return {}
    return {'$or': [{'vol': {'$gt': 0}}, {'volume': {'$gt': 0}}]}


def suspended_filter(data_type: str = 'stock') -> Dict[str, Any]:
    """Mongo 查询片段：当日停牌（无成交）——traded_filter 的补集。

    用于清理停牌日残留的旧 RPS：否则停牌前算过的高 RPS 会一直留在库里，
    被 RPS 筛选误命中，等于「参与了计算」。
    """
    if data_type not in VOLUME_AWARE_TYPES:
        return {}
    return {'$nor': [{'vol': {'$gt': 0}}, {'volume': {'$gt': 0}}]}
