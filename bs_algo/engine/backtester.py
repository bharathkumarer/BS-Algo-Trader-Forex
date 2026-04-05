"""Backtester — runs signal engine on historical data and tracks results."""
import logging
import numpy as np
import pandas as pd
from datetime import datetime, timedelta

from bs_algo.engine.indicators import IndicatorEngine
from bs_algo.engine.ut_bot import UTBotEngine
from bs_algo.engine.market_structure import MarketStructureEngine
from bs_algo.engine.confluence import ConfluenceEngine
from bs_algo.engine.entry_engine import EntryEngine
from bs_algo.config.settings_manager import INDEX_TOKENS

logger = logging.getLogger("bs_algo.backtest")


def run_backtest(
    client,
    settings: dict,
    indices: list,
    date_str: str,
    rr_ratio: float = 2.0,
    tf_minutes: int = 1,
    date_to: str = None,
    lots: int = 1,
) -> dict:
    """Run backtest for given date range and return results.

    Args:
        client: Connected AngelClient instance.
        settings: Settings dict (mode, indicator params, etc).
        indices: List of index symbols to test.
        date_str: Start date "YYYY-MM-DD" (or single date if date_to is None).
        rr_ratio: Risk:Reward ratio to test.
        tf_minutes: Timeframe in minutes.
        date_to: End date "YYYY-MM-DD" (inclusive). If None, only date_str is tested.

    Returns:
        {"signals": [...], "summary": {...}}
    """
    # Build list of trading dates to test
    from datetime import date as date_type
    start = datetime.strptime(date_str, "%Y-%m-%d").date()
    end = datetime.strptime(date_to, "%Y-%m-%d").date() if date_to else start
    test_dates = []
    d = start
    while d <= end:
        if d.weekday() < 5:  # Mon-Fri
            test_dates.append(d.strftime("%Y-%m-%d"))
        d += timedelta(days=1)
    if not test_dates:
        test_dates = [date_str]
    logger.info(f"Backtest: {len(test_dates)} trading days from {start} to {end}")
    ie = IndicatorEngine(settings)
    ub = UTBotEngine(settings)
    ms_engine = MarketStructureEngine(settings)
    ce = ConfluenceEngine({
        **settings,
        "min_rr": rr_ratio,
        "filter_low_vol": settings.get("filter_low_volume", True),
        "is_intraday": tf_minutes < 1440,
        "is_scalp_tf": tf_minutes <= 15,
        "is_swing_tf": 15 < tf_minutes <= 240,
        "is_daily_plus": tf_minutes >= 1440,
    })
    ee = EntryEngine({**settings, "reward_unit": rr_ratio, "risk_unit": 1.0})

    to_date = datetime.now()
    from_date = to_date - timedelta(days=30)

    interval_map = {
        1: "ONE_MINUTE", 3: "THREE_MINUTE", 5: "FIVE_MINUTE",
        15: "FIFTEEN_MINUTE", 30: "THIRTY_MINUTE", 60: "ONE_HOUR",
    }
    interval = interval_map.get(tf_minutes, "ONE_MINUTE")

    all_signals = []

    # Load indices config to get symbol_token for custom indices
    import json
    import os
    indices_config = {}
    try:
        cfg_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "config", "indices.json")
        with open(cfg_path) as f:
            indices_config = json.load(f)
    except Exception:
        pass

    for sym in indices:
        idx_cfg = indices_config.get(sym, {})
        token = INDEX_TOKENS.get(sym)
        if not token:
            # Check indices.json for symbol_token
            token = idx_cfg.get("symbol_token", "")
        if not token:
            # Dynamic lookup via AngelOne searchScrip
            try:
                result = client.search_symbol("NSE", sym)
                if result and result.get("symboltoken"):
                    token = result["symboltoken"]
                    logger.info(f"Backtest: resolved {sym} -> token {token}")
            except Exception as e:
                logger.warning(f"Backtest: token lookup failed for {sym}: {e}")
        if not token:
            logger.warning(f"Backtest: no token found for {sym}, skipping")
            continue

        # BSE indices (SENSEX, BANKEX) need BSE exchange; all others use NSE
        bse_indices = {"SENSEX", "BANKEX"}
        exchange = "BSE" if sym in bse_indices else idx_cfg.get("exchange", "NSE") if idx_cfg else "NSE"

        candles = client.get_candle_data(
            symbol_token=token, exchange=exchange, interval=interval,
            from_date=from_date.strftime("%Y-%m-%d %H:%M"),
            to_date=to_date.strftime("%Y-%m-%d %H:%M"),
        )
        if not candles or len(candles) < 200:
            logger.warning(f"Backtest: insufficient data for {sym}: {len(candles) if candles else 0}")
            continue

        df = pd.DataFrame(candles, columns=["datetime", "open", "high", "low", "close", "volume"])
        df["datetime"] = pd.to_datetime(df["datetime"])
        for col in ["open", "high", "low", "close"]:
            df[col] = df[col].astype(float)
        df["volume"] = df["volume"].astype(int)
        df = df.sort_values("datetime").reset_index(drop=True)

        ind = ie.compute(df, tf_minutes)
        ut = ub.compute(df)
        struct = ms_engine.compute(df, ind["atr_val"], ind["ema200"])

        ind_for_conf = {**ind}
        ind_for_conf["close"] = df["close"].values
        ind_for_conf["open"] = df["open"].values
        ind_for_conf["high"] = df["high"].values
        ind_for_conf["low"] = df["low"].values
        ind_for_conf["volume"] = df["volume"].values
        for alias, source in {"ema_fast": "fast_ema", "ema_mid": "mid_ema", "ema_slow": "ema50",
                               "ema_htf": "ema200", "rsi": "rsi_val", "atr": "atr_val",
                               "vwap": "vwap_val"}.items():
            if source in ind_for_conf:
                ind_for_conf[alias] = ind_for_conf[source]

        pa_for_conf = {k: ind[k] for k in ("body_size", "upper_wick", "lower_wick", "total_range") if k in ind}

        ce.is_intraday = tf_minutes < 1440
        ce.is_scalp_tf = tf_minutes <= 15
        ce.is_swing_tf = 15 < tf_minutes <= 240
        ce.is_daily_plus = tf_minutes >= 1440

        conf = ce.compute(ind_for_conf, ut, {**struct}, pa_for_conf)

        buy_sig = conf["buy_signal"]
        sell_sig = conf["sell_signal"]
        dates_col = df["datetime"].dt.strftime("%Y-%m-%d")
        date_mask = dates_col.isin(test_dates)

        max_loss_per_trade_pct = float(settings.get("max_loss_per_trade_pct", 0))

        for i in range(len(df)):
            if not date_mask.iloc[i]:
                continue
            if not (buy_sig[i] or sell_sig[i]):
                continue

            direction = "BUY" if buy_sig[i] else "SELL"
            signal_day = dates_col.iloc[i]

            def _last(v, idx=i):
                if hasattr(v, "iloc"):
                    return float(v.iloc[idx])
                if isinstance(v, np.ndarray):
                    return float(v[idx])
                return float(v)

            bar = {
                "close": float(df["close"].iloc[i]), "open": float(df["open"].iloc[i]),
                "high": float(df["high"].iloc[i]), "low": float(df["low"].iloc[i]),
            }

            ind_last = {}
            for k, v in ind.items():
                try:
                    ind_last[k] = float(v) if isinstance(v, bool) else _last(v)
                except Exception:
                    ind_last[k] = 0.0

            for k in ("fast_ema", "mid_ema", "ema50", "atr_val", "rsi_val", "vwap_val", "hist_line", "body_size"):
                ind_last.setdefault(k, 0)
            start = max(0, i - 9)
            ind_last["recent_swing_low"] = float(df["low"].iloc[start:i + 1].min())
            ind_last["recent_swing_high"] = float(df["high"].iloc[start:i + 1].max())

            ut_last = {k: _last(v) for k, v in ut.items()}
            entry = ee.compute(bar, ind_last, ut_last)

            if direction == "BUY":
                entry_price = entry["bull_entry"]
                sl_price = entry["bull_sl"]
            else:
                entry_price = entry["bear_entry"]
                sl_price = entry["bear_sl"]

            # Override TP with requested R:R
            risk_dist = abs(entry_price - sl_price)
            if direction == "BUY":
                tp_price = entry_price + risk_dist * rr_ratio
            else:
                tp_price = entry_price - risk_dist * rr_ratio

            # ── Per-trade risk check ──
            option_type = "CE" if direction == "BUY" else "PE"
            step = 100 if "BANK" in sym else 50
            strike_price = round(entry_price / step) * step
            delta = 0.50
            opt_premium = round(entry_price * 0.01, 2)
            lot_size_map = {"NIFTY": 25, "BANKNIFTY": 15, "FINNIFTY": 25, "MIDCPNIFTY": 50}
            lot_size = lot_size_map.get(sym, 25)
            qty = lots * lot_size

            # Per-trade risk check (% of margin used for this trade)
            if max_loss_per_trade_pct > 0:
                margin_for_trade = opt_premium * qty
                max_loss_amount = margin_for_trade * max_loss_per_trade_pct / 100
                trade_risk = risk_dist * delta * qty
                if trade_risk > max_loss_amount:
                    continue

            conf_score = float(conf["bull_conf"][i]) if direction == "BUY" else float(conf["bear_conf"][i])
            factors = int(conf["bull_factors"][i]) if direction == "BUY" else int(conf["bear_factors"][i])
            path = int(conf["signal_path"][i])
            path_name = {1: "ICT", 2: "EMA", 3: "UTBot", -1: "ICT", -2: "EMA", -3: "UTBot"}.get(path, str(path))

            result = "EXPIRED"
            close_price = entry_price
            bars_held = -1
            exit_time = ""
            last_day_bar = i  # track last bar of this day for EXPIRED close

            for j in range(i + 1, len(df)):
                if dates_col.iloc[j] != signal_day:
                    break  # don't carry trades across days
                last_day_bar = j
                h_j, l_j = float(df["high"].iloc[j]), float(df["low"].iloc[j])

                if direction == "BUY":
                    if l_j <= sl_price:
                        result, close_price, bars_held = "SL HIT", sl_price, j - i
                        exit_time = str(df["datetime"].iloc[j])[:19]
                        break
                    if h_j >= tp_price:
                        result, close_price, bars_held = "TP HIT", tp_price, j - i
                        exit_time = str(df["datetime"].iloc[j])[:19]
                        break
                else:
                    if h_j >= sl_price:
                        result, close_price, bars_held = "SL HIT", sl_price, j - i
                        exit_time = str(df["datetime"].iloc[j])[:19]
                        break
                    if l_j <= tp_price:
                        result, close_price, bars_held = "TP HIT", tp_price, j - i
                        exit_time = str(df["datetime"].iloc[j])[:19]
                        break

            # EXPIRED = neither SL nor TP hit by end of day → close at last bar's CMP
            if result == "EXPIRED" and last_day_bar > i:
                close_price = float(df["close"].iloc[last_day_bar])
                bars_held = last_day_bar - i
                exit_time = str(df["datetime"].iloc[last_day_bar])[:19]
                result = "EOD EXIT"  # End-of-day exit at CMP

            points = (close_price - entry_price) if direction == "BUY" else (entry_price - close_price)

            # Convert index points to option P&L (option vars computed above for risk check)
            opt_entry = opt_premium
            opt_sl = max(0.50, round(opt_premium - abs(entry_price - sl_price) * delta, 2))
            opt_tp = max(0.50, round(opt_premium + abs(tp_price - entry_price) * delta, 2))
            opt_exit = max(0.50, round(opt_premium + points * delta, 2))
            opt_pnl = round(points * delta * qty, 2)
            margin_used = opt_premium * qty

            all_signals.append({
                "time": str(df["datetime"].iloc[i])[:19],
                "exit_time": exit_time,
                "index": sym, "dir": direction, "path": path_name,
                "conf": round(conf_score, 1), "factors": factors,
                "entry": round(entry_price, 2), "sl": round(sl_price, 2),
                "tp": round(tp_price, 2), "rr": round(rr_ratio, 2),
                "exit_price": round(close_price, 2),
                "result": result, "points": round(points, 2),
                "bars_held": bars_held,
                # Option details
                "strike": f"{int(strike_price)} {option_type}",
                "opt_entry": opt_entry, "opt_sl": opt_sl, "opt_tp": opt_tp,
                "opt_exit": opt_exit,
                "qty": qty, "opt_pnl": opt_pnl, "margin": round(margin_used, 2),
            })

    # Build summary
    tp_count = sum(1 for s in all_signals if s["result"] == "TP HIT")
    sl_count = sum(1 for s in all_signals if s["result"] == "SL HIT")
    eod_count = sum(1 for s in all_signals if s["result"] == "EOD EXIT")
    exp_count = sum(1 for s in all_signals if s["result"] == "EXPIRED")
    total_pts = sum(s["points"] for s in all_signals)
    # Win rate: TP wins, SL loses, EOD EXIT is win if P&L > 0
    eod_wins = sum(1 for s in all_signals if s["result"] == "EOD EXIT" and s["points"] > 0)
    total_wins = tp_count + eod_wins
    total_losses = sl_count + (eod_count - eod_wins)
    win_rate = (total_wins / (total_wins + total_losses) * 100) if (total_wins + total_losses) > 0 else 0

    # P&L in Rs (already computed per signal with option delta + qty)
    gross_rs = sum(s["opt_pnl"] for s in all_signals)
    avg_margin = round(sum(s["margin"] for s in all_signals) / max(len(all_signals), 1), 0) if all_signals else 0

    from bs_algo.trading.brokerage import calculate_charges
    avg_premium = sum(s["opt_entry"] for s in all_signals) / max(len(all_signals), 1) if all_signals else 200
    avg_qty = sum(s["qty"] for s in all_signals) / max(len(all_signals), 1) if all_signals else 25
    charges = calculate_charges(avg_premium, avg_qty, len(all_signals)) if all_signals else {"total": 0}

    # Per-index breakdown
    per_index = {}
    for sym in indices:
        idx_s = [s for s in all_signals if s["index"] == sym]
        if not idx_s:
            continue
        tp = sum(1 for s in idx_s if s["result"] == "TP HIT")
        sl = sum(1 for s in idx_s if s["result"] == "SL HIT")
        pts = sum(s["points"] for s in idx_s)
        wr = (tp / (tp + sl) * 100) if (tp + sl) > 0 else 0
        per_index[sym] = {"signals": len(idx_s), "tp": tp, "sl": sl, "win_rate": round(wr, 1), "points": round(pts, 1)}

    # Per-path breakdown
    per_path = {}
    for path in ["ICT", "EMA", "UTBot"]:
        ps = [s for s in all_signals if s["path"] == path]
        if not ps:
            continue
        tp = sum(1 for s in ps if s["result"] == "TP HIT")
        sl = sum(1 for s in ps if s["result"] == "SL HIT")
        pts = sum(s["points"] for s in ps)
        wr = (tp / (tp + sl) * 100) if (tp + sl) > 0 else 0
        per_path[path] = {"signals": len(ps), "tp": tp, "sl": sl, "win_rate": round(wr, 1), "points": round(pts, 1)}

    return {
        "signals": all_signals,
        "summary": {
            "date": date_str if not date_to else f"{date_str} to {date_to}",
            "days_tested": len(test_dates),
            "total": len(all_signals),
            "tp": tp_count,
            "sl": sl_count,
            "eod_exit": eod_count,
            "expired": exp_count,
            "win_rate": round(win_rate, 1),
            "net_points": round(total_pts, 1),
            "gross_rs": round(gross_rs, 0),
            "charges_rs": round(charges["total"], 0),
            "net_rs": round(gross_rs - charges["total"], 0),
            "rr": rr_ratio,
            "lots": lots,
            "avg_margin_per_trade": avg_margin,
            "mode": settings.get("mode", "Swing"),
            "timeframe": tf_minutes,
            "per_index": per_index,
            "per_path": per_path,
            "per_day": _per_day_breakdown(all_signals),
        },
    }


def _per_day_breakdown(signals: list) -> list:
    """Group signals by date and return per-day stats with capital usage.

    Capital used is estimated by simulating concurrent positions:
    each signal opens at its bar and closes after bars_held bars.
    We track how many overlap at peak and multiply by avg margin.
    """
    lot_size_map = {"NIFTY": 25, "BANKNIFTY": 15, "FINNIFTY": 25, "MIDCPNIFTY": 50}

    days = {}
    for s in signals:
        day = s["time"][:10]
        if day not in days:
            days[day] = {
                "date": day, "signals": 0, "tp": 0, "sl": 0,
                "points": 0, "rs": 0, "trades": [],
            }
        days[day]["signals"] += 1
        if s["result"] == "TP HIT":
            days[day]["tp"] += 1
        elif s["result"] == "SL HIT":
            days[day]["sl"] += 1
        days[day]["points"] += s["points"]
        days[day]["rs"] += s.get("opt_pnl", 0)

        # Track each trade's margin and duration for concurrency calc
        margin = s.get("margin", 0)
        if margin == 0:
            # Fallback: compute from entry price if margin not in signal
            opt_entry = s.get("opt_entry", 0)
            qty = s.get("qty", 0)
            if opt_entry > 0 and qty > 0:
                margin = opt_entry * qty
            else:
                # Last resort: estimate from index entry
                entry = s.get("entry", 0)
                lot_size = lot_size_map.get(s.get("index", "NIFTY"), 25)
                margin = entry * 0.01 * lot_size  # ~1% of index * lot_size
        days[day]["trades"].append({
            "margin": margin,
            "bars": max(s.get("bars_held", 1), 1),
        })

    result = []
    for day_data in sorted(days.values(), key=lambda x: x["date"]):
        total = day_data["tp"] + day_data["sl"]
        day_data["win_rate"] = round((day_data["tp"] / total * 100) if total > 0 else 0, 1)
        day_data["points"] = round(day_data["points"], 1)
        day_data["rs"] = round(day_data["rs"], 0)

        trades = day_data.pop("trades")
        if trades:
            avg_margin = sum(t["margin"] for t in trades) / len(trades)
            avg_hold = sum(t["bars"] for t in trades) / len(trades)
            # Estimate peak concurrent: signals per day / avg hold time,
            # capped at max_open_positions (10)
            if avg_hold > 0:
                concurrent = min(day_data["signals"], max(3, round(day_data["signals"] / max(avg_hold / 3, 1))))
            else:
                concurrent = min(day_data["signals"], 10)
            concurrent = min(concurrent, 10)  # max_open_positions cap
            day_data["capital_used"] = round(avg_margin * concurrent, 0)
        else:
            day_data["capital_used"] = 0

        result.append(day_data)
    return result
