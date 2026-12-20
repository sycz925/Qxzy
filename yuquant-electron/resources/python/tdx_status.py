"""
通达信 MA7 变色线状态（红/绿/蓝）统一计算。

口径与 K 线主图 `app/client/src/components/chart/indicators.js::calculateTDXOverlay` 一致：
- EMAD = EMA(CLOSE, 7)、EMAC = EMA(CLOSE, 21)
- MACD = (DIF - DEA) × 2，DIF = EMA12 − EMA26，DEA = EMA(DIF, 9)
- MA10 = MA(CLOSE, 10)、MA50 = MA(CLOSE, 50)
- 红（KD↑）：EMA7↑ 且 EMA21↑ 且 MACD↑ 且（MA10↑ 或 收盘 > MA50）
- 绿（KK↓）：（EMA7↓ 或 EMA21↓）且 MACD↓
- 蓝：其他；不足 7 根（MA7 未成形）记蓝；不足 11 根不能判 MA10↑、
  不足 50 根不能判收盘 > MA50。

所有调用方统一走这里：传入收盘价序列（`calc_status`），或传入
「窗口 × 标的」的收盘价矩阵（`status_from_window`），不再各自实现一份公式。
"""
from typing import Sequence

import numpy as np

STATUS_RED, STATUS_GREEN, STATUS_BLUE = '红', '绿', '蓝'

# 周期状态窗口（根数）：与 K 线主图加载的口径一致 —— 日线 500 根、
# 周线 200 周（由 1000 根日线聚合）、月线 200 月（由 4200 根日线聚合）。
DAY_WINDOW_BARS = 500
WEEK_WINDOW_BARS = 200
MONTH_WINDOW_BARS = 200
WINDOW_BARS = {
    'day': DAY_WINDOW_BARS,
    'week': WEEK_WINDOW_BARS,
    'month': MONTH_WINDOW_BARS,
}

# 少于该根数 MA7 未成形 → 记蓝
MIN_BARS = 7
# MA10 上行至少需要 11 根（MA10 当前值 + 前值）
MIN_BARS_RED = 11
# 收盘价比较 MA50 至少需要 50 根
MIN_BARS_MA50 = 50


def _ema_list(values: Sequence[float], period: int) -> list:
    """单序列 EMA（以第一根为种子，与前端 emaSeries 一致）。"""
    k = 2.0 / (period + 1.0)
    out = [float(values[0])]
    prev = out[0]
    for value in values[1:]:
        prev = float(value) * k + prev * (1.0 - k)
        out.append(prev)
    return out


def calc_status(closes: Sequence[float]) -> str:
    """单序列状态：红 / 绿 / 蓝。

    入参为某一周期（日线 / 周线 / 月线）的收盘价序列（时间升序）。
    """
    n = len(closes)
    if n < MIN_BARS:
        return STATUS_BLUE

    emad = _ema_list(closes, 7)
    emac = _ema_list(closes, 21)

    ema_fast = _ema_list(closes, 12)
    ema_slow = _ema_list(closes, 26)
    dif = [f - s for f, s in zip(ema_fast, ema_slow)]
    dea = _ema_list(dif, 9)
    macd = [(d - e) * 2 for d, e in zip(dif, dea)]

    cur, prev = n - 1, n - 2
    up7 = emad[cur] > emad[prev]
    up21 = emac[cur] > emac[prev]
    macd_up = macd[cur] > macd[prev]

    ma10_up = n >= MIN_BARS_RED and (
        sum(closes[-10:]) / 10 > sum(closes[-11:-1]) / 10
    )
    above_ma50 = n >= MIN_BARS_MA50 and (
        closes[-1] > sum(closes[-MIN_BARS_MA50:]) / MIN_BARS_MA50
    )

    if up7 and up21 and macd_up and (ma10_up or above_ma50):
        return STATUS_RED
    if (not up7 or not up21) and not macd_up:
        return STATUS_GREEN
    return STATUS_BLUE


# --------------------------------------------------------------------------- #
# 向量化实现：一次算「窗口 × 标的」矩阵的末端状态（历史回填 / 全市场批量用）
# --------------------------------------------------------------------------- #
def ema_series(mat: np.ndarray, span: int) -> np.ndarray:
    """按行（时间）递推 EMA，返回同形状矩阵（以第一根为种子，与 calc_status 一致）。"""
    k = 2.0 / (span + 1.0)
    out = np.empty_like(mat, dtype=float)
    out[0] = mat[0]
    for i in range(1, mat.shape[0]):
        out[i] = mat[i] * k + out[i - 1] * (1.0 - k)
    return out


def valid_counts(mat: np.ndarray) -> np.ndarray:
    """每列的真实有效样本根数（NaN 不计）。"""
    return np.sum(~np.isnan(mat), axis=0)


def _nanmean_cols(win: np.ndarray) -> np.ndarray:
    """按列求 nanmean（全 NaN 列返回 NaN，不产生 RuntimeWarning）。"""
    valid = ~np.isnan(win)
    cnt = valid.sum(axis=0)
    total = np.where(valid, win, 0.0).sum(axis=0)
    out = np.full(win.shape[1], np.nan, dtype=float)
    nz = cnt > 0
    out[nz] = total[nz] / cnt[nz]
    return out


def status_from_window(mat: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """mat: (窗口长度, 标的数) 收盘价矩阵（时间升序，空位可 NaN）；counts: 每列有效根数。

    返回每列的状态数组（红/绿/蓝），与 `calc_status` 对同一序列的结果一致。
    """
    n_stocks = mat.shape[1]
    status = np.full(n_stocks, STATUS_BLUE, dtype=object)
    if mat.shape[0] < 2 or n_stocks == 0:
        return status

    ema7 = ema_series(mat, 7)
    ema21 = ema_series(mat, 21)
    fast = ema_series(mat, 12)
    slow = ema_series(mat, 26)
    dif = fast - slow
    dea = ema_series(dif, 9)
    macd = (dif - dea) * 2.0

    with np.errstate(invalid='ignore'):
        up7 = ema7[-1] > ema7[-2]
        up21 = ema21[-1] > ema21[-2]
        up_macd = macd[-1] > macd[-2]

        if mat.shape[0] >= MIN_BARS_RED:
            ma10_up = (
                (_nanmean_cols(mat[-10:]) > _nanmean_cols(mat[-11:-1]))
                & (counts >= MIN_BARS_RED)
            )
        else:
            ma10_up = np.zeros(n_stocks, dtype=bool)

        if mat.shape[0] >= MIN_BARS_MA50:
            above_ma50 = (
                (counts >= MIN_BARS_MA50)
                & (mat[-1] > _nanmean_cols(mat[-MIN_BARS_MA50:]))
            )
        else:
            above_ma50 = np.zeros(n_stocks, dtype=bool)

        red = up7 & up21 & up_macd & (ma10_up | above_ma50)
        green = (~up7 | ~up21) & ~up_macd

    status = np.where(red, STATUS_RED, np.where(green, STATUS_GREEN, STATUS_BLUE)).astype(object)
    status = np.where(counts >= MIN_BARS, status, STATUS_BLUE)
    return status
