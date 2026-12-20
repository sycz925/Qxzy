/**
 * ETF 渲染层纯逻辑单元测试（沙箱内可跑，无需 GUI）
 *
 * 测试对象：src/utils/etfLogic.ts（ETFPage 实际调用的函数）
 * 通过 esbuild 编译为 CJS 后直接断言，验证 SQL 构建 / CSV 导出 / 显示逻辑。
 */

const { execFileSync } = require('child_process')
const path = require('path')
const fs = require('fs')

const ROOT = path.resolve(__dirname, '..')
const TMP = path.join(ROOT, 'tmp')
const OUT = path.join(TMP, 'etfLogic.cjs')

let passed = 0
let failed = 0
function check(name, cond, detail = '') {
  if (cond) { passed++; console.log(`  ✅ ${name}`) }
  else { failed++; console.log(`  ❌ ${name} ${detail}`) }
}

// 编译 TS → CJS（测试的是真实源码）
fs.mkdirSync(TMP, { recursive: true })
execFileSync('npx', ['esbuild', 'src/utils/etfLogic.ts', '--bundle', '--platform=node',
  '--format=cjs', '--outfile=tmp/etfLogic.cjs'], { cwd: ROOT, stdio: 'pipe' })
const L = require(OUT)

console.log('='.repeat(60))
console.log('ETF 渲染层纯逻辑测试')
console.log('='.repeat(60))

// [1] SQL 构建
console.log('\n[1] buildEtfQuery')
{
  const q = L.buildEtfQuery({ date: '', rpsRed: 0, changeMin: -100 }, '20261215', true)
  check('含 etf_basics 关联', q.sql.includes('LEFT JOIN etf_basics'))
  check('含 display_name 别名', q.sql.includes('AS display_name'))
  check('默认按代码顺序（原项目无默认排序）', q.sql.includes('ORDER BY stock_code ASC'))
  check('参数含交易日', q.params[0] === '20261215')
  check('无筛选时仅1个参数', q.params.length === 1, JSON.stringify(q.params))
  check('LAG 前收兜底日涨幅', q.sql.includes('LAG(e.close)'))
  check('输出 change_pct_calc', q.sql.includes('AS chg_pct_calc'))
}
{
  const q = L.buildEtfQuery({ date: '20261215', rpsRed: 2, changeMin: 2 }, '20261215', false)
  check('无 basics 表时用 e.name', q.sql.includes('e.stock_code AS display_name') && !q.sql.includes('LEFT JOIN'))
  check('二线红参数（阈值87出现5次）', q.params.filter(p => p === 87).length === 5, JSON.stringify(q.params))
  check('二线红级别参数', q.params.includes(2))
  check('涨跌幅筛选参数', q.params.includes(2))
  check('含5个RPS周期', L.RPS_PERIOD_FIELDS.length === 5)
  check('阈值常量为87', L.RPS_RED_THRESHOLD === 87)
}
{
  // 排序白名单：注入的字段应被忽略
  const bad = L.buildEtfQuery({ date: '', rpsRed: 0, changeMin: -100, sortBy: 'x; DROP TABLE etf_daily' }, '20261215', true)
  check('非法排序字段回落代码顺序', bad.sql.includes('ORDER BY stock_code ASC'))
  const asc = L.buildEtfQuery({ date: '', rpsRed: 0, changeMin: -100, sortBy: 'chg_5d', sortOrder: 'asc' }, '20261215', true)
  check('指定字段升序生效', asc.sql.includes('ORDER BY chg_5d ASC'))
}

// [2] CSV 导出
console.log('\n[2] CSV 导出')
{
  const csv = L.buildCsv([{ code: '510300', name: '沪深300ETF', close: 4.123 },
                          { code: '518880', name: '黄金ETF', close: 7.5 }])
  check('CSV 带 BOM（Excel 中文不乱码）', csv.charCodeAt(0) === 0xFEFF)
  check('CSV 含表头', csv.includes('code,name,close'))
  check('CSV 含2行数据', csv.split('\n').length === 3)
  check('CSV 无数据返回空', L.buildCsv([]) === '')
}
{
  const csv = L.buildCsv([{ name: 'a,b"c' }])
  check('逗号引号正确转义', csv.includes('"a,b""c"'), csv)
}

// [3] 显示逻辑
console.log('\n[3] 显示逻辑')
{
  check('红涨', L.changeColor(1.5).includes('error'))
  check('绿跌', L.changeColor(-2).includes('success'))
  check('null 中性色', L.changeColor(null).includes('secondary'))
  check('fmt null 显示 -', L.fmt(null, 2) === '-')
  check('fmt 保留位数', L.fmt(4.12345, 2) === '4.12')
}

console.log('='.repeat(60))
console.log(`结果: ${passed} 通过, ${failed} 失败`)
console.log('='.repeat(60))
process.exit(failed === 0 ? 0 : 1)
