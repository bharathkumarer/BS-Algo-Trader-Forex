# BS Algo Trader

## Project Overview
Automated options trading app for Indian indices (Nifty 50, Bank Nifty, etc.) using the BS Algo Indicator v5 signal logic translated from Pine Script to Python. Connects to AngelOne SmartAPI.

## Tech Stack
- **Backend:** Python 3.12 + FastAPI + Uvicorn
- **Frontend:** Vanilla HTML/CSS/JS (served by FastAPI)
- **Database:** SQLite
- **Broker API:** AngelOne SmartAPI (`smartapi-python`)
- **Indicators:** `pandas_ta` + custom (UT Bot, market structure)
- **Greeks:** `mibian` (Black-Scholes)
- **Packaging:** PyInstaller

## Project Structure
```
bs_algo/
├── main.py                  # Entry point — starts FastAPI server + opens browser
├── config/                  # User config (accounts, settings, indices)
├── data/                    # SQLite DBs + logs
├── engine/                  # Signal engine (Pine Script logic)
│   ├── indicators.py        # EMA, RSI, MACD, ATR, VWAP, ADX
│   ├── ut_bot.py            # UT Bot trailing stop engine
│   ├── market_structure.py  # Pivots, BOS, CHOCH, OB, FVG, liquidity
│   ├── confluence.py        # 5-component scoring + signal paths
│   ├── entry_engine.py      # Smart entry, SL, TP calculation
│   └── signal_manager.py    # Orchestrates full signal loop
├── broker/                  # AngelOne integration
│   ├── angel_client.py      # Auth, orders, positions
│   ├── websocket_feed.py    # Live price WebSocket
│   └── option_chain.py      # Greeks + strike selection
├── trading/                 # Trade management
│   ├── position_manager.py  # Active positions, SL/TP tracking
│   ├── paper_trader.py      # Paper trade simulation
│   └── order_executor.py    # Live/paper order routing
├── web/                     # FastAPI app + frontend
│   ├── app.py               # FastAPI routes + WebSocket
│   ├── static/              # CSS, JS
│   └── templates/           # HTML pages
├── db/                      # Database
│   ├── database.py          # SQLite connection + migrations
│   └── models.py            # Table schemas
└── tests/                   # pytest tests
```

## Key Design Decisions
- Light theme default, dark theme toggle
- Paper/Live hard toggle with confirmation
- Bot states: Running / Paused / Stopped
- Auto-execute OR confirm-before-trade mode
- Nifty 50 and Bank Nifty are default indices (cannot be removed)
- SENSEX is monitor-only (no options trading)
- Credentials encrypted with Windows DPAPI
- Signal engine is exact 1:1 translation of Pine Script v6

## Design Spec
See `docs/superpowers/specs/2026-03-27-bs-algo-trader-design.md`

## Commands
```bash
# Install dependencies
pip install fastapi uvicorn pandas pandas_ta mibian smartapi-python pyotp cryptography websockets aiofiles jinja2 python-multipart pywebview

# Run development
python bs_algo/main.py

# Run tests
pytest tests/ -v

# Build .exe
pyinstaller bs_algo/main.py --name BS_Algo --onedir
```
