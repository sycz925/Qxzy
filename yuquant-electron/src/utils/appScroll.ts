/**
 * 应用主内容区（App.tsx 中的 <main id="app-main-scroll">）是唯一的纵向滚动容器：
 * 顶栏、侧栏与底部语录条固定不动，滚动条只出现在中间内容区。
 * 所有需要读写「页面滚动位置」的地方都走这里，不要再直接读 window.scrollY / window.scrollTo。
 */
export const APP_SCROLL_ID = 'app-main-scroll'

export function getAppScrollEl(): HTMLElement | null {
  return document.getElementById(APP_SCROLL_ID)
}
