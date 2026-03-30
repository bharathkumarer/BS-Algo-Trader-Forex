"""
IndicatorEngine — exact 1:1 translation of BS Algo v5 Pine Script
indicator calculations (lines 166-375).

All formulas, variable names, and logic match the Pine Script source.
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


def _crossover(a: pd.Series, b: pd.Series) -> pd.Series:
    """ta.crossover — True when *a* crosses above *b*."""
    return (a > b) & (a.shift(1) <= b.shift(1))


def _crossunder(a: pd.Series, b: pd.Series) -> pd.Series:
    """ta.crossunder — True when *a* crosses below *b*."""
    return (a < b) & (a.shift(1) >= b.shift(1))


def _highest(series: pd.Series, period: int) -> pd.Series:
    """ta.highest — rolling max."""
    return series.rolling(window=period, min_periods=1).max()


def _lowest(series: pd.Series, period: int) -> pd.Series:
    """ta.lowest — rolling min."""
    return series.rolling(window=period, min_periods=1).min()


def _pivothigh(series: pd.Series, left: int, right: int) -> pd.Series:
    """ta.pivothigh — pivot high detection.
    Value is non-NaN *right* bars after the actual pivot bar,
    matching Pine Script convention (value appears at bar_index,
    referring to the bar *right* bars earlier)."""
    result = pd.Series(np.nan, index=series.index)
    arr = series.values
    n = len(arr)
    for i in range(left, n - right):
        val = arr[i]
        is_pivot = True
        for j in range(i - left, i):
            if arr[j] > val:
                is_pivot = False
                break
        if is_pivot:
            for j in range(i + 1, i + right + 1):
                if arr[j] > val:
                    is_pivot = False
                    break
        if is_pivot:
            # Pine Script reports the pivot *right* bars later
            result.iloc[i + right] = val
    return result


def _pivotlow(series: pd.Series, left: int, right: int) -> pd.Series:
    """ta.pivotlow — pivot low detection."""
    result = pd.Series(np.nan, index=series.index)
    arr = series.values
    n = len(arr)
    for i in range(left, n - right):
        val = arr[i]
        is_pivot = True
        for j in range(i - left, i):
            if arr[j] < val:
                is_pivot = False
                break
        if is_pivot:
            for j in range(i + 1, i + right + 1):
                if arr[j] < val:
                    is_pivot = False
                    break
        if is_pivot:
            result.iloc[i + right] = val
    return result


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
    "rsi_ob": 70,
    "rsi_os": 30,
    "rsi_div_lb": 14,
    "div_freshness": 10,
    # MACD
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_sig": 9,
    # ATR
    "atr_len": 14,
    # Volume
    "vol_avg_len": 20,
    "vol_spike_thresh": 1.4,
    # Structure
    "struct_len": 10,
    # SD / candle lookback
    "sd_lookback": 20,
    # UT Bot
    "ut_key_value": 3.0,
    "ut_atr_period": 10,
}


# ---------------------------------------------------------------------------
# IndicatorEngine
# ---------------------------------------------------------------------------

class IndicatorEngine:
    """Compute every indicator used by BS Algo v5.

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
        """Compute all indicators on an OHLCV DataFrame.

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

        # ── Strong candles (Pine: lines 256-257) ────────────────────────
        sd_lb = cfg["sd_lookback"]
        half_lb = max(sd_lb // 2, 1)
        strong_bull_candle = (
            (c > o)
            & ((c - o) > atr_val * 0.6)
            & (l <= _lowest(l, half_lb))
        )
        strong_bear_candle = (
            (o > c)
            & ((o - c) > atr_val * 0.6)
            & (h >= _highest(h, half_lb))
        )

        # ── Order Blocks (Pine: lines 259-260) ──────────────────────────
        bull_ob = (
            (c.shift(1) < o.shift(1))
            & (c > o)
            & ((c - o) > atr_val * 0.8)
            & (c > h.shift(1))
        )
        bear_ob = (
            (c.shift(1) > o.shift(1))
            & (o > c)
            & ((o - c) > atr_val * 0.8)
            & (c < l.shift(1))
        )

        # ── Fair Value Gaps (Pine: lines 262-263) ────────────────────────
        bull_fvg = (l > h.shift(2)) & (c.shift(1) > o.shift(1))
        bear_fvg = (h < l.shift(2)) & (c.shift(1) < o.shift(1))

        # ── Liquidity Sweeps (Pine: lines 265-268) ──────────────────────
        prev_low5 = _lowest(l, 10).shift(1)
        prev_high5 = _highest(h, 10).shift(1)
        bull_liq_sweep = (l < prev_low5) & (c > prev_low5) & (c > o)
        bear_liq_sweep = (h > prev_high5) & (c < prev_high5) & (c < o)

        # ── Rejection candles (Pine: lines 274-275) ─────────────────────
        bull_rejection = (
            (lower_wick > body_size * 2)
            & (lower_wick > upper_wick * 2)
            & (total_range > atr_val * 0.5)
        )
        bear_rejection = (
            (upper_wick > body_size * 2)
            & (upper_wick > lower_wick * 2)
            & (total_range > atr_val * 0.5)
        )

        # ── Market Structure — BOS / CHOCH (Pine: lines 207-248) ───────
        struct_len = cfg["struct_len"]
        piv_high = _pivothigh(h, struct_len, struct_len)
        piv_low = _pivotlow(l, struct_len, struct_len)

        (
            last_sh, prev_sh, last_sl, prev_sl,
            struct_bias,
            hh, hl_struct, lh, ll_struct,
            bull_struct, bear_struct,
            bos_up, bos_down, choch_up, choch_down,
            struct_score,
        ) = self._compute_structure(
            piv_high, piv_low, c, ema200
        )

        # ── Volume Intelligence (Pine: lines 289-299) ──────────────────
        vol_sma5 = _sma(v, 5)
        vol_sma5p = vol_sma5.shift(5)
        accumulation = (c > c.shift(5)) & (vol_sma5 > vol_sma5p) & (struct_bias >= 0)
        distribution = (c > c.shift(5)) & (vol_sma5 < vol_sma5p) & (struct_bias <= 0)

        bull_vol_bonus = green_candle.astype(float) * (vol_ratio - 1.0).clip(upper=1.5) * 15.0
        bull_vol_bonus = bull_vol_bonus.clip(lower=0)
        bear_vol_bonus = red_candle.astype(float) * (vol_ratio - 1.0).clip(upper=1.5) * 15.0
        bear_vol_bonus = bear_vol_bonus.clip(lower=0)

        vol_score = 50.0 + bull_vol_bonus - bear_vol_bonus
        vol_score = vol_score + accumulation.astype(float) * 12.0 - distribution.astype(float) * 12.0
        vol_score = vol_score.clip(0, 100)

        # ── Price Action Score (Pine: lines 277-283) ───────────────────
        pa_score = pd.Series(50.0, index=df.index)
        pa_score = pa_score + np.where(strong_bull_candle, 12.0, np.where(strong_bear_candle, -12.0, 0.0))
        pa_score = pa_score + np.where(bull_ob, 12.0, np.where(bear_ob, -12.0, 0.0))
        pa_score = pa_score + np.where(bull_fvg, 10.0, np.where(bear_fvg, -10.0, 0.0))
        pa_score = pa_score + np.where(bull_liq_sweep, 12.0, np.where(bear_liq_sweep, -12.0, 0.0))
        pa_score = pa_score + np.where(bull_rejection, 10.0, np.where(bear_rejection, -10.0, 0.0))
        pa_score = pa_score.clip(0, 100)

        # ── Indicator Score components (Pine: lines 305-346) ───────────
        ema_align_bull = (fast_ema > mid_ema) & (mid_ema > ema50)
        ema_align_bear = (fast_ema < mid_ema) & (mid_ema < ema50)
        ema_stack_bull = (c > fast_ema) & (fast_ema > mid_ema)
        ema_stack_bear = (c < fast_ema) & (fast_ema < mid_ema)

        macd_bull_cross = _crossover(macd_line, signal_line)
        macd_bear_cross = _crossunder(macd_line, signal_line)
        macd_bull_mom = (hist_line > 0) & (hist_line > hist_line.shift(1))
        macd_bear_mom = (hist_line < 0) & (hist_line < hist_line.shift(1))

        above_vwap = c > vwap_val
        below_vwap = c < vwap_val
        rsi_oversold = rsi_val < cfg["rsi_os"]
        rsi_overbought = rsi_val > cfg["rsi_ob"]

        # RSI Divergence (Pine: lines 321-336)
        rsi_div_lb = cfg["rsi_div_lb"]
        div_fresh = cfg["div_freshness"]
        rsi_bull_div, rsi_bear_div = self._compute_rsi_divergence(
            rsi_val, h, l, rsi_div_lb, div_fresh
        )

        # ── UT Bot (Pine: lines 134-155) ───────────────────────────────
        ut_trail_stop, ut_pos, ut_bot_buy, ut_bot_sell, ut_bullish, ut_bearish = (
            self._compute_ut_bot(c, h, l, cfg["ut_key_value"], cfg["ut_atr_period"])
        )

        # Assemble indicator score (Pine: lines 338-346)
        ind_score = pd.Series(50.0, index=df.index)
        ind_score = ind_score + np.where(ema_align_bull, 15.0, np.where(ema_align_bear, -15.0, 0.0))
        # MACD: cross takes priority, then momentum
        macd_contrib = np.where(
            macd_bull_cross, 12.0,
            np.where(macd_bear_cross, -12.0,
                     np.where(macd_bull_mom, 6.0,
                              np.where(macd_bear_mom, -6.0, 0.0)))
        )
        ind_score = ind_score + macd_contrib
        ind_score = ind_score + np.where(rsi_bull_div, 10.0, np.where(rsi_bear_div, -10.0, 0.0))
        ind_score = ind_score + np.where(rsi_oversold, 8.0, np.where(rsi_overbought, -8.0, 0.0))
        if is_intraday:
            ind_score = ind_score + np.where(above_vwap, 5.0, np.where(below_vwap, -5.0, 0.0))
        # UT Bot contribution to indicator score
        ind_score = ind_score + np.where(ut_bullish, 8.0, np.where(ut_bearish, -8.0, 0.0))
        ind_score = ind_score.clip(0, 100)

        # ── Volatility Regime / ADX (Pine: lines 352-375) ─────────────
        atr_avg = _sma(atr_val, 50)
        atr_ratio = atr_val / atr_avg.clip(lower=0.0001)
        high_vol = atr_ratio > 1.5
        low_vol = atr_ratio < 0.7

        # Manual ADX (Pine: lines 357-366)
        true_range_ = _true_range(h, l, c)
        plus_dm = (h - h.shift(1)).clip(lower=0)
        minus_dm = (l.shift(1) - l).clip(lower=0)
        sm_plus_dm = _rma(plus_dm, 14)
        sm_min_dm = _rma(minus_dm, 14)
        sm_tr = _rma(true_range_, 14)
        plus_di = sm_plus_dm / sm_tr.clip(lower=0.0001) * 100
        min_di = sm_min_dm / sm_tr.clip(lower=0.0001) * 100
        dx = (plus_di - min_di).abs() / (plus_di + min_di).clip(lower=0.0001) * 100
        adx_val = _rma(dx, 14)

        is_trending = adx_val > 25
        is_ranging = adx_val < 20

        # Regime score (Pine: lines 371-375)
        regime_score = pd.Series(50.0, index=df.index)
        regime_score = regime_score + np.where(is_trending, 25.0, np.where(is_ranging, -10.0, 10.0))
        regime_score = regime_score + np.where(
            ~high_vol & ~low_vol, 15.0, np.where(high_vol, -5.0, -15.0)
        )
        regime_score = regime_score + np.where(~low_volume, 10.0, -20.0)
        regime_score = regime_score.clip(0, 100)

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
            "rsi_overbought": rsi_overbought,
            "rsi_oversold": rsi_oversold,
            # RSI Divergence
            "rsi_bull_div": rsi_bull_div,
            "rsi_bear_div": rsi_bear_div,
            # MACD
            "macd_line": macd_line,
            "signal_line": signal_line,
            "hist_line": hist_line,
            "macd_bull_cross": macd_bull_cross,
            "macd_bear_cross": macd_bear_cross,
            "macd_bull_mom": macd_bull_mom,
            "macd_bear_mom": macd_bear_mom,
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
            "vol_sma5": vol_sma5,
            "accumulation": accumulation,
            "distribution": distribution,
            # Candle analysis
            "green_candle": green_candle,
            "red_candle": red_candle,
            "body_size": body_size,
            "upper_wick": upper_wick,
            "lower_wick": lower_wick,
            "total_range": total_range,
            "strong_bull_candle": strong_bull_candle,
            "strong_bear_candle": strong_bear_candle,
            "bull_rejection": bull_rejection,
            "bear_rejection": bear_rejection,
            # Order Blocks / FVG / Liquidity
            "bull_ob": bull_ob,
            "bear_ob": bear_ob,
            "bull_fvg": bull_fvg,
            "bear_fvg": bear_fvg,
            "bull_liq_sweep": bull_liq_sweep,
            "bear_liq_sweep": bear_liq_sweep,
            # Market Structure
            "piv_high": piv_high,
            "piv_low": piv_low,
            "last_sh": last_sh,
            "prev_sh": prev_sh,
            "last_sl": last_sl,
            "prev_sl": prev_sl,
            "struct_bias": struct_bias,
            "hh": hh,
            "hl": hl_struct,
            "lh": lh,
            "ll": ll_struct,
            "bull_struct": bull_struct,
            "bear_struct": bear_struct,
            "bos_up": bos_up,
            "bos_down": bos_down,
            "choch_up": choch_up,
            "choch_down": choch_down,
            # EMA alignment / stack
            "ema_align_bull": ema_align_bull,
            "ema_align_bear": ema_align_bear,
            "ema_stack_bull": ema_stack_bull,
            "ema_stack_bear": ema_stack_bear,
            # VWAP position
            "above_vwap": above_vwap,
            "below_vwap": below_vwap,
            # UT Bot
            "ut_trail_stop": ut_trail_stop,
            "ut_pos": ut_pos,
            "ut_bot_buy": ut_bot_buy,
            "ut_bot_sell": ut_bot_sell,
            "ut_bullish": ut_bullish,
            "ut_bearish": ut_bearish,
            # ADX / volatility regime
            "adx_val": adx_val,
            "plus_di": plus_di,
            "minus_di": min_di,
            "is_trending": is_trending,
            "is_ranging": is_ranging,
            "atr_avg": atr_avg,
            "atr_ratio": atr_ratio,
            "high_vol": high_vol,
            "low_vol": low_vol,
            # Composite scores
            "struct_score": struct_score,
            "pa_score": pa_score,
            "vol_score": vol_score,
            "ind_score": ind_score,
            "regime_score": regime_score,
        }

    # -----------------------------------------------------------------------
    # Internal: Market Structure (stateful iteration — Pine var semantics)
    # -----------------------------------------------------------------------

    @staticmethod
    def _compute_structure(
        piv_high: pd.Series,
        piv_low: pd.Series,
        close: pd.Series,
        ema200: pd.Series,
    ):
        """Iterate bar-by-bar replicating Pine Script var state for
        structure bias, BOS, CHOCH, and struct_score (lines 207-248)."""

        n = len(close)
        last_sh = pd.Series(np.nan, index=close.index)
        prev_sh = pd.Series(np.nan, index=close.index)
        last_sl = pd.Series(np.nan, index=close.index)
        prev_sl = pd.Series(np.nan, index=close.index)
        struct_bias = pd.Series(0, index=close.index, dtype=int)

        hh = pd.Series(False, index=close.index)
        hl_s = pd.Series(False, index=close.index)
        lh = pd.Series(False, index=close.index)
        ll_s = pd.Series(False, index=close.index)
        bull_struct = pd.Series(False, index=close.index)
        bear_struct = pd.Series(False, index=close.index)
        bos_up = pd.Series(False, index=close.index)
        bos_down = pd.Series(False, index=close.index)
        choch_up = pd.Series(False, index=close.index)
        choch_down = pd.Series(False, index=close.index)
        struct_score = pd.Series(0.0, index=close.index)

        # Running var state
        _last_sh = np.nan
        _prev_sh = np.nan
        _last_sl = np.nan
        _prev_sl = np.nan
        _bias = 0

        ph_arr = piv_high.values
        pl_arr = piv_low.values
        c_arr = close.values
        e200_arr = ema200.values

        for i in range(n):
            # Update pivots
            if not np.isnan(ph_arr[i]):
                _prev_sh = _last_sh
                _last_sh = ph_arr[i]
            if not np.isnan(pl_arr[i]):
                _prev_sl = _last_sl
                _last_sl = pl_arr[i]

            last_sh.iat[i] = _last_sh
            prev_sh.iat[i] = _prev_sh
            last_sl.iat[i] = _last_sl
            prev_sl.iat[i] = _prev_sl

            # HH / HL / LH / LL
            _hh = (not np.isnan(_last_sh) and not np.isnan(_prev_sh) and _last_sh > _prev_sh)
            _hl = (not np.isnan(_last_sl) and not np.isnan(_prev_sl) and _last_sl > _prev_sl)
            _lh = (not np.isnan(_last_sh) and not np.isnan(_prev_sh) and _last_sh < _prev_sh)
            _ll = (not np.isnan(_last_sl) and not np.isnan(_prev_sl) and _last_sl < _prev_sl)

            hh.iat[i] = _hh
            hl_s.iat[i] = _hl
            lh.iat[i] = _lh
            ll_s.iat[i] = _ll

            _bull_struct = _hh and _hl
            _bear_struct = _lh and _ll
            bull_struct.iat[i] = _bull_struct
            bear_struct.iat[i] = _bear_struct

            # BOS / CHOCH (need previous close)
            c_prev = c_arr[i - 1] if i > 0 else np.nan
            _bos_up = (
                not np.isnan(_prev_sh)
                and c_arr[i] > _prev_sh
                and (np.isnan(c_prev) or c_prev <= _prev_sh)
                and _bias >= 0
            )
            _bos_down = (
                not np.isnan(_prev_sl)
                and c_arr[i] < _prev_sl
                and (np.isnan(c_prev) or c_prev >= _prev_sl)
                and _bias <= 0
            )
            _choch_up = (
                not np.isnan(_prev_sh)
                and c_arr[i] > _prev_sh
                and (np.isnan(c_prev) or c_prev <= _prev_sh)
                and _bias == -1
            )
            _choch_down = (
                not np.isnan(_prev_sl)
                and c_arr[i] < _prev_sl
                and (np.isnan(c_prev) or c_prev >= _prev_sl)
                and _bias == 1
            )
            bos_up.iat[i] = _bos_up
            bos_down.iat[i] = _bos_down
            choch_up.iat[i] = _choch_up
            choch_down.iat[i] = _choch_down

            # Bias updates (order matters — Pine evaluates sequentially)
            if _choch_up:
                _bias = 1
            if _choch_down:
                _bias = -1
            if _bull_struct:
                _bias = 1
            if _bear_struct:
                _bias = -1
            struct_bias.iat[i] = _bias

            # Struct score (Pine: lines 244-248)
            sc = 0.0
            sc += 30.0 if _bull_struct else (0.0 if _bear_struct else 15.0)
            sc += 25.0 if _bos_up else (0.0 if _bos_down else 5.0)
            sc += 25.0 if _choch_up else (0.0 if _choch_down else 5.0)
            sc += 20.0 if c_arr[i] > e200_arr[i] else 0.0
            struct_score.iat[i] = sc

        return (
            last_sh, prev_sh, last_sl, prev_sl,
            struct_bias,
            hh, hl_s, lh, ll_s,
            bull_struct, bear_struct,
            bos_up, bos_down, choch_up, choch_down,
            struct_score,
        )

    # -----------------------------------------------------------------------
    # Internal: RSI Divergence (stateful — Pine var semantics)
    # -----------------------------------------------------------------------

    @staticmethod
    def _compute_rsi_divergence(
        rsi_val: pd.Series,
        high: pd.Series,
        low: pd.Series,
        rsi_div_lb: int,
        div_freshness: int,
    ):
        """Pine lines 321-336: RSI pivot-based divergence with freshness."""

        rsi_piv_h = _pivothigh(rsi_val, rsi_div_lb, rsi_div_lb)
        rsi_piv_l = _pivotlow(rsi_val, rsi_div_lb, rsi_div_lb)

        n = len(rsi_val)
        bull_div = pd.Series(False, index=rsi_val.index)
        bear_div = pd.Series(False, index=rsi_val.index)

        l_rsi_h = np.nan; p_rsi_h = np.nan
        l_pr_h = np.nan; p_pr_h = np.nan
        l_rsi_l = np.nan; p_rsi_l = np.nan
        l_pr_l = np.nan; p_pr_l = np.nan
        last_rsi_piv_h_bar = 0
        last_rsi_piv_l_bar = 0

        rph = rsi_piv_h.values
        rpl = rsi_piv_l.values
        h_arr = high.values
        l_arr = low.values

        for i in range(n):
            if not np.isnan(rph[i]):
                p_rsi_h = l_rsi_h
                l_rsi_h = rph[i]
                p_pr_h = l_pr_h
                # The pivot was *rsi_div_lb* bars ago
                idx = i - rsi_div_lb
                l_pr_h = h_arr[idx] if idx >= 0 else np.nan
                last_rsi_piv_h_bar = i

            if not np.isnan(rpl[i]):
                p_rsi_l = l_rsi_l
                l_rsi_l = rpl[i]
                p_pr_l = l_pr_l
                idx = i - rsi_div_lb
                l_pr_l = l_arr[idx] if idx >= 0 else np.nan
                last_rsi_piv_l_bar = i

            # Bullish divergence: price lower low, RSI higher low
            if (
                not np.isnan(p_rsi_l) and not np.isnan(l_rsi_l)
                and l_pr_l < p_pr_l
                and l_rsi_l > p_rsi_l
                and (i - last_rsi_piv_l_bar) <= div_freshness
            ):
                bull_div.iat[i] = True

            # Bearish divergence: price higher high, RSI lower high
            if (
                not np.isnan(p_rsi_h) and not np.isnan(l_rsi_h)
                and l_pr_h > p_pr_h
                and l_rsi_h < p_rsi_h
                and (i - last_rsi_piv_h_bar) <= div_freshness
            ):
                bear_div.iat[i] = True

        return bull_div, bear_div

    # -----------------------------------------------------------------------
    # Internal: UT Bot Engine (Pine lines 134-155)
    # -----------------------------------------------------------------------

    @staticmethod
    def _compute_ut_bot(
        close: pd.Series,
        high: pd.Series,
        low: pd.Series,
        key_value: float,
        atr_period: int,
    ):
        """UT Bot ATR trailing stop — exact Pine Script replication."""

        ut_xatr = _atr(high, low, close, atr_period)
        ut_nloss = key_value * ut_xatr

        n = len(close)
        c_arr = close.values
        nloss_arr = ut_nloss.values

        trail_stop = np.zeros(n)
        ut_pos_arr = np.zeros(n, dtype=int)

        for i in range(n):
            if i == 0:
                trail_stop[i] = c_arr[i] - nloss_arr[i] if not np.isnan(nloss_arr[i]) else c_arr[i]
                ut_pos_arr[i] = 0
                continue

            prev_ts = trail_stop[i - 1]
            src = c_arr[i]
            src_prev = c_arr[i - 1]
            nl = nloss_arr[i] if not np.isnan(nloss_arr[i]) else 0.0

            # Trail stop logic (Pine lines 140-142)
            if src > prev_ts and src_prev > prev_ts:
                trail_stop[i] = max(prev_ts, src - nl)
            elif src < prev_ts and src_prev < prev_ts:
                trail_stop[i] = min(prev_ts, src + nl)
            elif src > prev_ts:
                trail_stop[i] = src - nl
            else:
                trail_stop[i] = src + nl

            # Position direction (Pine lines 146-147)
            if src_prev < prev_ts and src > prev_ts:
                ut_pos_arr[i] = 1
            elif src_prev > prev_ts and src < prev_ts:
                ut_pos_arr[i] = -1
            else:
                ut_pos_arr[i] = ut_pos_arr[i - 1]

        ut_trail_stop = pd.Series(trail_stop, index=close.index)
        ut_pos = pd.Series(ut_pos_arr, index=close.index)

        # Crossover / crossunder signals (Pine lines 150-151)
        ut_bot_buy = _crossover(close, ut_trail_stop)
        ut_bot_sell = _crossunder(close, ut_trail_stop)

        # Directional state (Pine lines 154-155)
        ut_bullish = close > ut_trail_stop
        ut_bearish = close < ut_trail_stop

        return ut_trail_stop, ut_pos, ut_bot_buy, ut_bot_sell, ut_bullish, ut_bearish
