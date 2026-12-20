import React from 'react'
import ReactDOM from 'react-dom/client'
import { HashRouter } from 'react-router-dom'
import App from './App'
import './index.css'

// 使用 HashRouter：Electron file:// 协议下 history 路由无法工作
ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <HashRouter>
      <App />
    </HashRouter>
  </React.StrictMode>
)

// 开屏动画（index.html 内联的 #boot-splash）：React 首次提交后的下一帧开始淡出，
// 最短展示 600ms（从页面开始加载起算），避免极快机器上闪一下；淡出结束后从 DOM 移除。
const bootSplash = document.getElementById('boot-splash')
if (bootSplash) {
  const dismiss = () => {
    bootSplash.classList.add('is-hiding')
    window.setTimeout(() => bootSplash.remove(), 450)
  }
  requestAnimationFrame(() => {
    requestAnimationFrame(() => {
      window.setTimeout(dismiss, Math.max(0, 600 - performance.now()))
    })
  })
}