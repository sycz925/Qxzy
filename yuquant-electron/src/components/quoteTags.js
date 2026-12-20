/** 语录标签：与后端 quotes_service.QUOTE_TAGS / DEFAULT_TAG 保持一致 */
export const QUOTE_TAGS = ['名言', '策略', '其他']
export const DEFAULT_TAG = '名言'

/** 未知/缺失标签统一回退到默认「名言」（兼容旧数据） */
export function normalizeTag(tag) {
  return QUOTE_TAGS.includes(tag) ? tag : DEFAULT_TAG
}

/** 设置页 antd Tag 配色 */
export const TAG_COLORS = {
  名言: 'gold',
  策略: 'blue',
  其他: 'default',
}

/** 页脚深色背景上的标签胶囊样式 */
export const TAG_FOOTER_CLASS = {
  名言: 'bg-amber-400/15 text-amber-300 border-amber-400/30',
  策略: 'bg-sky-400/15 text-sky-300 border-sky-400/30',
  其他: 'bg-gray-400/15 text-gray-300 border-gray-400/30',
}
