/**
 * ETF 页面纯逻辑（无 React / Electron 依赖）
 * 抽离出来以便在沙箱内用单元测试直接验证，无需 GUI。
 *
 * 字段名全部对齐 YuQuant 的 etf_daily：stock_code / chg_pct / ma20 / vol_ma5 / turnover ...
 */

export interface EtfFilters {
  date: string
  /** RPS红级别：0=不筛选，1=一线红，2=二线红，3=三线红（照搬原项目） */
  rpsRed: number
  changeMin: number
  keyword?: string
  /** 排序字段（对应原项目 sort_by），空则按代码顺序 */
  sortBy?: string
  sortOrder?: 'asc' | 'desc'
}

/** 原项目 RPS 红色判定阈值（app/server/factories/stock_factory.py:22） */
export const RPS_RED_THRESHOLD = 87

/** 参与「几线红」判定的 RPS 周期（原项目 RPS_PERIOD_FIELDS） */
export const RPS_PERIOD_FIELDS = ['rps_10', 'rps_20', 'rps_50', 'rps_120', 'rps_250'] as const

/** 允许排序的字段白名单（防 SQL 注入），与 YuQuant/app/server/api/etf.py:158 一致 */
const SORTABLE = new Set([
  'stock_code', 'close', 'chg_pct', 'amount',
  'chg_5d', 'chg_10d', 'chg_20d', 'chg_50d', 'chg_120d',
  'rps_10', 'rps_50', 'rps_120',
])

export interface EtfQuery {
  sql: string
  params: any[]
}

/**
 * 构建 ETF 列表查询 SQL（与 YuQuant ETFPage 一致）。
 * hasBasics: etf_basics 表是否存在
 *
 * 涨跌幅：优先用 chg_pct（原项目前端显示的就是这个字段）；
 * 为空时用「今收 / 前收 - 1」现算兜底。
 */
export function buildEtfQuery(filters: EtfFilters, resolvedDate: string, hasBasics: boolean): EtfQuery {
  // 名称只在 etf_basics（etf_daily 对齐上游后不含 name 列）
  const nameExpr = hasBasics ? 'COALESCE(b.name, e.stock_code)' : 'e.stock_code'
  const joinClause = hasBasics ? 'LEFT JOIN etf_basics b ON e.stock_code = b.code' : ''

  let sql = `
        WITH d AS (
          SELECT e.*, ${nameExpr} AS display_name,
                 LAG(e.close) OVER (PARTITION BY e.stock_code ORDER BY e.trade_date) AS prev_close
          FROM etf_daily e
          ${joinClause}
        )
        SELECT *, COALESCE(chg_pct,
                  CASE WHEN prev_close > 0
                       THEN ROUND((close - prev_close) / prev_close * 100, 2)
                  END) AS chg_pct_calc
        FROM d
        WHERE trade_date = ?
      `
  const params: any[] = [resolvedDate]

  if (filters.rpsRed > 0) {
    // 几线红：RPS周期中「>87」的个数 >= N（与原项目 stock_factory.py:155-161 一致）
    const cond = RPS_PERIOD_FIELDS.map(f => `(CASE WHEN ${f} > ? THEN 1 ELSE 0 END)`).join(' + ')
    sql += ` AND (${cond}) >= ?`
    RPS_PERIOD_FIELDS.forEach(() => params.push(RPS_RED_THRESHOLD))
    params.push(filters.rpsRed)
  }
  if (filters.changeMin > -100) {
    sql += ' AND chg_pct_calc >= ?'
    params.push(filters.changeMin)
  }
  if (filters.keyword && filters.keyword.trim()) {
    sql += ' AND (stock_code LIKE ? OR display_name LIKE ?)'
    const kw = `%${filters.keyword.trim()}%`
    params.push(kw, kw)
  }

  // 排序：原项目无默认排序（按 ETF 代码顺序），仅在指定 sort_by 时排序
  // 见 YuQuant/app/server/api/etf.py:158 —— sort_by 为空则不排序
  const sortBy = filters.sortBy && SORTABLE.has(filters.sortBy) ? filters.sortBy : null
  if (sortBy) {
    const sortOrder = filters.sortOrder === 'asc' ? 'ASC' : 'DESC'
    sql += ` ORDER BY ${sortBy} ${sortOrder}`
  } else {
    sql += ' ORDER BY stock_code ASC'
  }
  sql += ' LIMIT 500'

  return { sql, params }
}

/** CSV 字段转义（处理逗号、引号、换行） */
export function csvEscape(v: any): string {
  const s = v == null ? '' : String(v)
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
}

/** 把行数据转成 CSV 文本（带 BOM，Excel 中文不乱码） */
export function buildCsv(data: any[]): string {
  if (!data.length) return ''
  const headers = Object.keys(data[0])
  const rows = data.map(row => headers.map(h => csvEscape(row[h])).join(','))
  return '\uFEFF' + [headers.join(','), ...rows].join('\n')
}

/** 涨跌幅显示颜色：A股习惯红涨绿跌 */
export function changeColor(v: number | null | undefined): string {
  if (v == null) return 'var(--color-text-secondary)'
  return v >= 0 ? 'var(--color-error)' : 'var(--color-success)'
}

/** 格式化数值：null 显示 '-' */
export function fmt(v: number | null | undefined, digits: number): string {
  return v == null ? '-' : v.toFixed(digits)
}
