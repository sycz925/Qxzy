"""strategy_service 单测：链式顺延、回撤条件、漏斗与匹配。"""
import unittest
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import strategy_service as ss  # noqa: E402


class FakeStrategyRepo:
    """内存策略仓库：ETF 日线 + 新高行业 + 板块 RPS"""

    def __init__(self, bars, new_high=None, codes=None, rps=None):
        self.bars = bars
        self.new_high = new_high or {}
        self.codes = codes or {}
        self.rps = rps or {}

    def get_etf_bars(self, code, start, end=None):
        src = getattr(self, 'bars_by_code', {}).get(code, getattr(self, 'bars', []))
        return [b for b in src
                if b['trade_date'] >= start and (end is None or b['trade_date'] <= end)]

    def get_new_high_industries(self, dates):
        return {d: list(self.new_high.get(d, [])) for d in dates if d in self.new_high}

    def get_sector_codes(self, names):
        return {n: self.codes[n] for n in names if n in self.codes}

    def get_index_chg_pct(self, code, dates):
        # 默认全部满足「平均股价涨幅 < 1%」，需要时通过 self.avg_chg 覆盖
        return {d: getattr(self, 'avg_chg', {}).get(d, -1.0) for d in dates}

    def get_sector_rps(self, codes, dates):
        return {d: {c: self.rps[d][c] for c in codes if d in self.rps and c in self.rps[d]}
                for d in dates}

    def get_index_closes(self, code, start, end=None):
        data = getattr(self, 'index_closes', {}).get(code, {})
        return {d: v for d, v in data.items()
                if d >= start and (end is None or d <= end)}


def _bars(dates_closes):
    return [{'trade_date': d, 'high': c * 1.02, 'low': c * 0.98, 'close': c} for d, c in dates_closes]


def _rps_full():
    return {'rps_10': 100, 'rps_20': 99, 'rps_50': 100, 'rps_120': 100, 'rps_250': 100}


class ChainHoldTest(unittest.TestCase):
    """连续信号顺延：持有期内出现新信号，顺延到新信号 + hold_days"""

    def test_chain_consecutive_signals_all_exit_at_chain_end(self):
        days = ['20240129', '20240130', '20240131', '20240201', '20240202',
                '20240205', '20240206', '20240207']
        closes = {'20240130': 0.50, '20240131': 0.50, '20240201': 0.502,
                  '20240202': 0.491, '20240205': 0.50, '20240206': 0.526, '20240207': 0.53}
        signals = ['20240130', '20240131', '20240201', '20240202']
        trades = ss._build_trades(signals, days, closes, hold_days=2)
        self.assertEqual(len(trades), 4)
        self.assertTrue(all(t['sell_date'] == '20240206' for t in trades))
        # 0130 初始卖位 0201（+2 日），链内信号一路顺延到 0206
        self.assertEqual(trades[0]['sell_date'], '20240206')
        self.assertTrue(trades[0]['extended'])
        self.assertEqual(trades[0]['hold_days'], 5)
        # 0202 是链尾信号：买入 0202 卖 0206（+2 交易日）
        self.assertEqual(trades[-1]['sell_date'], '20240206')
        self.assertFalse(trades[-1]['extended'])
        self.assertEqual(trades[-1]['hold_days'], 2)
        self.assertAlmostEqual(trades[-1]['return_pct'], 7.13, places=2)

    def test_single_signal_exits_plus_hold_days(self):
        days = ['20260105', '20260106', '20260107', '20260108']
        closes = {'20260105': 1.0, '20260106': 1.0, '20260107': 1.1, '20260108': 1.2}
        trades = ss._build_trades(['20260105'], days, closes, hold_days=2)
        self.assertEqual(len(trades), 1)
        self.assertEqual(trades[0]['sell_date'], '20260107')
        self.assertEqual(trades[0]['return_pct'], 10.0)
        self.assertFalse(trades[0]['extended'])

    def test_hold_days_clamped_to_last_bar(self):
        days = ['20260105', '20260106']
        closes = {'20260105': 1.0, '20260106': 1.05}
        trades = ss._build_trades(['20260105'], days, closes, hold_days=2)
        self.assertEqual(trades[0]['sell_date'], '20260106')
        self.assertEqual(trades[0]['hold_days'], 1)


class Drop5Test(unittest.TestCase):
    def test_keeps_only_drawdown_over_threshold(self):
        bars = [
            {'trade_date': '20260101', 'high': 10.0, 'low': 10.0, 'close': 10.0},
            {'trade_date': '20260102', 'high': 10.0, 'low': 10.0, 'close': 10.0},
            {'trade_date': '20260103', 'high': 10.0, 'low': 10.0, 'close': 10.0},
            {'trade_date': '20260104', 'high': 10.0, 'low': 10.0, 'close': 10.0},
            {'trade_date': '20260105', 'high': 10.0, 'low': 10.0, 'close': 10.0},
            {'trade_date': '20260106', 'high': 9.8, 'low': 9.4, 'close': 9.6},
            {'trade_date': '20260107', 'high': 9.8, 'low': 9.3, 'close': 9.5},
        ]
        dates = [b['trade_date'] for b in bars]
        got = ss._drop5_dates(dates, bars, lookback=5, threshold=5.0)
        # 第 6 根：窗口内含 10 的高点，最低 9.4 → 6% 满足；第 7 根：最低 9.3 → 7% 满足
        self.assertEqual(got, ['20260106', '20260107'])

    def test_ignores_short_history(self):
        bars = [{'trade_date': '20260105', 'high': 10.0, 'low': 9.0, 'close': 9.0}]
        self.assertEqual(ss._drop5_dates(['20260105'], bars, lookback=5), [])


class SummaryCurveTest(unittest.TestCase):
    def test_summary_stats(self):
        trades = [{'signal_date': 'a', 'sell_date': 'b', 'return_pct': r}
                  for r in [4.0, -2.0, 10.0, 2.0]]
        s = ss._summarize(trades)
        self.assertEqual(s['signal_count'], 4)
        self.assertEqual(s['avg_return'], 3.5)
        self.assertEqual(s['win_rate'], 75.0)
        self.assertEqual(s['best'], 10.0)
        self.assertEqual(s['worst'], -2.0)
        self.assertEqual(s['median_return'], 3.0)

    def test_empty_summary(self):
        s = ss._summarize([])
        self.assertEqual(s['signal_count'], 0)
        self.assertIsNone(s['avg_return'])

    def test_curve_compounds_in_order(self):
        trades = [{'signal_date': 'd1', 'sell_date': 'd2', 'return_pct': 10.0},
                  {'signal_date': 'd3', 'sell_date': 'd4', 'return_pct': -10.0}]
        curve = ss._build_curve(trades)
        self.assertEqual(len(curve), 3)
        self.assertEqual(curve[0]['return_pct'], 0.0)
        self.assertEqual(curve[1]['return_pct'], 10.0)
        self.assertEqual(curve[2]['return_pct'], -1.0)


class EvaluateAndMatchTest(unittest.TestCase):
    def _repo(self):
        dates = ['20240125', '20240126', '20240129', '20240130', '20240131',
                 '20240201', '20240202', '20240205', '20240206']
        close_map = {'20240125': 0.51, '20240126': 0.51, '20240129': 0.52,
                     '20240130': 0.52, '20240131': 0.52,
                     '20240201': 0.502, '20240202': 0.491, '20240205': 0.50,
                     '20240206': 0.526}
        low_map = {'20240125': 0.51, '20240126': 0.51, '20240129': 0.52,
                   '20240130': 0.51, '20240131': 0.52,
                   '20240201': 0.50, '20240202': 0.48, '20240205': 0.49,
                   '20240206': 0.526}
        bars = [{'trade_date': d, 'high': 0.53, 'low': low_map[d], 'close': close_map[d]} for d in dates]
        new_high = {'20240201': ['高股息股', '中小银行'], '20240202': ['高股息股'],
                    '20240130': ['高股息股']}
        codes = {'高股息股': '880845', '中小银行': '880875'}
        rps = {'20240201': {'880845': _rps_full(), '880875': _rps_full()},
               '20240202': {'880845': _rps_full()},
               '20240130': {'880845': _rps_full()}}
        return FakeStrategyRepo(bars, new_high, codes, rps), dates

    def test_funnel_order_and_signals(self):
        repo, dates = self._repo()
        st = ss.STRATEGIES[0]
        week = {d: '绿' for d in dates}
        ev = ss._evaluate_signals(st, dates, repo, bars=repo.bars, week_map=week)
        # 漏斗：周线非红 → 平均股价涨幅<1% → 新高含防守 → 至少一个满分 → 标的 5 日回撤
        self.assertEqual([f['count'] for f in ev['funnel']], [9, 9, 3, 3, 2])
        self.assertEqual(ev['signals'], ['20240201', '20240202'])
        ev2 = ss._evaluate_signals(st, ['20240201', '20240202'], repo,
                                   bars=repo.bars, week_map={'20240201': '绿', '20240202': '绿'})
        self.assertEqual(ev2['signals'], ['20240201', '20240202'])
        self.assertEqual([f['count'] for f in ev2['funnel']], [2, 2, 2, 2, 2])

    def test_avg_price_chg_over_1_filtered(self):
        repo, dates = self._repo()
        repo.avg_chg = {'20240201': 3.14, '20240202': -4.01}
        ev = ss._evaluate_signals(ss.STRATEGIES[0], ['20240201', '20240202'], repo,
                                  bars=repo.bars, week_map={'20240201': '绿', '20240202': '绿'})
        self.assertEqual([f['count'] for f in ev['funnel']], [2, 1, 1, 1, 1])
        self.assertEqual(ev['signals'], ['20240202'])

    def test_week_red_filtered_out(self):
        repo = FakeStrategyRepo(
            _bars([('20240125', 0.5), ('20240126', 0.5), ('20240129', 0.5),
                   ('20240130', 0.5), ('20240131', 0.5), ('20240201', 0.5)]),
            {'20240130': ['高股息股']}, {'高股息股': '880845'},
            {'20240130': {'880845': _rps_full()}})
        ev = ss._evaluate_signals(ss.STRATEGIES[0], ['20240130'], repo,
                                  bars=repo.bars, week_map={'20240130': '红'})
        self.assertEqual([f['count'] for f in ev['funnel']], [0, 0, 0, 0, 0])
        self.assertEqual(ev['signals'], [])

    def test_match_strategies_for_dates(self):
        repo, dates = self._repo()
        ss._MATCH_CACHE.clear()
        with unittest.mock.patch.object(ss, 'get_index_week_status_map',
                                        return_value={d: '绿' for d in dates}), \
                unittest.mock.patch.object(ss, '_name_overrides', return_value={}), \
                unittest.mock.patch.object(ss, 'get_strategy_repo', return_value=repo):
            out = ss.match_strategies_for_dates(dates)
        # 买入日：20240201 / 20240202；链尾信号 0202 + 2 交易日 → 卖出日 20240206
        self.assertEqual(sorted(out.keys()), ['20240201', '20240202', '20240206'])
        self.assertEqual(out['20240201'][0]['target_code'], '159783')
        self.assertEqual(out['20240201'][0]['hold_days'], 2)
        self.assertEqual(out['20240201'][0]['action'], 'buy')
        self.assertEqual(out['20240201'][0]['label'], '策略Buy')
        self.assertEqual(len(out['20240206']), 2)
        self.assertTrue(all(it['action'] == 'sell' and it['label'] == '策略Sell'
                            for it in out['20240206']))


class RenameTest(unittest.TestCase):
    def _fake_config(self):
        store = {}
        def fake_get(key, default=None):
            return store.get(key, default)
        def fake_set(key, value):
            store[key] = value
        return fake_get, fake_set, store

    def test_rename_persists_and_trims(self):
        fake_get, fake_set, store = self._fake_config()
        with unittest.mock.patch('settings._config_get', fake_get), \
                unittest.mock.patch('settings._config_set', fake_set):
            ss.rename_strategy('dividend_defense_159783', '  我的红利策略  ')
        self.assertEqual(store['strategy_names']['dividend_defense_159783'], '我的红利策略')

    def test_rename_rejects_empty_and_too_long(self):
        fake_get, fake_set, _ = self._fake_config()
        with unittest.mock.patch('settings._config_get', fake_get), \
                unittest.mock.patch('settings._config_set', fake_set):
            with self.assertRaises(ValueError):
                ss.rename_strategy('dividend_defense_159783', '   ')
            with self.assertRaises(ValueError):
                ss.rename_strategy('dividend_defense_159783', 'x' * 31)
            with self.assertRaises(LookupError):
                ss.rename_strategy('nope', '名字')

    def test_display_name_override(self):
        st = ss.STRATEGIES[0]
        self.assertEqual(ss._display_name(st, {'dividend_defense_159783': '自定义名'}), '自定义名')
        self.assertEqual(ss._display_name(st, {}), st['name'])


class RotationTest(unittest.TestCase):
    """创业红利比值轮动：状态机 / run_strategy / 日历匹配"""

    DAYS = [f'202401{d:02d}' for d in range(1, 41)]

    def _ratio(self):
        r = {d: 0.5 for d in self.DAYS}
        r[self.DAYS[0]] = 0.34
        r[self.DAYS[5]] = 0.40
        r[self.DAYS[9]] = 0.39
        r[self.DAYS[10]] = 0.39
        r[self.DAYS[12]] = 0.66
        r[self.DAYS[22]] = 0.67
        r[self.DAYS[26]] = 0.39
        return r

    def _targets(self):
        return [{'code': '159783', 'name': '科创创业50ETF华夏'},
                {'code': '159207', 'name': '高股息ETF广发'}]

    def _repo(self):
        days = self.DAYS
        ratio = self._ratio()
        bars_7 = [{'trade_date': d, 'high': 1.0, 'low': 1.0, 'close': 1.0} for d in days]
        bars_2 = [{'trade_date': d, 'high': 2.0, 'low': 2.0, 'close': 2.0} for d in days]
        repo = FakeStrategyRepo([], new_high={}, codes={}, rps={})
        repo.bars_by_code = {'159783': bars_7, '159207': bars_2}
        repo.index_closes = {'399006': {d: ratio[d] for d in days},
                             '000922': {d: 1.0 for d in days}}
        return repo

    def test_simulate_rotation_round(self):
        days = self.DAYS
        ratio = self._ratio()
        closes = {'159783': {d: 1.0 for d in days},
                  '159207': {d: 2.0 for d in days}}
        sim = ss._simulate_rotation(
            days, ratio, closes, self._targets(),
            {'buy_below': 0.35, 'add_below': 0.4, 'switch_above': 0.65,
             'add_above': 0.65, 'sell_below': 0.4, 'add_every_days': 10})
        self.assertEqual(len(sim['cycles']), 1)
        self.assertEqual(sim['state']['phase'], 'idle')
        cyc = sim['cycles'][0]
        self.assertEqual((cyc['start_date'], cyc['end_date']), (days[0], days[26]))
        leg1, leg2 = cyc['legs']
        self.assertEqual(leg1['code'], '159783')
        self.assertEqual(leg1['buy_count'], 2)   # 首买 + 第 11 个交易日加买；第 6/10 日间隔不足 10
        self.assertEqual(leg1['sell_date'], days[12])
        self.assertEqual(leg2['code'], '159207')
        self.assertEqual(leg2['buy_count'], 2)   # 建仓 + 第 23 个交易日加买
        self.assertEqual(leg2['sell_date'], days[26])
        # 周期投入 = 159783 两笔(2) + 159207 定投一笔(1)；159207 建仓用 159783 卖出所得
        self.assertAlmostEqual(cyc['contributed_units'], 3.0, places=4)
        self.assertAlmostEqual(cyc['final_units'], 3.0, places=4)
        self.assertAlmostEqual(cyc['return_pct'], 0.0, places=2)
        self.assertEqual([f['count'] for f in sim['funnel']], [40, 2, 1, 2, 1])
        self.assertEqual([(o['date'], o['action'], o['code']) for o in sim['orders']], [
            (days[0], 'buy', '159783'), (days[10], 'buy', '159783'),
            (days[12], 'sell', '159783'), (days[12], 'buy', '159207'),
            (days[22], 'buy', '159207'), (days[26], 'sell', '159207'),
        ])

    def test_run_rotation_strategy(self):
        repo = self._repo()
        ss._RESULT_CACHE.clear()
        with unittest.mock.patch.object(ss, '_name_overrides', return_value={}):
            data = ss.run_strategy('ratio_rotation_159783_159207', repo=repo)
        self.assertEqual(data['kind'], 'rotation')
        self.assertEqual(len(data['trades']), 2)
        self.assertEqual(len(data['orders']), 6)
        self.assertEqual(data['summary']['cycle_count'], 1)
        self.assertEqual(data['summary']['total_return'], 0.0)
        self.assertEqual(data['summary']['latest_ratio'], 0.5)
        self.assertFalse(data['summary']['in_holding'])
        self.assertIn('空仓等待', data['state']['label'])
        with unittest.mock.patch.object(ss, '_name_overrides', return_value={}), \
                unittest.mock.patch.object(ss, 'get_index_week_status_map',
                                            return_value={}):
            lst = ss.list_strategies(repo=repo)
        ids = [s['id'] for s in lst]
        self.assertIn('ratio_rotation_159783_159207', ids)
        rot = [s for s in lst if s['id'] == 'ratio_rotation_159783_159207'][0]
        self.assertEqual(rot['kind'], 'rotation')
        self.assertEqual(len(rot['targets']), 2)

    def test_match_rotation_for_dates(self):
        repo = self._repo()
        ss._MATCH_CACHE.clear()
        days = self.DAYS
        with unittest.mock.patch.object(ss, '_name_overrides', return_value={}), \
                unittest.mock.patch.object(ss, 'get_index_week_status_map',
                                            return_value={}):
            out = ss.match_strategies_for_dates([days[0], days[12], days[26]], repo=repo)
        self.assertEqual(sorted(out.keys()), sorted([days[0], days[12], days[26]]))
        buy0 = [it for it in out[days[0]] if it['id'] == 'ratio_rotation_159783_159207'][0]
        self.assertEqual((buy0['action'], buy0['label'], buy0['target_code']),
                         ('buy', '策略Buy', '159783'))
        day12 = [it for it in out[days[12]] if it['id'] == 'ratio_rotation_159783_159207']
        self.assertEqual({(it['action'], it['label'], it['target_code']) for it in day12},
                         {('sell', '策略Sell', '159783'), ('buy', '策略Buy', '159207')})
        sell26 = [it for it in out[days[26]] if it['id'] == 'ratio_rotation_159783_159207'][0]
        self.assertEqual((sell26['action'], sell26['label'], sell26['target_code']),
                         ('sell', '策略Sell', '159207'))

    def test_monthly_curve(self):
        repo = self._repo()
        ss._RESULT_CACHE.clear()
        with unittest.mock.patch.object(ss, '_name_overrides', return_value={}):
            rot = ss.run_strategy('ratio_rotation_159783_159207', repo=repo)
        mc = rot['monthly_curve']
        self.assertEqual(len(mc), 1)   # 全部数据都在 2024-01 内
        self.assertEqual(mc[0]['year_month'], '2024-01')
        self.assertEqual(mc[0]['date'], self.DAYS[-1])
        self.assertAlmostEqual(mc[0]['return_pct'], 0.0, places=2)
        self.assertAlmostEqual(mc[0]['month_return_pct'], 0.0, places=2)
        self.assertAlmostEqual(mc[0]['contributed'], 3.0, places=4)
        self.assertAlmostEqual(mc[0]['equity'], 3.0, places=4)

        trades = [
            {'signal_date': '20240130', 'sell_date': '20240201', 'return_pct': 10.0},
            {'signal_date': '20240301', 'sell_date': '20240305', 'return_pct': -5.0},
        ]
        days = ['20240130', '20240131', '20240201', '20240229', '20240301',
                '20240304', '20240305', '20240329']
        curve = ss._monthly_curve_from_trades(trades, days)
        self.assertEqual([c['year_month'] for c in curve], ['2024-01', '2024-02', '2024-03'])
        self.assertEqual([c['return_pct'] for c in curve], [0.0, 10.0, 4.5])
        self.assertEqual([c['month_return_pct'] for c in curve], [0.0, 10.0, -5.0])
        self.assertEqual(curve[1]['date'], '20240229')
        self.assertEqual(curve[2]['date'], '20240305')


import unittest.mock  # noqa: E402  (test_match_strategies_for_dates 使用)


if __name__ == '__main__':
    unittest.main()
