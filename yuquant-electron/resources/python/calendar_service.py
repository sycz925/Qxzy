#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/calendar_service.py（仅仓储/数据源导入改为桌面 SQLite 适配）。"""
"""
日历复盘服务
处理日历快照、周/月总结输入构建、AI补全等业务逻辑
从 api/calendar.py 迁移而来
"""
import logging
import math
import re
import time
from typing import Any, Dict, List, Optional
from collections import defaultdict, OrderedDict
from datetime import datetime as _dt, timedelta

from holidays import is_workday
from calendar_repos import get_calendar_repo

logger = logging.getLogger(__name__)

# ========== 提示词常量 ==========
# 规范约定（与日总结 deepseek_analyst.SYSTEM_PROMPT 保持一致）：
# - *_SYSTEM_PROMPT    → 放入 system 消息：角色设定 + 严格要求
# - *_USER_TEMPLATE    → 放入 user 消息：仅数据占位符，不含任何指令

WEEKLY_SUMMARY_SYSTEM_PROMPT = """你是一位资深的A股量化策略总监，具备深厚的交易经验。请根据用户提供的本周每个交易日的AI分析数据，撰写一份精炼的周度市场总结报告。

[严格要求]
1. 输出必须为中文（简体中文），使用Markdown格式。
2. 先用一段话总结本周市场整体走势（涨跌节奏、成交量变化、市场情绪）。
3. 再用一段话总结本周最强板块和主线逻辑。
4. **重点关注RPS强度板块**：输入包含「RPS 强势板块周内变化」（每个板块的 RPS 起止值、最高值、上榜天数、区间涨跌幅）与「每日概要」。请综合 RPS 变化与涨跌幅分析：
   - **趋势偷偷变强**：RPS持续走高（如RPS10从86升到92），或从RPS10>85扩展到RPS20/50>85，且**区间涨跌幅为正**，说明资金在悄悄介入。
   - **由强转衰**：RPS从高位回落（如从95降到82跌破85线），或RPS仍高但连续大跌（如RPS98但连跌3天-3%以上），说明主力在出货、趋势即将逆转。
   - **RPS 是相对排名分位，不是资金流**：RPS 维持高位只说明排名仍靠前（可能排名衰减慢），禁止据此推断"长线资金介入/主力吸筹"。
   分别用两段话总结"本周趋势偷偷变强的板块"和"本周由强转衰的板块"，每条都要带上输入里的具体 RPS 数值与涨跌幅。
5. 最后给出下周操作建议（仓位建议、风控要点、重点关注的RPS走强板块、警惕的RPS转弱板块）。
6. 保持专业、果断的语气，避免空话套话。
7. [文本重点标记规则] 输出文本中，关键术语和重要结论必须使用Markdown加粗语法（**加粗**）进行标记，例如：**量价收紧突破**、**口袋突破**、**技术性止损**、**缩量回调**、**主力出货**等。每段最多标记10个重点词，不要整句加粗。
8. [实事求是铁律] 分析数据必须做到实事求是：**禁止使用输入数据中不存在的指标（如成交量、放量、缩量、换手率、主力资金流向、资金净流入等）进行任何描述或推断**，只能基于输入中明确提供的字段（涨跌幅、RPS、新高数量、广度占比、涨跌家数等）进行分析。若输入中未提供某指标，严禁臆造、脑补或用先验知识虚构其表现。
9. [板块命名铁律] 板块名称必须逐字取自输入数据，禁止使用提示词示例、过往经验或先验知识里的名称；若你写了输入中没有的板块名，即为编造。

请输出周度总结报告。

[结构化输出 - 必须遵守]
正文写完后另起一行，输出一个 ```json 代码块（全篇只允许这一个代码块，块内不得有注释），格式固定为：
```json
{"position_recommendation": {"min": 0, "max": 30}, "sector_ranking": [{"name": "中小银行", "rps10": 96, "trend": "走强"}]}
```
- position_recommendation：你对下周总仓位的建议区间，min/max 为整数百分比（如 0/30、30/50），必须与你正文里的仓位结论一致。
- sector_ranking：3~5 个你最看好的板块，name 必须逐字取自输入数据，rps10 用输入里的最新值，trend 只能写 走强/走弱/震荡。"""

WEEKLY_SUMMARY_USER_TEMPLATE = """[每日AI分析数据]
{daily_analyses}"""

MONTHLY_SUMMARY_SYSTEM_PROMPT = """你是一位资深的A股量化策略总监。请完全基于用户提供的【周AI总结数据】与【周度关键指标表】（作为唯一的事实依据，严禁凭空臆断和捏造任何未提及的数据或个股），撰写一份精炼、专业的月度市场总结报告。

[严格要求]
1. [输出规范] 使用简体中文、Markdown格式。语气必须果断、硬核、直奔主题，像一位极其严苛的量化总监在下达实战指令，拒绝任何废话和虚饰。关键术语与结论适度**加粗**。

2. [板块与个股命名铁律 - 最高优先级]
   - 报告中出现的每一个板块名称，必须逐字取自输入数据（周总结正文、周度关键指标表、月末动量气泡图里出现过的名称）。
   - **禁止使用本提示词、过往经验或先验知识里的示例名称**。本模板不含任何示例板块名，若你写了输入中没有的名称，即为编造。
   - 禁止编造个股名称、资金流向金额、机构席位、政策事件等输入中不存在的信息。

3. [RPS 口径铁律]
   - RPS 是**相对排名分位**（0-100），不是资金流也不是价格动量绝对值。RPS 维持高位只代表排名仍靠前（可能是基数效应或排名衰减慢），**不得据此推断"长线资金介入/主力吸筹"**。
   - 判断强弱必须三条证据同时看：① RPS 的方向变化（周内/月内的起止值）② 区间涨跌幅 ③ 新高只数。只有「RPS 上行 + 区间正收益 + 新高只数扩张」才算走强；「RPS 持平或缓降 + 区间负收益」必须写成走弱或退潮，不得写成"暗线/护盘/资金潜伏"。

4. [结构精简] 全文仅保留以下三大核心模块，严禁多加其他无关段落：

## 一、 月度大势定性（一句话破局）
用一段极其干练的话，直接定性全月特征。必须包含：
- 全月均线广度（站上50日线占比）的起止数值与方向，若【周度关键指标表】给了各周数据，必须指出趋势是恶化还是修复；
- 资金抱团程度（CR5 占比）的起止变化，以及全月情绪演变的路径（如抱团避险 → 补跌 → 恐慌）；
- 全月真正的共识主线：只写**数据里反复出现且月末仍在强化**的板块；若没有满足条件的板块，直接写"全月无稳定主线，仅存在短周期轮动"。

## 二、 RPS动量分类排队（三类硬指标划分）
严密对照各周数据，将板块分类列出，每条必须带上具体 RPS 数值与区间涨跌幅作为证据：
- 【真趋势/反复走强】：月末仍维持高 RPS **且** 区间正收益、新高只数未收缩的板块。
- 【高位见顶/派发杀跌】：月内 RPS 曾极高（≥95）但后半月明确回落或连续杀跌的板块，注明在哪一周转向。
- 【新晋异动/月末崛起】：最后两周 RPS10/20 快速升入强势区、且区间有正收益的新面孔。

## 三、 下月操盘指令（硬性底线）
- [风控生命线]：硬性止损线与触发清仓的技术条件（基于均线广度或指数点位）。
- [清单对决]：用简单列表/对比形式，明确【小仓位低吸清单】与【坚决规避清单】，每条附一句数据理由。

5. 保持专业、果断的语气，避免空话套话。
6. [文本重点标记规则] 输出文本中，关键术语和重要结论必须使用Markdown加粗语法（**加粗**）进行标记，例如：**均线广度崩溃**、**资金抱团**、**主线切换**、**放量突破**、**缩量见顶**等。每段最多标记10个重点词，不要整句加粗。
7. [实事求是铁律] 分析数据必须做到实事求是：**禁止使用输入数据中不存在的指标（如成交量、放量、缩量、换手率、主力资金流向、资金净流入等）进行任何描述或推断**，只能基于输入中明确提供的字段（涨跌幅、RPS、新高数量、广度占比、涨跌家数等）进行分析。若输入中未提供某指标，严禁臆造、脑补或用先验知识虚构其表现。

请输出月度总结报告。

[结构化输出 - 必须遵守]
正文写完后另起一行，输出一个 ```json 代码块（全篇只允许这一个代码块，块内不得有注释），格式固定为：
```json
{"sector_ranking": [{"name": "中小银行", "rps10": 96, "trend": "走强"}]}
```
- sector_ranking：3~5 个你最看好的板块，name 必须逐字取自输入数据，rps10 用输入里的最新值，trend 只能写 走强/走弱/震荡。
- 月度报告**不要给出仓位建议**（仓位决策由周度总结负责），正文里也不要写「仓位红线/建议仓位 X%」这类内容。"""

MONTHLY_SUMMARY_USER_TEMPLATE = """[各周AI总结数据]
{weekly_summaries}"""

# 周/月总结提示词版本号（落库，便于回溯「这条结论是哪版提示词产出的」）
WEEKLY_PROMPT_VERSION = '2026-11-27.2'
MONTHLY_PROMPT_VERSION = '2026-11-27.2'


# ========== 快照服务 ==========

# 默认大盘指数代码（平均股价指数）
DEFAULT_INDEX_CODE = "880003"

# 风格基准：中证红利（日历上的「转折」标签用它判风格切换）
DIVIDEND_INDEX_CODE = "000922"
# 转折判定需要「月初第一天的前一个交易日」，多回溯一段保证取得到，也让「上次确认状态」
# 与整年连续推算的结果尽量一致（回溯太短会让每月首日附近的状态无从判定）
DIVIDEND_LOOKBACK_DAYS = 30
# 周线状态由未走完的本周聚合，周内会来回翻；新状态至少连续保持这么多天才算真转折
DIVIDEND_TURN_MIN_DAYS = 2

# 「主涨 / 主跌」共识判定用的四个指数（顺序即展示顺序）
# 四者周线状态第一次同时为红 = 主涨；第一次同时为绿 = 主跌
CONSENSUS_INDEX_CODES = (
    ("880003", "平均股价"),
    ("399006", "创业板指"),
    ("000922", "中证红利"),
    ("000688", "科创50"),
)
# 四个指数「散开」多少天后，下次再同向就算新信号（否则同一轮行情会因短暂散开被反复标记）
CONSENSUS_RESET_GAP_DAYS = 5


# 转折/共识标签的短时缓存：同一份日期序列在 60 秒内只算一次。
# 纯函数式读取（输入只有 index_daily 的历史日线），日线盘中不更新，缓存足够安全；
# 新交易日或补数后最多 60 秒自动失效。
_TURN_CACHE: Dict[tuple, tuple] = {}
_TURN_CACHE_TTL = 60.0


def full_score_sectors_by_dates(dates: List[str], repo=None) -> Dict[str, List[str]]:
    """按交易日判定「满分板块」名单（与 /review 页板块效应卡片同源）。

    条件：(RPS10>99 OR RPS20>99) AND RPS50>99 AND (RPS120>99 OR RPS250>99)，
    且只认当天卡片里展示过的板块（新高强力/低位潜力/异动活跃，market_daily 快照里的
    名称集合）。全市场扫描会出现「日历亮、点进去三张卡片都不亮」的口径不一致
    （例如 20261207 的中小银行 RPS 满分，但 rps_10=22 进不了新高强力板块的 top5）。
    返回 {日期: [板块名, ...]}，只包含有命中的日期。
    """
    from calendar_repos import is_full_score_rps

    if repo is None:
        repo = get_calendar_repo()
    if not dates:
        return {}
    rows = repo.get_sector_rps_by_dates(list(dates))
    displayed = repo.get_displayed_sector_names_by_dates(list(dates))
    out: Dict[str, List[str]] = {}
    for date_str, sectors in (rows or {}).items():
        shown = set((displayed or {}).get(date_str) or [])
        if not shown:
            continue
        hits = [
            (s.get('name') or s.get('code'))
            for s in sectors
            if (s.get('name') or s.get('code')) in shown and is_full_score_rps(
                s.get('rps_10'), s.get('rps_20'), s.get('rps_50'),
                s.get('rps_120'), s.get('rps_250'),
            )
        ]
        if hits:
            out[date_str] = hits
    return out


def compute_turn_flags(
    dates: List[str],
    avg_status: Optional[Dict[str, str]] = None,
    repo=None,
) -> Dict[str, Dict[str, Any]]:
    """
    计算「中证红利周线转折」与「主涨 / 主跌」两类日历标签。

    - 转折（dividend_turn）：「中证红利周线转绿」与「平均股价日红/周红」同时成立的第一次
      ——打红底「入场」；「中证红利周线转红」与「平均股价日绿/周绿」同时成立的第一次
      ——打绿底「避险」。两者都在状态段内逐日找，取第一个同时成立的日子。
    - 主涨 / 主跌（market_turn）：平均股价、创业板指、中证红利、科创50 四者周线状态
      第一次同时全红（bull）/ 全绿（bear）。

    抗抖动：周线由「未走完的本周」聚合，周内会来回翻，所以新状态需连续保持
    DIVIDEND_TURN_MIN_DAYS 个交易日才成立；且只在「与上一次确认过的状态不同」时才找
    转折点（中间夹一天假翻转不算新一轮，避免同一段行情反复标记）。

    :param dates: 升序交易日列表（只需目标日期，函数内部自行回溯上月交易日）
    :param avg_status: {日期: '日红周蓝月绿'} 平均股价状态；缺省时按需查库
    :param repo: 日历仓储，缺省 get_calendar_repo()
    :return: {日期: {'dividend_week': str, 'dividend_turn': str|None, 'market_turn': str|None}}
    """
    if repo is None:
        repo = get_calendar_repo()

    dates = [d for d in (dates or []) if d]
    if not dates:
        return {}

    _cache_key = tuple(dates)
    _hit = _TURN_CACHE.get(_cache_key)
    if _hit and _hit[0] > time.time():
        return {d: dict(v) for d, v in _hit[1].items()}

    from calendar_repos import get_index_tdx_status_map

    # 四个指数取「共同的最新数据日」，避免某个指数当日数据未到时被别的指数带出假状态
    _lasts = [
        _d for _d in (
            repo.get_last_index_trade_date(code, dates[-1])
            for code, _ in CONSENSUS_INDEX_CODES
        ) if _d
    ]
    _last_real = min(_lasts) if _lasts else ''
    kept = [d for d in dates if not _last_real or d <= _last_real]
    if not kept:
        return {}

    lookback = repo.get_index_trade_dates_before(
        DEFAULT_INDEX_CODE, kept[0], DIVIDEND_LOOKBACK_DAYS)
    seq = list(lookback) + kept

    # 四个指数的完整状态（「日X周Y」）一次取全：主涨/主跌要判「日或周」，
    # 转折要判平均股价的日与周，都复用同一批结果，避免重复查库
    status_maps = {c: get_index_tdx_status_map(c, seq) for c, _ in CONSENSUS_INDEX_CODES}

    def _week_of(code: str, day: str) -> str:
        m = re.search(r'周([红绿蓝])', status_maps[code].get(day, '') or '')
        return m.group(1) if m else ''

    week_maps = {c: {d: _week_of(c, d) for d in seq} for c, _ in CONSENSUS_INDEX_CODES}
    week_by_date = week_maps[DIVIDEND_INDEX_CODE]

    # 平均股价状态：直接用完整状态表（含回溯段），保证跨月的转折判定不会取不到数据。
    # （avg_status 入参保留以兼容既有调用，内容与这里的结果一致）
    avg_status = status_maps[DEFAULT_INDEX_CODE]

    def _avg_status(day: str):
        m = re.search(r'日([红绿蓝])周([红绿蓝])', avg_status.get(day, '') or '')
        return (m.group(1), m.group(2)) if m else ('', '')

    def _runs_of(state_of) -> list:
        """把序列切成「同状态连续段」，返回 [(起始下标, 状态, 长度)]"""
        runs = []
        i = 0
        while i < len(seq):
            s = state_of(seq[i])
            if not s:
                i += 1
                continue
            j = i
            while j + 1 < len(seq) and state_of(seq[j + 1]) == s:
                j += 1
            runs.append((i, s, j - i + 1))
            i = j + 1
        return runs

    # ---- 中证红利转折 ----
    turn_by_date: Dict[str, str] = {}
    confirmed = None
    for start_idx, state, length in _runs_of(lambda d: week_by_date.get(d, '')):
        if length < DIVIDEND_TURN_MIN_DAYS:
            continue
        if confirmed is not None and state != confirmed:
            turn = 'down' if state == '绿' else 'up'
            # 「红利已转 + 大盘背离」同时成立的第一次：段内逐日找，命中即止
            # 背离要求：红利周绿 → 大盘日红或周红；红利周红 → 大盘日绿或周绿
            for _k in range(start_idx, start_idx + length):
                _day = seq[_k]
                _avg_day, _avg_week = _avg_status(_day)
                if state == '绿':
                    _ok = _avg_day == '红' or _avg_week == '红'
                else:
                    _ok = _avg_day == '绿' or _avg_week == '绿'
                if _ok:
                    turn_by_date[_day] = turn
                    break
        confirmed = state

    # ---- 主涨 / 主跌：平均股价周线同色 + 其余三指数「日或周」同色 ----
    _SIDE_CODES = [c for c, _ in CONSENSUS_INDEX_CODES if c != DEFAULT_INDEX_CODE]

    def _consensus(day: str) -> str:
        """主涨 = 平均股价周红 + 创业板指/中证红利/科创50 各自日红或周红；主跌同理取绿"""
        for _side, _token in (('红', 'red'), ('绿', 'green')):
            if week_maps[DEFAULT_INDEX_CODE].get(day, '') != _side:
                continue
            _ok = True
            for _c in _SIDE_CODES:
                m = re.search(r'日([红绿蓝])周([红绿蓝])', status_maps[_c].get(day, '') or '')
                if not m or _side not in (m.group(1), m.group(2)):
                    _ok = False
                    break
            if _ok:
                return _token
        return ''

    market_turn: Dict[str, str] = {}
    # 按「含无共识」的连续段遍历：四指数散开 CONSENSUS_RESET_GAP_DAYS 天以上视为重置基线，
    # 之后再同向就是新信号（避免同一轮行情里短暂散开又被当成一次「第一次」）。
    # 初始基线为空：窗口内第一次出现共识即算变化；若该共识其实在窗口之前就已开始，
    # 标签会落在回溯日（不在目标区间内），不会误标。
    _segs = []
    for _idx, _day in enumerate(seq):
        _st = _consensus(_day)
        if _segs and _segs[-1][1] == _st:
            _segs[-1] = (_segs[-1][0], _st, _segs[-1][2] + 1)
        else:
            _segs.append((_idx, _st, 1))

    c_confirmed = ''
    for c_start, c_state, c_len in _segs:
        if not c_state:
            if c_len >= CONSENSUS_RESET_GAP_DAYS:
                c_confirmed = ''
            continue
        if c_len < DIVIDEND_TURN_MIN_DAYS:
            continue
        if c_state != c_confirmed:
            market_turn[seq[c_start]] = 'bull' if c_state == 'red' else 'bear'
        c_confirmed = c_state

    out = {
        d: {
            'dividend_week': week_by_date.get(d, ''),
            'dividend_turn': turn_by_date.get(d),
            'market_turn': market_turn.get(d),
        }
        for d in kept
    }
    if len(_TURN_CACHE) > 64:
        _TURN_CACHE.clear()
    _TURN_CACHE[_cache_key] = (time.time() + _TURN_CACHE_TTL, out)
    return {d: dict(v) for d, v in out.items()}


def generate_calendar_snapshot(trade_date: str, repo=None) -> Optional[Dict[str, Any]]:
    """
    生成单个交易日的日历快照数据
    返回格式：{
        'up_count': int,
        'down_count': int,
        'total_amount': int (亿),
        'market_change_pct': float,
        'top_sector': str,
        'top_sector_chg': float,
        'is_final': bool,
        'tdx_status': str (如 '日红周蓝'),
        'market_difficulty': {'key','label','desc','tone'}
    }
    """
    if repo is None:
        repo = get_calendar_repo()

    try:
        # 从base_data_daily获取涨跌家数和成交额
        base_doc = repo.get_base_snapshot(trade_date)

        if not base_doc:
            return None

        up_count = base_doc.get('up_count', 0) or 0
        down_count = base_doc.get('down_count', 0) or 0
        total_amount = base_doc.get('total_amount', 0) or 0
        total_amount_yi = int(total_amount / 100000000) if total_amount else 0

        # 从market_daily获取最强板块
        market_doc = repo.get_market_snapshot(trade_date)

        top_sector = None
        top_sector_chg = 0
        tdx_status = ''

        if market_doc:
            new_high = market_doc.get('new_high', {})
            clusters = new_high.get('clusters', [])
            if clusters:
                top_cluster = clusters[0]
                top_sector = top_cluster.get('industry', None)
                top_sector_chg = top_cluster.get('chg_pct') or top_cluster.get('chg') or 0

                # 如果还是0，尝试从sector_daily获取（优先880通达信代码）
                if top_sector_chg == 0 and top_sector:
                    try:
                        sector_doc = repo.get_sector_code(top_sector, tdx_first=True)
                        if sector_doc and sector_doc.get('code'):
                            sec_data = repo.get_sector_chg_pct(sector_doc['code'], trade_date)
                            if sec_data and sec_data.get('chg_pct') is not None:
                                top_sector_chg = sec_data['chg_pct']
                    except Exception:
                        pass

            # 从overview.indices中获取平均股价的tdx_status
            indices = market_doc.get('overview', {}).get('indices', [])
            for idx in indices:
                if idx.get('code') == '880003' and idx.get('tdx_status'):
                    tdx_status = idx['tdx_status']
                    break

        # 从index_daily获取大盘涨跌幅（使用平均股价指数 880003）
        index_doc = repo.get_index_chg_pct('880003', trade_date)

        market_change_pct = index_doc.get('chg_pct', 0) if index_doc else 0

        # 市场难度（P vs MA50/MA200 多空排列），与首页日历 emoji 同源
        try:
            from index_trend import (
                DEFAULT_DIFFICULTY_CODE,
                compact_difficulty,
                get_index_difficulty,
            )

            market_difficulty = compact_difficulty(
                get_index_difficulty(DEFAULT_DIFFICULTY_CODE, trade_date, repo=None)
            )
        except Exception as e:
            logger.warning(f"计算市场难度失败 {trade_date}: {e}")
            market_difficulty = {'key': 'unknown', 'label': '未知', 'desc': '', 'tone': 'unknown'}

        # 周线转折 / 主涨主跌标签：与日历页面同源，写进快照便于归档与回溯
        _turn_fields = {'dividend_week': '', 'dividend_turn': None, 'market_turn': None}
        try:
            _next_day = (_dt.strptime(trade_date, '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
            _wdates = repo.get_index_trade_dates_before(DEFAULT_INDEX_CODE, _next_day, 45)
            _flags = compute_turn_flags(_wdates, repo=repo)
            _turn_fields.update(_flags.get(trade_date) or {})
        except Exception as e:
            logger.warning(f"计算周线转折失败 {trade_date}: {e}")

        # 满分板块：当日启用板块中满足四档 RPS 满分口径的名单（日历角标用，写进快照归档）
        _full_score_sectors: List[str] = []
        try:
            _full_score_sectors = (full_score_sectors_by_dates([trade_date], repo=repo) or {}).get(trade_date, [])
        except Exception as e:
            logger.warning(f"计算满分板块失败 {trade_date}: {e}")

        snapshot = {
            'up_count': up_count,
            'down_count': down_count,
            'total_amount': total_amount_yi,
            'market_change_pct': market_change_pct,
            'top_sector': top_sector,
            'top_sector_chg': top_sector_chg,
            'is_final': base_doc.get('is_final', False),
            'tdx_status': tdx_status,
            'market_difficulty': market_difficulty,
            'full_score_sectors': _full_score_sectors,
            **_turn_fields,
        }

        return snapshot
    except Exception as e:
        logger.error(f"生成日历快照失败 {trade_date}: {e}")
        return None


def save_calendar_snapshot(trade_date: str, snapshot: Dict[str, Any], repo=None):
    """保存日历快照到base_data_daily"""
    if repo is None:
        repo = get_calendar_repo()

    try:
        repo.save_snapshot(trade_date, snapshot)
        logger.info(f"保存日历快照成功: {trade_date}")
    except Exception as e:
        logger.error(f"保存日历快照失败 {trade_date}: {e}")


def generate_month_snapshots(year: int, month: int, repo=None) -> int:
    """生成整月的日历快照，返回成功数量"""
    if repo is None:
        repo = get_calendar_repo()

    import calendar as cal
    days_in_month = cal.monthrange(year, month)[1]
    success_count = 0

    for day in range(1, days_in_month + 1):
        date_str = f"{year}{month:02d}{day:02d}"
        if not is_workday(date_str):
            continue

        if repo.has_snapshot(date_str):
            success_count += 1
            continue

        snapshot = generate_calendar_snapshot(date_str, repo)
        if snapshot:
            save_calendar_snapshot(date_str, snapshot, repo)
            success_count += 1

    return success_count


def clear_calendar_snapshots(year: int, month: int, repo=None) -> int:
    """清理指定月份的日历快照，返回清除数量"""
    if repo is None:
        repo = get_calendar_repo()

    import calendar as cal
    days_in_month = cal.monthrange(year, month)[1]

    # 构建该月所有日期
    dates = []
    for day in range(1, days_in_month + 1):
        dates.append(f"{year}{month:02d}{day:02d}")

    # 清除 calendar_snapshot 字段
    result = repo.clear_snapshots(dates)

    return result.modified_count


def _build_position_info(model: Dict[str, Any]) -> Dict[str, Any]:
    """把「AI 仓位 + 规则 9 复算」压成日历 tooltip 需要的字段。

    输出示例：{'ai': '30-50%', 'effective': '10-30%', 'rule': '10-30%',
               'capped': True, 'note': '上限已封顶（规则 10-30%）'}
    """
    if not isinstance(model, dict):
        return {}

    def _fmt(rng: Any) -> str:
        if not isinstance(rng, dict):
            return ''
        lo, hi = rng.get('min'), rng.get('max')
        if lo is None or hi is None:
            return ''
        return f"{lo}-{hi}%"

    consistency = model.get('position_consistency') or {}
    rule_pos = model.get('rule_position') or {}
    ai_range = consistency.get('ai_range') or {}
    eff_range = consistency.get('effective_range') or {}
    rule_range = consistency.get('rule_range') or rule_pos.get('final') or {}

    ai_text = _fmt(ai_range) or str(model.get('recommended_position_range') or '')
    eff_text = _fmt(eff_range) or ai_text
    rule_text = _fmt(rule_range)

    note = ''
    if consistency.get('capped'):
        note = f'上限已封顶（规则 {rule_text}）' if rule_text else '上限已封顶'
    elif consistency.get('below_rule'):
        delta = consistency.get('delta_tiers')
        note = f'低于规则 {abs(int(delta))} 档' if isinstance(delta, int) and delta else '低于规则档位'
    elif consistency.get('compliant'):
        note = '符合规则 9'

    return {
        'ai': ai_text,
        'effective': eff_text,
        'rule': rule_text,
        'rule_tier': consistency.get('rule_tier') or rule_pos.get('tier_label') or '',
        'capped': bool(consistency.get('capped')),
        'compliance': consistency.get('compliant'),
        'delta_tiers': consistency.get('delta_tiers'),
        'note': note,
    }


def get_calendar_daily_summary(year: int, month: int,
                               index_code: str = DEFAULT_INDEX_CODE,
                               repo=None) -> Dict[str, Any]:
    """
    获取日历每日摘要数据
    优先从快照读取，没有快照则实时计算
    """
    if repo is None:
        repo = get_calendar_repo()

    # 构建日期范围
    month_str = f"{year}{month:02d}"
    start_date = f"{month_str}01"
    if month == 12:
        end_date = f"{year + 1}0101"
    else:
        end_date = f"{year}{month + 1:02d}01"

    # 优先从快照读取
    snapshot_cursor = repo.get_snapshots_range(start_date, end_date)
    snapshot_data = {}
    for doc in snapshot_cursor:
        snapshot_data[doc['date']] = doc.get('calendar_snapshot', {})

    # 查询所有日期的AI分析数据（推荐仓位 + 风险）
    ai_cursor = repo.get_ai_analysis_range(start_date, end_date)
    ai_data = {}
    for doc in ai_cursor:
        ai = doc.get('ai_analysis')
        if ai and ai.get('allocation_and_focus_model'):
            model = ai['allocation_and_focus_model']
            ai_data[doc['trade_date']] = {
                'recommended_position': model.get('recommended_position_range', ''),
                'market_risk_level': model.get('market_risk_level', ''),
                'position_management_commentary': model.get('position_management_commentary', ''),
                'core_target_sectors': model.get('core_target_sectors', []),
                'position_info': _build_position_info(model),
            }

    # 检查哪些日期没有快照
    all_dates_in_month = set()
    import calendar as cal
    days_in_month = cal.monthrange(year, month)[1]
    for day in range(1, days_in_month + 1):
        date_str = f"{year}{month:02d}{day:02d}"
        if is_workday(date_str):
            all_dates_in_month.add(date_str)

    missing_dates = all_dates_in_month - set(snapshot_data.keys())

    # 新高强力板块（行业名）：日历上没有 AI 推荐板块时用它兜底展示
    trading_dates = sorted(d for d in all_dates_in_month if d in snapshot_data or d in missing_dates)
    new_high_sectors_map: Dict[str, list] = {}
    try:
        _nh = repo.get_new_high_industries_bulk(trading_dates)
        if isinstance(_nh, dict):
            new_high_sectors_map = _nh
    except Exception as e:
        logger.warning(f"读取新高强力板块失败: {e}")

    # 对没有快照的日期实时计算
    if missing_dates:
        # 查询base_data_daily
        base_cursor = repo.get_base_daily_bulk(list(missing_dates))
        base_data = {doc['date']: doc for doc in base_cursor}

        # 查询market_daily
        market_cursor = repo.get_market_daily_bulk(list(missing_dates))
        market_data = {doc['trade_date']: doc for doc in market_cursor}

        # 查询index_daily
        index_cursor = repo.get_index_daily_bulk(index_code, list(missing_dates))
        index_data = {}
        difficulty_by_date: Dict[str, Dict[str, str]] = {}
        prev_close = None
        from index_trend import classify_market_difficulty
        for doc in index_cursor:
            trade_date = doc['trade_date']
            close = doc.get('close', 0)
            if 'chg_pct' in doc and doc['chg_pct'] is not None:
                market_change_pct = doc['chg_pct']
            elif prev_close and prev_close > 0:
                market_change_pct = round((close - prev_close) / prev_close * 100, 2)
            else:
                market_change_pct = 0
            index_data[trade_date] = market_change_pct
            difficulty_by_date[trade_date] = classify_market_difficulty(
                close, doc.get('ma50'), doc.get('ma200'))
            prev_close = close

        # 计算缺失日期的数据
        for date_str in missing_dates:
            base = base_data.get(date_str, {})
            market = market_data.get(date_str, {})

            top_sector = None
            top_sector_chg = 0
            new_high = market.get('new_high', {})
            clusters = new_high.get('clusters', [])
            if clusters:
                top_cluster = clusters[0]
                top_sector = top_cluster.get('industry', None)
                top_sector_chg = top_cluster.get('chg_pct') or top_cluster.get('chg') or 0
                if top_sector_chg == 0 and top_sector:
                    try:
                        sector_doc = repo.get_sector_code(top_sector)
                        if sector_doc and sector_doc.get('code'):
                            sec_data = repo.get_sector_chg_pct(sector_doc['code'], date_str)
                            if sec_data and sec_data.get('chg_pct') is not None:
                                top_sector_chg = sec_data['chg_pct']
                    except Exception:
                        pass

            total_amount = base.get('total_amount', 0)
            if total_amount:
                total_amount = round(total_amount / 100000000, 0)

            market_change_pct = index_data.get(date_str, 0)

            # 计算 is_final：当天没有任何汇总数据时（未来日期、未同步日）不必查库，
            # 两次 count 大约各 9ms，一个整月的日历请求能省掉 40+ 次
            if base:
                total_count = repo.count_stock_daily(date_str)
                final_count = repo.count_stock_daily(date_str, is_final=True)
                is_final = (final_count / total_count > 0.95) if total_count > 0 else False
            else:
                is_final = False

            # 获取平均股价的tdx_status
            tdx_status = ''
            indices = market.get('overview', {}).get('indices', [])
            for idx in indices:
                if idx.get('code') == '880003' and idx.get('tdx_status'):
                    tdx_status = idx['tdx_status']
                    break

            snapshot_data[date_str] = {
                'up_count': base.get('up_count', 0),
                'down_count': base.get('down_count', 0),
                'total_amount': int(total_amount) if total_amount else 0,
                'market_change_pct': market_change_pct,
                'top_sector': top_sector,
                'top_sector_chg': top_sector_chg,
                'is_final': is_final,
                'tdx_status': tdx_status,
                'market_difficulty': difficulty_by_date.get(date_str, {}),
            }

    # 构建结果
    result = []
    for day in range(1, days_in_month + 1):
        date_str = f"{year}{month:02d}{day:02d}"
        is_trading = is_workday(date_str)

        if is_trading and date_str in snapshot_data:
            snap = snapshot_data[date_str]
            ai = ai_data.get(date_str, {})
            result.append({
                'date': date_str,
                'day': day,
                'is_trading_day': True,
                'has_data': True,
                'up_count': snap.get('up_count', 0),
                'down_count': snap.get('down_count', 0),
                'total_amount': snap.get('total_amount', 0),
                'market_change_pct': snap.get('market_change_pct', 0),
                'top_sector': snap.get('top_sector'),
                'top_sector_chg': snap.get('top_sector_chg', 0),
                'is_final': snap.get('is_final', False),
                'tdx_status': snap.get('tdx_status', ''),
                'recommended_position': ai.get('recommended_position', ''),
                'market_risk_level': ai.get('market_risk_level', ''),
                'position_management_commentary': ai.get('position_management_commentary', ''),
                'core_target_sectors': ai.get('core_target_sectors', []),
                'position_info': ai.get('position_info') or {},
                'new_high_sectors': new_high_sectors_map.get(date_str, []),
                'full_score_sectors': [],
                'market_difficulty': snap.get('market_difficulty')
                                     or {'key': '', 'label': '', 'desc': '', 'tone': ''},
            })
        else:
            result.append({
                'date': date_str,
                'day': day,
                'is_trading_day': False,
                'has_data': False,
                'up_count': 0,
                'down_count': 0,
                'total_amount': 0,
                'market_change_pct': 0,
                'top_sector': None,
                'top_sector_chg': 0,
                'is_final': False,
                'tdx_status': '',
                'recommended_position': '',
                'market_risk_level': '',
                'position_management_commentary': '',
                'core_target_sectors': [],
                'position_info': {},
                'new_high_sectors': [],
                'full_score_sectors': [],
                'market_difficulty': {'key': '', 'label': '', 'desc': '', 'tone': ''},
            })

    # 月度状态 + 补齐历史快照的「月X」：
    # 1) 月初到月末逐日状态一次性批量算（只查一次库），避免逐日查库；
    # 2) 历史 market_daily 里的 tdx_status 只有「日X周X」，这里就地补上「月X」，
    #    已带「月」的（新算的）保持原样，不覆盖；
    # 3) 月状态以当月最后一个有数据的交易日为准：当月未走完即最新一天，
    #    已过去的月即该月最后一个交易日。刻意不依赖 has_data，
    #    因为实时补算路径会给未来工作日也塞进全零快照。
    month_status = ''
    month_status_date = ''
    try:
        import calendar as _cal
        month_end = f"{year}{month:02d}{_cal.monthrange(year, month)[1]:02d}"

        _last_bar = repo.get_last_index_trade_date(DEFAULT_INDEX_CODE, month_end)
        if _last_bar and _last_bar >= start_date:
            month_status_date = _last_bar

        # 需要月线状态的日期：所有带 tdx_status 但缺「月」的日子 + 月状态基准日
        _need_dates = [r['date'] for r in result
                       if r.get('tdx_status') and '月' not in r['tdx_status']]
        if month_status_date and month_status_date not in _need_dates:
            _need_dates.append(month_status_date)

        if _need_dates:
            from calendar_repos import get_index_tdx_status_map
            _status_map = get_index_tdx_status_map(DEFAULT_INDEX_CODE, _need_dates)

            for _row in result:
                _text = _row.get('tdx_status') or ''
                if _text and '月' not in _text:
                    _m = re.search(r'月([红绿蓝])', _status_map.get(_row['date'], ''))
                    if _m:
                        _row['tdx_status'] = f'{_text}月{_m.group(1)}'

            _mm = re.search(r'月([红绿蓝])', _status_map.get(month_status_date, ''))
            if _mm:
                month_status = _mm.group(1)
            else:
                month_status_date = ''
    except Exception as e:
        logger.warning(f'计算月度状态失败 {year}-{month:02d}: {e}')

    # 市场难度：以「月度状态基准日」（当月最后一个有数据的交易日）的
    # P / MA50 / MA200 多空排列为准，规则见 services/index_trend.py。
    # 与上面的 emoji 用同一个基准指数 + 同一个基准日，保证两者描述同一天。
    market_difficulty = {}
    try:
        from index_trend import get_index_difficulty
        if month_status_date:
            market_difficulty = get_index_difficulty(DEFAULT_INDEX_CODE, month_status_date)
    except Exception as e:
        logger.warning(f'计算市场难度失败 {year}-{month:02d}: {e}')

    # 中证红利周线转折 + 主涨/主跌标签（口径见 compute_turn_flags）。
    # 快照里已有则直接用快照（快照是归档口径，页面与 AI 总结共用），
    # 只有本月存在「快照缺这两个字段」的日期时才实时补算（补算整月以保证分段正确）。
    _month_trading_dates = [r['date'] for r in result if r.get('is_trading_day')]
    _need_compute = any(
        not (('dividend_turn' in (snapshot_data.get(_d) or {}))
             and ('market_turn' in (snapshot_data.get(_d) or {})))
        for _d in _month_trading_dates
    )
    _flags = {}
    if _need_compute:
        try:
            _avg_by_date = {r['date']: (r.get('tdx_status') or '') for r in result}
            _flags = compute_turn_flags(
                _month_trading_dates,
                avg_status=_avg_by_date,
                repo=repo,
            )
        except Exception as e:
            logger.warning(f'计算周线转折/主涨主跌失败 {year}-{month:02d}: {e}')

    for _row in result:
        if not _row.get('is_trading_day'):
            _row['dividend_week'] = ''
            _row['dividend_turn'] = None
            _row['market_turn'] = None
            _row['full_score_sectors'] = []
            continue
        _f = _flags.get(_row['date']) or {}
        _snap = snapshot_data.get(_row['date']) or {}
        _row['dividend_week'] = _snap.get('dividend_week', _f.get('dividend_week', ''))
        _row['dividend_turn'] = _snap.get('dividend_turn', _f.get('dividend_turn'))
        _row['market_turn'] = _snap.get('market_turn', _f.get('market_turn'))

    # 满分板块（日历角标）：快照已有则直接用；本月有交易日快照缺该字段时整月补算一次
    _need_fs = any(
        'full_score_sectors' not in (snapshot_data.get(_d) or {})
        for _d in _month_trading_dates
    )
    _fs_map: Dict[str, List[str]] = {}
    if _need_fs:
        try:
            _fs_map = full_score_sectors_by_dates(_month_trading_dates, repo=repo)
        except Exception as e:
            logger.warning(f'计算满分板块失败 {year}-{month:02d}: {e}')
    for _row in result:
        if not _row.get('is_trading_day'):
            continue
        _snap = snapshot_data.get(_row['date']) or {}
        _row['full_score_sectors'] = _snap.get(
            'full_score_sectors', _fs_map.get(_row['date'], [])
        ) or []

    # 策略推荐（实时计算，不存快照；口径见 strategy_service）
    _matched_map: Dict[str, list] = {}
    try:
        from calendar_repos import match_strategies_for_dates
        _matched_map = match_strategies_for_dates(_month_trading_dates)
    except Exception as e:
        logger.warning(f'计算策略推荐失败 {year}-{month:02d}: {e}')
    for _row in result:
        if not _row.get('is_trading_day'):
            _row['matched_strategies'] = []
            continue
        _row['matched_strategies'] = _matched_map.get(_row['date'], []) or []

    return {
        'success': True,
        'data': result,
        'year': year,
        'month': month,
        'index_code': index_code,
        'month_status': month_status,
        'month_status_date': month_status_date,
        'market_difficulty': market_difficulty,
    }


# ========== 周/月分组 ==========

def _get_month_weeks(year: int, month: int) -> dict:
    """
    获取月份的周分组。规则：周的最后一个交易日在哪个月，这一周就归哪个月。
    跨月的周只在最后交易日所在的月份显示，不重复。
    返回 {week_index: [当月内的date_str, ...], ...}
    """
    import calendar as cal

    days_in_month = cal.monthrange(year, month)[1]

    # 收集覆盖范围内的所有工作日（从1号所在周一到月末最后交易日所在周五）
    first_day = _dt(year, month, 1)
    first_monday = first_day - timedelta(days=first_day.isoweekday() - 1)
    last_day = _dt(year, month, days_in_month)
    wd = last_day.isoweekday()
    if wd <= 4:
        cover_end = last_day + timedelta(days=5 - wd)
    elif wd == 5:
        cover_end = last_day
    else:
        cover_end = last_day - timedelta(days=wd - 5)

    def _collect_range(start, end):
        result = []
        d = start
        while d <= end:
            ds = d.strftime('%Y%m%d')
            if d.isoweekday() <= 5 and is_workday(ds):
                result.append(ds)
            d += timedelta(days=1)
        return result

    all_in_range = _collect_range(first_monday, cover_end)

    # 按周一分组
    def _week_key(date_str):
        d = _dt.strptime(date_str, '%Y%m%d')
        monday = d - timedelta(days=d.isoweekday() - 1)
        return monday.strftime('%Y%m%d')

    weeks_raw = defaultdict(list)
    for ds in all_in_range:
        weeks_raw[_week_key(ds)].append(ds)

    # 只保留最后一个交易日在当月的周，展示完整一周（含跨月日期）
    month_prefix = f"{year}{month:02d}"
    result = OrderedDict()
    idx = 0
    for mk in sorted(weeks_raw.keys()):
        week_days = weeks_raw[mk]
        last_trading = week_days[-1]
        if not last_trading.startswith(month_prefix):
            continue  # 最后交易日在其他月，跳过
        idx += 1
        result[idx] = week_days

    return result


# ========== AI 输入构建 ==========

_WEEKDAY_CN = ['星期一', '星期二', '星期三', '星期四', '星期五', '星期六', '星期日']


def _format_date_label(date_str: str) -> str:
    """将 YYYYMMDD 格式化为 'YYYY-MM-DD(星期X)'，解析失败时回退为原格式"""
    try:
        dt = _dt.strptime(date_str, '%Y%m%d')
        return f"{date_str[:4]}-{date_str[4:6]}-{date_str[6:]}({_WEEKDAY_CN[dt.weekday()]})"
    except (ValueError, TypeError):
        return date_str


def _build_sector_momentum_bubble(trade_date: str, include_chg_20d: bool = False, limit: int = None) -> str:
    """构建板块四维动量气泡图数据（参考日分析数据格式）
    
    Args:
        trade_date: 交易日期 YYYYMMDD
        include_chg_20d: 是否包含20日涨幅（月度总结使用）
    
    Returns:
        格式化的板块四维动量气泡图文本
    """
    try:
        repo = get_calendar_repo()
        
        # 获取RPS20>85的强势板块
        high_rps_sectors = repo.get_sector_momentum_bubble(trade_date)
        
        if not high_rps_sectors:
            return ""
        
        # 获取板块名称映射
        code_to_name = {}
        for s in repo.list_enabled_sectors():
            code_to_name[s['code']] = s['name']
        
        # 构建气泡图文本
        parts = []
        parts.append("【板块四维动量气泡图】（RPS20>85 的强势板块，按RPS20降序）")
        
        if include_chg_20d:
            parts.append("  五维指标: RPS20(中期动量) RPS10(短期动量) 当日涨幅 5日涨幅 20日涨幅")
        else:
            parts.append("  四维指标: RPS20(中期动量) RPS10(短期动量) 当日涨幅 5日涨幅")
        
        total_sectors = len(high_rps_sectors)
        if limit:
            high_rps_sectors = high_rps_sectors[:limit]
            parts.append(f"  共 {total_sectors} 个板块，展示前 {len(high_rps_sectors)} 个:")
        else:
            parts.append(f"  共 {total_sectors} 个板块:")
        
        for s in high_rps_sectors:
            name = code_to_name.get(s['stock_code'], s['stock_code'])
            rps20 = s.get('rps_20', 0) or 0
            rps10 = s.get('rps_10', 0) or 0
            chg = s.get('chg_pct', 0) or 0
            chg5 = s.get('chg_5d', 0) or 0
            
            if include_chg_20d:
                chg20 = s.get('chg_20d', 0) or 0
                parts.append(f"    {name}: RPS20={rps20:.1f}, RPS10={rps10:.1f}, 涨幅={chg:+.1f}%, 5日={chg5:+.1f}%, 20日={chg20:+.1f}%")
            else:
                parts.append(f"    {name}: RPS20={rps20:.1f}, RPS10={rps10:.1f}, 涨幅={chg:+.1f}%, 5日={chg5:+.1f}%")
        
        return '\n'.join(parts)
    except Exception as e:
        logger.warning(f"构建板块四维动量气泡图失败: {e}")
        return ""


def _clip_sentence(text: str, limit: int = 120) -> str:
    """取首句作为摘要（用于压缩日诊断/集群评估长文，控制周/月总结输入体量）"""
    s = (text or '').replace('**', '').replace('\n', ' ').strip()
    if not s:
        return '无'
    for sep in ('。', '；', '！', '？'):
        idx = s.find(sep)
        if 0 < idx < limit:
            return s[:idx + 1]
    if len(s) <= limit:
        return s
    return s[:limit] + '…'


def _shift_date(date_str: str, days: int) -> str:
    """日期字符串平移（YYYYMMDD），失败时原样返回"""
    try:
        return (_dt.strptime(date_str, '%Y%m%d') + timedelta(days=days)).strftime('%Y%m%d')
    except Exception:
        return date_str


def _difficulty_label(doc: dict) -> str:
    """从 base_data_daily 文档里取日历快照记录的市场难度标签"""
    snap = (doc or {}).get('calendar_snapshot') or {}
    if not isinstance(snap, dict):
        return ''
    diff = snap.get('market_difficulty') or {}
    if not isinstance(diff, dict):
        return ''
    return diff.get('label') or ''


def _bubble_for_last_day(days: list, include_chg_20d: bool = False, limit: int = None) -> str:
    """取「最后一个有板块数据的交易日」的气泡图。

    week_days 由 `_get_month_weeks` 生成，末尾可能含尚未到来的周五（无数据），
    因此从后往前找第一条非空结果，避免气泡图整段消失。
    """
    for day in sorted(days or [], reverse=True):
        text = _build_sector_momentum_bubble(day, include_chg_20d=include_chg_20d, limit=limit)
        if text:
            return text
    return ''


def _build_span_anchors(dates: list, label: str = '本周', repo=None) -> str:
    """构建区间定量锚点：广度/情绪/涨跌停/成交额/难度 的起点→终点

    让模型能写出「站上50日线 8.1%→12.4%」这类可核验的句子，而不是模糊表述。
    """
    if not dates:
        return ''
    if repo is None:
        repo = get_calendar_repo()
    start, end = dates[0], dates[-1]
    try:
        series = repo.get_base_metrics_between(_shift_date(start, -40), end)
    except Exception as e:
        logger.warning(f"[Calendar] 定量锚点读取失败: {e}")
        return ''
    if not series:
        return ''
    span_rows = [d for d in series if start <= (d.get('date') or '') <= end]
    if not span_rows:
        return ''

    def _pair(field):
        vals = [r.get(field) for r in span_rows if r.get(field) is not None]
        if not vals:
            return None
        return vals[0], vals[-1]

    parts = []
    pair = _pair('bti')
    if pair:
        parts.append(f"BTI广度 {pair[0]:.1f}→{pair[1]:.1f}（{pair[1] - pair[0]:+.1f}）")
    for field, title in (('ma20_pct', '站上20日线'), ('ma50_pct', '站上50日线')):
        pair = _pair(field)
        if pair:
            parts.append(f"{title} {pair[0]:.1f}%→{pair[1]:.1f}%（{pair[1] - pair[0]:+.1f}pct）")

    # 涨跌家数用「日均」：跨日累加会把 5 个交易日的家数加在一起（5000+ 只股票 × 5 天 ≈ 2.5 万），
    # 读起来像全市场有 2.5 万只股票，容易误读。日均才与「每天 5000 只在交易」同一量纲。
    n_days = len(span_rows)

    def _half_up(value: float) -> int:
        """四舍五入（避免 Python 银行家舍入把 398.5 变成 398，读者会觉得数字对不上）"""
        return int(math.floor(value + 0.5))

    up_avg = _half_up(sum(int(r.get('up_count') or 0) for r in span_rows) / n_days)
    down_avg = _half_up(sum(int(r.get('down_count') or 0) for r in span_rows) / n_days)
    if up_avg or down_avg:
        parts.append(f"涨跌家数 日均 上涨{up_avg}/下跌{down_avg}（{n_days}个交易日）")

    try:
        limits = repo.count_limit_moves_by_date([d.get('date') for d in span_rows if d.get('date')])
    except Exception as e:
        logger.warning(f"[Calendar] 涨跌停统计失败: {e}")
        limits = {}
    if limits:
        lu = _half_up(sum(v.get('limit_up', 0) for v in limits.values()) / n_days)
        ld = _half_up(sum(v.get('limit_down', 0) for v in limits.values()) / n_days)
        parts.append(f"涨停/跌停 日均 {lu}/{ld}")

    amounts = [float(r.get('total_amount') or 0) for r in span_rows if (r.get('total_amount') or 0) > 0]
    if amounts:
        avg_amt = sum(amounts) / len(amounts) / 1e8
        hist = [float(r.get('total_amount') or 0) for r in series if (r.get('total_amount') or 0) > 0]
        if hist:
            tail = hist[-20:]
            ma20 = sum(tail) / len(tail) / 1e8
            parts.append(f"日均成交额 {avg_amt:.0f}亿（MA20 {ma20:.0f}亿，{avg_amt / ma20:.2f}×）")
        else:
            parts.append(f"日均成交额 {avg_amt:.0f}亿")

    d_first = next((_difficulty_label(r) for r in span_rows if _difficulty_label(r)), '')
    d_last = next((_difficulty_label(r) for r in reversed(span_rows) if _difficulty_label(r)), '')
    if d_first or d_last:
        parts.append(f"市场难度 {d_first or '-'}→{d_last or '-'}")

    if not parts:
        return ''
    return f"【{label}定量锚点】" + "｜".join(parts)


def _build_rps_weekly_summary(week_days: list, repo, code_to_name: dict,
                              max_sectors: int = 30) -> str:
    """把逐日三张 RPS>85 榜单压缩成「板块 × 周内变化」摘要（替代逐日原始榜单）"""
    if not week_days:
        return ''
    try:
        rows = repo.get_strong_sectors_range(week_days)
    except Exception as e:
        logger.warning(f"[Calendar] RPS 强势板块读取失败: {e}")
        return ''
    if not rows:
        return "【RPS 强势板块周内变化】本周无板块进入 RPS>85"

    codes = sorted({r['stock_code'] for r in rows})
    listed_days = {}
    for r in rows:
        listed_days.setdefault(r['stock_code'], set()).add(r['trade_date'])

    series = {}
    try:
        for doc in repo.get_sector_chg_bulk(codes, week_days):
            series.setdefault(doc['stock_code'], {})[doc['trade_date']] = {
                'rps_10': doc.get('rps_10') or 0,
                'rps_20': doc.get('rps_20') or 0,
                'rps_50': doc.get('rps_50') or 0,
                'chg': doc.get('chg_pct') or 0,
            }
    except Exception as e:
        logger.warning(f"[Calendar] 板块行情读取失败: {e}")

    entries = []
    for code in codes:
        days_map = series.get(code) or {}
        ordered = [days_map[d] for d in week_days if d in days_map]
        if not ordered:
            continue
        parts = []
        for key, title in (('rps_10', 'RPS10'), ('rps_20', 'RPS20'), ('rps_50', 'RPS50')):
            vals = [d[key] for d in ordered if d[key]]
            if not vals or max(vals) <= 85:
                continue
            parts.append(f"{title} {vals[0]:.0f}→{vals[-1]:.0f}（最高{max(vals):.0f}）")
        if not parts:
            continue
        week_chg = sum(d['chg'] for d in ordered)
        n_listed = len(listed_days.get(code, ()))
        line = (f"  {code_to_name.get(code, code)}: " + "｜".join(parts)
                + f"｜周涨{week_chg:+.1f}%｜{n_listed}/{len(week_days)}天在榜")
        last_rps20 = ordered[-1]['rps_20'] or 0
        entries.append((last_rps20, week_chg, line))

    if not entries:
        return "【RPS 强势板块周内变化】本周无板块进入 RPS>85"
    entries.sort(key=lambda x: (-x[0], -x[1]))
    shown = entries[:max_sectors]
    lines = [
        f"【RPS 强势板块周内变化】（本周曾进入 RPS10/20/50≥85 的板块，共 {len(entries)} 个，按周末 RPS20 降序）",
        "  （RPS 为排名分位，非资金流；周涨为本周交易日涨跌幅累加；在榜=该日任一 RPS>85）",
    ]
    lines.extend(line for _, _, line in shown)
    if len(entries) > len(shown):
        lines.append(f"  ……另有 {len(entries) - len(shown)} 个板块未列出")
    return '\n'.join(lines)


def _build_weekly_input_text(week_days: list, ai_docs: dict,
                             new_high_docs: dict = None, lps_docs: dict = None) -> str:
    """构建发送给 DeepSeek 的周总结输入文本

    结构（W-B 瘦身版）：指数涨跌幅 → 定量锚点 → RPS 周内变化 → 每日概要 → 月末气泡图 Top10
    """
    if new_high_docs is None:
        new_high_docs = {}
    if lps_docs is None:
        lps_docs = {}

    repo = get_calendar_repo()
    sector_name_to_code = {}
    code_to_name_direct = {}
    for s in repo.list_enabled_sectors():
        sector_name_to_code[s['name']] = s['code']
        code_to_name_direct[s['code']] = s['name']

    # 收集需要查涨跌幅的板块名（AI 核心板块 + 新高集群 + 低位板块）
    all_sector_names = set()
    for date_str in week_days:
        ai = ai_docs.get(date_str)
        if ai:
            alloc = ai.get('allocation_and_focus_model', {})
            for name in alloc.get('core_target_sectors', []):
                all_sector_names.add(name)
        nh = new_high_docs.get(date_str, {})
        for c in nh.get('clusters', []):
            if c.get('industry'):
                all_sector_names.add(c['industry'])
        for s in lps_docs.get(date_str, []):
            if s.get('name'):
                all_sector_names.add(s['name'])

    # 获取周涨跌幅（上周收盘 → 本周最后交易日收盘）
    index_line = ''
    if len(week_days) >= 2:
        first_day = week_days[0]
        last_day = week_days[-1]
        prev_day = repo.get_prev_index_trade_date(first_day) or first_day
        prev_docs = repo.get_index_close_by_date(prev_day)
        last_docs = repo.get_index_close_by_date(last_day)
        first_map = {d['stock_code']: d.get('close', 0) for d in prev_docs}
        last_map = {d['stock_code']: d.get('close', 0) for d in last_docs}

        try:
            idx_names = repo.list_all_index_names()
        except Exception:
            idx_names = {}
            for b in repo.list_enabled_indices():
                idx_names[b['code']] = b['name']

        idx_parts = []
        for code in last_map:
            f = first_map.get(code, 0)
            l = last_map.get(code, 0)
            if f and l:
                chg = round((l / f - 1) * 100, 2)
                name = idx_names.get(code, code)
                idx_parts.append(f"{name}{chg:+.2f}%")
        if idx_parts:
            date_range = f"{first_day[:4]}-{first_day[4:6]}-{first_day[6:]}~{last_day[:4]}-{last_day[4:6]}-{last_day[6:]}"
            index_line = f"【本周大盘指数涨跌幅({date_range})】"

            # 从 market_daily 获取最后一个交易日的指数状态（不实时计算）
            market_doc = repo.get_index_status_by_date(last_day)
            status_map = {}
            if market_doc and market_doc.get('overview', {}).get('indices'):
                for idx in market_doc['overview']['indices']:
                    if idx.get('code') and idx.get('tdx_status'):
                        status_map[idx['code']] = idx['tdx_status']
            idx_parts_ordered = []
            for code in last_map:
                f = first_map.get(code, 0)
                l = last_map.get(code, 0)
                if f and l:
                    idx_parts_ordered.append(round((l / f - 1) * 100, 2))
            for i, code in enumerate(last_map):
                name = idx_names.get(code, code)
                status = status_map.get(code, '')
                status_info = f" ｜ {status}" if status else ''
                if i < len(idx_parts_ordered):
                    index_line += f"\n  {name}: {idx_parts_ordered[i]:+.2f}%{status_info}；"
            index_line += "\n  状态说明[日X周X月X]: 日为日线，周为周线，月为月线；红色=不能卖(可观望/能买) 绿色=不能买(可观望/能卖) 蓝色=可观望/能买/能卖。日/周是仓位定档主轴，月线是中期趋势底色，仓位建议重点参考该指标。"

    # 板块区间涨跌幅（AI 核心板块的当日表现）
    sector_chg_map = {}
    if all_sector_names:
        codes = [sector_name_to_code[n] for n in all_sector_names if n in sector_name_to_code]
        if codes:
            for doc in repo.get_sector_chg_bulk(codes, week_days):
                name = code_to_name_direct.get(doc['stock_code'], doc['stock_code'])
                sector_chg_map[(name, doc['trade_date'])] = doc.get('chg_pct', 0) or 0

    parts = []
    if index_line:
        parts.append(index_line)
        parts.append("")

    anchors = _build_span_anchors(week_days, label='本周', repo=repo)
    if anchors:
        parts.append(anchors)
        parts.append("")

    rps_summary = _build_rps_weekly_summary(week_days, repo, code_to_name_direct)
    if rps_summary:
        parts.append(rps_summary)
        parts.append("")

    parts.append("【每日概要】（诊断与集群评估已压缩为首句，仅作背景）")
    for date_str in week_days:
        ai = ai_docs.get(date_str)
        if not ai:
            continue
        formatted = _format_date_label(date_str)
        parts.append(f"【{formatted}】")
        parts.append(f"市场阶段诊断: {_clip_sentence(ai.get('market_phase_diagnosis'), 120)}")
        parts.append(f"行业集群评估: {_clip_sentence(ai.get('industry_cluster_evaluation'), 120)}")
        advices = ai.get('execution_strategy_advice', [])
        if advices:
            parts.append(f"执行策略建议: {'; '.join(str(a) for a in advices)[:200]}")
        alloc = ai.get('allocation_and_focus_model', {})
        if alloc:
            core_sectors = alloc.get('core_target_sectors', [])
            if core_sectors:
                nh = new_high_docs.get(date_str, {})
                clusters = nh.get('clusters', [])
                cluster_map = {c['industry']: c for c in clusters if c.get('industry')}
                lps = lps_docs.get(date_str, [])
                lps_map = {s['name']: s for s in lps if s.get('name')}
                sector_details = []
                for s in core_sectors:
                    chg = sector_chg_map.get((s, date_str), 0)
                    c = cluster_map.get(s)
                    lps_item = lps_map.get(s)
                    nh250 = c.get('count', 0) if c else 0
                    nh20 = lps_item.get('count', 0) if lps_item else 0
                    detail = f"{s}(涨{chg:+.1f}%)"
                    if nh250:
                        detail += f",250日新高{nh250}只"
                    if nh20:
                        detail += f",20日新高{nh20}只"
                    sector_details.append(detail)
                parts.append(f"核心板块: {'; '.join(sector_details)}")
        parts.append("")

    # 板块四维动量气泡图（只保留最后交易日 Top10，避免与 RPS 摘要重复）
    bubble_text = _bubble_for_last_day(week_days, include_chg_20d=False, limit=10)
    if bubble_text:
        parts.append(bubble_text)
        parts.append("")

    return '\n'.join(parts)


def _build_weekly_metrics_table(week_docs: list, repo=None) -> str:
    """构建「周度关键指标表」（月度总结输入用，让月报能做周对周对比）"""
    if not week_docs:
        return ''
    if repo is None:
        repo = get_calendar_repo()
    lines = [
        "【周度关键指标表】（每周一行；广度/成交额取周内均值，涨跌停取周内合计，难度取周末值）",
        "  周次 | 区间 | BTI均 | 站上20日线均 | 站上50日线均 | 涨停/跌停(周合计) | 日均成交额 | 周末难度",
    ]
    rows = 0
    for doc in week_docs:
        dates = [d for d in (doc.get('dates') or []) if d]
        if not dates:
            continue
        wk = doc.get('week_index', '?')
        try:
            metrics = repo.get_base_metrics_between(dates[0], dates[-1])
        except Exception:
            metrics = []
        span = [m for m in metrics if dates[0] <= (m.get('date') or '') <= dates[-1]]
        bti_vals = [m.get('bti') for m in span if m.get('bti') is not None]
        ma20_vals = [m.get('ma20_pct') for m in span if m.get('ma20_pct') is not None]
        ma50_vals = [m.get('ma50_pct') for m in span if m.get('ma50_pct') is not None]
        amt_vals = [float(m.get('total_amount') or 0) for m in span if (m.get('total_amount') or 0) > 0]
        try:
            limits = repo.count_limit_moves_by_date(dates)
        except Exception:
            limits = {}
        lu = sum(v.get('limit_up', 0) for v in limits.values())
        ld = sum(v.get('limit_down', 0) for v in limits.values())
        diff = next((_difficulty_label(r) for r in reversed(span) if _difficulty_label(r)), '') if span else ''
        date_range = f"{dates[0][4:6]}-{dates[0][6:]}~{dates[-1][4:6]}-{dates[-1][6:]}"
        cells = [
            f"第{wk}周",
            date_range,
            f"{sum(bti_vals) / len(bti_vals):.1f}" if bti_vals else '-',
            f"{sum(ma20_vals) / len(ma20_vals):.1f}%" if ma20_vals else '-',
            f"{sum(ma50_vals) / len(ma50_vals):.1f}%" if ma50_vals else '-',
            f"{lu}/{ld}" if limits else '-',
            f"{sum(amt_vals) / len(amt_vals) / 1e8:.0f}亿" if amt_vals else '-',
            diff or '-',
        ]
        lines.append("  " + " | ".join(cells))
        rows += 1
    return '\n'.join(lines) if rows else ''


def _build_monthly_input_text(month_dates: list, week_docs: list, index_line: str = '',
                              repo=None) -> str:
    """构建月度总结输入：指数涨跌幅 + 本月定量锚点 + 周度关键指标表 + 各周总结 + 月末气泡图 Top10"""
    if repo is None:
        repo = get_calendar_repo()
    parts = []
    if index_line:
        parts.append(index_line)
        parts.append("")

    anchors = _build_span_anchors(month_dates, label='本月', repo=repo)
    if anchors:
        parts.append(anchors)
        parts.append("")

    metrics_table = _build_weekly_metrics_table(week_docs, repo=repo)
    if metrics_table:
        parts.append(metrics_table)
        parts.append("")

    for doc in week_docs or []:
        wk = doc.get('week_index', '?')
        dates = doc.get('dates') or []
        date_range = f"{dates[0][:4]}-{dates[0][4:6]}-{dates[0][6:]}" if dates else ''
        date_range_end = f"{dates[-1][:4]}-{dates[-1][4:6]}-{dates[-1][6:]}" if dates else ''
        parts.append(f"【第{wk}周 ({date_range} ~ {date_range_end})】")
        parts.append((doc.get('summary') or '').replace('**', ''))
        parts.append("")

    if month_dates:
        bubble_text = _bubble_for_last_day(month_dates, include_chg_20d=True, limit=10)
        if bubble_text:
            parts.append(bubble_text)
            parts.append("")

    return '\n'.join(parts)


# ========== 后台任务 ==========

def _run_fill_ai_task(task_id: str, year: int, month: int):
    """执行AI分析补全任务"""
    import time
    from calendar_repos import get_task_manager
    tm = get_task_manager()
    
    try:
        repo = get_calendar_repo()

        # 获取该月所有交易日
        all_dates = repo.get_stock_trade_dates()
        month_dates = [d for d in all_dates if d.startswith(f"{year}{month:02d}")]
        
        if not month_dates:
            tm.fail_task(task_id, f"{year}年{month}月无交易数据")
            return
        
        # 筛选缺少AI分析的日期
        missing_dates = []
        for date_str in month_dates:
            doc = repo.get_market_ai_analysis(date_str)
            if not doc or not doc.get('ai_analysis'):
                missing_dates.append(date_str)
        
        if not missing_dates:
            tm.complete_task(task_id, f"所有日期已有AI分析数据")
            return
        
        total = len(missing_dates)
        success_count = 0
        fail_count = 0
        
        # 开始步骤
        tm.start_step(task_id, 0)
        
        for i, date_str in enumerate(missing_dates):
            if tm.is_cancelled(task_id):
                break
            try:
                tm.update_task_progress(
                    task_id,
                    current_stock_name=f"补全 {date_str}...",
                    completed_count=i,
                    total_count=total,
                )
                
                # 预计算 market_daily 数据
                from calendar_repos import precompute_market_daily
                precompute_market_daily(date_str)
                
                # 从 market_daily 读取数据
                cached = repo.get_market_full(date_str)
                if not cached:
                    logger.warning(f"补全 {date_str}: 无 market_daily 数据")
                    fail_count += 1
                    continue
                
                # 调用 DeepSeek 分析
                from calendar_repos import call_deepseek
                market_data = {
                    'trade_date': date_str,
                    'overview': cached.get('overview', {}),
                    'new_high': cached.get('new_high', {}),
                    'low_position_sectors': cached.get('low_position_sectors', []),
                    'active_sectors': cached.get('active_sectors', []),
                }
                
                ai_result = call_deepseek(date_str, market_data)
                
                success_count += 1
                time.sleep(1)
            except Exception as e:
                logger.warning(f"补全 {date_str} AI分析失败: {e}")
                fail_count += 1
        
        tm.complete_step(task_id, 0, f"AI分析补全完成: 成功{success_count}天, 失败{fail_count}天")
        tm.complete_task(task_id, f"补全完成: 成功{success_count}天, 失败{fail_count}天")
        
    except Exception as e:
        logger.error(f"AI分析补全任务失败: {e}")
        tm.fail_task(task_id, str(e)[:200])