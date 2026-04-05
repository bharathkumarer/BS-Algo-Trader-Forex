"""
UT Bot Engine — exact 1:1 translation of Pine Script lines 132-163.

Pine Script source (BS_Algo_Indicator_v5_1.pine.txt):
    float utSrc    = close
    float utXATR   = ta.atr(utATRPeriod)
    float utNLoss  = utKeyValue * utXATR

    var float utTrailStop = 0.0
    utTrailStop := utSrc > nz(utTrailStop[1],0) and utSrc[1] > nz(utTrailStop[1],0)
                     ? math.max(nz(utTrailStop[1]), utSrc - utNLoss)
                   : utSrc < nz(utTrailStop[1],0) and utSrc[1] < nz(utTrailStop[1],0)
                     ? math.min(nz(utTrailStop[1]), utSrc + utNLoss)
                   : utSrc > nz(utTrailStop[1],0)
                     ? utSrc - utNLoss
                     : utSrc + utNLoss

    var int utPos = 0
    utPos := utSrc[1] < nz(utTrailStop[1],0) and utSrc > nz(utTrailStop[1],0) ?  1
           : utSrc[1] > nz(utTrailStop[1],0) and utSrc < nz(utTrailStop[1],0) ? -1
           : nz(utPos[1], 0)

    bool utBotBuy  = ta.crossover(utSrc, utTrailStop)
    bool utBotSell = ta.crossunder(utSrc, utTrailStop)
    bool utBullish = utSrc > utTrailStop
    bool utBearish = utSrc < utTrailStop
"""

from __future__ import annotations

import numpy as np
import pandas as pd


class UTBotEngine:
    """UT Bot ATR trailing-stop engine."""

    DEFAULT_SETTINGS = {
        "key_value": 3.0,    # utKeyValue — ATR multiplier
        "atr_period": 10,    # utATRPeriod
    }

    def __init__(self, settings: dict | None = None):
        cfg = {**self.DEFAULT_SETTINGS, **(settings or {})}
        self.key_value: float = float(cfg["key_value"])
        self.atr_period: int = int(cfg["atr_period"])

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def compute(self, df: pd.DataFrame) -> dict[str, np.ndarray]:
        """Compute UT Bot outputs from an OHLCV DataFrame.

        Parameters
        ----------
        df : pd.DataFrame
            Must contain at least columns: ``high``, ``low``, ``close``.

        Returns
        -------
        dict with keys:
            trail_stop  – np.ndarray[float64]
            position    – np.ndarray[int64]
            buy_signal  – np.ndarray[bool]
            sell_signal – np.ndarray[bool]
            bullish     – np.ndarray[bool]
            bearish     – np.ndarray[bool]
        """
        close = df["close"].to_numpy(dtype=np.float64)
        high = df["high"].to_numpy(dtype=np.float64)
        low = df["low"].to_numpy(dtype=np.float64)
        n = len(close)

        # Extract dates for session-break detection (overnight gap exclusion)
        dates = df["datetime"].dt.date.to_numpy() if "datetime" in df.columns else None

        # ── ta.atr(utATRPeriod) ──────────────────────────────────────
        atr = self._atr(high, low, close, self.atr_period, dates)

        # ── utNLoss = utKeyValue * utXATR ────────────────────────────
        n_loss = self.key_value * atr

        # ── Trailing stop (var float utTrailStop = 0.0) ─────────────
        # Must iterate bar-by-bar because each bar depends on the
        # previous bar's trail_stop (Pine Script ``var`` persistence).
        trail_stop = np.zeros(n, dtype=np.float64)
        position = np.zeros(n, dtype=np.int64)

        for i in range(n):
            if i == 0:
                # First bar: no previous state → Pine ``nz(utTrailStop[1], 0)`` == 0
                prev_trail = 0.0
                prev_close = 0.0
                prev_pos = 0
            else:
                prev_trail = trail_stop[i - 1]
                prev_close = close[i - 1]
                prev_pos = position[i - 1]

            src = close[i]
            nl = n_loss[i]

            # ── utTrailStop lines 140-142 ────────────────────────────
            if src > prev_trail and prev_close > prev_trail:
                trail_stop[i] = max(prev_trail, src - nl)
            elif src < prev_trail and prev_close < prev_trail:
                trail_stop[i] = min(prev_trail, src + nl)
            elif src > prev_trail:
                trail_stop[i] = src - nl
            else:
                trail_stop[i] = src + nl

            # ── utPos lines 146-147 ─────────────────────────────────
            if prev_close < prev_trail and src > prev_trail:
                position[i] = 1
            elif prev_close > prev_trail and src < prev_trail:
                position[i] = -1
            else:
                position[i] = prev_pos

        # ── Crossover / crossunder signals (lines 150-151) ──────────
        # ta.crossover(utSrc, utTrailStop):  prev_close <= prev_trail AND close > trail
        # ta.crossunder(utSrc, utTrailStop): prev_close >= prev_trail AND close < trail
        prev_close_arr = np.empty(n, dtype=np.float64)
        prev_close_arr[0] = np.nan
        prev_close_arr[1:] = close[:-1]

        prev_trail_arr = np.empty(n, dtype=np.float64)
        prev_trail_arr[0] = np.nan
        prev_trail_arr[1:] = trail_stop[:-1]

        buy_signal = (prev_close_arr <= prev_trail_arr) & (close > trail_stop)
        sell_signal = (prev_close_arr >= prev_trail_arr) & (close < trail_stop)

        # First bar can never be a crossover/crossunder
        buy_signal[0] = False
        sell_signal[0] = False

        # ── Directional state (lines 154-155) ───────────────────────
        bullish = close > trail_stop
        bearish = close < trail_stop

        return {
            "trail_stop": trail_stop,
            "position": position,
            "buy_signal": buy_signal,
            "sell_signal": sell_signal,
            "bullish": bullish,
            "bearish": bearish,
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray,
             period: int, dates=None) -> np.ndarray:
        """Wilders-smoothed ATR (matches Pine Script ``ta.atr``).

        When ``dates`` is provided, overnight gaps between sessions are excluded
        from the True Range (uses H-L only for the first bar of each new session).
        This prevents multi-day 1-minute data from inflating the ATR due to gaps,
        keeping the trail-stop distance consistent with TradingView's intraday view.
        """
        n = len(close)
        tr = np.empty(n, dtype=np.float64)
        tr[0] = high[0] - low[0]
        for i in range(1, n):
            if dates is not None and dates[i] != dates[i - 1]:
                # First bar of a new session — exclude the overnight gap
                tr[i] = high[i] - low[i]
            else:
                tr[i] = max(high[i] - low[i],
                            abs(high[i] - close[i - 1]),
                            abs(low[i] - close[i - 1]))

        # Pine ta.atr uses RMA (Wilder's smoothing):
        #   rma[0..period-1] = SMA of first `period` bars
        #   rma[i] = (prev_rma * (period - 1) + tr[i]) / period
        atr = np.empty(n, dtype=np.float64)
        atr[:period] = np.nan
        atr[period - 1] = np.mean(tr[:period])
        for i in range(period, n):
            atr[i] = (atr[i - 1] * (period - 1) + tr[i]) / period

        # Back-fill the NaN warmup bars with the first valid ATR so the
        # trailing stop can still compute on early bars.
        first_valid = atr[period - 1]
        atr[:period - 1] = first_valid

        return atr
