import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Tooltip } from 'antd'
import { quotesApi } from '../api'
import { TAG_FOOTER_CLASS, normalizeTag } from './quoteTags'

export const QUOTES_CHANGED_EVENT = 'yuquant:quotes-changed'

export function notifyQuotesChanged() {
  window.dispatchEvent(new CustomEvent(QUOTES_CHANGED_EVENT))
}

/** 单条语录停留时长：按字数 6~10 秒，字少也至少 6 秒 */
function dwellMs(text) {
  const len = (text || '').length
  return Math.max(6000, Math.min(10000, 4000 + len * 90))
}

/** 淡出/淡入过渡时长（毫秒），与 index.css 中 .quote-rotator-out 的 transition 对应 */
const SWAP_MS = 320

/**
 * 页面 footer 语录轮播：一次展示一条，停留后淡出淡入切换下一条。
 * - 鼠标悬浮暂停（悬浮到淡出过渡中会中止切换，保持当前条可见）
 * - 不可点击
 * - 无语录时返回 null，不占位
 */
export default function QuoteTicker() {
  const [quotes, setQuotes] = useState([])
  const [idx, setIdx] = useState(0)
  const [phase, setPhase] = useState('in') // in | out
  const [paused, setPaused] = useState(false)
  const [overflowing, setOverflowing] = useState(false)
  const textRef = useRef(null)

  const load = useCallback(async () => {
    try {
      const res = await quotesApi.list()
      setQuotes(Array.isArray(res?.data) ? res.data : [])
    } catch (e) {
      // footer 静默失败，不打扰页面
    }
  }, [])

  useEffect(() => {
    load()
    const onChange = () => load()
    window.addEventListener(QUOTES_CHANGED_EVENT, onChange)
    window.addEventListener('focus', onChange)
    return () => {
      window.removeEventListener(QUOTES_CHANGED_EVENT, onChange)
      window.removeEventListener('focus', onChange)
    }
  }, [load])

  const count = quotes.length

  // 单行展示：文案被截断时，悬浮才弹出完整内容（短语录不弹）
  useEffect(() => {
    const el = textRef.current
    if (!el) return
    const check = () => setOverflowing(el.scrollWidth > el.clientWidth + 1)
    check()
    const ro = new ResizeObserver(check)
    ro.observe(el)
    return () => ro.disconnect()
  }, [idx, count, quotes])

  // 语录列表变化后把下标收回到有效范围
  useEffect(() => {
    if (count > 0 && idx >= count) {
      setIdx(0)
      setPhase('in')
    }
  }, [count, idx])

  // 停留计时：到点开始淡出
  useEffect(() => {
    if (count < 2 || paused || phase !== 'in') return
    const t = setTimeout(() => setPhase('out'), dwellMs(quotes[idx]?.text))
    return () => clearTimeout(t)
  }, [count, idx, paused, phase, quotes])

  // 淡出结束 → 切下一条并淡入
  useEffect(() => {
    if (count < 2 || phase !== 'out') return
    if (paused) return // 悬浮/暂停时停在淡出态，移开后再切
    const t = setTimeout(() => {
      setIdx((i) => (i + 1) % count)
      setPhase('in')
    }, SWAP_MS)
    return () => clearTimeout(t)
  }, [count, phase, paused])

  if (count === 0) return null
  const current = quotes[Math.min(idx, count - 1)]
  if (!current) return null
  const currentTag = normalizeTag(current.tag)

  return (
    <footer
      className="quote-rotator fixed bottom-0 left-0 right-0 z-40 border-t border-amber-500/20 bg-gray-900/95 text-[#c4c7c5] backdrop-blur-sm"
      aria-label="交易语录"
    >
      <div
        className="mx-auto flex max-w-7xl items-center gap-2.5 px-3 py-1.5 sm:gap-3 sm:px-4"
        onMouseEnter={() => {
          setPaused(true)
          // 若正好处在淡出过渡中，悬浮即中止切换并保持当前条可见
          setPhase((p) => (p === 'out' ? 'in' : p))
        }}
        onMouseLeave={() => setPaused(false)}
      >
        <span className="shrink-0 select-none text-[11px] text-amber-400/80">✦</span>
        <div className="flex min-w-0 flex-1 items-center gap-1.5">
          <span
            className={`shrink-0 select-none rounded-[3px] border px-1.5 py-[1px] text-[10px] font-bold leading-4 ${TAG_FOOTER_CLASS[currentTag]}`}
          >
            {currentTag}
          </span>
          <Tooltip
            title={overflowing ? (
              <span className="block max-w-[560px] whitespace-normal break-words text-[12px] leading-5">
                {currentTag} · {current.text}
              </span>
            ) : ''}
            placement="top"
            mouseEnterDelay={0.2}
          >
            <p
              ref={textRef}
              key={idx}
              className={`quote-rotator-text min-w-0 flex-1 truncate text-[12.5px] leading-5 tracking-wide text-[#c4c7c5] ${phase === 'out' ? 'quote-rotator-out' : 'quote-rotator-in'}`}
            >
              {current.text}
            </p>
          </Tooltip>
        </div>
        {count > 1 && (
          count <= 12 ? (
            <div className="flex shrink-0 items-center gap-1">
              {quotes.map((q, i) => (
                <span
                  key={q.id}
                  className={`h-1 w-1 rounded-full transition-colors duration-300 ${i === idx ? 'bg-amber-400' : 'bg-white/25'}`}
                />
              ))}
            </div>
          ) : (
            <span className="shrink-0 select-none tabular-nums text-[10px] text-amber-200/60">
              {idx + 1} / {count}
            </span>
          )
        )}
      </div>
    </footer>
  )
}
