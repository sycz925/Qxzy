import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath, URL } from 'node:url'
import brand from './shared/app-brand.json'

// 生产构建注入 CSP：渲染层只加载本地资源，禁止外链脚本/字体与任意协议连接。
// 开发模式（VITE_DEV_SERVER=1 / ./run.sh dev）不注入：Vite HMR 需要内联脚本与 ws 连接。
const CONTENT_SECURITY_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob:",
  "font-src 'self' data:",
  "connect-src 'self'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join('; ')

function contentSecurityPolicy(): Plugin {
  return {
    name: 'yuquant-csp',
    apply: 'build',
    transformIndexHtml(html) {
      return html.replace(
        '</head>',
        `    <meta http-equiv="Content-Security-Policy" content="${CONTENT_SECURITY_POLICY}" />\n  </head>`
      )
    },
  }
}

// 把品牌文件里的名称注入 index.html 的占位符（__APP_NAME__ / __APP_SHORT_NAME__ / __APP_TAGLINE__），
// 开发模式与生产构建都生效；这样浏览器标题、启动屏与应用内显示只用改 shared/app-brand.json。
function brandHtml(): Plugin {
  const values: Record<string, string> = {
    __APP_NAME__: brand.name,
    __APP_SHORT_NAME__: brand.shortName,
    __APP_TAGLINE__: brand.tagline
  }
  return {
    name: 'yuquant-brand-html',
    transformIndexHtml: {
      order: 'pre',
      handler(html) {
        return Object.entries(values).reduce((out, [key, value]) => out.split(key).join(value), html)
      }
    }
  }
}

export default defineConfig({
  // Electron 用 file:// 加载构建产物，必须用相对路径，否则 /assets/... 会解析到文件系统根目录导致白屏
  base: './',
  plugins: [brandHtml(), react(), contentSecurityPolicy()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    port: 5173,
    strictPort: true,
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
})
