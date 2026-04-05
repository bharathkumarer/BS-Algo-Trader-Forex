# Paper Trading Critical Fixes — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make paper mode behave identically to live mode (real prices, real P&L, real charges) so backtest results can be trusted before going live.

**Architecture:** Five independent fixes that can be implemented in any order. Fix 1 (real prices) is the foundation — Fixes 2-3 depend on accurate price data. Fix 4 is a config change. Fix 5 is a new UI page.

**Tech Stack:** Python 3.12, FastAPI, AngelOne SmartAPI WebSocket, SQLite, vanilla JS

---

### Task 1: Real Prices for Paper Positions

**Problem:** `_simulate_demo_prices()` in app.py uses random walk. Paper positions should use the same AngelOne WebSocket price feed that live mode uses.

**Files:**
- Modify: `bs_algo/web/app.py` (lines 88-93, 212-220, 225-227)

**Root cause:** Line 91 in AppState.__init__: `if pos.symbol_token == token and not pos.is_paper:` — the `not pos.is_paper` filter explicitly blocks paper positions from receiving real prices.

- [ ] **Step 1: Remove `not pos.is_paper` filter from price callback**

In `bs_algo/web/app.py`, the `_on_price_update` callback (line 88-92) in `AppState.__init__`:

```python
# BEFORE (line 91):
if pos.symbol_token == token and not pos.is_paper:

# AFTER:
if pos.symbol_token == token:
```

This single change lets paper positions receive real LTP updates from the WebSocket feed.

- [ ] **Step 2: Replace random simulation with real-price fallback**

Replace `_simulate_demo_prices()` (lines 212-220) with a function that only simulates when the WebSocket feed is NOT running (offline/disconnected). When connected, prices come from the feed automatically via Step 1.

```python
def _update_paper_prices_from_feed(state: AppState):
    """Update paper positions from WebSocket price feed.
    Only falls back to simulation if feed is not running."""
    if state.price_feed.is_running:
        # Real prices come via _on_price_update callback — nothing to do
        return
    # Offline fallback: use last known price + tiny drift
    import random
    for pos in state.position_manager.positions.values():
        if pos.is_paper and pos.current_ltp > 0:
            move = pos.current_ltp * random.uniform(-0.002, 0.003)
            pos.update_ltp(round(max(0.01, pos.current_ltp + move), 2))
```

- [ ] **Step 3: Update `_build_ws_payload` to use new function**

```python
# BEFORE (lines 225-227):
if state.is_paper and state.position_manager.open_count > 0:
    _simulate_demo_prices(state)

# AFTER:
if state.is_paper and state.position_manager.open_count > 0:
    _update_paper_prices_from_feed(state)
```

- [ ] **Step 4: Subscribe paper position tokens to price feed**

In `order_executor.py` `_execute_paper()` (around line 190), the subscription code already exists for live but not paper. Add subscription after `self.positions.add_position(position)`:

```python
# After line 181: self.positions.add_position(position)
# Subscribe to price feed for paper position (same as live)
if self.price_feed and position.symbol_token and position.symbol_token != "0":
    try:
        self.price_feed.subscribe([
            {"exchangeType": 2, "tokens": [position.symbol_token]}
        ])
    except Exception:
        pass
```

For synthetic strikes (token="0"), the feed won't have data — the offline fallback handles this.

- [ ] **Step 5: Remove old `_simulate_demo_prices` function**

Delete the function entirely (lines 212-220) since `_update_paper_prices_from_feed` replaces it.

- [ ] **Step 6: Commit**

```
feat: paper mode uses real AngelOne prices when connected
```

---

### Task 2: Verify Signal Result Tracking

**Problem:** Signals were saved with NULL prices (bug fixed in earlier session). Need to verify the fix works end-to-end.

**Files:**
- Verify: `bs_algo/engine/signal_manager.py` (lines 640-654 — insert_signal)
- Verify: `bs_algo/engine/signal_manager.py` (lines 1074-1113 — _check_signal_results)
- Verify: `bs_algo/db/database.py` (insert_signal, update_signal_result)

- [ ] **Step 1: Write a verification test**

Create `tests/test_signal_tracking.py`:

```python
"""Verify signal result tracking saves and updates correctly."""
import os
import tempfile
from bs_algo.db.database import Database


def test_signal_insert_with_prices():
    db_path = os.path.join(tempfile.gettempdir(), "test_sig.db")
    try:
        db = Database(db_path)
        sig_id = db.insert_signal({
            "timestamp": "2026-04-02T10:00:00",
            "index_name": "NIFTY",
            "direction": "BUY",
            "signal_path": "ICT Confluence",
            "confluence_score": 65.0,
            "factor_count": 5,
            "entry_price": 23500.0,
            "sl_price": 23450.0,
            "tp_price": 23600.0,
            "rr": 2.0,
            "momentum": 0.65,
            "was_executed": 0,
            "was_skipped": 0,
        })
        assert sig_id > 0

        # Verify prices are saved (not NULL)
        signals = db.get_signals(limit=1)
        sig = signals[0]
        assert sig["entry_price"] == 23500.0, f"entry_price is {sig['entry_price']}"
        assert sig["sl_price"] == 23450.0, f"sl_price is {sig['sl_price']}"
        assert sig["tp_price"] == 23600.0, f"tp_price is {sig['tp_price']}"
        assert sig["rr"] == 2.0
        assert sig["momentum"] == 0.65
        print("PASS: Signal prices saved correctly")

        # Test result update
        db.update_signal_result(sig_id, "TP HIT", 100.0, close_price=23600.0)
        signals = db.get_signals(limit=1)
        sig = signals[0]
        assert sig["result"] == "TP HIT"
        assert sig["result_points"] == 100.0
        assert sig["close_price"] == 23600.0
        print("PASS: Signal result updated correctly")
    finally:
        try:
            os.remove(db_path)
        except Exception:
            pass


if __name__ == "__main__":
    test_signal_insert_with_prices()
    print("\nAll signal tracking tests PASSED")
```

- [ ] **Step 2: Run test**

Run: `python tests/test_signal_tracking.py`
Expected: Both assertions pass.

- [ ] **Step 3: Commit**

```
test: verify signal result tracking saves prices correctly
```

---

### Task 3: Brokerage in P&L Display

**Problem:** Dashboard shows gross P&L. Need to show estimated brokerage charges and net P&L.

**Files:**
- Create: `bs_algo/trading/brokerage.py`
- Modify: `bs_algo/trading/position_manager.py` (get_day_summary)
- Modify: `bs_algo/web/templates/dashboard.html` (renderDayPnl)

- [ ] **Step 1: Create brokerage calculator module**

Create `bs_algo/trading/brokerage.py`:

```python
"""Brokerage calculator — April 2026 AngelOne rates for options."""


def calculate_charges(premium: float, quantity: int, trades: int = 1) -> dict:
    """Calculate all charges for option trades.

    Args:
        premium: Option premium per unit (LTP at entry).
        quantity: Total quantity (lots x lot_size).
        trades: Number of round-trip trades.

    Returns:
        Dict with brokerage, stt, exchange, gst, stamp, sebi, total, per_trade.
    """
    buy_value = premium * quantity * trades
    sell_value = buy_value  # approximate (exit price unknown)
    turnover = buy_value + sell_value

    brokerage = trades * 40  # Rs.20 per order x 2 (buy + sell)
    stt = sell_value * 0.0015  # 0.15% on sell side
    exchange = turnover * 0.0003553  # 0.03553% both sides
    gst = (brokerage + exchange) * 0.18  # 18%
    sebi = turnover * 0.000001  # Rs.10 per crore
    stamp = buy_value * 0.00003  # 0.003% buy side

    total = brokerage + stt + exchange + gst + sebi + stamp

    return {
        "brokerage": round(brokerage, 2),
        "stt": round(stt, 2),
        "exchange": round(exchange, 2),
        "gst": round(gst, 2),
        "stamp": round(sebi + stamp, 2),
        "total": round(total, 2),
        "per_trade": round(total / max(trades, 1), 2),
    }
```

- [ ] **Step 2: Add charges to day summary**

In `bs_algo/trading/position_manager.py`, modify `get_day_summary()` to include estimated charges:

```python
def get_day_summary(self) -> dict:
    from bs_algo.trading.brokerage import calculate_charges

    # Estimate charges: use avg entry price across closed trades
    total_trades = self.closed_today + self.open_count
    if total_trades > 0:
        # Rough estimate: avg premium Rs.200, avg qty 25
        avg_premium = 200
        avg_qty = 25
        charges = calculate_charges(avg_premium, avg_qty, total_trades)
        est_charges = charges["total"]
    else:
        est_charges = 0

    return {
        "realised_pnl": round(self.realised_pnl_today, 2),
        "unrealised_pnl": round(self.unrealised_pnl, 2),
        "total_pnl": round(self.total_pnl_today, 2),
        "net_pnl": round(self.total_pnl_today - est_charges, 2),
        "est_charges": round(est_charges, 2),
        "open_positions": self.open_count,
        "closed_today": self.closed_today,
        "wins": self.wins_today,
        "losses": self.losses_today,
        "win_rate": round(self.win_rate, 1),
    }
```

- [ ] **Step 3: Update dashboard to show net P&L and charges**

In `dashboard.html`, find the day P&L section (around line 530-545) and add a "Net P&L" and "Charges" item. Then update `renderDayPnl()` (line 1099):

Add after the existing P&L items in HTML:
```html
<div class="day-pnl-item"><div class="dp-label">Est. Charges</div><div class="dp-value" id="pnlCharges">--</div></div>
<div class="day-pnl-item"><div class="dp-label">Net P&L</div><div class="dp-value" id="pnlNet">--</div></div>
```

Add to `renderDayPnl()` function:
```javascript
if (d.est_charges != null) {
    var chEl = $("pnlCharges");
    if (chEl) { chEl.textContent = "-" + formatINR(d.est_charges); chEl.style.color = "var(--red)"; }
}
if (d.net_pnl != null) setPnlValue("pnlNet", d.net_pnl);
```

- [ ] **Step 4: Commit**

```
feat: show estimated brokerage charges and net P&L on dashboard
```

---

### Task 4: FINNIFTY Higher Confluence Threshold

**Problem:** FINNIFTY backtest showed 35% win rate vs 50%+ for other indices. Increase its minimum confluence to filter out weak signals.

**Files:**
- Modify: `config/indices.json`
- Modify: `bs_algo/engine/signal_manager.py` (_process_index — pass per-index min_confluence)

- [ ] **Step 1: Add min_confluence to FINNIFTY config**

In `config/indices.json`, add `"min_confluence": 4` to FINNIFTY (default is 2):

```json
"FINNIFTY": {
    "symbol": "FINNIFTY",
    "exchange": "NSE",
    "name": "Nifty Financial Services",
    "enabled": true,
    "trade_enabled": true,
    "is_default": false,
    "lot_size": 25,
    "lots": 1,
    "timeframe": "1",
    "expiry_preference": "weekly",
    "min_confluence": 4
}
```

- [ ] **Step 2: Apply per-index min_confluence in signal_manager**

In `signal_manager.py` `_process_index()`, before calling `self.confluence.compute()`, check if the index config has a `min_confluence` override:

Find the line where confluence is called (around line 443). Before that line, add:

```python
# Per-index min_confluence override (e.g. FINNIFTY needs higher threshold)
idx_min_conf = config.get("min_confluence")
if idx_min_conf is not None:
    self.confluence.min_confluence = int(idx_min_conf)
else:
    self.confluence.min_confluence = int(self.settings.get_setting("min_confluence", 2))
```

- [ ] **Step 3: Commit**

```
fix: raise FINNIFTY min_confluence to 4 (35% WR -> filter weak signals)
```

---

### Task 5: Backtest Tool in UI

**Problem:** Backtesting works from command line but users need a UI to run it.

**Files:**
- Create: `bs_algo/engine/backtester.py` (extract logic from backtest_yesterday.py)
- Modify: `bs_algo/web/app.py` (add /backtest route and /api/backtest endpoint)
- Create: `bs_algo/web/templates/backtest.html`

- [ ] **Step 1: Create backtester module**

Extract the backtest logic from `backtest_yesterday.py` into a reusable class at `bs_algo/engine/backtester.py`:

```python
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

logger = logging.getLogger("bs_algo.backtest")


def run_backtest(
    client,
    settings: dict,
    indices: list[str],
    date_str: str,
    rr_ratio: float = 2.0,
    tf_minutes: int = 1,
) -> dict:
    """Run backtest for given date and return results.

    Args:
        client: Connected AngelClient instance.
        settings: Settings dict (mode, indicator params, etc).
        indices: List of index symbols to test.
        date_str: Date string "YYYY-MM-DD" to backtest.
        rr_ratio: Risk:Reward ratio to test.
        tf_minutes: Timeframe in minutes.

    Returns:
        {"signals": [...], "summary": {...}}
    """
    from bs_algo.config.settings_manager import INDEX_TOKENS, SettingsManager

    ie = IndicatorEngine(settings)
    ub = UTBotEngine(settings)
    ms_engine = MarketStructureEngine(settings)

    sm = SettingsManager(config_dir="config")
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

    all_signals = []

    for sym in indices:
        token = INDEX_TOKENS.get(sym)
        if not token:
            continue

        candles = client.get_candle_data(
            symbol_token=token, exchange="NSE", interval="ONE_MINUTE",
            from_date=from_date.strftime("%Y-%m-%d %H:%M"),
            to_date=to_date.strftime("%Y-%m-%d %H:%M"),
        )
        if not candles or len(candles) < 200:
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
        date_mask = dates_col == date_str

        for i in range(len(df)):
            if not date_mask.iloc[i]:
                continue
            if not (buy_sig[i] or sell_sig[i]):
                continue

            direction = "BUY" if buy_sig[i] else "SELL"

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
                entry_price, sl_price, tp_price, rr = entry["bull_entry"], entry["bull_sl"], entry["bull_tp"], entry["bull_rr"]
            else:
                entry_price, sl_price, tp_price, rr = entry["bear_entry"], entry["bear_sl"], entry["bear_tp"], entry["bear_rr"]

            # Override TP with requested R:R
            risk_dist = abs(entry_price - sl_price)
            if direction == "BUY":
                tp_price = entry_price + risk_dist * rr_ratio
            else:
                tp_price = entry_price - risk_dist * rr_ratio

            conf_score = float(conf["bull_conf"][i]) if direction == "BUY" else float(conf["bear_conf"][i])
            factors = int(conf["bull_factors"][i]) if direction == "BUY" else int(conf["bear_factors"][i])
            path = int(conf["signal_path"][i])
            path_name = {1: "ICT", 2: "EMA", 3: "UTBot", -1: "ICT", -2: "EMA", -3: "UTBot"}.get(path, str(path))

            result = "EXPIRED"
            close_price = entry_price
            bars_held = -1

            for j in range(i + 1, len(df)):
                if not date_mask.iloc[j]:
                    break
                h_j, l_j = float(df["high"].iloc[j]), float(df["low"].iloc[j])

                if direction == "BUY":
                    if l_j <= sl_price:
                        result, close_price, bars_held = "SL HIT", sl_price, j - i
                        break
                    if h_j >= tp_price:
                        result, close_price, bars_held = "TP HIT", tp_price, j - i
                        break
                else:
                    if h_j >= sl_price:
                        result, close_price, bars_held = "SL HIT", sl_price, j - i
                        break
                    if l_j <= tp_price:
                        result, close_price, bars_held = "TP HIT", tp_price, j - i
                        break

            points = (close_price - entry_price) if direction == "BUY" else (entry_price - close_price)

            all_signals.append({
                "time": str(df["datetime"].iloc[i])[:19],
                "index": sym, "dir": direction, "path": path_name,
                "conf": round(conf_score, 1), "factors": factors,
                "entry": round(entry_price, 2), "sl": round(sl_price, 2),
                "tp": round(tp_price, 2), "rr": round(rr_ratio, 2),
                "result": result, "points": round(points, 2),
                "bars_held": bars_held,
            })

    # Build summary
    tp_count = sum(1 for s in all_signals if s["result"] == "TP HIT")
    sl_count = sum(1 for s in all_signals if s["result"] == "SL HIT")
    exp_count = sum(1 for s in all_signals if s["result"] == "EXPIRED")
    total_pts = sum(s["points"] for s in all_signals)
    win_rate = (tp_count / (tp_count + sl_count) * 100) if (tp_count + sl_count) > 0 else 0

    return {
        "signals": all_signals,
        "summary": {
            "date": date_str,
            "total": len(all_signals),
            "tp": tp_count,
            "sl": sl_count,
            "expired": exp_count,
            "win_rate": round(win_rate, 1),
            "net_points": round(total_pts, 1),
            "rr": rr_ratio,
            "mode": settings.get("mode", "Swing"),
            "timeframe": tf_minutes,
        },
    }
```

- [ ] **Step 2: Add API endpoint**

In `bs_algo/web/app.py`, add a backtest endpoint:

```python
@app.post("/api/backtest")
async def api_backtest(request: Request):
    """Run backtest on historical data."""
    try:
        body = await request.json()
        date_str = body.get("date", (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"))
        indices = body.get("indices", ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"])
        rr = float(body.get("rr", 2.0))
        mode = body.get("mode", state.settings.get_setting("mode", "Swing"))

        if not state.angel_client.is_connected:
            raise HTTPException(status_code=400, detail="AngelOne not connected — needed for historical data")

        settings = {**state.settings.settings, "mode": mode}

        from bs_algo.engine.backtester import run_backtest
        result = await asyncio.get_event_loop().run_in_executor(
            None, run_backtest, state.angel_client, settings, indices, date_str, rr, 1
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"/api/backtest error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))
```

- [ ] **Step 3: Add page route**

```python
@app.get("/backtest", response_class=HTMLResponse)
async def page_backtest(request: Request):
    return templates.TemplateResponse(request=request, name="backtest.html")
```

- [ ] **Step 4: Create backtest.html template**

Create `bs_algo/web/templates/backtest.html` with:
- Date picker (default: yesterday)
- Index checkboxes (all 4 checked by default)
- R:R dropdown (1.5, 1.7, 2.0, 2.5, 3.0)
- Mode dropdown (Scalping, Swing)
- "Run Backtest" button
- Results table: time, index, direction, path, confluence, entry, SL, TP, result, points
- Summary cards: total signals, TP, SL, win rate, net points, estimated P&L

The template should follow the same CSS/layout pattern as orders_combined.html (sidebar, theme toggle, card-based layout).

- [ ] **Step 5: Add sidebar link**

Add "Backtest" to the sidebar navigation in `dashboard.html` and other templates that have sidebar nav.

- [ ] **Step 6: Commit**

```
feat: add backtest tool with UI — run signal engine on historical data
```

---

## Execution Order

Tasks 1-4 can be done in parallel (independent). Task 5 depends on nothing.

**Recommended sequence:**
1. Task 2 (verify signal tracking — quick, just a test)
2. Task 4 (FINNIFTY config — one-line change)
3. Task 1 (real prices — most impactful)
4. Task 3 (brokerage display — depends on accurate prices)
5. Task 5 (backtest UI — largest, standalone)
