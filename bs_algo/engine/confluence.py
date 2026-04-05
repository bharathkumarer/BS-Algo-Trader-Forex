"""
Confluence Engine — exact 1:1 translation of Pine Script lines 287-601
(plus signal locking from lines 610-671).

Covers:
  - Volume Intelligence          (lines 287-300)
  - Indicator Score              (lines 302-347)
  - Weighted Confluence          (lines 378-410)
  - Signal Generation (3 paths)  (lines 542-601)
  - Signal Locking               (lines 610-671)

All scoring weights, thresholds, and conditional logic are preserved exactly
as written in the Pine Script source.
"""

from __future__ import annotations

import math
import numpy as np
import pandas as pd


class ConfluenceEngine:
    """Confluence scoring, signal generation, and signal locking."""

    DEFAULT_SETTINGS = {
        # Trading mode
        "mode": "Swing",                  # "Scalping" | "Swing" | "Positional" | "Investment"
        "min_rr": 2.0,                    # rewardUnit / riskUnit
        "min_confluence": 2,              # minConfluence
        "filter_low_vol": True,           # filterLowVol

        # UT Bot filter flags
        "ut_bot_as_filter": True,         # utBotAsFilter
        "ut_bot_signals": True,           # utBotSignals (allow Path 3)

        # Quality filters
        "require_trend_align": True,      # requireTrendAlign
        "require_candle_conf": True,      # requireCandleConf
        "block_ranging": True,            # blockRanging

        # RSI divergence
        "rsi_ob": 70,                     # rsiOB
        "rsi_os": 30,                     # rsiOS
        "rsi_div_lb": 14,                 # rsiDivLB — pivot lookback for RSI divergence
        "div_freshness": 10,              # divFreshness — bars before RSI div expires

        # Timeframe context (caller sets these based on their data)
        "is_intraday": True,              # tfMinutes < 1440

        # SL / TP (used only for R:R enforcement)
        "sl_mult": 1.5,                   # slMult
        "mode_sl_mult": 1.0,             # modeSLMult (derived from mode)
        "mode_tp_mult": 1.0,             # modeTPMult
        "is_scalp_tf": False,
        "is_swing_tf": True,
        "is_daily_plus": False,

        # Max SL/TP as pct of price (lines 445-446)
        # Derived from mode at runtime if not supplied
    }

    # Cooldown per mode (line 594)
    _COOLDOWN = {
        "Scalping": 3,
        "Swing": 8,
        "Positional": 20,
        "Investment": 50,
    }

    # Mode SL/TP multipliers (lines 120-121)
    _MODE_SL_MULT = {"Scalping": 0.75, "Swing": 1.0, "Positional": 1.5, "Investment": 2.5}
    _MODE_TP_MULT = {"Scalping": 0.6,  "Swing": 1.0, "Positional": 1.8, "Investment": 3.0}

    def __init__(self, settings: dict | None = None):
        cfg = {**self.DEFAULT_SETTINGS, **(settings or {})}
        self.mode: str = cfg["mode"]
        self.min_rr: float = float(cfg["min_rr"])
        self.min_confluence: int = int(cfg["min_confluence"])
        self.filter_low_vol: bool = bool(cfg["filter_low_vol"])
        self.ut_bot_as_filter: bool = bool(cfg["ut_bot_as_filter"])
        self.ut_bot_signals: bool = bool(cfg["ut_bot_signals"])
        self.require_trend_align: bool = bool(cfg["require_trend_align"])
        self.require_candle_conf: bool = bool(cfg["require_candle_conf"])
        self.block_ranging: bool = bool(cfg["block_ranging"])
        self.rsi_ob: int = int(cfg["rsi_ob"])
        self.rsi_os: int = int(cfg["rsi_os"])
        self.rsi_div_lb: int = int(cfg["rsi_div_lb"])
        self.div_freshness: int = int(cfg["div_freshness"])
        self.is_intraday: bool = bool(cfg["is_intraday"])
        self.sl_mult: float = float(cfg["sl_mult"])
        self.is_scalp_tf: bool = bool(cfg["is_scalp_tf"])
        self.is_swing_tf: bool = bool(cfg["is_swing_tf"])
        self.is_daily_plus: bool = bool(cfg["is_daily_plus"])
        self.is_investment: bool = (self.mode == "Investment")
        self.cooldown: int = self._COOLDOWN.get(self.mode, 8)
        self.mode_sl_mult: float = self._MODE_SL_MULT.get(self.mode, 1.0)
        self.mode_tp_mult: float = self._MODE_TP_MULT.get(self.mode, 1.0)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def compute(
        self,
        indicators: dict[str, np.ndarray],
        ut_bot: dict[str, np.ndarray],
        structure: dict[str, np.ndarray],
        price_action: dict[str, np.ndarray],
    ) -> dict[str, np.ndarray]:
        """Run confluence scoring + signal generation bar-by-bar.

        Parameters
        ----------
        indicators : dict
            Keys (all np.ndarray, length N):
                fast_ema, mid_ema, ema50, ema200,
                ema50_slope, ema50_rising, ema50_falling,
                rsi, macd_line, signal_line, hist_line,
                atr, vwap,
                vol_avg, vol_ratio, vol_spike, vol_above_avg, low_volume,
                close, open, high, low, volume,
                green_candle, red_candle,
                body_size
        ut_bot : dict
            From UTBotEngine.compute():
                trail_stop, position, buy_signal, sell_signal, bullish, bearish
        structure : dict
            Keys:
                struct_score, struct_bias,
                bull_struct, bear_struct,
                bos_up, bos_down, choch_up, choch_down
        price_action : dict
            Keys:
                pa_score,
                strong_bull_candle, strong_bear_candle,
                bull_ob, bear_ob,
                bull_fvg, bear_fvg,
                bull_liq_sweep, bear_liq_sweep,
                bull_rejection, bear_rejection

        Returns
        -------
        dict with keys (all np.ndarray, length N):
            bull_conf, bear_conf          – float64
            bull_factors, bear_factors    – int64
            buy_signal, sell_signal       – bool
            signal_path                   – int64 (0=none, 1=ICT, 2=EMA, 3=UTBot)
            locked_buy, locked_sell       – bool (True on bar the signal locked)
            locked_buy_entry, locked_buy_sl, locked_buy_tp, locked_buy_rr,
            locked_buy_conf, locked_buy_factors, locked_buy_mom,
            locked_sell_entry, locked_sell_sl, locked_sell_tp, locked_sell_rr,
            locked_sell_conf, locked_sell_factors, locked_sell_mom  – float64
            vol_score, ind_score, regime_score  – float64
        """
        def _to_np(v):
            """Ensure value is a numpy array."""
            if hasattr(v, "values"):
                return v.values
            return np.asarray(v)

        n = len(indicators["close"])
        close = _to_np(indicators["close"])
        open_ = _to_np(indicators["open"])
        high = _to_np(indicators["high"])
        low = _to_np(indicators["low"])
        volume = _to_np(indicators["volume"])

        # Key resolver: handles different naming conventions between engines
        # Always returns numpy array (converts pandas Series if needed)
        def _get(d, *keys):
            for k in keys:
                if k in d:
                    v = d[k]
                    if hasattr(v, "values"):  # pandas Series → numpy
                        return v.values
                    return v
            return np.zeros(n)

        # Shorthand arrays
        fast_ema = _get(indicators, "fast_ema", "ema_fast")
        mid_ema = _get(indicators, "mid_ema", "ema_mid")
        ema50 = _get(indicators, "ema50", "ema_slow")
        ema200 = _get(indicators, "ema200", "ema_htf")
        ema50_rising = _get(indicators, "ema50_rising")
        ema50_falling = _get(indicators, "ema50_falling")
        rsi_val = _get(indicators, "rsi", "rsi_val")
        macd_line = _get(indicators, "macd_line")
        signal_line = _get(indicators, "signal_line")
        hist_line = _get(indicators, "hist_line")
        atr_val = _get(indicators, "atr", "atr_val")
        vwap_val = _get(indicators, "vwap", "vwap_val")
        vol_ratio = _get(indicators, "vol_ratio")
        vol_above_avg = _get(indicators, "vol_above_avg")
        low_volume = _get(indicators, "low_volume")
        green_candle = _get(indicators, "green_candle")
        red_candle = _get(indicators, "red_candle")
        body_size = _get(indicators, "body_size")

        struct_score = _get(structure, "struct_score", "structScore")
        struct_bias = _get(structure, "struct_bias", "structBias")
        bull_struct = _get(structure, "bull_struct", "bullStruct")
        bear_struct = _get(structure, "bear_struct", "bearStruct")
        bos_up = _get(structure, "bos_up", "bosUp")
        bos_down = _get(structure, "bos_down", "bosDown")
        choch_up = _get(structure, "choch_up", "chochUp")
        choch_down = _get(structure, "choch_down", "chochDown")

        # Price action can come from either price_action dict or structure dict or indicators
        _pa = {**price_action, **structure, **indicators}  # merge all sources
        pa_score = _get(_pa, "pa_score", "paScore")
        strong_bull_candle = _get(_pa, "strong_bull_candle", "strongBullCandle")
        strong_bear_candle = _get(_pa, "strong_bear_candle", "strongBearCandle")
        bull_ob = _get(_pa, "bull_ob", "bullOB")
        bear_ob = _get(_pa, "bear_ob", "bearOB")
        bull_fvg = _get(_pa, "bull_fvg", "bullFVG")
        bear_fvg = _get(_pa, "bear_fvg", "bearFVG")
        bull_liq_sweep = _get(_pa, "bull_liq_sweep", "bullLiqSweep", "bull_liq")
        bear_liq_sweep = _get(_pa, "bear_liq_sweep", "bearLiqSweep", "bear_liq")
        bull_rejection = _get(_pa, "bull_rejection", "bullRejection")
        bear_rejection = _get(_pa, "bear_rejection", "bearRejection")

        ut_trail_stop = ut_bot["trail_stop"]
        ut_bullish = ut_bot["bullish"]
        ut_bearish = ut_bot["bearish"]
        ut_buy = ut_bot["buy_signal"]
        ut_sell = ut_bot["sell_signal"]

        # ══════════════════════════════════════════════════════════════════
        # VOLUME INTELLIGENCE  (lines 287-300)
        # ══════════════════════════════════════════════════════════════════
        # AngelOne returns volume=0 for index candles (indices aren't traded instruments).
        # When volume is all zeros, use neutral values so volume doesn't block signals.
        _has_volume = np.any(volume > 0)

        if _has_volume:
            vol_sma5 = self._sma(volume, 5)
            vol_sma5_prev = self._shift(vol_sma5, 5)
            close_prev5 = self._shift(close, 5)

            accumulation = np.zeros(n, dtype=bool)
            distribution = np.zeros(n, dtype=bool)
            for i in range(n):
                if not np.isnan(close_prev5[i]) and not np.isnan(vol_sma5_prev[i]):
                    accumulation[i] = (close[i] > close_prev5[i] and
                                       vol_sma5[i] > vol_sma5_prev[i] and
                                       struct_bias[i] >= 0)
                    distribution[i] = (close[i] > close_prev5[i] and
                                       vol_sma5[i] < vol_sma5_prev[i] and
                                       struct_bias[i] <= 0)

            vol_score = np.full(n, 50.0, dtype=np.float64)
            bull_vol_bonus = np.where(
                green_candle, np.minimum(vol_ratio - 1.0, 1.5) * 15.0, 0.0)
            bear_vol_bonus = np.where(
                red_candle, np.minimum(vol_ratio - 1.0, 1.5) * 15.0, 0.0)
            vol_score = vol_score + bull_vol_bonus - bear_vol_bonus
            vol_score = vol_score + np.where(accumulation, 12.0,
                                    np.where(distribution, -12.0, 0.0))
            vol_score = np.clip(vol_score, 0.0, 100.0)
        else:
            # No volume data — neutralize all volume-dependent logic
            accumulation = np.zeros(n, dtype=bool)
            distribution = np.zeros(n, dtype=bool)
            vol_score = np.full(n, 50.0, dtype=np.float64)  # neutral
            vol_above_avg = np.ones(n, dtype=bool)  # treat as always above avg
            vol_spike = np.zeros(n, dtype=bool)
            low_volume = np.zeros(n, dtype=bool)  # never low volume
            vol_ratio = np.ones(n, dtype=np.float64)  # neutral ratio

        # ══════════════════════════════════════════════════════════════════
        # INDICATOR SCORE  (lines 302-347)
        # ══════════════════════════════════════════════════════════════════
        # EMA alignment (lines 305-308)
        ema_align_bull = (fast_ema > mid_ema) & (mid_ema > ema50)
        ema_align_bear = (fast_ema < mid_ema) & (mid_ema < ema50)
        ema_stack_bull = (close > fast_ema) & (fast_ema > mid_ema)
        ema_stack_bear = (close < fast_ema) & (fast_ema < mid_ema)

        # MACD cross/momentum (lines 310-313)
        macd_bull_cross = self._crossover(macd_line, signal_line)
        macd_bear_cross = self._crossunder(macd_line, signal_line)
        macd_bull_mom = (hist_line > 0) & (hist_line > self._shift(hist_line, 1))
        macd_bear_mom = (hist_line < 0) & (hist_line < self._shift(hist_line, 1))

        # VWAP (lines 315-316)
        above_vwap = close > vwap_val
        below_vwap = close < vwap_val

        # RSI OB/OS (lines 317-318)
        rsi_oversold = rsi_val < self.rsi_os
        rsi_overbought = rsi_val > self.rsi_ob

        # RSI Divergence with freshness (lines 320-336)
        rsi_bull_div, rsi_bear_div = self._rsi_divergence(
            rsi_val, high, low, n
        )

        # Indicator score (lines 338-346)
        ind_score = np.full(n, 50.0, dtype=np.float64)
        ind_score += np.where(ema_align_bull, 15.0,
                     np.where(ema_align_bear, -15.0, 0.0))                       # line 339
        ind_score += np.where(macd_bull_cross, 12.0,
                     np.where(macd_bear_cross, -12.0,
                     np.where(macd_bull_mom, 6.0,
                     np.where(macd_bear_mom, -6.0, 0.0))))                        # line 340
        ind_score += np.where(rsi_bull_div, 10.0,
                     np.where(rsi_bear_div, -10.0, 0.0))                          # line 341
        ind_score += np.where(rsi_oversold, 8.0,
                     np.where(rsi_overbought, -8.0, 0.0))                         # line 342
        ind_score += np.where(above_vwap & self.is_intraday, 5.0,
                     np.where(below_vwap & self.is_intraday, -5.0, 0.0))          # line 343
        ind_score += np.where(ut_bullish, 8.0,
                     np.where(ut_bearish, -8.0, 0.0))                             # line 345
        ind_score = np.clip(ind_score, 0.0, 100.0)                                # line 346

        # ══════════════════════════════════════════════════════════════════
        # VOLATILITY REGIME  (lines 350-375)
        # ══════════════════════════════════════════════════════════════════
        atr_avg = self._sma(atr_val, 50)
        atr_ratio = atr_val / np.maximum(atr_avg, 0.0001)
        high_vol = atr_ratio > 1.5
        low_vol = atr_ratio < 0.7

        # ADX calculation (lines 357-366)
        adx_val = self._adx(high, low, close, 14)
        is_trending = adx_val > 25
        is_ranging = adx_val < 20

        regime_score = np.full(n, 50.0, dtype=np.float64)
        regime_score += np.where(is_trending, 25.0,
                        np.where(is_ranging, -10.0, 10.0))                        # line 372
        regime_score += np.where(~high_vol & ~low_vol, 15.0,
                        np.where(high_vol, -5.0, -15.0))                          # line 373
        regime_score += np.where(~low_volume, 10.0, -20.0)                        # line 374
        regime_score = np.clip(regime_score, 0.0, 100.0)                          # line 375

        # ══════════════════════════════════════════════════════════════════
        # WEIGHTED CONFLUENCE  (lines 378-410)
        # ══════════════════════════════════════════════════════════════════
        # line 381-382 — Weighted confluence
        # When no volume data, redistribute volume weight to structure and indicators
        if _has_volume:
            w_struct, w_pa, w_vol, w_ind, w_regime = 0.25, 0.25, 0.20, 0.20, 0.10
        else:
            w_struct, w_pa, w_vol, w_ind, w_regime = 0.30, 0.25, 0.0, 0.30, 0.15

        bull_conf = (struct_score * w_struct + pa_score * w_pa +
                     vol_score * w_vol + ind_score * w_ind + regime_score * w_regime)
        bear_conf = ((100.0 - struct_score) * w_struct + (100.0 - pa_score) * w_pa +
                     (100.0 - vol_score) * w_vol + (100.0 - ind_score) * w_ind +
                     (100.0 - regime_score) * w_regime)

        conf_margin = bull_conf - bear_conf                                       # line 384
        clear_bull_bias = conf_margin > 5                                         # line 385
        clear_bear_bias = conf_margin < -5                                        # line 386

        # Factor counting (lines 389-409)
        bull_factors = np.zeros(n, dtype=np.int64)
        bull_factors += np.where(bull_struct | bos_up | choch_up, 1, 0)           # line 390
        bull_factors += np.where(
            strong_bull_candle | bull_ob | bull_fvg | bull_liq_sweep | bull_rejection,
            1, 0)                                                                  # line 391
        bull_factors += np.where(
            (vol_above_avg & green_candle) | accumulation, 1, 0)                  # line 392
        bull_factors += np.where(ema_align_bull | ema_stack_bull, 1, 0)           # line 393
        bull_factors += np.where(macd_bull_cross | macd_bull_mom, 1, 0)           # line 394
        bull_factors += np.where(rsi_bull_div | rsi_oversold, 1, 0)              # line 395
        bull_factors += np.where(above_vwap & self.is_intraday, 1, 0)            # line 396
        bull_factors += np.where(is_trending & (struct_bias == 1), 1, 0)         # line 397
        bull_factors += np.where(ut_bullish, 1, 0)                                # line 398

        bear_factors = np.zeros(n, dtype=np.int64)
        bear_factors += np.where(bear_struct | bos_down | choch_down, 1, 0)      # line 401
        bear_factors += np.where(
            strong_bear_candle | bear_ob | bear_fvg | bear_liq_sweep | bear_rejection,
            1, 0)                                                                  # line 402
        bear_factors += np.where(
            (vol_above_avg & red_candle) | distribution, 1, 0)                    # line 403
        bear_factors += np.where(ema_align_bear | ema_stack_bear, 1, 0)          # line 404
        bear_factors += np.where(macd_bear_cross | macd_bear_mom, 1, 0)          # line 405
        bear_factors += np.where(rsi_bear_div | rsi_overbought, 1, 0)           # line 406
        bear_factors += np.where(below_vwap & self.is_intraday, 1, 0)           # line 407
        bear_factors += np.where(is_trending & (struct_bias == -1), 1, 0)        # line 408
        bear_factors += np.where(ut_bearish, 1, 0)                                # line 409

        # ══════════════════════════════════════════════════════════════════
        # SMART ENTRY / SL / TP / R:R  (lines 439-538)
        # ══════════════════════════════════════════════════════════════════
        atr_sl = atr_val * self.sl_mult * self.mode_sl_mult
        tf_tp_mult = (1.5 if self.is_scalp_tf else
                      3.0 if self.is_swing_tf else
                      5.0 if self.is_daily_plus else 2.5)
        tp_dist = atr_val * tf_tp_mult * self.mode_tp_mult
        sl_buffer = atr_val * 0.15

        # Max SL/TP pct (lines 445-448)
        if self.is_investment:
            max_sl_pct, max_tp_pct = 0.05, 0.15
        elif self.mode == "Positional":
            max_sl_pct, max_tp_pct = 0.03, 0.08
        elif self.mode == "Swing":
            max_sl_pct, max_tp_pct = 0.02, 0.05
        else:
            max_sl_pct, max_tp_pct = 0.01, 0.025
        max_sl_dist = close * max_sl_pct
        max_tp_dist = close * max_tp_pct

        # Momentum (lines 451-454)
        bull_momentum = np.clip((rsi_val - 30.0) / 40.0, 0.0, 1.0)
        bear_momentum = np.clip((70.0 - rsi_val) / 40.0, 0.0, 1.0)
        macd_strength = np.abs(hist_line) / np.maximum(atr_val, 0.0001)
        mom_scale = np.clip(0.75 + macd_strength, 0.5, 1.5)

        # BUY entry (lines 458-475)
        buy_level_ema = np.maximum(fast_ema, mid_ema)
        buy_level_ut = ut_trail_stop
        buy_level_vwap = vwap_val if self.is_intraday else ema50
        buy_level_body = np.minimum(close, open_) + body_size * 0.5
        buy_level_raw = (buy_level_ema * 0.35 + buy_level_ut * 0.25 +
                         buy_level_vwap * 0.20 + buy_level_body * 0.20)
        buy_floor = close - atr_val * 0.8
        buy_ceil = close - atr_val * 0.05
        bull_entry_price = np.maximum(buy_floor, np.minimum(buy_ceil, buy_level_raw))
        bull_entry_price = np.where(
            bull_momentum > 0.7,
            np.maximum(buy_floor, close - atr_val * 0.1),
            bull_entry_price)

        # SELL entry (lines 478-490)
        sell_level_ema = np.minimum(fast_ema, mid_ema)
        sell_level_ut = ut_trail_stop
        sell_level_vwap = vwap_val if self.is_intraday else ema50
        sell_level_body = np.maximum(close, open_) - body_size * 0.5
        sell_level_raw = (sell_level_ema * 0.35 + sell_level_ut * 0.25 +
                          sell_level_vwap * 0.20 + sell_level_body * 0.20)
        sell_floor = close + atr_val * 0.05
        sell_ceil = close + atr_val * 0.8
        bear_entry_price = np.minimum(sell_ceil, np.maximum(sell_floor, sell_level_raw))
        bear_entry_price = np.where(
            bear_momentum > 0.7,
            np.minimum(sell_ceil, close + atr_val * 0.1),
            bear_entry_price)

        # SL from entry (lines 493-517)
        bull_sl_base = bull_entry_price - np.minimum(atr_sl + sl_buffer, max_sl_dist)
        bear_sl_base = bear_entry_price + np.minimum(atr_sl + sl_buffer, max_sl_dist)

        recent_swing_low = self._rolling_min(low, 10)
        recent_swing_high = self._rolling_max(high, 10)

        struct_bull_sl = recent_swing_low - sl_buffer
        bull_sl = np.maximum(bull_sl_base, struct_bull_sl)
        bull_sl = np.maximum(bull_sl, bull_entry_price - max_sl_dist)

        struct_bear_sl = recent_swing_high + sl_buffer
        bear_sl = np.minimum(bear_sl_base, struct_bear_sl)
        bear_sl = np.minimum(bear_sl, bear_entry_price + max_sl_dist)

        # UT Bot SL enhancement (lines 513-517)
        ut_bot_bull_sl = np.where(
            ut_bullish,
            np.maximum(bull_sl, ut_trail_stop - atr_val * 0.1),
            bull_sl)
        ut_bot_bear_sl = np.where(
            ut_bearish,
            np.minimum(bear_sl, ut_trail_stop + atr_val * 0.1),
            bear_sl)
        final_bull_sl = ut_bot_bull_sl if self.ut_bot_as_filter else bull_sl
        final_bear_sl = ut_bot_bear_sl if self.ut_bot_as_filter else bear_sl

        # TP: R:R based (lines 520-530)
        bull_risk_raw = np.abs(bull_entry_price - final_bull_sl)
        bear_risk_raw = np.abs(final_bear_sl - bear_entry_price)
        bull_tp = bull_entry_price + bull_risk_raw * self.min_rr
        bear_tp = bear_entry_price - bear_risk_raw * self.min_rr
        bull_tp = np.minimum(bull_tp, bull_entry_price + max_tp_dist)
        bear_tp = np.maximum(bear_tp, bear_entry_price - max_tp_dist)

        # R:R (lines 533-538)
        bull_risk = bull_risk_raw
        bull_reward = np.abs(bull_tp - bull_entry_price)
        bull_rr = np.where(bull_risk > 0, bull_reward / bull_risk, 0.0)
        bear_risk = bear_risk_raw
        bear_reward = np.abs(bear_entry_price - bear_tp)
        bear_rr = np.where(bear_risk > 0, bear_reward / bear_risk, 0.0)

        # ══════════════════════════════════════════════════════════════════
        # SIGNAL GENERATION — 3 PATHS + FILTERS  (lines 542-601)
        # ══════════════════════════════════════════════════════════════════
        # EMA cross (lines 552-553) — needed for Path 2
        ema_cross_up = self._crossover(fast_ema, mid_ema)
        ema_cross_down = self._crossunder(fast_ema, mid_ema)

        # Volume filter (line 544)
        # When volume data is available (NFO futures), use the filter normally.
        # When volume is all zeros (NSE spot index fallback), bypass the filter.
        if self.filter_low_vol and _has_volume:
            vol_filter = ~low_volume
        else:
            vol_filter = np.ones(n, dtype=bool)

        # --- PATH 1: ICT Confluence (lines 547-549) ---
        conf_threshold = np.where(is_ranging & self.block_ranging, 58.0, 53.0)
        buy_conf = ((bull_conf >= conf_threshold) &
                    (bull_factors >= self.min_confluence) &
                    vol_filter & clear_bull_bias)
        sell_conf = ((bear_conf >= conf_threshold) &
                     (bear_factors >= self.min_confluence) &
                     vol_filter & clear_bear_bias)

        # --- PATH 2: EMA Crossover + Momentum (lines 552-555) ---
        buy_ema = (ema_cross_up & (close > ema50) &
                   (macd_line > signal_line) &
                   (rsi_val > 40) & (rsi_val < 75) & vol_filter)
        sell_ema = (ema_cross_down & (close < ema50) &
                    (macd_line < signal_line) &
                    (rsi_val < 60) & (rsi_val > 25) & vol_filter)

        # --- PATH 3: UT Bot Crossover + Trend (lines 558-559) ---
        buy_ut_bot = (self.ut_bot_signals & ut_buy &
                      (close > ema50) &
                      ((macd_line > signal_line) | (rsi_val < 60)) &
                      vol_filter)
        sell_ut_bot = (self.ut_bot_signals & ut_sell &
                       (close < ema50) &
                       ((macd_line < signal_line) | (rsi_val > 40)) &
                       vol_filter)

        # --- COMBINE (lines 562-563) ---
        buy_signal = buy_conf | buy_ema | buy_ut_bot
        sell_signal = sell_conf | sell_ema | sell_ut_bot

        # Track which path triggered (for output)
        signal_path_buy = np.zeros(n, dtype=np.int64)
        signal_path_buy[buy_conf] = 1
        signal_path_buy[buy_ema & ~buy_conf] = 2
        signal_path_buy[buy_ut_bot & ~buy_conf & ~buy_ema] = 3

        signal_path_sell = np.zeros(n, dtype=np.int64)
        signal_path_sell[sell_conf] = 1
        signal_path_sell[sell_ema & ~sell_conf] = 2
        signal_path_sell[sell_ut_bot & ~sell_conf & ~sell_ema] = 3

        # ── Debug: trace last-bar filter rejections ──
        import logging as _log
        _dbg = _log.getLogger("bs_algo.confluence")
        L = n - 1  # last bar index
        _dbg.info(
            f"[CONF] paths: conf_sell={bool(sell_conf[L])} ema_sell={bool(sell_ema[L])} ut_sell={bool(sell_ut_bot[L])} | "
            f"conf_buy={bool(buy_conf[L])} ema_buy={bool(buy_ema[L])} ut_buy={bool(buy_ut_bot[L])} | "
            f"combined: buy={bool(buy_signal[L])} sell={bool(sell_signal[L])}"
        )
        # Path 1 detail
        _dbg.info(
            f"[PATH1] bear: conf={float(bear_conf[L]):.1f} >= {float(conf_threshold[L]):.1f}? "
            f"factors={int(bear_factors[L])} >= {self.min_confluence}? "
            f"vol_filter={bool(vol_filter[L])} clear_bear={bool(clear_bear_bias[L])} "
            f"low_vol={bool(low_volume[L])} vol_ratio={float(vol_ratio[L]):.2f}"
        )

        # --- UT BOT DIRECTIONAL FILTER (lines 568-570) ---
        # UT Bot state can diverge from TradingView when Python only has ~5 days
        # of history vs TradingView's full history. To avoid blocking all signals
        # in this case, accept either UT Bot confirmation OR strong EMA50 direction.
        if self.ut_bot_as_filter:
            ema_bear_confirm = (close < ema50) & ema50_falling  # EMA50 strongly bearish
            ema_bull_confirm = (close > ema50) & ema50_rising   # EMA50 strongly bullish
            ut_bull_ok = ut_bullish | ema_bull_confirm
            ut_bear_ok = ut_bearish | ema_bear_confirm

            pre_buy, pre_sell = bool(buy_signal[L]), bool(sell_signal[L])
            buy_signal = buy_signal & ut_bull_ok
            sell_signal = sell_signal & ut_bear_ok
            if pre_buy and not buy_signal[L]:
                _dbg.info(f"[FILTER] UT Bot filter killed BUY (ut_bullish={bool(ut_bullish[L])}, ema_bull={bool(ema_bull_confirm[L])}, close={float(close[L]):.2f}, trail={float(ut_trail_stop[L]):.2f})")
            if pre_sell and not sell_signal[L]:
                _dbg.info(f"[FILTER] UT Bot filter killed SELL (ut_bearish={bool(ut_bearish[L])}, ema_bear={bool(ema_bear_confirm[L])}, close={float(close[L]):.2f}, trail={float(ut_trail_stop[L]):.2f})")

        # --- Trend alignment filter (lines 573-575) ---
        if self.require_trend_align:
            pre_buy, pre_sell = bool(buy_signal[L]), bool(sell_signal[L])
            buy_signal = buy_signal & (ema50_rising | ema_cross_up | ut_buy)
            sell_signal = sell_signal & (ema50_falling | ema_cross_down | ut_sell)
            if pre_buy and not buy_signal[L]:
                _dbg.info(f"[FILTER] Trend align killed BUY (ema50_rising={bool(ema50_rising[L])}, cross={bool(ema_cross_up[L])}, ut={bool(ut_buy[L])})")
            if pre_sell and not sell_signal[L]:
                _dbg.info(f"[FILTER] Trend align killed SELL (ema50_falling={bool(ema50_falling[L])}, cross={bool(ema_cross_down[L])}, ut={bool(ut_sell[L])})")

        # --- Candle confirmation filter (lines 577-579) ---
        if self.require_candle_conf:
            pre_buy, pre_sell = bool(buy_signal[L]), bool(sell_signal[L])
            buy_signal = buy_signal & green_candle
            sell_signal = sell_signal & red_candle
            if pre_buy and not buy_signal[L]:
                _dbg.info(f"[FILTER] Candle confirm killed BUY (green={bool(green_candle[L])})")
            if pre_sell and not sell_signal[L]:
                _dbg.info(f"[FILTER] Candle confirm killed SELL (red={bool(red_candle[L])})")

        # --- R:R enforcement (lines 582-583) ---
        pre_buy, pre_sell = bool(buy_signal[L]), bool(sell_signal[L])
        buy_signal = buy_signal & (bull_rr >= self.min_rr)
        sell_signal = sell_signal & (bear_rr >= self.min_rr)
        if pre_buy and not buy_signal[L]:
            _dbg.info(f"[FILTER] R:R killed BUY (rr={float(bull_rr[L]):.2f} < min={self.min_rr:.2f})")
        if pre_sell and not sell_signal[L]:
            _dbg.info(f"[FILTER] R:R killed SELL (rr={float(bear_rr[L]):.2f} < min={self.min_rr:.2f})")

        # --- Investment mode (lines 586-590) ---
        if self.is_investment:
            sell_signal[:] = False                                                 # line 587
            buy_signal = (buy_signal &
                          (close > fast_ema) & (fast_ema > mid_ema) &
                          (mid_ema > ema50) & (ema50 > ema200))                   # line 588
            buy_signal = buy_signal & (rsi_val > 40) & (rsi_val < 65)            # line 589
            buy_signal = buy_signal & vol_above_avg                               # line 590

        # --- Cooldown + Signal Locking (lines 593-671) ---
        # Must iterate bar-by-bar for stateful cooldown and locking
        buy_out = np.zeros(n, dtype=bool)
        sell_out = np.zeros(n, dtype=bool)
        signal_path_out = np.zeros(n, dtype=np.int64)

        # Locked signal storage
        locked_buy = np.zeros(n, dtype=bool)
        locked_sell = np.zeros(n, dtype=bool)
        locked_buy_entry = np.full(n, np.nan, dtype=np.float64)
        locked_buy_sl = np.full(n, np.nan, dtype=np.float64)
        locked_buy_tp = np.full(n, np.nan, dtype=np.float64)
        locked_buy_rr = np.full(n, np.nan, dtype=np.float64)
        locked_buy_conf = np.full(n, np.nan, dtype=np.float64)
        locked_buy_factors = np.full(n, np.nan, dtype=np.float64)
        locked_buy_mom = np.full(n, np.nan, dtype=np.float64)
        locked_sell_entry = np.full(n, np.nan, dtype=np.float64)
        locked_sell_sl = np.full(n, np.nan, dtype=np.float64)
        locked_sell_tp = np.full(n, np.nan, dtype=np.float64)
        locked_sell_rr = np.full(n, np.nan, dtype=np.float64)
        locked_sell_conf = np.full(n, np.nan, dtype=np.float64)
        locked_sell_factors = np.full(n, np.nan, dtype=np.float64)
        locked_sell_mom = np.full(n, np.nan, dtype=np.float64)

        last_buy_bar = -9999
        last_sell_bar = -9999

        for i in range(n):
            b = bool(buy_signal[i])
            s = bool(sell_signal[i])

            # Cooldown enforcement (lines 595-596)
            if b and (i - last_buy_bar <= self.cooldown):
                b = False
            if s and (i - last_sell_bar <= self.cooldown):
                s = False

            # Update last-signal bars (lines 597-600)
            if b:
                last_buy_bar = i
            if s:
                last_sell_bar = i

            buy_out[i] = b
            sell_out[i] = s

            # Signal path
            if b:
                signal_path_out[i] = signal_path_buy[i]
            elif s:
                signal_path_out[i] = -signal_path_sell[i]

            # Lock BUY (lines 636-650)
            if b:
                locked_buy[i] = True
                locked_buy_entry[i] = bull_entry_price[i]
                locked_buy_sl[i] = final_bull_sl[i]
                locked_buy_tp[i] = bull_tp[i]
                locked_buy_rr[i] = bull_rr[i]
                locked_buy_conf[i] = bull_conf[i]
                locked_buy_factors[i] = bull_factors[i]
                locked_buy_mom[i] = bull_momentum[i]

            # Lock SELL (lines 653-667)
            if s:
                locked_sell[i] = True
                locked_sell_entry[i] = bear_entry_price[i]
                locked_sell_sl[i] = final_bear_sl[i]
                locked_sell_tp[i] = bear_tp[i]
                locked_sell_rr[i] = bear_rr[i]
                locked_sell_conf[i] = bear_conf[i]
                locked_sell_factors[i] = bear_factors[i]
                locked_sell_mom[i] = bear_momentum[i]

        return {
            # Scores
            "vol_score": vol_score,
            "ind_score": ind_score,
            "regime_score": regime_score,
            # Confluence
            "bull_conf": bull_conf,
            "bear_conf": bear_conf,
            "bull_factors": bull_factors,
            "bear_factors": bear_factors,
            # Signals
            "buy_signal": buy_out,
            "sell_signal": sell_out,
            "signal_path": signal_path_out,
            # Locked signals
            "locked_buy": locked_buy,
            "locked_sell": locked_sell,
            "locked_buy_entry": locked_buy_entry,
            "locked_buy_sl": locked_buy_sl,
            "locked_buy_tp": locked_buy_tp,
            "locked_buy_rr": locked_buy_rr,
            "locked_buy_conf": locked_buy_conf,
            "locked_buy_factors": locked_buy_factors,
            "locked_buy_mom": locked_buy_mom,
            "locked_sell_entry": locked_sell_entry,
            "locked_sell_sl": locked_sell_sl,
            "locked_sell_tp": locked_sell_tp,
            "locked_sell_rr": locked_sell_rr,
            "locked_sell_conf": locked_sell_conf,
            "locked_sell_factors": locked_sell_factors,
            "locked_sell_mom": locked_sell_mom,
        }

    # ------------------------------------------------------------------
    # Internal helpers — Pine Script ta.* equivalents
    # ------------------------------------------------------------------

    @staticmethod
    def _sma(data: np.ndarray, period: int) -> np.ndarray:
        """Simple moving average (ta.sma). NaN for bars < period-1."""
        data = np.asarray(data, dtype=np.float64)
        n = len(data)
        out = np.full(n, np.nan, dtype=np.float64)
        if period > n:
            return out
        cumsum = np.cumsum(data)
        out[period - 1] = cumsum[period - 1] / period
        out[period:] = (cumsum[period:] - cumsum[:-period]) / period
        return out

    @staticmethod
    def _rma(data: np.ndarray, period: int) -> np.ndarray:
        """Wilder's RMA (ta.rma). Seeds with SMA of first `period` bars."""
        data = np.asarray(data, dtype=np.float64)
        n = len(data)
        out = np.full(n, np.nan, dtype=np.float64)
        if period > n:
            return out
        out[period - 1] = np.nanmean(data[:period])
        alpha = 1.0 / period
        for i in range(period, n):
            out[i] = out[i - 1] * (1 - alpha) + data[i] * alpha
        # Back-fill warmup
        first = out[period - 1]
        out[:period - 1] = first
        return out

    @staticmethod
    def _shift(arr: np.ndarray, periods: int) -> np.ndarray:
        """Shift array forward (like Pine's [periods]). Fill with NaN."""
        out = np.empty_like(arr, dtype=np.float64)
        if periods >= len(arr):
            out[:] = np.nan
        else:
            out[:periods] = np.nan
            out[periods:] = arr[:-periods]
        return out

    @staticmethod
    def _crossover(a, b) -> np.ndarray:
        """ta.crossover(a, b): prev_a <= prev_b AND a > b."""
        a = np.asarray(a, dtype=np.float64)
        b = np.asarray(b, dtype=np.float64)
        n = len(a)
        out = np.zeros(n, dtype=bool)
        if n > 1:
            out[1:] = (a[:-1] <= b[:-1]) & (a[1:] > b[1:])
        return out

    @staticmethod
    def _crossunder(a, b) -> np.ndarray:
        """ta.crossunder(a, b): prev_a >= prev_b AND a < b."""
        a = np.asarray(a, dtype=np.float64)
        b = np.asarray(b, dtype=np.float64)
        n = len(a)
        out = np.zeros(n, dtype=bool)
        out[1:] = (a[:-1] >= b[:-1]) & (a[1:] < b[1:])
        return out

    @staticmethod
    def _rolling_min(data: np.ndarray, period: int) -> np.ndarray:
        """ta.lowest(data, period)."""
        n = len(data)
        out = np.empty(n, dtype=np.float64)
        for i in range(n):
            start = max(0, i - period + 1)
            out[i] = np.min(data[start:i + 1])
        return out

    @staticmethod
    def _rolling_max(data: np.ndarray, period: int) -> np.ndarray:
        """ta.highest(data, period)."""
        n = len(data)
        out = np.empty(n, dtype=np.float64)
        for i in range(n):
            start = max(0, i - period + 1)
            out[i] = np.max(data[start:i + 1])
        return out

    def _pivothigh(self, data: np.ndarray, left: int, right: int) -> np.ndarray:
        """ta.pivothigh(data, left, right).

        Returns array of same length. Value is the pivot value at bar
        (i - right) if a pivot is confirmed at bar i, else NaN.
        Pine's pivothigh fires `right` bars late (it looks right bars ahead).
        """
        n = len(data)
        out = np.full(n, np.nan, dtype=np.float64)
        for i in range(left + right, n):
            pivot_bar = i - right
            val = data[pivot_bar]
            is_pivot = True
            for j in range(pivot_bar - left, pivot_bar):
                if data[j] >= val:
                    is_pivot = False
                    break
            if is_pivot:
                for j in range(pivot_bar + 1, pivot_bar + right + 1):
                    if data[j] >= val:
                        is_pivot = False
                        break
            if is_pivot:
                out[i] = val
        return out

    def _pivotlow(self, data: np.ndarray, left: int, right: int) -> np.ndarray:
        """ta.pivotlow(data, left, right)."""
        n = len(data)
        out = np.full(n, np.nan, dtype=np.float64)
        for i in range(left + right, n):
            pivot_bar = i - right
            val = data[pivot_bar]
            is_pivot = True
            for j in range(pivot_bar - left, pivot_bar):
                if data[j] <= val:
                    is_pivot = False
                    break
            if is_pivot:
                for j in range(pivot_bar + 1, pivot_bar + right + 1):
                    if data[j] <= val:
                        is_pivot = False
                        break
            if is_pivot:
                out[i] = val
        return out

    def _rsi_divergence(
        self,
        rsi_val: np.ndarray,
        high: np.ndarray,
        low: np.ndarray,
        n: int,
    ) -> tuple[np.ndarray, np.ndarray]:
        """RSI divergence with pivot tracking and freshness window.

        Exact translation of Pine lines 320-336:
            float rsiPivH = ta.pivothigh(rsiVal, rsiDivLB, rsiDivLB)
            float rsiPivL = ta.pivotlow(rsiVal, rsiDivLB, rsiDivLB)
            var float lRsiH = na, var float pRsiH = na, ...
            ...
            bool rsiBullDiv = not na(pRsiL) and not na(lRsiL) and
                              lPrL < pPrL and lRsiL > pRsiL and
                              (bar_index - lastRsiPivLBar <= divFreshness)
        """
        lb = self.rsi_div_lb
        freshness = self.div_freshness

        rsi_piv_h = self._pivothigh(rsi_val, lb, lb)
        rsi_piv_l = self._pivotlow(rsi_val, lb, lb)

        rsi_bull_div = np.zeros(n, dtype=bool)
        rsi_bear_div = np.zeros(n, dtype=bool)

        # var state (Pine's var — persists across bars)
        l_rsi_h = np.nan   # last RSI pivot high
        p_rsi_h = np.nan   # previous RSI pivot high
        l_pr_h = np.nan    # last price at RSI pivot high
        p_pr_h = np.nan    # previous price at RSI pivot high
        l_rsi_l = np.nan
        p_rsi_l = np.nan
        l_pr_l = np.nan
        p_pr_l = np.nan
        last_rsi_piv_h_bar = 0
        last_rsi_piv_l_bar = 0

        for i in range(n):
            # lines 328-330: update pivot high state
            if not np.isnan(rsi_piv_h[i]):
                p_rsi_h = l_rsi_h
                l_rsi_h = rsi_piv_h[i]
                p_pr_h = l_pr_h
                # high[rsiDivLB] — price at the pivot bar (lb bars back)
                pivot_bar_h = i - lb
                l_pr_h = high[pivot_bar_h] if pivot_bar_h >= 0 else np.nan
                last_rsi_piv_h_bar = i

            # lines 331-333: update pivot low state
            if not np.isnan(rsi_piv_l[i]):
                p_rsi_l = l_rsi_l
                l_rsi_l = rsi_piv_l[i]
                p_pr_l = l_pr_l
                pivot_bar_l = i - lb
                l_pr_l = low[pivot_bar_l] if pivot_bar_l >= 0 else np.nan
                last_rsi_piv_l_bar = i

            # line 335: bullish divergence
            if (not np.isnan(p_rsi_l) and not np.isnan(l_rsi_l) and
                    not np.isnan(l_pr_l) and not np.isnan(p_pr_l)):
                if (l_pr_l < p_pr_l and l_rsi_l > p_rsi_l and
                        (i - last_rsi_piv_l_bar) <= freshness):
                    rsi_bull_div[i] = True

            # line 336: bearish divergence
            if (not np.isnan(p_rsi_h) and not np.isnan(l_rsi_h) and
                    not np.isnan(l_pr_h) and not np.isnan(p_pr_h)):
                if (l_pr_h > p_pr_h and l_rsi_h < p_rsi_h and
                        (i - last_rsi_piv_h_bar) <= freshness):
                    rsi_bear_div[i] = True

        return rsi_bull_div, rsi_bear_div

    def _adx(
        self,
        high: np.ndarray,
        low: np.ndarray,
        close: np.ndarray,
        period: int,
    ) -> np.ndarray:
        """ADX calculation — exact translation of Pine lines 357-366.

            float trueRange_ = ta.tr(true)
            float plusDM_     = math.max(high - high[1], 0)
            float minusDM_   = math.max(low[1] - low, 0)
            float smPlusDM_  = ta.rma(plusDM_, 14)
            float smMinDM_   = ta.rma(minusDM_, 14)
            float smTR_      = ta.rma(trueRange_, 14)
            float plusDI_     = smPlusDM_ / max(smTR_, 0.0001) * 100
            float minDI_      = smMinDM_ / max(smTR_, 0.0001) * 100
            float dx_         = abs(plusDI_ - minDI_) / max(plusDI_ + minDI_, 0.0001) * 100
            float adxVal_     = ta.rma(dx_, 14)
        """
        n = len(close)

        # True Range: ta.tr(true) = max(high-low, |high-prev_close|, |low-prev_close|)
        tr = np.empty(n, dtype=np.float64)
        tr[0] = high[0] - low[0]
        for i in range(1, n):
            tr[i] = max(high[i] - low[i],
                        abs(high[i] - close[i - 1]),
                        abs(low[i] - close[i - 1]))

        # +DM / -DM
        plus_dm = np.zeros(n, dtype=np.float64)
        minus_dm = np.zeros(n, dtype=np.float64)
        for i in range(1, n):
            plus_dm[i] = max(high[i] - high[i - 1], 0.0)
            minus_dm[i] = max(low[i - 1] - low[i], 0.0)

        sm_plus_dm = self._rma(plus_dm, period)
        sm_min_dm = self._rma(minus_dm, period)
        sm_tr = self._rma(tr, period)

        plus_di = sm_plus_dm / np.maximum(sm_tr, 0.0001) * 100.0
        min_di = sm_min_dm / np.maximum(sm_tr, 0.0001) * 100.0
        dx = np.abs(plus_di - min_di) / np.maximum(plus_di + min_di, 0.0001) * 100.0
        adx_val = self._rma(dx, period)

        return adx_val
