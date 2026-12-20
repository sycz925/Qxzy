// 打包配置（唯一真源：shared/app-brand.json 的品牌信息 + 本文件的通用打包规则）
// electron-builder 按 .yml/.yaml/.json/.json5/.toml/.js/.cjs/.ts 顺序查找配置，
// 因此这里使用 .cjs 而不是 .yml，确保产品名/版权等只改品牌文件即可。
const path = require('node:path')
const brand = require(path.join(__dirname, 'shared', 'app-brand.json'))

module.exports = {
  appId: 'com.yuquant.desktop',
  productName: brand.name,
  copyright: brand.copyright,

  // 文件关联
  fileAssociations: [
    { ext: 'yuquant', name: `${brand.name}数据`, role: 'viewer' }
  ],

  // 通用配置
  directories: {
    output: 'dist-electron',
    buildResources: 'resources'
  },

  // 包含的文件
  files: [
    'dist/**/*',
    'electron/**/*',
    'dist-electron/**/*',
    'resources/**/*',
    // 运行时 Python：PyInstaller onedir 产物已由下方 extraResources 放到 asar 之外；
    // 源码与 .venv / __pycache__ / 构建中间产物不进 asar（避免把开发环境 venv 打包进去）
    '!resources/python/**/*',
    '!resources/python-dist/**/*',
    'package.json',
    '!**/node_modules/*/{CHANGELOG.md,README.md,README,readme.md,readme}',
    '!**/node_modules/*/{test,__tests__,tests,powered-test,example,examples}',
    '!**/node_modules/*.d.ts',
    '!**/node_modules/.bin',
    '!**/*.{iml,o,hprof,orig,pyc,pyo,rbc,swp,csproj,sln,xproj}',
    '!.editorconfig',
    '!**/._*',
    '!**/{.DS_Store,.git,.hg,.svn,CVS,RCS,SCCS,.gitignore,.gitattributes}',
    '!**/{__pycache__,thumbs.db,.flowconfig,.idea,.vs,.nyc_output}',
    '!**/{appveyor.yml,.travis.yml,circle.yml}',
    '!**/{npm-debug.log,yarn.lock,.yarn-integrity,.yarn-metadata.json}'
  ],

  // macOS 配置
  mac: {
    target: [
      { target: 'dmg', arch: ['x64', 'arm64'] },
      { target: 'zip', arch: ['x64', 'arm64'] }
    ],
    category: 'public.app-category.finance',
    icon: 'resources/icon.icns',
    hardenedRuntime: true,
    gatekeeperAssess: false,
    entitlements: 'build/entitlements.mac.plist',
    entitlementsInherit: 'build/entitlements.mac.plist'
    // 代码签名（需要配置证书）
    // identity: "Developer ID Application: Your Name (TEAM_ID)"
  },

  // Windows 配置
  win: {
    target: [
      { target: 'nsis', arch: ['x64', 'ia32'] },
      { target: 'portable', arch: ['x64'] }
    ],
    icon: 'resources/icon.ico',
    artifactName: '${productName}-${version}-${arch}.${ext}'
    // 代码签名（需要配置证书）
    // certificateFile: build/certificate.p12
    // certificatePassword: ${CERT_PASSWORD}
  },

  // Linux 配置
  linux: {
    target: [
      { target: 'AppImage', arch: ['x64', 'arm64'] },
      { target: 'deb', arch: ['x64', 'arm64'] }
    ],
    category: 'Office',
    icon: 'resources/icon.png',
    maintainer: 'YuQuant Team <team@yuquant.com>'
  },

  // NSIS 安装包配置
  nsis: {
    oneClick: false,
    allowToChangeInstallationDirectory: true,
    createDesktopShortcut: true,
    createStartMenuShortcut: true,
    shortcutName: brand.name,
    uninstallDisplayName: brand.name,
    license: 'resources/license.txt',
    installerIcon: 'resources/icon.ico',
    uninstallerIcon: 'resources/icon.ico',
    installerHeaderIcon: 'resources/icon.ico',
    include: 'build/installer.nsh'
  },

  // 发布配置
  publish: {
    provider: 'github',
    owner: 'your-username',
    repo: 'yuquant-desktop',
    releaseType: 'release'
  },

  // 资源文件（打包进 asar 之外，供运行时读取）
  extraResources: [
    // PyInstaller onedir 产物（run.sh package 先用 python/backend.spec 构建到 resources/python-dist/backend）
    { from: 'resources/python-dist/backend', to: 'python-bin' },
    // Python 源码（供排查/参考，不携带开发环境 venv 与缓存）
    {
      from: 'resources/python',
      to: 'python',
      filter: ['**/*', '!**/.venv/**', '!**/__pycache__/**', '!**/*.pyc']
    },
    { from: 'etf.txt', to: 'etf.txt' },
    { from: 'resources/icon.png', to: 'icon.png' }
  ],

  // 压缩配置
  compression: 'maximum',
  removePackageScripts: true,
  removePackageKeywords: true
}
