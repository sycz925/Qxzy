"""照搬上游 tag 1.0.1 app/server/services/perf_stats.py（纯 stdlib，无 import 改动）。"""
from __future__ import annotations

# app/server/services/perf_stats.py
"""轻量性能观测辅助（阶段 0）

只做只读采样：进程 RSS、系统负载、Mongo explain 的 docsExamined/nReturned。
用于把「为什么慢」落到具体子项上，不参与业务逻辑。
"""

import logging
import os
import resource
import sys
from typing import Any, Dict

logger = logging.getLogger(__name__)


def process_rss_mb():
    """当前进程 RSS（MB）。macOS 的 ru_maxrss 单位是字节，Linux 是 KB。"""
    try:
        val = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        if sys.platform == 'darwin':
            return round(val / (1024 * 1024), 1)
        return round(val / 1024, 1)
    except Exception:  # noqa: BLE001
        return None


def system_load():
    """1/5/15 分钟系统平均负载（便于区分机器负载与代码退化）。"""
    try:
        return [round(x, 2) for x in os.getloadavg()]
    except Exception:  # noqa: BLE001
        return None


def runtime_snapshot() -> Dict[str, Any]:
    return {'rss_mb': process_rss_mb(), 'load': system_load()}


def explain_find(coll, query: dict, projection: dict = None,
                 sort=None, limit: int = None) -> Dict[str, Any]:
    """对 find 查询做 explain(executionStats)，返回扫描/返回/耗时统计。

    失败（或测试替身）时返回空 dict，绝不影响主流程。
    """
    try:
        cursor = coll.find(query, projection or {'_id': 0})
        if sort:
            cursor = cursor.sort(sort)
        if limit:
            cursor = cursor.limit(limit)
        plan = cursor.explain()
        es = (plan or {}).get('executionStats') or {}
        out = {
            'docs_examined': es.get('totalDocsExamined'),
            'keys_examined': es.get('totalKeysExamined'),
            'n_returned': es.get('nReturned'),
            'explain_ms': es.get('executionTimeMillis'),
        }
        # 测试替身（MagicMock）会产生非数值类型，过滤掉
        return {k: v for k, v in out.items() if isinstance(v, (int, float))}
    except Exception as e:  # noqa: BLE001
        logger.debug(f'[perf] explain 失败（忽略）: {e}')
        return {}
