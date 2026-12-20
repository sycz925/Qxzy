// 使用 esbuild 把 Electron 主进程 TS 编译成 CJS（供 electron 加载）
import { build } from 'esbuild'
import { mkdirSync } from 'fs'
import { dirname, join } from 'path'
import { fileURLToPath } from 'url'

const __dirname = dirname(fileURLToPath(import.meta.url))
const root = join(__dirname, '..')
const outDir = join(root, 'dist-electron')

mkdirSync(outDir, { recursive: true })

const shared = {
  bundle: true,
  platform: 'node',
  target: 'node18',
  format: 'cjs',
  sourcemap: true,
  logLevel: 'info',
  // electron 内置模块不打包
  external: ['electron'],
}

await build({
  ...shared,
  entryPoints: [join(root, 'electron', 'main.ts')],
  outfile: join(outDir, 'main.cjs'),
})

await build({
  ...shared,
  entryPoints: [join(root, 'electron', 'preload.ts')],
  outfile: join(outDir, 'preload.cjs'),
})

console.log('Electron 主进程编译完成 -> dist-electron/')
