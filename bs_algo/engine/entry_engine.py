"""
Smart Entry Engine — Momentum-Guided Determined Prices

Exact 1:1 translation of Pine Script lines 412-539 from
BS_Algo_Indicator_v5_1.pine.txt, plus mode settings from lines 120-128.

ENTRY LOGIC:
  BUY ENTRY (best pullback level to enter long):
    Priority 1: Nearest EMA support (fast/mid EMA acting as support)
    Priority 2: UT Bot trailing stop (trend floor)
    Priority 3: VWAP (institutional fair value)
    Priority 4: Candle body midpoint (momentum center)
    -> Final = weighted blend, clamped between close-0.8*ATR and close-0.05*ATR

  SELL ENTRY (best pullback level to enter short):
    Same logic inverted — enter on a small bounce to resistance.

  SL LOGIC:
    BUY SL = Below the lowest support anchor (swing low, UT Bot, or ATR)
    SELL SL = Above the highest resistance anchor

  TP LOGIC:
    TP = SL distance x R:R ratio. Capped by max percentage.
"""


class EntryEngine:
    """
    Smart Entry Engine that computes entry, SL, TP, and R:R for
    both bull (BUY) and bear (SELL) setups each bar.

    Parameters (settings dict):
        mode          : str   — "Scalping", "Swing", "Positional", "Investment"
        risk_unit     : float — Risk side of R:R (default 1.0)
        reward_unit   : float — Reward side of R:R (default 2.0)
        sl_mult       : float — SL ATR multiplier (default 1.5)
        atr_multi     : float — Trailing ATR multiplier (default 2.5)
        ut_bot_as_filter : bool — Use UT Bot SL enhancement (default True)
        tf_minutes    : float — Timeframe in minutes (e.g. 5, 15, 60, 1440)
    """

    # ── Pine lines 120-121: Mode multipliers ──
    _SL_MULT_MAP = {
        "Scalping": 0.75,
        "Swing": 1.0,
        "Positional": 1.5,
        "Investment": 2.5,
    }

    _TP_MULT_MAP = {
        "Scalping": 0.6,
        "Swing": 1.0,
        "Positional": 1.8,
        "Investment": 3.0,
    }

    # ── Pine lines 444-446: Max SL/TP as percentage of price ──
    _MAX_SL_PCT = {
        "Scalping": 0.01,
        "Swing": 0.02,
        "Positional": 0.03,
        "Investment": 0.05,
    }

    _MAX_TP_PCT = {
        "Scalping": 0.025,
        "Swing": 0.05,
        "Positional": 0.08,
        "Investment": 0.15,
    }

    def __init__(self, settings: dict):
        self.mode: str = settings.get("mode", "Swing")
        self.risk_unit: float = settings.get("risk_unit", 1.0)
        self.reward_unit: float = settings.get("reward_unit", 2.0)
        self.sl_mult: float = settings.get("sl_mult", 1.5)
        self.atr_multi: float = settings.get("atr_multi", 2.5)
        self.ut_bot_as_filter: bool = settings.get("ut_bot_as_filter", True)
        self.tf_minutes: float = settings.get("tf_minutes", 60.0)

        # Pine line 50: minRR = rewardUnit / riskUnit
        self.min_rr: float = self.reward_unit / self.risk_unit

        # ── Pine lines 120-121: mode multipliers ──
        self.mode_sl_mult: float = self._SL_MULT_MAP.get(self.mode, 1.0)
        self.mode_tp_mult: float = self._TP_MULT_MAP.get(self.mode, 1.0)

        # ── Pine lines 122-128: timeframe detection ──
        self.is_investment: bool = self.mode == "Investment"
        self.is_intraday: bool = self.tf_minutes < 1440
        self.is_scalp_tf: bool = self.tf_minutes <= 15
        self.is_swing_tf: bool = 15 < self.tf_minutes <= 240
        self.is_daily_plus: bool = self.tf_minutes >= 1440

        # ── Pine lines 444-446: max SL/TP pct for this mode ──
        self.max_sl_pct: float = self._MAX_SL_PCT.get(self.mode, 0.02)
        self.max_tp_pct: float = self._MAX_TP_PCT.get(self.mode, 0.05)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def compute(self, bar_data: dict, indicators: dict, ut_bot: dict) -> dict:
        """
        Compute entry, SL, TP, and R:R for the current bar.

        bar_data keys:
            close, open, high, low

        indicators keys:
            atr_val       — current ATR value
            fast_ema      — fast EMA value
            mid_ema       — mid EMA value
            ema50         — 50-period EMA value
            rsi_val       — current RSI value
            hist_line     — MACD histogram value
            vwap_val      — VWAP value (or NaN / None if not intraday)
            body_size     — abs(close - open)
            recent_swing_low  — ta.lowest(low, 10)
            recent_swing_high — ta.highest(high, 10)

        ut_bot keys:
            trail_stop    — UT Bot trailing stop value
            bullish       — bool, UT Bot bullish state
            bearish       — bool, UT Bot bearish state

        Returns dict with:
            bull_entry, bear_entry,
            bull_sl, bear_sl,
            bull_tp, bear_tp,
            bull_rr, bear_rr,
            bull_momentum, bear_momentum
        """
        close = bar_data["close"]
        open_ = bar_data["open"]
        high = bar_data["high"]
        low = bar_data["low"]

        atr_val = indicators["atr_val"]
        fast_ema = indicators["fast_ema"]
        mid_ema = indicators["mid_ema"]
        ema50 = indicators["ema50"]
        rsi_val = indicators["rsi_val"]
        hist_line = indicators["hist_line"]
        vwap_val = indicators.get("vwap_val")
        body_size = indicators["body_size"]
        recent_swing_low = indicators["recent_swing_low"]
        recent_swing_high = indicators["recent_swing_high"]

        ut_trail_stop = ut_bot["trail_stop"]
        ut_bullish = ut_bot["bullish"]
        ut_bearish = ut_bot["bearish"]

        # ── Pine line 439: atrSL = atrVal * slMult * modeSLMult ──
        atr_sl = atr_val * self.sl_mult * self.mode_sl_mult

        # ── Pine line 440: tfTPMult ──
        if self.is_scalp_tf:
            tf_tp_mult = 1.5
        elif self.is_swing_tf:
            tf_tp_mult = 3.0
        elif self.is_daily_plus:
            tf_tp_mult = 5.0
        else:
            tf_tp_mult = 2.5

        # ── Pine line 441-442 ──
        tp_dist = atr_val * tf_tp_mult * self.mode_tp_mult  # noqa: F841 (mirrors Pine var)
        sl_buffer = atr_val * 0.15

        # ── Pine lines 447-448: max SL/TP distance in price ──
        max_sl_dist = close * self.max_sl_pct
        max_tp_dist = close * self.max_tp_pct

        # ── Pine lines 451-454: Momentum strength (0-1 scale) ──
        bull_momentum = max(0.0, min(1.0, (rsi_val - 30.0) / 40.0))
        bear_momentum = max(0.0, min(1.0, (70.0 - rsi_val) / 40.0))
        macd_strength = abs(hist_line) / max(atr_val, 0.0001)
        mom_scale = max(0.5, min(1.5, 0.75 + macd_strength))  # noqa: F841

        # ==============================================================
        # BUY ENTRY — Pine lines 456-476
        # ==============================================================

        # ── Pine lines 458-461: candidate levels ──
        buy_level_ema = max(fast_ema, mid_ema)
        buy_level_ut = ut_trail_stop
        buy_level_vwap = vwap_val if (self.is_intraday and vwap_val is not None) else ema50
        buy_level_body = min(close, open_) + body_size * 0.5

        # ── Pine line 465: weighted blend ──
        buy_level_raw = (
            buy_level_ema * 0.35
            + buy_level_ut * 0.25
            + buy_level_vwap * 0.20
            + buy_level_body * 0.20
        )

        # ── Pine lines 468-470: clamp ──
        buy_floor = close - atr_val * 0.8
        buy_ceil = close - atr_val * 0.05
        bull_entry_price = max(buy_floor, min(buy_ceil, buy_level_raw))

        # ── Pine lines 474-475: strong momentum override ──
        if bull_momentum > 0.7:
            bull_entry_price = max(buy_floor, close - atr_val * 0.1)

        # ==============================================================
        # SELL ENTRY — Pine lines 477-490
        # ==============================================================

        # ── Pine lines 478-481: candidate levels ──
        sell_level_ema = min(fast_ema, mid_ema)
        sell_level_ut = ut_trail_stop
        sell_level_vwap = vwap_val if (self.is_intraday and vwap_val is not None) else ema50
        sell_level_body = max(close, open_) - body_size * 0.5

        # ── Pine line 483: weighted blend ──
        sell_level_raw = (
            sell_level_ema * 0.35
            + sell_level_ut * 0.25
            + sell_level_vwap * 0.20
            + sell_level_body * 0.20
        )

        # ── Pine lines 485-487: clamp ──
        sell_floor = close + atr_val * 0.05
        sell_ceil = close + atr_val * 0.8
        bear_entry_price = min(sell_ceil, max(sell_floor, sell_level_raw))

        # ── Pine lines 489-490: strong momentum override ──
        if bear_momentum > 0.7:
            bear_entry_price = min(sell_ceil, close + atr_val * 0.1)

        # ==============================================================
        # SL CALCULATION — Pine lines 492-517
        # ==============================================================

        # ── Pine lines 493-494: base SL from ATR ──
        bull_sl_base = bull_entry_price - min(atr_sl + sl_buffer, max_sl_dist)
        bear_sl_base = bear_entry_price + min(atr_sl + sl_buffer, max_sl_dist)

        # ── Pine lines 497-498: recent swing low/high (passed in) ──
        # recent_swing_low  = ta.lowest(low, 10)  — provided by caller
        # recent_swing_high = ta.highest(high, 10) — provided by caller

        # ── Pine lines 501-504: structure-aware bull SL ──
        struct_bull_sl = recent_swing_low - sl_buffer
        bull_sl = max(bull_sl_base, struct_bull_sl)      # tighter (higher) SL
        bull_sl = max(bull_sl, bull_entry_price - max_sl_dist)  # cap

        # ── Pine lines 507-510: structure-aware bear SL ──
        struct_bear_sl = recent_swing_high + sl_buffer
        bear_sl = min(bear_sl_base, struct_bear_sl)      # tighter (lower) SL
        bear_sl = min(bear_sl, bear_entry_price + max_sl_dist)  # cap

        # ── Pine lines 512-517: UT Bot smart SL enhancement ──
        ut_bot_bull_sl = (
            max(bull_sl, ut_trail_stop - atr_val * 0.1)
            if ut_bullish
            else bull_sl
        )
        ut_bot_bear_sl = (
            min(bear_sl, ut_trail_stop + atr_val * 0.1)
            if ut_bearish
            else bear_sl
        )

        final_bull_sl = ut_bot_bull_sl if self.ut_bot_as_filter else bull_sl
        final_bear_sl = ut_bot_bear_sl if self.ut_bot_as_filter else bear_sl

        # ==============================================================
        # TP CALCULATION — Pine lines 519-530
        # ==============================================================

        # ── Pine lines 521-522: actual risk distance ──
        bull_risk_raw = abs(bull_entry_price - final_bull_sl)
        bear_risk_raw = abs(final_bear_sl - bear_entry_price)

        # ── Pine lines 525-526: TP = entry + (risk x R:R) ──
        bull_tp = bull_entry_price + bull_risk_raw * self.min_rr
        bear_tp = bear_entry_price - bear_risk_raw * self.min_rr

        # ── Pine lines 529-530: cap TP to max percentage ──
        bull_tp = min(bull_tp, bull_entry_price + max_tp_dist)
        bear_tp = max(bear_tp, bear_entry_price - max_tp_dist)

        # ==============================================================
        # R:R CALCULATION — Pine lines 532-538
        # ==============================================================

        # ── Pine lines 533-535 ──
        bull_risk = bull_risk_raw
        bull_reward = abs(bull_tp - bull_entry_price)
        bull_rr = (bull_reward / bull_risk) if bull_risk > 0 else 0.0

        # ── Pine lines 536-538 ──
        bear_risk = bear_risk_raw
        bear_reward = abs(bear_entry_price - bear_tp)
        bear_rr = (bear_reward / bear_risk) if bear_risk > 0 else 0.0

        return {
            "bull_entry": bull_entry_price,
            "bear_entry": bear_entry_price,
            "bull_sl": final_bull_sl,
            "bear_sl": final_bear_sl,
            "bull_tp": bull_tp,
            "bear_tp": bear_tp,
            "bull_rr": bull_rr,
            "bear_rr": bear_rr,
            "bull_momentum": bull_momentum,
            "bear_momentum": bear_momentum,
        }
