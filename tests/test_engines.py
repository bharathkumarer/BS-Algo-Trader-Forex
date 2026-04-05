"""Basic engine tests — verify each engine produces valid output."""
import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import numpy as np
import pandas as pd
from datetime import datetime, timedelta


def _make_test_df(n=300, base=23500):
    """Create realistic NIFTY-like test data."""
    np.random.seed(42)
    dates = [datetime(2026, 3, 15, 9, 15) + timedelta(minutes=5 * i) for i in range(n)]
    close = np.cumsum(np.random.randn(n) * 10) + base
    high = close + np.abs(np.random.randn(n) * 5)
    low = close - np.abs(np.random.randn(n) * 5)
    open_ = close + np.random.randn(n) * 3
    volume = np.random.randint(100, 10000, n)
    return pd.DataFrame({
        "datetime": dates, "open": open_, "high": high,
        "low": low, "close": close, "volume": volume,
    })


def test_indicator_engine():
    from bs_algo.engine.indicators import IndicatorEngine
    df = _make_test_df()
    ie = IndicatorEngine()
    ind = ie.compute(df, 5.0)

    # Must have these keys
    required = ["fast_ema", "mid_ema", "ema50", "ema200", "rsi_val",
                "macd_line", "signal_line", "hist_line", "atr_val",
                "vwap_val", "vol_ratio", "green_candle", "red_candle",
                "body_size", "ema50_rising", "ema50_falling"]
    for k in required:
        assert k in ind, f"Missing key: {k}"

    # Must NOT have duplicate keys (deleted)
    removed = ["ut_trail_stop", "struct_score", "pa_score", "ind_score",
               "regime_score", "adx_val", "bull_ob", "piv_high"]
    for k in removed:
        assert k not in ind, f"Should be removed: {k}"

    # Values should be reasonable
    assert len(ind["fast_ema"]) == 300
    assert not np.isnan(ind["rsi_val"].iloc[-1])
    assert ind["atr_val"].iloc[-1] > 0
    print("PASS: IndicatorEngine")


def test_ut_bot_engine():
    from bs_algo.engine.ut_bot import UTBotEngine
    df = _make_test_df()
    ub = UTBotEngine()
    ut = ub.compute(df)

    assert "trail_stop" in ut
    assert "buy_signal" in ut
    assert "sell_signal" in ut
    assert "bullish" in ut
    assert "bearish" in ut
    assert len(ut["trail_stop"]) == 300
    assert ut["trail_stop"][0] != 0  # first bar should not be 0 (Pine nz = 0 but logic applies)
    # At least some signals should fire
    assert np.sum(ut["buy_signal"]) > 0 or np.sum(ut["sell_signal"]) > 0
    print("PASS: UTBotEngine")


def test_market_structure():
    from bs_algo.engine.indicators import IndicatorEngine
    from bs_algo.engine.market_structure import MarketStructureEngine
    df = _make_test_df()
    ie = IndicatorEngine()
    ind = ie.compute(df, 5.0)
    ms = MarketStructureEngine()
    struct = ms.compute(df, ind["atr_val"], ind["ema200"])

    required = ["structScore", "structBias", "paScore", "bosUp", "bosDown",
                "chochUp", "chochDown", "bullOB", "bearOB", "bullFVG",
                "strongBullCandle", "bullLiqSweep", "bullRejection"]
    for k in required:
        assert k in struct, f"Missing key: {k}"
    assert len(struct["structScore"]) == 300
    print("PASS: MarketStructureEngine")


def test_confluence_engine():
    from bs_algo.engine.indicators import IndicatorEngine
    from bs_algo.engine.ut_bot import UTBotEngine
    from bs_algo.engine.market_structure import MarketStructureEngine
    from bs_algo.engine.confluence import ConfluenceEngine

    df = _make_test_df()
    ind = IndicatorEngine().compute(df, 5.0)
    ut = UTBotEngine().compute(df)
    struct = MarketStructureEngine().compute(df, ind["atr_val"], ind["ema200"])

    ind_for_conf = {**ind}
    ind_for_conf["close"] = df["close"].values
    ind_for_conf["open"] = df["open"].values
    ind_for_conf["high"] = df["high"].values
    ind_for_conf["low"] = df["low"].values
    ind_for_conf["volume"] = df["volume"].values
    for alias, source in {"rsi": "rsi_val", "atr": "atr_val", "vwap": "vwap_val"}.items():
        if source in ind_for_conf:
            ind_for_conf[alias] = ind_for_conf[source]

    pa = {k: ind[k] for k in ("body_size", "upper_wick", "lower_wick", "total_range") if k in ind}

    ce = ConfluenceEngine()
    conf = ce.compute(ind_for_conf, ut, {**struct}, pa)

    required = ["buy_signal", "sell_signal", "bull_conf", "bear_conf",
                "bull_factors", "bear_factors", "signal_path"]
    for k in required:
        assert k in conf, f"Missing key: {k}"

    # Scores should be finite after warmup (first 200 bars may have NaN)
    assert np.any(np.isfinite(conf["bull_conf"][200:]))
    # Some signals should fire
    total = np.sum(conf["buy_signal"]) + np.sum(conf["sell_signal"])
    assert total > 0, "No signals generated"
    print(f"PASS: ConfluenceEngine ({total} signals)")


def test_entry_engine():
    from bs_algo.engine.entry_engine import EntryEngine
    ee = EntryEngine({"mode": "Swing"})

    bar = {"close": 23500, "open": 23480, "high": 23520, "low": 23460}
    ind = {
        "atr_val": 20, "fast_ema": 23490, "mid_ema": 23470, "ema50": 23450,
        "rsi_val": 55, "hist_line": 5, "vwap_val": 23480, "body_size": 20,
        "recent_swing_low": 23400, "recent_swing_high": 23550,
    }
    ut = {"trail_stop": 23440, "bullish": True, "bearish": False}

    entry = ee.compute(bar, ind, ut)
    assert "bull_entry" in entry and "bear_entry" in entry
    assert "bull_sl" in entry and "bull_tp" in entry
    assert "bull_rr" in entry and "bear_rr" in entry
    assert entry["bull_entry"] > 0
    assert entry["bull_sl"] < entry["bull_entry"]  # SL below entry for BUY
    assert entry["bull_tp"] > entry["bull_entry"]   # TP above entry for BUY
    assert entry["bull_rr"] > 0
    print("PASS: EntryEngine")


def test_full_pipeline():
    """End-to-end: candles -> all engines -> signal + entry."""
    from bs_algo.engine.indicators import IndicatorEngine
    from bs_algo.engine.ut_bot import UTBotEngine
    from bs_algo.engine.market_structure import MarketStructureEngine
    from bs_algo.engine.confluence import ConfluenceEngine
    from bs_algo.engine.entry_engine import EntryEngine

    df = _make_test_df()
    ind = IndicatorEngine().compute(df, 5.0)
    ut = UTBotEngine().compute(df)
    struct = MarketStructureEngine().compute(df, ind["atr_val"], ind["ema200"])

    ind_for_conf = {**ind}
    for k in ("close", "open", "high", "low", "volume"):
        ind_for_conf[k] = df[k].values
    for alias, source in {"rsi": "rsi_val", "atr": "atr_val", "vwap": "vwap_val"}.items():
        if source in ind_for_conf:
            ind_for_conf[alias] = ind_for_conf[source]
    pa = {k: ind[k] for k in ("body_size", "upper_wick", "lower_wick", "total_range") if k in ind}

    conf = ConfluenceEngine().compute(ind_for_conf, ut, {**struct}, pa)

    # Extract last bar for entry engine
    def _last(v):
        if hasattr(v, "iloc"): return float(v.iloc[-1])
        if isinstance(v, np.ndarray): return float(v[-1])
        return float(v)

    bar = {k: float(df[k].iloc[-1]) for k in ("close", "open", "high", "low")}
    ind_last = {k: _last(v) for k, v in ind.items() if not isinstance(v, bool)}
    for k, v in ind.items():
        if isinstance(v, bool):
            ind_last[k] = float(v)
    ind_last["recent_swing_low"] = float(df["low"].iloc[-10:].min())
    ind_last["recent_swing_high"] = float(df["high"].iloc[-10:].max())
    ut_last = {k: _last(v) for k, v in ut.items()}

    entry = EntryEngine({"mode": "Swing"}).compute(bar, ind_last, ut_last)

    assert entry["bull_entry"] > 0
    assert entry["bear_entry"] > 0
    signals = np.sum(conf["buy_signal"]) + np.sum(conf["sell_signal"])
    print(f"PASS: Full pipeline ({signals} signals, entry={entry['bull_entry']:.2f})")


def test_brokerage_calculator():
    from bs_algo.trading.brokerage import calculate_charges
    charges = calculate_charges(200, 25, 10)
    assert charges["total"] > 0
    assert charges["brokerage"] == 400  # 10 trades x Rs.40
    assert charges["stt"] > 0
    assert charges["per_trade"] > 0
    print(f"PASS: Brokerage calculator (10 trades = Rs.{charges['total']:.0f})")


if __name__ == "__main__":
    test_indicator_engine()
    test_ut_bot_engine()
    test_market_structure()
    test_confluence_engine()
    test_entry_engine()
    test_full_pipeline()
    test_brokerage_calculator()
    print("\n=== ALL ENGINE TESTS PASSED ===")
