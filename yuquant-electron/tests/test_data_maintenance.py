#!/usr/bin/env python3
"""数据维护模块对拍测试（AGENTS.md 规则 7：同一固定输入，上游 vs 桌面输出一致）

用上游 venv 运行：同时导入
  - 上游 app/server/services/stock_diagnose_service.py（tag 1.0.0 @ 4625565）
  - 桌面 python/data_maintenance.py
对纯逻辑函数逐用例对拍；对无法固定输入的外部服务函数做结构/常量核对。
"""
import importlib.util
import sys
from pathlib import Path

DESKTOP = Path(__file__).resolve().parents[1] / 'python'
UPSTREAM_ROOT = Path('/Users/yubo/Desktop/work/study/YuQuant')
UPSTREAM_SVC = UPSTREAM_ROOT / 'app/server/services/stock_diagnose_service.py'

sys.path.insert(0, str(DESKTOP))
sys.path.insert(0, str(UPSTREAM_ROOT))
import data_maintenance as dm  # noqa: E402

# 上游模块按文件路径加载（避免包依赖）
_spec = importlib.util.spec_from_file_location('upstream_stock_diagnose', str(UPSTREAM_SVC))
up = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(up)

_up_factors_path = UPSTREAM_ROOT / 'app/server/api/factors.py'
_fspec = importlib.util.spec_from_file_location('upstream_factors', str(_up_factors_path))
up_factors = importlib.util.module_from_spec(_fspec)
_fspec.loader.exec_module(up_factors)

PASS = 0
FAIL = 0


def check(label, got, expected):
    global PASS, FAIL
    if got == expected:
        PASS += 1
    else:
        FAIL += 1
        print(f'  ✗ {label}: got={got!r} expected={expected!r}')


# ---------- 常量 ----------
check('STEP_KEYS', dm.STEP_KEYS, up.STEP_KEYS)
check('STEP_NAMES', dm.STEP_NAMES, up.STEP_NAMES)
check('SHARE_RECONNECT_EVERY', dm.SHARE_RECONNECT_EVERY, up.SHARE_RECONNECT_EVERY)
check('SHARE_BATCH_SIZE', dm.SHARE_BATCH_SIZE, up.SHARE_BATCH_SIZE)
check('SHARE_DIFF_RATIO', dm.SHARE_DIFF_RATIO, up.SHARE_DIFF_RATIO)
check('DELIST_CONFIRMED', dm.DELIST_CONFIRMED, up.DELIST_CONFIRMED)
check('DELIST_PENDING', dm.DELIST_PENDING, up.DELIST_PENDING)

# ---------- _normalize_name ----------
for s in ['南  玻Ａ', '生益科', '*ST 海 洋', '　中　国　石　油', '', '贵州茅台', 'ＡＢＣ１２３', 'ST　东 方']:
    check(f'_normalize_name({s!r})', dm._normalize_name(s), up._normalize_name(s))

# ---------- _split_st ----------
for s in ['*ST海洋', 'ST东方', '贵州茅台', '*ST', 'ST', '']:
    check(f'_split_st({s!r})', dm._split_st(s), up._split_st(s))

# ---------- _decide_name_fix ----------
CASES = [
    ('生益科', '生益科技', {'action': 'fix', 'name': '生益科技'}),   # 截断补全
    ('南  玻Ａ', '南玻A', {'action': 'fix', 'name': '南玻A'}),      # 规范化后相等但本地含空格→清洗
    ('ST海洋', '*ST海洋', {'action': 'fix', 'name': '*ST海洋'}),     # ST 标记跟随远端
    ('*ST海洋', 'ST海洋', {'action': 'fix', 'name': 'ST海洋'}),     # 去掉 ST 标记
    ('贵州茅台', '贵州茅台', None),                                # 完全一致
    ('中国石油', '中国石化', {'action': 'fix', 'name': '中国石化'}), # 改名
    ('海　洋', '海洋', {'action': 'fix', 'name': '海洋'}),          # 全角空格清洗
]
for local, remote, expected in CASES:
    check(f'_decide_name_fix({local!r},{remote!r})', dm._decide_name_fix(local, remote), expected)
    check(f'上游 _decide_name_fix({local!r},{remote!r})', up._decide_name_fix(local, remote), expected)

# ---------- _market_of / _market_of_tdx ----------
for code in ['600000', '000001', '300750', '900901', '430047', '688981']:
    check(f'_market_of({code})', dm._market_of(code), up._market_of(code))
    check(f'_market_of_tdx({code})', dm._market_of_tdx(code), up._market_of_tdx(code))

# ---------- classify_delist ----------
DELIST_CASES = [
    ({'code': '600001', 'name': '邯郸钢铁', 'status': '0', 'out_date': ''}, set(), '20261217'),
    ({'code': '600001', 'name': '退市海润', 'status': '1', 'out_date': ''}, set(), '20261217'),
    ({'code': '000002', 'name': '万科A', 'status': '1', 'out_date': ''}, set(), '20261217'),
    ({'code': '600003', 'name': '某某退', 'status': '1', 'out_date': '20260601'}, set(), '20261217'),
    ({'code': '600003', 'name': '某某退', 'status': '1', 'out_date': '20261231'}, set(), '20261217'),
    ({'code': '600003', 'name': '退市整理', 'status': '0', 'out_date': '20260101'}, {'600003'}, '20261217'),
    ({'code': '600004', 'name': '待摘牌', 'status': '1', 'out_date': '20261231'}, {'600004'}, '20261217'),
]
for info, tradable, today in DELIST_CASES:
    # 上游对 tradable_codes 空集合会降级为 None（load_tdx_tradable_codes 返回空→传 None）
    up_tradable = tradable if tradable else None
    got = dm.classify_delist(info, up_tradable, today)
    exp = up.classify_delist(info, up_tradable, today)
    check(f'classify_delist({info["code"]},{info.get("out_date")},{sorted(tradable)})', got, exp)

# ---------- _parse_concept_txt（与上游 factors.py 顶层函数对拍）----------
TXT = '板块代码;板块名称;成分股代码;成分股名称\n880515;海峡西岸;000408;藏格矿业\n880515;海峡西岸;000538;云南白药\n880513;海峡西岸;600000;浦发银行\n'.encode('utf-8-sig')
check('_parse_concept_txt', dm._parse_concept_txt(TXT), up_factors._parse_concept_txt(TXT))

# ---------- 回归守卫：任务 id 必须与 create_task 写入 DB 的 id 一致 ----------
# （曾因 compare_start/diagnose_start 自造 uuid 导致前端轮询 not_found）
from unittest.mock import patch  # noqa: E402
for fn, kwargs, expected in [
    (dm.compare_start, {'kind': 'stocks'}, 'fixed-id-compare'),
    (dm.diagnose_start, {}, 'fixed-id-diagnose'),
]:
    with patch.object(dm.threading, 'Thread'), \
         patch.object(dm.task_service, 'create_task', return_value=expected) as ct:
        r = fn(**kwargs)
        check(f'{fn.__name__} 返回 create_task 的 task_id', r.get('task_id'), expected)
        check(f'{fn.__name__} 调用 create_task', ct.called, True)

print(f'\n数据维护对拍：{PASS} 通过 / {FAIL} 失败')
sys.exit(1 if FAIL else 0)
