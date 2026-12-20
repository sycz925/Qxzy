#!/usr/bin/env node
/**
 * 开发运行（electron .）时，macOS 菜单栏 / 关于面板里的应用名取自 Electron.app 的 Info.plist，
 * 而 npm 安装的 Electron 自带的名字就是 "Electron"。此脚本把 node_modules 里 Electron.app 的
 * CFBundleName / CFBundleDisplayName 改为 shared/app-brand.json 里的 name，并重做 ad-hoc 签名
 * （改 plist 会使原签名失效）。
 * 关于面板图标取自 app bundle，开发环境仍是 Electron 原子图标；正式打包由 electron-builder 写入
 * productName / build.icon，无需也不应改动 node_modules 内的图标。
 *
 * - 仅在 macOS 开发环境生效；打包版由 electron-builder 的 productName 决定，不需要此脚本。
 * - 幂等：名字已是最新时直接跳过，不重复签名。
 * - 重新 npm install 后名字会被还原，run.sh run / dev 与 npm run electron:dev 会自动再次执行。
 */
const { execFileSync } = require('node:child_process')
const { existsSync } = require('node:fs')
const path = require('node:path')

const { name: APP_NAME } = require(path.join(__dirname, '..', 'shared', 'app-brand.json'))

function main() {
  if (process.platform !== 'darwin') return
  const appPath = path.join(__dirname, '..', 'node_modules', 'electron', 'dist', 'Electron.app')
  const plist = path.join(appPath, 'Contents', 'Info.plist')
  if (!existsSync(plist)) return

  const read = (key) =>
    execFileSync('/usr/libexec/PlistBuddy', ['-c', `Print :${key}`, plist], { encoding: 'utf8' }).trim()
  let name = ''
  let display = ''
  try {
    name = read('CFBundleName')
    display = read('CFBundleDisplayName')
  } catch {
    /* 老版本 plist 可能没有 CFBundleDisplayName */
  }
  const nameChanged = name !== APP_NAME || display !== APP_NAME
  if (!nameChanged) return

  if (nameChanged) {
    for (const key of ['CFBundleName', 'CFBundleDisplayName']) {
      try {
        execFileSync('/usr/libexec/PlistBuddy', ['-c', `Set :${key} ${APP_NAME}`, plist])
      } catch {
        execFileSync('/usr/libexec/PlistBuddy', ['-c', `Add :${key} string ${APP_NAME}`, plist])
      }
    }
  }
  // 改 Info.plist 会让原 ad-hoc 签名失效 → 重签（本地签名，不上传、不影响 Apple 公证）
  execFileSync('codesign', ['--force', '--deep', '--sign', '-', appPath])
  console.log(`[dev-name] 已更新开发用 Electron.app 的显示名（品牌名：${APP_NAME}）`)
}

try {
  main()
} catch (e) {
  console.warn('[dev-name] 更新开发用 Electron.app 显示名失败（不影响启动）:', e.message)
}
