"""产业地图后端测试：导入/归一化/代码匹配/RPS 回填/交集/两线红/历史/删除。

固定夹具库（不碰应用库），照抄上游 tag 1.0.0 口径：
- industry_map_service.py（605 行）/ industry_map_repository.py（70 行）
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'python'))

import db as db_module  # noqa: E402

_tmp = tempfile.TemporaryDirectory()
db_module.init_db(str(Path(_tmp.name) / 'industry_map_test.db'))

import industry_map_service as ims  # noqa: E402
import industry_map_repository as imr  # noqa: E402


def _seed():
    """stock_basics 3 只 + stock_daily 20261216 各 1 行 RPS。"""
    for code, name, market in [('000001', '平安银行', '深圳'),
                                ('600000', '浦发银行', '上海'),
                                ('000002', '万科A', '深圳')]:
        db_module.execute(
            'INSERT OR REPLACE INTO stock_basics (stock_code, stock_name, market, is_disable) '
            'VALUES (?,?,?,0)', (code, name, market))
    # 000001 三 RPS 均高 -> 两线红；600000 两高 -> 两线红；000002 全低 -> 不红
    rows = [
        ('000001', 95.0, 92.0, 88.0, 1),
        ('600000', 91.0, 93.0, 10.0, 0),
        ('000002', 30.0, 20.0, 10.0, 0),
    ]
    for code, r10, r50, r120, st2 in rows:
        db_module.execute(
            'INSERT OR REPLACE INTO stock_daily (stock_code, trade_date, close, rps_10, rps_50, '
            'rps_120, is_stage2, stage2_detail) VALUES (?,?,?,?,?,?,?,?)',
            (code, '20261216', 10.0, r10, r50, r120, st2, '{}' if st2 else None))


def _chain_json(industry, companies_a, companies_b):
    """构造符合 stage→categories→subcategories→companies 层级的产业链 JSON。"""
    return {
        'industry': industry,
        'overview': f'{industry} 产业链总览',
        'chain': [
            {
                'stage': '上游',
                'summary': '上游环节',
                'categories': [{
                    'name': '原材料',
                    'subcategories': [{'name': '材料', 'companies': [
                        {'name': n, 'market_share': '10%', 'key_products': '原料'}
                        for n in companies_a
                    ]}],
                }],
            },
            {
                'stage': '下游',
                'summary': '下游环节',
                'categories': [{
                    'name': '应用',
                    'subcategories': [{'name': '终端', 'companies': [
                        {'name': n, 'market_share': '20%', 'key_products': '产品'}
                        for n in companies_b
                    ]}],
                }],
            },
        ],
    }


class IndustryMapImportTest(unittest.TestCase):
    def setUp(self):
        imr._industry_map_repo = None
        db_module.execute('DELETE FROM industry_map')
        _seed()
        # 预置两个产业地图（国产CPU / 创新药）
        ims.import_industry_map(json.dumps(_chain_json('国产CPU', ['平安银行', '万科A'], ['浦发银行']), ensure_ascii=False))
        ims.import_industry_map(json.dumps(_chain_json('创新药', ['平安银行'], ['浦发银行']), ensure_ascii=False))

    def test_import_normalize_code_match(self):
        raw = _chain_json('国产CPU', ['平安银行', '万科A'], ['浦发银行'])
        result = ims.import_industry_map(json.dumps(raw, ensure_ascii=False))
        # 关键字取 JSON 的 industry
        self.assertEqual(result['keyword'], '国产CPU')
        self.assertEqual(result['industry'], '国产CPU')
        self.assertEqual(len(result['chain']), 2)  # 上游/下游
        # 名称匹配回填 stock_code / market
        comps = result['chain'][0]['categories'][0]['subcategories'][0]['companies']
        self.assertEqual([c['stock_code'] for c in comps], ['000001', '000002'])
        self.assertEqual(comps[0]['market'], '深圳')
        # 归一化补空字段
        self.assertEqual(comps[0]['market_position'], '')
        self.assertEqual(comps[0]['key_partners'], '')
        self.assertTrue(result['generated_at'])

    def test_import_with_explicit_keyword(self):
        raw = _chain_json('别的名', ['平安银行'], [])
        result = ims.import_industry_map(raw, '创新药')  # dict 入参 + 显式 keyword
        self.assertEqual(result['keyword'], '创新药')
        self.assertEqual(result['industry'], '别的名')
        # chain 中有一个阶段 companies 为空 -> 仍保留阶段结构
        self.assertEqual(len(result['chain']), 2)

    def test_import_json_errors(self):
        with self.assertRaises(ValueError):
            ims.import_industry_map('not json')
        with self.assertRaises(ValueError):
            ims.import_industry_map('[]')  # 根节点必须是对象
        with self.assertRaises(ValueError):
            ims.import_industry_map('{}')  # 缺 industry 关键字
        with self.assertRaises(ValueError):
            ims.import_industry_map('{"industry":"X","chain":[]}')  # 空 chain

    def test_get_cached_with_rps_backfill(self):
        cached = ims.get_cached_industry_map('国产CPU')
        self.assertIsNotNone(cached)
        comps = cached['chain'][0]['categories'][0]['subcategories'][0]['companies']
        # 动态回填 RPS（不落库）
        self.assertEqual(comps[0]['rps_10'], 95.0)
        self.assertEqual(comps[0]['rps_50'], 92.0)
        self.assertEqual(comps[0]['rps_120'], 88.0)
        self.assertEqual(comps[0]['is_stage2'], 1)
        self.assertEqual(comps[0]['rps_avg'], round((95 + 92 + 88) / 3, 1))
        # 产业平均分
        self.assertIsNotNone(cached['rps_stats']['avg'])
        self.assertEqual(cached['rps_stats']['divisor'], 3)

    def test_list_history(self):
        items = ims.list_history()
        self.assertEqual(len(items), 2)
        self.assertTrue(all('chain' not in i for i in items))  # 历史列表去掉 chain
        self.assertTrue(all('rps_stats' in i for i in items))

    def test_get_industry_intersection(self):
        # 国产CPU 含 {000001,000002,600000}，创新药含 {000001}
        result = ims.get_industry_intersection(['国产CPU', '创新药'])
        self.assertEqual([r['stock_code'] for r in result], ['000001', '600000'])
        self.assertEqual(result[0]['name'], '平安银行')
        self.assertEqual(len(result[0]['matched_in']), 2)
        self.assertEqual(result[0]['matched_in'][0]['keyword'], '国产CPU')
        # 单产业 -> 也无交集意义（返回其全部，但按标识去重）
        one = ims.get_industry_intersection(['国产CPU'])
        self.assertEqual(len(one), 3)
        self.assertEqual(ims.get_industry_intersection([]), [])
        self.assertEqual(ims.get_industry_intersection(['不存在的产业']), [])

    def test_get_industries_rps_red(self):
        # 000001: 95/92/88 -> red_count=2；600000: 91/93/10 -> red_count=2；000002: 全低 -> 过滤
        result = ims.get_industries_rps_red(90)
        codes = [r['stock_code'] for r in result]
        self.assertEqual(set(codes), {'000001', '600000'})
        for r in result:
            self.assertEqual(r['red_count'], 2)
            self.assertTrue(r['industries'])
        # 阈值 100 -> 无个股
        self.assertEqual(ims.get_industries_rps_red(100), [])

    def test_delete_cached(self):
        # 删除创新药后历史剩 1
        deleted = ims.delete_cached_industry_map('创新药')
        self.assertEqual(deleted, 1)
        self.assertEqual(len(ims.list_history()), 1)
        self.assertIsNone(ims.get_cached_industry_map('创新药'))
        self.assertEqual(ims.delete_cached_industry_map('创新药'), 0)


class IndustryScoreTest(unittest.TestCase):
    def test_build_stock_score(self):
        self.assertEqual(ims.build_stock_score({'rps_10': 90, 'rps_50': 80, 'rps_120': 70}), 80.0)
        self.assertEqual(ims.build_stock_score({'rps_10': 90, 'rps_50': 80}), round(170 / 3, 1))
        self.assertIsNone(ims.build_stock_score({'rps_10': None, 'rps_50': None, 'rps_120': None}))
        self.assertIsNone(ims.build_stock_score(None))

    def test_build_rps_stats_dedup(self):
        # 同股多线只算一次；缺线不补 0
        stats = ims.build_rps_stats({
            '000001': {'rps_10': 90, 'rps_50': 80, 'rps_120': 70},
            '600000': {'rps_10': 60, 'rps_50': 50},
            '000002': {'rps_10': None},
        })
        self.assertEqual(stats['stock_count'], 2)
        self.assertEqual(stats['value_count'], 5)
        self.assertEqual(stats['avg'], round((90 + 80 + 70 + 60 + 50) / 2 / 3, 1))

    def test_repository_get_stock_code_by_name(self):
        repo = imr.get_industry_map_repo()
        self.assertEqual(repo.get_stock_code_by_name('平安银行')['stock_code'], '000001')
        self.assertEqual(repo.get_stock_code_by_name('平安')['stock_code'], '000001')  # 包含匹配
        self.assertIsNone(repo.get_stock_code_by_name('不存在的公司'))

    def test_repository_get_latest_stock_rps(self):
        repo = imr.get_industry_map_repo()
        rps = repo.get_latest_stock_rps(['000001', '600000'])
        self.assertEqual(set(rps), {'000001', '600000'})
        self.assertEqual(rps['000001']['rps_10'], 95.0)
        self.assertEqual(repo.get_latest_stock_rps([]), {})


if __name__ == '__main__':
    unittest.main(verbosity=2)
