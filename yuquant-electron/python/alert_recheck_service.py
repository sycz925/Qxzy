"""手动同步数据完成后的收尾：收盘后用最新数据覆盖状态、复核当日盘中预警。

来源：上游 YuQuant tag 1.0.1 · app/server/services/alert_recheck_service.py
移植适配：仅做 import 适配（上游懒加载 app.* → 桌面平级 import；
上游 __import__ 动态模块名 app.engine.* → 桌面模块对象 watchlist_alert/ene_alert/stock_alert）。
算法、异常只记日志的语义与返回键均与上游 1:1 保持一致。

调用方（都是用户手动触发的同步动作）：
  - 一键更新 `OneClickUpdateOrchestrator._run` 结尾
  - 单日 / 月度重算 `DailyRecalcOrchestrator`
  - ETF 同步 `app/server/api/etf.py::_run_etf_sync` 结尾

盘中调用为空转：状态刷新看 `CLOSE_HOUR`（<15 点跳过），
预警复核要求「收盘后」且「当日行情已盘后落库」（`data_ts >= 15:00`）。
不使用定时器。
"""
import logging
from typing import Dict

import ene_alert
import stock_alert
import watchlist_alert
from stock_status_service import refresh_latest_if_stale

logger = logging.getLogger(__name__)


def post_sync_refresh_and_recheck() -> Dict:
    """收盘后：刷新最新交易日状态 → 复核当日盘中预警（成立→盘后，不成立→失效）。

    各步互不阻塞、异常只记日志，返回每步结果（盘中为空转结果）。
    """
    result: Dict = {'status': None, 'watchlist': None, 'etf': None, 'stock': None}
    try:
        result['status'] = refresh_latest_if_stale()
    except Exception as e:  # noqa: BLE001
        logger.warning(f'[同步收尾] 收盘后状态覆盖失败: {e}')

    for key, label, module in (
        ('watchlist', '关注预警', watchlist_alert),
        ('etf', 'ETF预警', ene_alert),
        ('stock', '股票预警', stock_alert),
    ):
        try:
            result[key] = module.recheck_after_close()
        except Exception as e:  # noqa: BLE001
            logger.warning(f'[同步收尾] {label}复核失败: {e}')
    return result
