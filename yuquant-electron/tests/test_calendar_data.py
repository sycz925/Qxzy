#!/usr/bin/env python3
"""首页复盘日历后端（calendar_data / calendar_service / calendar_db / 规则模块）测试

固定夹具库 + 确定性断言，覆盖：
- 最新交易日 / 交易日列表（index_daily 000001 close>0，区间过滤）
- 周/月缓存查询（命中/未命中字段结构；周分组按「最后交易日所在月」规则）
- 周状态（ai_analysis 有效性：market_phase_diagnosis 且 source!=failed 且非 is_fallback）
- AI 分析缓存查询 get_ai_analysis_api（命中 / failed / 缺缓存 / 默认日期取 base_data_daily 最新）
- 快照清理 clear-snapshots（calendar_snapshot $unset，modified_count）
- 任务状态 / 运行中任务（_serialize_task 字段契约）
- 未移植端点显式返回 success False（不伪造成功）
- 规则纯函数：position_rule.parse_position_range/format_range/tier_index、
  summary_rule.extract_payload/payload_position/text_position、index_trend.classify_market_difficulty
- calendar_db 适配：$regex 字面量 alternation（'周总结|周度'）匹配 sync_tasks.current_stock_name

运行：resources/python/.venv/bin/python tests/test_calendar_data.py
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module  # noqa: E402
import calendar_data as cd  # noqa: E402
import calendar_db as cdb  # noqa: E402
import calendar_repos as cr  # noqa: E402
import position_rule as pr  # noqa: E402
import summary_rule as sr  # noqa: E402
import index_trend as it  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=''):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f'  ✅ {name}')
    else:
        FAIL += 1
        print(f'  ❌ {name}  {detail}')


def insert(table, **cols):
    names = ','.join(cols)
    marks = ','.join('?' * len(cols))
    db_module.execute(f'INSERT INTO {table} ({names}) VALUES ({marks})', list(cols.values()))


def build_fixture(db_path):
    db_module.init_db(db_path)

    # index_daily（000001 上证指数，交易日列表用）
    for i, d in enumerate(['20261127', '20261130', '20261201', '20261202', '20261203',
                           '20261204', '20261207', '20261208']):
        insert('index_daily', stock_code='000001', trade_date=d, open=3000.0 + i, high=3010.0 + i,
               low=2990.0 + i, close=3005.0 + i, volume=1000.0, amount=1e8)
    # 收盘 0 的一行不应计入交易日
    insert('index_daily', stock_code='000001', trade_date='20261205', close=0)

    # stock_daily：最新交易日 20261208
    insert('stock_daily', stock_code='000001', trade_date='20261208', close=10.0, chg_pct=1.0)
    insert('stock_daily', stock_code='000001', trade_date='20261203', close=9.0, chg_pct=0.5)

    # base_data_daily 快照（20261201 有 calendar_snapshot）
    insert('base_data_daily', date='20261201', calendar_snapshot=json.dumps({'x': 1}), up_count=10, down_count=20)

    # market_daily AI 缓存
    insert('market_daily', trade_date='20261201', is_final=1,
           ai_analysis=json.dumps({'market_phase_diagnosis': 'ok', 'source': 'llm', 'generated_at': '20261201T10:00:00'}))
    # 失败记录
    insert('market_daily', trade_date='20261202', is_final=0,
           ai_analysis=json.dumps({'source': 'failed', 'error': 'boom', 'generated_at': '20261202T10:00:00'}))
    # 无 ai_analysis
    insert('market_daily', trade_date='20261203', is_final=1)

    # weekly_summary：2026-12 第 1 周缓存
    insert('weekly_summary', year=2026, month=12, week_index=1, summary='周总结缓存内容',
           generated_at='20261206T10:00:00', prompt_version='v1', ai_position_range='30-50%',
           rule_position=json.dumps({'final': {'min': 20, 'max': 50}}), position_range='20-50%',
           position_consistency=json.dumps({'ok': True}), sector_ranking=json.dumps([{'name': 'A', 'rps10': 90}]))

    # monthly_summary：2026-11 缓存
    insert('monthly_summary', year=2026, month=11, summary='月总结缓存内容',
           generated_at='20261130T10:00:00', prompt_version='v2',
           sector_ranking=json.dumps([{'name': 'B', 'rps10': 88}]))

    # sync_tasks：运行中任务（current_stock_name 含「周总结」）
    insert('sync_tasks', task_id='t-week', name='周总结', status='running', current_stock_name='周总结生成中',
           current_step=0, completed_count=0, total_count=1, message='',
           steps=json.dumps([{'key': 'w', 'name': '周总结生成中', 'status': 'running',
                              'total_count': 1, 'completed_count': 0}]), created_at='2026-12-05T10:00:00')
    insert('sync_tasks', task_id='t-done', name='对比', status='completed', current_stock_name='',
           current_step=0, completed_count=1, total_count=1, message='对比完成', steps=json.dumps([]),
           created_at='2026-12-04T10:00:00')


def run():
    tmp_dir = ROOT / 'tmp' / 'calendar-data-test'
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    db_path = str(tmp_dir / 'test.db')
    build_fixture(db_path)

    print('[1] 交易日 / 最新交易日')
    r = cd.rpc_latest_trade_date({})
    check('latest_trade_date = stock_daily 最新', r == {'success': True, 'latest_trade_date': '20261208'}, r)
    r = cd.rpc_trading_days({})
    check('trading-days success/total', r['success'] is True and r['total'] == 8, r)
    check('trading-days 排除 close=0', '20261205' not in r['data'])
    check('trading-days 升序', r['data'] == sorted(r['data']))
    r = cd.rpc_trading_days({'start_date': '20261201', 'end_date': '20261204'})
    check('trading-days 区间过滤', r['data'] == ['20261201', '20261202', '20261203', '20261204'], r)

    print('[2] 周 / 月缓存')
    r = cd.rpc_weekly_cached({'year': 2026, 'month': 12, 'week_index': 1})
    check('weekly-cached 命中回到 summary', r['success'] and r['summary'] == '周总结缓存内容', r)
    check('weekly-cached 带字段', r.get('prompt_version') == 'v1' and 'dates' in r and 'position_range' in r, r)
    r = cd.rpc_weekly_cached({'year': 2026, 'month': 12, 'week_index': 4})
    check('weekly-cached 未命中 summary=None', r['success'] and r['summary'] is None and r['week_index'] == 4, r)
    r = cd.rpc_monthly_cached({'year': 2026, 'month': 11})
    check('monthly-cached 命中', r['success'] and r['summary'] == '月总结缓存内容' and r.get('prompt_version') == 'v2', r)
    r = cd.rpc_monthly_cached({'year': 2026, 'month': 10})
    check('monthly-cached 未命中', r['success'] and r['summary'] is None and r['month'] == 10, r)

    print('[3] 周状态')
    r = cd.rpc_week_status({'year': 2026, 'month': 12})
    check('week-status success + weeks', r['success'] and isinstance(r.get('weeks'), list) and len(r['weeks']) > 0, r)
    wk1 = next((w for w in r['weeks'] if w['week_index'] == 1), None)
    check('week1 有 has_summary / ai_ready_count 字段',
          wk1 is not None and 'has_summary' in wk1 and 'ai_ready_count' in wk1 and 'is_complete' in wk1, wk1)
    check('AI 有效（market_phase_diagnosis 且 source!=failed）计入',
          wk1 is not None and '20261201' in wk1['dates'] and wk1['ai_ready_count'] >= 1, wk1)

    print('[4] AI 分析缓存查询')
    r = cd.rpc_market_review_ai_analysis({'date': '20261201'})
    check('命中返回 market_phase_diagnosis + is_cached', r['success'] and r.get('is_cached') is True
          and r.get('market_phase_diagnosis') == 'ok' and r.get('is_final') in (True, 1), r)
    r = cd.rpc_market_review_ai_analysis({'date': '20261202'})
    check('failed 记录返回 need_generate + last_error', r['success'] and r.get('need_generate') is True
          and r.get('last_error') == 'boom', r)
    r = cd.rpc_market_review_ai_analysis({'date': '20261203'})
    check('无缓存返回 need_generate', r['success'] and r.get('need_generate') is True and r.get('is_cached') is False, r)
    r = cd.rpc_market_review_ai_analysis({})
    check('缺 date 取 base_data_daily 最新（20261201）', r['trade_date'] == '20261201', r)

    print('[5] 快照清理')
    r = cd.rpc_clear_snapshots({'year': 2026, 'month': 12})
    check('clear-snapshots success + count', r['success'] is True and r['count'] == 1, r)
    row = db_module.query("SELECT calendar_snapshot FROM base_data_daily WHERE date='20261201'")
    check('calendar_snapshot 字段已清空', not row or row[0].get('calendar_snapshot') in (None, ''), row)

    print('[6] 任务状态 / 运行中任务')
    r = cd.rpc_task_status({'task_id': 'not-exist'})
    check('不存在任务 status=not_found', r.get('status') == 'not_found' and r.get('task_id') == 'not-exist', r)
    r = cd.rpc_task_status({'task_id': 't-week'})
    check('任务序列化字段', r.get('status') == 'running' and r.get('task_id') == 't-week'
          and r.get('name') == '周总结' and 'current_stock_name' in r and 'steps' in r, r)
    r = cd.rpc_tasks_running({})
    check('tasks/running 仅运行中', r['total'] == 1 and r['data'][0]['task_id'] == 't-week', r)
    r = cd.rpc_running_tasks({})
    check('running-tasks success + tasks', r['success'] is True and len(r['tasks']) == 1, r)

    print('[7] calendar_db $regex 字面量 alternation')
    repo = cr.get_task_repo()
    t = repo.find_running_by_stock_name('周总结|周度')
    check('$regex 交替匹配 current_stock_name', t is not None and t.get('task_id') == 't-week', t)
    t2 = repo.find_running_by_stock_name('AI分析|fill')
    check('$regex 不匹配时返回 None', t2 is None, t2)

    print('[7b] calendar_db 嵌套文档 datetime 序列化（持仓快照 update_time）')
    from datetime import datetime as _dt
    import json as _json
    _dt_in = _dt(2026, 12, 20, 13, 27, 52, 870123)
    _raw = cdb._value_in({'snapshot': {'update_time': _dt_in}})
    check('嵌套 datetime 写为 ISO 字符串', _json.loads(_raw)['snapshot']['update_time'] == '2026-12-20T13:27:52.870123', _raw)
    check('顶层 datetime 仍是 ISO 字符串', cdb._value_in(_dt_in) == '2026-12-20T13:27:52.870123', cdb._value_in(_dt_in))
    check('嵌套 datetime 读回为同形 dict', cdb._value_out(_raw) == {'snapshot': {'update_time': '2026-12-20T13:27:52.870123'}}, cdb._value_out(_raw))

    print('[8] 重算 / 策略匹配接线（委托真实实现，不伪造成功）')
    import unittest.mock as _mock
    import orchestrators as _orch
    import strategy_service as _ss
    import one_click_update_api as _ocu
    check('get_monthly_recalc_orchestrator 返回真实编排器',
          isinstance(cr.get_monthly_recalc_orchestrator(), _orch.MonthlyRecalcOrchestrator),
          type(cr.get_monthly_recalc_orchestrator()).__name__)
    with _mock.patch.object(cd, 'recalculate_month_api',
                            return_value={'success': True, 'task_id': 'stub-m', 'message': 'ok'}) as _rm:
        r = cd.rpc_recalculate_month({'year': 2026, 'month': 12})
    check('recalculateMonth RPC 透传 (year, month) 到 recalculate_month_api',
          r == {'success': True, 'task_id': 'stub-m', 'message': 'ok'}
          and _rm.call_args.kwargs == {'year': 2026, 'month': 12}, (r, _rm.call_args))
    with _mock.patch.object(_ocu, 'rpc_recalculate_date',
                            return_value={'success': True, 'message': 'ok'}) as _od:
        r = cd.rpc_one_click_recalculate_date({'target_date': '20261208'})
    check('rpc_one_click_recalculate_date 委托 one_click_update_api.rpc_recalculate_date',
          r == {'success': True, 'message': 'ok'} and _od.call_args[0] == ({'target_date': '20261208'},), (r, _od.call_args))
    with _mock.patch.object(_ss, 'match_strategies_for_dates',
                            return_value={'20261208': [{'label': '策略Buy', 'name': 'Stub'}]}) as _sm:
        r = cr.match_strategies_for_dates(['20261208'])
    check('match_strategies_for_dates 委托 strategy_service（不再恒返 {}）',
          r == {'20261208': [{'label': '策略Buy', 'name': 'Stub'}]} and _sm.call_args[0] == (['20261208'],), r)
    # fillAiAnalysis 已随六步管线补齐而真实可用（market_data_service/market_ai 已移植）；
    # 用桩验证 rpc 入口参数透传与返回值原样透传，不启动真实后台任务（避免污染夹具库）。
    stub = {'success': True, 'task_id': 'stub-task', 'message': '2026年12月AI分析补全任务已启动'}
    with _mock.patch.object(cd, 'fill_ai_analysis_api', return_value=stub) as _fill:
        r = cd.rpc_fill_ai_analysis({'year': 2026, 'month': 12})
    check('fillAiAnalysis 真实启动（RPC 透传）', r == stub and _fill.call_args[0] == (2026, 12), r)

    print('[9] 规则纯函数')
    check('position_rule.parse_position_range 区间', pr.parse_position_range('30-50%') == (30, 50))
    check('position_rule.parse_position_range 单值', pr.parse_position_range('半仓 50%') == (50, 50))
    check('position_rule.parse_position_range 无效 → None', pr.parse_position_range('abc') is None)
    check('position_rule.format_range', pr.format_range(30, 50) == '30-50%')
    check('position_rule.tier_index 红蓝 → 档位 3', pr.tier_index('红', '蓝') == 3)
    check('position_rule.tier_index 绿绿 → 档位 0', pr.tier_index('绿', '绿') == 0)
    check('position_rule.tier_index 缺值 → None', pr.tier_index('红', None) is None)
    payload_text = '正文\n```json\n{"position_recommendation": {"min": 30, "max": 50}}\n```'
    text, payload = sr.extract_payload(payload_text)
    check('summary_rule.extract_payload 提取 JSON', payload is not None and 'json' not in text, (text, payload))
    check('summary_rule.payload_position', sr.payload_position(payload) == (30, 50), payload)
    check('summary_rule.text_position 锚词区间', sr.text_position('仓位建议 20%-40% 为宜') == (20, 40))
    check('summary_rule.text_position 无锚词 → None', sr.text_position('建议 20%-40%') is None)
    d = it.classify_market_difficulty(close=10, ma50=11, ma200=12)
    check('index_trend.classify_market_difficulty 有 key', isinstance(d, dict) and 'key' in d, d)
    check('index_trend 均线下方地狱/空头', d['key'] in ('hell',), d)

    print(f'\n结果：{PASS} 通过 / {FAIL} 失败')
    return FAIL == 0


if __name__ == '__main__':
    ok = run()
    sys.exit(0 if ok else 1)
