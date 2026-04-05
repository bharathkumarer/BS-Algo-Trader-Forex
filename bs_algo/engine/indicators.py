"""
IndicatorEngine — computes the core indicators used by BS Algo v5.

Only computes base indicators (EMAs, RSI, MACD, ATR, VWAP, volume, candle basics).
Duplicate computations removed — these are handled by their dedicated engines:
  - UT Bot           → ut_bot.py
  - Market Structure  → market_structure.py  (also computes price action)
  - RSI Divergence    → confluence.py (internal)
  - Composite Scores  → confluence.py (vol_score, ind_score, regime_score)
  - ADX / Regime      → confluence.py (internal)
"""

from __future__ import annotations

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Helpers — Pine Script built-in equivalents
# ---------------------------------------------------------------------------

def _ema(series: pd.Series, period: int) -> pd.Series:
    """ta.ema — exponential moving average (same as Pine Script)."""
    return series.ewm(span=period, adjust=False).mean()


def _sma(series: pd.Series, period: int) -> pd.Series:
    """ta.sma — simple moving average."""
    return series.rolling(window=period, min_periods=period).mean()


def _rma(series: pd.Series, period: int) -> pd.Series:
    """ta.rma — Wilder's smoothed moving average (Pine Script RMA).
    Equivalent to ewm(alpha=1/period, adjust=False)."""
    return series.ewm(alpha=1.0 / period, adjust=False).mean()


def _rsi(close: pd.Series, period: int) -> pd.Series:
    """ta.rsi — relative strength index using RMA smoothing."""
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = (-delta).clip(lower=0)
    avg_gain = _rma(gain, period)
    avg_loss = _rma(loss, period)
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100.0 - 100.0 / (1.0 + rs)


def _macd(close: pd.Series, fast: int, slow: int, signal: int):
    """ta.macd — returns (macdLine, signalLine, histogram)."""
    fast_ema = _ema(close, fast)
    slow_ema = _ema(close, slow)
    macd_line = fast_ema - slow_ema
    signal_line = _ema(macd_line, signal)
    histogram = macd_line - signal_line
    return macd_line, signal_line, histogram


def _true_range(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    """ta.tr(true) — true range using previous close."""
    prev_close = close.shift(1)
    tr1 = high - low
    tr2 = (high - prev_close).abs()
    tr3 = (low - prev_close).abs()
    return pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)


def _atr(high: pd.Series, low: pd.Series, close: pd.Series, period: int) -> pd.Series:
    """ta.atr — average true range using RMA."""
    tr = _true_range(high, low, close)
    return _rma(tr, period)


# ---------------------------------------------------------------------------
# Default settings — mirrors Pine Script input() defaults
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS: dict = {
    # EMAs
    "ema_fast": 9,
    "ema_mid": 21,
    "ema_slow50": 50,
    "ema_htf": 200,
    # RSI
    "rsi_len": 14,
    # MACD
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_sig": 9,
    # ATR
    "atr_len": 14,
    # Volume
    "vol_avg_len": 20,
    "vol_spike_thresh": 1.4,
}


# ---------------------------------------------------------------------------
# IndicatorEngine
# ---------------------------------------------------------------------------

class IndicatorEngine:
    """Compute base indicators used by BS Algo v5.

    Parameters
    ----------
    settings : dict, optional
        Override any key in DEFAULT_SETTINGS.
    """

    def __init__(self, settings: dict | None = None):
        self.cfg = {**DEFAULT_SETTINGS, **(settings or {})}

    # -----------------------------------------------------------------------
    # Public entry point
    # -----------------------------------------------------------------------

    def compute(self, df: pd.DataFrame, timeframe_minutes: float = 5.0) -> dict:
        """Compute base indicators on an OHLCV DataFrame.

        Parameters
        ----------
        df : DataFrame
            Must contain columns: open, high, low, close, volume, datetime
        timeframe_minutes : float
            Chart timeframe in minutes (e.g. 5, 15, 60, 1440).

        Returns
        -------
        dict
            Keys map to every computed series / scalar.  All pandas Series
            are aligned to *df.index*.
        """
        cfg = self.cfg
        o = df["open"]
        h = df["high"]
        l = df["low"]  # noqa: E741
        c = df["close"]
        v = df["volume"]

        # Timeframe booleans  (Pine: lines 124-128)
        is_intraday = timeframe_minutes < 1440
        is_scalp_tf = timeframe_minutes <= 15
        is_swing_tf = 15 < timeframe_minutes <= 240
        is_daily_plus = timeframe_minutes >= 1440

        # ── EMAs (Pine: lines 169-173) ────────────────────────────────────
        fast_ema = _ema(c, cfg["ema_fast"])
        mid_ema = _ema(c, cfg["ema_mid"])
        ema50 = _ema(c, cfg["ema_slow50"])
        ema200 = _ema(c, cfg["ema_htf"])

        # ── EMA slope (Pine: lines 176-178) ──────────────────────────────
        ema50_slope = ema50 - ema50.shift(3)
        ema50_rising = ema50_slope > 0
        ema50_falling = ema50_slope < 0

        # ── RSI (Pine: line 181) ─────────────────────────────────────────
        rsi_val = _rsi(c, cfg["rsi_len"])

        # ── MACD (Pine: line 184) ────────────────────────────────────────
        macd_line, signal_line, hist_line = _macd(
            c, cfg["macd_fast"], cfg["macd_slow"], cfg["macd_sig"]
        )

        # ── ATR (Pine: line 187) ─────────────────────────────────────────
        atr_val = _atr(h, l, c, cfg["atr_len"])

        # ── VWAP (Pine: line 190) ────────────────────────────────────────
        hlc3 = (h + l + c) / 3.0
        _has_vol = v.sum() > 0
        if is_intraday and _has_vol:
            # Cumulative VWAP within each trading day
            if "datetime" in df.columns:
                dt = pd.to_datetime(df["datetime"])
                day = dt.dt.date
                cum_vol = v.groupby(day).cumsum()
                cum_vv = (hlc3 * v).groupby(day).cumsum()
                vwap_val = cum_vv / cum_vol.replace(0, np.nan)
            else:
                cum_vol = v.cumsum()
                cum_vv = (hlc3 * v).cumsum()
                vwap_val = cum_vv / cum_vol.replace(0, np.nan)
        else:
            # No volume data or non-intraday: use EMA50 as VWAP proxy (Pine: ema50)
            vwap_val = ema50.copy()

        # ── Volume (Pine: lines 193-197) ─────────────────────────────────
        vol_avg = _sma(v, cfg["vol_avg_len"])
        vol_ratio = v / vol_avg.clip(lower=1)
        vol_spike = vol_ratio >= cfg["vol_spike_thresh"]
        vol_above_avg = vol_ratio >= 1.0
        low_volume = vol_ratio < 0.5

        # ── Candle basics (Pine: lines 200-201) ─────────────────────────
        green_candle = c > o
        red_candle = c < o

        # ── Body / wick sizes (Pine: lines 270-273) ─────────────────────
        body_size = (c - o).abs()
        upper_wick = h - pd.concat([c, o], axis=1).max(axis=1)
        lower_wick = pd.concat([c, o], axis=1).min(axis=1) - l
        total_range = h - l

        # ── Return all computed values ─────────────────────────────────
        return {
            # Timeframe flags
            "is_intraday": is_intraday,
            "is_scalp_tf": is_scalp_tf,
            "is_swing_tf": is_swing_tf,
            "is_daily_plus": is_daily_plus,
            # EMAs
            "fast_ema": fast_ema,
            "mid_ema": mid_ema,
            "ema50": ema50,
            "ema200": ema200,
            # EMA slope
            "ema50_slope": ema50_slope,
            "ema50_rising": ema50_rising,
            "ema50_falling": ema50_falling,
            # RSI
            "rsi_val": rsi_val,
            # MACD
            "macd_line": macd_line,
            "signal_line": signal_line,
            "hist_line": hist_line,
            # ATR
            "atr_val": atr_val,
            # VWAP
            "vwap_val": vwap_val,
            # Volume
            "vol_avg": vol_avg,
            "vol_ratio": vol_ratio,
            "vol_spike": vol_spike,
            "vol_above_avg": vol_above_avg,
            "low_volume": low_volume,
            # Candle analysis
            "green_candle": green_candle,
            "red_candle": red_candle,
            "body_size": body_size,
            "upper_wick": upper_wick,
            "lower_wick": lower_wick,
            "total_range": total_range,
        }
