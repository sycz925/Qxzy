/**
 * 预测工具图元（Forecast Primitive）
 *
 * 用 lightweight-charts 4.2.3 的 ISeriesPrimitive 机制把「预测-日期与价格范围」
 * 和「预测-日期范围」画在主图 K 线层之上，不改动任何 React 渲染路径。
 *
 * 数据模型（与 TradingView Charting Library 的 Forecast 工具一致）：
 *   { mode, anchorTime, anchorPrice, bars, pct }
 * - 日期范围存「根数」而不是绝对日期 → 图表缩放时形状稳定，翻页也不会失效
 * - 价格范围存「百分比」而不是绝对价 → 换标的/换复权口径后依然成立
 *
 * 所有绘制都在 useMediaCoordinateSpace（CSS 像素）里完成，避免 DPR 换算错误。
 */

export const FORECAST_MODE = {
  DATE_PRICE: 'date-price',
  DATE: 'date',
  /** 线段：锚点 → 终点 */
  SEGMENT: 'segment',
  /** 射线：锚点 → 穿过终点延伸到右侧边界 */
  RAY: 'ray',
  /** 矩形：锚点(时间,价格) → 对角点(时间,价格)，标注时间跨度与振幅 */
  RECT: 'rect',
};

/** 线段 / 射线（两点定形，与「范围框」的两类工具共用同一套图元与拖拽逻辑） */
export const isLineMode = (mode) => mode === FORECAST_MODE.SEGMENT || mode === FORECAST_MODE.RAY;

/** 矩形：两个对角点定形（时间与价格都取两点），交互与线段一致（点两下） */
export const isRectMode = (mode) => mode === FORECAST_MODE.RECT;

const HANDLE_HIT_RADIUS = 9;

/** 点到线段距离（用于让投影斜线也好点中） */
const distToSegment = (px, py, x1, y1, x2, y2) => {
  const dx = x2 - x1;
  const dy = y2 - y1;
  const len2 = dx * dx + dy * dy;
  if (len2 === 0) return Math.hypot(px - x1, py - y1);
  let t = ((px - x1) * dx + (py - y1) * dy) / len2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
};

const COLORS = {
  up: '#ef5350',
  down: '#26a69a',
  upFill: 'rgba(239, 83, 80, 0.12)',
  downFill: 'rgba(38, 166, 154, 0.12)',
  bandFill: 'rgba(59, 130, 246, 0.10)',
  bandStroke: 'rgba(96, 165, 250, 0.85)',
  anchor: '#f59e0b',
  handle: '#f59e0b',
  text: '#e5e7eb',
  textDim: '#9ca3af',
  bg: 'rgba(19, 23, 34, 0.86)',
  select: 'rgba(255, 255, 255, 0.75)',
};

const FONT = '11px Consolas, Monaco, "Courier New", monospace';

/** 把任意颜色按系数变淡：hex 走 toRgba，rgba() 乘 alpha */
const withAlpha = (color, mult) => {
  if (mult >= 1) return color;
  if (typeof color !== 'string') return color;
  const rgba = /^rgba?\(([^)]+)\)$/i.exec(color.trim());
  if (rgba) {
    const parts = rgba[1].split(',').map((x) => parseFloat(x));
    const [r, g, b] = parts;
    const a = parts.length > 3 ? parts[3] : 1;
    return `rgba(${r}, ${g}, ${b}, ${Math.max(0, Math.min(1, a * mult))})`;
  }
  return toRgba(color, mult);
};

const DASH_PATTERNS = { solid: [], dashed: [6, 4], dotted: [2, 3] };
const dashOf = (style) => DASH_PATTERNS[style] || DASH_PATTERNS.solid;

/** #rrggbb / #rgb → rgba(r,g,b,alpha)；非法输入原样返回 */
export const toRgba = (color, alpha) => {
  if (typeof color !== 'string') return color;
  const hex = color.trim();
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(hex);
  if (!m) return color;
  let h = m[1];
  if (h.length === 3) h = h.split('').map((c) => c + c).join('');
  const r = parseInt(h.slice(0, 2), 16);
  const g = parseInt(h.slice(2, 4), 16);
  const b = parseInt(h.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
};

const roundRect = (ctx, x, y, w, h, r) => {
  const rr = Math.min(r, Math.abs(w) / 2, Math.abs(h) / 2);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.lineTo(x + w - rr, y);
  ctx.quadraticCurveTo(x + w, y, x + w, y + rr);
  ctx.lineTo(x + w, y + h - rr);
  ctx.quadraticCurveTo(x + w, y + h, x + w - rr, y + h);
  ctx.lineTo(x + rr, y + h);
  ctx.quadraticCurveTo(x, y + h, x, y + h - rr);
  ctx.lineTo(x, y + rr);
  ctx.quadraticCurveTo(x, y, x + rr, y);
  ctx.closePath();
};

// 文本底板，保证在任何 K 线上都能看清
const drawTag = (ctx, text, x, y, bg, fg, align = 'left') => {
  ctx.font = FONT;
  const padX = 4;
  const padY = 3;
  const w = ctx.measureText(text).width + padX * 2;
  const h = 16;
  let left = x;
  if (align === 'center') left = x - w / 2;
  else if (align === 'right') left = x - w;
  ctx.fillStyle = bg;
  roundRect(ctx, left, y, w, h, 3);
  ctx.fill();
  ctx.fillStyle = fg;
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, left + padX, y + h / 2 + 0.5);
};

export const formatPriceText = (price, decimals = 2) => {
  if (price === null || price === undefined || Number.isNaN(price)) return '-';
  return Number(price).toFixed(decimals);
};

export class ForecastPrimitive {
  constructor() {
    this._chart = null;
    this._series = null;
    this._requestUpdate = null;

    this._model = null;
    this._times = [];
    this._indexByTime = new Map();
    this._priceLo = 0;
    this._priceHi = 0;
    this._decimals = 2;
    this._geometry = null;

    // paneView/renderer 只创建一次，避免每帧新建对象
    this._paneView = {
      zOrder: () => 'top',
      renderer: () => ({
        draw: (target) => {
          const g = this.geometry();
          if (!g) return;
          target.useMediaCoordinateSpace((scope) => this._draw(scope, g));
        },
      }),
    };
  }

  /* ---------------- lightweight-charts 生命周期 ---------------- */

  attached({ chart, series, requestUpdate }) {
    this._chart = chart;
    this._series = series;
    this._requestUpdate = requestUpdate;
  }

  detached() {
    this._chart = null;
    this._series = null;
    this._requestUpdate = null;
    this._geometry = null;
  }

  updateAllViews() {
    // 几何在每次绘制前按需计算（缓存失效由 setModel/数据变更触发）
  }

  paneViews() {
    return [this._paneView];
  }

  /* ---------------- 外部注入 ---------------- */

  /**
   * 跨度对应的真实日历天数。
   * targetTime 落在已加载数据内 → 精确；超出（画到未来）→ 按「一周 5 个交易日」估算，exact=false。
   * @returns {{days:number, exact:boolean}|null}
   */
  _calendarDays(g) {
    const toDays = (t) => {
      if (typeof t !== 'string') return null;
      const [y, m, d] = t.split('-').map(Number);
      if (!y || !m || !d) return null;
      return Date.UTC(y, m - 1, d) / 86400000;
    };
    const a = toDays(g.anchorTime);
    if (a === null) return null;
    const b = toDays(g.targetTime);
    if (b === null) {
      const bars = Math.max(0, g.bars || 0);
      return { days: Math.round((bars * 7) / 5), exact: false };
    }
    return { days: Math.max(0, Math.round(b - a)), exact: true };
  }

  /** 跨度文案：`20根 28天` / 画到未来时 `20根 ≈28天` */
  _spanText(g) {
    const bars = Math.max(1, Math.round(g.bars || 0)); // 跨周期时同一周内可能只差 0 根，仍按 1 根展示
    const cd = this._calendarDays(g);
    if (!cd) return `${bars}根`;
    return `${bars}根 ${cd.exact ? '' : '≈'}${cd.days}天`;
  }

  setTimes(times) {
    this._times = times || [];
    this._indexByTime = new Map();
    for (let i = 0; i < this._times.length; i++) this._indexByTime.set(this._times[i], i);
    this.invalidate();
  }

  setPriceBounds(lo, hi, decimals = 2) {
    this._priceLo = lo;
    this._priceHi = hi;
    this._decimals = decimals;
    this.invalidate();
  }

  setModel(model) {
    this._model = model;
    this.invalidate();
  }

  getModel() {
    return this._model;
  }

  invalidate() {
    this._geometry = null;
    if (this._requestUpdate) this._requestUpdate();
  }

  /* ---------------- 坐标换算 ---------------- */

  // 价格 → y；超出当前价格轴范围时用两点线性外推（避免拖到轴外就消失）
  priceToY(price) {
    if (!this._series) return null;
    const direct = this._series.priceToCoordinate(price);
    if (direct !== null && direct !== undefined && Number.isFinite(direct)) return direct;
    const yLo = this._series.priceToCoordinate(this._priceLo);
    const yHi = this._series.priceToCoordinate(this._priceHi);
    if (yLo === null || yHi === null || yLo === undefined || yHi === undefined) return null;
    if (this._priceHi === this._priceLo) return null;
    const slope = (yLo - yHi) / (this._priceHi - this._priceLo);
    return yLo + (price - this._priceLo) * slope;
  }

  // y → 价格；用于拖拽价格手柄
  yToPrice(y) {
    if (!this._series) return null;
    const direct = this._series.coordinateToPrice(y);
    if (direct !== null && direct !== undefined && Number.isFinite(direct) && direct > 0) return direct;
    const yLo = this._series.priceToCoordinate(this._priceLo);
    const yHi = this._series.priceToCoordinate(this._priceHi);
    if (yLo === null || yHi === null || yLo === undefined || yHi === undefined) return null;
    if (yHi === yLo) return null;
    const slope = (this._priceHi - this._priceLo) / (yLo - yHi);
    return this._priceLo + (y - yLo) * slope;
  }

  // 单根 K 线宽度（CSS px）
  _pxPerBar() {
    const ts = this._chart.timeScale();
    const visible = ts.getVisibleLogicalRange();
    if (visible && visible.to > visible.from) {
      const width = ts.width();
      if (width > 0) {
        const px = width / (visible.to - visible.from + 1);
        if (Number.isFinite(px) && px > 0) return px;
      }
    }
    return 8;
  }

  /**
   * 逻辑索引 → 屏幕 x。
   * 优先用 timeToCoordinate（精确）；锚点被滚出可视区时它返回 null，
   * 此时用「可视逻辑区间 + 宽度」反推，这样图形被裁掉一半时仍能正确绘制。
   */
  /**
   * 把任意日期吸附到当前序列里最近的交易日。
   * 用途：图形是「按标的」共享的，日线画的线切到周线时，锚点日期往往不是那一周的标签日
   * （周线的 time 是「该周最后一个交易日」），直接 timeToCoordinate 会返回 null。
   */
  _snapTime(time) {
    const arr = this._times || [];
    if (!arr.length || !time) return time;
    if (this._indexByTime.has(time)) return time;
    const target = String(time);
    let lo = 0;
    let hi = arr.length - 1;
    if (target <= String(arr[0])) return arr[0];
    if (target >= String(arr[hi])) return arr[hi];
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const cur = String(arr[mid]);
      if (cur === target) return arr[mid];
      if (cur < target) lo = mid + 1;
      else hi = mid - 1;
    }
    // lo 是第一个大于 target 的位置，hi 是最后一个小于 target 的位置
    const before = arr[Math.max(0, hi)];
    const after = arr[Math.min(arr.length - 1, lo)];
    if (!before) return after;
    if (!after) return before;
    return Math.abs(new Date(after) - new Date(target)) < Math.abs(new Date(target) - new Date(before)) ? after : before;
  }

  _xForIndex(idx, time) {
    if (!this._chart) return null;
    const ts = this._chart.timeScale();
    if (time !== undefined && time !== null) {
      const exact = ts.timeToCoordinate(time);
      if (exact !== null && exact !== undefined && Number.isFinite(exact)) return exact;
    }
    if (idx === undefined || idx === null || idx < 0) return null;
    const vr = ts.getVisibleLogicalRange();
    const w = ts.width();
    if (!vr || !(w > 0)) return null;
    if (!Number.isFinite(vr.from) || !Number.isFinite(vr.to) || vr.to <= vr.from) return null;
    const perBar = w / (vr.to - vr.from + 1);
    return (idx - vr.from) * perBar + perBar / 2;
  }

  /**
   * 计算当前模型的屏幕几何。返回 null 表示锚点既不在可视区、也不在数据里。
   */
  geometry() {
    if (this._geometry) return this._geometry;
    const chart = this._chart;
    const model = this._model;
    if (!chart || !model || !model.anchorTime) return null;

    const ts = chart.timeScale();

    /* ---------- 线段 / 射线：由 anchor + end 两点定形 ---------- */
    if (isLineMode(model.mode)) {
      // 线段与射线取点逻辑完全一致：两端都落在真实交易日上
      if (!model.endTime) return null;
      const anchorTime = this._snapTime(model.anchorTime);
      const endTime = this._snapTime(model.endTime);
      const aIdx = this._indexByTime.has(anchorTime) ? this._indexByTime.get(anchorTime) : -1;
      const eIdx = this._indexByTime.has(endTime) ? this._indexByTime.get(endTime) : -1;
      const ok = (v) => v !== null && v !== undefined && Number.isFinite(v);
      let lx0 = this._xForIndex(aIdx, anchorTime);
      let lx1 = this._xForIndex(eIdx, endTime);
      // 兜底：个别情况下 timeToCoordinate 查不到该交易日（例如时间轴刚被重建），
      // 此时用点击当时记录的像素坐标，保证「两个点一定连得起来」。
      if (!ok(lx1) && model.endPx && ok(model.endPx.x)) lx1 = model.endPx.x;
      if (!ok(lx0) && model.anchorPx && ok(model.anchorPx.x)) lx0 = model.anchorPx.x;
      const ly0 = this.priceToY(model.anchorPrice);
      let ly1 = this.priceToY(model.endPrice);
      if (!ok(ly1) && model.endPx && ok(model.endPx.y)) ly1 = model.endPx.y;
      if (!ok(lx0) || !ok(lx1) || !ok(ly0) || !ok(ly1)) return null;
      const paneHeight = ts.height();
      const lg = {
        mode: model.mode,
        x0: lx0,
        y0: ly0,
        x1: lx1,
        y1: ly1,
        pxPerBar: this._pxPerBar(),
        paneHeight,
        anchorTime: model.anchorTime,
        anchorPrice: model.anchorPrice,
        endTime: model.endTime,
        endPrice: model.endPrice,
        decimals: this._decimals,
      };
      if (model.mode === FORECAST_MODE.RAY) {
        // 射线 = 线段 + 从第二点沿同方向再走一大段。
        // 不做「与视口边界求交」的精确计算：方向对就够，超出的部分由画布自己裁掉，
        // 这样也不依赖 timeScale 的宽高，避免宽度取不到时退化成线段（历史 bug）。
        const dx = lx1 - lx0;
        const dy = ly1 - ly0;
        if (Math.abs(dx) < 0.5 && Math.abs(dy) < 0.5) {
          // 刚落下锚点、还没指方向：不延伸（否则会从锚点直接拉一条竖线到底边）
          lg.x2 = lx0;
          lg.y2 = ly0;
        } else {
          const len = Math.hypot(dx, dy) || 1;
          const FAR = 10000; // 远超任何屏幕，实际绘制被画布裁剪
          lg.x2 = lx1 + (dx / len) * FAR;
          lg.y2 = ly1 + (dy / len) * FAR;
        }
      }
      lg.handles = this._handlePoints(lg);
      this._geometry = lg;
      return lg;
    }

    /* ---------- 矩形：两个对角点（时间 × 价格）---------- */
    if (isRectMode(model.mode)) {
      if (!model.endTime) return null;
      const anchorTime = this._snapTime(model.anchorTime);
      const endTime = this._snapTime(model.endTime);
      const aIdx = this._indexByTime.has(anchorTime) ? this._indexByTime.get(anchorTime) : -1;
      const eIdx = this._indexByTime.has(endTime) ? this._indexByTime.get(endTime) : -1;
      const ok = (v) => v !== null && v !== undefined && Number.isFinite(v);
      let rx0 = this._xForIndex(aIdx, anchorTime);
      let rx1 = this._xForIndex(eIdx, endTime);
      // 同线段：时间轴重建导致查不到坐标时，用点击当时的像素兜底
      if (!ok(rx1) && model.endPx && ok(model.endPx.x)) rx1 = model.endPx.x;
      if (!ok(rx0) && model.anchorPx && ok(model.anchorPx.x)) rx0 = model.anchorPx.x;
      const ry0 = this.priceToY(model.anchorPrice);
      let ry1 = this.priceToY(model.endPrice);
      if (!ok(ry1) && model.endPx && ok(model.endPx.y)) ry1 = model.endPx.y;
      if (!ok(rx0) || !ok(rx1) || !ok(ry0) || !ok(ry1)) return null;

      const aP = Number(model.anchorPrice) || 0;
      const eP = Number(model.endPrice) || 0;
      const hiPrice = Math.max(aP, eP);
      const loPrice = Math.min(aP, eP);
      // 「幅度」= 矩形上下边之间的振幅（高点到低点），与涨跌方向无关
      const amp = loPrice > 0 ? Number((((hiPrice - loPrice) / loPrice) * 100).toFixed(2)) : 0;
      // 「涨跌」= 起点价 → 终点价的方向，只用来决定红/绿
      const change = aP > 0 ? Number((((eP - aP) / aP) * 100).toFixed(2)) : 0;
      const rb = aIdx >= 0 && eIdx >= 0 ? Math.abs(eIdx - aIdx) : 0;

      const rg = {
        mode: model.mode,
        x0: rx0,
        y0: ry0,
        x1: rx1,
        y1: ry1,
        left: Math.min(rx0, rx1),
        right: Math.max(rx0, rx1),
        top: Math.min(ry0, ry1),
        bottom: Math.max(ry0, ry1),
        bars: rb,
        amp,
        change,
        hiPrice,
        loPrice,
        pxPerBar: this._pxPerBar(),
        paneHeight: ts.height(),
        anchorTime: model.anchorTime,
        anchorPrice: model.anchorPrice,
        endTime: model.endTime,
        endPrice: model.endPrice,
        targetTime: model.endTime,
        decimals: this._decimals,
      };
      rg.handles = this._handlePoints(rg);
      this._geometry = rg;
      return rg;
    }

    const anchorIdx = this._indexByTime.has(model.anchorTime) ? this._indexByTime.get(model.anchorTime) : -1;
    const x0 = this._xForIndex(anchorIdx, model.anchorTime);
    if (x0 === null || x0 === undefined || !Number.isFinite(x0)) return null;

    const pxPerBar = this._pxPerBar();
    let bars = Math.round(model.bars || 0);
    // 优先按「终点日期」定位：切周期后跨度不变（否则 20 根日线变成 20 根周线，视觉上被压缩）
    const endTimeSnapped = model.endTime ? this._snapTime(model.endTime) : null;
    let x1 = null;
    let targetTime = null;
    if (endTimeSnapped && this._indexByTime.has(endTimeSnapped)) {
      const eIdx = this._indexByTime.get(endTimeSnapped);
      x1 = this._xForIndex(eIdx, endTimeSnapped);
      if (anchorIdx >= 0) bars = Math.max(0, eIdx - anchorIdx);
      targetTime = endTimeSnapped;
    }
    if (x1 === null || x1 === undefined || !Number.isFinite(x1)) {
      x1 = x0 + pxPerBar * bars;
      const targetIdx = anchorIdx >= 0 ? anchorIdx + bars : -1;
      targetTime = targetIdx >= 0 && targetIdx < this._times.length ? this._times[targetIdx] : null;
    }

    const y0 = this.priceToY(model.anchorPrice);
    const pct = Number(model.pct) || 0;
    const targetPrice = model.anchorPrice * (1 + pct / 100);
    const y1 = y0 === null ? null : this.priceToY(targetPrice);

    const paneHeight = ts.height();
    const g = {
      mode: model.mode,
      x0,
      y0,
      x1,
      y1: y1 === null ? y0 : y1,
      targetPrice,
      pct,
      bars,
      pxPerBar,
      paneHeight,
      anchorPrice: model.anchorPrice,
      anchorTime: model.anchorTime,
      targetTime,
      decimals: this._decimals,
    };
    g.handles = this._handlePoints(g);
    this._geometry = g;
    return g;
  }

  _handlePoints(g) {
    if (!g) return {};
    const anchor = { x: g.x0, y: g.y0 };
    if (isLineMode(g.mode)) {
      return { anchor, end: { x: g.x1, y: g.y1 } };
    }
    if (isRectMode(g.mode)) {
      // 矩形两个对角点各一个手柄
      return { anchor: { x: g.x0, y: g.y0 }, end: { x: g.x1, y: g.y1 } };
    }
    let bars;
    let pct = null;
    if (g.mode === FORECAST_MODE.DATE_PRICE) {
      bars = { x: g.x1, y: g.y0 };
      pct = { x: g.x1, y: g.y1 };
    } else {
      bars = { x: g.x1, y: 26 };
    }
    return { anchor, bars, pct };
  }

  /**
   * 命中测试（CSS 像素坐标）。
   * @returns {'anchor'|'resize-bars'|'resize-pct'|'body'|null}
   */
  hitTest(x, y) {
    const g = this.geometry();
    if (!g) return null;
    const h = g.handles || {};
    const near = (pt) => pt && Math.hypot(x - pt.x, y - pt.y) <= HANDLE_HIT_RADIUS;
    // 只有被选中（点过它）的图形才暴露手柄，未选中时只能点中身体来选中它
    const selected = !!(this._model && this._model.selected);

    if (selected) {
      if (near(h.anchor)) return 'anchor';
      if (near(h.bars)) return 'resize-bars';
      if (g.mode === FORECAST_MODE.DATE_PRICE && near(h.pct)) return 'resize-pct';
    }

    if (isLineMode(g.mode)) {
      if (selected && near(h.end)) return 'end';
      const endX = g.mode === FORECAST_MODE.RAY ? g.x2 : g.x1;
      const endY = g.mode === FORECAST_MODE.RAY ? g.y2 : g.y1;
      if (distToSegment(x, y, g.x0, g.y0, endX, endY) <= 6) return 'body';
      return null;
    }

    // 矩形：对角点手柄 + 内部任意位置（含边框附近 6px）
    if (isRectMode(g.mode)) {
      if (selected && near(h.end)) return 'end';
      const pad = 6;
      if (
        x >= g.left - pad &&
        x <= g.right + pad &&
        y >= g.top - pad &&
        y <= g.bottom + pad
      ) {
        return 'body';
      }
      return null;
    }

    const left = Math.min(g.x0, g.x1);
    const right = Math.max(g.x0, g.x1);
    const pad = 6; // 盒体很扁时也要好点中
    if (g.mode === FORECAST_MODE.DATE_PRICE) {
      const top = Math.min(g.y0, g.y1);
      const bottom = Math.max(g.y0, g.y1);
      // 盒体内部（外扩 pad）
      if (x >= left - pad && x <= right + pad && y >= top - pad && y <= bottom + pad) return 'body';
      // 锚点 → 目标的斜线（细线也好点中）
      if (distToSegment(x, y, g.x0, g.y0, g.x1, g.y1) <= pad) return 'body';
    } else if (x >= left - pad && x <= right + pad) {
      return 'body';
    }
    return null;
  }

  /* ---------------- 绘制 ---------------- */

  _draw(scope, g) {
    const { context: ctx, mediaSize } = scope;
    const model = this._model || {};
    ctx.save();
    if (isLineMode(model.mode)) {
      this._drawLine(ctx, g);
    } else if (isRectMode(model.mode)) {
      // 刚点了第一个角、还没拉到对角：只画一个小点
      if (model.preview && g.x0 === g.x1 && g.y0 === g.y1) this._drawAnchorOnly(ctx, g);
      else this._drawRect(ctx, g, mediaSize);
    } else if ((model.bars || 0) <= 0 && !model.endTime) {
      // 刚点了起点、还没拖出范围：只画一个小点（+ 该点价格），等用户拖动
      this._drawAnchorOnly(ctx, g);
    } else if (g.mode === FORECAST_MODE.DATE_PRICE) {
      this._drawDatePrice(ctx, g, mediaSize);
    } else {
      this._drawDateRange(ctx, g, mediaSize);
    }
    ctx.restore();
  }

  /** 起点态：一个小圆点 + 十字短线 + 价格标签 */
  _drawAnchorOnly(ctx, g) {
    ctx.strokeStyle = 'rgba(245, 158, 11, 0.85)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(g.x0 - 7, g.y0);
    ctx.lineTo(g.x0 + 7, g.y0);
    ctx.moveTo(g.x0, g.y0 - 7);
    ctx.lineTo(g.x0, g.y0 + 7);
    ctx.stroke();

    this._drawCircle(ctx, { x: g.x0, y: g.y0 }, COLORS.anchor);
    drawTag(ctx, formatPriceText(g.anchorPrice, g.decimals), g.x0 + 11, g.y0 - 8, COLORS.bg, COLORS.anchor);
  }

  /** 线段 / 射线：一条按样式绘制的直线 + 两端点 */
  _drawLine(ctx, g) {
    const model = this._model || {};
    const selected = !!model.selected;
    const alpha = model.opacity === undefined ? 1 : Number(model.opacity);
    const base = model.color || COLORS.anchor;
    const stroke = withAlpha(base, alpha);
    const lineWidth = Number(model.lineWidth) > 0 ? Number(model.lineWidth) : 1;

    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.setLineDash(dashOf(model.lineStyle));

    // ① 前段：起点 → 第二个落点。这一笔与线段完全相同，保证「两点一定连上」
    ctx.beginPath();
    ctx.moveTo(g.x0, g.y0);
    ctx.lineTo(g.x1, g.y1);
    ctx.stroke();

    // ② 射线：再从第二个落点继续延伸到图表边界（同一支笔，视觉上是一条线）
    const finite = (v) => v !== null && v !== undefined && Number.isFinite(v);
    if (g.mode === FORECAST_MODE.RAY && finite(g.x2) && finite(g.y2)) {
      ctx.beginPath();
      ctx.moveTo(g.x1, g.y1);
      ctx.lineTo(g.x2, g.y2);
      ctx.stroke();
    }
    ctx.setLineDash([]);

    // 起点始终画一个小点；终点只在非射线时画（射线没有终点）
    this._drawCircle(ctx, { x: g.x0, y: g.y0 }, withAlpha(base, Math.max(alpha, 0.9)), 3);
    if (g.mode === FORECAST_MODE.SEGMENT) {
      this._drawCircle(ctx, { x: g.x1, y: g.y1 }, withAlpha(base, Math.max(alpha, 0.9)), 3);
    }

    // 选中且非预览时，给出可拖拽的手柄
    if (selected && !model.preview) {
      this._drawHandle(ctx, { x: g.x0, y: g.y0 }, 'circle');
      // 射线同样给方向手柄（第二个点），不然没法调方向
      this._drawHandle(ctx, { x: g.x1, y: g.y1 }, 'square');
    }

    // 预览阶段在方向点给个淡价格提示，方便对齐到某个价位（射线不画在屏幕外的远端）
    if (model.preview) {
      drawTag(ctx, formatPriceText(g.endPrice, g.decimals), g.x1 + 8, g.y1 - 8, COLORS.bg, COLORS.textDim);
    }
  }

  /**
   * 矩形：两个对角点围出的方框 + 振幅标注。
   * 标签（用户要求「标注显示下幅度」）：
   *   - 上边框外侧：`幅度 12.34%`
   *   - 框内左下角：`45根 63天  高 25.60 低 22.10`
   */
  _drawRect(ctx, g, mediaSize) {
    const model = this._model || {};
    const alpha = model.opacity === undefined ? 1 : Number(model.opacity);
    const solid = model.color || (g.change >= 0 ? COLORS.up : COLORS.down);
    const stroke = withAlpha(solid, alpha);
    const lineWidth = Number(model.lineWidth) > 0 ? Number(model.lineWidth) : 1;
    const dash = dashOf(model.lineStyle);
    const { left, right, top, bottom } = g;
    const w = Math.max(0, right - left);
    const h = Math.max(0, bottom - top);

    // 半透明底色，避免盖住 K 线
    ctx.fillStyle = withAlpha(solid, 0.1 * alpha);
    ctx.fillRect(left, top, w, h);

    // 边框
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.setLineDash(dash);
    const inset = lineWidth / 2;
    ctx.strokeRect(left + inset, top + inset, Math.max(0, w - lineWidth), Math.max(0, h - lineWidth));
    ctx.setLineDash([]);

    // 两条对角辅助虚线（标出两角位置，便于对齐）
    ctx.strokeStyle = withAlpha(solid, 0.35 * alpha);
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 3]);
    ctx.beginPath();
    ctx.moveTo(g.x0, g.y0);
    ctx.lineTo(g.x1, g.y1);
    ctx.moveTo(g.x0, g.y1);
    ctx.lineTo(g.x1, g.y0);
    ctx.stroke();
    ctx.setLineDash([]);

    // 两个落点小圆点
    this._drawCircle(ctx, { x: g.x0, y: g.y0 }, withAlpha(solid, Math.max(alpha, 0.9)), 3);
    this._drawCircle(ctx, { x: g.x1, y: g.y1 }, withAlpha(solid, Math.max(alpha, 0.9)), 3);

    // 标注一：幅度（放框内左上角 —— 放外侧会被悬浮操作栏压住）
    const ampText = `幅度 ${Number(g.amp || 0).toFixed(2)}%`;
    const ampY = Math.max(2, Math.min(top + 3, (mediaSize.height || 400) - 18));
    drawTag(ctx, ampText, Math.max(2, left + 4), ampY, COLORS.bg, stroke);

    // 标注二：时间跨度 + 最高/最低价（框内左下角；框太矮时只留幅度）
    if (h >= 40) {
      const spanText = `${this._spanText(g)}  高 ${formatPriceText(g.hiPrice, g.decimals)} 低 ${formatPriceText(
        g.loPrice,
        g.decimals,
      )}`;
      ctx.font = FONT;
      const textW = ctx.measureText(spanText).width + 8;
      const spanX = Math.max(2, Math.min(left + 4, Math.max(2, (mediaSize.width || 800) - textW - 2)));
      const spanY = Math.max(2, Math.min(bottom - 20, (mediaSize.height || 400) - 20));
      drawTag(ctx, spanText, spanX, spanY, COLORS.bg, stroke);
    }

    // 选中且非预览时给出对角手柄
    if (model.selected && !model.preview) {
      this._drawHandle(ctx, { x: g.x0, y: g.y0 }, 'circle');
      this._drawHandle(ctx, { x: g.x1, y: g.y1 }, 'square');
    }
  }

  _drawDatePrice(ctx, g, mediaSize) {
    const left = Math.min(g.x0, g.x1);
    const right = Math.max(g.x0, g.x1);
    const top = Math.min(g.y0, g.y1);
    const bottom = Math.max(g.y0, g.y1);
    const model = this._model || {};
    const alpha = model.opacity === undefined ? 1 : Number(model.opacity);
    const stroke = withAlpha(model.color || (g.pct >= 0 ? COLORS.up : COLORS.down), alpha);
    const strokeSolid = model.color || (g.pct >= 0 ? COLORS.up : COLORS.down);
    const fill = withAlpha(strokeSolid, 0.12 * alpha);
    const lineWidth = Number(model.lineWidth) > 0 ? Number(model.lineWidth) : 1;
    const dash = dashOf(model.lineStyle);

    // 盒体
    ctx.fillStyle = fill;
    ctx.fillRect(left, top, right - left, bottom - top);

    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.setLineDash(dash);
    const inset = lineWidth / 2;
    ctx.strokeRect(
      left + inset,
      top + inset,
      Math.max(0, right - left - lineWidth),
      Math.max(0, bottom - top - lineWidth),
    );

    // 锚点 → 目标 的投影斜线
    ctx.strokeStyle = withAlpha(strokeSolid, 0.9 * alpha);
    ctx.setLineDash(dash.length ? dash : [4, 3]);
    ctx.beginPath();
    ctx.moveTo(g.x0, g.y0);
    ctx.lineTo(g.x1, g.y1);
    ctx.stroke();
    ctx.setLineDash([]);

    // 锚点水平虚线，延伸至右边
    ctx.strokeStyle = 'rgba(156, 163, 175, 0.45)';
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 3]);
    ctx.beginPath();
    ctx.moveTo(g.x0, g.y0);
    ctx.lineTo(Math.min(mediaSize.width, Math.max(right, g.x0) + 12), g.y0);
    ctx.stroke();
    ctx.setLineDash([]);

    // 标签：根数 / 涨跌%；价格/日期标签只在确认后显示（拖拽预览时留干净画面）
    const preview = !!this._model && !!this._model.preview;
    const pctInt = Math.round(g.pct || 0);
    const pctText = `${pctInt >= 0 ? '+' : ''}${pctInt}%`;
    // 标签放在盒体内部左下角（贴着左边框、底边上方 4px）
    const spanText = `${this._spanText(g)}  ${pctText}`;
    ctx.font = FONT;
    const tagW = ctx.measureText(spanText).width + 8;
    const tagX = Math.max(2, Math.min(left + 4, Math.max(2, (mediaSize.width || 800) - tagW - 2)));
    const tagY = Math.max(2, Math.min(bottom - 20, (mediaSize.height || 400) - 20));
    drawTag(ctx, spanText, tagX, tagY, COLORS.bg, stroke);
    if (!preview) {
      drawTag(
        ctx,
        formatPriceText(g.targetPrice, g.decimals),
        right,
        Math.min(mediaSize.height - 18, bottom + 4),
        COLORS.bg,
        stroke,
        'right',
      );
      drawTag(ctx, formatPriceText(g.anchorPrice, g.decimals), g.x0, Math.min(mediaSize.height - 18, g.y0 + 4), COLORS.bg, COLORS.textDim);
    }

    // 手柄：只有选中（点过它）且不在预览中才显示
    if (model.selected && !model.preview) {
      this._drawCircle(ctx, g.handles.anchor, COLORS.anchor);
      this._drawSquare(ctx, g.handles.bars, stroke);
      this._drawSquare(ctx, g.handles.pct, COLORS.handle);
    }
  }

  _drawDateRange(ctx, g, mediaSize) {
    const left = Math.min(g.x0, g.x1);
    const right = Math.max(g.x0, g.x1);
    const model = this._model || {};
    const alpha = model.opacity === undefined ? 1 : Number(model.opacity);
    const baseStroke = model.color || COLORS.bandStroke;
    const stroke = withAlpha(baseStroke, alpha);
    const lineWidth = Number(model.lineWidth) > 0 ? Number(model.lineWidth) : 1;
    const dash = dashOf(model.lineStyle);

    ctx.fillStyle = withAlpha(baseStroke, 0.1 * alpha);
    ctx.fillRect(left, 0, right - left, mediaSize.height);

    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.setLineDash(dash.length ? dash : [3, 3]);
    ctx.beginPath();
    ctx.moveTo(left + lineWidth / 2, 0);
    ctx.lineTo(left + lineWidth / 2, mediaSize.height);
    ctx.moveTo(right - lineWidth / 2, 0);
    ctx.lineTo(right - lineWidth / 2, mediaSize.height);
    ctx.stroke();
    ctx.setLineDash([]);

    const spanText = this._spanText(g);
    ctx.font = FONT;
    const tagW = ctx.measureText(spanText).width + 8;
    const tagX = Math.max(2, Math.min(left + 4, Math.max(2, (mediaSize.width || 800) - tagW - 2)));
    const tagY = Math.max(2, (mediaSize.height || 400) - 22);
    drawTag(ctx, spanText, tagX, tagY, COLORS.bg, stroke);

    if (model.selected && !model.preview) {
      this._drawCircle(ctx, g.handles.anchor, COLORS.anchor);
      this._drawSquare(ctx, g.handles.bars, stroke);
    }
  }

  /** 可拖拽手柄：圆点（起点）/ 方块（终点），白底描边保证在任何底色上都看得见 */
  _drawHandle(ctx, pt, shape) {
    if (!pt) return;
    const size = 5;
    ctx.fillStyle = '#ffffff';
    ctx.strokeStyle = COLORS.anchor;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    if (shape === 'square') {
      ctx.rect(pt.x - size, pt.y - size, size * 2, size * 2);
    } else {
      ctx.arc(pt.x, pt.y, size, 0, Math.PI * 2);
    }
    ctx.fill();
    ctx.stroke();
  }

  _drawCircle(ctx, pt, color, radius = 4.5) {
    if (!pt) return;
    ctx.beginPath();
    ctx.arc(pt.x, pt.y, radius, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 1.5;
    ctx.stroke();
  }

  _drawSquare(ctx, pt, color) {
    if (!pt) return;
    ctx.beginPath();
    ctx.rect(pt.x - 4, pt.y - 4, 8, 8);
    ctx.fillStyle = color;
    ctx.fill();
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = 1;
    ctx.stroke();
  }
}

export default ForecastPrimitive;
