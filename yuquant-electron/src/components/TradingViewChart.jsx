import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Dropdown } from 'antd';
import { createChart } from 'lightweight-charts';
import {
  AQ_STYLES,
  buildChartData,
  buildRowIndex,
  fmt,
  fmtVol,
  formatDateForDisplay,
} from './chart/indicators';
import ForecastPrimitive, { FORECAST_MODE, formatPriceText, isLineMode, isRectMode } from './chart/ForecastPrimitive';
import { loadShapes, saveShapes, hydrateShapes, storageKeyFor } from './chart/drawingStore';

/**
 * 多窗格 K 线图（主图 / 成交量 / MACD / RPS）+ 预测工具
 *
 * 性能设计（相对旧实现的改动）：
 * 1. 4 个 chart 只在 height / priceDec / marketType 变化时创建一次，数据变化只 setData
 * 2. 十字光标事件用 requestAnimationFrame 合并，且只在「时间变化」时才触发 React 重渲染
 * 3. 鼠标坐标不进 state：tooltip / 竖线 / 日期标签全部命令式写 style.transform
 * 4. 指标查值全部走 Map（O(1)），指标计算一次性线性扫描（旧实现是 O(n²)）
 * 5. 4 个时间轴用 logical range 同步，先比较再 set，避免互相触发的 ping-pong
 */
const PANE_RATIO = { main: 0.4, volume: 0.15, macd: 0.2, rps: 0.2 };

const COLOR = {
  dif: '#c586c0',
  dea: '#ffc107',
  volMa5: '#c586c0',
  volMa50: '#5b9bd5',
  rps10: '#e066ff',
  rps20: '#ff6b6b',
  rps50: '#ffcc00',
  rps120: '#4ecdc4',
  rps250: '#95a5a6',
  text: '#d1d4dc',
};

const toChartTime = (raw) => {
  if (!raw) return raw;
  const s = String(raw).replace(/[/]/g, '-');
  if (/^\d{8}$/.test(s)) return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`;
  return s;
};

// lightweight-charts 的 Time 可能是字符串或 BusinessDay 对象
const timeToKey = (time) => {
  if (!time) return null;
  if (typeof time === 'string') return time;
  if (typeof time === 'number') return String(time);
  if (typeof time === 'object' && time.year) {
    const mm = String(time.month).padStart(2, '0');
    const dd = String(time.day).padStart(2, '0');
    return `${time.year}-${mm}-${dd}`;
  }
  return null;
};

const normalizeSeriesData = (list) => {
  const map = new Map();
  (list || []).forEach((d) => {
    if (!d) return;
    const raw = d.date || d.time;
    const val = Number(d.value);
    if (!raw || !isFinite(val)) return;
    map.set(toChartTime(raw), { time: toChartTime(raw), value: val });
  });
  return Array.from(map.values()).sort((a, b) => a.time.localeCompare(b.time));
};

const applyMarkers = (series, list) => {
  if (!series) return;
  try {
    const items = (list || [])
      .filter((m) => m && (m.date || m.time))
      .map((m) => ({
        time: toChartTime(m.date || m.time),
        position: m.position || 'aboveBar',
        color: m.color || '#ffffff',
        shape: m.shape || 'circle',
        text: m.text || '',
        size: m.size || 1,
      }))
      .sort((a, b) => a.time.localeCompare(b.time));
    const seen = new Set();
    series.setMarkers(items.filter((m) => (seen.has(m.time) ? false : seen.add(m.time))));
  } catch (e) {
    console.warn('[TradingViewChart] setMarkers 失败', e);
  }
};

const applyPriceLines = (series, oldLines, list) => {
  if (!series) return [];
  (oldLines || []).forEach((pl) => {
    try {
      series.removePriceLine(pl);
    } catch (e) {
      /* 已随 series 销毁 */
    }
  });
  const created = [];
  (list || []).forEach((pl) => {
    const price = Number(pl && pl.price);
    if (!pl || !isFinite(price)) return;
    try {
      created.push(
        series.createPriceLine({
          price,
          color: pl.color || '#888888',
          lineWidth: pl.lineWidth || 1,
          lineStyle: pl.lineStyle === undefined ? 2 : pl.lineStyle,
          axisLabelVisible: pl.axisLabelVisible !== false,
          title: pl.title || '',
        })
      );
    } catch (e) {
      console.warn('[TradingViewChart] createPriceLine 失败', e);
    }
  });
  return created;
};

const applyOverlays = (chart, existing, list) => {
  if (!chart) return {};
  Object.keys(existing || {}).forEach((id) => {
    try {
      chart.removeSeries(existing[id]);
    } catch (e) {
      /* ignore */
    }
  });
  const next = {};
  (list || []).forEach((ov) => {
    if (!ov || !ov.id) return;
    const points = normalizeSeriesData(ov.data);
    if (!points.length) return;
    try {
      const s = chart.addLineSeries({
        color: ov.color || '#f59e0b',
        lineWidth: ov.lineWidth || 2,
        lineStyle: ov.lineStyle === undefined ? 2 : ov.lineStyle,
        crosshairMarkerVisible: false,
        priceLineVisible: false,
        lastValueVisible: false,
      });
      s.setData(points);
      next[ov.id] = s;
    } catch (e) {
      console.warn('[TradingViewChart] overlay series 失败', ov.id, e);
    }
  });
  return next;
};

const TOOLBAR_BTN = {
  background: '#1f2430',
  border: '1px solid #2a2e39',
  color: '#d1d4dc',
  borderRadius: 4,
  padding: '3px 10px',
  fontSize: 12,
  cursor: 'pointer',
  fontFamily: 'inherit',
};

/** 预测模式按钮（胶囊 + 图标，选中态走渐变） */
const MODE_BTN = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  padding: '5px 11px',
  fontSize: 12,
  lineHeight: 1,
  fontWeight: 500,
  borderRadius: 999,
  border: '1px solid #30363d',
  background: '#0d1117',
  color: '#c9d1d9',
  cursor: 'pointer',
  transition: 'background .15s, border-color .15s, box-shadow .15s',
  fontFamily: 'inherit',
};

const MODE_BTN_ACTIVE = {
  ...MODE_BTN,
  border: '1px solid #3b82f6',
  background: 'linear-gradient(180deg, #2563eb 0%, #1d4ed8 100%)',
  color: '#fff',
  boxShadow: '0 0 0 3px rgba(37, 99, 235, 0.18)',
};

/** 工具栏分组容器：把「预测」「叠加」各自圈成一块，视觉上不糊成一排 */
const TOOLBAR_GROUP = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: 6,
  padding: '3px 7px',
  background: '#0d1117',
  border: '1px solid #21262d',
  borderRadius: 9,
};
/** 分组标题（预测 / 叠加） */
const GROUP_LABEL = {
  fontSize: 11,
  fontWeight: 700,
  color: '#6b7280',
  letterSpacing: 0.4,
  marginRight: 2,
  whiteSpace: 'nowrap',
};


/** 视图控制按钮（图标按钮） */
const VIEW_BTN = {
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  width: 26,
  height: 24,
  padding: 0,
  borderRadius: 5,
  border: '1px solid #30363d',
  background: '#0d1117',
  color: '#9aa4b2',
  cursor: 'pointer',
  transition: 'background .15s, color .15s, border-color .15s',
  userSelect: 'none',
  WebkitUserSelect: 'none',
  touchAction: 'none',
};

/** 视图控制按钮：支持长按连续触发（按下立即执行一次，按住 260ms 后每 60ms 重复） */
function ViewButton({ title, onAction, onRepeat, children }) {
  const holdRef = useRef({ delay: 0, repeat: 0 });

  const stop = useCallback(() => {
    const h = holdRef.current;
    if (h.delay) {
      clearTimeout(h.delay);
      h.delay = 0;
    }
    if (h.repeat) {
      clearInterval(h.repeat);
      h.repeat = 0;
    }
  }, []);

  useEffect(() => stop, [stop]);

  const start = useCallback(
    (e) => {
      if (e && e.cancelable && e.preventDefault) e.preventDefault();
      stop();
      onAction();
      const h = holdRef.current;
      h.delay = setTimeout(() => {
        h.delay = 0;
        h.repeat = setInterval(() => (onRepeat || onAction)?.(), 60);
      }, 260);
    },
    [onAction, onRepeat, stop]
  );

  return (
    <button
      type="button"
      title={title}
      style={VIEW_BTN}
      onMouseDown={start}
      onMouseUp={stop}
      onMouseEnter={(e) => {
        e.currentTarget.style.color = '#d1d4dc';
        e.currentTarget.style.borderColor = '#4b5563';
      }}
      onMouseLeave={(e) => {
        stop();
        e.currentTarget.style.color = '#9aa4b2';
        e.currentTarget.style.borderColor = '#30363d';
      }}
      onTouchStart={start}
      onTouchEnd={stop}
      onTouchCancel={stop}
      onContextMenu={(e) => e.preventDefault()}
    >
      {children}
    </button>
  );
}

const VIEW_DIVIDER = { width: 1, height: 18, background: '#30363d', margin: '0 2px' };

/** 右键菜单项 */
const CTX_ITEM = {
  display: 'block',
  width: '100%',
  textAlign: 'left',
  background: 'transparent',
  border: 'none',
  color: '#c9d1d9',
  padding: '6px 10px',
  fontSize: 12,
  borderRadius: 6,
  cursor: 'pointer',
  fontFamily: 'inherit',
};

const SvgIcon = ({ children, size = 13 }) => (
  <svg
    width={size}
    height={size}
    viewBox="0 0 16 16"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.5"
    strokeLinecap="round"
    strokeLinejoin="round"
  >
    {children}
  </svg>
);

/** 日期与价格范围：斜线 + 矩形 */
const IconForecastBox = () => (
  <SvgIcon>
    <rect x="2" y="5.5" width="12" height="7" rx="1" />
    <path d="M2.5 12.5 13.5 5.5" strokeDasharray="2 2" />
  </SvgIcon>
);

/** 日期范围：左右界桩 + 竖带 */
const IconForecastDate = () => (
  <SvgIcon>
    <path d="M4.5 2.5v11M11.5 2.5v11" />
    <path d="M4.5 8h7" strokeDasharray="2 2" />
  </SvgIcon>
);

const IconChevronLeft = () => (
  <SvgIcon>
    <path d="M10 3.5 5.5 8 10 12.5" />
  </SvgIcon>
);

const IconChevronRight = () => (
  <SvgIcon>
    <path d="M6 3.5 10.5 8 6 12.5" />
  </SvgIcon>
);

const IconMinus = () => (
  <SvgIcon>
    <path d="M3.5 8h9" />
  </SvgIcon>
);

const IconPlus = () => (
  <SvgIcon>
    <path d="M8 3.5v9M3.5 8h9" />
  </SvgIcon>
);

/** 下拉箭头（Dropdown 触发器用） */
/** 线段图标 */
const IconSegment = () => (
  <SvgIcon>
    <path d="M3 12.5l10-6" />
    <circle cx="3" cy="12.5" r="1.4" fill="currentColor" stroke="none" />
    <circle cx="13" cy="6.5" r="1.4" fill="currentColor" stroke="none" />
  </SvgIcon>
);

/** 射线图标 */
const IconRay = () => (
  <SvgIcon>
    <path d="M3 13l13-7" />
    <path d="M11 4.6h5v5" />
    <circle cx="3" cy="13" r="1.4" fill="currentColor" stroke="none" />
  </SvgIcon>
);

/** 矩形图标 */
const IconRect = () => (
  <SvgIcon>
    <rect x="2.5" y="4" width="11" height="8" rx="1" />
  </SvgIcon>
);

const IconCaretDown = () => (
  <SvgIcon size={10}>
    <path d="M4 6.5l4 4 4-4" />
  </SvgIcon>
);

/** 叠加大盘指数：折线图标 */
const IconTrendLine = () => (
  <SvgIcon>
    <path d="M2 11.5l3.2-3.4 2.6 2 3-3.6 3.2 2.4" />
  </SvgIcon>
);

/** 预测图形可选颜色（null = 按涨跌自动） */
const SHAPE_COLORS = ['#ef5350', '#26a69a', '#f59e0b', '#3b82f6', '#a855f7', '#e5e7eb'];
const SHAPE_WIDTHS = [1, 1.5, 2, 3];
const LINE_STYLES = [
  { value: 'solid', label: '实线', dash: [] },
  { value: 'dashed', label: '虚线', dash: [6, 4] },
  { value: 'dotted', label: '点线', dash: [2, 3] },
];
const OPACITIES = [1, 0.8, 0.6, 0.4];

/** 悬浮操作栏用的紧凑控件样式 */
const MINI_SELECT = {
  background: '#0d1117',
  border: '1px solid #3d444d',
  color: '#c9d1d9',
  borderRadius: 4,
  padding: '2px 2px',
  fontSize: 11,
  fontFamily: 'inherit',
  cursor: 'pointer',
  outline: 'none',
};
const MINI_ICON_BTN = {
  width: 24,
  height: 22,
  display: 'inline-flex',
  alignItems: 'center',
  justifyContent: 'center',
  background: 'transparent',
  border: '1px solid transparent',
  borderRadius: 4,
  color: '#c9d1d9',
  fontSize: 12,
  cursor: 'pointer',
  padding: 0,
  lineHeight: 1,
};
const MINI_DIVIDER = { width: 1, height: 18, background: '#3d444d', margin: '0 2px' };

const SWATCH = {
  width: 16,
  height: 16,
  borderRadius: 3,
  border: '1px solid #2a2e39',
  padding: 0,
  cursor: 'pointer',
  lineHeight: 0,
};

/** 图形的自动配色：日期范围偏蓝，日期与价格范围按涨跌红/绿，线段/射线用琥珀 */
const autoShapeColor = (shape) => {
  if (!shape) return '#ef5350';
  if (isLineMode(shape.mode) || isRectMode(shape.mode)) return '#f59e0b';
  if (shape.mode === 'date') return '#60a5fa';
  return (shape.pct || 0) >= 0 ? '#ef5350' : '#26a69a';
};

/** 画图工具（顺序即下拉菜单顺序） */
const DRAW_TOOLS = [
  { key: FORECAST_MODE.DATE_PRICE, label: '日期与价格范围', icon: 'box' },
  { key: FORECAST_MODE.DATE, label: '日期范围', icon: 'date' },
  { key: FORECAST_MODE.RECT, label: '矩形', icon: 'rect' },
  { key: FORECAST_MODE.SEGMENT, label: '线段', icon: 'segment' },
  { key: FORECAST_MODE.RAY, label: '射线', icon: 'ray' },
];

const DRAW_TOOL_LABEL = DRAW_TOOLS.reduce((acc, t) => ({ ...acc, [t.key]: t.label }), {});

/** 叠加大盘指数的下拉项（顺序即菜单顺序，最后一个「移除叠加」由菜单单独拼） */
const OVERLAY_PRESETS = [
  { code: '880003', label: '平均股价' },
  { code: '000001', label: '上证指数' },
  { code: '399006', label: '创业板指' },
  { code: '000688', label: '科创50' },
];

/** 预测交互各阶段的提示文案 */
const HINT_TEXT = {
  idle: '选择画图工具后点图开始',
  anchor: '在图上点击设置起点',
  range: '按住并拖动确定范围',
  confirm: '点击图表确认',
  done: '拖动圆点/方块手柄可微调；右键可退出画图',
};

export default function TradingViewChart({
  data,
  height = 800,
  stockCode,
  period = 'day',
  marketType = 'stock',
  markers = null,
  priceLines = null,
  overlaySeries = null,
  indexOverlay = null,
  indexOverlayOptions = [],
  indexOverlayCode = '',
  onIndexOverlayCodeChange = null,
  onIndexOverlayToggle = null,
  viewBars = 200,
  viewEnd = 0,
  onRequestMore = null,
  canLoadMore = false,
  loadingMore = false,
  showRps = true,
}) {
  const priceDec = marketType === 'etf' ? 3 : 2;

  const containerRef = useRef(null);
  const tooltipRef = useRef(null);
  const vLineRef = useRef(null);
  const dateLabelRef = useRef(null);
  const ctxRef = useRef({});

  // 最新 props / data 的 ref，供命令式函数读取，保证事件回调引用稳定
  const dataRef = useRef(data);
  dataRef.current = data;
  const annotRef = useRef({ markers, priceLines, overlaySeries });
  annotRef.current = { markers, priceLines, overlaySeries };
  // 叠加大盘指数（板块页用）：{ code, name, points: [{date, close}] }
  const indexOverlayRef = useRef(indexOverlay);
  indexOverlayRef.current = indexOverlay;
  const priceDecRef = useRef(priceDec);
  priceDecRef.current = priceDec;

  const pointerRef = useRef({ x: 0, y: 0 });
  const hoverTimeRef = useRef(null);
  const rafRef = useRef(0);
  const pendingParamRef = useRef(null);
  const dragRef = useRef(null);
  const placingModeRef = useRef(FORECAST_MODE.DATE_PRICE);
  // 拖拽结束后紧跟的那次 click 不能当成「确认」，用时间戳忽略掉
  const suppressClickUntilRef = useRef(0);
  /* 视图窗口（父组件分页用）：viewBars 初始可见根数，viewEnd 距末端的偏移 */
  const viewRef = useRef({ bars: viewBars, end: viewEnd });
  viewRef.current.bars = viewBars;
  /* 按需加载更早数据（父组件提供） */
  const moreRef = useRef({ onRequestMore: null, canLoadMore: false, loadingMore: false, lastAt: 0 });
  moreRef.current.onRequestMore = onRequestMore;
  moreRef.current.canLoadMore = canLoadMore;
  moreRef.current.loadingMore = loadingMore;
  // 可同时存在多个预测图形（多个「日期与价格范围」/「日期范围」/「线段」/「射线」）
  const forecastsRef = useRef([]);
  const activeIdRef = useRef(null);
  const seqRef = useRef(1);
  // 画图模式：null = 未进入；否则是该工具的模式值（画完一条即自动退出）
  const drawToolRef = useRef(null);
  // 正在画的那条线：{ id, model }（预览不写入 React state，只在 click 落定时同步）
  const pendingRef = useRef(null);
  // 画线起手点击的时间与位置：用来挡掉「同一次点击被 chart 触发两次」的抖动
  const lineStartClickRef = useRef({ at: 0, x: 0, y: 0 });
  // 画线期间挂在 window 上的 pointermove 句柄

  const [hoverRow, setHoverRow] = useState(null);
  const [forecasts, setForecasts] = useState([]);
  // 预测交互阶段：idle → anchor(点图放起点) → range(按住拖动画范围) → confirm(再点一下确认) → done
  const [phase, setPhase] = useState('idle');
  const [activeId, setActiveId] = useState(null);
  // 鼠标是否正压在某个画图图形上（压着图形时不弹 K 线数据提示框，见 m14391）
  const [overShape, setOverShape] = useState(false);
  const floatingRef = useRef(null);
  const toolbarRef = useRef(null);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [drawTool, setDrawTool] = useState(null);
  const [ctxMenu, setCtxMenu] = useState(null);
  const phaseRef = useRef('idle');
  const setPhaseBoth = useCallback((next) => {
    phaseRef.current = next;
    setPhase(next);
  }, []);

  forecastsRef.current = forecasts;

  /** 当前正在操作/最近一个未确认的图形（activeId 可能因时序没同步上，这里兜底） */
  const pickActiveShape = useCallback(() => {
    const list = forecastsRef.current;
    const id = activeIdRef.current;
    if (id !== null) {
      const found = list.find((s) => s.id === id);
      if (found) return found;
    }
    for (let i = list.length - 1; i >= 0; i--) {
      if (list[i].preview) return list[i];
    }
    return null;
  }, []);
  /** 悬浮操作栏当前操作的图形（严格按 activeId，不做兜底） */
  const floatShape = useMemo(() => forecasts.find((f) => f.id === activeId) || null, [forecasts, activeId]);

  /* 画图持久化：只有 commitShapes 一条写入路径（改 state + 落盘），避免漏存/误存 */
  const storageKeyRef = useRef('');
  const commitShapes = useCallback((next, opts = {}) => {
    const { persist = true } = opts;
    forecastsRef.current = next;
    setForecasts(next);
    if (persist) saveShapes(storageKeyRef.current, next);
  }, []);

  /** 范围框：把 bars 换算成终点交易日（保存跨周期后位置不跑偏的关键）。
   *  线条本来就有 endTime，原样返回；序列还没建好时也不动。 */
  const withEndTime = useCallback((shape) => {
    if (!shape || isLineMode(shape.mode) || isRectMode(shape.mode)) return shape;
    const times = ctxRef.current && ctxRef.current.built ? ctxRef.current.built.times : null;
    if (!times || !times.length) return shape;
    const aIdx = times.indexOf(shape.anchorTime);
    if (aIdx < 0) return shape;
    const bars = Math.max(0, Math.round(shape.bars || 0));
    const eIdx = Math.min(times.length - 1, aIdx + bars);
    return { ...shape, endTime: times[eIdx] };
  }, []);

  /** 原地更新某个图形（同时直接喂给对应 primitive，保证拖拽跟手） */
  const patchShape = useCallback((id, patch) => {
    const next = forecastsRef.current.map((s) => (s.id === id ? withEndTime({ ...s, ...patch }) : s));
    commitShapes(next);
    const prims = ctxRef.current.forecastPrimitives;
    const prim = prims && prims.get(id);
    if (prim) {
      const src = next.find((s) => s.id === id);
      prim.setModel(src ? { ...src, selected: src.id === activeIdRef.current } : null);
      prim.invalidate();
    }
  }, [commitShapes, withEndTime]);

  /** 删除某个图形 */
  const removeShape = useCallback(
    (id) => {
      const next = forecastsRef.current.filter((s) => s.id !== id);
      commitShapes(next);
      if (activeIdRef.current === id) {
        activeIdRef.current = null;
        setActiveId(null);
        setPhaseBoth('idle');
      }
    },
    [setPhaseBoth, commitShapes],
  );

  /** 悬浮操作栏定位：贴着选中图形的上边缘，越界则翻到下方（命令式写 transform，不进 state） */
  const positionFloating = useCallback(() => {
    const el = floatingRef.current;
    const ctx = ctxRef.current;
    const container = containerRef.current;
    if (!el) return;
    const hide = () => {
      el.style.opacity = '0';
      el.style.pointerEvents = 'none';
    };
    const id = activeIdRef.current;
    if (id === null) return hide();
    // 画图模式（选了工具 / 正在拉范围）下不出现，保持画面干净
    if (drawToolRef.current) return hide();
    if (phaseRef.current !== 'done' && phaseRef.current !== 'idle') return hide();
    const prim = ctx.forecastPrimitives && ctx.forecastPrimitives.get(id);
    if (!prim) return hide();
    const g = prim.geometry();
    if (!g) return hide();

    const w = el.offsetWidth || 320;
    const h = el.offsetHeight || 34;
    // timeScale().width() 有时返回 0（尤其主图 pane 还没完成布局），
    // 之前兜底成 800 会让「右半边」的图形被判成滚出视野 → 操作栏永远不出现（m14494）
    const paneW =
      (ctx.main && ctx.main.wrapper && ctx.main.wrapper.clientWidth) ||
      (ctx.main && ctx.main.chart.timeScale().width()) ||
      (container && container.clientWidth) ||
      800;
    const paneH =
      g.paneHeight ||
      (ctx.main && ctx.main.wrapper && ctx.main.wrapper.clientHeight) ||
      400;

    const boxLeft = Math.min(g.x0, g.x1);
    const boxRight = Math.max(g.x0, g.x1);
    // 图形整体滚出视野就藏起来
    if (boxRight < 0 || boxLeft > paneW) return hide();
    let x = Math.max(8, Math.min(boxLeft, paneW - w - 8));
    let y = Math.min(g.y0, g.y1) - h - 10;
    if (y < 6) y = Math.min(Math.max(g.y0, g.y1) + 10, paneH - h - 6);
    el.style.transform = `translate3d(${Math.round(x)}px, ${Math.round(y)}px, 0)`;
    el.style.opacity = '1';
    el.style.pointerEvents = 'auto';
  }, []);

  /* -------------------------------------------------- 工具：tooltip 定位（命令式，不进 state） */
  const positionTooltip = useCallback(() => {
    const el = tooltipRef.current;
    if (!el) return;
    const { x, y } = pointerRef.current;
    const w = el.offsetWidth || 240;
    const h = el.offsetHeight || 200;
    let left = x + 18;
    let top = y + 18;
    if (left + w > window.innerWidth - 8) left = Math.max(8, x - w - 18);
    if (top + h > window.innerHeight - 8) top = Math.max(8, y - h - 18);
    el.style.transform = `translate3d(${left}px, ${top}px, 0)`;
  }, []);

  useEffect(() => {
    if (hoverRow) positionTooltip();
  }, [hoverRow, positionTooltip]);

  /* -------------------------------------------------- 创建图表（只跑一次，或 height/精度变化时） */
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return undefined;

    // 大盘指数没有 RPS：把 RPS 的 20% 分给主图（+12%）与成交量（+8%）
    const ratio = showRps
      ? PANE_RATIO
      : { main: PANE_RATIO.main + 0.12, volume: PANE_RATIO.volume + 0.08, macd: PANE_RATIO.macd, rps: 0 };
    const mainH = Math.floor(height * ratio.main);
    const volH = Math.floor(height * ratio.volume);
    const macdH = Math.floor(height * ratio.macd);
    const rpsH = Math.floor(height * ratio.rps);

    const commonOpts = {
      layout: {
        background: { type: 'solid', color: AQ_STYLES.bg },
        textColor: COLOR.text,
        fontSize: 11,
        // 关闭左下角的 TradingView 徽标（默认 attributionLogo=true 会插一个 <a id="tv-attr-logo">）
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: AQ_STYLES.grid },
        horzLines: { color: AQ_STYLES.grid },
      },
      crosshair: {
        mode: 0,
        vertLine: { visible: false, labelVisible: false },
        horzLine: { color: '#758696', width: 1, style: 2, visible: true, labelVisible: false },
      },
      rightPriceScale: { visible: false },
      timeScale: { visible: false, fixLeftEdge: true, fixRightEdge: true, borderVisible: false },
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: true },
      handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
    };

    const panes = [];
    const createPane = (paneHeight, labelHtml) => {
      const wrapper = document.createElement('div');
      wrapper.style.position = 'relative';
      wrapper.style.width = '100%';
      wrapper.style.height = `${paneHeight}px`;
      el.appendChild(wrapper);
      const chart = createChart(wrapper, {
        ...commonOpts,
        width: wrapper.clientWidth || el.clientWidth || 600,
        height: paneHeight,
      });
      const label = document.createElement('div');
      label.style.position = 'absolute';
      label.style.top = '8px';
      label.style.left = '12px';
      label.style.zIndex = '3';
      label.style.fontSize = '11px';
      label.style.fontFamily = 'Consolas, Monaco, monospace';
      label.style.pointerEvents = 'none';
      label.style.lineHeight = '1.5';
      label.style.textShadow = '0 0 3px #131722';
      label.style.display = 'flex';
      label.style.gap = '10px';
      label.innerHTML = labelHtml;
      wrapper.appendChild(label);
      const pane = { wrapper, chart, label, heightPx: paneHeight };
      panes.push(pane);
      return pane;
    };

    const main = createPane(mainH, '');
    const volume = createPane(volH, '');
    const macd = createPane(macdH, '');
    const rps = showRps ? createPane(rpsH, '') : null;

    // 主图：K 线 + MA7 变色线
    const candleSeries = main.chart.addCandlestickSeries({
      upColor: AQ_STYLES.upColor,
      downColor: AQ_STYLES.downColor,
      borderUpColor: AQ_STYLES.borderUp,
      borderDownColor: AQ_STYLES.borderDown,
      wickUpColor: AQ_STYLES.wickUp,
      wickDownColor: AQ_STYLES.wickDown,
      priceFormat: { type: 'price', precision: priceDec, minMove: 1 / 10 ** priceDec },
      priceLineVisible: false,
      lastValueVisible: false,
    });
    const ma7Series = main.chart.addLineSeries({
      color: '#3b82f6',
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });

    /* 叠加大盘指数：独立价格轴（idx-overlay），压在主图下方 1/3，细虚线不抢戏 */
    const indexOverlaySeries = main.chart.addLineSeries({
      color: '#94a3b8',
      lineWidth: 1,
      lineStyle: 2, // dashed
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
      priceScaleId: 'idx-overlay',
      priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
    });
    main.chart.priceScale('idx-overlay').applyOptions({
      visible: false,
      borderVisible: false,
      scaleMargins: { top: 0.64, bottom: 0.04 },
    });

    // 成交量
    const volSeries = volume.chart.addHistogramSeries({
      priceLineVisible: false,
      lastValueVisible: false,
      priceFormat: {
        type: 'custom',
        formatter: (v) => {
          if (v >= 1e8) return (v / 1e8).toFixed(0) + '亿';
          if (v >= 1e4) return (v / 1e4).toFixed(0) + '万';
          return String(Math.round(v));
        },
      },
      priceScaleId: 'volume',
    });
    volume.chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.1, bottom: 0.1 } });
    const volMa5Series = volume.chart.addLineSeries({
      color: COLOR.volMa5,
      lineWidth: 1,
      priceScaleId: 'volume',
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    const volMa50Series = volume.chart.addLineSeries({
      color: COLOR.volMa50,
      lineWidth: 1,
      priceScaleId: 'volume',
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });

    // MACD
    const difSeries = macd.chart.addLineSeries({
      color: COLOR.dif,
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    const deaSeries = macd.chart.addLineSeries({
      color: COLOR.dea,
      lineWidth: 1,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    const macdHistSeries = macd.chart.addHistogramSeries({
      priceFormat: { type: 'price', precision: 4, minMove: 0.0001 },
      priceLineVisible: false,
      lastValueVisible: false,
    });

    // RPS
    const rpsSeries = rps
      ? {
        rps10: rps.chart.addLineSeries({ color: COLOR.rps10, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }),
        rps20: rps.chart.addLineSeries({ color: COLOR.rps20, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }),
        rps50: rps.chart.addLineSeries({ color: COLOR.rps50, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }),
        rps120: rps.chart.addLineSeries({ color: COLOR.rps120, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }),
        rps250: rps.chart.addLineSeries({ color: COLOR.rps250, lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }),
      }
      : {};

    // 统一关闭「价格线」与「最后值标签」：
    // lightweight-charts 默认会在每条序列最后一个数据点的高度画一条贯穿全宽的虚线
    // （颜色取自序列色/涨跌色），成交量柱状序列以前漏关，看起来像红绿虚线
    [
      candleSeries,
      ma7Series,
      indexOverlaySeries,
      volSeries,
      volMa5Series,
      volMa50Series,
      difSeries,
      deaSeries,
      macdHistSeries,
      ...Object.values(rpsSeries),
    ].forEach((s) => {
      try {
        s.applyOptions({ priceLineVisible: false, lastValueVisible: false });
      } catch (e) {
        /* ignore */
      }
    });

    // 预测图元挂在主图 K 线上（每个图形一个 primitive，支持多个并存）
    const forecastPrimitives = new Map();

    const ctx = ctxRef.current;
    Object.assign(ctx, {
      panes,
      main,
      volume,
      macd,
      rps,
      candleSeries,
      ma7Series,
      indexOverlaySeries,
      indexOverlayByTime: new Map(),
      volSeries,
      volMa5Series,
      volMa50Series,
      difSeries,
      deaSeries,
      macdHistSeries,
      rpsSeries,
      forecastPrimitives,
      mainChart: main.chart,
      rowByTime: new Map(),
      lastRow: null,
      priceLines: [],
      overlays: {},
      syncing: false,
      stackHeight: mainH + volH + macdH + rpsH,
    });

    /* ---------- 标签刷新 ---------- */
    const updateLabels = (timeKey) => {
      const rows = ctx.rowByTime;
      const row = timeKey ? rows.get(timeKey) : ctx.lastRow;
      const r = row || ctx.lastRow;
      if (!r) return;

      const dayColor = r.dayColor || 'blue';
      const colorLabel = dayColor === 'red' ? 'KD↑' : dayColor === 'green' ? 'KK↓' : '';
      const labelColor = dayColor === 'red' ? '#ef5350' : dayColor === 'green' ? '#22c55e' : '#3b82f6';
      const ov = ctx.indexOverlayByTime && ctx.indexOverlayByTime.get(r.time);
      main.label.innerHTML =
        `<span style="color:${labelColor}">MAXX:${fmt(r.ma7, priceDecRef.current)}</span>` +
        (colorLabel ? `<span style="color:${labelColor}">${colorLabel}</span>` : '') +
        (ov && ov.close != null
          ? `<span style="color:#94a3b8;font-weight:400">${ov.name}:${fmt(ov.close, 2)}</span>`
          : '');

      volume.label.innerHTML =
        `<span style="color:${COLOR.volMa5}">MA5:${fmtVol(r.volMa5)}</span>` +
        `<span style="color:${COLOR.volMa50}">MA50:${fmtVol(r.volMa50)}</span>`;

      macd.label.innerHTML =
        `<span style="color:${COLOR.dif}">DIF:${fmt(r.dif, 4)}</span>` +
        `<span style="color:${COLOR.dea}">DEA:${fmt(r.dea, 4)}</span>` +
        `<span style="color:${r.macd >= 0 ? '#ef5350' : '#26a69a'}">MACD:${fmt(r.macd, 4)}</span>`;

      if (rps) rps.label.innerHTML =
        `<span style="color:${COLOR.rps10}">RPS10:${r.rps10 ?? '-'}</span>` +
        `<span style="color:${COLOR.rps20}">RPS20:${r.rps20 ?? '-'}</span>` +
        `<span style="color:${COLOR.rps50}">RPS50:${r.rps50 ?? '-'}</span>` +
        `<span style="color:${COLOR.rps120}">RPS120:${r.rps120 ?? '-'}</span>` +
        `<span style="color:${COLOR.rps250}">RPS250:${r.rps250 ?? '-'}</span>`;
    };

    /* ---------- 叠加大盘指数（只取图表内已有日期，避免扩展时间轴） ---------- */
    const applyIndexOverlay = () => {
      const ov = indexOverlayRef.current;
      const byTime = new Map();
      if (!ov || !ov.points || !ov.points.length || !ctx.built) {
        ctx.indexOverlayByTime = byTime;
        indexOverlaySeries.setData([]);
        return;
      }
      const known = new Set(ctx.built.times);
      const rows = [];
      ov.points.forEach((p) => {
        const raw = p.date || p.trade_date;
        const key = toChartTime(raw);
        if (!key || !known.has(key)) return;
        const close = Number(p.close);
        if (!Number.isFinite(close) || close <= 0) return;
        rows.push({ time: key, value: close });
        byTime.set(key, { name: ov.name || '大盘', close });
      });
      rows.sort((a, b) => (a.time < b.time ? -1 : a.time > b.time ? 1 : 0));
      ctx.indexOverlayByTime = byTime;
      indexOverlaySeries.setData(rows);
    };
    ctx.applyIndexOverlay = applyIndexOverlay;

    /* ---------- 标注刷新（markers 会被 setData 清空，必须重挂） ---------- */
    const refreshAnnotations = () => {
      const { markers: mk, priceLines: pl, overlaySeries: ov } = annotRef.current;
      applyMarkers(candleSeries, mk);
      ctx.priceLines = applyPriceLines(candleSeries, ctx.priceLines, pl);
      ctx.overlays = applyOverlays(main.chart, ctx.overlays, ov);
    };

    /* ---------- 视图窗口（父组件分页 / 首屏定位用） ---------- */
    const applyWindowToView = () => {
      const b = ctx.built;
      if (!b || b.times.length < 2) return;
      const total = b.times.length;
      const end = Math.max(0, Math.min(viewRef.current.end || 0, total - 1));
      const last = total - 1 - end;
      const bars = Math.max(20, viewRef.current.bars || 200);
      const from = Math.max(0, last - bars + 1);
      const to = Math.max(from + 1, last);
      main.chart.timeScale().setVisibleLogicalRange({ from, to });
    };
    ctx.applyWindowToView = applyWindowToView;

    /* ---------- 数据写入（数据变化时唯一要跑的重活） ---------- */
    const applyData = () => {
      const built = buildChartData(dataRef.current);
      const prev = ctx.built;
      const prevLen = prev ? prev.times.length : 0;
      const nextLen = built.times.length;
      const sameTimes =
        !!(prev && prevLen === nextLen && prev.times.every((t, i) => t === built.times[i]));
      const appended =
        !!(prev && prevLen && nextLen === prevLen + 1 && prev.times.every((t, i) => t === built.times[i]));
      const prepended =
        !!(
          prev &&
          prevLen &&
          nextLen > prevLen &&
          prev.times[prevLen - 1] === built.times[nextLen - 1] &&
          prev.times[0] !== built.times[0]
        );
      const added = prepended ? nextLen - prevLen : 0;
      const tsNow = main.chart.timeScale();
      const rangeBefore = tsNow.getVisibleLogicalRange();

      ctx.built = built;
      ctx.rowByTime = buildRowIndex(built);
      ctx.lastRow = built.times.length ? ctx.rowByTime.get(built.times[built.times.length - 1]) : null;

      candleSeries.setData(built.candles);
      ma7Series.setData(built.ma7Data);
      volSeries.setData(built.volumes);
      volMa5Series.setData(built.volMa5Data);
      volMa50Series.setData(built.volMa50Data);
      difSeries.setData(built.macdRows.map((m) => ({ time: m.time, value: m.dif })));
      deaSeries.setData(built.macdRows.map((m) => ({ time: m.time, value: m.dea })));
      macdHistSeries.setData(
        built.macdRows.map((m) => ({
          time: m.time,
          value: m.macd,
          color: m.macd >= 0 ? AQ_STYLES.upColor : AQ_STYLES.downColor,
        }))
      );
      if (rpsSeries.rps10) {
        rpsSeries.rps10.setData(built.rpsSeries.rps10);
        rpsSeries.rps20.setData(built.rpsSeries.rps20);
        rpsSeries.rps50.setData(built.rpsSeries.rps50);
        rpsSeries.rps120.setData(built.rpsSeries.rps120);
        rpsSeries.rps250.setData(built.rpsSeries.rps250);
      }

      refreshAnnotations();
      applyIndexOverlay();
      updateLabels(ctx.lastRow ? ctx.lastRow.time : null);

      // 预测图元：同步时间轴索引与价格边界（对所有并存图形广播）
      let lo = Infinity;
      let hi = -Infinity;
      for (let i = 0; i < built.candles.length; i++) {
        const c = built.candles[i];
        if (c.low < lo) lo = c.low;
        if (c.high > hi) hi = c.high;
      }
      forecastPrimitives.forEach((prim, id) => {
        prim.setTimes(built.times);
        if (Number.isFinite(lo) && Number.isFinite(hi)) {
          prim.setPriceBounds(lo, hi, priceDecRef.current);
        }
        const src = forecastsRef.current.find((s) => s.id === id);
        prim.setModel(src ? { ...src, selected: src.id === activeIdRef.current } : null);
      });
      ctx.priceBounds = Number.isFinite(lo) && Number.isFinite(hi) ? { lo, hi } : null;

      /* ---- 视图保持 ----
         1) 同一段数据（只是数值刷新）或尾部新增一根 → 完全不动，保留用户的缩放/平移
         2) 头部追加了更早的数据（按需加载历史）：
            - 用户已经贴到左边界 → 不补偿，让新数据自然滑进来
            - 否则按新增根数补偿逻辑索引，画面不跳动
         3) 其余（首屏 / 切标的 / 切周期）→ 定位到末端窗口 */
      if (!prev || !prevLen) {
        applyWindowToView();
      } else if (sameTimes || appended) {
        /* 保持不动 */
      } else if (prepended) {
        try {
          if (rangeBefore) {
            const span = Math.max(8, rangeBefore.to - rangeBefore.from);
            const atLeft = rangeBefore.from <= 2;
            const wasAll = span >= prevLen - 2; // 之前就是「全部显示」
            // 原本全部显示 → 继续保持全部显示（新数据自动纳入视野）
            // 贴左边界 → 顺势滑进新加载的历史（正好接在原左边界之前，跨度不变）
            // 否则 → 按新增根数补偿逻辑索引，画面完全不动
            let from = rangeBefore.from + added;
            let to = rangeBefore.to + added;
            if (atLeft && wasAll) {
              from = 0;
              to = nextLen - 1;
            } else if (atLeft) {
              from = Math.max(0, added - span);
              to = from + span - 1;
            }
            tsNow.setVisibleLogicalRange({
              from: Math.max(0, from),
              to: Math.min(nextLen - 1, Math.max(to, from + 1)),
            });
          }
        } catch (e) {
          /* ignore */
        }
      } else {
        applyWindowToView();
      }
    };
    ctx.applyData = applyData;
    ctx.updateLabels = updateLabels;

    /* ---------- 时间轴同步（先比较再 set，自终止） ---------- */
    const syncFrom = (srcChart) => {
      if (ctx.syncing) return;
      const range = srcChart.timeScale().getVisibleLogicalRange();
      if (!range) return;
      ctx.syncing = true;
      try {
        panes.forEach((p) => {
          if (p.chart === srcChart) return;
          const cur = p.chart.timeScale().getVisibleLogicalRange();
          if (cur && Math.abs(cur.from - range.from) < 1e-6 && Math.abs(cur.to - range.to) < 1e-6) return;
          p.chart.timeScale().setVisibleLogicalRange(range);
        });
      } finally {
        ctx.syncing = false;
      }
    };

    /* ---------- 贴到左边界时按需拉更早的历史 ---------- */
    const maybeRequestMore = () => {
      const st = moreRef.current;
      if (!st.canLoadMore || st.loadingMore) return;
      const range = main.chart.timeScale().getVisibleLogicalRange();
      if (!range) return;
      if (range.from > 12) return; // 还没贴近最左侧
      // 整段数据都在视野里（初始窗口 = 已加载全部，或用户缩到最小）：此时不是「拉到左边」，
      // 不能再自动补更早的数据，否则会把 200 根周线变成「从 IPO 画到现在」。
      const total = ctxRef.current && ctxRef.current.built ? ctxRef.current.built.times.length : 0;
      const span = range.to - range.from;
      if (total > 0 && span >= total - 3) return;
      const now = Date.now();
      if (now - st.lastAt < 800) return; // 防抖，避免一次拖动连续触发
      st.lastAt = now;
      if (typeof st.onRequestMore === 'function') st.onRequestMore();
    };

    /* ---------- 十字光标 ---------- */
    const flushCrosshair = () => {
      rafRef.current = 0;
      const param = pendingParamRef.current;
      pendingParamRef.current = null;

      const timeKey = param ? timeToKey(param.time) : null;
      const vLine = vLineRef.current;
      const dateLabel = dateLabelRef.current;

      if (!timeKey) {
        if (vLine) vLine.style.display = 'none';
        if (dateLabel) dateLabel.style.display = 'none';
        if (hoverTimeRef.current !== null) {
          hoverTimeRef.current = null;
          setHoverRow(null);
        }
        return;
      }

      const x = main.chart.timeScale().timeToCoordinate(timeKey);
      if (vLine && x !== null && x !== undefined) {
        vLine.style.display = 'block';
        vLine.style.transform = `translate3d(${x}px, 0, 0)`;
      }

      // 只有换了 K 线才触发 React 渲染
      if (timeKey !== hoverTimeRef.current) {
        hoverTimeRef.current = timeKey;
        const row = ctx.rowByTime.get(timeKey) || null;
        setHoverRow(row);
        updateLabels(timeKey);
        if (dateLabel && row) {
          const sign = row.chgPct >= 0 ? '+' : '';
          const chgColor = row.chgPct >= 0 ? '#ef5350' : '#26a69a';
          dateLabel.innerHTML =
            `<span>${formatDateForDisplay(row.time)}</span>` +
            `<span style="color:${chgColor};margin-left:4px">${sign}${row.chgPct.toFixed(2)}%</span>`;
        }
      }

      if (dateLabel && x !== null && x !== undefined) {
        dateLabel.style.display = 'block';
        dateLabel.style.transform = `translate3d(${x}px, 0, 0) translateX(-50%)`;
      }

      // 正在画线 → 终点跟着十字光标走
    };

    const onCrosshair = (param) => {
      pendingParamRef.current = param;
      if (!rafRef.current) rafRef.current = requestAnimationFrame(flushCrosshair);
    };

    let rafFloat = 0;
    // 可视区变了（缩放/平移/逐根移动）→ 图元缓存的屏幕坐标全部作废，否则框会停在原地
    const refreshForecastGeometry = () => {
      forecastPrimitives.forEach((prim) => {
        try {
          prim.invalidate();
        } catch (e) {
          /* ignore */
        }
      });
    };
    ctx.refreshForecastGeometry = refreshForecastGeometry;
    const scheduleFloat = () => {
      if (rafFloat) return;
      rafFloat = requestAnimationFrame(() => {
        rafFloat = 0;
        refreshForecastGeometry();
        positionFloating();
      });
    };

    panes.forEach((p) => {
      p.chart.timeScale().subscribeVisibleLogicalRangeChange(() => {
        syncFrom(p.chart);
        scheduleFloat();
        if (p === main) maybeRequestMore();
      });
      p.chart.subscribeCrosshairMove(onCrosshair);
    });

    /* ---------- 点击交互：放起点 / 确认范围 ---------- */
    const onClick = (param) => {
      /* ---------- 画图模式：线段 / 射线（点两下画一条，画完继续等下一条） ---------- */
      const tool = drawToolRef.current;
      if (tool && (isLineMode(tool) || isRectMode(tool))) {
        if (!param.point) return;
        const lprice = candleSeries.coordinateToPrice(param.point.y);
        if (lprice === null || lprice === undefined || !Number.isFinite(lprice)) return;
        const ltime = timeToKey(param.time);
        const point = param.point;
        const nowAt = Date.now();
        // 线段与射线同一套逻辑：两个点都必须落在真实交易日上
        if (!ltime) return;
        const pendingShape = pendingRef.current;
        if (!pendingShape) {
          const id = seqRef.current++;
          lineStartClickRef.current = {
            at: nowAt,
            x: point ? point.x : 0,
            y: point ? point.y : 0,
          };
          const shape = {
            id,
            mode: tool,
            anchorTime: ltime,
            anchorPx: { x: point.x, y: point.y },
            anchorPrice: Number(lprice.toFixed(priceDecRef.current)),
            endTime: ltime,
            endPx: { x: point.x, y: point.y },
            endPrice: Number(lprice.toFixed(priceDecRef.current)),
            preview: true,
            color: '#f59e0b',
            lineWidth: 1,
            lineStyle: 'solid',
            opacity: 1,
            locked: false,
          };
          commitShapes([...forecastsRef.current, shape], { persist: false });
          activeIdRef.current = id;
          setActiveId(id);
          pendingRef.current = { id, model: shape };
          return;
        }
        // 起手后极短时间内、同一位置的第二次 click 属于同一次点击的重复派发，直接忽略
        const startClick = lineStartClickRef.current;
        const moved =
          !point || Math.hypot(point.x - startClick.x, point.y - startClick.y) > 3;
        if (nowAt - startClick.at < 350 && !moved) return;

        // 终点还没拉开（零长度）也忽略，避免落下一个孤零零的点
        const zeroLength =
          (pendingShape.model.endTime || null) === (pendingShape.model.anchorTime || null) &&
          pendingShape.model.endPrice === pendingShape.model.anchorPrice;
        if (zeroLength && moved === false) return;

        // 第二次点击落定；画完立即退出画图模式（不连续绘制），并选中刚画的这条方便调样式
        const done = {
          endTime: ltime,
          endPx: { x: point.x, y: point.y },
          endPrice: Number(lprice.toFixed(priceDecRef.current)),
          preview: false,
        };
        pendingShape.model = { ...pendingShape.model, ...done };
        patchShape(pendingShape.id, done);
        pendingRef.current = null;
        drawToolRef.current = null;
        setDrawTool(null);
        activeIdRef.current = pendingShape.id;
        setActiveId(pendingShape.id);
        setPhaseBoth('done');
        return;
      }

      const current = phaseRef.current;

      // 阶段一：点击落起点（先只画一个小点）
      if (current === 'anchor') {
        const timeKey = timeToKey(param.time);
        if (!timeKey || !param.point) return;
        const price = candleSeries.coordinateToPrice(param.point.y);
        if (price === null || price === undefined || !Number.isFinite(price)) return;
        const id = seqRef.current++;
        const shape = {
          id,
          mode: placingModeRef.current,
          anchorTime: timeKey,
          anchorPrice: price,
          bars: 0,
          pct: 0,
          preview: true,
          color: null, // null = 按涨跌自动（红/绿），日期范围默认蓝
          lineWidth: 1,
          lineStyle: 'solid',
          opacity: 1,
          locked: false,
        };
        const next = [...forecastsRef.current, shape];
        commitShapes(next);
        activeIdRef.current = id;
        setActiveId(id);
        setPhaseBoth('range');
        return;
      }

      // 阶段三：拖动结束后的那次 click 直接忽略（它和 mouseup 是同一个动作）
      if (Date.now() < suppressClickUntilRef.current) return;

      // 阶段四：确认，落定当前图形（range 阶段只用鼠标划过也能直接确认）
      if (current === 'confirm' || current === 'range') {
        const cur = pickActiveShape();
        if (!cur || (cur.bars || 0) < 1) return;
        patchShape(cur.id, {
          bars: Math.round(cur.bars),
          pct: cur.mode === FORECAST_MODE.DATE_PRICE ? cur.pct : 0,
          preview: false,
        });
        // 落定即选中：悬浮操作栏立刻出现，用户可以连续调样式/删除（m14391）
        activeIdRef.current = cur.id;
        setActiveId(cur.id);
        setPhaseBoth('done');
      }
    };
    main.chart.subscribeClick(onClick);

    /* ---------- 自适应宽度 ---------- */
    let rafSize = 0;
    let lastWidth = el.clientWidth;
    const ro = new ResizeObserver(() => {
      if (rafSize) return;
      rafSize = requestAnimationFrame(() => {
        rafSize = 0;
        const w = el.clientWidth;
        if (!w || w === lastWidth) return;
        lastWidth = w;
        panes.forEach((p) => p.chart.applyOptions({ width: w }));
        refreshForecastGeometry();
        positionFloating();
      });
    });
    ro.observe(el);

    // 首次渲染
    applyData();

    return () => {
      if (rafSize) cancelAnimationFrame(rafSize);
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
      rafRef.current = 0;
      if (rafFloat) cancelAnimationFrame(rafFloat);
      ro.disconnect();
      forecastPrimitives.forEach((prim) => {
        try {
          candleSeries.detachPrimitive(prim);
        } catch (e) {
          /* ignore */
        }
      });
      forecastPrimitives.clear();
      panes.forEach((p) => {
        try {
          p.chart.remove();
        } catch (e) {
          /* ignore */
        }
      });
      el.innerHTML = '';
      Object.keys(ctxRef.current).forEach((k) => {
        delete ctxRef.current[k];
      });
    };
    // 仅在尺寸/价格精度/叠加开关变化时重建图层，其余状态由下方增量 effect 处理
  }, [height, priceDec, positionFloating, showRps]);

  /* -------------------------------------------------- 数据变化：只 setData，不重建 */
  useEffect(() => {
    const ctx = ctxRef.current;
    if (ctx.applyData) ctx.applyData();
  }, [data]);

  /* -------------------------------------------------- 叠加大盘指数变化：只改叠加线 */
  useEffect(() => {
    const ctx = ctxRef.current;
    if (ctx.applyIndexOverlay) {
      ctx.applyIndexOverlay();
      ctx.updateLabels?.(hoverTimeRef.current);
    }
  }, [indexOverlay]);

  /* -------------------------------------------------- 父组件翻页：把可视窗口定位到指定位置 */
  useEffect(() => {
    const ctx = ctxRef.current;
    if (ctx.applyWindowToView) ctx.applyWindowToView();
  }, [viewEnd, viewBars]);

  /* -------------------------------------------------- 标注变化 */
  const markerKey = useMemo(() => JSON.stringify(markers || null), [markers]);
  const priceLineKey = useMemo(() => JSON.stringify(priceLines || null), [priceLines]);
  const overlayKey = useMemo(() => JSON.stringify(overlaySeries || null), [overlaySeries]);

  useEffect(() => {
    const ctx = ctxRef.current;
    if (!ctx.candleSeries) return;
    applyMarkers(ctx.candleSeries, annotRef.current.markers);
  }, [markerKey, data]);

  useEffect(() => {
    const ctx = ctxRef.current;
    if (!ctx.candleSeries) return;
    ctx.priceLines = applyPriceLines(ctx.candleSeries, ctx.priceLines, annotRef.current.priceLines);
  }, [priceLineKey, data]);

  useEffect(() => {
    const ctx = ctxRef.current;
    if (!ctx.mainChart) return;
    ctx.overlays = applyOverlays(ctx.mainChart, ctx.overlays, annotRef.current.overlaySeries);
  }, [overlayKey, data]);

  /* -------------------------------------------------- 预测图形同步（按 id 增删 primitive） */
  useEffect(() => {
    const ctx = ctxRef.current;
    if (!ctx.candleSeries || !ctx.forecastPrimitives) return;
    const map = ctx.forecastPrimitives;
    const alive = new Set(forecasts.map((f) => f.id));

    // 删除已不存在的图形
    Array.from(map.keys()).forEach((id) => {
      if (alive.has(id)) return;
      const prim = map.get(id);
      map.delete(id);
      try {
        ctx.candleSeries.detachPrimitive(prim);
      } catch (e) {
        /* ignore */
      }
    });

    // 新增 + 更新
    const built = ctx.built;
    forecasts.forEach((f) => {
      let prim = map.get(f.id);
      if (!prim) {
        prim = new ForecastPrimitive();
        ctx.candleSeries.attachPrimitive(prim);
        map.set(f.id, prim);
        if (built) {
          prim.setTimes(built.times);
          if (ctx.priceBounds) {
            prim.setPriceBounds(ctx.priceBounds.lo, ctx.priceBounds.hi, priceDecRef.current);
          }
        }
      }
      prim.setModel({ ...f, selected: f.id === activeIdRef.current });
      prim.invalidate();
    });
  }, [forecasts, activeId, height, priceDec]);

  // 选中项变化 → 刷新高亮（不动数据，只重画）
  useEffect(() => {
    const ctx = ctxRef.current;
    if (!ctx.forecastPrimitives) return;
    ctx.forecastPrimitives.forEach((prim, id) => {
      const src = forecastsRef.current.find((s) => s.id === id);
      if (!src) return;
      prim.setModel({ ...src, selected: id === activeId });
      prim.invalidate();
    });
  }, [activeId]);

  // 换选中项就收起色板
  useEffect(() => {
    setPaletteOpen(false);
  }, [activeId]);

  // 选中项/数据变化 → 重新摆放悬浮操作栏
  useEffect(() => {
    const raf = requestAnimationFrame(positionFloating);
    return () => cancelAnimationFrame(raf);
  }, [activeId, forecasts, phase, positionFloating]);

  // 注：切标的/切周期的图形切换统一由「载入 effect」负责。
  // 这里不能再挂「清空」effect —— 它与载入 effect 的执行顺序不确定，会把刚恢复的图形清掉。

  /* -------------------------------------------------- 鼠标移动（只有 tooltip 定位，不进 state） */
  /** 把鼠标位置换算成「多少根 / 涨跌%」，用于 range 阶段的实时预览 */
  const updateRangePreview = useCallback(
    (clientX, clientY) => {
      const ctx = ctxRef.current;
      const container = containerRef.current;
      const shape = pickActiveShape();
      if (!shape || !ctx.forecastPrimitives || !container || !ctx.candleSeries) return;
      const prim = ctx.forecastPrimitives.get(shape.id);
      if (!prim) return;
      const g = prim.geometry();
      if (!g) return;

      // 用主图自身的坐标系 + 逻辑坐标换算，和「点击落点」走同一套映射，
      // 这样拖动边界的竖线正好压在鼠标上（之前用 pxPerBar 估算会偏右几个像素）
      const rect = ctx.main.wrapper.getBoundingClientRect();
      const mx = clientX - rect.left;
      const my = clientY - rect.top;
      const ts = ctx.main.chart.timeScale();
      const times = ctx.built ? ctx.built.times : [];
      const aIdx = times.indexOf(shape.anchorTime);
      const logical = ts.coordinateToLogical(mx);
      if (aIdx < 0 || logical === null || logical === undefined || !times.length) return;
      const eIdx = Math.max(aIdx + 1, Math.min(times.length - 1, Math.round(logical)));
      const bars = Math.max(1, eIdx - aIdx);
      const endTime = times[eIdx];

      let pct = 0;
      if (shape.mode === FORECAST_MODE.DATE_PRICE) {
        const price = ctx.candleSeries.coordinateToPrice(my);
        if (price && Number.isFinite(price) && shape.anchorPrice) {
          pct = Number((((price - shape.anchorPrice) / shape.anchorPrice) * 100).toFixed(2));
        }
      }
      if (bars === shape.bars && pct === shape.pct && endTime === shape.endTime) return;
      patchShape(shape.id, { bars, pct, endTime, preview: true });
    },
    [patchShape, pickActiveShape],
  );

  const rangeRafRef = useRef(0);
  const rangePointRef = useRef(null);

  const scheduleRangePreview = useCallback(
    (clientX, clientY) => {
      rangePointRef.current = { clientX, clientY };
      if (rangeRafRef.current) return;
      rangeRafRef.current = requestAnimationFrame(() => {
        rangeRafRef.current = 0;
        const p = rangePointRef.current;
        if (p) updateRangePreview(p.clientX, p.clientY);
      });
    },
    [updateRangePreview],
  );

  /** 画线预览：容器 mousemove → 主图逻辑坐标 → (交易日/索引, 价格)
   *  线段吸附到最近的交易日；射线允许小数索引、也可以落到最后一根之后（右侧空白区） */
  const updateLinePreviewAt = useCallback((clientX, clientY) => {
    const ctx = ctxRef.current;
    const pending = pendingRef.current;
    if (!pending || !ctx.main || !ctx.candleSeries) return;
    const rect = ctx.main.wrapper.getBoundingClientRect();
    const x = clientX - rect.left;
    const y = clientY - rect.top;
    const price = ctx.candleSeries.coordinateToPrice(y);
    if (price === null || price === undefined || !Number.isFinite(price) || price <= 0) return;
    const ts = ctx.main.chart.timeScale();
    const logical = ts.coordinateToLogical(x);
    if (logical === null || logical === undefined || !Number.isFinite(logical)) return;
    const times = ctx.built ? ctx.built.times : [];
    const last = times.length - 1;
    if (last < 0) return;
    const prim = ctx.forecastPrimitives && ctx.forecastPrimitives.get(pending.id);
    if (!prim) return;
    const nextPrice = Number(price.toFixed(priceDecRef.current));
    const idx = Math.max(0, Math.min(last, Math.round(logical)));
    const timeKey = times[idx];
    if (!timeKey) return;
    const next = { ...pending.model, endTime: timeKey, endPx: { x, y }, endPrice: nextPrice };
    if (next.endTime === pending.model.endTime && nextPrice === pending.model.endPrice) return;
    pending.model = next;
    prim.setModel({ ...next, selected: true, preview: true });
    prim.invalidate();
  }, []);


  /** 鼠标是否压在某个图形上：压着就把 K 线数据提示框藏掉（图形数量很少，逐个 hitTest 足够快） */
  const updateOverShape = useCallback((clientX, clientY) => {
    const ctx = ctxRef.current;
    const prims = ctx.forecastPrimitives;
    const container = containerRef.current;
    if (!prims || !container) return;
    let hit = false;
    if (prims.size > 0 && prims.size <= 12) {
      const rect = (ctx.main && ctx.main.wrapper ? ctx.main.wrapper : container).getBoundingClientRect();
      const x = clientX - rect.left;
      const y = clientY - rect.top;
      for (const prim of prims.values()) {
        if (prim.hitTest(x, y)) { hit = true; break; }
      }
    }
    if (hit !== overShape) setOverShape(hit);
  }, [overShape]);

  const handleMouseMove = useCallback(
    (e) => {
      pointerRef.current = { x: e.clientX, y: e.clientY };
      updateOverShape(e.clientX, e.clientY);
      if (tooltipRef.current) positionTooltip();
      // 画线：鼠标移动即更新终点（线段吸附交易日，射线允许落到右侧空白区）
      if (pendingRef.current) updateLinePreviewAt(e.clientX, e.clientY);
      // range 阶段：鼠标移动即实时预览范围（不需要按住也能看到动态效果）
      if (phaseRef.current === 'range' && !dragRef.current) scheduleRangePreview(e.clientX, e.clientY);
    },
    [positionTooltip, scheduleRangePreview, updateLinePreviewAt, updateOverShape]
  );

  const handleMouseLeave = useCallback(() => {
    hoverTimeRef.current = null;
    setHoverRow(null);
    if (overShape) setOverShape(false);
    if (vLineRef.current) vLineRef.current.style.display = 'none';
    if (dateLabelRef.current) dateLabelRef.current.style.display = 'none';
  }, [overShape]);

  /* -------------------------------------------------- 预测：工具栏与拖拽 */
  /** 开始画一个新图形：进入 anchor 阶段，等用户点图落起点 */
  const startPlacing = useCallback(
    (mode) => {
      // 丢掉上一个没拖出范围的空图形，避免留下孤立小点
      const kept = forecastsRef.current.filter((s) => !(s.preview && (s.bars || 0) < 1));
      if (kept.length !== forecastsRef.current.length) commitShapes(kept, { persist: false });
      placingModeRef.current = mode;
      activeIdRef.current = null;
      setActiveId(null);
      setPhaseBoth('anchor');
    },
    [setPhaseBoth],
  );

  /** 取消当前未完成的图形，回到 idle */
  const cancelPlacing = useCallback(() => {
    const id = activeIdRef.current;
    if (id !== null) {
      const next = forecastsRef.current.filter((s) => s.id !== id);
      commitShapes(next, { persist: false });
      activeIdRef.current = null;
      setActiveId(null);
    }
    setPhaseBoth('idle');
  }, [setPhaseBoth]);

  const clearForecast = useCallback(() => {
    commitShapes([]);
    activeIdRef.current = null;
    setActiveId(null);
    setPhaseBoth('idle');
  }, [setPhaseBoth]);

  /* -------------------------------------------------- 画图模式（线段 / 射线，画一条即退出） */

  /** 丢掉还没落定的预览图形 */
  /** 已是有效跨度的范围框（预览态）直接落定，避免切工具/退出时被当成「未完成」丢掉 */
  const commitPendingBox = useCallback(() => {
    const list = forecastsRef.current;
    const boxes = list.filter(
      (s) => !isLineMode(s.mode) && !isRectMode(s.mode) && s.preview && (s.bars || 0) >= 1,
    );
    if (!boxes.length) return;
    const next = list.map((s) =>
      boxes.some((b) => b.id === s.id)
        ? {
            ...s,
            bars: Math.round(s.bars),
            pct: s.mode === FORECAST_MODE.DATE_PRICE ? s.pct : 0,
            preview: false,
          }
        : s,
    );
    commitShapes(next);
    boxes.forEach((b) => {
      const prim = ctxRef.current.forecastPrimitives && ctxRef.current.forecastPrimitives.get(b.id);
      if (prim) {
        prim.setModel({ ...next.find((x) => x.id === b.id), selected: false });
        prim.invalidate();
      }
    });
  }, [commitShapes]);

  const dropPending = useCallback(() => {
    pendingRef.current = null;
    const kept = forecastsRef.current.filter((s) => !s.preview);
    if (kept.length !== forecastsRef.current.length) commitShapes(kept, { persist: false });
  }, [commitShapes]);

  /** 退出画图模式：清掉未完成的预览，回到普通浏览态 */
  const exitDrawing = useCallback(() => {
    commitPendingBox();
    dropPending();
    drawToolRef.current = null;
    setDrawTool(null);
    activeIdRef.current = null;
    setActiveId(null);
    setPhaseBoth('idle');
  }, [commitPendingBox, dropPending, setPhaseBoth]);

  /** 选中某个画图工具：线段/射线进入绘制模式（画一条即退出），范围框沿用原来的三步流程 */
  const startTool = useCallback(
    (mode) => {
      setCtxMenu(null);
      // 切工具前先把「已拖出跨度的范围框」落定，否则会被 dropPending 当成预览丢掉
      commitPendingBox();
      // 进入绘制模式先取消选中：否则上一个图形的悬浮操作栏会留在图上
      activeIdRef.current = null;
      setActiveId(null);
      if (isLineMode(mode) || isRectMode(mode)) {
        dropPending();
        activeIdRef.current = null;
        setActiveId(null);
        setPhaseBoth('idle');
        drawToolRef.current = mode;
        setDrawTool(mode);
        return;
      }
      drawToolRef.current = null;
      setDrawTool(null);
      startPlacing(mode);
    },
    [commitPendingBox, dropPending, setPhaseBoth, startPlacing]
  );

  /* -------------------------------------------------- 图形持久化（localStorage，键：stock-000000-1） */
  const storageKey = useMemo(() => storageKeyFor(marketType, stockCode, period), [marketType, stockCode, period]);

  // 载入：切标的 / 切周期时换成那条图自己那份画图（载入不落盘）
  useEffect(() => {
    const restored = hydrateShapes(loadShapes(storageKey, { marketType, code: stockCode, period }));
    seqRef.current = restored.length + 1;
    commitShapes(restored, { persist: false });
    activeIdRef.current = null;
    setActiveId(null);
    pendingRef.current = null;
    setCtxMenu(null);
    setPhaseBoth('idle');
  }, [storageKey, marketType, stockCode, period, commitShapes, setPhaseBoth]);

  storageKeyRef.current = storageKey;

  // 失焦 / 页面隐藏 / 关闭前再存一次（保险，正常路径已由 commitShapes 落盘）
  useEffect(() => {
    const flush = () => saveShapes(storageKeyRef.current, forecastsRef.current);
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') flush();
    };
    window.addEventListener('blur', flush);
    window.addEventListener('pagehide', flush);
    window.addEventListener('beforeunload', flush);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('blur', flush);
      window.removeEventListener('pagehide', flush);
      window.removeEventListener('beforeunload', flush);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, []);

  /* -------------------------------------------------- 视图缩放 / 平移（按钮控制） */
  const withTimeScale = useCallback((fn) => {
    const ctx = ctxRef.current;
    if (!ctx || !ctx.main) return;
    const ts = ctx.main.chart.timeScale();
    const range = ts.getVisibleLogicalRange();
    if (!range) return;
    fn(ts, range);
  }, []);

  // 缩放一律以「当前屏最右一根柱子」为基准：右边界不动，左边界伸缩
  const zoomView = useCallback(
    (factor) => {
      withTimeScale((ts, range) => {
        const span = Math.max(1, range.to - range.from);
        const anchor = range.to; // 最右一根
        const next = Math.min(1200, Math.max(8, span * factor));
        ts.setVisibleLogicalRange({ from: anchor - next + 1, to: anchor });
      });
    },
    [withTimeScale]
  );

  // dir = -1 往前看一根（更早的日期），+1 往后看一根
  const panView = useCallback(
    (dir) => {
      withTimeScale((ts, range) => {
        ts.setVisibleLogicalRange({ from: range.from + dir, to: range.to + dir });
      });
    },
    [withTimeScale]
  );

  /** 拖拽某个图形的某个手柄 */
  const beginDrag = useCallback((id, handle, e) => {
    const ctx = ctxRef.current;
    const prims = ctx.forecastPrimitives;
    const container = containerRef.current;
    const prim = prims && prims.get(id);
    const shape = forecastsRef.current.find((s) => s.id === id);
    if (!prim || !container || !shape) return;
    const g = prim.geometry();
    if (!g) return;

    const rect = ctx.main.wrapper.getBoundingClientRect();
    const times = ctx.built ? ctx.built.times : [];
    const startPrice = ctx.candleSeries ? ctx.candleSeries.coordinateToPrice(e.clientY - rect.top) : null;
    dragRef.current = {
      id,
      handle,
      rect,
      x0: g.x0,
      pxPerBar: g.pxPerBar || 8,
      model: { ...shape },
      // 注意：onMove 里的 mx/my 是「相对主图」的坐标，起点也必须换算成同一坐标系，
      // 否则平移会差一个 rect.left（表现为鼠标和框不在同一像素点，m14503）
      startX: e.clientX - rect.left,
      startY: e.clientY - rect.top,
      startClientX: e.clientX,
      startClientY: e.clientY,
      startIdx: times.indexOf(shape.anchorTime),
      startEndIdx: shape.endTime ? times.indexOf(shape.endTime) : -1,
      startPrice: Number.isFinite(startPrice) ? startPrice : null,
      startAnchorPrice: shape.anchorPrice,
      startEndPrice: Number(shape.endPrice) || null,
      moved: false,
    };

    let rafId = 0;
    let latest = null;

    const onMove = (ev) => {
      const d = dragRef.current;
      if (!d) return;
      if (!d.moved && Math.abs(ev.clientX - d.startClientX) + Math.abs(ev.clientY - d.startClientY) > 3) {
        d.moved = true;
      }
      latest = ev;
      if (rafId) return;
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        if (!latest) return;
        const mx = latest.clientX - d.rect.left;
        const my = latest.clientY - d.rect.top;
        const next = { ...d.model };
        if (d.handle === 'anchor') {
          const ts = ctx.mainChart.timeScale();
          const logical = ts.coordinateToLogical(mx);
          const times = ctx.built ? ctx.built.times : [];
          if (logical !== null && times.length) {
            const idx = Math.max(0, Math.min(times.length - 1, Math.round(logical)));
            next.anchorTime = times[idx];
          }
          const price = ctx.candleSeries.coordinateToPrice(my);
          if (price && Number.isFinite(price) && price > 0) next.anchorPrice = price;
        } else if (d.handle === 'resize-bars' || d.handle === 'range') {
          // 与预览一致：用逻辑坐标定位终点柱，边界正好跟着鼠标
          const times3 = ctx.built ? ctx.built.times : [];
          const aIdx3 = times3.indexOf(next.anchorTime);
          const logical3 = ctx.mainChart.timeScale().coordinateToLogical(mx);
          if (aIdx3 >= 0 && logical3 !== null && logical3 !== undefined && times3.length) {
            const eIdx3 = Math.max(aIdx3 + 1, Math.min(times3.length - 1, Math.round(logical3)));
            next.bars = Math.max(1, eIdx3 - aIdx3);
            next.endTime = times3[eIdx3];
          } else {
            next.bars = Math.max(1, Math.round((mx - d.x0) / d.pxPerBar));
          }
          if (d.handle === 'range') {
            // 一次拖动同时定「日期范围」和（date-price 模式的）价格范围
            if (next.mode === FORECAST_MODE.DATE_PRICE) {
              const price = ctx.candleSeries.coordinateToPrice(my);
              if (price && Number.isFinite(price) && next.anchorPrice) {
                next.pct = Number((((price - next.anchorPrice) / next.anchorPrice) * 100).toFixed(2));
              }
            } else {
              next.pct = 0;
            }
          }
        } else if (d.handle === 'resize-pct') {
          const price = ctx.candleSeries.coordinateToPrice(my);
          if (price && Number.isFinite(price) && next.anchorPrice) {
            next.pct = Number((((price - next.anchorPrice) / next.anchorPrice) * 100).toFixed(2));
          }
        } else if (d.handle === 'end') {
          // 线段/射线的终点：横向吸附最近交易日，纵向取鼠标价
          const times2 = ctx.built ? ctx.built.times : [];
          const lg = ctx.main.chart.timeScale().coordinateToLogical(mx);
          if (lg !== null && lg !== undefined && times2.length) {
            const lastIdx = times2.length - 1;
            next.endTime = times2[Math.max(0, Math.min(lastIdx, Math.round(lg)))];
          }
          const endP = ctx.candleSeries.coordinateToPrice(my);
          if (endP && Number.isFinite(endP) && endP > 0) {
            next.endPrice = Number(endP.toFixed(priceDecRef.current));
          }
        } else if (d.handle === 'move') {
          // 整框平移：水平按根数挪锚点日期，垂直按价格位移挪锚点价格
          const times = ctx.built ? ctx.built.times : [];
          // 平移根数用「逻辑坐标差」算，不用 pxPerBar 估算：
          // 主图每根像素随缩放变化，geometry 里的 pxPerBar 兜底值是 8，实测 6px/根时会拖只走 3/4（m14503）
          const tsMove = ctx.mainChart.timeScale();
          const lStart = tsMove.coordinateToLogical(d.startX);
          const lNow = tsMove.coordinateToLogical(mx);
          const dxBars =
            lStart !== null && lStart !== undefined && lNow !== null && lNow !== undefined
              ? Math.round(lNow - lStart)
              : Math.round((mx - d.startX) / d.pxPerBar);
          if (d.startIdx >= 0 && times.length) {
            const idx = Math.max(0, Math.min(times.length - 1, d.startIdx + dxBars));
            next.anchorTime = times[idx];
          }
          const priceNow = ctx.candleSeries.coordinateToPrice(my);
          if (d.startPrice !== null && Number.isFinite(priceNow)) {
            const dec = priceDecRef.current;
            next.anchorPrice = Number((d.startAnchorPrice + (priceNow - d.startPrice)).toFixed(dec));
            // 矩形/线段整框平移：终点必须跟着一起挪，否则会变成「拉伸」
            if (d.startEndPrice !== null) {
              next.endPrice = Number((d.startEndPrice + (priceNow - d.startPrice)).toFixed(dec));
            }
          }
          if (d.startEndIdx >= 0 && times.length) {
            const eIdx = Math.max(0, Math.min(times.length - 1, d.startEndIdx + dxBars));
            next.endTime = times[eIdx];
          }
        }
        const prev = d.model;
        const changed =
          next.bars !== prev.bars ||
          next.pct !== prev.pct ||
          next.anchorTime !== prev.anchorTime ||
          next.anchorPrice !== prev.anchorPrice ||
          next.endTime !== prev.endTime ||
          next.endPrice !== prev.endPrice;
        d.model = next;
        // 直接喂给图元，保证画布即时跟手
        const p = ctx.forecastPrimitives && ctx.forecastPrimitives.get(d.id);
        if (p) {
          p.setModel({ ...next, selected: true });
          p.invalidate();
        }
        // 同步一份到 state：让画布文案与外部状态（共 N 个 / 选中态）保持一致
        if (changed) {
          commitShapes(
            forecastsRef.current.map((s2) => (s2.id === d.id ? { ...s2, ...next } : s2)),
            { persist: false },
          );
        }
      });
    };

    const onUp = () => {
      if (rafId) cancelAnimationFrame(rafId);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      const d = dragRef.current;
      dragRef.current = null;
      if (d) {
        patchShape(d.id, d.model);
        if (d.handle === 'range') setPhaseBoth('confirm');
        // 真正拖动过才需要忽略紧随其后的 click（单纯点击要留给「确认」用）
        if (d.moved) suppressClickUntilRef.current = Date.now() + 400;
      }
    };

    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }, [patchShape, setPhaseBoth]);

  const handleMouseDownCapture = useCallback(
    (e) => {
      // 画线模式：所有左键点击都交给画线逻辑，不抢选中/拖动
      if (drawToolRef.current && (isLineMode(drawToolRef.current) || isRectMode(drawToolRef.current))) return;
      const ctx = ctxRef.current;
      const container = containerRef.current;
      const prims = ctx.forecastPrimitives;
      if (!container || !prims || e.button !== 0) return;
      const rect = (ctx.main && ctx.main.wrapper ? ctx.main.wrapper : container).getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      const current = phaseRef.current;

      // range：本次按下就是「按住拖动拉范围」（confirm 阶段不再拖，交给 click 确认）
      if (current === 'range') {
        const shape = pickActiveShape();
        if (!shape) return;
        activeIdRef.current = shape.id;
        e.preventDefault();
        e.stopPropagation();
        beginDrag(shape.id, 'range', e);
        return;
      }

      // done / idle：点任意已确认图形来选中它（idle 也允许，方便直接点框选中后改样式/删除）
      if (current === 'done' || current === 'idle') {
        const list = Array.from(prims.entries());
        for (let i = list.length - 1; i >= 0; i--) {
          const [id, prim] = list[i];
          const handle = prim.hitTest(x, y);
          if (!handle) continue;
          if (handle === 'body') {
            const target0 = forecastsRef.current.find((f) => f.id === id);
            activeIdRef.current = id;
            setActiveId(id);
            // 选中即可拖动/改样式/删除，与刚画完的状态一致
            if (phaseRef.current === 'idle') setPhaseBoth('done');
            // 按住框体直接拖动整框（锁定/预览中的不拖）
            if (target0 && !target0.locked && !target0.preview) {
              e.preventDefault();
              e.stopPropagation();
              beginDrag(id, 'move', e);
            }
            return;
          }
          activeIdRef.current = id;
          setActiveId(id);
          const target = forecastsRef.current.find((f) => f.id === id);
          if (target && target.locked) return; // 锁定：只能选中，不能拖
          e.preventDefault();
          e.stopPropagation();
          beginDrag(id, handle, e);
          return;
        }
        // 点在空白处：取消选中，操作栏与「压着图形」状态一起收起来
        if (activeIdRef.current !== null) {
          activeIdRef.current = null;
          setActiveId(null);
          if (phaseRef.current === 'done') setPhaseBoth('idle');
        }
      }
    },
    [beginDrag, pickActiveShape, setPhaseBoth],
  );

  // 右键菜单打开时，任意左键按下即关闭
  useEffect(() => {
    if (!ctxMenu) return undefined;
    const onDown = () => setCtxMenu(null);
    window.addEventListener('mousedown', onDown, true);
    return () => window.removeEventListener('mousedown', onDown, true);
  }, [ctxMenu]);

  // 点到图表/工具栏之外的任何地方 → 图形失焦（隐藏手柄与悬浮操作栏）
  useEffect(() => {
    const onDocDown = (e) => {
      if (activeIdRef.current === null) return;
      const t = e.target;
      const inside = (node) => node && t && typeof node.contains === 'function' && node.contains(t);
      if (inside(containerRef.current) || inside(floatingRef.current) || inside(toolbarRef.current)) return;
      activeIdRef.current = null;
      setActiveId(null);
      if (phaseRef.current === 'done') setPhaseBoth('idle');
    };
    document.addEventListener('mousedown', onDocDown, true);
    return () => document.removeEventListener('mousedown', onDocDown, true);
  }, [setPhaseBoth]);

  // Esc 取消正在画的图形；Delete/Backspace 删除选中的图形
  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') {
        if (drawToolRef.current) {
          e.preventDefault();
          exitDrawing();
          return;
        }
        if (phaseRef.current === 'idle') {
          setCtxMenu(null);
          return;
        }
        e.preventDefault();
        cancelPlacing();
        return;
      }
      if ((e.key === 'Delete' || e.key === 'Backspace') && phaseRef.current === 'done') {
        const id = activeIdRef.current;
        if (id === null) return;
        e.preventDefault();
        removeShape(id);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [cancelPlacing, removeShape, exitDrawing]);

  /* -------------------------------------------------- 渲染 */
  const totalHeight = showRps
    ? Math.floor(height * PANE_RATIO.main) + Math.floor(height * PANE_RATIO.volume) + Math.floor(height * PANE_RATIO.macd) + Math.floor(height * PANE_RATIO.rps)
    : Math.floor(height * (PANE_RATIO.main + 0.12)) + Math.floor(height * (PANE_RATIO.volume + 0.08)) + Math.floor(height * PANE_RATIO.macd);

  // 画图模式（选了线条工具 / 正在拉范围）：整条工具栏隐藏，画面尽量干净；右键菜单可退出
  const drawingNow = drawTool !== null || phase === 'anchor' || phase === 'range' || phase === 'confirm';

  return (
    <div style={{ position: 'relative', width: '100%' }}>
      {/* 预测工具栏 */}
      <div
        ref={toolbarRef}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          flexWrap: 'wrap',
          marginBottom: 6,
          padding: '6px 8px',
          background: '#161b22',
          border: '1px solid #2a2e39',
          borderRadius: 6,
          fontSize: 12,
          color: '#8b949e',
        }}
      >
        {/* ---------- 画图组 ---------- */}
        <div style={TOOLBAR_GROUP}>
          {/* <span style={GROUP_LABEL}>画图</span> */}
          <Dropdown
            trigger={['click']}
            placement="bottomLeft"
            menu={{
              items: DRAW_TOOLS.map((t) => ({
                key: t.key,
                label: t.label,
                icon:
                  t.icon === 'segment' ? (
                    <IconSegment />
                  ) : t.icon === 'ray' ? (
                    <IconRay />
                  ) : t.icon === 'date' ? (
                    <IconForecastDate />
                  ) : t.icon === 'rect' ? (
                    <IconRect />
                  ) : (
                    <IconForecastBox />
                  ),
              })),
              selectable: true,
              selectedKeys: drawTool ? [drawTool] : phase === 'anchor' ? [placingModeRef.current] : [],
              onClick: ({ key }) => startTool(key),
            }}
          >
            <button
              type="button"
              title="选择画图工具；点起点再点终点完成绘制，右键图表可退出画图模式"
              style={drawTool || phase === 'anchor' ? MODE_BTN_ACTIVE : MODE_BTN}
            >
              {drawTool === FORECAST_MODE.RAY ? (
                <IconRay />
              ) : drawTool === FORECAST_MODE.SEGMENT ? (
                <IconSegment />
              ) : drawTool === FORECAST_MODE.RECT || (phase === 'anchor' && placingModeRef.current === FORECAST_MODE.RECT) ? (
                <IconRect />
              ) : phase === 'anchor' && placingModeRef.current === FORECAST_MODE.DATE ? (
                <IconForecastDate />
              ) : (
                <IconForecastBox />
              )}
              {drawTool
                ? DRAW_TOOL_LABEL[drawTool]
                : phase === 'anchor'
                  ? DRAW_TOOL_LABEL[placingModeRef.current]
                  : '画图'}
              <IconCaretDown />
            </button>
          </Dropdown>
        </div>

        {/* ---------- 叠加大盘指数组（板块页才传 options） ---------- */}
        {(
          <div style={TOOLBAR_GROUP}>
            {/* <span style={GROUP_LABEL}>叠加</span> */}
            <Dropdown
              trigger={['click']}
              placement="bottomLeft"
              menu={{
                items: [
                  ...OVERLAY_PRESETS.map((preset) => ({ key: preset.code, label: preset.label })),
                  { type: 'divider' },
                  { key: '__remove__', label: '移除叠加', danger: true, disabled: !indexOverlay },
                ],
                selectable: true,
                selectedKeys: indexOverlay ? [indexOverlayCode] : [],
                onClick: ({ key }) => {
                  if (key === '__remove__') {
                    if (indexOverlay && onIndexOverlayToggle) onIndexOverlayToggle();
                    return;
                  }
                  if (onIndexOverlayCodeChange) onIndexOverlayCodeChange(key);
                },
              }}
            >
              <button
                type="button"
                title="在主图下方叠加大盘指数走势（独立缩放，不影响 K 线价格轴）"
                style={indexOverlay ? MODE_BTN_ACTIVE : MODE_BTN}
              >
                <IconTrendLine />
                {indexOverlay
                  ? `叠加 · ${indexOverlay.name || (OVERLAY_PRESETS.find((p) => p.code === indexOverlayCode) || {}).label || '大盘'}`
                  : '叠加大盘'}
                <IconCaretDown />
              </button>
            </Dropdown>
          </div>
        )}

        {/* ---------- 右侧：加载状态 / 操作提示 / 视图控制 ---------- */}
        <div
          style={{
            marginLeft: 'auto',
            display: 'inline-flex',
            alignItems: 'center',
            gap: 8,
            flexWrap: 'wrap',
          }}
        >
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 5,
            fontSize: 11,
            color: loadingMore ? '#f59e0b' : '#6b7280',
            whiteSpace: 'nowrap',
          }}
          title="图表会保留全部已加载的历史；拖到最左侧会自动从后端拉更早的数据"
        >
          {loadingMore
            ? '正在加载更早数据…'
            : `已加载 ${data ? data.length : 0} 根`}
        </span>

        <span style={{ fontSize: 11, color: '#6b7280', whiteSpace: 'nowrap' }}>
          {drawTool
            ? drawTool === FORECAST_MODE.RAY
              ? '点击起点，再点方向点画射线（右键可退出画图）'
              : drawTool === FORECAST_MODE.RECT
                ? '点击一个角，再点对角画矩形（自动标注振幅，右键可退出）'
                : '点击起点，再点终点画线段（右键可退出画图）'
            : HINT_TEXT[phase] || HINT_TEXT.idle}
        </span>

        <span style={VIEW_DIVIDER} />

        {/* 视图控制：前移 / 后移 / 缩小 / 放大（均支持长按连续触发） */}
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
          <ViewButton title="往前看 1 根（更早的日期，可长按）" onAction={() => panView(-1)}>
            <IconChevronLeft />
          </ViewButton>
          <ViewButton title="往后看 1 根（更新的日期，可长按）" onAction={() => panView(1)}>
            <IconChevronRight />
          </ViewButton>
          <ViewButton
            title="缩小（以最右一根为基准，显示更多 K 线，可长按）"
            onAction={() => zoomView(1.4)}
            onRepeat={() => zoomView(1.12)}
          >
            <IconMinus />
          </ViewButton>
          <ViewButton
            title="放大（以最右一根为基准，显示更少 K 线，可长按）"
            onAction={() => zoomView(1 / 1.4)}
            onRepeat={() => zoomView(1 / 1.12)}
          >
            <IconPlus />
          </ViewButton>
        </div>
        </div>
      </div>

      {/* 图表区：竖线/日期标签以此容器为基准，避开上方工具栏 */}
      <div style={{ position: 'relative', width: '100%' }}>
      {/* 图表容器（4 个 pane 由命令式创建） */}
      <div
        ref={containerRef}
        style={{ position: 'relative', width: '100%', display: 'flex', flexDirection: 'column' }}
        onMouseMove={handleMouseMove}
        onMouseLeave={handleMouseLeave}
        onMouseDownCapture={handleMouseDownCapture}
        onContextMenu={(e) => {
          e.preventDefault();
          e.stopPropagation();
          setCtxMenu({ x: e.clientX, y: e.clientY });
        }}
      />

      {/* 悬浮操作栏：选中图形时贴着它的上边缘出现（仿 TradingView 绘图工具条） */}
      <div
        ref={floatingRef}
        style={{
          position: 'absolute',
          left: 0,
          top: 0,
          transform: 'translate3d(-9999px, 0, 0)',
          opacity: 0,
          pointerEvents: 'none',
          zIndex: 30,
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          padding: '4px 6px',
          background: 'rgba(28, 33, 40, 0.97)',
          border: '1px solid #3d444d',
          borderRadius: 8,
          boxShadow: '0 6px 20px rgba(0, 0, 0, 0.45)',
          color: '#c9d1d9',
          fontSize: 12,
          whiteSpace: 'nowrap',
          transition: 'opacity .12s ease',
        }}
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => e.stopPropagation()}
      >
        {floatShape && (
          <>
            {/* 颜色 */}
            <div style={{ position: 'relative' }}>
              <button
                type="button"
                title="颜色"
                style={{
                  ...SWATCH,
                  width: 18,
                  height: 18,
                  background: floatShape.color || autoShapeColor(floatShape),
                  border: '2px solid #3d444d',
                }}
                onClick={() => setPaletteOpen((v) => !v)}
              />
              {paletteOpen && (
                <div
                  style={{
                    position: 'absolute',
                    top: 'calc(100% + 8px)',
                    left: -6,
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    padding: '6px 8px',
                    background: '#1c2128',
                    border: '1px solid #3d444d',
                    borderRadius: 8,
                    boxShadow: '0 6px 20px rgba(0, 0, 0, 0.45)',
                    zIndex: 31,
                  }}
                >
                  <button
                    type="button"
                    title="跟随涨跌自动配色"
                    style={{
                      ...MINI_ICON_BTN,
                      width: 'auto',
                      padding: '0 6px',
                      border: floatShape.color ? '1px solid #3d444d' : '1px solid #1f6feb',
                      color: floatShape.color ? '#8b949e' : '#d1d4dc',
                    }}
                    onClick={() => patchShape(floatShape.id, { color: null })}
                  >
                    自动
                  </button>
                  {SHAPE_COLORS.map((c) => (
                    <button
                      key={c}
                      type="button"
                      title={c}
                      style={{
                        ...SWATCH,
                        background: c,
                        boxShadow: floatShape.color === c ? '0 0 0 2px #1f6feb' : 'none',
                      }}
                      onClick={() => patchShape(floatShape.id, { color: c })}
                    />
                  ))}
                  <input
                    type="color"
                    title="自定义颜色"
                    value={floatShape.color || autoShapeColor(floatShape)}
                    style={{
                      width: 24,
                      height: 20,
                      padding: 0,
                      border: '1px solid #3d444d',
                      background: 'transparent',
                      cursor: 'pointer',
                    }}
                    onChange={(e) => patchShape(floatShape.id, { color: e.target.value })}
                  />
                </div>
              )}
            </div>

            {/* 粗细 */}
            <select
              title="线条粗细"
              style={MINI_SELECT}
              value={Number(floatShape.lineWidth) || 1}
              onChange={(e) => patchShape(floatShape.id, { lineWidth: Number(e.target.value) })}
            >
              {SHAPE_WIDTHS.map((w) => (
                <option key={w} value={w}>
                  {w}px
                </option>
              ))}
            </select>

            {/* 线型 */}
            <select
              title="线型"
              style={MINI_SELECT}
              value={floatShape.lineStyle || 'solid'}
              onChange={(e) => patchShape(floatShape.id, { lineStyle: e.target.value })}
            >
              {LINE_STYLES.map((it) => (
                <option key={it.value} value={it.value}>
                  {it.label}
                </option>
              ))}
            </select>

            {/* 透明度 */}
            <select
              title="透明度"
              style={MINI_SELECT}
              value={String(floatShape.opacity === undefined ? 1 : floatShape.opacity)}
              onChange={(e) => patchShape(floatShape.id, { opacity: Number(e.target.value) })}
            >
              {OPACITIES.map((o) => (
                <option key={o} value={String(o)}>
                  {Math.round(o * 100)}%
                </option>
              ))}
            </select>

            <span style={MINI_DIVIDER} />

            {/* 锁定：锁住后不能拖动，只能选中 */}
            <button
              type="button"
              title={floatShape.locked ? '解锁（可拖动）' : '锁定（禁止拖动）'}
              style={{ ...MINI_ICON_BTN, color: floatShape.locked ? '#f59e0b' : '#c9d1d9' }}
              onClick={() => patchShape(floatShape.id, { locked: !floatShape.locked })}
            >
              {floatShape.locked ? '🔒' : '🔓'}
            </button>

            {/* 删除 */}
            <button
              type="button"
              title="删除"
              style={{ ...MINI_ICON_BTN, color: '#ff7b72' }}
              onClick={() => removeShape(floatShape.id)}
            >
              🗑
            </button>

            {/* 关闭（取消选中） */}
            <button
              type="button"
              title="关闭"
              style={MINI_ICON_BTN}
              onClick={() => {
                setPaletteOpen(false);
                activeIdRef.current = null;
                setActiveId(null);
                if (phaseRef.current === 'done') setPhaseBoth('idle');
              }}
            >
              ✕
            </button>
          </>
        )}
      </div>

      {/* 右键菜单：只保留「退出画图模式」（其余菜单项按要求已去掉） */}
      {ctxMenu && (
        <div
          style={{
            position: 'fixed',
            left: ctxMenu.x,
            top: ctxMenu.y,
            zIndex: 9998,
            minWidth: 148,
            padding: 4,
            background: '#1c2128',
            border: '1px solid #3d444d',
            borderRadius: 8,
            boxShadow: '0 6px 20px rgba(0, 0, 0, 0.45)',
            color: '#c9d1d9',
            fontSize: 12,
          }}
          onMouseDown={(e) => e.stopPropagation()}
          onContextMenu={(e) => {
            e.preventDefault();
            e.stopPropagation();
            setCtxMenu(null);
          }}
        >
          <button
            type="button"
            style={{ ...CTX_ITEM, opacity: drawTool ? 1 : 0.45, cursor: drawTool ? 'pointer' : 'not-allowed' }}
            disabled={!drawTool}
            onClick={() => {
              exitDrawing();
              setCtxMenu(null);
            }}
            onMouseEnter={(e) => {
              if (drawTool) e.currentTarget.style.background = 'rgba(88, 166, 255, 0.16)';
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.background = 'transparent';
            }}
          >
            退出画图模式
          </button>
        </div>
      )}

      {/* 十字光标竖线（跨 4 个 pane） */}
      <div
        ref={vLineRef}
        style={{
          position: 'absolute',
          top: 0,
          left: 0,
          width: 0,
          height: totalHeight,
          borderLeft: '1px dashed rgba(117,134,150,0.6)',
          pointerEvents: 'none',
          display: 'none',
          zIndex: 2,
        }}
      />

      {/* 十字光标日期标签 */}
      <div
        ref={dateLabelRef}
        style={{
          position: 'absolute',
          left: 0,
          top: totalHeight - 20,
          display: 'none',
          pointerEvents: 'none',
          zIndex: 3,
          fontSize: 11,
          fontFamily: 'Consolas, Monaco, monospace',
          background: 'rgba(19,23,34,0.92)',
          border: '1px solid #2a2e39',
          borderRadius: 3,
          padding: '1px 6px',
          color: '#d1d4dc',
          whiteSpace: 'nowrap',
        }}
      />
      </div>

      {/* 悬浮信息框（位置由命令式写 transform） */}
      {hoverRow && !drawingNow && !overShape && activeId === null && (
        <div
          ref={tooltipRef}
          style={{
            position: 'fixed',
            left: 0,
            top: 0,
            zIndex: 9999,
            pointerEvents: 'none',
            background: 'rgba(19,23,34,0.96)',
            border: '1px solid #2a2e39',
            borderRadius: 6,
            padding: '8px 10px',
            fontSize: 12,
            lineHeight: 1.6,
            fontFamily: 'Consolas, Monaco, monospace',
            color: '#d1d4dc',
            minWidth: 210,
            boxShadow: '0 8px 24px rgba(0,0,0,0.5)',
          }}
        >
          <div style={{ color: '#dc143c', fontWeight: 600, marginBottom: 2 }}>{stockCode || '-'}</div>
          <div>{formatDateForDisplay(hoverRow.time)}</div>
          <div>
            收盘 <span style={{ color: hoverRow.close >= hoverRow.open ? '#ef5350' : '#26a69a' }}>{fmt(hoverRow.close, priceDec)}</span>
          </div>
          <div>
            涨跌{' '}
            <span style={{ color: hoverRow.chg >= 0 ? '#ef5350' : '#26a69a' }}>
              {hoverRow.chg >= 0 ? '+' : ''}
              {fmt(hoverRow.chg, priceDec)} ({hoverRow.chgPct >= 0 ? '+' : ''}
              {hoverRow.chgPct.toFixed(2)}%)
            </span>
          </div>
          <div>成交量 {fmtVol(hoverRow.volume)}</div>
          <div>
            <span
              style={{
                color:
                  hoverRow.dayColor === 'red' ? '#ef5350' : hoverRow.dayColor === 'green' ? '#22c55e' : '#3b82f6',
              }}
            >
              MAXX:{fmt(hoverRow.ma7, priceDec)}
              {hoverRow.dayColor === 'red' ? ' KD↑' : hoverRow.dayColor === 'green' ? ' KK↓' : ''}
            </span>
          </div>
          <div>
            <span style={{ color: COLOR.dif }}>DIF:{fmt(hoverRow.dif, 4)}</span>{' '}
            <span style={{ color: COLOR.dea }}>DEA:{fmt(hoverRow.dea, 4)}</span>{' '}
            <span style={{ color: hoverRow.macd >= 0 ? '#ef5350' : '#26a69a' }}>MACD:{fmt(hoverRow.macd, 4)}</span>
          </div>
          <div style={{ marginTop: 4, display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {(showRps ? [
              ['RPS10', hoverRow.rps10],
              ['RPS20', hoverRow.rps20],
              ['RPS50', hoverRow.rps50],
              ['RPS120', hoverRow.rps120],
              ['RPS250', hoverRow.rps250],
            ] : []).map(([label, value]) => {
              const v = value;
              const bg = v >= 90 ? '#dc143c' : v >= 80 ? '#ff7f50' : 'transparent';
              const color = v >= 80 ? '#fff' : '#8b949e';
              return (
                <span
                  key={label}
                  style={{
                    background: bg,
                    color,
                    border: bg === 'transparent' ? '1px solid #2a2e39' : 'none',
                    borderRadius: 3,
                    padding: '0 4px',
                    fontSize: 11,
                  }}
                >
                  {label}:{v === null || v === undefined ? '-' : v}
                </span>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
