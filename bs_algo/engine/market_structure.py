"""
Market Structure & Price Action engine.

Exact 1:1 translation of Pine Script lines 204-284 from
BS_Algo_Indicator_v5_1.pine.txt.
"""

from __future__ import annotations

import math
from typing import Any, Dict

import numpy as np
import pandas as pd


def _pivot_high(highs: np.ndarray, i: int, length: int) -> float | None:
    """Return highs[i - length] if it is the highest value in the window
    [i - 2*length .. i], i.e. *length* bars on each side.  Mirrors
    ``ta.pivothigh(high, length, length)`` which reports on the bar that is
    *length* bars ago."""
    centre = i - length
    if centre - length < 0:
        return None
    window = highs[centre - length: centre + length + 1]
    centre_val = highs[centre]
    if centre_val == window.max() and np.sum(window == centre_val) == 1:
        return float(centre_val)
    return None


def _pivot_low(lows: np.ndarray, i: int, length: int) -> float | None:
    """Mirror of ``ta.pivotlow(low, length, length)``."""
    centre = i - length
    if centre - length < 0:
        return None
    window = lows[centre - length: centre + length + 1]
    centre_val = lows[centre]
    if centre_val == window.min() and np.sum(window == centre_val) == 1:
        return float(centre_val)
    return None


class MarketStructureEngine:
    """Computes market-structure (BOS / CHOCH) and price-action signals.

    Parameters
    ----------
    settings : dict
        Must (or may) contain:
        - ``struct_len``  pivot lookback, default 10
    """

    def __init__(self, settings: Dict[str, Any] | None = None):
        settings = settings or {}
        self.struct_len: int = int(settings.get("struct_len", 10))

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def compute(
        self,
        df: pd.DataFrame,
        atr_series: pd.Series,
        ema200_series: pd.Series,
    ) -> Dict[str, Any]:
        """Run the full market-structure + price-action pass.

        Parameters
        ----------
        df : DataFrame
            Must contain columns: open, high, low, close.
        atr_series : Series
            Pre-computed ATR (aligned to *df* index).
        ema200_series : Series
            Pre-computed 200-period EMA (aligned to *df* index).

        Returns
        -------
        dict  with keys (all are np arrays aligned to df):
            # ── Market Structure ──
            pivHigh, pivLow,
            HH, HL, LH, LL,
            bullStruct, bearStruct,
            bosUp, bosDown,
            chochUp, chochDown,
            structBias,
            structScore,
            # ── Price Action ──
            strongBullCandle, strongBearCandle,
            bullOB, bearOB,
            bullFVG, bearFVG,
            bullLiqSweep, bearLiqSweep,
            bullRejection, bearRejection,
            paScore,
        """
        n = len(df)
        opens  = df["open"].values.astype(float)
        highs  = df["high"].values.astype(float)
        lows   = df["low"].values.astype(float)
        closes = df["close"].values.astype(float)
        atr    = atr_series.values.astype(float)
        ema200 = ema200_series.values.astype(float)

        slen = self.struct_len

        # ── output arrays ────────────────────────────────────────────
        pivHigh_arr   = np.full(n, np.nan)
        pivLow_arr    = np.full(n, np.nan)
        HH_arr        = np.zeros(n, dtype=bool)
        HL_arr        = np.zeros(n, dtype=bool)
        LH_arr        = np.zeros(n, dtype=bool)
        LL_arr        = np.zeros(n, dtype=bool)
        bullStruct_arr = np.zeros(n, dtype=bool)
        bearStruct_arr = np.zeros(n, dtype=bool)
        bosUp_arr     = np.zeros(n, dtype=bool)
        bosDown_arr   = np.zeros(n, dtype=bool)
        chochUp_arr   = np.zeros(n, dtype=bool)
        chochDown_arr = np.zeros(n, dtype=bool)
        structBias_arr = np.zeros(n, dtype=int)
        structScore_arr = np.zeros(n, dtype=float)

        strongBullCandle_arr = np.zeros(n, dtype=bool)
        strongBearCandle_arr = np.zeros(n, dtype=bool)
        bullOB_arr    = np.zeros(n, dtype=bool)
        bearOB_arr    = np.zeros(n, dtype=bool)
        bullFVG_arr   = np.zeros(n, dtype=bool)
        bearFVG_arr   = np.zeros(n, dtype=bool)
        bullLiqSweep_arr = np.zeros(n, dtype=bool)
        bearLiqSweep_arr = np.zeros(n, dtype=bool)
        bullRejection_arr = np.zeros(n, dtype=bool)
        bearRejection_arr = np.zeros(n, dtype=bool)
        paScore_arr   = np.zeros(n, dtype=float)

        # ── stateful variables (Pine ``var``) ────────────────────────
        lastSH: float | None = None
        prevSH: float | None = None
        lastSL: float | None = None
        prevSL: float | None = None
        structBias: int = 0

        # ── price-action constant ────────────────────────────────────
        sd_lookback = 20  # Pine: sdLookback = 20

        # ── bar-by-bar loop ──────────────────────────────────────────
        for i in range(n):
            # ============================================================
            # MARKET STRUCTURE  (Pine lines 207-248)
            # ============================================================

            # --- pivot detection (reported on current bar i) ---
            # ta.pivothigh(high, slen, slen) fires on bar i when bar
            # i-slen is the local max over [i-2*slen .. i].
            piv_h = _pivot_high(highs, i, slen)
            piv_l = _pivot_low(lows, i, slen)

            if piv_h is not None:
                pivHigh_arr[i] = piv_h
            if piv_l is not None:
                pivLow_arr[i] = piv_l

            # --- update swing levels (lines 214-219) ---
            if piv_h is not None:              # if not na(pivHigh)
                prevSH = lastSH                #     prevSH := lastSH
                lastSH = piv_h                 #     lastSH := pivHigh
            if piv_l is not None:              # if not na(pivLow)
                prevSL = lastSL                #     prevSL := lastSL
                lastSL = piv_l                 #     lastSL := pivLow

            # --- HH / HL / LH / LL (lines 221-224) ---
            HH = (lastSH is not None and prevSH is not None and lastSH > prevSH)
            HL = (lastSL is not None and prevSL is not None and lastSL > prevSL)
            LH = (lastSH is not None and prevSH is not None and lastSH < prevSH)
            LL = (lastSL is not None and prevSL is not None and lastSL < prevSL)

            HH_arr[i] = HH
            HL_arr[i] = HL
            LH_arr[i] = LH
            LL_arr[i] = LL

            # --- bullStruct / bearStruct (lines 226-227) ---
            bullStruct = HH and HL
            bearStruct = LH and LL
            bullStruct_arr[i] = bullStruct
            bearStruct_arr[i] = bearStruct

            # --- BOS (lines 229-230) ---
            prev_close = closes[i - 1] if i > 0 else np.nan
            bosUp = (
                prevSH is not None
                and closes[i] > prevSH
                and prev_close <= prevSH
                and structBias >= 0
            )
            bosDown = (
                prevSL is not None
                and closes[i] < prevSL
                and prev_close >= prevSL
                and structBias <= 0
            )
            bosUp_arr[i] = bosUp
            bosDown_arr[i] = bosDown

            # --- CHOCH (lines 232-233) ---
            chochUp = (
                prevSH is not None
                and closes[i] > prevSH
                and prev_close <= prevSH
                and structBias == -1
            )
            chochDown = (
                prevSL is not None
                and closes[i] < prevSL
                and prev_close >= prevSL
                and structBias == 1
            )
            chochUp_arr[i] = chochUp
            chochDown_arr[i] = chochDown

            # --- structBias update (lines 235-242) ---
            if chochUp:
                structBias = 1
            if chochDown:
                structBias = -1
            if bullStruct:
                structBias = 1
            if bearStruct:
                structBias = -1
            structBias_arr[i] = structBias

            # --- structScore (lines 244-248) ---
            ss = 0.0
            ss += 30.0 if bullStruct else (0.0 if bearStruct else 15.0)
            ss += 25.0 if bosUp else (0.0 if bosDown else 5.0)
            ss += 25.0 if chochUp else (0.0 if chochDown else 5.0)
            ss += 20.0 if closes[i] > ema200[i] else 0.0
            structScore_arr[i] = ss

            # ============================================================
            # PRICE ACTION  (Pine lines 254-283)
            # ============================================================
            atr_i = atr[i]

            # --- strong bull/bear candles (lines 256-257) ---
            # ta.lowest(low, sdLookback/2)  and  ta.highest(high, sdLookback/2)
            half_lb = sd_lookback // 2  # 10
            if i >= half_lb - 1:
                lowest_half  = lows[i - half_lb + 1: i + 1].min()
                highest_half = highs[i - half_lb + 1: i + 1].max()
            else:
                lowest_half  = lows[: i + 1].min()
                highest_half = highs[: i + 1].max()

            strongBull = (
                closes[i] > opens[i]
                and (closes[i] - opens[i]) > atr_i * 0.6
                and lows[i] <= lowest_half
            )
            strongBear = (
                opens[i] > closes[i]
                and (opens[i] - closes[i]) > atr_i * 0.6
                and highs[i] >= highest_half
            )
            strongBullCandle_arr[i] = strongBull
            strongBearCandle_arr[i] = strongBear

            # --- Order Blocks (lines 259-260) ---
            if i >= 1:
                bullOB = (
                    closes[i - 1] < opens[i - 1]          # prev red
                    and closes[i] > opens[i]               # curr green
                    and (closes[i] - opens[i]) > atr_i * 0.8
                    and closes[i] > highs[i - 1]           # engulfing
                )
                bearOB = (
                    closes[i - 1] > opens[i - 1]          # prev green
                    and opens[i] > closes[i]               # curr red
                    and (opens[i] - closes[i]) > atr_i * 0.8
                    and closes[i] < lows[i - 1]            # engulfing
                )
            else:
                bullOB = False
                bearOB = False
            bullOB_arr[i] = bullOB
            bearOB_arr[i] = bearOB

            # --- Fair Value Gaps (lines 262-263) ---
            if i >= 2:
                bullFVG = (
                    lows[i] > highs[i - 2]                 # gap up
                    and closes[i - 1] > opens[i - 1]       # middle candle green
                )
                bearFVG = (
                    highs[i] < lows[i - 2]                 # gap down
                    and closes[i - 1] < opens[i - 1]       # middle candle red
                )
            else:
                bullFVG = False
                bearFVG = False
            bullFVG_arr[i] = bullFVG
            bearFVG_arr[i] = bearFVG

            # --- Liquidity sweeps (lines 265-268) ---
            # prevLow5  = ta.lowest(low, 10)[1]   → lowest of 10 bars ending at i-1
            # prevHigh5 = ta.highest(high, 10)[1]  → highest of 10 bars ending at i-1
            if i >= 10:
                prevLow10  = lows[i - 10: i].min()    # 10 bars ending at i-1
                prevHigh10 = highs[i - 10: i].max()
            elif i >= 1:
                prevLow10  = lows[: i].min()
                prevHigh10 = highs[: i].max()
            else:
                prevLow10  = np.nan
                prevHigh10 = np.nan

            if not np.isnan(prevLow10):
                bullLiqSweep = (
                    lows[i] < prevLow10
                    and closes[i] > prevLow10
                    and closes[i] > opens[i]
                )
            else:
                bullLiqSweep = False

            if not np.isnan(prevHigh10):
                bearLiqSweep = (
                    highs[i] > prevHigh10
                    and closes[i] < prevHigh10
                    and closes[i] < opens[i]
                )
            else:
                bearLiqSweep = False

            bullLiqSweep_arr[i] = bullLiqSweep
            bearLiqSweep_arr[i] = bearLiqSweep

            # --- Rejection candles (lines 270-275) ---
            bodySize   = abs(closes[i] - opens[i])
            upperWick  = highs[i] - max(closes[i], opens[i])
            lowerWick  = min(closes[i], opens[i]) - lows[i]
            totalRange = highs[i] - lows[i]

            bullRejection = (
                lowerWick > bodySize * 2
                and lowerWick > upperWick * 2
                and totalRange > atr_i * 0.5
            )
            bearRejection = (
                upperWick > bodySize * 2
                and upperWick > lowerWick * 2
                and totalRange > atr_i * 0.5
            )
            bullRejection_arr[i] = bullRejection
            bearRejection_arr[i] = bearRejection

            # --- paScore (lines 277-283) ---
            pa = 50.0
            pa += 12.0 if strongBull else (-12.0 if strongBear else 0.0)
            pa += 12.0 if bullOB else (-12.0 if bearOB else 0.0)
            pa += 10.0 if bullFVG else (-10.0 if bearFVG else 0.0)
            pa += 12.0 if bullLiqSweep else (-12.0 if bearLiqSweep else 0.0)
            pa += 10.0 if bullRejection else (-10.0 if bearRejection else 0.0)
            pa = max(0.0, min(100.0, pa))
            paScore_arr[i] = pa

        # ── pack results ─────────────────────────────────────────────
        return {
            # Market Structure
            "pivHigh":      pivHigh_arr,
            "pivLow":       pivLow_arr,
            "HH":           HH_arr,
            "HL":           HL_arr,
            "LH":           LH_arr,
            "LL":           LL_arr,
            "bullStruct":   bullStruct_arr,
            "bearStruct":   bearStruct_arr,
            "bosUp":        bosUp_arr,
            "bosDown":      bosDown_arr,
            "chochUp":      chochUp_arr,
            "chochDown":    chochDown_arr,
            "structBias":   structBias_arr,
            "structScore":  structScore_arr,
            # Price Action
            "strongBullCandle": strongBullCandle_arr,
            "strongBearCandle": strongBearCandle_arr,
            "bullOB":       bullOB_arr,
            "bearOB":       bearOB_arr,
            "bullFVG":      bullFVG_arr,
            "bearFVG":      bearFVG_arr,
            "bullLiqSweep": bullLiqSweep_arr,
            "bearLiqSweep": bearLiqSweep_arr,
            "bullRejection":  bullRejection_arr,
            "bearRejection":  bearRejection_arr,
            "paScore":      paScore_arr,
        }
