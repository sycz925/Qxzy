import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const scanRoots = ['electron', 'src']
const exts = new Set(['.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs'])
const files = []

const walk = (dir) => {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name === 'dist' || entry.name === 'dist-electron') continue
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) walk(full)
    else if (exts.has(path.extname(entry.name))) files.push(full)
  }
}
for (const d of scanRoots) {
  const full = path.join(root, d)
  if (fs.existsSync(full)) walk(full)
}

const rules = [
  {
    name: '禁止类型/ESLint 绕过指令',
    pattern: /@ts-ignore|@ts-expect-error|@ts-nocheck|eslint-disable/,
  },
  {
    name: '渲染层禁止直接导入 Electron/Node 文件系统能力',
    pattern: /(?:from|import)\s+['"](?:electron|node:[^'"]+|fs|path|child_process|better-sqlite3|sqlite3)['"]/,
    applies: (rel) => rel.startsWith('src/'),
  },
  {
    name: '渲染层禁止导入 electron/ 壳代码',
    pattern: /(?:from|import)\s+['"](?:\.\.\/)+electron(?:\/|['"])/,
    applies: (rel) => rel.startsWith('src/'),
  },
  {
    name: '渲染层禁止使用 ipcRenderer',
    pattern: /\bipcRenderer\b/,
    applies: (rel) => rel.startsWith('src/'),
  },
  {
    name: '渲染组件不得直接使用 electronAPI.db',
    pattern: /\belectronAPI\.db\b/,
    applies: (rel) => rel.startsWith('src/') && !rel.startsWith('src/hooks/'),
  },
  {
    name: 'useDB 仅允许在 src/hooks/ 内使用',
    pattern: /(?:from|import)\s+['"][^'"]*useDB['"]/,
    applies: (rel) => rel.startsWith('src/') && !rel.startsWith('src/hooks/'),
  },
  {
    name: 'electron/ 不得导入渲染层代码',
    pattern: /(?:from|import)\s+['"](?:\.\.\/)+src(?:\/|['"])/,
    applies: (rel) => rel.startsWith('electron/'),
  },
]

let violations = 0
for (const file of files) {
  const rel = path.relative(root, file).split(path.sep).join('/')
  const lines = fs.readFileSync(file, 'utf8').split(/\r?\n/)
  for (const rule of rules) {
    if (rule.applies && !rule.applies(rel)) continue
    lines.forEach((line, i) => {
      if (rule.pattern.test(line)) {
        violations += 1
        console.error(`${rel}:${i + 1}: [${rule.name}] ${line.trim()}`)
      }
    })
  }
}

if (violations > 0) {
  console.error(`前端边界检查失败：发现 ${violations} 处违规`)
  process.exit(1)
}
console.log(`前端导入边界与绕过检查通过：${files.length} 个文件`)
