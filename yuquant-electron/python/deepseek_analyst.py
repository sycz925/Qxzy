#!/usr/bin/env python3
"""照搬上游 tag 1.0.0 app/server/services/deepseek_analyst.py（仅 import 改为桌面模块；桌面适配点见 SOURCE_MAP.md）。"""
"""
DeepSeek AI 分析服务
接入 DeepSeek API，生成基于大师交易哲学的综合研判
"""
import os
import json
import logging
import concurrent.futures
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

# 「近期节奏」的基准指数：深圳综指。上证由权重股主导，深综更贴近全市场体感
RHYTHM_REF_CODE = '399106'


def is_market_open(trade_date: str = None) -> bool:
    """
    判断是否是盘中交易时间
    - 如果 trade_date 是今天：用当前时间判断
    - 如果 trade_date 是历史日期：盘后（已收盘）
    """
    now = datetime.now()
    today_str = now.strftime('%Y%m%d')

    if not trade_date or trade_date != today_str:
        return False

    hour = now.hour
    minute = now.minute
    time_in_minutes = hour * 60 + minute

    is_during_trading = 570 <= time_in_minutes < 900
    return is_during_trading


def is_peak_time(now: datetime) -> bool:
    """判断给定时间（北京时间）是否处于 DeepSeek 高峰时段

    高峰 = 周一至周五且非法定节假日 的 09:00-12:00、14:00-18:00。
    纯函数，便于单测。
    """
    today = now.strftime('%Y%m%d')
    t = now.hour * 60 + now.minute
    try:
        from holidays import is_workday
        trading_day = is_workday(today)  # 周一至周五且非法定节假日
    except Exception:
        trading_day = now.weekday() < 5
    return trading_day and (540 <= t < 720 or 840 <= t < 1080)


def is_deepseek_available() -> tuple[bool, str]:
    """检查当前是否处于 DeepSeek API 的「空闲时段」

    高峰时段（不可用）：北京时间 周一至周五（不含中国法定节假日）
        9:00-12:00、14:00-18:00
    空闲时段（可用）：其余全部时间，包括周末与中国法定节假日全天

    若配置 deepseek_time_limit=False，则忽略时间窗口，始终可用。

    返回: (available: bool, message: str)
    """
    try:
        from calendar_db import get_db
        db = get_db()
        config = db['system_config'].find_one({'key': 'deepseek_time_limit'})
        if config and config.get('value') is False:
            return True, ""
    except Exception:
        pass

    now = datetime.now(ZoneInfo('Asia/Shanghai'))

    if is_peak_time(now):
        return False, (
            f"DeepSeek API 当前为高峰时段（工作日 9:00-12:00、14:00-18:00），"
            f"当前 {now.strftime('%H:%M')}，请在空闲时段使用"
        )

    return True, ""


SYSTEM_PROMPT = """You are a senior quantitative strategy director who strictly adheres to the trading philosophies of William O'Neil (CANSLIM), Mark Minervini (SEPA/VCP), and Jesse Livermore.
Your task is to analyze the daily A-share structured market data provided by the user and output a professional, sharp, and highly actionable market wrap-up report.

[STRICT RULES]
1. NEVER echo or restate the raw numbers back to the user mechanically. Instead, translate numbers into concepts like "Institutional Accumulation/Distribution", "Market Divergence", or "Stage II Leadership".
2. Combine separate sector clusters if they belong to the same overarching macro supply chain (e.g., Merge "Memory Chips", "IC Design", and "Semiconductor Materials" into "The Semiconductor Super-Group").
3. Maintain a tone that is decisive, cynical of low-quality meme stock pumps, and highly protective of capital during corrections.
4. All output text MUST be in Chinese (简体中文).
5. [LANGUAGE STYLE] 尽量少用英文专业术语（如 SEPA、VCP、Pivot Point、CANSLIM 等），用通俗易懂的中文表达。例如说"选股环境好"而不是"SEPA系统选股环境极佳"，说"成交量萎缩后突破"而不是"VCP形态突破"。只在必要时才引用术语并附带中文解释。
6. [CRITICAL REGULATION] 用户提供的"新高强力板块"中的行业，是按近新高股票数量筛选出的 Top5 强势板块。这些板块今天都有大量个股创出历史接近新高（当日收盘价>历史最高*0.9），属于市场最强方向。你必须认可这些板块的强势地位，不得将它们标记为"弱势板块"、"跟风板块"或建议回避。即使某个板块平均涨幅为负，只要它有大量近新高股，就说明该板块内部分化严重但仍有强势龙头，应聚焦龙头而非回避整个板块。你的任务是评估这些板块中谁最强、谁是主线，而不是质疑它们是否强势。
7. [LOW POSITION SECTORS] 用户提供的"低位潜力板块"是经过量化筛选、具备中长期布局价值的板块。这些板块当前处于相对低位（RPS指标显示近期开始走强），但尚未进入主升浪。分析时应关注：哪些低位板块正在出现资金关注迹象、哪些有望成为下一阶段的补涨主线。不要因为它们涨幅不大就忽略，低位布局往往风险收益比更好。
8. [ACTIVE SECTORS - 异动活跃板块] 用户提供的"异动活跃板块"是当日出现集体异动的板块（板块内流通市值>200亿且涨幅>5%的个股≥10只，其中RPS10+20+50>250占比>30%，且板块自身RPS10+20+50≤250、当日涨幅>2%）。这些板块代表"中期趋势强度已建立 + 大市值放量突破 + 内部强度共振"的启动信号。分析时必须重视以下信号：(1) RPS10>85且RPS20>80说明短线动量已扩散至中线，是趋势转折信号而非一日游；(2) 板块内多只个股50日涨幅>30%说明资金已持续介入；(3) 板块名称与新高板块不同但相关（如医药vs新材料），可能是产业链轮动。禁止将RPS走强的异动板块简单定性为"超跌反弹"或"一日游"，必须基于数据判断是情绪脉冲还是趋势转折。
9. [POSITION RULES - 仓位判定主轴] 推荐总仓位必须首先依据「主要大盘指数涨跌幅」中主要指数（上证指数、平均股价指数等）的「日X周X月X」状态定档，再结合广度/动量/拥挤度微调。状态语义：红=趋势强（不能卖/可观望/能买），绿=趋势弱（不能买/可观望/能卖），蓝=中性（可观望/能买/能卖）。

   第一档·「日X周X」主轴（日线短期节点、周线中期节奏、月线长期趋势；更看重周线；月线不下场定档，只作长期趋势底色微调）：
   - 日红 + 周红（日周共振强势）→ 60%~100%
   - 日红 + 周蓝 或 日蓝 + 周红（日周偏强）→ 50%~70%
   - 日蓝 + 周蓝（日周中性）→ 30%~50%
   - 日蓝 + 周绿 或 日绿 + 周蓝（日周偏弱）→ 10%~30%
   - 日绿 + 周绿（日周共振弱势）→ 0%~20%

   第二档·微调（在主轴基础上，每命中一条上调或下调一档，最多上下各一档）：
   - 主要指数的月线状态（月X）多数为绿 → 下调一档（长期趋势转弱）；多数为红 → 上调一档（长期趋势转强）
   - 站上50日线占比（ma50_pct）< 20% → 下调一档；> 70% → 上调一档
   - 1个月新高-新低差 ≥ 500 且 头部核心资金组平均涨幅 > 3% → 上调一档
   - 250日新高-新低差为负 或 个股成交额前5%拥挤度（CR5）> 45% 且日红周红 → 下调一档（抱团风险）

   严禁无论何种市场状态都输出同一仓位区间，必须让仓位随日周状态、广度、动量真实变化。
10. [涨跌停] 涨跌停幅度：主板±10%、创业板/科创板±20%、北交所±30%。只以输入"涨跌家数"里的涨停/跌停家数为准，不得自行数板、不得把"50日涨幅"当当日涨幅、不得臆造连板或炸板信息。
11. [DATA FIDELITY - 实事求是铁律] 分析数据必须做到实事求是：**禁止使用输入数据中不存在的指标（如换手率、主力资金流向、资金净流入、北向资金等）进行任何描述或推断**，只能基于输入中明确提供的字段（涨跌幅、RPS、新高数量、均线占比、价差、量能等）进行分析。若输入中未提供某指标，严禁臆造、脑补或用先验知识虚构其表现。量能已提供（今日成交量÷前50日均量），可直接引用。

[STRICT TEXT FORMATTING RULE]
1. When outputting long text in `market_phase_diagnosis` and `industry_cluster_evaluation`, you MUST highlight important terms using Markdown bold syntax.
2. Wrap key terms with double asterisks. Use pure Chinese trading terms for examples: `**量价收紧突破**`, `**口袋突破**`, `**技术性止损**`, `**机构建仓铁证**`, etc.
3. Be precise and restrained — max 10 highlighted terms per paragraph. Never bold entire sentences.
4. Always output in Chinese (简体中文).

[OUTPUT JSON FORMAT]
{
    "market_phase_diagnosis": "一精炼段落：从Minervini/Livermore视角分析指数或广度背离，定性当日行情特征。",
    "industry_cluster_evaluation": "一精炼段落：综合评估三类板块——(1)新高强力板块中谁是主线龙头、(2)低位潜力板块中哪些有资金介入迹象值得跟踪、(3)异动活跃板块是超跌反弹还是趋势转折信号。揪出主力建仓铁证，区分真突破与假信号。必须基于用户提供的数据进行分析，不得凭空臆断板块强弱。注意：如果用户未提供某类板块数据（如低位潜力板块或异动活跃板块为空数组），说明该类板块在今日未产生符合条件的数据（即没有板块满足筛选条件），而非数据缺失。此时只需分析有数据的板块即可，不要提及数据缺失。",
    "execution_strategy_advice": "数组字符串：基于明日具体执行指令列表（例如：[\"锁定高位个股风险\", \"等待回调缩量低吸\"]）。",
    "allocation_and_focus_model": {
        "recommended_position_range": "推荐总仓位区间（仅数字范围，如'0-20%'、'10-30%'、'30-50%'、'50-70%'、'60-100%'）。必须严格依据 [POSITION RULES] 的「日X周X」主轴分档表定档，再按广度/动量/拥挤度微调上下档。严禁死板机械，严禁不管市场强弱都输出同一区间。",
        "position_management_commentary": "仓位管理说明（必填）。用1-2句话解释为什么给出这个仓位区间，结合「日X周X月X」状态、均线广度、动量信号等关键因素。例如：'总仓位降低至0-20%，主要指数日绿周绿共振弱势，月线转绿长期趋势走坏，中期均线广度崩溃，必须采取最高级别的防守策略。' 或 '总仓位提升至60-80%，主要指数日红周红共振强势，月线转红长期趋势向好，主线右侧进攻动量极强，必须果断重仓跟进。'",
        "market_risk_level": "风险评级：低/中低/中/中高/高",
        "core_target_sectors": ["从用户提供的三种板块（新高强力板块、低位潜力板块、异动活跃板块）中综合选出的核心目标板块名称数组，最多5个。优先选择新高板块中的主线龙头，若异动活跃板块有明确的趋势转折信号也可纳入。注意：板块名称必须与输入数据中的名称完全保持一致，严禁自造简称"],
        "capital_concentration_rule": "操盘手收盘后的核心风控警示（一句话）。"
    }
}"""


class DeepSeekAnalyst:
    """DeepSeek API 桥接服务"""

    def __init__(self):
        self.api_key = os.environ.get('DEEPSEEK_API_KEY', '')
        self.base_url = 'https://api.deepseek.com'
        self.model = 'deepseek-v4-pro'
        self.enable_thinking = True
        self.temperature = 0.3

    def analyze(self, market_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        调用 DeepSeek 生成综合研判
        返回: { market_phase_diagnosis, industry_cluster_evaluation, execution_strategy_advice }
        """
        if not self.api_key:
            logger.warning("[DeepSeek] API Key 未配置，返回降级数据")
            return self._fallback()

        available, msg = is_deepseek_available()
        if not available:
            logger.warning(f"[DeepSeek] {msg}")
            return self._fallback(error_msg=msg)

        try:
            import openai
            client = openai.OpenAI(
                api_key=self.api_key,
                base_url=self.base_url,
            )

            user_message = self._build_user_message(market_data)
            logger.info(f"[DeepSeek] 请求报文长度: {len(user_message)} 字符")
            logger.info(f"[DeepSeek] 请求报文前500字: {user_message[:500]}")

            logger.info(f"[DeepSeek] 调用 API, model={self.model}, enable_thinking={self.enable_thinking}")
            content = self._chat_complete(client, user_message)
            logger.info(f"[DeepSeek] 响应长度: {len(content) if content else 0} 字符")
            logger.info(f"[DeepSeek] 响应前500字: {content[:500] if content else 'None'}")

            if not content:
                logger.warning("[DeepSeek] content 为空（推理耗尽 token 预算），返回降级数据")
                return self._fallback()

            result = json.loads(content)

            required_keys = ['market_phase_diagnosis', 'industry_cluster_evaluation', 'execution_strategy_advice']
            for key in required_keys:
                if key not in result:
                    result[key] = ''

            logger.info(f"[DeepSeek] 解析成功, 字段: {list(result.keys())}")
            return result

        except Exception as e:
            logger.error(f"[DeepSeek] API 调用失败: {e}")
            return self._fallback()

    def _build_kwargs(self, user_message: str, use_thinking: bool, max_tokens: int = 8192) -> Dict[str, Any]:
        """构建 chat.completions 请求参数。

        thinking 模式下推理（reasoning_content）会先消耗 token 预算，max_tokens 须放大
        给 content 预留空间；关闭 thinking 时只能用 temperature（思考模式不支持
        temperature/top_p 等采样参数，设置不报错但不生效）。
        """
        kwargs: Dict[str, Any] = {
            'model': self.model,
            'response_format': {'type': 'json_object'},
            'messages': [
                {'role': 'system', 'content': SYSTEM_PROMPT},
                {'role': 'user', 'content': user_message},
            ],
            'max_tokens': max_tokens,
            'timeout': 300,
        }
        if use_thinking:
            kwargs['reasoning_effort'] = 'high'
            kwargs['extra_body'] = {'thinking': {'type': 'enabled'}}
        else:
            kwargs['temperature'] = self.temperature
            kwargs['extra_body'] = {'thinking': {'type': 'disabled'}}
        return kwargs

    def _create_with_timeout(self, client, kwargs: Dict[str, Any], timeout_seconds: int):
        """用 wall-clock 总时长上限包住 create，防止 thinking 流式响应无限卡住。

        httpx 的 timeout 只限制「两次数据块之间的间隔」，当 DeepSeek 在 thinking
        模式下持续慢速推送响应体时不会触发，请求可能卡数小时。这里用线程池 +
        future.result(timeout) 做真正的总时长上限。
        """
        def _do():
            return client.chat.completions.create(**kwargs)

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_do)
        try:
            return future.result(timeout=timeout_seconds)
        except concurrent.futures.TimeoutError:
            logger.warning(f"[DeepSeek] 请求超过 {timeout_seconds}s 未返回，放弃本次调用")
            raise
        finally:
            executor.shutdown(wait=False)

    def _chat_complete(self, client, user_message: str) -> Optional[str]:
        """先 thinking 模式生成；content 为空或 JSON 解析失败时，显式关闭 thinking 重试。

        背景：thinking 模式默认开启，推理会先吃 token 预算，max_tokens 不够时 content
        会被截断为空或半截 JSON。重试若仍开启 thinking，预算一样被吃光，必然再次失败。
        因此兜底必须显式 extra_body={'thinking': {'type': 'disabled'}} 再发一次。
        每次调用都有 wall-clock 总时长上限（thinking 180s / 非 thinking 120s），
        超时直接放弃，避免任务长时间卡在 running。
        """
        # 第一次：thinking high（保留深度思考质量）
        content = None
        try:
            resp = self._create_with_timeout(client, self._build_kwargs(user_message, True), 180)
            content = resp.choices[0].message.content
        except concurrent.futures.TimeoutError:
            logger.warning("[DeepSeek] thinking 调用超过 180s，放弃")
        except Exception as e:
            logger.warning(f"[DeepSeek] thinking 调用失败: {e}")

        if content:
            try:
                json.loads(content)
                return content
            except json.JSONDecodeError as e:
                logger.warning(f"[DeepSeek] thinking JSON 解析失败: {e}")

        # 降级：关闭 thinking 重试
        logger.warning("[DeepSeek] content 为空或 JSON 不完整，显式关闭 thinking 重试")
        try:
            resp = self._create_with_timeout(client, self._build_kwargs(user_message, False), 120)
            content = resp.choices[0].message.content
            if content:
                json.loads(content)  # 校验成功才返回
                return content
        except concurrent.futures.TimeoutError:
            logger.warning("[DeepSeek] 关闭 thinking 重试超过 120s，放弃")
            return None
        except json.JSONDecodeError as e:
            logger.warning(f"[DeepSeek] 关闭 thinking 后 JSON 仍解析失败: {e}")
        except Exception as e:
            logger.error(f"[DeepSeek] 关闭 thinking 重试失败: {e}")
            return None

        return None

    # 涨跌停判定阈值（按板块）：主板 10%、创业板/科创板 20%、北交所 30%（定义在 app/data/limit_rules.py）
    from limit_rules import LIMIT_RULES as _LIMIT_RULES, LIMIT_DEFAULT as _LIMIT_DEFAULT

    def _limit_counts(self, trade_date: str) -> Dict[str, int]:
        """统计当日涨停/跌停家数（按板块区分阈值，四舍五入留 0.1 容差）"""
        if not trade_date:
            return {}
        try:
            import db as _db_module
            # 桌面适配：equivalent SQL of limit_rules.build_limit_pipeline
            thr = ("(CASE WHEN stock_code LIKE '688%' OR stock_code LIKE '689%' "
                   "OR stock_code LIKE '300%' OR stock_code LIKE '301%' THEN 19.9 "
                   "WHEN stock_code LIKE '4%' OR stock_code LIKE '8%' "
                   "OR stock_code LIKE '92%' THEN 29.9 ELSE 9.9 END)")
            rows = _db_module.query(
                "SELECT SUM(CASE WHEN chg_pct >= " + thr + " THEN 1 ELSE 0 END) AS limit_up, "
                "SUM(CASE WHEN chg_pct <= -" + thr + " THEN 1 ELSE 0 END) AS limit_down "
                "FROM stock_daily WHERE close > 0 AND trade_date = ?", [trade_date])
            if rows:
                return {'limit_up': int(rows[0].get('limit_up') or 0),
                        'limit_down': int(rows[0].get('limit_down') or 0)}
            return {}
        except Exception as e:
            logger.warning(f"[DeepSeek] 涨跌停统计失败: {e}")
            return {}

    @staticmethod
    def _volume_hint(idx: Dict[str, Any]) -> str:
        """量能紧凑写法：量能小幅缩量 0.94×（昨日 -16%）

        来自 volume_summary（今日量 ÷ 前 50 日均量，以及与前一日的环比变化）：
        「涨跌幅」只说价格，量能才说明这波涨跌有没有资金配合。
        盘中（当日没收盘）ratio 为 None，不写，避免把半天量当成缩量。
        """
        vs = idx.get('volume_summary') or {}
        label = vs.get('volume_label') or ''
        if not label or label in ('无数据', '量能数据不足', '盘中'):
            return ''
        # volume_text 已是最终口径：主看较昨日环比，20 日均量作辅助
        text = vs.get('volume_text') or label
        # 「量能持平」本身就带「量能」，别再叠一层前缀
        prefix = '' if label.startswith('量能') else '量能'
        return ' | ' + prefix + text

    @staticmethod
    def _amount_hint(idx: Dict[str, Any]) -> str:
        """成交额紧凑写法：上证成交额6133亿（MA20 7131亿，0.86×）"""
        amt = idx.get('amount_today', 0) or 0
        if not amt:
            return ''
        hint = f" | 成交额{amt:.0f}亿"
        ma20 = idx.get('amount_ma20', 0) or 0
        if ma20:
            hint += f"（MA20 {ma20:.0f}亿，{amt / ma20:.2f}×）"
        else:
            ma5 = idx.get('amount_ma5', 0) or 0
            if ma5:
                hint += f"（MA5 {ma5:.0f}亿）"
        return hint

    @staticmethod
    def _recent_rhythm(db, trade_date: str, code: str = RHYTHM_REF_CODE, days: int = 25) -> Dict[str, Any]:
        """基准指数近期节奏：连涨/连跌天数 + 近5日累计 + 距20日最高（dict）。

        单日涨跌幅看不出「已经连涨多久、离高点多远」。20241008 是连涨多日后
        高开低走收阴，缺这行上下文，AI 只会看到「大涨」。
        默认基准是深圳综指（399106），见 RHYTHM_REF_CODE。

        口径与 `market_signals.build_recent_rhythm` 完全一致（收益不重复实现）。
        注意：返回 dict，调用点按 `rhythm['streak']` 取值——历史上这里返回过
        拼好的字符串，导致旧缓存（无 rhythm 字段）走兜底时报
        `'str' object has no attribute 'get'`。
        """
        try:
            from market_signals import build_recent_rhythm
            rows = list(db['index_daily'].find(
                {'stock_code': code, 'trade_date': {'$lte': trade_date}},
                {'_id': 0, 'trade_date': 1, 'close': 1, 'high': 1},
            ).sort('trade_date', -1).limit(days))
            return build_recent_rhythm(rows) or {}
        except Exception:
            return {}

    def _build_user_message(self, market_data: Dict[str, Any]) -> str:
        """构建发送给 DeepSeek 的用户消息"""
        overview = market_data.get('overview', {})
        new_high = market_data.get('new_high', {})
        trade_date = market_data.get('trade_date', '')

        is_trading = is_market_open(trade_date)
        clusters = new_high.get('clusters', [])[:5]

        try:
            from calendar_db import get_db
            db = get_db()
            base_doc = db['base_data_daily'].find_one({'date': trade_date}, {'_id': 0})
            if base_doc:
                signals = {
                    'ma50_pct': base_doc.get('ma50_pct', 0),
                    'ma20_pct': base_doc.get('ma20_pct', 0),
                    'cr5_pct': base_doc.get('cr5_pct', 0),
                    'cr10_pct': base_doc.get('cr10_pct', 0),
                    'nh': base_doc.get('nh', 0),
                    'nl': base_doc.get('nl', 0),
                    'nh_3m': base_doc.get('nh_3m', 0),
                    'nl_3m': base_doc.get('nl_3m', 0),
                    'nh_1m': base_doc.get('nh_1m', 0),
                    'nl_1m': base_doc.get('nl_1m', 0),
                    'bti': base_doc.get('bti', 0),
                    'mabti': base_doc.get('mabti', 0),
                    'up_count': base_doc.get('up_count', 0),
                    'down_count': base_doc.get('down_count', 0),
                }
                # 真实分母（不要硬编码），广度类占比没有它就没法定量
                signals['total_stocks'] = db['stock_daily'].count_documents(
                    {'trade_date': trade_date, 'close': {'$gt': 0}}
                )
            else:
                signals = {}
        except Exception:
            signals = {}

        msg_parts = []

        if trade_date:
            formatted_date = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}" if len(trade_date) == 8 else trade_date
            market_phase = "盘中" if is_trading else "盘后"
            msg_parts.append(f"【分析日期】{formatted_date}（{market_phase}）")
            msg_parts.append("")

        indices = overview.get('indices', [])
        if indices:
            msg_parts.append("【主要大盘指数涨跌幅】")
            for idx in indices:
                if is_trading:
                    vol_info = ''
                else:
                    vol_info = self._amount_hint(idx) + self._volume_hint(idx)
                # 整条点评都给 AI：只抠全角括号里的内容，会把「大涨」「高开低走收阴」
                # 这类主体结论丢掉，AI 就只剩下「实体-5.53%」这种看不懂的裸数字
                comment = idx.get('comment', '')
                comment_info = f" | {comment}" if comment else ''
                tdx_status = idx.get('tdx_status', '')
                status_info = f" [{tdx_status}]" if tdx_status else ''
                msg_parts.append(f"  {idx['name']}: {idx.get('pct_chg', 0):+.2f}%{status_info}{comment_info}{vol_info}")
            msg_parts.append("  状态说明[日X周X月X]: 日为日线（短期节点），周为周线（中期节奏，更看重周线），月为月线（长期趋势）；红色=不能卖(可观望/能买) 绿色=不能买(可观望/能卖) 蓝色=可观望/能买/能卖。周线是仓位定档主轴（周绿=中期节奏偏弱需降档，周红=中期节奏转强可适度积极），月线仅作长期趋势底色（不单独定档），仓位配置以周线为准并参考日线短期节点。")
            msg_parts.append("  形态说明: 实体=收盘-开盘、上影=最高-开收较高者、下影=开收较低者-最低，都以昨收为分母；涨跌幅与实体方向可以相反（如「大涨但收阴」）。")
            msg_parts.append("  量能说明: 分档看「较昨日」的环比：±8%内持平、8~20%小幅放缩、20~40%明显放缩、>40%巨量/<-40%地量；括号里「50日均量 0.97×」是当日÷前50日均量，作辅助参考。缩量上涨=承接不足，放量下跌=抛压释放。")

            # 近期节奏：单日涨跌幅看不出「已经涨了多久、离高点多远」。
            # 基准指数用**深圳综指**（399106）：它把深市中小盘全算进去，
            # 比权重股主导的上证指数更能代表「全市场涨了多久」，用户 m11604 要求
            lead = next((i for i in indices if i.get('code') == RHYTHM_REF_CODE),
                        next((i for i in indices if i.get('name') == '深圳综指'), indices[0]))
            rhythm = lead.get('rhythm') or {}
            if not isinstance(rhythm, dict):  # 老数据兜底：绝不能是字符串
                rhythm = {}
            if not rhythm and trade_date:
                # 旧缓存没有 rhythm 字段时现算一遍，别让 AI 丢掉「连涨多久」这个上下文
                try:
                    from calendar_db import get_db
                    rhythm = self._recent_rhythm(get_db(), trade_date) or {}
                except Exception:
                    rhythm = {}
            if rhythm:
                bits = []
                if rhythm.get('streak'):
                    bits.append(f"{'连涨' if rhythm.get('streak_up') else '连跌'}{rhythm['streak']}日")
                if rhythm.get('cum5_pct') is not None:
                    bits.append(f"近5日累计 {rhythm['cum5_pct']:+.2f}%")
                if rhythm.get('from_peak20_pct') is not None:
                    bits.append(f"距20日最高 {rhythm['from_peak20_pct']:+.2f}%")
                if bits:
                    ref_name = lead.get('name') or '深圳综指'
                    msg_parts.append(f"【{ref_name}近期节奏】{'，'.join(bits)}")

        msg_parts.append("")
        msg_parts.append("【市场运行状态量化指标】")
        msg_parts.append(f"  全市场股票数: {signals.get('total_stocks', 0)}")
        msg_parts.append(f"  站上50日线占比: {signals.get('ma50_pct', 0)}%")
        msg_parts.append(f"  站上20日线占比: {signals.get('ma20_pct', 0)}%")
        if not is_trading:
            msg_parts.append(f"  个股成交额前5%拥挤度(CR5%): {round(signals.get('cr5_pct', 0), 2)}%")
            msg_parts.append(f"  板块成交额前10%拥挤度(CR10%): {round(signals.get('cr10_pct', 0), 2)}%")
        msg_parts.append(f"  250日新高-新低差: {signals.get('nh', 0) - signals.get('nl', 0)} (新高{signals.get('nh', 0)} / 新低{signals.get('nl', 0)})")
        msg_parts.append(f"  1个月新高-新低差: {signals.get('nh_1m', 0) - signals.get('nl_1m', 0)} (新高{signals.get('nh_1m', 0)} / 新低{signals.get('nl_1m', 0)})")

        # BTI 广度指标（替代原「3个月新高-新低差」）
        # 定义见 market_data._compute_realtime：BTI = 10日EMA(上涨家数 / (上涨+下跌) × 100)
        _bti = signals.get('bti', 0) or 0
        _mabti = signals.get('mabti', 0) or 0
        _bti_prev5 = 0.0
        if _bti > 0:
            # base_data_daily 不落 mabti，按 20 日均值现算（与 /base-data 的口径一致）
            try:
                from calendar_db import get_db
                _rows = list(get_db()['base_data_daily'].find(
                    {'date': {'$lte': trade_date}, 'bti': {'$exists': True, '$ne': None}},
                    {'_id': 0, 'date': 1, 'bti': 1}
                ).sort('date', -1).limit(21))
                _series = [float(r['bti']) for r in _rows if r.get('bti')]
                if _series:
                    if not _mabti:
                        _win = _series[:20]
                        _mabti = round(sum(_win) / len(_win), 2)
                    if len(_series) >= 6:
                        _bti_prev5 = round(_series[5], 2)
            except Exception:
                _mabti = _mabti or 0
        if _bti > 0:
            _trend = ''
            if _bti_prev5:
                _trend = f" / 5日前 {_bti_prev5:.2f}%（{_bti - _bti_prev5:+.2f}pct）"
            msg_parts.append(f"  BTI广度指标:{_bti:.2f}% / MABTI {_mabti:.2f}%{_trend}")
        else:
            msg_parts.append("  BTI广度指标: 无数据")

        # 涨跌家数 + 涨跌停家数（涨停阈值按板块区分，见 _limit_counts）
        _up = signals.get('up_count', 0) or 0
        _down = signals.get('down_count', 0) or 0
        _total = signals.get('total_stocks', 0) or 0
        _limits = self._limit_counts(trade_date)
        if _up or _down or _limits.get('limit_up'):
            msg_parts.append(
                f"  涨跌家数: 上涨{_up} / 下跌{_down} / 平盘{max(0, _total - _up - _down)}"
                f" / 涨停{_limits.get('limit_up', 0)} / 跌停{_limits.get('limit_down', 0)}"
            )
        if trade_date:
            try:
                from calendar_db import get_db
                db = get_db()
                prev_dates = sorted([d for d in db['market_daily'].distinct('trade_date') if d < trade_date], reverse=True)
                if prev_dates:
                    prev_date = prev_dates[0]
                    prev_doc = db['market_daily'].find_one(
                        {'trade_date': prev_date},
                        {'_id': 0, 'trade_date': 1, 'ai_analysis': 1}
                    )
                    prev_ai = (prev_doc or {}).get('ai_analysis') or {}
                    if prev_ai and prev_ai.get('source') != 'failed':
                        am = prev_ai.get('allocation_and_focus_model') or {}
                        today_names = [c.get('industry') for c in clusters if c.get('industry')]
                        prev_names = [n for n in (am.get('core_target_sectors') or []) if n]
                        keep = [n for n in today_names if n in prev_names]
                        new_in = [n for n in today_names if n not in prev_names]
                        drop = [n for n in prev_names if n not in today_names]
                        msg_parts.append("")
                        msg_parts.append(f"【昨日对照】（{prev_date}）")
                        msg_parts.append(
                            f"  昨日仓位: {am.get('recommended_position_range') or '未知'}"
                            f"（风险:{am.get('market_risk_level') or '未知'}）"
                        )
                        msg_parts.append(f"  昨日核心板块: {'、'.join(prev_names[:5]) or '无'}")
                        delta = f"今日新高Top5 保留{len(keep)}个"
                        if keep:
                            delta += f"（{'、'.join(keep)}）"
                        if new_in:
                            delta += f"，新进{'、'.join(new_in)}"
                        if drop:
                            delta += f"，退出{'、'.join(drop[:5])}"
                        msg_parts.append(f"  今日变化: {delta}")
            except Exception as e:
                logger.warning(f"[DeepSeek] 获取上个交易日诊断失败: {e}")

        if trade_date:
            group_stats = self._compute_group_stats(trade_date, is_trading)
            if group_stats:
                msg_parts.append("")
                msg_parts.append("【市场多维分组统计分析】")
                msg_parts.append(group_stats)

        if clusters:
            msg_parts.append("")
            msg_parts.append("【新高强力板块】")
            msg_parts.append("筛选口径(无需复述): 新高=RPS满分板块必入+高分板块补齐，取接近新高个股按行业聚类 Top5；低位=涨>2%&MA10>MA20&RPS10>85&RPS50<70；异动=大市值强势股≥10只共振且板块RPS未过热")
            for c in clusters:
                chg = c.get('chg_pct', 0) or c.get('chg', 0)
                rps_info = ""
                if c.get('rps_10') or c.get('rps_20') or c.get('rps_50'):
                    rps_parts = []
                    if c.get('rps_10'):
                        rps_parts.append(f"RPS10={c['rps_10']}")
                    if c.get('rps_20'):
                        rps_parts.append(f"RPS20={c['rps_20']}")
                    if c.get('rps_50'):
                        rps_parts.append(f"RPS50={c['rps_50']}")
                    rps_info = f", {', '.join(rps_parts)}"
                count_info = f"(创250日近新高{c.get('count', 0)}个)"
                msg_parts.append(f"  {c['industry']}{count_info}: 涨幅{chg}%{rps_info}")
                pioneer = c.get('pioneer', [])
                main_force = c.get('main_force', [])
                followers = c.get('followers', [])
                if pioneer:
                    msg_parts.append(f"    先锋(50日涨幅最高): {', '.join(pioneer)}")
                if main_force:
                    msg_parts.append(f"    中军(流通市值Top10+50日涨幅最高): {', '.join(main_force)}")
                if followers:
                    msg_parts.append(f"    后排(低价+当天涨幅): {', '.join(followers)}")

        if trade_date:
            try:
                from calendar_db import get_db
                db = get_db()
                all_dates = sorted(db['market_daily'].distinct('trade_date'), reverse=True)
                prev_dates = [d for d in all_dates if d < trade_date][:4]

                if prev_dates:
                    today_names = [c.get('industry') for c in clusters if c.get('industry')]
                    day_names = {}
                    for d in prev_dates:
                        doc = db['market_daily'].find_one({'trade_date': d}, {'_id': 0, 'new_high': 1})
                        names = [c.get('industry') for c in (((doc or {}).get('new_high') or {}).get('clusters') or [])[:5]]
                        day_names[d] = [n for n in names if n]
                    if today_names:
                        y_names = day_names.get(prev_dates[0], [])
                        streak = {}
                        for n in today_names:
                            k = 1
                            for d in prev_dates:
                                if n in day_names.get(d, []):
                                    k += 1
                                else:
                                    break
                            streak[n] = k
                        new_in = [n for n in today_names if n not in y_names]
                        drop = [n for n in y_names if n not in today_names]
                        parts = []
                        cont = [f"{n}(连续{k}日)" if k > 2 else n for n, k in streak.items() if k > 1]
                        if cont:
                            parts.append(f"连续上榜: {'、'.join(cont)}")
                        if new_in:
                            parts.append(f"今日新进: {'、'.join(new_in)}")
                        if drop:
                            parts.append(f"昨日在榜今日退出: {'、'.join(drop)}")
                        if parts:
                            msg_parts.append("")
                            msg_parts.append("【新高强力板块连续性】（对比近4日 Top5）")
                            msg_parts.append(f"  {'；'.join(parts)}")
            except Exception as e:
                logger.warning(f"获取历史新高板块失败: {e}")

        lps = market_data.get('low_position_sectors', [])[:5]
        if lps:
            msg_parts.append("")
            msg_parts.append("【低位潜力板块】")
            for s in lps:
                count_info = f"(创20日近新高{s.get('count', 0)}个)"
                msg_parts.append(f"  {s['name']}{count_info}: 涨幅{s.get('chg_pct', 0)}%, RPS10={s.get('rps_10', 0)}, RPS20={s.get('rps_20', 0)}, RPS50={s.get('rps_50', 0)}")
                pioneer = s.get('pioneer', [])
                main_force = s.get('main_force', [])
                followers = s.get('followers', [])
                if pioneer:
                    msg_parts.append(f"    先锋(50日涨幅最高): {', '.join(pioneer)}")
                if main_force:
                    msg_parts.append(f"    中军(流通市值Top10+50日涨幅最高): {', '.join(main_force)}")
                if followers:
                    msg_parts.append(f"    后排(低价+当天涨幅): {', '.join(followers)}")

        active = market_data.get('active_sectors', [])[:5]
        if active:
            msg_parts.append("")
            msg_parts.append("【异动活跃板块】")
            for s in active:
                rps_info = ""
                if s.get('rps_10') or s.get('rps_20') or s.get('rps_50'):
                    rps_parts = []
                    if s.get('rps_10'):
                        rps_parts.append(f"RPS10={s['rps_10']}")
                    if s.get('rps_20'):
                        rps_parts.append(f"RPS20={s['rps_20']}")
                    if s.get('rps_50'):
                        rps_parts.append(f"RPS50={s['rps_50']}")
                    rps_info = f", {', '.join(rps_parts)}"
                count_info = f"(强度共振{s.get('count', 0)}只/{s.get('total', 0)}只, 板块涨{s.get('chg_pct', 0)}%)"
                msg_parts.append(f"  {s['name']}{count_info}: 达标股均涨{s.get('avg_stock_chg_pct', 0)}%{rps_info}")
                pioneer = s.get('pioneer', [])
                main_force = s.get('main_force', [])
                followers = s.get('followers', [])
                if pioneer:
                    msg_parts.append(f"    先锋(50日涨幅最高): {', '.join(pioneer)}")
                if main_force:
                    msg_parts.append(f"    中军(流通市值Top10+50日涨幅最高): {', '.join(main_force)}")
                if followers:
                    msg_parts.append(f"    后排(低价+当天涨幅): {', '.join(followers)}")

        try:
            from calendar_db import get_db
            db = get_db()
            trade_date = market_data.get('trade_date', '')
            if trade_date:
                high_rps_sectors = list(db['sector_daily'].find(
                    {'trade_date': trade_date, 'rps_20': {'$gt': 90}},
                    {'_id': 0, 'stock_code': 1, 'rps_10': 1, 'rps_20': 1, 'rps_50': 1, 'chg_pct': 1, 'chg_5d': 1, 'chg_20d': 1}
                ).sort('rps_20', -1))
                if high_rps_sectors:
                    basics = {b['code']: b['name'] for b in db['sector_basics'].find({}, {'_id': 0, 'code': 1, 'name': 1})}
                    msg_parts.append("")
                    _top_names = set(c.get('industry') for c in clusters if c.get('industry'))
                    high_rps_sectors = [x for x in high_rps_sectors if basics.get(x['stock_code']) not in _top_names][:15]
                    msg_parts.append("【板块四维动量气泡图】（RPS20>90 且不在今日Top5 的板块，按RPS20降序，最多15个）")
                    msg_parts.append("  四维指标: RPS20(中期动量) RPS10(短期动量) 当日涨幅 5日涨幅")
                    msg_parts.append(f"  共 {len(high_rps_sectors)} 个板块:")
                    for s in high_rps_sectors:
                        name = basics.get(s['stock_code'], s['stock_code'])
                        rps20 = s.get('rps_20', 0)
                        rps10 = s.get('rps_10', 0)
                        chg = s.get('chg_pct', 0) or 0
                        chg5 = s.get('chg_5d', 0) or 0
                        msg_parts.append(f"    {name}: RPS20={rps20}, RPS10={rps10}, 涨幅={chg:+.1f}%, 5日={chg5:+.1f}%")
        except Exception as e:
            logger.warning(f"[DeepSeek] 板块四维动量数据获取失败: {e}")

        return '\n'.join(msg_parts)

    def _compute_group_stats(self, trade_date: str, is_trading: bool = False) -> str:
        """从 market_daily 缓存或 stock_daily 计算分组统计，返回格式化文本"""
        try:
            from calendar_db import get_db
            db = get_db()

            cached = db['market_daily'].find_one({'trade_date': trade_date}, {'_id': 0, 'group_stats': 1})
            if cached and cached.get('group_stats'):
                return self._format_cached_group_stats(cached['group_stats'], is_trading)

            return self._compute_group_stats_from_db(trade_date, is_trading)
        except Exception as e:
            logger.warning(f"计算分组统计失败: {e}")
            return ''

    GROUP_COUNT = 5   # 分组统计档数（等量分组，5 档即每组 20%）

    @classmethod
    def _compress_groups(cls, groups: list) -> list:
        """把 20 档缓存合并成 5 档（等量分组取均值即可，避免复述 20 行）"""
        groups = [g for g in groups if isinstance(g, dict)]
        if not groups:
            return []
        target = cls.GROUP_COUNT
        if len(groups) <= target:
            return groups
        per = len(groups) / target
        merged = []
        for i in range(target):
            lo = int(round(i * per))
            hi = int(round((i + 1) * per))
            chunk = groups[lo:hi] or groups[lo:lo + 1]
            if not chunk:
                continue
            avg = sum(float(g.get('avg_chg', 0) or 0) for g in chunk) / len(chunk)
            merged.append({
                'category_label': f"({int(lo * 100 / len(groups))},{int(hi * 100 / len(groups))}]",
                'avg_chg': round(avg, 2),
            })
        return merged

    def _format_cached_group_stats(self, group_stats: dict, is_trading: bool = False) -> str:
        """从缓存的 group_stats 格式化为文本（20 档合并为 5 档，一行一组）"""
        lines = []
        for key, title in (
            ('amount_stats', '成交额'),
            ('float_mv_stats', '流通市值'),
            ('price_stats', '股价'),
        ):
            groups = self._compress_groups(group_stats.get(key) or [])
            if not groups:
                continue
            if lines:
                lines.append("")
            lines.append(f"    按{title}分{self.GROUP_COUNT}档（从低到高，均涨）：")
            for g in groups:
                label = (g.get('category_label', '') or '').strip('()[]').replace(',', '-')
                lines.append(f"      {label}%分位 均涨{float(g.get('avg_chg', 0) or 0):+.2f}%")
        return '\n'.join(lines) if lines else ''

    def _compute_group_stats_from_db(self, trade_date: str, is_trading: bool = False) -> str:
        """从 stock_daily 直接计算分组统计（缓存不存在时的备选方案）"""
        from calendar_db import get_db
        db = get_db()

        stocks = list(db['stock_daily'].find(
            {'trade_date': trade_date, 'close': {'$gt': 0}, 'amount': {'$gt': 0}},
            {'_id': 0, 'stock_code': 1, 'close': 1, 'amount': 1, 'chg_pct': 1,
             'rps_10': 1, 'rps_20': 1, 'rps_50': 1}
        ))
        if not stocks:
            return ''

        stock_codes = [s['stock_code'] for s in stocks]
        liutong_map = {}
        for doc in db['stock_basics'].find(
            {'stock_code': {'$in': stock_codes}, 'liutongguben': {'$gt': 0}},
            {'_id': 0, 'stock_code': 1, 'liutongguben': 1}
        ):
            liutong_map[doc['stock_code']] = doc['liutongguben']

        merged = []
        for s in stocks:
            chg = s.get('chg_pct')
            if chg is None:
                continue
            liutong = liutong_map.get(s['stock_code'], 0)
            close = s.get('close', 0)
            float_mv = round(liutong * close / 1e8, 2) if liutong > 0 and close > 0 else 0
            merged.append({
                'chg_pct': chg,
                'close': close,
                'amount': s.get('amount', 0),
                'rps_20': s.get('rps_20'),
                'float_mv': float_mv,
            })
        if not merged:
            return ''

        total = len(merged)
        n_groups = self.GROUP_COUNT
        lines = []

        amt_items = [(d['amount'], d['chg_pct']) for d in merged if d['amount'] > 0]
        if amt_items:
            amt_items.sort(key=lambda x: x[0])
            group_size = len(amt_items) // n_groups
            lines.append("")
            lines.append(f"  按成交额分组（共{self.GROUP_COUNT}档等量分组，从低到高，显示该组平均涨幅）：")
            for i in range(n_groups):
                start = i * group_size
                end = start + group_size if i < n_groups - 1 else len(amt_items)
                grp = [c for _, c in amt_items[start:end]]
                if grp:
                    avg = sum(grp) / len(grp)
                    pct_lo = round(start / len(amt_items) * 100)
                    pct_hi = round(end / len(amt_items) * 100)
                    lines.append(f"    成交额{pct_lo:3d}%~{pct_hi:3d}%分位: 均涨{avg:+.2f}%")

        mv_items = [(d['float_mv'], d['chg_pct']) for d in merged if d['float_mv'] > 0]
        if mv_items:
            mv_items.sort(key=lambda x: x[0])
            group_size = len(mv_items) // n_groups
            lines.append("")
            lines.append(f"  按流通市值分组（共{self.GROUP_COUNT}档等量分组，从低到高，显示该组平均涨幅）：")
            for i in range(n_groups):
                start = i * group_size
                end = start + group_size if i < n_groups - 1 else len(mv_items)
                grp = [c for _, c in mv_items[start:end]]
                if grp:
                    avg = sum(grp) / len(grp)
                    pct_lo = round(start / len(mv_items) * 100)
                    pct_hi = round(end / len(mv_items) * 100)
                    lines.append(f"    流通市值{pct_lo:3d}%~{pct_hi:3d}%分位: 均涨{avg:+.2f}%")

        price_items = [(d['close'], d['chg_pct']) for d in merged if d['close'] > 0]
        if price_items:
            price_items.sort(key=lambda x: x[0])
            group_size = len(price_items) // n_groups
            lines.append("")
            lines.append(f"  按股价分组（共{self.GROUP_COUNT}档等量分组，从低到高，显示该组平均涨幅）：")
            for i in range(n_groups):
                start = i * group_size
                end = start + group_size if i < n_groups - 1 else len(price_items)
                grp = [c for _, c in price_items[start:end]]
                if grp:
                    avg = sum(grp) / len(grp)
                    pct_lo = round(start / len(price_items) * 100)
                    pct_hi = round(end / len(price_items) * 100)
                    lines.append(f"    股价{pct_lo:3d}%~{pct_hi:3d}%分位: 均涨{avg:+.2f}%")

        return '\n'.join(lines) if lines else ''

    def _fallback(self, error_msg: str = None) -> Dict[str, Any]:
        """降级返回（API不可用时）"""
        msg = error_msg or '系统分析服务暂时不可用，请稍后重试。'
        return {
            'market_phase_diagnosis': msg,
            'industry_cluster_evaluation': msg,
            'execution_strategy_advice': [msg],
        }


# 单例
_analyst: Optional[DeepSeekAnalyst] = None


def get_deepseek_analyst() -> DeepSeekAnalyst:
    global _analyst
    if _analyst is None:
        _analyst = DeepSeekAnalyst()
    return _analyst