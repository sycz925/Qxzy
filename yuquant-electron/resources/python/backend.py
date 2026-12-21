#!/usr/bin/env python3
"""
YuQuant Python 计算后端
通过 stdin/stdout JSON-RPC 与 Electron 主进程通信
提供：因子计算、数据同步、预警判定、数据源调用
"""

import sys
import json
import math
import logging
import threading
from typing import Any, Dict, List, Optional
from datetime import datetime, timedelta, timezone

# JSON-RPC 协议输出专用句柄：stdout 只允许协议帧（整行 + flush + 单写者锁）
_PROTOCOL_OUT = sys.stdout
_PROTOCOL_LOCK = threading.Lock()


def _write_message(message: Dict) -> None:
    """向 Electron 写入一行 JSON-RPC 消息（协议唯一出口，业务 print() 不得写 stdout）"""
    with _PROTOCOL_LOCK:
        _PROTOCOL_OUT.write(json.dumps(message, ensure_ascii=False) + '\n')
        _PROTOCOL_OUT.flush()


if __name__ == '__main__':
    # 作为 Electron 子进程运行：stdout 专用于协议帧，第三方库/业务代码的 print() 一律走 stderr
    sys.stdout = sys.stderr

# SQLite 数据访问层（Python 内置，零依赖）
import db as db_module
# ETF 因子引擎
import etf_engine
# 设置页服务（实体管理/通达信/语录/系统配置）
import settings as settings_module
# ETF 列表查询（照搬上游 get_etf_list 语义）
import etf_list as etf_list_module
# 全局任务服务 + ETF 后台同步（照搬 YuQuant task_manager + _run_etf_sync）
import task_service as task_service_module
import etf_sync_task as etf_sync_task_module
# 数据维护（对比/个股诊断/导入板块，照搬 factors.py + stock_diagnose_service.py）
import data_maintenance as maintenance_module
# ETF 预警查询（照搬上游 ene_alert.py get_alerts）
import etf_alert as etf_alert_module
# 行情数据（ETF详情/StockAnalysis：日线/快照/搜索/宽基监控，照搬上游 services+api）
import market_data as market_data_module
# 股票/板块列表页 + 强势板块 + 板块详情（照搬上游 stock_factory/sector_factory/strong_sector_service/market_review）
import list_pages as list_pages_module
import strong_stock_service as strong_stock_service_module
# 首页复盘日历 + 周/月总结（照搬上游 calendar.py + calendar_service.py + repositories）
import calendar_data as calendar_data_module
# 数据恢复状态检测（照搬上游 app/server/services/data_gap_service.py）
import data_gap_service as data_gap_service_module
# 一键更新（照搬上游 tag 1.0.1 app/server/api/one_click_update_v2.py）
import one_click_update_api as one_click_update_api_module
# 策略回测（照搬上游 app/server/services/strategy_service.py + strategy_repository.py）
import strategy_service as strategy_service_module
# 产业地图（照搬上游 app/server/services/industry_map_service.py + api/industry_map.py）
import industry_map_service as industry_map_service_module
# 截图压缩（照搬上游 api/screenshot.py）
import screenshot as screenshot_module
import market_services as market_services_module

import stock_alert as stock_alert_module
# 限售股解禁（照搬上游 api/restricted_release.py + restricted_release_service.py）
import restricted_release_service as restricted_release_service_module

# 自选股关注列表（照搬上游 api/watchlist.py + watchlist_repository.py）
import watchlist_data as watchlist_data_module

# 持仓风控（照搬上游 tag 1.0.1 api/position.py + services + engine/position_risk.py）
import position_data as position_data_module

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stderr
)
logger = logging.getLogger(__name__)


def _f(val):
    """安全转 float：None/空串/NaN/Inf 返回 None（供 SQLite 写入）"""
    if val is None or val == '':
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (ValueError, TypeError):
        return None


def _alert_time_to_utc_naive(value):
    """桌面适配：预警 created_at 以 ISO 文本存储，新写入记录带 +08:00 偏移；
    上游 Mongo 的 datetime 是 UTC naive，FastAPI 序列化为无时区 ISO 串，前端用
    `new Date(v + 'Z')` 解析。输出前统一折算为 UTC naive ISO，保持与上游 API 契约一致
    （否则带偏移的串再拼 Z 会得到 Invalid Date）。"""
    if not isinstance(value, str) or not value.strip():
        return value
    s = value.strip()
    if s.endswith('Z') or s.endswith('z'):
        s = s[:-1] + '+00:00'
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return value
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat()


def _normalize_alert_times(result):
    """把预警列表返回的 items[].created_at 归一化为上游格式（UTC naive ISO）。"""
    if isinstance(result, dict) and isinstance(result.get('items'), list):
        for it in result['items']:
            if isinstance(it, dict) and 'created_at' in it:
                it['created_at'] = _alert_time_to_utc_naive(it['created_at'])
    return result


# ============ JSON-RPC 通信 ============
class JSONRPCServer:
    def __init__(self):
        self.methods = {}
        self.running = False
        self._notify_progress = None
        self.register_method('ping', self.ping)
        # 健康检查（照搬上游 app/server/main.py::health_check /health）
        self.register_method('health:check', self.health_check)
        # ===== DB 方法（替代 Electron 主进程的 better-sqlite3）=====
        self.register_method('db:init', self.db_init)
        self.register_method('db:query', self.db_query)
        self.register_method('db:exec', self.db_exec)
        self.register_method('db:transaction', self.db_transaction)
        self.register_method('db:schema', self.db_schema)
        # ===== ETF 业务方法 =====
        self.register_method('etf:importBasics', self.etf_import_basics)
        self.register_method('etf:syncDaily', self.etf_sync_daily)
        self.register_method('etf:calcFactors', self.etf_calc_factors)
        self.register_method('etf:getList', self.etf_get_list)
        # ===== ETF 预警记录（照搬上游 alert.py /get + ene_alert.get_alerts）=====
        self.register_method('etf:alertList', self.etf_alert_list)
        self.register_method('stock:alertList', self.stock_alert_list)
        self.register_method('stock:alertCheck', self.stock_alert_check)
        self.register_method('stock:alertBackfill', self.stock_alert_backfill)
        # ===== 全局任务中心（照搬 YuQuant 任务模式）=====
        self.register_method('etf:syncStart', self.etf_sync_start)
        self.register_method('task:getStatus', self.task_get_status)
        self.register_method('task:getRunning', self.task_get_running)
        self.register_method('task:cancel', self.task_cancel)
        self.register_method('dataRecovery:getStatus', self.data_recovery_get_status)
        self.register_method('dataRecovery:recover', self.data_recovery_recover)
        self.register_method('dataRecovery:importData', self.data_recovery_import_data)
        self.register_method('strategy:list', self.strategy_list)
        self.register_method('strategy:detail', self.strategy_detail)
        self.register_method('strategy:rename', self.strategy_rename)
        self.register_method('strategy:matchDates', self.strategy_match_dates)
        self.register_method('industryMap:intersect', self.industry_map_intersect)
        self.register_method('industryMap:import', self.industry_map_import)
        self.register_method('industryMap:generate', self.industry_map_generate)
        self.register_method('industryMap:get', self.industry_map_get)
        self.register_method('industryMap:history', self.industry_map_history)
        self.register_method('industryMap:delete', self.industry_map_delete)
        self.register_method('industryMap:deepseekAvailable', self.industry_map_deepseek_available)
        self.register_method('industryMap:rpsRed', self.industry_map_rps_red)
        # ===== 数据维护（对比/个股诊断/导入板块）=====
        self.register_method('maintenance:compareStart', self.maintenance_compare_start)
        self.register_method('maintenance:compareStatus', self.maintenance_compare_status)
        self.register_method('maintenance:diagnoseStart', self.maintenance_diagnose_start)
        self.register_method('maintenance:importSectorCodes', self.maintenance_import_sector_codes)
        self.register_method('maintenance:importStocks', self.maintenance_import_stocks)
        self.register_method('maintenance:importSectors', self.maintenance_import_sectors)
        # ===== 交易日历 =====
        self.register_method('calendar:syncHolidays', self.calendar_sync_holidays)
        self.register_method('calendar:isWorkday', self.calendar_is_workday)
        self.register_method('calendar:latestWorkday', self.calendar_latest_workday)
        # ===== 设置页方法（实体管理/通达信/语录/系统配置）=====
        self.register_method('settings:listIndices', self.settings_list_indices)
        self.register_method('settings:listStocks', self.settings_list_stocks)
        self.register_method('settings:listSectors', self.settings_list_sectors)
        self.register_method('settings:listEtfs', self.settings_list_etfs)
        self.register_method('settings:searchIndices', self.settings_search_indices)
        self.register_method('settings:updateDisable', self.settings_update_disable)
        self.register_method('settings:createItem', self.settings_create_item)
        self.register_method('settings:quotesList', self.settings_quotes_list)
        self.register_method('settings:quotesAdd', self.settings_quotes_add)
        self.register_method('settings:quotesUpdate', self.settings_quotes_update)
        self.register_method('settings:quotesDelete', self.settings_quotes_delete)
        self.register_method('settings:deepseekGet', self.settings_deepseek_get)
        self.register_method('settings:deepseekSet', self.settings_deepseek_set)
        self.register_method('factor:leguleguTokenGet', self.factor_legulegu_token_get)
        self.register_method('factor:leguleguTokenSave', self.factor_legulegu_token_save)
        self.register_method('factor:leguleguTokenTest', self.factor_legulegu_token_test)
        self.register_method('settings:tdxList', self.settings_tdx_list)
        self.register_method('settings:tdxAdd', self.settings_tdx_add)
        self.register_method('settings:tdxRemove', self.settings_tdx_remove)
        self.register_method('settings:tdxSetPrimary', self.settings_tdx_set_primary)
        self.register_method('settings:tdxHealthCheck', self.settings_tdx_health_check)
        self.register_method('settings:testTdx', self.settings_test_tdx)
        # ===== 业务方法 =====
        self.register_method('sync_all', self.sync_all)
        self.register_method('calculate_factors', self.calculate_factors)
        self.register_method('check_alerts', self.check_alerts)
        self.register_method('fetch_stock_data', self.fetch_stock_data)
        self.register_method('fetch_etf_data', self.fetch_etf_data)
        # ===== 行情数据（ETF详情 / StockAnalysis）=====
        self.register_method('market:stockDaily', self.market_stock_daily)
        self.register_method('market:indexDaily', self.market_index_daily)
        self.register_method('market:sectorDaily', self.market_sector_daily)
        self.register_method('market:stockRps', self.market_stock_rps)
        self.register_method('market:stage2Status', self.market_stage2_status)
        self.register_method('market:quoteSnapshot', self.market_quote_snapshot)
        self.register_method('market:indices', self.market_indices)
        self.register_method('market:sectors', self.market_sectors)
        self.register_method('market:search', self.market_search)
        self.register_method('market:searchStocks', self.market_search_stocks)
        self.register_method('market:broadBaseMonitor', self.market_broad_base_monitor)
        self.register_method('market:broadBaseSync', self.market_broad_base_sync)
        # ===== 股票/板块列表页 + 强势板块 + 板块详情 =====
        self.register_method('factor:getStocks', self.factor_get_stocks)
        self.register_method('factor:getSectors', self.factor_get_sectors)
        self.register_method('factor:getStrongSectors', self.factor_get_strong_sectors)
        self.register_method('factor:getStrongStocks', self.factor_get_strong_stocks)
        self.register_method('factor:getSectorStocks', self.factor_get_sector_stocks)
        self.register_method('market:sectorDetail', self.market_sector_detail)
        # ===== 首页复盘日历 + 周/月总结（照搬上游 /api/calendar/*）=====
        self.register_method('calendar:dailySummary', self.calendar_daily_summary)
        self.register_method('calendar:latestTradeDate', self.calendar_latest_trade_date)
        self.register_method('calendar:tradingDays', self.calendar_trading_days)
        self.register_method('calendar:weekStatus', self.calendar_week_status)
        self.register_method('calendar:weeklyCached', self.calendar_weekly_cached)
        self.register_method('calendar:weeklySummary', self.calendar_weekly_summary)
        self.register_method('calendar:weeklyTask', self.calendar_weekly_task)
        self.register_method('calendar:weeklyInputData', self.calendar_weekly_input_data)
        self.register_method('calendar:monthlyCached', self.calendar_monthly_cached)
        self.register_method('calendar:monthlySummary', self.calendar_monthly_summary)
        self.register_method('calendar:monthlyTask', self.calendar_monthly_task)
        self.register_method('calendar:monthlyInputData', self.calendar_monthly_input_data)
        self.register_method('calendar:recalculateMonth', self.calendar_recalculate_month)
        self.register_method('calendar:fillAiAnalysis', self.calendar_fill_ai_analysis)
        self.register_method('calendar:generateSnapshots', self.calendar_generate_snapshots)
        self.register_method('calendar:clearSnapshots', self.calendar_clear_snapshots)
        self.register_method('calendar:taskStatus', self.calendar_task_status)
        self.register_method('calendar:tasksRunning', self.calendar_tasks_running)
        self.register_method('calendar:runningTasks', self.calendar_running_tasks)
        self.register_method('screenshot:compress', self.screenshot_compress)
        self.register_method('marketReview:aiAnalysis', self.market_review_ai_analysis)
        # 一键更新（照搬上游 tag 1.0.1 /api/one-click-update/*）
        self.register_method('oneClickUpdate:start', self.one_click_update_start)
        self.register_method('oneClickUpdate:syncTimeCheck', self.one_click_update_sync_time_check)
        self.register_method('oneClickUpdate:recalculateDate', self.one_click_update_recalculate_date)
        self.register_method('marketReview:overview', self.market_review_overview)
        self.register_method('marketReview:signals', self.market_review_signals)
        self.register_method('marketReview:newHighBlocks', self.market_review_new_high_blocks)
        self.register_method('marketReview:lowPositionSectors', self.market_review_low_position_sectors)
        self.register_method('marketReview:activeSectors', self.market_review_active_sectors)
        self.register_method('marketReview:baseData', self.market_review_base_data)
        self.register_method('marketReview:indexRatio', self.market_review_index_ratio)
        self.register_method('marketReview:aiAnalysis', self.market_review_ai_analysis_get)
        self.register_method('marketReview:generateAiAnalysis', self.market_review_generate_ai_analysis)
        self.register_method('marketReview:aiInputData', self.market_review_ai_input_data)
        self.register_method('marketReview:groupStats', self.market_review_group_stats)
        self.register_method('marketReview:sectorDetail', self.market_review_sector_detail)
        self.register_method('marketReview:statusBadge', self.market_review_status_badge)
        self.register_method('marketAnalysis:getAnalysis', self.market_analysis_get_analysis)
        self.register_method('marketAnalysis:getBubble', self.market_analysis_get_bubble)
        self.register_method('marketAnalysis:getActivePool', self.market_analysis_get_active_pool)
        self.register_method('restricted:summary', self.restricted_summary)
        self.register_method('restricted:detail', self.restricted_detail)
        self.register_method('restricted:sync', self.restricted_sync)
        self.register_method('watchlist:getList', self.watchlist_get_list)
        self.register_method('watchlist:add', self.watchlist_add)
        self.register_method('watchlist:remove', self.watchlist_remove)
        self.register_method('watchlist:setMark', self.watchlist_set_mark)
        self.register_method('watchlist:batchSetMarks', self.watchlist_batch_set_marks)
        self.register_method('watchlist:checkAlerts', self.watchlist_check_alerts)
        self.register_method('watchlist:backfillAlerts', self.watchlist_backfill_alerts)
        self.register_method('watchlist:getAlerts', self.watchlist_get_alerts)
        # ===== 持仓风控（照搬上游 tag 1.0.1 api/position.py）=====
        self.register_method('position:settings', self.position_settings)
        self.register_method('position:saveSettings', self.position_save_settings)
        self.register_method('position:createAccount', self.position_create_account)
        self.register_method('position:listAccounts', self.position_list_accounts)
        self.register_method('position:getAccount', self.position_get_account)
        self.register_method('position:updateAccount', self.position_update_account)
        self.register_method('position:deleteAccount', self.position_delete_account)
        self.register_method('position:dashboard', self.position_dashboard)
        self.register_method('position:getBar', self.position_get_bar)
        self.register_method('position:preview', self.position_preview)
        self.register_method('position:create', self.position_create)
        self.register_method('position:list', self.position_list)
        self.register_method('position:refreshAll', self.position_refresh_all)
        self.register_method('position:alerts', self.position_alerts)
        self.register_method('position:listPeriods', self.position_list_periods)
        self.register_method('position:periodReview', self.position_period_review)
        self.register_method('position:detail', self.position_detail)
        self.register_method('position:trajectory', self.position_trajectory)
        self.register_method('position:revokeSell', self.position_revoke_sell)
        self.register_method('position:close', self.position_close)
        self.register_method('position:sell', self.position_sell)
        self.register_method('position:refresh', self.position_refresh)
        self.register_method('position:delete', self.position_delete)
        
    def register_method(self, name: str, func):
        self.methods[name] = func

    # ============ 交易日历（移植自 YuQuant app/data/holidays.py）============
    def calendar_sync_holidays(self, params: Dict = None) -> Dict:
        """同步法定节假日到 SQLite。params: {"years":[2026,2027]}"""
        import holidays as holidays_module
        p = params or {}
        years = p.get('years')
        if not years:
            y = datetime.now().year
            years = [y, y + 1]
        result = {}
        for year in years:
            n = len(holidays_module._get_holidays(int(year)))
            result[str(year)] = n
        total = db_module.query('SELECT COUNT(*) AS c FROM holidays')[0]['c']
        logger.info(f"[日历] 节假日同步完成: {result}")
        return {"success": True, "years": result, "total": total}

    def calendar_is_workday(self, params: Dict = None) -> Dict:
        """判断某日是否交易日。params: {"date":"YYYYMMDD"}"""
        import holidays as holidays_module
        date = (params or {}).get('date') or datetime.now().strftime('%Y%m%d')
        return {
            "date": date,
            "is_workday": holidays_module.is_workday(date),
            "is_holiday": holidays_module.is_holiday(date),
        }

    def calendar_latest_workday(self, params: Dict = None) -> Dict:
        """返回 <= 指定日期的最近交易日（今天休市则往前找）"""
        import holidays as holidays_module
        date = (params or {}).get('date') or datetime.now().strftime('%Y%m%d')
        return {"date": date, "latest_workday": holidays_module.latest_workday(date)}

    def ping(self, params: Dict = None) -> Dict:
        return {"status": "ok", "time": datetime.now().isoformat()}

    def health_check(self, params: Dict = None) -> Dict:
        """照搬上游 app/server/main.py:203-215 GET /health：
        返回 {status:'ok', timestamp, version, latest_trade_date}。
        """
        try:
            latest = calendar_data_module.rpc_latest_trade_date({}).get('latest_trade_date')
        except Exception:
            latest = None
        return {
            "status": "ok",
            "timestamp": datetime.now().isoformat(),
            "version": "1.0.0",
            "latest_trade_date": latest,
        }

    # ============ 设置页 JSON-RPC 方法（薄包装，业务在 settings 模块）============
    @staticmethod
    def _settings_call(fn, params=None, **defaults):
        import inspect
        p = dict(params or {})
        for k, v in defaults.items():
            p.setdefault(k, v)
        # 只传函数能接受的参数：前端管理弹窗对所有类别统一传 {keyword}，
        # 但 list_indices() 等不接受该参数，直接 fn(**p) 会报 unexpected keyword argument。
        try:
            sig = inspect.signature(fn)
            accepts_any = any(x.kind == inspect.Parameter.VAR_KEYWORD
                              for x in sig.parameters.values())
            if not accepts_any:
                allowed = set(sig.parameters.keys())
                p = {k: v for k, v in p.items() if k in allowed}
        except (ValueError, TypeError):
            pass
        try:
            return fn(**p)
        except settings_module.QuoteError as e:
            return {"success": False, "message": e.message}
        except Exception as e:
            logger.exception(f'[settings] {fn.__name__} 失败')
            return {"success": False, "message": str(e)}

    def settings_list_indices(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.list_indices, params)

    def settings_list_stocks(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.list_stocks, params, keyword='', page=1, page_size=50)

    def settings_list_sectors(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.list_sectors, params, keyword='', page=1, page_size=50)

    def settings_list_etfs(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.list_etfs, params, keyword='')

    def settings_search_indices(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.search_indices, params, keyword='')

    def settings_update_disable(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.update_disable, params)

    def settings_create_item(self, params: Dict = None) -> Dict:
        # 上游前端传扁平 {category, code, name, source/tdx_code}，create_item(category, item) 需拆包
        p = params or {}
        item = {k: p[k] for k in ('code', 'name', 'source', 'tdx_code') if k in p}
        try:
            return settings_module.create_item(p.get('category', ''), item)
        except Exception as e:
            return {'success': False, 'message': str(e)}

    def settings_quotes_list(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.quotes_list, params)

    def settings_quotes_add(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.quotes_add, params)

    def settings_quotes_update(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.quotes_update, params)

    def settings_quotes_delete(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.quotes_delete, params)

    def settings_deepseek_get(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.deepseek_get, params)

    def settings_deepseek_set(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.deepseek_set, params)

    def factor_legulegu_token_get(self, params: Dict = None) -> Dict:
        """GET /api/factors/config/legulegu-token（照搬上游 factors.py:859-869，只返回脱敏值）"""
        try:
            from legulegu_service import get_legulegu_token_status
            return {'success': True, **get_legulegu_token_status()}
        except Exception as e:
            logger.error(f'获取乐咕乐股 Token 配置失败: {e}')
            return {'success': False, 'message': str(e), 'configured': False,
                    'source': '', 'token_masked': ''}

    def factor_legulegu_token_save(self, params: Dict = None) -> Dict:
        """POST /api/factors/config/legulegu-token（照搬上游 factors.py:872-884；空串表示清除）"""
        try:
            from legulegu_service import set_legulegu_token
            token = (params or {}).get('token')
            cleaned = (token or '').strip()
            status = set_legulegu_token(cleaned)
            return {'success': True,
                    'message': '已保存' if cleaned else '已清除设置页 Token',
                    **status}
        except Exception as e:
            logger.error(f'保存乐咕乐股 Token 失败: {e}')
            return {'success': False, 'message': str(e)}

    def factor_legulegu_token_test(self, params: Dict = None) -> Dict:
        """POST /api/factors/config/legulegu-token/test（照搬上游 factors.py:887-896）"""
        try:
            from legulegu_service import validate_legulegu_token
            return validate_legulegu_token((params or {}).get('token'))
        except Exception as e:
            logger.error(f'测试乐咕乐股 Token 失败: {e}')
            return {'success': False, 'valid': False, 'message': str(e)}

    def settings_tdx_list(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.tdx_list, params)

    def settings_tdx_add(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.tdx_add, params, port=7709, name='')

    def settings_tdx_remove(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.tdx_remove, params, port=7709)

    def settings_tdx_set_primary(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.tdx_set_primary, params, port=7709)

    def settings_tdx_health_check(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.tdx_health_check, params)

    def settings_test_tdx(self, params: Dict = None) -> Dict:
        return self._settings_call(settings_module.test_tdx, params)

    # ============ DB JSON-RPC 方法 ============
    def db_init(self, params: Dict = None) -> Dict:
        """初始化数据库路径并建表。params: {"db_path": "..."}"""
        db_path = (params or {}).get('db_path')
        if not db_path:
            raise ValueError("db_path 不能为空")
        result = db_module.init_db(db_path)
        # 照上游 main.py::lifespan 启动时 _cleanup_sync_tasks() → clear_all()：
        # 清空 sync_tasks（僵尸 running/pending 任务与历史记录一并清除），
        # 否则上次未完成的任务行会让重启后的 TaskCenter 播种出旧通知
        # "ETF同步(1/5) 同步ETF日线(200/1)"。
        try:
            r = db_module.execute("DELETE FROM sync_tasks")
            n = r.get('changes', 0) if isinstance(r, dict) else r
            logger.info(f"[任务] 启动清理 sync_tasks，清除 {n} 条记录")
        except Exception as e:
            logger.warning(f"[任务] 启动清理 sync_tasks 失败: {e}")
        # 桌面适配：上游 pytdx_source 在 import 时即从配置装载 TDX 服务器列表；桌面
        # TDX_SERVERS 初始为空，须由 init_servers 从 SQLite 装载。此前只有 ETF 同步 RPC
        # 才会调用，冷启动后直接一键更新时个股/ETF 拿不到任何连接（全部 0 成功被跳过）。
        try:
            import pytdx_source
            n = pytdx_source.init_servers(db_path)
            logger.info(f"[pytdx] 启动加载通达信服务器 {n} 个")
        except Exception as e:
            logger.warning(f"[pytdx] 启动加载通达信服务器失败: {e}")
        return result

    def db_query(self, params: Dict = None) -> Dict:
        """SELECT 查询。params: {"sql": "...", "params": [...]}"""
        p = params or {}
        sql = p.get('sql')
        if not sql:
            raise ValueError("sql 不能为空")
        rows = db_module.query(sql, p.get('params'))
        return {"rows": rows}

    def db_exec(self, params: Dict = None) -> Dict:
        """执行写操作。params: {"sql": "...", "params": [...]}"""
        p = params or {}
        sql = p.get('sql')
        if not sql:
            raise ValueError("sql 不能为空")
        return db_module.execute(sql, p.get('params'))

    def db_transaction(self, params: Dict = None) -> Dict:
        """事务批量执行。params: {"operations": [{"sql": ..., "params": [...]}]}"""
        p = params or {}
        operations = p.get('operations')
        if not operations:
            raise ValueError("operations 不能为空")
        return db_module.execute_many(operations)

    def db_schema(self, params: Dict = None) -> Dict:
        """返回数据库表结构（调试用）"""
        return {"tables": db_module.get_schema_info()}

    def etf_get_list(self, params: Dict = None) -> Dict:
        """ETF 列表（照搬上游 get_etf_list 语义）"""
        return etf_list_module.get_etf_list(params)

    # ============ 行情数据（ETF详情 / StockAnalysis）============
    def market_stock_daily(self, params: Dict = None) -> Dict:
        return market_data_module.get_stock_daily(params)

    def market_index_daily(self, params: Dict = None) -> Dict:
        return market_data_module.get_index_daily(params)

    def market_sector_daily(self, params: Dict = None) -> Dict:
        return market_data_module.get_sector_daily(params)

    def market_stock_rps(self, params: Dict = None) -> Dict:
        return market_data_module.get_stock_rps(params)

    def market_stage2_status(self, params: Dict = None) -> Dict:
        return market_data_module.get_stage2_status(params)

    def market_quote_snapshot(self, params: Dict = None) -> Dict:
        return market_data_module.get_quote_snapshot(params)

    def market_indices(self, params: Dict = None) -> Dict:
        return market_data_module.get_indices(params)

    def market_sectors(self, params: Dict = None) -> Dict:
        return market_data_module.get_sectors(params)

    def market_search(self, params: Dict = None) -> Dict:
        return market_data_module.get_search(params)

    def market_search_stocks(self, params: Dict = None) -> Dict:
        return market_data_module.get_search_stocks(params)

    def market_broad_base_monitor(self, params: Dict = None) -> Dict:
        return market_data_module.get_broad_base_monitor(params)

    def market_broad_base_sync(self, params: Dict = None) -> Dict:
        return market_data_module.get_broad_base_sync(params)

    # ============ 股票/板块列表页 + 强势板块 + 板块详情 ============
    def factor_get_stocks(self, params: Dict = None) -> Dict:
        return list_pages_module.get_stock_list(params)

    def factor_get_sectors(self, params: Dict = None) -> Dict:
        return list_pages_module.get_sector_list(params)

    def factor_get_strong_sectors(self, params: Dict = None) -> Dict:
        return list_pages_module.get_strong_sectors(params)

    def factor_get_strong_stocks(self, params: Dict = None) -> Dict:
        p = params or {}
        return strong_stock_service_module.get_strong_stocks(p.get('trade_date') or p.get('date'))

    def factor_get_sector_stocks(self, params: Dict = None) -> Dict:
        p = params or {}
        return list_pages_module.get_sector_stocks(p.get('code'), p)

    def market_sector_detail(self, params: Dict = None) -> Dict:
        p = params or {}
        return list_pages_module.get_sector_detail(p.get('code') or p.get('sector_code'), p)


    # ============ 首页复盘日历 + 周/月总结（照搬上游 /api/calendar/*）============
    def calendar_daily_summary(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_daily_summary(params or {})

    def calendar_latest_trade_date(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_latest_trade_date(params or {})

    def calendar_trading_days(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_trading_days(params or {})

    def calendar_week_status(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_week_status(params or {})

    def calendar_weekly_cached(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_weekly_cached(params or {})

    def calendar_weekly_summary(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_weekly_summary(params or {})

    def calendar_weekly_task(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_weekly_task(params or {})

    def calendar_weekly_input_data(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_weekly_input_data(params or {})

    def calendar_monthly_cached(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_monthly_cached(params or {})

    def calendar_monthly_summary(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_monthly_summary(params or {})

    def calendar_monthly_task(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_monthly_task(params or {})

    def calendar_monthly_input_data(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_monthly_input_data(params or {})

    def calendar_recalculate_month(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_recalculate_month(params or {})

    def calendar_fill_ai_analysis(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_fill_ai_analysis(params or {})

    def calendar_generate_snapshots(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_generate_snapshots(params or {})

    def calendar_clear_snapshots(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_clear_snapshots(params or {})

    def calendar_task_status(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_task_status(params or {})

    def calendar_tasks_running(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_tasks_running(params or {})

    def calendar_running_tasks(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_running_tasks(params or {})

    def screenshot_compress(self, params: Dict = None) -> Dict:
        return screenshot_module.rpc_compress(params or {})

    def market_review_ai_analysis(self, params: Dict = None) -> Dict:
        return calendar_data_module.rpc_market_review_ai_analysis(params or {})

    def one_click_update_start(self, params: Dict = None) -> Dict:
        return one_click_update_api_module.rpc_start_update(params or {})

    def one_click_update_sync_time_check(self, params: Dict = None) -> Dict:
        return one_click_update_api_module.rpc_sync_time_check(params or {})

    def one_click_update_recalculate_date(self, params: Dict = None) -> Dict:
        return one_click_update_api_module.rpc_recalculate_date(params or {})

    def market_review_overview(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_overview(params or {})

    def market_review_signals(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_signals(params or {})

    def market_review_new_high_blocks(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_new_high_blocks(params or {})

    def market_review_low_position_sectors(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_low_position_sectors(params or {})

    def market_review_active_sectors(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_active_sectors(params or {})

    def market_review_base_data(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_base_data(params or {})

    def market_review_index_ratio(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_index_ratio(params or {})

    def market_review_ai_analysis_get(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_ai_analysis(params or {})

    def market_review_generate_ai_analysis(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_generate_ai_analysis(params or {})

    def market_review_ai_input_data(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_ai_input_data(params or {})

    def market_review_group_stats(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_group_stats(params or {})

    def market_review_sector_detail(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_sector_detail(params or {})

    def market_review_status_badge(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_status_badge(params or {})

    def market_analysis_get_analysis(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_get_analysis(params or {})

    def market_analysis_get_bubble(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_get_bubble(params or {})

    def market_analysis_get_active_pool(self, params: Dict = None) -> Dict:
        return market_services_module.rpc_get_active_pool(params or {})

    # ============ 限售股解禁（照搬上游 api/restricted_release.py）============
    def restricted_summary(self, params: Dict = None) -> Dict:
        """GET /restricted-release/summary?year=2010..2030"""
        p = params or {}
        year = int(p.get('year') or 0)
        if not (2010 <= year <= 2030):
            raise ValueError(f'年份需在 2010-2030 之间，收到: {year}')
        try:
            return restricted_release_service_module.get_restricted_release_service().get_monthly_summary(year)
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(str(e))

    def restricted_detail(self, params: Dict = None) -> Dict:
        """GET /restricted-release/detail?year=2010..2030&month=1..12"""
        p = params or {}
        year = int(p.get('year') or 0)
        month = int(p.get('month') or 0)
        if not (2010 <= year <= 2030):
            raise ValueError(f'年份需在 2010-2030 之间，收到: {year}')
        if not (1 <= month <= 12):
            raise ValueError(f'月份需在 1-12 之间，收到: {month}')
        try:
            return restricted_release_service_module.get_restricted_release_service().get_monthly_detail(year, month)
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(str(e))

    def restricted_sync(self, params: Dict = None) -> Dict:
        """POST /restricted-release/sync?year=2010..2030"""
        p = params or {}
        year = int(p.get('year') or 0)
        if not (2010 <= year <= 2030):
            raise ValueError(f'年份需在 2010-2030 之间，收到: {year}')
        try:
            result = restricted_release_service_module.get_restricted_release_service().sync_year_data(year)
            if not result.get('success'):
                raise ValueError(result.get('message') or '同步失败')
            return result
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(str(e))

    # ============ 自选股关注列表（照搬上游 api/watchlist.py）============
    def watchlist_get_list(self, params: Dict = None) -> Dict:
        return watchlist_data_module.rpc_get_list(params or {})

    def watchlist_add(self, params: Dict = None) -> Dict:
        return watchlist_data_module.rpc_add(params or {})

    def watchlist_remove(self, params: Dict = None) -> Dict:
        return watchlist_data_module.rpc_remove(params or {})

    def watchlist_set_mark(self, params: Dict = None) -> Dict:
        return watchlist_data_module.rpc_set_mark(params or {})

    def watchlist_batch_set_marks(self, params: Dict = None) -> Dict:
        return watchlist_data_module.rpc_batch_set_marks(params or {})

    def watchlist_check_alerts(self, params: Dict = None) -> Dict:
        return watchlist_data_module.rpc_check_alerts(params or {})

    def watchlist_backfill_alerts(self, params: Dict = None) -> Dict:
        return watchlist_data_module.rpc_backfill_alerts(params or {})

    def watchlist_get_alerts(self, params: Dict = None) -> Dict:
        return _normalize_alert_times(watchlist_data_module.rpc_get_alerts(params or {}))

    # ============ 持仓风控（照搬上游 tag 1.0.1 api/position.py）============
    def position_settings(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_settings(params or {})

    def position_save_settings(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_saveSettings(params or {})

    def position_create_account(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_createAccount(params or {})

    def position_list_accounts(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_listAccounts(params or {})

    def position_get_account(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_getAccount(params or {})

    def position_update_account(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_updateAccount(params or {})

    def position_delete_account(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_deleteAccount(params or {})

    def position_dashboard(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_dashboard(params or {})

    def position_get_bar(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_getBar(params or {})

    def position_preview(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_preview(params or {})

    def position_create(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_create(params or {})

    def position_list(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_list(params or {})

    def position_refresh_all(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_refreshAll(params or {})

    def position_alerts(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_alerts(params or {})

    def position_list_periods(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_listPeriods(params or {})

    def position_period_review(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_periodReview(params or {})

    def position_detail(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_detail(params or {})

    def position_trajectory(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_trajectory(params or {})

    def position_revoke_sell(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_revokeSell(params or {})

    def position_close(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_close(params or {})

    def position_sell(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_sell(params or {})

    def position_refresh(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_refresh(params or {})

    def position_delete(self, params: Dict = None) -> Dict:
        return position_data_module.rpc_delete(params or {})

    def etf_alert_list(self, params: Dict = None) -> Dict:
        """ETF 预警记录（照搬上游 GET /etf/alerts + ene_alert.get_alerts）"""
        p = params or {}
        try:
            return _normalize_alert_times(etf_alert_module.get_alerts(
                start_date=p.get('start_date'), end_date=p.get('end_date'),
                page=int(p.get('page') or 1),
                page_size=int(p.get('page_size') or 50),
                category=p.get('category') or None))
        except ValueError as e:
            return {'success': False, 'message': str(e), 'items': [], 'total': 0}

    def stock_alert_list(self, params: Dict = None) -> Dict:
        """股票预警记录（照搬上游 GET /stocks/alerts + stock_alert.get_alerts）"""
        p = params or {}
        try:
            page = int(p.get('page') or 1)
            page_size = int(p.get('page_size') or 50)
            return _normalize_alert_times(stock_alert_module.get_alerts(
                p.get('start_date'), p.get('end_date'), page, page_size,
                p.get('category') or None))
        except ValueError as e:
            return {'success': False, 'message': str(e), 'items': [], 'total': 0}

    def stock_alert_check(self, params: Dict = None) -> Dict:
        """扫描最近交易日生成股票预警（照搬上游 POST /stocks/alerts/check）"""
        p = params or {}
        try:
            max_dates = int(p.get('max_dates') or 1)
            if max_dates < 1 or max_dates > 20:
                return {'success': False, 'message': f'扫描交易日数量需在 1-20 之间，收到 {max_dates}'}
            return stock_alert_module.check_latest(max_dates=max_dates)
        except Exception as e:  # noqa: BLE001 - 与上游端点一致返回 success:False
            logger.error(f"股票预警扫描失败: {e}")
            return {'success': False, 'message': str(e)}

    def stock_alert_backfill(self, params: Dict = None) -> Dict:
        """回补最近 N 个交易日股票预警（照搬上游 POST /stocks/alerts/backfill）"""
        p = params or {}
        try:
            days = int(p.get('days') or 20)
            if days < 1 or days > 200:
                return {'success': False, 'message': f'回补交易日数量需在 1-200 之间，收到 {days}'}
            return stock_alert_module.backfill_alerts(max_dates=days)
        except Exception as e:  # noqa: BLE001 - 与上游端点一致返回 success:False
            logger.error(f"股票预警回补失败: {e}")
            return {'success': False, 'message': str(e)}

    def etf_sync_start(self, params: Dict = None) -> Dict:
        """启动 ETF 同步后台任务（照上游 POST /etf/sync：立即返回 task_id）"""
        steps = [
            {'key': 'daily', 'name': '同步ETF日线', 'total_count': 0},
            {'key': 'rps', 'name': '计算ETF RPS/因子', 'total_count': 1},
            {'key': 'derive', 'name': '补全ETF均线', 'total_count': 1},
            {'key': 'alert', 'name': '计算ENE预警', 'total_count': 1},
            {'key': 'share', 'name': '同步宽基份额', 'total_count': 1},
        ]
        try:
            task_id = task_service_module.create_task('ETF同步', steps)
            t = threading.Thread(target=etf_sync_task_module.run_etf_sync,
                                 args=(task_id,), daemon=True)
            t.start()
            return {'success': True, 'task_id': task_id, 'message': 'ETF同步已启动'}
        except Exception as e:
            logger.exception('[ETF] 启动同步任务失败')
            return {'success': False, 'message': f'启动失败: {e}'}

    def task_get_status(self, params: Dict = None) -> Dict:
        task_id = (params or {}).get('task_id')
        if not task_id:
            return {'status': 'not_found', 'task_id': task_id}
        return task_service_module.get_status(task_id)

    def task_get_running(self, params: Dict = None) -> Dict:
        return task_service_module.get_running()

    def task_cancel(self, params: Dict = None) -> Dict:
        """取消运行中的任务 —— 照搬上游 api/sync.py::cancel_task（DELETE /api/sync/task/{task_id}）。

        任务已处于 completed/failed/cancelled 时无需取消；否则置为 cancelled，
        工作线程在下次 is_cancelled 检查时停止（数据恢复「暂停」即走此接口）。
        """
        task_id = (params or {}).get('task_id')
        if not task_id:
            return {'success': False, 'message': '缺少 task_id'}
        try:
            st = task_service_module.get_status(task_id)
            if not st or st.get('status') == 'not_found':
                return {'success': False, 'message': '任务不存在'}
            if st.get('status') in ('completed', 'failed', 'cancelled'):
                return {'success': True, 'message': f"任务已处于 {st['status']} 状态，无需取消"}
            from task_repository_adapter import get_task_repo
            get_task_repo().cancel_task(task_id)
            return {'success': True, 'message': '任务取消请求已发送，工作线程将在下次检查时停止'}
        except Exception as e:
            logger.error(f"取消任务失败: {e}")
            return {'success': False, 'message': str(e)}

    # ============ 数据恢复（照搬上游 api/data_recovery.py + services/data_gap_service.py）============
    def data_recovery_get_status(self, params: Dict = None) -> Dict:
        """GET /data-recovery/status —— 查询数据缺失状态（真实实现）"""
        try:
            return data_gap_service_module.get_status()
        except Exception as e:
            logger.error(f"数据恢复状态查询失败: {e}")
            return {'success': False, 'message': str(e)}

    def data_recovery_import_data(self, params: Dict = None) -> Dict:
        """首次导入初始数据文件（SQLite 裸文件）到当前应用库。

        params: {"file_path": "..."}。校验文件是有效 SQLite 且含业务表后，
        用 SQLite backup API 覆盖当前库（保留当前库路径），随后重建连接。
        这是 Electron 适配层能力，上游无对应端点（上游是 MongoDB 直连）。
        """
        import os
        import sqlite3
        file_path = (params or {}).get('file_path')
        if not file_path:
            return {'success': False, 'message': 'file_path 不能为空'}
        file_path = os.path.abspath(os.path.expanduser(str(file_path)))
        if not os.path.isfile(file_path):
            return {'success': False, 'message': f'文件不存在: {file_path}'}
        target = db_module.get_db_path()
        if not target:
            return {'success': False, 'message': '数据库未初始化，请先调用 db:init'}
        if os.path.abspath(file_path) == os.path.abspath(target):
            return {'success': False, 'message': '源文件就是当前数据库，无需导入'}
        # 校验：源文件必须是有效 SQLite，且含核心业务表
        try:
            src = sqlite3.connect(f'file:{file_path}?mode=ro', uri=True)
            names = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'stock_daily' not in names or 'stock_basics' not in names:
                src.close()
                return {'success': False, 'message': '不是有效的初始数据文件（缺少业务表）'}
            src.close()
        except sqlite3.Error as e:
            return {'success': False, 'message': f'无法读取 SQLite 文件: {e}'}
        # 覆盖当前库：先关闭本线程连接，backup 到目标，再重连
        try:
            local = getattr(db_module._local, 'conn', None)
            if local is not None:
                local.close()
                db_module._local.conn = None
            src = sqlite3.connect(f'file:{file_path}?mode=ro', uri=True)
            dst = sqlite3.connect(target)
            src.backup(dst)
            dst.close()
            src.close()
            db_module.init_db(target)  # 重建连接 + 补齐表/索引
            logger.info(f"[数据导入] 已导入初始数据: {file_path} -> {target}")
            return {'success': True, 'message': '初始数据导入成功', 'path': target}
        except Exception as e:
            logger.error(f"[数据导入] 失败: {e}", exc_info=True)
            # 尽力恢复连接
            try:
                db_module.init_db(target)
            except Exception:
                pass
            return {'success': False, 'message': f'导入失败: {e}'}

    def data_recovery_recover(self, params: Dict = None) -> Dict:
        """POST /data-recovery/recover —— 照搬上游 api/data_recovery.py::start_recovery

        取消正在运行的任务 → 复用一键更新多日管线 execute_recovery()；
        无缺失交易日时返回 success=False（与上游一致，非 mock）。
        桌面端扩展（用户要求）：可传 start_date / end_date（YYYYMMDD）指定补全区间，
        默认最近缺失交易日 → 预期最新交易日，最远可拉长到 5 年前；缺省时与上游一致。
        """
        try:
            from task_repository_adapter import get_task_repo
            from orchestrators import get_one_click_orchestrator
            p = params or {}
            start_date = p.get('start_date') or None
            end_date = p.get('end_date') or None
            if start_date or end_date:
                from list_pages import _norm_date
                try:
                    start_date = _norm_date(start_date) if start_date else None
                    end_date = _norm_date(end_date) if end_date else None
                except ValueError as e:
                    return {'success': False, 'message': str(e), 'already_running': False}
                if start_date and end_date and start_date > end_date:
                    return {'success': False, 'message': '开始日期不能晚于结束日期', 'already_running': False}
            task_repo = get_task_repo()
            running = task_repo.get_running_task()
            if running:
                task_repo.cancel_task(running['task_id'])
            orchestrator = get_one_click_orchestrator()
            if start_date or end_date:
                task_id = orchestrator.execute_recovery(start_date=start_date, end_date=end_date)
            else:
                task_id = orchestrator.execute_recovery()
            if not task_id:
                return {'success': False, 'message': '当前没有需要恢复的交易日数据', 'already_running': False}
            return {'success': True, 'message': '数据恢复已启动', 'task_id': task_id, 'already_running': False}
        except Exception as e:
            logger.error(f"数据恢复启动失败: {e}")
            return {'success': False, 'message': str(e), 'already_running': False}

    # ============ 策略（照搬上游 api/strategy.py + services/strategy_service.py）============
    def strategy_list(self, params: Dict = None) -> Dict:
        """GET /api/strategies"""
        try:
            return {'success': True, 'data': strategy_service_module.list_strategies()}
        except Exception as e:
            logger.error(f"获取策略列表失败: {e}")
            return {'success': False, 'data': [], 'error': str(e)}

    def strategy_detail(self, params: Dict = None) -> Dict:
        """GET /api/strategies/{strategy_id}"""
        p = params or {}
        sid = p.get('strategy_id') or p.get('id')
        if not sid:
            return {'success': False, 'data': None, 'error': '缺少策略 id'}
        try:
            detail = strategy_service_module.run_strategy(sid)
        except Exception as e:
            logger.error(f"获取策略详情失败: {e}")
            return {'success': False, 'data': None, 'error': str(e)}
        if detail is None:
            return {'success': False, 'data': None, 'error': f'策略不存在: {sid}'}
        return {'success': True, 'data': detail}

    def strategy_rename(self, params: Dict = None) -> Dict:
        """PUT /api/strategies/{strategy_id}/name"""
        p = params or {}
        sid = p.get('strategy_id') or p.get('id')
        name = p.get('name')
        if not sid:
            return {'success': False, 'error': '缺少策略 id'}
        try:
            data = strategy_service_module.rename_strategy(sid, name)
            return {'success': True, 'data': data}
        except LookupError as e:
            return {'success': False, 'error': str(e), 'status_code': 404}
        except ValueError as e:
            return {'success': False, 'error': str(e), 'status_code': 400}
        except Exception as e:
            logger.error(f"重命名策略失败: {e}")
            return {'success': False, 'error': str(e)}

    def strategy_match_dates(self, params: Dict = None) -> Dict:
        """POST /api/strategies/match-dates（日历匹配）"""
        p = params or {}
        dates = p.get('dates') or []
        try:
            return {'success': True, 'data': strategy_service_module.match_strategies_for_dates(dates)}
        except Exception as e:
            logger.error(f"策略日期匹配失败: {e}")
            return {'success': False, 'data': {}, 'error': str(e)}

    # ============ 产业地图（照搬上游 api/industry_map.py + services/industry_map_service.py）============
    def industry_map_intersect(self, params: Dict = None) -> Dict:
        """POST /api/industry-map/intersect"""
        p = params or {}
        try:
            keywords = [k for k in (p.get('keywords') or []) if k and str(k).strip()]
            if not keywords:
                return {'success': False, 'error': 'keywords 不能为空', 'status_code': 400}
            result = industry_map_service_module.get_industry_intersection(keywords)
            return {'success': True, 'count': len(result), 'data': result}
        except Exception as e:
            logger.error(f"求产业交集失败: {e}")
            return {'success': False, 'error': f'求产业交集失败: {e}', 'status_code': 500}

    def industry_map_import(self, params: Dict = None) -> Dict:
        """POST /api/industry-map/import"""
        p = params or {}
        import json as _json
        try:
            result = industry_map_service_module.import_industry_map(p.get('json_text'), p.get('keyword'))
            return {'success': True, 'data': result}
        except _json.JSONDecodeError as e:
            return {'success': False, 'error': f'JSON 解析失败: {e}', 'status_code': 400}
        except ValueError as e:
            return {'success': False, 'error': str(e), 'status_code': 400}
        except Exception as e:
            logger.error(f"导入产业链失败: {e}")
            return {'success': False, 'error': f'导入失败: {e}', 'status_code': 500}

    def industry_map_generate(self, params: Dict = None) -> Dict:
        """POST /api/industry-map/generate"""
        p = params or {}
        try:
            keyword = (p.get('keyword') or '').strip()
            if not keyword:
                return {'success': False, 'error': '产业关键字不能为空', 'status_code': 400}
            refresh = bool(p.get('refresh'))
            if not refresh:
                cached = industry_map_service_module.get_cached_industry_map(keyword)
                if cached:
                    return {'success': True, 'cached': True, 'data': cached}
            from deepseek_analyst import is_deepseek_available
            available, msg = is_deepseek_available()
            if not available:
                return {'success': False, 'error': msg, 'status_code': 400}
            task_id = industry_map_service_module.start_industry_map_task(keyword)
            return {'success': True, 'cached': False, 'task_id': task_id}
        except Exception as e:
            logger.error(f"生成产业地图失败: {e}")
            return {'success': False, 'error': f'生成产业地图失败: {e}', 'status_code': 500}

    def industry_map_get(self, params: Dict = None) -> Dict:
        """GET /api/industry-map"""
        p = params or {}
        try:
            cached = industry_map_service_module.get_cached_industry_map((p.get('keyword') or '').strip())
            return {'success': True, 'data': cached}
        except Exception as e:
            logger.error(f"查询产业地图失败: {e}")
            return {'success': False, 'error': f'查询产业地图失败: {e}', 'status_code': 500}

    def industry_map_history(self, params: Dict = None) -> Dict:
        """GET /api/industry-map/history"""
        try:
            return {'success': True, 'data': industry_map_service_module.list_history()}
        except Exception as e:
            logger.error(f"查询产业地图历史失败: {e}")
            return {'success': False, 'error': f'查询历史失败: {e}', 'status_code': 500}

    def industry_map_delete(self, params: Dict = None) -> Dict:
        """DELETE /api/industry-map"""
        p = params or {}
        try:
            keyword = (p.get('keyword') or '').strip()
            if not keyword:
                return {'success': False, 'error': '产业关键字不能为空', 'status_code': 400}
            deleted = industry_map_service_module.delete_cached_industry_map(keyword)
            return {'success': True, 'deleted': deleted}
        except Exception as e:
            logger.error(f"删除产业地图失败: {e}")
            return {'success': False, 'error': f'删除产业地图失败: {e}', 'status_code': 500}

    def industry_map_deepseek_available(self, params: Dict = None) -> Dict:
        """GET /api/industry-map/deepseek-available"""
        from deepseek_analyst import is_deepseek_available
        available, msg = is_deepseek_available()
        return {'available': available, 'message': msg}

    def industry_map_rps_red(self, params: Dict = None) -> Dict:
        """GET /api/industry-map/rps-red"""
        p = params or {}
        try:
            threshold = int(p.get('threshold') or 90)
            data = industry_map_service_module.get_industries_rps_red(threshold)
            return {'success': True, 'count': len(data), 'data': data}
        except Exception as e:
            logger.error(f"查询 RPS 两线红失败: {e}")
            return {'success': False, 'error': f'查询失败: {e}', 'status_code': 500}

    # ============ 数据维护（照搬上游 factors.py 数据维护端点）============
    def maintenance_compare_start(self, params: Dict = None) -> Dict:
        """上游 POST /factors/compare-stocks | /factors/compare-sectors"""
        kind = (params or {}).get('kind') or 'stocks'
        if kind not in ('stocks', 'sectors'):
            kind = 'stocks'
        try:
            return maintenance_module.compare_start(kind)
        except Exception as e:
            logger.exception('[维护] 启动对比任务失败')
            return {'success': False, 'message': str(e)}

    def maintenance_compare_status(self, params: Dict = None) -> Dict:
        """上游 GET /factors/compare-status/{task_id}"""
        task_id = (params or {}).get('task_id')
        if not task_id:
            return {'success': False, 'message': '任务不存在'}
        return maintenance_module.compare_status(task_id)

    def maintenance_diagnose_start(self, params: Dict = None) -> Dict:
        """上游 POST /factors/diagnose-stock-basics"""
        try:
            return maintenance_module.diagnose_start()
        except Exception as e:
            logger.exception('[维护] 启动个股诊断失败')
            return {'success': False, 'message': str(e)}

    def maintenance_import_sector_codes(self, params: Dict = None) -> Dict:
        """上游 POST /factors/sectors/import-excel（multipart→base64，已批准差异）"""
        p = params or {}
        try:
            return maintenance_module.import_sector_codes(
                p.get('filename') or '', p.get('content_b64') or '',
                bool(p.get('preview')))
        except Exception as e:
            logger.exception('[维护] 导入板块失败')
            return {'success': False, 'message': str(e)}

    def maintenance_import_stocks(self, params: Dict = None) -> Dict:
        """上游 POST /factors/import-stocks"""
        stocks = (params or {}).get('stocks') or []
        return maintenance_module.import_stocks(stocks)

    def maintenance_import_sectors(self, params: Dict = None) -> Dict:
        """上游 POST /factors/import-sectors"""
        sectors = (params or {}).get('sectors') or []
        return maintenance_module.import_sectors(sectors)

    # ============ ETF 业务方法 ============
    def etf_import_basics(self, params: Dict = None) -> Dict:
        """从 etf.txt 导入 ETF 基础信息。params: {"file_path": "..."}"""
        import os
        p = params or {}
        file_path = p.get('file_path')
        if not file_path or not os.path.exists(file_path):
            raise ValueError(f"etf.txt 不存在: {file_path}")

        ops = []
        with open(file_path, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '\t' not in line:
                    continue
                parts = line.split('\t')
                if len(parts) < 2:
                    continue
                name, code = parts[0].strip(), parts[1].strip()
                if not (code.isdigit() and len(code) == 6):
                    continue
                market = 'SH' if code.startswith(('5', '6', '9')) else 'SZ'
                ops.append({
                    'sql': 'INSERT OR REPLACE INTO etf_basics(code,name) VALUES (?,?)',
                    'params': [code, name],
                })
        if ops:
            db_module.execute_many(ops)
        logger.info(f"[ETF] 导入基础信息 {len(ops)} 只")
        return {"success": True, "count": len(ops)}

    def _is_etf_synced_for_date(self, target_date: str, expected_count: int = 0) -> bool:
        """检查指定日期的 ETF 数据是否已同步
        移植自 YuQuant/app/data/manager.py:554 _is_etf_synced_for_date
        盘后（15:30后）：is_final=True 才跳过；盘中：30分钟内同步过且有足够条数则跳过
        """
        now = datetime.now()
        today_str = now.strftime('%Y%m%d')

        # 非今天的数据：检查 is_final=True
        if target_date != today_str:
            rows = db_module.query(
                'SELECT COUNT(*) AS c FROM etf_daily WHERE trade_date=? AND is_final=1',
                [target_date])
            count = rows[0]['c'] if rows else 0
            return count >= expected_count if expected_count > 0 else count > 0

        # 今天的数据
        is_market_closed = now.hour > 15 or (now.hour == 15 and now.minute >= 30)
        if is_market_closed:
            rows = db_module.query(
                'SELECT COUNT(*) AS c FROM etf_daily WHERE trade_date=? AND is_final=1',
                [target_date])
            count = rows[0]['c'] if rows else 0
            return count >= expected_count if expected_count > 0 else count > 0

        # 盘中：30分钟缓存
        rows = db_module.query(
            'SELECT MAX(update_time) AS t FROM etf_daily WHERE trade_date=?', [target_date])
        if not rows or not rows[0]['t']:
            return False
        try:
            ut = datetime.fromisoformat(str(rows[0]['t']).replace('Z', '+00:00'))
            if ut.tzinfo is not None:
                ut = ut.astimezone().replace(tzinfo=None)
            if (now - ut) > timedelta(minutes=30):
                return False
        except Exception:
            return False
        if expected_count > 0:
            c = db_module.query(
                'SELECT COUNT(*) AS c FROM etf_daily WHERE trade_date=?', [target_date])[0]['c']
            return c >= expected_count
        return True

    def etf_sync_daily(self, params: Dict = None) -> Dict:
        """同步 ETF 日线数据。params: {"start_date","end_date","codes","limit","backfill_days"}

        移植自 YuQuant/app/data/manager.py:417 sync_etf_daily：
        - 从最新交易日往前回溯（默认10个交易日），只保留 is_workday 为真的日期
        - 逐日检查 _is_etf_synced_for_date，已同步则跳过
        - 若今天为交易日且今天 > 最新交易日，今天也纳入检查
        数据源：PyTdX 单源（原项目 manager.py:499 保证复权口径统一）。

        不传 start_date 时走"逐日增量"模式；传 start_date/end_date 时走"区间补数"模式。
        """
        p = params or {}
        codes = p.get('codes') or []
        limit = int(p.get('limit') or 0)
        explicit_range = bool(p.get('start_date') or p.get('end_date'))

        # 未指定代码时从 etf_basics 取全部
        if not codes:
            basics = db_module.query('SELECT code FROM etf_basics ORDER BY code')
            codes = [r['code'] for r in basics]
        if limit > 0:
            codes = codes[:limit]
        if not codes:
            raise ValueError("没有可同步的 ETF 代码，请先导入 etf.txt")

        import holidays as holidays_module

        if explicit_range:
            # 区间补数模式：补 start_date..end_date 之间的交易日
            start_date = p['start_date'] if p.get('start_date') else '20200101'
            end_date = p.get('end_date') or datetime.now().strftime('%Y%m%d')
            dates_to_sync = holidays_module.filter_workdays(start_date, end_date)
            if not dates_to_sync:
                return {
                    'success': True, 'codes': len(codes), 'records': 0,
                    'failed': [], 'failed_count': 0, 'days': 0,
                    'message': f'{start_date}~{end_date} 区间内无交易日',
                }
        else:
            # 逐日增量模式（与上游一致）
            today = datetime.now().strftime('%Y%m%d')
            latest = db_module.query(
                'SELECT MAX(trade_date) AS d FROM etf_daily')[0]['d'] or today
            dates_to_check = []
            if holidays_module.is_workday(today) and today > latest:
                dates_to_check.append(today)
            day = latest
            backfill = int(p.get('backfill_days') or 10)
            for _ in range(backfill):
                if holidays_module.is_workday(day):
                    dates_to_check.append(day)
                day = (datetime.strptime(day, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')

            # 逐日检查是否需要同步
            dates_to_sync = []
            for date in dates_to_check:
                if not self._is_etf_synced_for_date(date, len(codes)):
                    dates_to_sync.append(date)
                else:
                    logger.info(f"[ETF] 日期 {date} 已有数据，跳过")

            if not dates_to_sync:
                logger.info("[ETF] 所有日期数据已存在，跳过")
                return {
                    'success': True, 'codes': len(codes), 'records': 0,
                    'failed': [], 'failed_count': 0, 'days': 0,
                    'message': '所有交易日数据已存在，无需同步',
                }
            logger.info(f"[ETF] 需要同步 {len(dates_to_sync)} 个日期: {dates_to_sync}")

        # 初始化通达信服务器列表
        try:
            import pytdx_source
            n = pytdx_source.init_servers(db_module.get_db_path())
            logger.info(f"[ETF] 通达信服务器可用 {n} 个")
        except Exception as e:
            logger.error(f"[ETF] pytdx 初始化失败: {e}")
            raise RuntimeError(f"pytdx 初始化失败: {e}")

        total = 0
        failed = []
        days_synced = 0
        for date in dates_to_sync:
            days_synced += 1
            logger.info(f"[ETF] 同步日期 {date}")
            day_success = 0
            day_fail = 0
            for i, code in enumerate(codes):
                try:
                    df = pytdx_source.get_etf_daily(code, date, date)
                    if df is None or df.empty:
                        day_fail += 1
                        failed.append(f'{code}@{date}')
                        continue
                    ops = []
                    for _, row in df.iterrows():
                        trade_date = str(row['trade_date'])
                        close = row.get('close')
                        if close is None or float(close) <= 0:
                            continue
                        ops.append({
                            'sql': '''INSERT OR REPLACE INTO etf_daily
                                (stock_code,trade_date,open,high,low,close,
                                 open_raw,high_raw,low_raw,close_raw,
                                 vol,amount,data_source,is_final)
                                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                            'params': [
                                code, trade_date,
                                _f(row.get('open')), _f(row.get('high')),
                                _f(row.get('low')), _f(close),
                                _f(row.get('open')), _f(row.get('high')),
                                _f(row.get('low')), _f(close),
                                _f(row.get('vol')), _f(row.get('amount')),
                                'pytdx', 1,
                            ],
                        })
                    if ops:
                        db_module.execute_many(ops)
                        total += len(ops)
                    day_success += 1
                    if self._notify_progress:
                        self._notify_progress('sync_progress', {
                            'current': i + 1, 'total': len(codes), 'code': code, 'date': date,
                        })
                except Exception as e:
                    logger.warning(f"[ETF] {code}@{date} 同步失败: {str(e)[:100]}")
                    day_fail += 1
                    failed.append(f'{code}@{date}')
            logger.info(f"[ETF] {date} 完成: 成功{day_success} 失败{day_fail}")
            # 失败率超过 50% 停止（与上游一致）
            if len(codes) > 0 and day_fail / len(codes) > 0.5:
                logger.error(f"[ETF] {date} 失败率超过阈值，停止执行")
                break

        all_failed = (len(failed) >= len(codes) * max(days_synced, 1))
        reason = ''
        if all_failed:
            reason = ('通达信服务器全部连接失败或无数据，请检查网络；'
                      '可在设置页更换通达信服务器')
        return {
            'success': not all_failed, 'codes': len(codes), 'records': total,
            'days': days_synced, 'failed': failed[:20], 'failed_count': len(failed),
            'reason': reason,
        }

    def etf_calc_factors(self, params: Dict = None) -> Dict:
        """计算 ETF 因子（MA/涨幅/RPS/52周高低）"""
        rows = db_module.query(
            'SELECT stock_code,trade_date,close,vol FROM etf_daily WHERE close>0 ORDER BY stock_code,trade_date'
        )
        if not rows:
            return {"success": True, "records": 0, "message": "无数据"}

        def progress(msg, cur, total):
            if self._notify_progress:
                self._notify_progress('sync_progress', {
                    'current': cur, 'total': total, 'message': msg,
                })

        result = etf_engine.compute_etf_factors(rows, progress)
        ops = etf_engine.build_update_ops(result['updates'])
        if ops:
            # 分批提交（每批 5000 条），避免单事务过大
            for i in range(0, len(ops), 5000):
                db_module.execute_many(ops[i:i + 5000])
        logger.info(f"[ETF] 因子计算完成: {result['records']} 条")
        return {
            'success': True, 'codes': result['codes'], 'dates': result['dates'],
            'records': result['records'], 'updates': len(ops),
        }

    def sync_all(self, params: Dict = None) -> Dict:
        """一键同步所有数据（暂不可用：尚未迁移上游同步编排）"""
        logger.info("[Sync] 暂不可用：一键同步尚未迁移")
        return {
            "status": "unavailable",
            "success": False,
            "message": "暂不可用：一键同步尚未迁移",
            "stats": {},
        }

    def calculate_factors(self, params: Dict = None) -> Dict:
        """计算因子 (RPS, MA, 区间涨幅等)（暂不可用：尚未迁移上游因子计算入口）"""
        data_type = params.get('data_type', 'stock') if params else 'stock'
        max_dates = params.get('max_dates') if params else None
        logger.info(f"[Factor] 暂不可用：计算 {data_type} 因子, max_dates={max_dates}")
        return {
            "status": "unavailable",
            "success": False,
            "message": f"暂不可用：{data_type} 因子计算尚未迁移",
        }

    def check_alerts(self, params: Dict = None) -> Dict:
        """检查预警（暂不可用：尚未迁移上游预警编排）"""
        alert_types = params.get('alert_types', ['ene', 'watchlist']) if params else ['ene', 'watchlist']
        logger.info(f"[Alert] 暂不可用：检查预警: {alert_types}")
        return {
            "status": "unavailable",
            "success": False,
            "alerts_found": 0,
            "message": "暂不可用：预警检查尚未迁移",
        }

    def fetch_stock_data(self, params: Dict = None) -> Dict:
        """获取个股数据（暂不可用：尚未迁移上游数据获取入口）"""
        codes = params.get('codes', []) if params else []
        start_date = params.get('start_date') if params else None
        end_date = params.get('end_date') if params else None
        logger.info(f"[Data] 暂不可用：获取个股数据: {len(codes)} 只, {start_date} - {end_date}")
        return {
            "status": "unavailable",
            "success": False,
            "data": [],
            "message": "暂不可用：个股数据获取尚未迁移",
        }

    def fetch_etf_data(self, params: Dict = None) -> Dict:
        """获取 ETF 数据（暂不可用：尚未迁移上游数据获取入口）"""
        codes = params.get('codes', []) if params else []
        start_date = params.get('start_date') if params else None
        end_date = params.get('end_date') if params else None
        logger.info(f"[Data] 暂不可用：获取 ETF 数据: {len(codes)} 只, {start_date} - {end_date}")
        return {
            "status": "unavailable",
            "success": False,
            "data": [],
            "message": "暂不可用：ETF 数据获取尚未迁移",
        }
    
    def handle_request(self, request: Dict) -> Dict:
        method = request.get('method')
        params = request.get('params')
        request_id = request.get('id')
        
        if method not in self.methods:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"}
            }
        
        try:
            result = self.methods[method](params)
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": result
            }
        except Exception as e:
            logger.error(f"Method {method} error: {e}", exc_info=True)
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32603, "message": str(e)}
            }
    
    def run(self):
        """主循环：从 stdin 读取请求，向 stdout 写入响应"""
        self.running = True

        def notify(method, params):
            # 主动推送通知到 stdout（Electron 主进程会转发给前端）
            msg = {"jsonrpc": "2.0", "method": method, "params": params}
            _write_message(msg)

        self._notify_progress = notify
        logger.info("[Python Backend] 启动完成，等待请求...")
        
        # 发送就绪通知
        ready_msg = {
            "jsonrpc": "2.0",
            "method": "ready",
            "params": {"version": "1.0.0", "capabilities": list(self.methods.keys())}
        }
        _write_message(ready_msg)
        
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            
            try:
                request = json.loads(line)
                response = self.handle_request(request)
                _write_message(response)
            except json.JSONDecodeError as e:
                logger.error(f"Invalid JSON: {line}")
                error_response = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "Parse error"}
                }
                _write_message(error_response)
            except Exception as e:
                logger.error(f"Unexpected error: {e}", exc_info=True)

def main():
    server = JSONRPCServer()
    server.run()

if __name__ == '__main__':
    main()
