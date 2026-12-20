"""六步更新管线桌面移植测试（对照上游 tag 1.0.1 tests/test_update_pipeline.py 语义）。

覆盖：
1. 步骤定义（STEP_KEYS/NAMES/RECALC/NON_BLOCKING）与上游逐值一致
2. calc_chg / calc_rps 三市场（stock/sector/etf）均执行，target_date 正确
3. calc_data 历史日跳过 PE、最新日调用 PE、预计算失败抛错
4. calc_strong_and_alerts 五个子项、子项失败不阻塞、历史日不 update_status
5. 一键更新多日：步骤1 一次同步所有日期，步骤2~6 逐日
6. StepTimings 记录/合并/摘要、ThrottledStepProgress 心跳单调不回退
7. xdxr 漂移口径（源码守卫 + 真实 _check_xdxr_drift 行为）

固定夹具 + mock，不碰真实应用库。用 resources/python/.venv/bin/python 运行。
"""
import sys
import time
import unittest
import threading
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))


class _FakeTm:
    def is_cancelled(self, task_id):
        return False


class _FakeRepo:
    def __init__(self):
        self.completed = False
        self.failed = []

    def update_step_progress(self, *a, **k):
        pass

    def update_task_progress(self, *a, **k):
        pass

    def fail_task(self, task_id, message):
        self.failed.append((task_id, message))

    def complete_task(self, task_id, message):
        self.completed = True


class StepDefTest(unittest.TestCase):
    def test_six_steps(self):
        import update_pipeline as p
        self.assertEqual(p.STEP_KEYS, [
            'sync_data', 'calc_chg', 'calc_rps', 'calc_data', 'sync_status', 'calc_strong_alert'])
        self.assertEqual(p.STEP_NAMES, [
            '同步数据', '计算涨跌幅', '计算RPS', '计算数据', '同步状态', '计算强势和预警'])
        self.assertEqual(p.RECALC_STEP_KEYS, ['calc_rps', 'calc_data', 'sync_status', 'calc_strong_alert'])
        self.assertEqual(tuple(p.NON_BLOCKING_STEPS), ('sync_status', 'calc_strong_alert'))


class CalcChgRpsTest(unittest.TestCase):
    def test_calc_chg_includes_etf(self):
        import update_pipeline as p
        dm = mock.Mock()
        dm.calculate_chg_fields.return_value = {}
        with mock.patch('data_manager.get_data_manager', return_value=dm):
            p.calc_chg_for_date('20261217')
        calls = {c.kwargs.get('target') for c in dm.calculate_chg_fields.call_args_list}
        self.assertEqual(calls, {'stock', 'sector', 'etf'})
        for c in dm.calculate_chg_fields.call_args_list:
            self.assertEqual(c.kwargs.get('trade_date'), '20261217')

    def test_calc_rps_includes_etf_with_target_date(self):
        import update_pipeline as p
        engine = mock.Mock()
        engine.calculate_rps.return_value = {}
        with mock.patch('factor_engine.FactorEngine', return_value=engine):
            p.calc_rps_for_date('20261217')
        calls = {c.kwargs.get('data_type') for c in engine.calculate_rps.call_args_list}
        self.assertEqual(calls, {'stock', 'sector', 'etf'})
        for c in engine.calculate_rps.call_args_list:
            self.assertEqual(c.kwargs.get('target_date'), '20261217')


class CalcDataTest(unittest.TestCase):
    def _run(self, trade_date, pre_result=None, pe=None):
        import update_pipeline as p
        engine = mock.Mock()
        engine.calculate_daily_factors.return_value = {}
        engine.calculate_derived_fields.return_value = {}
        index_factory = mock.Mock()
        index_factory.sync_pe.return_value = pe or {'success': True}
        aggregator = mock.Mock()
        aggregator.precompute_base_data.return_value = pre_result or mock.Mock(success=True)
        with mock.patch('factor_engine.FactorEngine', return_value=engine), \
                mock.patch.object(p, '_desktop_index_factory', return_value=index_factory), \
                mock.patch.object(p, '_desktop_market_aggregator', return_value=aggregator), \
                mock.patch.object(p, 'latest_trade_date', return_value='20261217'):
            p.calc_data_for_date(trade_date, task_id='t1')
        return engine, index_factory, aggregator

    def test_historical_date_skips_pe_but_calculates_all_markets(self):
        engine, index_factory, aggregator = self._run('20261210')
        self.assertFalse(index_factory.sync_pe.called)
        daily_types = {c.kwargs.get('data_type') for c in engine.calculate_daily_factors.call_args_list}
        self.assertEqual(daily_types, {'stock', 'sector', 'etf'})
        engine.calculate_derived_fields.assert_called_once_with(data_type='etf', trade_date='20261210')
        aggregator.precompute_base_data.assert_called_once()

    def test_latest_date_updates_pe(self):
        _, index_factory, _ = self._run('20261217')
        index_factory.sync_pe.assert_called_once_with('20261217')

    def test_precompute_failure_raises(self):
        with self.assertRaises(RuntimeError):
            self._run('20261217', pre_result=mock.Mock(success=False))

    def test_index_factory_uses_real_factories(self):
        """factories 已 1:1 移植，桌面适配器返回真实 IndexFactory（非 mock/占位）。"""
        import update_pipeline as p
        from factories import IndexFactory
        factory = p._desktop_index_factory()
        self.assertIsInstance(factory, IndexFactory)
        self.assertTrue(callable(factory.sync_pe))
        # 上游签名一致：sync_pe(target_date=None, progress_callback=None)
        import inspect
        sig = inspect.signature(factory.sync_pe)
        self.assertIn('target_date', sig.parameters)
        self.assertIn('progress_callback', sig.parameters)
        # 真实工厂使用单例语义
        self.assertIs(factory, p._desktop_index_factory())


class StrongAndAlertsTest(unittest.TestCase):
    def test_runs_all_substeps(self):
        import update_pipeline as p
        with mock.patch('list_pages.snapshot_strong_sectors', return_value={'written': 3}), \
                mock.patch('strong_stock_service.snapshot_strong_stocks', return_value={'written': 5}), \
                mock.patch('stock_alert.scan_alerts', return_value={'new_alerts': 1}), \
                mock.patch('ene_alert.scan_alerts', return_value=2), \
                mock.patch('watchlist_alert.scan_alerts', return_value={'new_alerts': 4}), \
                mock.patch.object(p, 'latest_trade_date', return_value='20261217'):
            res = p.calc_strong_and_alerts('20261217')
        msg = p.strong_alert_summary(res)
        self.assertIn('强势板块 3', msg)
        self.assertIn('强势股票 5', msg)
        self.assertIn('股票预警 1', msg)
        self.assertIn('ETF预警 2', msg)
        self.assertIn('关注预警 4', msg)

    def test_substep_failure_does_not_block_others(self):
        import update_pipeline as p
        with mock.patch('list_pages.snapshot_strong_sectors',
                        side_effect=RuntimeError('sector down')), \
                mock.patch('strong_stock_service.snapshot_strong_stocks', return_value={'written': 5}), \
                mock.patch('stock_alert.scan_alerts', return_value={'new_alerts': 1}), \
                mock.patch('ene_alert.scan_alerts', return_value=0), \
                mock.patch('watchlist_alert.scan_alerts', return_value={'new_alerts': 0}), \
                mock.patch.object(p, 'latest_trade_date', return_value='20261217'):
            res = p.calc_strong_and_alerts('20261217')
        self.assertIn('strong_sector', res.get('errors', {}))
        self.assertIn('失败 1 项', p.strong_alert_summary(res))


class MultiDayRecoveryOrderTest(unittest.TestCase):
    def test_step1_once_then_2_to_6_per_day(self):
        from orchestrators.one_click_orchestrator import OneClickUpdateOrchestrator
        orch = OneClickUpdateOrchestrator()
        orch.task_repo = _FakeRepo()
        calls = []

        def fake_exec(step_key, task_id, dates, step_idx=0):
            calls.append((step_key, list(dates)))

        with mock.patch.object(orch, 'execute_step', side_effect=fake_exec), \
                mock.patch('calendar_repos.get_task_manager', return_value=_FakeTm()), \
                mock.patch('cache.refresh_trade_dates'), \
                mock.patch('alert_recheck_service.post_sync_refresh_and_recheck', create=True):
            orch._run('t1', ['20261216', '20261217'])

        self.assertEqual(calls[0], ('sync_data', ['20261216', '20261217']))
        expected = []
        for d in ('20261216', '20261217'):
            for k in ('calc_chg', 'calc_rps', 'calc_data', 'sync_status', 'calc_strong_alert'):
                expected.append((k, [d]))
        self.assertEqual(calls[1:], expected)
        self.assertTrue(orch.task_repo.completed)


class TimingStatsTest(unittest.TestCase):
    def test_step_timings_record_merge_summary(self):
        import update_pipeline as p
        t = p.StepTimings()
        with t.timed('个股涨跌幅'):
            pass
        t.record('板块涨跌幅', 1.234, ok=False, detail='boom')
        items = t.as_list()
        self.assertEqual(items[0]['name'], '个股涨跌幅')
        self.assertFalse(items[1]['ok'])
        self.assertIn('板块涨跌幅 1.2s（失败）', t.summary())
        other = p.StepTimings()
        other.record('ETF涨跌幅', 0.5)
        t.merge(other, prefix='20261218')
        self.assertIn('20261218 ETF涨跌幅', [i['name'] for i in t.as_list()])

    def test_step_timings_record_metrics(self):
        import update_pipeline as p
        t = p.StepTimings()
        t.record('个股涨跌幅', 1.0,
                 metrics={'docs_read': 100, 'read_seconds': 0.2, 'empty': None})
        item = t.as_list()[0]
        self.assertEqual(item['metrics'], {'docs_read': 100, 'read_seconds': 0.2})
        t.record('板块涨跌幅', 0.5)
        self.assertNotIn('metrics', t.as_list()[1])

    def test_throttled_progress_heartbeat_stops_after_complete(self):
        import update_pipeline as p

        class _Repo:
            def __init__(self):
                self.calls = []

            def update_step_progress(self, task_id, idx, **kw):
                self.calls.append(kw)

        repo = _Repo()
        writer = p.ThrottledStepProgress(repo, 't1', 0, '计算数据',
                                         heartbeat_interval=0.02, min_interval=0.0)
        time.sleep(0.06)
        writer(100, '计算数据完成')
        count_at_done = len(repo.calls)
        time.sleep(0.1)
        self.assertEqual(len(repo.calls), count_at_done)
        pcts = [kw.get('completed_count') for kw in repo.calls]
        self.assertEqual(pcts, sorted(pcts))
        self.assertEqual(pcts[-1], 100)
        writer.stop()


class DriftCheckTest(unittest.TestCase):
    def test_xdxr_drift_source_guards(self):
        src = (ROOT / 'python' / 'orchestrators' / 'one_click_orchestrator.py').read_text(encoding='utf-8')
        self.assertIn('dm._should_full_reload(stored_fp, current_fp)', src)
        self.assertIn('drift_dates.add(date)', src)
        self.assertIn('if date in drift_dates:', src)

    def test_none_stored_fingerprint_is_not_counted_as_drift(self):
        from data_manager import DataManager
        from orchestrators.one_click_orchestrator import OneClickUpdateOrchestrator
        orch = OneClickUpdateOrchestrator()
        db = {'stock_xdxr': mock.Mock()}
        # 桌面存储适配：calendar_db 不支持 $sample/$project，
        # _check_xdxr_drift 改用 find(projection=...) + Python random.sample
        db['stock_xdxr'].find.return_value = iter([
            {'stock_code': '000001', 'fingerprint': None},
            {'stock_code': '000002', 'fingerprint': 'abc'},
        ])
        dm = mock.Mock()
        dm._should_full_reload = DataManager._should_full_reload
        dm._get_xdxr_fingerprint.side_effect = lambda code: '' if code == '000001' else 'abc'
        with mock.patch('data_manager.get_data_manager', return_value=dm):
            self.assertEqual(orch._check_xdxr_drift(db), 0)

    def test_real_drift_is_counted(self):
        from data_manager import DataManager
        from orchestrators.one_click_orchestrator import OneClickUpdateOrchestrator
        orch = OneClickUpdateOrchestrator()
        db = {'stock_xdxr': mock.Mock()}
        db['stock_xdxr'].find.return_value = iter([
            {'stock_code': '000002', 'fingerprint': 'abc'},
        ])
        dm = mock.Mock()
        dm._should_full_reload = DataManager._should_full_reload
        dm._get_xdxr_fingerprint.return_value = 'def'
        with mock.patch('data_manager.get_data_manager', return_value=dm):
            self.assertEqual(orch._check_xdxr_drift(db), 1)


class CollectionMapTest(unittest.TestCase):
    """回归：data_manager.get_collection 必须照搬上游 COLLECTION_MAP 做简写映射。

    桌面此前直接 get_db()[data_type]，orchestrator 同步步骤传 'index' 时
    查表 'index' 报「calendar_db 未知列: index.trade_date」，导致数据恢复「同步数据」失败。
    """

    def test_collection_map_values(self):
        from data_manager import COLLECTION_MAP
        self.assertEqual(COLLECTION_MAP, {
            'stock': 'stock_daily', 'sector': 'sector_daily',
            'index': 'index_daily', 'etf': 'etf_daily',
        })

    def test_get_collection_maps_short_name(self):
        from data_manager import get_collection
        fake_db = {}
        with mock.patch('data_manager.get_db', return_value=fake_db):
            for short, full in (('stock', 'stock_daily'), ('sector', 'sector_daily'),
                                ('index', 'index_daily'), ('etf', 'etf_daily')):
                fake_db[full] = f'coll-{full}'
                self.assertEqual(get_collection(short), f'coll-{full}')

    def test_get_collection_rejects_unknown(self):
        from data_manager import get_collection
        with self.assertRaises(ValueError) as ctx:
            get_collection('bogus')
        self.assertIn('未知数据类型: bogus', str(ctx.exception))


class SyncImportTest(unittest.TestCase):
    """回归：同步落库链路的 numpy/pandas 与 MARKET_SH/SZ 导入不可缺失。

    2026-12-19 报障「同步数据失败: sync_stocks 20261217 成功 0/5226（跳过 5226）」：
    数据源 PyTdX 正常返回 3 日数据，但 data_maintenance.bulk_upsert_daily_data 用
    np.array/np.mean 而文件未 import numpy，抛 NameError 被线程池吞成 skipped，
    5226 只全部跳过；data_manager._get_xdxr_fingerprint 用 MARKET_SH/SZ 未导入，
    xdxr 指纹获取失败（warning 后返回 None）。两处均照上游补导入。
    """

    def test_data_maintenance_has_numpy_and_pandas(self):
        import data_maintenance as dm
        self.assertTrue(hasattr(dm, 'np'), 'data_maintenance 缺 import numpy as np')
        self.assertTrue(hasattr(dm, 'pd'), 'data_maintenance 缺 import pandas as pd')

    def test_data_manager_has_market_constants(self):
        import data_manager as dm
        self.assertEqual(dm.MARKET_SH, 1)
        self.assertEqual(dm.MARKET_SZ, 0)

    def test_bulk_upsert_daily_data_writes(self):
        import tempfile
        import db as db_module
        old_path = db_module._db_path
        tmp = tempfile.mktemp(suffix='.db', prefix='bulk-upsert-test-')
        try:
            db_module.init_db(tmp)
            from data_maintenance import bulk_upsert_daily_data
            rows = [
                {'trade_date': '20261217', 'open': 10, 'close': 11, 'high': 12,
                 'low': 9, 'vol': 1000, 'amount': 11000},
                {'trade_date': '20261216', 'open': 9, 'close': 10, 'high': 11,
                 'low': 8, 'vol': 900, 'amount': 9000},
            ]
            bulk_upsert_daily_data('000001', rows, 'pytdx')
            got = db_module.query(
                "SELECT trade_date, close, ma5 FROM stock_daily WHERE stock_code='000001' ORDER BY trade_date")
            self.assertEqual(len(got), 2)
            self.assertEqual(got[1]['trade_date'], '20261217')
            self.assertEqual(got[1]['close'], 11)
        finally:
            db_module._db_path = old_path


if __name__ == '__main__':
    unittest.main(verbosity=2)
