/**
 * 画图持久化（只写浏览器 localStorage，不落数据库）
 *
 * 设计要点：
 * 1. 键：`<品种>-<代码>-<周期号>`，例如 `stock-601869-1`（1 日线 / 2 周线 / 3 月线）
 * 2. 值：图形数组，只存「能在图上还原位置」的字段
 * 3. 读：本 key 存在就直接用，**不再迁移**（避免「删掉的图形被旧键搬回来」）；
 *    只有完全没有自己的 key 时才做一次性迁移并删旧键
 * 4. 写：**空数组不落盘**（图被删光是「没有图形」，不是「有 0 个图形」）——
 *    直接删键，免得 localStorage 里堆满 `index-000688-1: []` 这种垃圾
 * 5. 纯函数 + try/catch，localStorage 不可用时返回 false，不抛异常
 */

/** 周期 → 存储后缀 */
export const PERIOD_NO = { day: 1, week: 2, month: 3 };

/** 画图存储键：`stock-000000-1`（品种-代码-周期） */
export const storageKeyFor = (marketType, code, period) =>
  `${marketType || 'stock'}-${code || ''}-${PERIOD_NO[period] || 1}`;

/** 旧键：v1 按周期分桶 / v2 按标的共享（仅作为迁移来源） */
const legacyV1Key = (marketType, code, period) =>
  `tv_drawings:v1:${marketType || 'stock'}:${code || ''}:${period || 'day'}`;
const legacyV2Key = (marketType, code) => `tv_drawings:v2:${marketType || 'stock'}:${code || ''}`;

const LINE_MODES = ['segment', 'ray'];
const RECT_MODES = ['rect'];
export const isLineShape = (s) => !!s && LINE_MODES.indexOf(s.mode) >= 0;
export const isRectShape = (s) => !!s && RECT_MODES.indexOf(s.mode) >= 0;

/** 图形指纹：迁移去重用 */
export const shapeSignature = (s) =>
  [s && s.mode, s && s.anchorTime, s && s.anchorPrice, s && s.endTime, s && s.bars, s && s.pct, s && s.endPrice].join('|');

/** 是否值得落盘：预览态不存；线条要有终点；矩形要有两个对角点；范围框至少跨 1 根 */
export const isStorable = (s) => {
  if (!s || !s.anchorTime || s.preview) return false;
  if (isLineShape(s)) return !!s.endTime;
  if (isRectShape(s)) return !!s.endTime && Number(s.endPrice) > 0;
  return Math.round(s.bars || 0) >= 1;
};

/** 序列化：去掉运行时字段（id / preview / selected） */
export const serializeShapes = (list) =>
  (list || [])
    .filter(isStorable)
    .map((s) => {
      const out = { ...s };
      delete out.id;
      delete out.preview;
      delete out.selected;
      return out;
    });

const parseArray = (raw) => {
  try {
    const v = JSON.parse(raw || '[]');
    return Array.isArray(v) ? v : [];
  } catch (e) {
    return [];
  }
};

/** 清掉该标的可能残留的旧键（v1 按周期 / v2 按标的） */
const clearLegacyFor = (store, meta = {}) => {
  [legacyV1Key(meta.marketType, meta.code, meta.period), legacyV2Key(meta.marketType, meta.code)].forEach((k) => {
    store.removeItem(k);
  });
};

/**
 * 读取某个键下的图形。
 * 只有「完全没有自己的键」时才从旧键迁移一次，并把旧键删掉。
 */
export const loadShapes = (key, meta = {}) => {
  let store = null;
  try {
    store = window.localStorage;
  } catch (e) {
    return [];
  }
  if (!store) return [];

  const own = store.getItem(key);
  if (own !== null) {
    const ownArr = parseArray(own);
    if (!ownArr.length) {
      // 历史遗留的空数组键（旧版本把「删光」写成了 `[]`）：顺手清掉，别占存储
      try {
        store.removeItem(key);
        clearLegacyFor(store, meta);
      } catch (e) {
        /* 清不掉也不影响本次渲染 */
      }
    }
    return ownArr;
  }

  const sources = [];
  const used = [];
  [legacyV1Key(meta.marketType, meta.code, meta.period), legacyV2Key(meta.marketType, meta.code)].forEach((k) => {
    const arr = parseArray(store.getItem(k));
    if (arr.length) {
      sources.push(arr);
      used.push(k);
    }
  });
  if (!sources.length) return [];

  const seen = new Set();
  const merged = [];
  sources.forEach((arr) =>
    arr.forEach((it) => {
      const sig = shapeSignature(it);
      if (seen.has(sig)) return;
      seen.add(sig);
      merged.push(it);
    }),
  );
  try {
    const payload = serializeShapes(merged);
    if (payload.length) store.setItem(key, JSON.stringify(payload));
    used.forEach((k) => store.removeItem(k));
  } catch (e) {
    /* 写失败也不影响本次渲染 */
  }
  return merged;
};

/** 写入（返回是否成功，不抛）；空数组 → 删键，不占存储 */
export const saveShapes = (key, list) => {
  if (!key) return false;
  try {
    const payload = serializeShapes(list);
    if (!payload.length) {
      window.localStorage.removeItem(key);
      return true;
    }
    window.localStorage.setItem(key, JSON.stringify(payload));
    return true;
  } catch (e) {
    return false;
  }
};

/** 画图键的形状：`<品种>-<代码>-<周期号>`，品种可能是 stock/index/etf/sector */
export const SHAPE_KEY_PATTERN = /^(stock|index|etf|sector|market|concept)-[\w.]*-[123]$/;

/**
 * 清理 localStorage 里所有「空数组」画图键。
 *
 * 旧版本把「图被删光」写成了 `[]`（当时用来防止旧键复活），于是每个看过的标的
 * 都会留下 `index-000688-1: []` 这种没有任何信息量的键。现在把这类垃圾一次性扫掉。
 * 返回清理条数。
 */
export const cleanupEmptyShapes = () => {
  try {
    const store = window.localStorage;
    const keys = [];
    for (let i = 0; i < store.length; i += 1) keys.push(store.key(i));
    let removed = 0;
    keys.forEach((k) => {
      if (!k || !SHAPE_KEY_PATTERN.test(k)) return;
      if (parseArray(store.getItem(k)).length) return;
      try {
        store.removeItem(k);
        removed += 1;
      } catch (e) {
        /* 单个键删不掉不影响其它 */
      }
    });
    return removed;
  } catch (e) {
    return 0;
  }
};

/** 给读出来的图形补运行时字段（id 递增、强制非预览） */
export const hydrateShapes = (list) =>
  (list || [])
    .filter(isStorable)
    .map((s, i) => ({ ...s, id: i + 1, preview: false }));
