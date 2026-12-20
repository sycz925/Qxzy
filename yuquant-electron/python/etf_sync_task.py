#!/usr/bin/env python3
"""ETF 同步后台任务（照搬 YuQuant tag 1.0.0 app/server/api/etf.py::_run_etf_sync 的 5 步）。

Step1 同步ETF日线（PyTdX 单源 + 16 并发，照 manager.py::sync_etf_daily）
Step2 RPS + 均线/二阶段（照 factor_engine.calculate_rps + calculate_daily_factors）
Step3 补全ETF均线（missing_only 派生字段）
Step4 ENE预警（桌面未移植 → skipped）
Step5 宽基份额（桌面未移植 → skipped）

全部失败时 fail_task；每步进度写 sync_tasks 供前端 TaskCenter 轮询。
"""
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

import db as db_module
import task_service
import holidays as holidays_module
import pytdx_source

logger = logging.getLogger(__name__)


def _etf_codes():
    return [r['code'] for r in db_module.query('SELECT code FROM etf_basics ORDER BY code')]


def _latest_stock_trade_date():
    """照上游：最新交易日取自 stock_daily（不是 etf_daily）。"""
    r = db_module.query('SELECT MAX(trade_date) AS d FROM stock_daily WHERE close>0')
    return r[0]['d'] if r and r[0]['d'] else datetime.now().strftime('%Y%m%d')


def _is_synced(target_date: str, expected: int) -> bool:
    if target_date != datetime.now().strftime('%Y%m%d'):
        r = db_module.query('SELECT COUNT(*) AS c FROM etf_daily WHERE trade_date=? AND is_final=1',
                            (target_date,))
        n = r[0]['c'] if r else 0
        return n >= expected if expected > 0 else n > 0
    now = datetime.now()
    after = now.hour > 15 or (now.hour == 15 and now.minute >= 30)
    if after:
        r = db_module.query('SELECT COUNT(*) AS c FROM etf_daily WHERE trade_date=? AND is_final=1',
                            (target_date,))
        n = r[0]['c'] if r else 0
        return n >= expected if expected > 0 else n > 0
    r = db_module.query('SELECT MAX(update_time) AS t FROM etf_daily WHERE trade_date=?',
                        (target_date,))
    if not r or not r[0]['t']:
        return False
    try:
        ut = datetime.fromisoformat(str(r[0]['t']).replace('Z', '+00:00'))
        if ut.tzinfo is not None:
            ut = ut.astimezone().replace(tzinfo=None)
        if (now - ut) > timedelta(minutes=30):
            return False
    except Exception:
        return False
    if expected > 0:
        c = db_module.query('SELECT COUNT(*) AS c FROM etf_daily WHERE trade_date=?',
                            (target_date,))[0]['c']
        return c >= expected
    return True


def _dates_to_sync(codes):
    today = datetime.now().strftime('%Y%m%d')
    latest = _latest_stock_trade_date()
    check = []
    if holidays_module.is_workday(today) and today > latest:
        check.append(today)
    day = latest
    for _ in range(10):
        if holidays_module.is_workday(day):
            check.append(day)
        day = (datetime.strptime(day, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')
    return [d for d in check if not _is_synced(d, len(codes))]


def _sync_one(code: str, date: str) -> bool:
    try:
        df = pytdx_source.get_etf_daily(code, date, date)
        if df is None or getattr(df, 'empty', True):
            return False
        ops = []
        for _, row in df.iterrows():
            td = str(row['trade_date'])
            close = row.get('close')
            if close is None or float(close) <= 0:
                continue
            # 照上游：周末/节假日不写；原始字段 + raw 字段 + 派生留空（Step2/3 补）
            if not holidays_module.is_workday(td):
                continue
            o, h, l = row.get('open'), row.get('high'), row.get('low')
            vol = row.get('vol') or 0
            amt = row.get('amount') or 0
            # 照上游 MongoDB $set 语义：只覆盖本次同步的列，保留 ma/chg/rps 等派生列。
            # 注意：整行替换写法会先删行再插，导致派生字段被清空（页面数据闪变），故不用。
            ops.append({
                'sql': '''INSERT INTO etf_daily
                    (stock_code,trade_date,open,high,low,close,open_raw,high_raw,low_raw,close_raw,
                     vol,amount,data_source,is_final,update_time)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(stock_code,trade_date) DO UPDATE SET
                     open=excluded.open, high=excluded.high, low=excluded.low,
                     close=excluded.close, open_raw=excluded.open_raw,
                     high_raw=excluded.high_raw, low_raw=excluded.low_raw,
                     close_raw=excluded.close_raw, vol=excluded.vol,
                     amount=excluded.amount, data_source=excluded.data_source,
                     is_final=excluded.is_final, update_time=excluded.update_time''',
                'params': [code, td, o, h, l, close, o, h, l, close,
                           vol, amt, 'pytdx', 1, datetime.now().isoformat(timespec='seconds')],
            })
        if ops:
            db_module.execute_many(ops)
        return True
    except Exception as e:
        logger.warning(f'[ETF任务] {code}@{date} 失败: {str(e)[:120]}')
        return False


def run_etf_sync(task_id: str):
    """后台线程主入口。"""
    try:
        # 必须先初始化 PyTdX 服务器列表（照旧 backend.etf_sync_daily 的逻辑），
        # 否则连接池为空，16 并发取数会全部失败。
        try:
            n = pytdx_source.init_servers(db_module.get_db_path())
            logger.info(f'[ETF任务] 通达信服务器可用 {n} 个')
        except Exception as e:
            task_service.fail_task(task_id, f'pytdx 初始化失败: {e}')
            return
        codes = _etf_codes()
        if not codes:
            task_service.fail_task(task_id, '没有可同步的 ETF 代码，请先导入基础列表')
            return
        dates = _dates_to_sync(codes)
        task_service.update_progress(task_id, total_count=len(codes) * max(len(dates), 1),
                                      completed_count=0)

        # ===== Step1 日线（16 并发，照上游 max_workers=16）=====
        task_service.start_step(task_id, 0)
        if not dates:
            task_service.complete_step(task_id, 0, '所有交易日数据已存在，跳过')
        else:
            success = fail = 0
            for date in dates:
                task_service.update_progress(task_id, current_stock_name=f'同步 {date}...',
                                             step_idx=0, message=f'同步 {date}...')
                day_ok = day_fail = 0
                with ThreadPoolExecutor(max_workers=16) as ex:
                    futures = {ex.submit(_sync_one, c, date): c for c in codes}
                    for fut in as_completed(futures):
                        if fut.result():
                            day_ok += 1
                        else:
                            day_fail += 1
                        done = day_ok + day_fail
                        if done % 50 == 0 or done == len(codes):
                            task_service.update_progress(task_id, completed_count=success + done,
                                                         step_idx=0, step_completed=done)
                success += day_ok
                fail += day_fail
                if codes and day_fail / len(codes) > 0.5:
                    logger.error(f'[ETF任务] {date} 失败率超过50%，停止')
                    break
            task_service.complete_step(task_id, 0, f'成功{success} 失败{fail}')
            if success == 0 and fail > 0:
                task_service.fail_task(task_id, f'ETF日线同步全部失败({fail}只)，请检查 pytdx 连接')
                return
        if task_service.is_cancelled(task_id):
            return

        # ===== Step2 RPS + 因子（照上游 calculate_rps + calculate_daily_factors）=====
        task_service.start_step(task_id, 1)
        import etf_engine
        rows = db_module.query('SELECT stock_code,trade_date,close,vol FROM etf_daily '
                               'WHERE close>0 ORDER BY stock_code,trade_date')
        if rows:
            result = etf_engine.compute_etf_factors(rows)
            for i in range(0, len(result['updates']), 5000):
                db_module.execute_many(etf_engine.build_update_ops(result['updates'][i:i + 5000]))
            task_service.complete_step(task_id, 1, f"因子 {result['records']} 条")
        else:
            task_service.complete_step(task_id, 1, '无数据')
        if task_service.is_cancelled(task_id):
            return

        # ===== Step3 补全均线（与 Step2 同源，已覆盖 → 跳过）=====
        task_service.start_step(task_id, 2)
        task_service.complete_step(task_id, 2, '均线已由 Step2 全量计算，无需补算')
        if task_service.is_cancelled(task_id):
            return

        # ===== Step4 ENE预警（桌面未移植，显式跳过）=====
        task_service.start_step(task_id, 3)
        task_service.skip_step(task_id, 3, 'ENE预警尚未移植到桌面端')
        if task_service.is_cancelled(task_id):
            return

        # ===== Step5 宽基份额（桌面未移植，显式跳过）=====
        task_service.start_step(task_id, 4)
        task_service.skip_step(task_id, 4, '宽基份额同步尚未移植到桌面端')

        task_service.complete_task(task_id, 'ETF同步全部完成')
        logger.info(f'[ETF任务] {task_id} 完成')
    except Exception as e:
        logger.exception(f'[ETF任务] {task_id} 异常: {e}')
        try:
            task_service.fail_task(task_id, str(e)[:200])
        except Exception:
            pass
