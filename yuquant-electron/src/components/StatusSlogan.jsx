import { Tooltip } from 'antd'
import { useQuery } from '../hooks/useQuery'
import { marketReviewApi } from '../api'

/**
 * 全局 slogan 徽标：时而持股，时而持票
 *
 * 颜色跟「最新交易日 · 平均股价(880003) · 周线状态」走：
 *   周红 → 红（EMA7 在 EMA21 之上，周线上行）
 *   周绿 → 绿（周线下行）
 *   周蓝 → 蓝（震荡，或数据不足 22 周）
 * 与大盘表格、日历页用的是同一个口径（后端 get_index_tdx_status），不另算一套。
 * 选平均股价而非上证：上证被权重股主导，平均股价更贴近个股体感。
 */

const SLOGAN = '时而持股，时而持票'

/** 悬停格言：逐行展示（放在模块级，避免每次渲染重建数组） */
const MAXIMS = ['宁左勿右，宁实勿虚', '牛市满仓，熊市主跌空仓', '永远不要逆势而行，汰弱留强']

const TONES = {
  红: {
    label: '周红',
    hint: '周线上行',
    text: '#ffe9e6',
    edge: 'rgba(255, 145, 137, 0.55)',
    fill: 'rgba(239, 83, 80, 0.30)',
    fill2: 'rgba(239, 83, 80, 0.10)',
    dot: '#ff7b72',
    glow: 'rgba(255, 99, 92, 0.75)',
    accent: '#ff9a93',
  },
  绿: {
    label: '周绿',
    hint: '周线下行',
    text: '#e4fff9',
    edge: 'rgba(94, 234, 212, 0.5)',
    fill: 'rgba(38, 166, 154, 0.30)',
    fill2: 'rgba(38, 166, 154, 0.10)',
    dot: '#2dd4bf',
    glow: 'rgba(45, 212, 191, 0.75)',
    accent: '#5eead4',
  },
  蓝: {
    label: '周蓝',
    hint: '周线震荡',
    text: '#eef4ff',
    edge: 'rgba(147, 197, 253, 0.5)',
    fill: 'rgba(96, 165, 250, 0.28)',
    fill2: 'rgba(96, 165, 250, 0.09)',
    dot: '#7cb2ff',
    glow: 'rgba(124, 178, 255, 0.75)',
    accent: '#93c5fd',
  },
}

export default function StatusSlogan({ className = '' }) {
  const { data } = useQuery({
    queryKey: ['status_badge'],
    queryFn: () => marketReviewApi.getStatusBadge('880003'),
    staleTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
    retry: 1,
  })

  const week = data?.week && TONES[data.week] ? data.week : '蓝'
  const tone = TONES[week]

  const tip = (
    <div style={{ minWidth: 196, padding: '2px 0' }}>
      {/* 第一行：标的名 + 周状态，颜色跟随周红/周绿/周蓝 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
        <span
          style={{
            width: 6,
            height: 6,
            borderRadius: 999,
            flex: '0 0 auto',
            background: tone.dot,
            boxShadow: `0 0 6px ${tone.glow}`,
          }}
        />
        <span style={{ color: tone.accent, fontWeight: 600, letterSpacing: '0.02em' }}>
          {data?.name || '平均股价'} · {tone.label}
        </span>
        <span style={{ color: '#94a3b8', fontSize: 11 }}>{tone.hint}</span>
      </div>

      <div style={{ height: 1, background: 'rgba(255,255,255,0.14)', margin: '0 0 8px' }} />

      {/* 格言：逐行排列，行距拉开，读起来不挤 */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 5, lineHeight: 1.5 }}>
        {MAXIMS.map((line) => (
          <span key={line} style={{ color: 'rgba(226,232,240,0.94)' }}>
            {line}
          </span>
        ))}
      </div>

      <div style={{ marginTop: 8, color: 'rgba(148,163,184,0.9)', fontSize: 11, lineHeight: 1.5 }}>
        基本面发生变化，尊重市场的选择
      </div>
    </div>
  )

  return (
    <Tooltip title={tip} placement="bottomRight" color="#111827" trigger={['hover', 'click']}>
      <div
        className={`slogan-pill ${className}`}
        style={{
          color: tone.text,
          borderColor: tone.edge,
          backgroundImage: `linear-gradient(135deg, ${tone.fill} 0%, ${tone.fill2} 100%)`,
        }}
      >
        <span
          className="slogan-dot"
          style={{ background: tone.dot, boxShadow: `0 0 0 3px ${tone.fill}, 0 0 10px ${tone.glow}` }}
        />
        <span className="slogan-text">{SLOGAN}</span>
      </div>
    </Tooltip>
  )
}
