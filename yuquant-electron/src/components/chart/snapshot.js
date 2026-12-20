/**
 * K 线图顶部行情快照的纯函数（高/开/低/均/换/量/额/市值）
 *
 * 后端 `app/server/services/quote_snapshot_service.py` 只给原始数值，
 * 单位换算与显示口径全部收在这里，便于单测（tests/test_quote_snapshot.py 真跑本文件）。
 */

export const SNAPSHOT_FONT = 'Consolas, Monaco, "Courier New", monospace';

/** 价格相对昨收的涨跌色调：'up' 红 / 'down' 绿 / 'flat' 黑 */
export function toneForPrice(value, prevClose) {
  if (value == null || prevClose == null) return 'flat';
  const v = Number(value);
  const p = Number(prevClose);
  if (!Number.isFinite(v) || !Number.isFinite(p) || p === 0) return 'flat';
  if (v > p) return 'up';
  if (v < p) return 'down';
  return 'flat';
}

/** 字段顺序即页面显示顺序 */
export const SNAPSHOT_FIELDS = [
  { key: 'high', label: '高', color: '#ef5350' },
  { key: 'open', label: '开', color: '#d1d5db' },
  { key: 'low', label: '低', color: '#26a69a' },
  { key: 'avg', label: '均', color: '#f59e0b' },
  { key: 'turnover', label: '换', color: '#d1d5db' },
  { key: 'volume', label: '量', color: '#d1d5db' },
  { key: 'amount', label: '额', color: '#d1d5db' },
  { key: 'market_cap', label: '市值', color: '#d1d5db' },
];

/** 成交量：股 → 手（1 手 = 100 股），按量级显示万手/亿手 */
export function formatSnapshotVolume(shares) {
  if (shares == null || Number.isNaN(Number(shares))) return '-';
  const lots = Number(shares) / 100;
  if (lots >= 1e8) return `${(lots / 1e8).toFixed(2)}亿手`;
  if (lots >= 1e4) return `${(lots / 1e4).toFixed(2)}万手`;
  return `${Math.round(lots)}手`;
}

/** 金额：元 → 亿 / 万亿 */
export function formatSnapshotMoney(value) {
  if (value == null || Number.isNaN(Number(value))) return '-';
  const v = Number(value);
  if (v >= 1e12) return `${(v / 1e12).toFixed(2)}万亿`;
  if (v >= 1e8) return `${(v / 1e8).toFixed(2)}亿`;
  if (v >= 1e4) return `${(v / 1e4).toFixed(2)}万`;
  return `${v.toFixed(2)}元`;
}

/** 价格类字段：个股两位小数、ETF 三位（与 K 线价格轴一致） */
export function formatSnapshotPrice(value, decimals = 2) {
  if (value == null || Number.isNaN(Number(value))) return '-';
  return Number(value).toFixed(decimals);
}

/** 首屏大字：最新价 + 涨跌幅（m21284） */
export function buildSnapshotPrimary(snapshot, marketType = 'stock') {
  if (!snapshot || !snapshot.trade_date) return null;
  const priceDec = marketType === 'etf' ? 3 : 2;
  const close = snapshot.close == null ? null : Number(snapshot.close);
  const pct = snapshot.change_pct == null ? null : Number(snapshot.change_pct);
  return {
    close: {
      text: close == null ? '-' : close.toFixed(priceDec),
      tone: toneForPrice(close, snapshot.prev_close),
    },
    change: {
      text: pct == null ? '-' : `${pct > 0 ? '+' : ''}${pct.toFixed(2)}%`,
      tone: pct == null || pct === 0 ? 'flat' : pct > 0 ? 'up' : 'down',
    },
  };
}

/** 把快照转成 8 个展示项；没有交易日（未加载）返回空数组
 *  价格类字段（高/开/低/均）各自与昨收比较决定红绿黑（m21284） */
export function buildSnapshotItems(snapshot, marketType = 'stock') {
  if (!snapshot || !snapshot.trade_date) return [];
  const priceDec = marketType === 'etf' ? 3 : 2;
  return SNAPSHOT_FIELDS.map(({ key, label, color }) => {
    let text = '-';
    let tone = 'flat';
    if (key === 'high' || key === 'open' || key === 'low' || key === 'avg') {
      text = formatSnapshotPrice(snapshot[key], priceDec);
      tone = toneForPrice(snapshot[key], snapshot.prev_close);
    } else if (key === 'turnover') {
      text = snapshot.turnover == null ? '-' : `${Number(snapshot.turnover).toFixed(2)}%`;
    } else if (key === 'volume') {
      text = formatSnapshotVolume(snapshot.volume);
    } else if (key === 'amount') {
      text = formatSnapshotMoney(snapshot.amount);
    } else if (key === 'market_cap') {
      text = formatSnapshotMoney(snapshot.market_cap);
    }
    return { key, label, color, text, tone };
  });
}
