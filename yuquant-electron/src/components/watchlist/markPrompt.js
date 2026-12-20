export const MARK_MAX_LEN = 12

/** 一只标的的清单行：代码 名称 类型 现价 日涨幅 RPS10/50/120 */
function itemLine(item) {
  const close = item.close != null ? Number(item.close).toFixed(2) : '--'
  const chg = item.change_pct != null ? `${item.change_pct > 0 ? '+' : ''}${Number(item.change_pct).toFixed(2)}%` : '--'
  const rps = [item.rps_10, item.rps_50, item.rps_120].map((v) => (v == null ? '-' : v)).join('/')
  return `- ${item.code} ${item.name} ${item.type || 'stock'} 现价${close} 日涨${chg} RPS${rps}`
}

/**
 * 「标记助手」提示词：把还没标记的标的丢给 DeepSeek，让它按「概念名-短词」生成标记，
 * 同一概念统一前缀，方便按标记排序时聚在一起（用户 m14344）。
 */
export function buildMarkPrompt(items) {
  const list = (items || []).filter((i) => !(i.mark || '').trim())
  const lines = list.map(itemLine).join('\n')
  return [
    '你是A股行业研究员。下面是我「重点关注」里还没有标记的标的，请为每一只给出一个简短标记。',
    '',
    '标记规则：',
    `1. 长度不超过 ${MARK_MAX_LEN} 个字（中文字符计数），不要用标点、空格、emoji、引号。`,
    '2. 结构固定为「概念名-短词」：概念名 2~5 字，短词说明它在该概念里的位置或角色，总长尽量控制在 5~10 字。',
    '   例：光模块-龙头、光模块-补涨、机器人-减速器、CXO-超跌修复、半导体-设备。',
    '3. 同一个概念下的标的必须用完全相同的前缀（不要出现「AI芯片」和「AI 芯片」两种写法），',
    '   这样按标记排序时同概念的标的会聚在一起。',
    '4. 概念名优先用当前市场通用的题材名；拿不准的用「待观察-关键词」。',
    '5. 每只标的都要有一条，不要遗漏、不要新增清单以外的代码。',
    '6. 只输出 JSON 数组，不要 markdown 代码块，不要任何解释文字。',
    '',
    '输出格式：',
    '[{"code":"688795","name":"摩尔线程","mark":"AI芯片-算力龙头"}]',
    '',
    `待标记清单（共 ${list.length} 只；代码 名称 类型 现价 日涨幅 RPS10/50/120）：`,
    lines || '- （没有待标记的标的）',
    '',
    '请开始输出 JSON：',
  ].join('\n')
}

/** 从 AI 回复里尽力取数组：容忍 ```json 围栏、前后废话、{items:[...]} 包装 */
export function parseMarkJson(text) {
  const raw = String(text || '').trim()
  if (!raw) return []
  const cleaned = raw.replace(/```(?:json)?/gi, '').trim()
  const tryParse = (s) => {
    try {
      const v = JSON.parse(s)
      if (Array.isArray(v)) return v
      if (v && typeof v === 'object') {
        for (const key of ['items', 'marks', 'data', 'list', 'result']) {
          if (Array.isArray(v[key])) return v[key]
        }
      }
    } catch (e) { /* ignore */ }
    return null
  }
  const direct = tryParse(cleaned)
  if (direct) return direct
  const startArr = cleaned.indexOf('[')
  const endArr = cleaned.lastIndexOf(']')
  if (startArr >= 0 && endArr > startArr) {
    const got = tryParse(cleaned.slice(startArr, endArr + 1))
    if (got) return got
  }
  const startObj = cleaned.indexOf('{')
  const endObj = cleaned.lastIndexOf('}')
  if (startObj >= 0 && endObj > startObj) {
    const got = tryParse(cleaned.slice(startObj, endObj + 1))
    if (got) return got
  }
  return []
}
