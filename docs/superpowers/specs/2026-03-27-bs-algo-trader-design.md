# BS Algo Trader — Design Specification

**Date:** 2026-03-27
**Status:** Approved
**Source:** BS Algo Indicator v5 (Pine Script v6, `@version=6`)

---

## 1. Overview

A portable Windows desktop application that automates options trading on Indian indices using the exact signal logic from the BS Algo Indicator v5 Pine Script. The app connects to AngelOne's SmartAPI, monitors index prices in real-time, generates BUY/SELL signals using the same 3-path confluence engine, selects optimal option strikes using Greeks analysis (delta/theta), and executes trades automatically or with manual confirmation.

**Target users:** The developer and anyone they share the app folder with. No installation required — copy folder, enter AngelOne credentials, run.

---

## 2. Requirements Summary

### Must Have
- Exact 1:1 translation of BS Algo v5 Pine Script signal logic
- 3 signal paths: ICT Confluence, EMA Crossover + Momentum, UT Bot Crossover
- UT Bot ATR trailing stop as directional gate on all signals
- Options trading with Greeks-based strike selection (delta/theta)
- AngelOne SmartAPI integration (login, orders, WebSocket live data)
- Paper trade / Live trade toggle with safety confirmation
- Configurable indicator settings (all Pine Script inputs exposed)
- Multi-account support (switch between accounts)
- Manual exit for any open position
- Live index price display (Nifty 50, Bank Nifty as defaults + configurable)
- Order history with exit reason (SL/TP/manual/trailing)
- Portable .exe packaged with PyInstaller
- Light theme default, dark theme toggle
- Bot states: Running / Paused / Stopped
- Auto-execute mode and Confirm-before-trade mode

### Explicitly Out of Scope (v1)
- **Watchlist Scanner** — The Pine Script includes a 25-symbol watchlist scanner (lines 803-1210). This is excluded from v1 as the app focuses on index options, not individual stocks. Can be added in a future version.
- **Advanced backtesting engine** — TradingView already provides this; the app focuses on live/paper execution.

### Nice to Have (Future)
- Simultaneous multi-account trading (copy trading)
- Mobile companion notifications
- Watchlist scanner for individual stocks
- Advanced backtesting engine
- Historical replay mode (process past candles to validate signal engine)

---

## 3. Architecture

### 3.1 Tech Stack

| Component | Technology |
|---|---|
| Language | Python 3.11 |
| Web framework | FastAPI + Uvicorn |
| Frontend | HTML / CSS / JS (vanilla) |
| Real-time UI | WebSocket (FastAPI → browser) |
| Indicators | `pandas_ta` + custom (UT Bot, market structure) |
| Greeks | `mibian` (Black-Scholes) |
| Broker API | `smartapi-python` (AngelOne official SDK) |
| Database | SQLite |
| Encryption | `cryptography` (Fernet / AES-256) |
| TOTP | `pyotp` |
| Packaging | PyInstaller |

### 3.2 Folder Structure

```
BS_Algo/
├── BS_Algo.exe              # PyInstaller entry point
├── start.bat                # Double-click launcher
├── config/
│   ├── accounts.enc         # Encrypted AngelOne credentials
│   ├── settings.json        # Indicator settings + presets
│   └── indices.json         # Active indices configuration
├── data/
│   ├── trades.db            # SQLite — live trade history
│   └── paper_trades.db      # SQLite — paper trade history
└── _internal/               # PyInstaller bundled Python + libraries
```

### 3.3 Three-Layer Architecture

```
┌─────────────────────────────────────────┐
│              UI Layer                    │
│  FastAPI serves HTML/CSS/JS dashboard   │
│  WebSocket pushes live updates          │
├─────────────────────────────────────────┤
│            Engine Layer                  │
│  Indicator calculator (EMAs, RSI, etc.) │
│  Signal generator (3 paths + UT Bot)    │
│  Greeks calculator + strike picker      │
│  Position manager + trailing SL         │
├─────────────────────────────────────────┤
│             API Layer                   │
│  AngelOne SmartAPI (REST + WebSocket)   │
│  Auth (TOTP auto-generation)            │
│  Order execution + position tracking    │
└─────────────────────────────────────────┘
```

---

## 4. App Pages

### 4.1 Dashboard (Home)
- Top bar: app name, Live/Paper indicator, active account name, fund balance
- Index ticker strip: live prices + % change for all tracked indices
- Signal engine panel: new BUY/SELL signals with strike, Greeks, Entry/SL/TP, confluence %, factor count. Execute/Skip buttons in confirm mode. Auto-execute countdown in auto mode.
- Active positions panel: live P&L per position, EXIT button, TRAIL SL button
- Day P&L summary: realised, unrealised, total, trade count, win rate
- Bottom control bar: bot status (Running/Paused/Stopped), mode, lots, auto-execute status, R:R, PAUSE/RESUME, STOP/START, EXIT ALL buttons

### 4.2 Order History
- All executed trades (live and paper, distinguished by badge)
- Columns: time, index, strike, direction (CE/PE), entry price, exit price, P&L, R:R achieved, exit reason (SL hit / TP hit / manual exit / trailing SL)
- Filters: date range, index, BUY/SELL, profit/loss
- Export to CSV

### 4.3 Indicator Settings
- All Pine Script inputs exposed as configurable fields:
  - Trading Mode: Scalping / Swing / Positional / Investment
  - UT Bot: Key Value, ATR Period, Filter toggle, Crossover signals toggle
  - EMAs: Fast (9), Mid (21), Trend (50), HTF (200)
  - RSI: Length, Overbought, Oversold, Divergence lookback
  - MACD: Fast, Slow, Signal
  - Risk/ATR: SL multiplier, Trailing ATR multiplier, R:R ratio (risk unit, reward unit)
  - Volume: Avg length, Spike threshold
  - Quality Filters: Trend alignment, Candle confirmation, Ranging market filter, Divergence freshness, Filter Low Volume toggle
  - Structure: Pivot Length (default 10)
  - ATR: ATR Length (default 14)
  - Trailing Stop: Use Trailing Stop toggle (default on), Trailing ATR Multiplier (default 2.5)
- Options-specific settings:
  - Delta range: min/max (default 0.40 - 0.60)
  - Max theta: daily decay cap
  - Expiry preference: nearest weekly / next weekly / monthly
  - Liquidity filter: min open interest, max bid-ask spread
- Save/load presets (e.g., "My Scalping Setup", "Nifty Swing")

### 4.4 Account Settings
- Add account: Client ID, PIN, TOTP Key, API Key
- Account list: all saved accounts, switch active account
- Connection status: green = connected, red = disconnected
- Fund display: available margin, used margin, total balance (via AngelOne `getRMS()`)
- Default lot size per account
- Credentials encrypted locally with AES-256, never sent anywhere except AngelOne API

### 4.5 Index Manager
- Add/remove indices to track
- Nifty 50 and Bank Nifty are permanent defaults (cannot be removed)
- Toggle per index: actively trade vs monitor only
- Per-index settings: lot size override, expiry preference (weekly/monthly), candle timeframe
- Available indices: NIFTY, BANKNIFTY, FINNIFTY, MIDCPNIFTY, and any other NSE index with options on AngelOne
- **SENSEX:** Monitor-only (price/sentiment display). SENSEX options are on BSE with very low liquidity and limited AngelOne support — not tradeable via this app. Clearly marked as "Monitor Only" in the Index Manager.
- **Market Sentiment:** The Dashboard displays overall market sentiment (from Nifty 50, Bank Nifty, Sensex EMA alignment) matching the Pine Script's sentiment engine (lines 782-800). This is informational — helps the user gauge broad market direction.

### 4.6 Performance
- Overall stats: win rate, total P&L, average R:R achieved, total trades
- P&L chart over time (daily / weekly / monthly)
- Best and worst trades
- Per-index breakdown
- Paper vs Live performance comparison

---

## 5. Signal Engine — Pine Script Translation

### 5.1 Exact Translation Mapping

The Python engine replicates every calculation from BS Algo Indicator v5:

**Core Indicators:**
- EMA (9, 21, 50, 200) — computed on OHLCV candle data from AngelOne
- RSI (14) with overbought/oversold levels and divergence detection with freshness window
- MACD (12, 26, 9) — line, signal, histogram
- ATR (14) — for SL/TP calculation and volatility regime
- VWAP — intraday only, falls back to EMA 50 on daily+
- Volume — SMA ratio, spike detection, accumulation/distribution
- ADX — trend/ranging regime detection

**UT Bot Engine:**
- ATR trailing stop with Key Value sensitivity (default 3.0)
- Position direction tracking (bullish/bearish state)
- Crossover signals (price crosses above/below trail)
- Directional filter: BUY requires price > UT Bot line, SELL requires price < UT Bot line

**Market Structure:**
- Pivot highs/lows with configurable lookback (default 10)
- Higher Highs, Higher Lows, Lower Highs, Lower Lows detection
- Break of Structure (BOS) — breakout above previous swing high/low
- Change of Character (CHOCH) — counter-trend structure break
- Structure bias state tracking (+1 bullish, -1 bearish)

**Price Action:**
- Strong bull/bear candles (body > 0.6 ATR at swing extremes)
- Order Blocks (engulfing patterns with body > 0.8 ATR)
- Fair Value Gaps (gap between candle highs/lows)
- Liquidity Sweeps (sweep past 10-bar high/low with reversal)
- Rejection candles (wick > 2x body)

**5-Component Weighted Scoring:**
- Structure Score (0-100): structure type + BOS + CHOCH + position vs EMA 200
- Price Action Score (0-100): candles + OB + FVG + liquidity + rejections
- Volume Score (0-100): volume ratio + accumulation/distribution
- Indicator Score (0-100): EMA alignment + MACD + RSI + VWAP + UT Bot direction
- Regime Score (0-100): ADX trending + volatility normality + volume presence

**Weighted Confluence:**
- Bull Confluence = Structure×0.25 + PriceAction×0.25 + Volume×0.20 + Indicators×0.20 + Regime×0.10
- Bear Confluence = inverse of each component
- Clear bias when margin > 5 points

**Factor Counting (up to 9 factors):**
1. Structure (bullStruct / BOS / CHOCH)
2. Price action (strong candle / OB / FVG / liquidity sweep / rejection)
3. Volume (above avg + green candle, or accumulation)
4. EMA alignment / stack
5. MACD cross or momentum
6. RSI divergence or oversold/overbought
7. VWAP position (intraday)
8. Trending + aligned structure bias
9. UT Bot direction

### 5.2 Signal Paths

**Path 1 — ICT Confluence:**
- Bull/Bear confluence ≥ threshold (58 in ranging, 53 otherwise)
- Factor count ≥ minimum confluence (configurable, default 2)
- Volume filter passes
- Clear directional bias (margin > 5)

**Path 2 — EMA Crossover + Momentum:**
- Fast EMA crosses Mid EMA
- Close on correct side of EMA 50
- MACD confirms direction
- RSI in valid range (40-75 for buy, 25-60 for sell)
- Volume filter passes

**Path 3 — UT Bot Crossover:**
- Price crosses UT Bot trailing stop
- Close on correct side of EMA 50
- MACD or RSI confirmation
- Volume filter passes

**Combined:** Signal = Path1 OR Path2 OR Path3

**UT Bot Directional Gate:** BUY only if price > UT Bot line, SELL only if price < UT Bot line.

**Additional Filters:**
- Trend alignment: EMA 50 rising (or EMA cross / UT Bot cross)
- Candle confirmation: green candle for BUY, red for SELL
- R:R enforcement: calculated R:R must meet minimum
- Cooldown: Scalping 3 bars, Swing 8, Positional 20, Investment 50

**Investment Mode:** BUY only. Requires full EMA stack (close > fast > mid > 50 > 200), RSI 40-65, volume above average.

### 5.3 Smart Entry Engine

**BUY entry — 4-level weighted pullback:**
- EMA support (max of fast, mid EMA) × 0.35
- UT Bot trail × 0.25
- VWAP (or EMA 50 on daily+) × 0.20
- Candle body midpoint × 0.20
- Clamped between close - 0.8×ATR and close - 0.05×ATR
- Strong momentum (RSI > 60 zone): entry moves closer to close

**SELL entry:** Same logic inverted with resistance levels.

**Stop Loss:**
- Base: Entry ± (ATR × SL multiplier × mode multiplier + buffer)
- Structure-aware: tightened to recent swing low/high if closer
- UT Bot enhancement: tightened to UT Bot trail if in correct direction
- Capped at max % of price (Scalping 1%, Swing 2%, Positional 3%, Investment 5%)

**Take Profit:**
- TP = Entry + (SL distance × R:R ratio)
- Capped at max % of price (Scalping 2.5%, Swing 5%, Positional 8%, Investment 15%)

---

## 6. Options Greeks & Strike Selection

### 6.1 Process

1. Signal fires (BUY or SELL) on an index
2. Fetch option chain from AngelOne API for that index
3. Filter to preferred expiry (nearest weekly by default)
4. Calculate Greeks using Black-Scholes (mibian library) with live IV
5. Select optimal strike based on criteria below

### 6.2 Selection Criteria (ranked)

1. **Delta in target range** — BUY signal: CE with delta 0.45-0.55; SELL signal: PE with delta -0.45 to -0.55 (configurable)
2. **Lowest theta decay** within the delta range
3. **Sufficient liquidity** — bid-ask spread below threshold, open interest above minimum
4. **Near round-number strikes** preferred (better liquidity)

### 6.3 Configurable Settings

- Delta range: min/max (default 0.40 - 0.60)
- Max theta: daily decay cap
- Expiry: nearest weekly / next weekly / monthly
- Min open interest threshold
- Max bid-ask spread threshold

---

## 7. AngelOne API Integration

### 7.1 Authentication
- Credentials: Client ID, PIN, TOTP Key, API Key
- TOTP generated automatically via `pyotp` — no manual OTP entry
- Session via `generateSession()`, auto-refresh during market hours

### 7.2 APIs Used

| Feature | API Method |
|---|---|
| Login | `generateSession()` + auto TOTP |
| Live prices | WebSocket real-time tick data |
| Candle data | `getCandleData()` — OHLCV history |
| Option chain | `getOptionChain()` |
| Place order | `placeOrder()` |
| Modify order | `modifyOrder()` — trailing SL updates |
| Cancel order | `cancelOrder()` |
| Fund balance | `getRMS()` |
| Order book | `getOrderBook()` |
| Position book | `getPositionBook()` |

### 7.3 Order Execution Flow

1. Signal fires → strike selected → lot size confirmed
2. Live mode: `placeOrder()` with market order (or limit at smart entry price)
3. Paper mode: save to local DB with current LTP as fill — no API call
4. SL order placed immediately as separate stop-loss order
5. TP tracked locally — when LTP hits TP, exit order placed
6. Trailing SL: `modifyOrder()` as price moves in favor

### 7.4 Limit Order Lifecycle

The smart entry engine calculates a pullback entry price (a limit order below close for BUY, above close for SELL). In a live trading app, this creates an order lifecycle:

1. **Signal fires** → limit order placed at the calculated entry price
2. **Timeout:** If the limit order is not filled within the current candle period (e.g., 5 min for 5-min timeframe), it is automatically cancelled
3. **New signal replaces:** If a new signal fires on the next candle while the previous limit order is still pending, the old order is cancelled and replaced
4. **Fallback to market:** Configurable setting — if enabled, after 50% of the candle period elapses without fill, convert the limit order to a market order. Default: disabled (let the limit order expire if not filled — better entry price discipline)
5. **Partial fills:** If a limit order partially fills before timeout, the partial position is kept and the SL/TP are adjusted to the actual fill quantity

### 7.5 Trailing Stop Execution

When `useTrailing` is enabled:

1. **Formula:** Trailing stop distance = ATR × Trailing ATR Multiplier (default 2.5). This matches the Pine Script's `atrMulti` input.
2. **Frequency:** Recalculated on every candle close (not every tick — avoids noise-induced stop tightening)
3. **Direction:** For LONG positions, the trailing SL moves UP only (never down). For SHORT positions, moves DOWN only.
4. **Relationship to initial SL:** The trailing stop replaces the initial SL once price moves in favor enough that the trailing SL is tighter than the initial SL. Until that point, the initial SL remains.
5. **Execution:** When the trailing SL is tighter than the current SL order, `modifyOrder()` is called to update the SL price on AngelOne.
6. **Paper mode:** Trailing SL tracked locally with the same logic.

### 7.6 Error Recovery

| Scenario | Behavior |
|---|---|
| Main order fills but SL order fails | Retry SL placement 3 times with 1s delay. If still fails, alert user with "SL FAILED" warning on dashboard. Position shown without SL — manual intervention required. |
| Main order partially fills | Keep partial position. SL/TP orders placed for actual filled quantity. |
| WebSocket drops mid-trade | Pause algo, show "CONNECTION LOST" warning. Active SL orders remain on AngelOne's server (server-side SL). Attempt reconnect every 10s. Resume on reconnect. |
| AngelOne API returns error | Log error, skip this signal, alert user. Do not retry the same signal. |
| App crashes with open positions | On restart, read position book from AngelOne to recover state. Re-place SL orders if missing. |

### 7.7 Safety Measures

- Live/Paper toggle requires confirmation dialog
- Max daily loss limit (configurable) — auto-pauses algo if breached
- Max open positions limit
- Market hours enforcement: no orders outside 9:15 AM - 3:30 PM
- WebSocket health monitor: if connection drops, pause algo and alert user
- Credentials encrypted with AES-256 using Windows DPAPI (Data Protection API) which ties the encryption to the Windows user account
- **When sharing the app folder:** Recipients will need to enter their own credentials on first run. Encrypted credentials from the original machine cannot be decrypted on a different machine/user — this is intentional for security.
- On first run, if no `accounts.enc` exists, the app opens directly to the Account Settings page

---

## 8. Data Flow & Timing

### 8.1 Market Hours Loop

```
9:15 AM — Auto-connect to AngelOne, start WebSocket
         ↓
Every candle close (at selected timeframe interval):
  1. Fetch latest OHLCV candles (enough for EMA 200 lookback)
  2. Compute all indicators
  3. Run market structure detection
  4. Calculate 5 scores → weighted confluence
  5. Check 3 signal paths + UT Bot gate + filters
  6. If signal → fetch option chain → calculate Greeks → pick strike
  7. Auto-execute or show confirmation card
         ↓
Continuously (WebSocket real-time ticks):
  - Update live index prices on ticker strip
  - Update active position P&L
  - Check SL/TP hits on open positions
  - Trailing SL adjustments
         ↓
3:30 PM — Market close
  - Configurable: auto-exit remaining positions or hold
  - Save day performance summary
  - Algo moves to STOPPED state
```

### 8.2 Candle Data Requirements

- **Minimum lookback:** 500 candles per index (covers EMA 200 warm-up + ADX RMA smoothing + pivot detection)
- **AngelOne API limits:** `getCandleData()` returns max 2000 candles per request. 500 is well within limits.
- **Initial load:** On startup, fetch 500 candles of history per tracked index. Then append new candles on each interval.
- **Rate limiting:** AngelOne allows ~10 requests/second. With 5-6 indices, initial load completes in under 1 second. Subsequent fetches are 1 candle per index per interval.

### 8.3 Port Selection

- Default port: 5000
- If port 5000 is in use, auto-scan upward (5001, 5002, etc.) until an available port is found
- Selected port displayed in the terminal/console and in `start.bat` output
- Configurable via `config/settings.json` if the user wants a fixed port

### 8.4 Concurrent Signal Handling

When multiple indices fire signals on the same candle close:
- All signals are processed and displayed on the dashboard
- In auto-execute mode, all are executed (subject to max open positions limit)
- Max open positions limit applies across all indices (configurable, default: 10)
- No prioritization — all valid signals are treated equally
- If max positions would be exceeded, newest signals are queued and shown as "PENDING — max positions reached"

### 8.5 Paper Trade Fill Semantics

- Paper trades use the **calculated smart entry price** as the fill price (not market LTP)
- This simulates the limit order being filled at the intended price
- SL/TP are tracked using live LTP from WebSocket
- This gives realistic paper P&L that matches what the strategy intends
- Paper trade exit: when LTP hits SL or TP, the paper trade is closed at that price

### 8.6 Timeframe Defaults
- Scalping: 1 min or 3 min
- Swing: 5 min or 15 min
- Positional: 15 min or 1 hour
- Investment: 1 day
- Each index can have its own timeframe (configurable in Index Manager)

### 8.7 Database Schema (SQLite)

| Table | Purpose |
|---|---|
| `trades` | Live trade history — entry, exit, P&L, signal path, confluence, Greeks at entry |
| `paper_trades` | Same structure for paper trades |
| `signals` | Every signal generated (including skipped) for analysis |
| `daily_summary` | Day-end P&L, win rate, trade count |
| `settings_history` | Tracks settings changes for performance correlation |

---

## 9. UI Design

### 9.1 Theme
- **Default: Light theme** — clean, minimal, white background, dark text
- **Dark theme available** via toggle in sidebar
- CSS variables for theming — single toggle switches all colors
- Colors from Pine Script carried over: green (#00E676) for bullish, red (#FF1744) for bearish, yellow (#FFEB3B) for neutral/warnings, blue (#00B0FF) for information

### 9.2 Layout
- Sidebar navigation (always visible): Dashboard, Order History, Indicator Settings, Account Settings, Index Manager, Performance
- Sidebar bottom: theme toggle (Light/Dark), trading mode toggle (Live/Paper with confirmation)
- Dashboard: two-panel layout — signals on left, positions on right
- Responsive: works well on standard monitor resolutions

### 9.3 Real-Time Updates
- WebSocket from FastAPI server to browser
- Live price ticks update ticker strip without page refresh
- Position P&L updates in real-time
- New signals appear as cards with animation
- Bot status indicator pulses when running

---

## 10. Packaging & Distribution

### 10.1 Build
- PyInstaller bundles Python + all dependencies into standalone folder
- `start.bat` launches the .exe and opens browser to `http://localhost:<port>`
- No Python installation required on target machine
- Works on Windows 10/11 with any modern browser

### 10.2 Sharing
- Copy entire `BS_Algo/` folder to another machine
- Recipient opens `start.bat`, goes to Account Settings, enters their AngelOne credentials
- Each copy is independent — separate credentials, settings, trade history
- Estimated folder size: 80-120 MB

---

## 11. Logging

- **Log location:** `data/logs/` directory
- **Log files:** `bs_algo_YYYY-MM-DD.log` — one file per day
- **Log levels:** DEBUG (indicator values), INFO (signals, orders), WARNING (connection issues), ERROR (failures)
- **Rotation:** Logs older than 30 days auto-deleted on startup
- **Signal log:** Every signal generated is logged with full context — all 5 scores, factor count, indicator values, strike selected, Greeks values. This is essential for debugging why a signal fired or didn't.
- **Order log:** Every API call to AngelOne logged with request/response for audit trail
- **Console output:** The terminal window (behind the browser) shows real-time INFO+ level logs

## 12. Database Migration

- SQLite schema version stored in a `schema_version` table
- On startup, app checks current schema version against expected version
- If mismatch, runs migration scripts sequentially (v1→v2, v2→v3, etc.)
- Migrations are non-destructive — add columns, create new tables. Never drop data.
- This ensures users can update the .exe and keep their existing trade history

## 13. Verification Strategy

- Unit tests comparing Python indicator outputs against known Pine Script values
- Paper trade mode for live validation before real money
- Signal logging: every signal recorded with full context (scores, factors, indicators) for debugging
- Settings history tracking: correlate performance changes with settings changes
