/**
 * 图表纯计算工具（与 React 无关，可独立测试）
 *
 * 改造要点（相对原 TradingViewChart 内联实现）：
 * 1. MA/EMA 全部改成一次线性扫描，去掉原来在循环里 `.find()` 造成的 O(n²)
 * 2. 所有派生数据一次性产出，并同时给出 `time -> value` 的 Map，供十字光标 O(1) 查值
 * 3. 计算结果与原实现逐点等价（颜色规则、取值口径完全保留）
 */

// A股颜色配置（红涨绿跌）
export const AQ_STYLES = {
  bg: '#131722',
  grid: '#2a2e39',
  upColor: '#ef5350',
  downColor: '#26a69a',
  borderUp: '#ef5350',
  borderDown: '#26a69a',
  wickUp: '#ef5350',
  wickDown: '#26a69a',
};

// 格式化日期为图表内部格式 (yyyy-mm-dd)
export const formatDateForChart = (dateStr) => {
  if (!dateStr) return dateStr;
  const s = String(dateStr);
  if (s.length === 8 && /^\d+$/.test(s)) {
    return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`;
  }
  return s;
};

// 格式化日期为悬浮框显示格式 (yyyy/mm/dd)
export const formatDateForDisplay = (dateStr) => {
  if (!dateStr) return dateStr;
  const s = String(dateStr);
  if (s.length === 8 && /^\d+$/.test(s)) {
    return `${s.slice(0, 4)}/${s.slice(4, 6)}/${s.slice(6, 8)}`;
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
    return s.replace(/-/g, '/');
  }
  return s;
};

export const fmt = (num, dec = 2) => {
  if (num === null || num === undefined || isNaN(num)) return '-';
  return Number(num).toFixed(dec);
};

export const fmtVol = (vol) => {
  if (vol === null || vol === undefined || isNaN(vol)) return '-';
  if (vol >= 1e8) return (vol / 1e8).toFixed(2) + '亿';
  if (vol >= 1e4) return (vol / 1e4).toFixed(2) + '万';
  return String(vol);
};

// EMA：首值用第一个样本（与原实现一致）
export const emaSeries = (values, period) => {
  const len = values.length;
  const out = new Array(len);
  if (!len) return out;
  const k = 2 / (period + 1);
  let prev = values[0];
  out[0] = prev;
  for (let i = 1; i < len; i++) {
    prev = values[i] * k + prev * (1 - k);
    out[i] = prev;
  }
  return out;
};

// SMA：滑动窗口累加，O(n)；前 period-1 位为 null（与原 calculateMA 等价）
export const smaSeries = (values, period) => {
  const len = values.length;
  const out = new Array(len).fill(null);
  let sum = 0;
  for (let i = 0; i < len; i++) {
    sum += values[i];
    if (i >= period) sum -= values[i - period];
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
};

/**
 * MACD(12,26,9)
 * @param {Array<{time:string, close:number}>} candles 已按时间升序
 * @returns {Array<{time:string, dif:number, dea:number, macd:number}>}
 */
export const calculateMACD = (candles) => {
  if (!candles || candles.length === 0) return [];
  const closes = candles.map((d) => d.close);
  const emaFast = emaSeries(closes, 12);
  const emaSlow = emaSeries(closes, 26);
  const dif = emaFast.map((f, i) => f - emaSlow[i]);
  const dea = emaSeries(dif, 9);
  return candles.map((d, i) => ({
    time: d.time,
    dif: dif[i],
    dea: dea[i],
    macd: (dif[i] - dea[i]) * 2,
  }));
};

/**
 * 通达信主图公式：MA7 变色线（蓝/红/绿）
 * 判定规则（与后端 app/engine/tdx_status.py 统一口径一致）：
 *   KD（红）= EMA7 上行 && EMA21 上行 && MACD 上行 && (MA10 上行 || 收盘 > MA50)
 *   KK（绿）= (!EMA7 上行 || !EMA21 上行) && !MACD 上行
 * 单 series + per-point color，取「下一个点」的颜色，让 A→B 线段颜色正确。
 */
export const calculateTDXOverlay = (candles, macdRows) => {
  if (!candles || candles.length === 0) {
    return { ma7Data: [], dayColorByTime: new Map(), ma7ByTime: new Map() };
  }
  const closes = candles.map((d) => d.close);
  const ema7 = emaSeries(closes, 7);
  const ema21 = emaSeries(closes, 21);
  const ma7 = smaSeries(closes, 7);
  const ma10 = smaSeries(closes, 10);
  const ma50 = smaSeries(closes, 50);
  const macd = macdRows || calculateMACD(candles);

  const COLOR_HEX = { blue: '#3b82f6', red: '#ef5350', green: '#22c55e' };
  const colorPoints = [];
  for (let i = 0; i < candles.length; i++) {
    if (ma7[i] === null) continue;
    let color = 'blue';
    if (i > 0) {
      const ema7Up = ema7[i] > ema7[i - 1];
      const ema21Up = ema21[i] > ema21[i - 1];
      const ma10Up = ma10[i] !== null && ma10[i - 1] !== null && ma10[i] > ma10[i - 1];
      // 兼容判断：MA10 下行但收盘仍站上 MA50 也按红处理（2026-12 起，与后端口径一致）
      const aboveMa50 = ma50[i] !== null && closes[i] > ma50[i];
      const macdUp = macd[i].macd > macd[i - 1].macd;
      const kd = ema7Up && ema21Up && macdUp && (ma10Up || aboveMa50);
      const kk = (!ema7Up || !ema21Up) && !macdUp;
      if (kd) color = 'red';
      else if (kk) color = 'green';
    }
    colorPoints.push({ time: candles[i].time, value: ma7[i], color });
  }

  const ma7Data = new Array(colorPoints.length);
  const dayColorByTime = new Map();
  const ma7ByTime = new Map();
  for (let i = 0; i < colorPoints.length; i++) {
    const p = colorPoints[i];
    const nextColor = i < colorPoints.length - 1 ? colorPoints[i + 1].color : p.color;
    ma7Data[i] = { time: p.time, value: p.value, color: COLOR_HEX[nextColor] };
    dayColorByTime.set(p.time, p.color);
    ma7ByTime.set(p.time, p.value);
  }
  return { ma7Data, dayColorByTime, ma7ByTime };
};

const EMPTY_CHART_DATA = {
  candles: [],
  volumes: [],
  volMa5Data: [],
  volMa50Data: [],
  macdRows: [],
  ma7Data: [],
  rpsSeries: {},
  times: [],
};

/**
 * 把接口返回的原始日线整理成图表所需的全部序列。
 * 与原实现等价：按日期升序、按时间去重（保留第一条）、成交量按收盘>=开盘上色。
 */
export const buildChartData = (rawData) => {
  if (!rawData || rawData.length === 0) return EMPTY_CHART_DATA;

  const sortedData = rawData.slice().sort((a, b) => {
    return String(a.trade_date || a.date).localeCompare(String(b.trade_date || b.date));
  });

  const seen = new Set();
  const uniqueData = [];
  for (const d of sortedData) {
    const t = formatDateForChart(d.trade_date || d.date);
    if (seen.has(t)) continue;
    seen.add(t);
    uniqueData.push(d);
  }

  // 行情字段可能为 null（停牌/数据缺口），parseFloat 后变 NaN 会让 lightweight-charts
  // 的 setData 断言失败，这里先剔除收盘价无效的 K 线
  const bars = uniqueData.filter((d) => Number.isFinite(parseFloat(d.close)));

  const candles = new Array(bars.length);
  const volumes = new Array(bars.length);
  const volMa5Data = [];
  const volMa50Data = [];
  const rps10 = [];
  const rps20 = [];
  const rps50 = [];
  const rps120 = [];
  const rps250 = [];
  const times = new Array(bars.length);

  for (let i = 0; i < bars.length; i++) {
    const d = bars[i];
    const time = formatDateForChart(d.trade_date || d.date);
    times[i] = time;

    const open = parseFloat(d.open);
    const close = parseFloat(d.close);
    candles[i] = { time, open, high: parseFloat(d.high), low: parseFloat(d.low), close };
    volumes[i] = {
      time,
      value: parseFloat(d.volume || 0),
      color: close >= open ? AQ_STYLES.upColor : AQ_STYLES.downColor,
    };

    if (d.vol_ma5 !== undefined && d.vol_ma5 !== null) {
      const v5 = parseFloat(d.vol_ma5);
      if (!isNaN(v5)) volMa5Data.push({ time, value: v5 });
    }
    if (d.vol_ma50 !== undefined && d.vol_ma50 !== null) {
      const v50 = parseFloat(d.vol_ma50);
      if (!isNaN(v50)) volMa50Data.push({ time, value: v50 });
    }

    // RPS 缺值沿用原口径：用 0 占位（保持既有视觉表现）
    rps10.push({ time, value: d.rps_10 ?? 0 });
    rps20.push({ time, value: d.rps_20 ?? 0 });
    rps50.push({ time, value: d.rps_50 ?? 0 });
    rps120.push({ time, value: d.rps_120 ?? 0 });
    rps250.push({ time, value: d.rps_250 ?? 0 });
  }

  const macdRows = calculateMACD(candles);
  const { ma7Data, dayColorByTime, ma7ByTime } = calculateTDXOverlay(candles, macdRows);

  return {
    candles,
    volumes,
    volMa5Data,
    volMa50Data,
    macdRows,
    ma7Data,
    dayColorByTime,
    ma7ByTime,
    rpsSeries: { rps10, rps20, rps50, rps120, rps250 },
    times,
  };
};

/**
 * 构建 time -> 一行数据 的索引，供十字光标/标签 O(1) 查值。
 * 这是本次性能改造的关键：原实现每次鼠标移动要做 20+ 次线性 find。
 */
export const buildRowIndex = (built) => {
  const rows = new Map();
  if (!built || !built.candles.length) return rows;

  const { candles, volumes, volMa5Data, volMa50Data, macdRows, ma7ByTime, dayColorByTime, rpsSeries } = built;

  const volByTime = new Map(volumes.map((v) => [v.time, v.value]));
  const volMa5ByTime = new Map(volMa5Data.map((v) => [v.time, v.value]));
  const volMa50ByTime = new Map(volMa50Data.map((v) => [v.time, v.value]));
  const macdByTime = new Map(macdRows.map((m) => [m.time, m]));
  const rps10ByTime = new Map((rpsSeries.rps10 || []).map((r) => [r.time, r.value]));
  const rps20ByTime = new Map((rpsSeries.rps20 || []).map((r) => [r.time, r.value]));
  const rps50ByTime = new Map((rpsSeries.rps50 || []).map((r) => [r.time, r.value]));
  const rps120ByTime = new Map((rpsSeries.rps120 || []).map((r) => [r.time, r.value]));
  const rps250ByTime = new Map((rpsSeries.rps250 || []).map((r) => [r.time, r.value]));

  for (let i = 0; i < candles.length; i++) {
    const c = candles[i];
    const prev = i > 0 ? candles[i - 1] : null;
    const chg = prev ? c.close - prev.close : 0;
    const chgPct = prev && prev.close !== 0 ? (chg / prev.close) * 100 : 0;
    rows.set(c.time, {
      idx: i,
      time: c.time,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
      isUp: c.close >= c.open,
      chg,
      chgPct,
      volume: volByTime.get(c.time),
      volMa5: volMa5ByTime.get(c.time),
      volMa50: volMa50ByTime.get(c.time),
      dif: macdByTime.get(c.time)?.dif,
      dea: macdByTime.get(c.time)?.dea,
      macd: macdByTime.get(c.time)?.macd,
      ma7: ma7ByTime.get(c.time),
      dayColor: dayColorByTime.get(c.time) || 'blue',
      rps10: rps10ByTime.get(c.time),
      rps20: rps20ByTime.get(c.time),
      rps50: rps50ByTime.get(c.time),
      rps120: rps120ByTime.get(c.time),
      rps250: rps250ByTime.get(c.time),
    });
  }
  return rows;
};
