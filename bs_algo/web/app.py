"""
FastAPI web application for BS Algo Trader.
Serves the dashboard, handles all API endpoints, and provides WebSocket
real-time updates for prices, positions, and signals.
"""
import asyncio
import csv
import io
import json
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request, HTTPException, Query
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import RedirectResponse as StarletteRedirect

from bs_algo.config.settings_manager import SettingsManager
from bs_algo.config.account_manager import AccountManager
from bs_algo.broker.angel_client import AngelClient
from bs_algo.broker.websocket_feed import PriceFeed
from bs_algo.broker.option_chain import OptionChainAnalyzer
from bs_algo.trading.position_manager import PositionManager
from bs_algo.trading.order_executor import OrderExecutor
from bs_algo.engine.signal_manager import SignalManager, AlgoState
from bs_algo.db.database import Database

logger = logging.getLogger("bs_algo.web")

# Set by main.py at startup — used by signal_manager for auto-stop
uvicorn_server = None
is_scheduled = False

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
WEB_DIR = Path(__file__).parent
STATIC_DIR = WEB_DIR / "static"
TEMPLATES_DIR = WEB_DIR / "templates"

# ---------------------------------------------------------------------------
# Application state — holds references to every subsystem
# ---------------------------------------------------------------------------

class AppState:
    """Central container for all subsystem references."""

    def __init__(self, config_dir: str = None, data_dir: str = None):
        base = Path(__file__).resolve().parents[2]  # project root
        config_dir = config_dir or str(base / "config")
        data_dir = data_dir or str(base / "data")
        os.makedirs(config_dir, exist_ok=True)
        os.makedirs(data_dir, exist_ok=True)
        self.data_dir = data_dir

        # Core managers
        self.settings = SettingsManager(config_dir)
        self.accounts = AccountManager(config_dir)

        # Broker layer
        from bs_algo.broker.factory import get_broker_client
        active_acc = self.accounts.get_active_account()
        btype = active_acc.get("broker_type", "angel") if active_acc else "angel"
        self.angel_client = get_broker_client(btype)
        self.price_feed = PriceFeed()
        self.option_analyzer = OptionChainAnalyzer(self.settings.settings)

        # Trading layer
        self.position_manager = PositionManager()
        self.order_executor = OrderExecutor(
            angel_client=self.angel_client,
            position_manager=self.position_manager,
            database=None,  # set after DB init
            is_paper=True,
            settings=self.settings,
        )

        # Databases
        self.db_live = Database(os.path.join(data_dir, "trades_live.db"))
        self.db_paper = Database(os.path.join(data_dir, "trades_paper.db"))
        self.order_executor.db = self.db_paper  # default to paper
        self.order_executor.price_feed = self.price_feed  # for live price subscriptions

        # Register price feed callback to update position LTPs
        def _on_price_update(token, price_data):
            for pos in self.position_manager.positions.values():
                if pos.symbol_token == token:
                    pos.update_ltp(price_data.get("ltp", pos.current_ltp))
        self.price_feed.callbacks.append(_on_price_update)

        # Signal engine
        self.signal_manager = SignalManager(
            settings=self.settings,
            angel_client=self.angel_client,
            position_manager=self.position_manager,
            order_executor=self.order_executor,
            option_analyzer=self.option_analyzer,
            database=self.db_paper,
            data_dir=data_dir,
        )

        # Trading mode
        self.is_paper = True

        # Licensing
        self.license_client = None
        self.license_refresh_token = None

    # -- helpers --

    @property
    def active_db(self) -> Database:
        return self.db_paper if self.is_paper else self.db_live

    def switch_mode(self, paper: bool):
        """Switch between paper and live trading."""
        self.is_paper = paper
        self.order_executor.set_mode(paper)
        db = self.db_paper if paper else self.db_live
        self.order_executor.db = db
        self.signal_manager.db = db
        # Reset daily counters and clear demo data when switching modes
        self.position_manager.reset_daily()
        self.signal_manager.pending_signals.clear()
        self.signal_manager.latest_data.clear()
        self.signal_manager._demo_indicators = None


# ---------------------------------------------------------------------------
# WebSocket connection manager
# ---------------------------------------------------------------------------

class ConnectionManager:
    """Manages active WebSocket clients and broadcasts updates."""

    def __init__(self):
        self.active_connections: set[WebSocket] = set()
        self._broadcast_task: Optional[asyncio.Task] = None

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active_connections.add(ws)
        logger.info(f"WebSocket client connected ({len(self.active_connections)} total)")

    def disconnect(self, ws: WebSocket):
        self.active_connections.discard(ws)
        logger.info(f"WebSocket client disconnected ({len(self.active_connections)} total)")

    async def broadcast(self, data: dict):
        """Send a JSON message to every connected client."""
        if not self.active_connections:
            return
        try:
            payload = json.dumps(data, default=str)
        except Exception as e:
            logger.warning(f"Broadcast JSON encode error: {e}")
            return
        stale: list[WebSocket] = []
        for ws in self.active_connections:
            try:
                await ws.send_text(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.active_connections.discard(ws)

    def start_broadcast_loop(self, state: "AppState"):
        """Launch a periodic broadcast task."""
        if self._broadcast_task is None or self._broadcast_task.done():
            self._broadcast_task = asyncio.create_task(self._loop(state))

    async def _loop(self, state: "AppState"):
        """Broadcast positions / prices / signals / status every second."""
        while True:
            try:
                if self.active_connections:
                    data = _build_ws_payload(state)
                    await self.broadcast(data)
                await asyncio.sleep(1)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Broadcast loop error: {e}")
                await asyncio.sleep(2)


def _build_demo_df(base_price: float):
    """Build a small demo DataFrame for ticker display."""
    import pandas as pd
    import random
    now = datetime.now()
    rows = []
    price = base_price * 0.998  # Start slightly lower
    for i in range(20):
        o = round(price + random.uniform(-20, 20), 2)
        h = round(o + random.uniform(5, 40), 2)
        l = round(o - random.uniform(5, 40), 2)
        c = round(o + random.uniform(-15, 25), 2)
        v = random.randint(50000, 200000)
        rows.append({"datetime": now - timedelta(minutes=(20 - i) * 5), "open": o, "high": h, "low": l, "close": c, "volume": v})
        price = c
    # Last bar is the base price
    rows[-1]["close"] = base_price
    df = pd.DataFrame(rows)
    return df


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


def _build_ws_payload(state: AppState) -> dict:
    """Build the periodic WebSocket payload."""
    # Simulate demo price movement for paper positions
    if state.is_paper and state.position_manager.open_count > 0:
        _update_paper_prices_from_feed(state)

    # Resolve account name and funds
    account_name = "--"
    funds_balance = 0
    active = state.accounts.get_active_account()
    if state.is_paper:
        account_name = "Paper Trading"
        funds_balance = state.order_executor.paper_balance - state.order_executor.paper_used_margin
    elif active and state.angel_client.is_connected:
        account_name = active.get("name", active.get("client_id", "--"))
        funds = state.angel_client.get_funds()
        funds_balance = funds.get("available_margin", 0)

    return {
        "type": "update",
        "timestamp": datetime.now().isoformat(),
        "algo_state": state.signal_manager.state,
        "is_paper": state.is_paper,
        "connected": state.angel_client.is_connected,
        "account_name": account_name,
        "funds_balance": funds_balance,
        "positions": state.position_manager.get_all_positions(),
        "day_summary": state.position_manager.get_day_summary(),
        "pending_signals": state.signal_manager.get_pending_signals(),
        "prices": state.price_feed.prices,
        "tickers": state.signal_manager.get_index_tickers(),
        "sentiment": state.signal_manager.get_market_sentiment(),
        "indicators": getattr(state.signal_manager, '_demo_indicators', None),
        "settings": {
            "auto_execute": state.settings.get_setting("auto_execute", False),
            "mode": state.settings.get_setting("mode", "Swing"),
            "default_lots": state.settings.get_setting("default_lots", 1),
            "risk_unit": state.settings.get_setting("risk_unit", 1.0),
            "reward_unit": state.settings.get_setting("reward_unit", 2.0),
            "max_daily_loss": state.settings.get_setting("max_daily_loss", 10000),
            "max_loss_per_trade": state.settings.get_setting("max_loss_per_trade", 5000),
            "max_open_positions": state.settings.get_setting("max_open_positions", 10),
            "auto_exit_at_close": state.settings.get_setting("auto_exit_at_close", False),
        },
    }


# ---------------------------------------------------------------------------
# Pydantic request models
# ---------------------------------------------------------------------------

class AccountCreate(BaseModel):
    name: str
    client_id: str
    pin: str
    totp_key: str
    api_key: str = ""
    default_lots: int = 1
    broker_type: str = "angel"


class IndexCreate(BaseModel):
    symbol: str
    exchange: str = "NSE"
    name: str = ""
    enabled: bool = True
    trade_enabled: bool = False
    lot_size: int = 25
    lots: int = 1
    timeframe: str = "5"
    expiry_preference: str = "weekly"


class IndexUpdate(BaseModel):
    exchange: Optional[str] = None
    name: Optional[str] = None
    enabled: Optional[bool] = None
    trade_enabled: Optional[bool] = None
    lot_size: Optional[int] = None
    lots: Optional[int] = None
    timeframe: Optional[str] = None
    expiry_preference: Optional[str] = None


class ModeSwitch(BaseModel):
    confirmation: bool = False


# ---------------------------------------------------------------------------
# Factory — create the FastAPI app
# ---------------------------------------------------------------------------

def create_app(state: AppState = None) -> FastAPI:
    """Build and return the FastAPI application."""

    app = FastAPI(title="BS Algo Trader", version="1.0.0")

    # -- Auth redirect middleware ------------------------------------------

    class AuthRedirectMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            from bs_algo.licensing.license_gate import license_gate
            path = request.url.path

            # Skip auth check for these paths
            skip_paths = ["/activation", "/api/auth/", "/static/", "/ws", "/favicon.ico"]
            if any(path.startswith(p) for p in skip_paths):
                return await call_next(request)

            if not license_gate.logged_in:
                # API endpoints return 401
                if path.startswith("/api/"):
                    return JSONResponse({"detail": "Not authenticated"}, status_code=401)
                # Page routes redirect to activation
                return StarletteRedirect(url="/activation", status_code=302)

            return await call_next(request)

    app.add_middleware(AuthRedirectMiddleware)

    # Shared state
    if state is None:
        state = AppState()
    app.state.app = state

    ws_manager = ConnectionManager()
    app.state.ws = ws_manager

    # -- Static files & templates ----------------------------------------

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

    # -- Startup / shutdown ----------------------------------------------

    @app.on_event("startup")
    async def _startup():
        ws_manager.start_broadcast_loop(state)

        # Wire signal_manager notifications → WebSocket so toasts/alerts reach the UI
        def _on_signal_notify(data: dict):
            asyncio.create_task(ws_manager.broadcast(data))
        state.signal_manager.callbacks.append(_on_signal_notify)

        # Auto-start the signal engine on boot when auto_start=True.
        # Paper mode can start immediately (no broker connection required).
        # Live mode requires the user to connect AngelOne first — handled in the UI.
        if state.settings.get_setting("auto_start", False) and state.is_paper:
            asyncio.create_task(_auto_start_engine())

    async def _auto_start_engine():
        """Deferred auto-start: small delay lets FastAPI finish initializing."""
        await asyncio.sleep(2)
        try:
            if state.signal_manager.state != AlgoState.RUNNING:
                await state.signal_manager.start()
                logger.info("Signal engine auto-started (auto_start=True, paper mode)")
        except Exception as e:
            logger.error(f"Auto-start failed: {e}", exc_info=True)

    @app.on_event("shutdown")
    async def _shutdown():
        if ws_manager._broadcast_task and not ws_manager._broadcast_task.done():
            ws_manager._broadcast_task.cancel()
        state.price_feed.stop()
        state.db_live.close()
        state.db_paper.close()

    # ===================================================================
    # WebSocket
    # ===================================================================

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        await ws_manager.connect(ws)
        try:
            while True:
                # Keep connection alive; optionally receive client messages
                data = await ws.receive_text()
                # Client can send commands via WS (future use)
                try:
                    msg = json.loads(data)
                    logger.debug(f"WS message from client: {msg}")
                except json.JSONDecodeError:
                    pass
        except WebSocketDisconnect:
            ws_manager.disconnect(ws)
        except Exception:
            ws_manager.disconnect(ws)

    # ===================================================================
    # Auth / Activation routes
    # ===================================================================

    @app.get("/activation", response_class=HTMLResponse)
    async def activation_page(request: Request):
        return templates.TemplateResponse(request=request, name="activation.html")

    @app.post("/api/auth/register")
    async def api_auth_register(request: Request):
        """Register a new user account."""
        from bs_algo.licensing.license_client import LicenseClient
        from bs_algo.licensing.device_fingerprint import get_fingerprint, get_device_name
        from bs_algo.licensing.license_gate import license_gate
        from bs_algo.licensing import license_cache
        try:
            body = await request.json()
            client = LicenseClient()
            result = client.register(body["name"], body["email"], body["password"])
            if not result["ok"]:
                return {"ok": False, "message": result["message"]}

            # Register device
            fp = get_fingerprint()
            dev_result = client.register_device(fp, get_device_name())

            # Get profile and update gate
            profile = client.get_user_profile()
            if profile:
                license_gate.update(profile)
                license_cache.save_cache(profile)

            # Store credentials in app state
            state.license_client = client
            state.license_refresh_token = client.refresh_token

            return {"ok": True, "message": "Account created!", "plan": license_gate.get_plan_display()}
        except Exception as e:
            logger.error(f"Register error: {e}", exc_info=True)
            return {"ok": False, "message": str(e)}

    @app.post("/api/auth/login")
    async def api_auth_login(request: Request):
        """Login with email and password."""
        from bs_algo.licensing.license_client import LicenseClient
        from bs_algo.licensing.device_fingerprint import get_fingerprint, get_device_name
        from bs_algo.licensing.license_gate import license_gate
        from bs_algo.licensing import license_cache
        try:
            body = await request.json()
            client = LicenseClient()
            result = client.login(body["email"], body["password"])
            if not result["ok"]:
                return {"ok": False, "message": result["message"]}

            # Register device
            fp = get_fingerprint()
            dev_result = client.register_device(fp, get_device_name())
            if not dev_result["ok"]:
                return {"ok": False, "message": dev_result["message"]}

            # Get profile and update gate
            profile = client.get_user_profile()
            if profile:
                license_gate.update(profile)
                license_cache.save_cache(profile)
                client.update_last_login()

            # Store credentials in app state
            state.license_client = client
            state.license_refresh_token = client.refresh_token

            return {"ok": True, "message": "Login successful!", "plan": license_gate.get_plan_display()}
        except Exception as e:
            logger.error(f"Login error: {e}", exc_info=True)
            return {"ok": False, "message": str(e)}

    @app.post("/api/auth/logout")
    async def api_auth_logout():
        """Logout -- clear local credentials."""
        from bs_algo.licensing.license_gate import license_gate
        from bs_algo.licensing import license_cache
        license_gate.reset()
        license_cache.clear_cache()
        state.license_client = None
        state.license_refresh_token = None
        return {"ok": True}

    @app.get("/api/auth/status")
    async def api_auth_status():
        """Return current license status — instant, no network calls."""
        from bs_algo.licensing.license_gate import license_gate
        return {
            "logged_in": license_gate.logged_in,
            "plan": license_gate.get_plan_display(),
            "email": license_gate.email,
            "role": license_gate.role,
            "read_only": license_gate.is_read_only(),
            "live_trading": license_gate.is_live_trading_allowed(),
            "indices": license_gate.get_allowed_indices(),
        }

    @app.post("/api/auth/activate")
    async def api_auth_activate(request: Request):
        """Activate with license key — login using license key as password."""
        from bs_algo.licensing.license_client import LicenseClient
        from bs_algo.licensing.device_fingerprint import get_fingerprint, get_device_name
        from bs_algo.licensing.license_gate import license_gate
        from bs_algo.licensing import license_cache
        try:
            body = await request.json()
            email = body.get("email", "").strip()
            license_key = body.get("license_key", "").strip()
            if not email or not license_key:
                return {"ok": False, "message": "Email and license key are required."}

            # Attempt login using license key as password
            client = LicenseClient()
            result = client.login(email, license_key)
            if not result["ok"]:
                return {"ok": False, "message": "Invalid email or license key."}

            # Register device
            fp = get_fingerprint()
            dev_result = client.register_device(fp, get_device_name())
            if not dev_result["ok"]:
                return {"ok": False, "message": dev_result["message"]}

            # Get profile and update gate
            profile = client.get_user_profile()
            if profile:
                license_gate.update(profile)
                license_cache.save_cache(profile)
                client.update_last_login()

            state.license_client = client
            state.license_refresh_token = client.refresh_token

            return {"ok": True, "message": "Activated!", "plan": license_gate.get_plan_display()}
        except Exception as e:
            logger.error(f"Activate error: {e}", exc_info=True)
            return {"ok": False, "message": str(e)}

    # ===================================================================
    # Page routes (HTML)
    @app.post("/api/auth/refresh")
    async def api_auth_refresh():
        """Explicitly refresh plan from Firestore (call after plan changes)."""
        from bs_algo.licensing.license_gate import license_gate
        from bs_algo.licensing import license_cache
        if state.license_client and state.license_client.id_token:
            try:
                profile = state.license_client.get_user_profile()
                if profile:
                    license_gate.update(profile)
                    license_cache.save_cache(profile)
                    return {"ok": True, "plan": license_gate.get_plan_display()}
            except Exception as e:
                return {"ok": False, "message": str(e)}
        return {"ok": False, "message": "Not logged in"}

    # ===================================================================

    @app.get("/", response_class=HTMLResponse)
    async def page_dashboard(request: Request):
        return templates.TemplateResponse(request=request, name="dashboard.html")

    @app.get("/orders", response_class=HTMLResponse)
    async def page_orders(request: Request):
        return templates.TemplateResponse(request=request, name="orders_combined.html")

    @app.get("/settings", response_class=HTMLResponse)
    async def page_settings(request: Request):
        return templates.TemplateResponse(request=request, name="settings.html")

    @app.get("/accounts", response_class=HTMLResponse)
    async def page_accounts(request: Request):
        return templates.TemplateResponse(request=request, name="accounts.html")

    @app.get("/execution", response_class=HTMLResponse)
    async def page_execution(request: Request):
        return templates.TemplateResponse(request=request, name="execution.html")

    @app.get("/indices", response_class=HTMLResponse)
    async def page_indices(request: Request):
        return templates.TemplateResponse(request=request, name="indices.html")

    @app.get("/performance", response_class=HTMLResponse)
    async def page_performance(request: Request):
        return StarletteRedirect("/orders?tab=performance")

    @app.get("/notifications", response_class=HTMLResponse)
    async def page_notifications(request: Request):
        return templates.TemplateResponse(request=request, name="notifications.html")

    @app.get("/pricing", response_class=HTMLResponse)
    async def pricing_page(request: Request):
        return templates.TemplateResponse(request=request, name="pricing.html")

    # ===================================================================
    # API — Status
    # ===================================================================

    @app.get("/api/status")
    async def api_status():
        try:
            # Resolve account name and funds
            account_name = "--"
            funds_balance = 0
            active = state.accounts.get_active_account()
            if state.is_paper:
                account_name = "Paper Trading"
                funds_balance = state.order_executor.paper_balance - state.order_executor.paper_used_margin
            elif active and state.angel_client.is_connected:
                account_name = active.get("name", active.get("client_id", "--"))
                funds = state.angel_client.get_funds()
                funds_balance = funds.get("available_margin", 0)

            return {
                "algo_state": state.signal_manager.state,
                "is_paper": state.is_paper,
                "connected": state.angel_client.is_connected,
                "account_name": account_name,
                "funds_balance": funds_balance,
                "account": state.accounts.active_account_id,
                "day_summary": state.position_manager.get_day_summary(),
                "sentiment": state.signal_manager.get_market_sentiment(),
                "timestamp": datetime.now().isoformat(),
            }
        except Exception as e:
            logger.error(f"/api/status error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Positions
    # ===================================================================

    @app.get("/api/positions")
    async def api_positions():
        try:
            return {"positions": state.position_manager.get_all_positions()}
        except Exception as e:
            logger.error(f"/api/positions error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Signals
    # ===================================================================

    @app.get("/api/signals")
    async def api_signals():
        try:
            return {"signals": state.signal_manager.pending_signals}
        except Exception as e:
            logger.error(f"/api/signals error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/signals/clear")
    async def api_signals_clear():
        """Clear all pending signals."""
        try:
            count = len(state.signal_manager.pending_signals)
            state.signal_manager.pending_signals.clear()
            return {"ok": True, "message": f"Cleared {count} pending signals"}
        except Exception as e:
            logger.error(f"/api/signals/clear error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Signal History (all signals from DB)
    # ===================================================================

    @app.get("/api/signals/history")
    async def api_signals_history(
        date_from: str = Query(None, alias="from"),
        date_to: str = Query(None, alias="to"),
        index: str = Query(None),
        direction: str = Query(None),
        signal_path: str = Query(None, alias="path"),
        status: str = Query(None),
        limit: int = Query(25),
        offset: int = Query(0),
    ):
        try:
            signals = state.active_db.get_signals(
                date_from=date_from,
                date_to=date_to,
                index_name=index,
                direction=direction,
                signal_path=signal_path,
                status=status,
                limit=limit,
                offset=offset,
            )
            total = state.active_db.get_signals_count(
                date_from=date_from,
                date_to=date_to,
                index_name=index,
                direction=direction,
                signal_path=signal_path,
                status=status,
            )
            return {"signals": signals, "total": total}
        except Exception as e:
            logger.error(f"/api/signals/history error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/signals/history/export")
    async def api_signals_history_export(
        date_from: str = Query(None, alias="from"),
        date_to: str = Query(None, alias="to"),
        index: str = Query(None),
        direction: str = Query(None),
        signal_path: str = Query(None, alias="path"),
        status: str = Query(None),
    ):
        try:
            signals = state.active_db.get_signals(
                date_from=date_from,
                date_to=date_to,
                index_name=index,
                direction=direction,
                signal_path=signal_path,
                status=status,
                limit=10000,
                offset=0,
            )
            if not signals:
                return StreamingResponse(
                    iter(["No signals found"]),
                    media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=signals.csv"},
                )

            # Exclude indicator_snapshot blob from CSV
            export_fields = [k for k in signals[0].keys() if k != "indicator_snapshot"]
            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=export_fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(signals)
            output.seek(0)

            filename = f"signals_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            return StreamingResponse(
                iter([output.getvalue()]),
                media_type="text/csv",
                headers={"Content-Disposition": f"attachment; filename={filename}"},
            )
        except Exception as e:
            logger.error(f"/api/signals/history/export error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/signal-history", response_class=HTMLResponse)
    async def signal_history_page(request: Request):
        return StarletteRedirect("/orders?tab=signals")

    # ===================================================================
    # Backtest
    # ===================================================================

    @app.get("/backtest", response_class=HTMLResponse)
    async def page_backtest(request: Request):
        return templates.TemplateResponse(request=request, name="backtest.html")

    @app.post("/api/backtest")
    async def api_backtest(request: Request):
        """Run backtest on historical data."""
        try:
            body = await request.json()
            yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
            date_from = body.get("date_from", body.get("date", yesterday))
            date_to = body.get("date_to", None)
            indices = body.get("indices", ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"])
            rr = float(body.get("rr", 2.0))
            mode = body.get("mode", state.settings.get_setting("mode", "Swing"))
            tf = int(body.get("timeframe", 1))
            bt_lots = int(body.get("lots", 1))
            max_loss_pct = float(body.get("max_loss_per_trade_pct", 0))

            if not state.angel_client.is_connected:
                raise HTTPException(status_code=400, detail="AngelOne not connected")

            settings = {**state.settings.settings, "mode": mode,
                        "max_loss_per_trade_pct": max_loss_pct}

            from bs_algo.engine.backtester import run_backtest
            result = await asyncio.get_event_loop().run_in_executor(
                None, run_backtest, state.angel_client, settings, indices,
                date_from, rr, tf, date_to, bt_lots
            )
            return result
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/backtest error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Demo Mode (simulate signals for testing)
    # ===================================================================

    @app.post("/api/demo/signal")
    async def api_demo_signal():
        """Inject a realistic demo signal for visual testing."""
        # if not state.signal_manager.settings.get_setting("debug_mode", False):
        #     raise HTTPException(status_code=404, detail="Not Found")
        import random
        import uuid as _uuid
        try:
            indices = ["NIFTY", "BANKNIFTY"]
            index = random.choice(indices)
            direction = random.choice(["BUY", "SELL"])

            # Realistic prices
            base_prices = {"NIFTY": 23500, "BANKNIFTY": 49800}
            base = base_prices.get(index, 23500)
            lot_sizes = {"NIFTY": 25, "BANKNIFTY": 15}

            index_price = round(base + random.uniform(-200, 200), 2)
            lot_size = lot_sizes.get(index, 25)
            rr = 1.7

            # Realistic ATM option price (typically 150-400 for Nifty, 200-500 for BankNifty)
            option_price = round(random.uniform(150, 350) if index == "NIFTY" else random.uniform(200, 450), 2)

            # Calculate SL/TP in OPTION price terms
            max_loss = state.settings.get_setting("max_loss_per_trade", 5000)
            max_sl_distance = (max_loss * 0.8) / lot_size
            sl_distance = round(min(max_sl_distance, option_price * 0.12), 2)

            if direction == "BUY":
                sl_price = round(option_price - sl_distance, 2)
                tp_price = round(option_price + sl_distance * rr, 2)
            else:
                sl_price = round(option_price + sl_distance, 2)
                tp_price = round(option_price - sl_distance * rr, 2)

            entry = option_price

            paths = [
                "UT Bot + BOS + RSI Oversold + EMA Stack",
                "CHOCH + Volume Spike + MACD Cross + FVG",
                "Liquidity Sweep + OB Retest + ADX Strong + EMA Align",
                "UT Bot + RSI Divergence + Structure Break + Volume",
            ]
            confluence = round(random.uniform(62, 92), 1)
            factors = random.randint(3, 6)

            signal = {
                "signal_id": str(_uuid.uuid4()),
                "index_name": index,
                "direction": direction,
                "entry_price": entry,
                "sl_price": sl_price,
                "tp_price": tp_price,
                "rr": round(rr, 2),
                "momentum": round(random.uniform(0.5, 2.0), 2),
                "confluence_score": confluence,
                "factor_count": factors,
                "signal_path": random.choice(paths),
                "timestamp": datetime.now().isoformat(),
                "lots": 1,
                "lot_size": lot_sizes.get(index, 25),
            }

            state.signal_manager.pending_signals.append(signal)

            # Also inject demo indicator data
            indicator_data = {
                "trend": {"bias": "Bullish" if direction == "BUY" else "Bearish", "label": "BULL" if direction == "BUY" else "BEAR"},
                "ut_bot": {"bias": "Bullish" if direction == "BUY" else "Bearish", "label": "BUY" if direction == "BUY" else "SELL"},
                "rsi": {"bias": "Bullish" if random.random() > 0.4 else "Neutral", "label": str(round(random.uniform(35, 68), 1))},
                "macd": {"bias": "Bullish" if direction == "BUY" else "Bearish", "label": "BULL CROSS" if direction == "BUY" else "BEAR CROSS"},
                "ema_stack": {"bias": "Bullish" if direction == "BUY" else "Bearish", "label": "ALIGNED" if random.random() > 0.3 else "MIXED"},
                "adx": {"bias": "Bullish" if random.random() > 0.3 else "Neutral", "label": str(round(random.uniform(22, 45), 1))},
                "volume": {"bias": "Bullish" if random.random() > 0.4 else "Neutral", "label": "SPIKE" if random.random() > 0.5 else "NORMAL"},
                "structure": {"bias": "Bullish" if direction == "BUY" else "Bearish", "label": "BOS UP" if direction == "BUY" else "BOS DOWN"},
            }

            # Inject demo tickers
            state.signal_manager.latest_data["NIFTY"] = {
                "indicators": {
                    "fast_ema": [23480], "mid_ema": [23420], "ema50": [23350],
                    "ema200": [23100], "close": [23500],
                },
                "df": _build_demo_df(23500),
                "timestamp": datetime.now().isoformat(),
            }
            state.signal_manager.latest_data["BANKNIFTY"] = {
                "indicators": {
                    "fast_ema": [49900], "mid_ema": [49700], "ema50": [49500],
                    "ema200": [49000], "close": [49800],
                },
                "df": _build_demo_df(49800),
                "timestamp": datetime.now().isoformat(),
            }

            # Store indicator data for next WS broadcast cycle
            state.signal_manager._demo_indicators = indicator_data

            return {
                "ok": True,
                "message": f"Demo {direction} signal injected for {index}",
                "signal": signal,
            }
        except Exception as e:
            logger.error(f"/api/demo/signal error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/demo/execute/{signal_id}")
    async def api_demo_execute(signal_id: str):
        """Execute a demo signal as a paper trade (simulates fill)."""
        # if not state.signal_manager.settings.get_setting("debug_mode", False):
        #     raise HTTPException(status_code=404, detail="Not Found")
        try:
            pending = state.signal_manager.pending_signals
            signal = None
            for i, s in enumerate(pending):
                if s.get("signal_id") == signal_id:
                    signal = pending.pop(i)
                    break
            if signal is None:
                raise HTTPException(status_code=404, detail="Signal not found (may have expired)")

            option_type = "CE" if signal["direction"] == "BUY" else "PE"
            step = 100 if "BANK" in signal["index_name"] else 50
            raw_entry = signal["entry_price"]
            strike_price = round(raw_entry / step) * step
            option_ltp = round(raw_entry * 0.01, 2)  # ~1% of index
            delta = 0.50

            strike_data = {
                "strike_price": strike_price,
                "option_type": option_type,
                "ltp": option_ltp,
                "symbol": f"{signal['index_name']}{strike_price}{option_type}",
                "token": "0",
                "delta": delta if option_type == "CE" else -delta,
                "theta": -5.0,
            }

            # Convert SL/TP from index space to option space
            # Position tracks LTP in option space (strike_data["ltp"]),
            # but signal SL/TP are in index space (e.g. 23400).
            raw_sl = float(signal["sl_price"])
            raw_tp = float(signal["tp_price"])
            if raw_entry > 1000:
                # Index-space prices → convert to option-space
                if signal["direction"] == "BUY":
                    exec_sl = max(0.50, round(option_ltp - (raw_entry - raw_sl) * delta, 2))
                    exec_tp = max(0.50, round(option_ltp + (raw_tp - raw_entry) * delta, 2))
                else:
                    exec_sl = max(0.50, round(option_ltp - (raw_sl - raw_entry) * delta, 2))
                    exec_tp = max(0.50, round(option_ltp + (raw_entry - raw_tp) * delta, 2))
            else:
                exec_sl = max(0.50, raw_sl)
                exec_tp = max(0.50, raw_tp)

            position = state.order_executor.execute_signal(
                index_name=signal["index_name"],
                direction=signal["direction"],
                strike_data=strike_data,
                entry_price=signal["entry_price"],
                sl_price=exec_sl,
                tp_price=exec_tp,
                lots=signal["lots"],
                lot_size=signal["lot_size"],
                signal_path=signal["signal_path"],
                confluence_score=signal["confluence_score"],
                factor_count=signal["factor_count"],
            )

            if position:
                return {"ok": True, "message": f"Demo trade executed: {signal['direction']} {signal['index_name']}", "trade_id": position.trade_id}
            return {"ok": False, "message": "Trade rejected (check funds/limits)"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/demo/execute error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/debug/force_position")
    async def api_debug_force_position():
        """DEV ONLY: directly inject a paper position to verify rendering works."""
        # if not state.signal_manager.settings.get_setting("debug_mode", False):
        #     raise HTTPException(status_code=404, detail="Not Found")
        try:
            from bs_algo.trading.position_manager import Position
            import time as _t
            trade_id = int(_t.time())
            pos = Position(
                trade_id=trade_id,
                index_name="NIFTY",
                strike="22200 PE",
                option_type="PE",
                direction="SELL",
                entry_price=210.0,
                sl_price=250.0,
                tp_price=140.0,
                quantity=25,
                symbol_token="0",
                trading_symbol="NIFTY22200PE",
                signal_path="ICT Confluence",
                confluence_score=65.0,
                factor_count=5,
                delta=-0.5,
                theta=-5.0,
                is_paper=True,
            )
            state.position_manager.add_position(pos)
            return {"ok": True, "trade_id": trade_id, "positions": len(state.position_manager.positions)}
        except Exception as e:
            logger.error(f"/api/debug/force_position error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/demo/clear")
    async def api_demo_clear():
        """Clear all demo data — signals, positions, indicators."""
        # if not state.signal_manager.settings.get_setting("debug_mode", False):
        #     raise HTTPException(status_code=404, detail="Not Found")
        try:
            state.signal_manager.pending_signals.clear()
            # Exit all demo positions
            trade_ids = list(state.position_manager.positions.keys())
            for tid in trade_ids:
                state.order_executor.exit_position(tid, "demo_clear")
            state.position_manager.reset_daily()
            state.signal_manager.latest_data.clear()
            return {"ok": True, "message": "Demo data cleared"}
        except Exception as e:
            logger.error(f"/api/demo/clear error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/reset-session")
    async def api_reset_session():
        """Reset daily data — clear signals, reset P&L counters. Use when starting fresh mid-day."""
        try:
            state.signal_manager.pending_signals.clear()
            state.position_manager.reset_daily()
            return {"ok": True, "message": "Session reset. Signals cleared, daily P&L reset."}
        except Exception as e:
            logger.error(f"/api/reset-session error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/signal/confirm/{signal_id}")
    async def api_signal_confirm(signal_id: str):
        try:
            ok = await state.signal_manager.confirm_signal(signal_id)
            if not ok:
                return {"ok": False, "message": "Trade execution failed — check logs for details"}
            return {"ok": True, "message": "Trade executed successfully"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/signal/confirm error: {e}", exc_info=True)
            return {"ok": False, "message": str(e)}

    @app.post("/api/signal/skip/{signal_id}")
    async def api_signal_skip(signal_id: str):
        try:
            await state.signal_manager.skip_signal(signal_id)
            return {"ok": True, "message": "Signal skipped"}
        except Exception as e:
            logger.error(f"/api/signal/skip error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Position actions
    # ===================================================================

    @app.post("/api/position/exit/{trade_id}")
    async def api_position_exit(trade_id: int):
        try:
            pos = state.position_manager.get_position(trade_id)
            if not pos:
                raise HTTPException(status_code=404, detail="Position not found")
            pnl = state.order_executor.exit_position(trade_id, "manual_exit")
            return {"ok": True, "trade_id": trade_id, "pnl": round(pnl, 2)}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/position/exit error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/position/trail_sl/{trade_id}")
    async def api_position_trail_sl(trade_id: int):
        try:
            pos = state.position_manager.get_position(trade_id)
            if not pos:
                raise HTTPException(status_code=404, detail="Position not found")
            data = state.signal_manager.latest_data.get(pos.index_name, {})
            if data and "indicators" in data:
                atr_val = data["indicators"].get("atr_val", 0)
                if hasattr(atr_val, '__len__'):
                    atr_val = float(atr_val[-1]) if len(atr_val) > 0 else 0
                multiplier = state.settings.get_setting("atr_multi", 2.5)
                if atr_val > 0:
                    if pos.direction == "BUY":
                        new_sl = pos.current_ltp - atr_val * multiplier
                    else:
                        new_sl = pos.current_ltp + atr_val * multiplier
                    state.order_executor.update_trailing_sl(trade_id, new_sl)
                    return {"ok": True, "new_sl": round(new_sl, 2)}
            return {"ok": False, "message": "No ATR data available for trailing SL"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/position/trail_sl error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/position/exit-all")
    async def api_position_exit_all():
        try:
            total_pnl = state.order_executor.exit_all_positions("manual_exit_all")
            return {"ok": True, "total_pnl": round(total_pnl, 2)}
        except Exception as e:
            logger.error(f"/api/position/exit-all error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Orders (trade history)
    # ===================================================================

    @app.get("/api/orders")
    async def api_orders(
        paper: bool = Query(None),
        mode: str = Query(None),
        date_from: str = Query(None, alias="from"),
        date_to: str = Query(None, alias="to"),
        index: str = Query(None),
        direction: str = Query(None),
        pnl_filter: str = Query(None),
        limit: int = Query(100),
        offset: int = Query(0),
    ):
        try:
            # Resolve paper mode from either 'paper' bool or 'mode' string
            if mode == "live":
                use_paper = False
            elif mode == "paper":
                use_paper = True
            elif paper is not None:
                use_paper = paper
            else:
                use_paper = state.is_paper

            trades = state.active_db.get_trades(
                paper=use_paper,
                date_from=date_from,
                date_to=date_to,
                index_name=index,
                direction=direction,
                profit_only=True if pnl_filter == "profit" else (False if pnl_filter == "loss" else None),
                limit=limit,
                offset=offset,
            )
            return {"trades": trades, "is_paper": use_paper, "total": len(trades)}
        except Exception as e:
            logger.error(f"/api/orders error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/orders/export")
    async def api_orders_export(
        paper: bool = Query(None),
        date_from: str = Query(None, alias="from"),
        date_to: str = Query(None, alias="to"),
        index: str = Query(None),
    ):
        try:
            use_paper = paper if paper is not None else state.is_paper
            trades = state.active_db.get_trades(
                paper=use_paper,
                date_from=date_from,
                date_to=date_to,
                index_name=index,
                limit=10000,
            )
            if not trades:
                return StreamingResponse(
                    iter(["No trades found"]),
                    media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=trades.csv"},
                )

            output = io.StringIO()
            writer = csv.DictWriter(output, fieldnames=trades[0].keys())
            writer.writeheader()
            writer.writerows(trades)
            output.seek(0)

            mode_label = "paper" if use_paper else "live"
            filename = f"trades_{mode_label}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            return StreamingResponse(
                iter([output.getvalue()]),
                media_type="text/csv",
                headers={"Content-Disposition": f"attachment; filename={filename}"},
            )
        except Exception as e:
            logger.error(f"/api/orders/export error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Settings
    # ===================================================================

    @app.get("/api/settings")
    async def api_settings_get():
        try:
            return {
                "settings": state.settings.settings,
                "presets": list(state.settings.presets.keys()),
            }
        except Exception as e:
            logger.error(f"/api/settings GET error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/settings")
    async def api_settings_update(request: Request):
        try:
            body = await request.json()
            # Log changes
            for key, new_val in body.items():
                old_val = state.settings.settings.get(key)
                if old_val != new_val:
                    state.active_db.log_setting_change(key, old_val, new_val)
            state.settings.update_settings_bulk(body)
            # Reload engines with new settings
            state.signal_manager.reload_settings()
            return {"ok": True, "settings": state.settings.settings}
        except Exception as e:
            logger.error(f"/api/settings POST error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/settings/defaults")
    async def api_settings_defaults():
        """Return default settings for reset."""
        from bs_algo.config.settings_manager import DEFAULT_SETTINGS
        return DEFAULT_SETTINGS

    @app.get("/api/settings/presets")
    async def api_presets_list():
        try:
            return {"presets": list(state.settings.presets.keys())}
        except Exception as e:
            logger.error(f"/api/settings/presets error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/settings/presets/{name}")
    async def api_preset_save(name: str):
        try:
            state.settings.save_preset(name)
            return {"ok": True, "message": f"Preset '{name}' saved"}
        except Exception as e:
            logger.error(f"/api/settings/presets save error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/settings/presets/{name}")
    async def api_preset_load(name: str):
        try:
            ok = state.settings.load_preset(name)
            if not ok:
                raise HTTPException(status_code=404, detail=f"Preset '{name}' not found")
            state.signal_manager.reload_settings()
            return {"ok": True, "settings": state.settings.settings}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/settings/presets load error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.delete("/api/settings/presets/{name}")
    async def api_preset_delete(name: str):
        try:
            ok = state.settings.delete_preset(name)
            if not ok:
                raise HTTPException(status_code=404, detail=f"Preset '{name}' not found")
            return {"ok": True, "message": f"Preset '{name}' deleted"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/settings/presets delete error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Accounts
    # ===================================================================

    @app.get("/api/accounts")
    async def api_accounts_list():
        try:
            accounts = state.accounts.list_accounts()
            # Enrich with connection status and funds
            funds = state.angel_client.get_funds() if state.angel_client.is_connected else {"available_margin": 0, "used_margin": 0, "total_balance": 0}
            for acc in accounts:
                acc["is_connected"] = state.angel_client.is_connected and acc["id"] == state.accounts.active_account_id
                if acc["is_connected"]:
                    acc.update(funds)
                else:
                    acc["available_margin"] = 0
                    acc["used_margin"] = 0
                    acc["total_balance"] = 0
            return {"accounts": accounts}
        except Exception as e:
            logger.error(f"/api/accounts error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/accounts")
    async def api_accounts_add(account: AccountCreate):
        try:
            account_id = state.accounts.add_account(
                name=account.name,
                client_id=account.client_id,
                pin=account.pin,
                totp_key=account.totp_key,
                api_key=account.api_key,
                default_lots=account.default_lots,
                broker_type=account.broker_type,
            )
            return {"ok": True, "account_id": account_id}
        except Exception as e:
            logger.error(f"/api/accounts POST error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.delete("/api/accounts/{account_id}")
    async def api_accounts_remove(account_id: str):
        try:
            ok = state.accounts.remove_account(account_id)
            if not ok:
                raise HTTPException(status_code=404, detail="Account not found")
            return {"ok": True, "message": f"Account '{account_id}' removed"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/accounts DELETE error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/accounts/{account_id}/activate")
    async def api_accounts_activate(account_id: str):
        try:
            ok = state.accounts.set_active_account(account_id)
            if not ok:
                raise HTTPException(status_code=404, detail="Account not found")

            # Update the broker client in case broker_type changed
            from bs_algo.broker.factory import get_broker_client
            act = state.accounts.get_active_account()
            btype = act.get("broker_type", "angel") if act else "angel"
            state.angel_client = get_broker_client(btype)
            state.order_executor.client = state.angel_client
            state.signal_manager.client = state.angel_client

            return {"ok": True, "active_account": account_id}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/accounts activate error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/accounts/connect")
    async def api_accounts_connect():
        try:
            account = state.accounts.get_active_account()
            if not account:
                raise HTTPException(status_code=400, detail="No active account configured")

            from bs_algo.broker.factory import get_broker_client
            btype = account.get("broker_type", "angel")
            state.angel_client = get_broker_client(btype)
            state.order_executor.client = state.angel_client
            state.signal_manager.client = state.angel_client

            ok = state.angel_client.connect(
                client_id=account.get("client_id", ""),
                pin=account.get("pin", ""),
                totp_key=account.get("totp_key", ""),
                api_key=account.get("api_key", ""),
            )
            if not ok:
                raise HTTPException(status_code=502, detail="AngelOne login failed")

            # Verify connection works with a test call
            test = state.angel_client.search_symbol("NSE", "NIFTY")
            if not test:
                state.angel_client.is_connected = False
                raise HTTPException(status_code=502, detail="AngelOne connected but API calls failing. Check credentials.")

            # Start price feed
            state.price_feed.start(
                auth_token=state.angel_client.auth_token,
                api_key=account["api_key"],
                client_id=account["client_id"],
                feed_token=state.angel_client.feed_token,
            )

            # Subscribe to spot index tokens for live price display
            try:
                index_tokens = []
                for symbol in ["NIFTY", "BANKNIFTY"]:
                    info = state.angel_client.search_symbol("NSE", symbol)
                    if info and info.get("symboltoken"):
                        index_tokens.append(info["symboltoken"])
                if index_tokens:
                    state.price_feed.subscribe([
                        {"exchangeType": 1, "tokens": index_tokens}
                    ])
                    logger.info(f"Subscribed to index tokens: {index_tokens}")
            except Exception as e:
                logger.warning(f"Failed to subscribe to index tokens: {e}")

            # Fetch funds immediately after connection
            funds = state.angel_client.get_funds()

            # Auto-start signal engine after connection when auto_start=True
            if (state.settings.get_setting("auto_start", False)
                    and state.signal_manager.state != AlgoState.RUNNING):
                asyncio.create_task(_auto_start_engine())

            return {
                "ok": True,
                "message": "Connected to AngelOne",
                "client_id": account["client_id"],
                "funds": funds,
                "connected": True,
            }
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/accounts/connect error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/accounts/disconnect")
    async def api_accounts_disconnect():
        try:
            state.price_feed.stop()
            state.angel_client.disconnect()
            return {"ok": True, "message": "Disconnected from AngelOne"}
        except Exception as e:
            logger.error(f"/api/accounts/disconnect error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Indices
    # ===================================================================

    @app.get("/api/indices")
    async def api_indices_list():
        try:
            return {"indices": state.settings.indices}
        except Exception as e:
            logger.error(f"/api/indices error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/indices")
    async def api_indices_add(idx: IndexCreate):
        try:
            config = idx.model_dump()
            symbol = config.pop("symbol")
            config["symbol"] = symbol
            if symbol in state.settings.indices:
                # Already exists — just enable it
                state.settings.update_index(symbol, {"enabled": True, "trade_enabled": config.get("trade_enabled", True)})
                return {"ok": True, "symbol": symbol, "message": "Index enabled"}
            config["is_default"] = False
            state.settings.add_index(symbol, config)
            return {"ok": True, "symbol": symbol, "message": "Index added"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/indices POST error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.put("/api/indices/{symbol}")
    async def api_indices_update(symbol: str, updates: IndexUpdate):
        try:
            if symbol not in state.settings.indices:
                raise HTTPException(status_code=404, detail=f"Index '{symbol}' not found")
            # Only include non-None fields
            update_dict = {k: v for k, v in updates.model_dump().items() if v is not None}
            state.settings.update_index(symbol, update_dict)
            return {"ok": True, "index": state.settings.indices[symbol]}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/indices PUT error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.delete("/api/indices/{symbol}")
    async def api_indices_delete(symbol: str):
        try:
            ok = state.settings.remove_index(symbol)
            if not ok:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot remove '{symbol}' (default index or not found)",
                )
            return {"ok": True, "message": f"Index '{symbol}' removed"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/indices DELETE error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Algo control
    # ===================================================================

    @app.post("/api/algo/start")
    async def api_algo_start():
        try:
            if state.signal_manager.state == AlgoState.RUNNING:
                return {"ok": True, "message": "Algo is already running"}
            # Block live mode start without AngelOne connection
            if not state.is_paper and not state.angel_client.is_connected:
                raise HTTPException(
                    status_code=400,
                    detail="Connect to AngelOne first before starting in LIVE mode. Go to Accounts page."
                )
            await state.signal_manager.start()
            return {"ok": True, "state": state.signal_manager.state}
        except Exception as e:
            logger.error(f"/api/algo/start error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/algo/pause")
    async def api_algo_pause():
        try:
            await state.signal_manager.pause()
            return {"ok": True, "state": state.signal_manager.state}
        except Exception as e:
            logger.error(f"/api/algo/pause error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/algo/resume")
    async def api_algo_resume():
        try:
            await state.signal_manager.resume()
            return {"ok": True, "state": state.signal_manager.state}
        except Exception as e:
            logger.error(f"/api/algo/resume error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/algo/stop")
    async def api_algo_stop():
        try:
            await state.signal_manager.stop()
            return {"ok": True, "state": state.signal_manager.state}
        except Exception as e:
            logger.error(f"/api/algo/stop error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Mode switching
    # ===================================================================

    @app.post("/api/mode/paper")
    async def api_mode_paper(body: ModeSwitch):
        try:
            if not body.confirmation:
                return {
                    "ok": False,
                    "message": "Send confirmation: true to switch to paper mode",
                    "requires_confirmation": True,
                }
            if state.position_manager.open_count > 0:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot switch mode while positions are open. Exit all positions first.",
                )
            state.switch_mode(paper=True)
            return {"ok": True, "mode": "paper"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/mode/paper error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/mode/live")
    async def api_mode_live(body: ModeSwitch):
        from bs_algo.licensing.license_gate import license_gate
        try:
            if not body.confirmation:
                return {
                    "ok": False,
                    "message": "Send confirmation: true to switch to LIVE mode. Real money will be used!",
                    "requires_confirmation": True,
                }
            if not license_gate.is_live_trading_allowed():
                raise HTTPException(
                    status_code=403,
                    detail="upgrade_required",
                )
            if state.position_manager.open_count > 0:
                raise HTTPException(
                    status_code=400,
                    detail="Cannot switch mode while positions are open. Exit all positions first.",
                )
            state.switch_mode(paper=False)
            return {"ok": True, "mode": "live"}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"/api/mode/live error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Performance
    # ===================================================================

    @app.get("/api/performance")
    async def api_performance(mode: str = Query(None)):
        try:
            paper_stats = state.db_paper.get_performance_stats(paper=True)
            live_stats = state.db_live.get_performance_stats(paper=False)
            result = {
                "paper": paper_stats,
                "live": live_stats,
                "current_mode": mode or ("paper" if state.is_paper else "live"),
                "day_summary": state.position_manager.get_day_summary(),
            }
            # If mode specified, return only that mode's stats as "active"
            if mode == "paper":
                result["active"] = paper_stats
            elif mode == "live":
                result["active"] = live_stats
            return result
        except Exception as e:
            logger.error(f"/api/performance error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/performance/daily")
    async def api_performance_daily(
        days: int = Query(30),
        paper: bool = Query(None),
        mode: str = Query(None),
    ):
        try:
            # Support both 'paper' bool and 'mode' string
            if mode == "live":
                use_paper = False
            elif mode == "paper":
                use_paper = True
            elif paper is not None:
                use_paper = paper
            else:
                use_paper = state.is_paper
            summaries = state.active_db.get_daily_summaries(days=days, paper=use_paper)
            return {"daily": summaries, "is_paper": use_paper}
        except Exception as e:
            logger.error(f"/api/performance/daily error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Scheduling & Notifications
    # ===================================================================

    @app.get("/api/scheduling/status")
    async def api_scheduling_status():
        try:
            from bs_algo.engine.scheduler import Scheduler
            return {
                "auto_start_enabled": Scheduler.is_auto_start_enabled(),
                "auto_stop": state.settings.get_setting("auto_stop", True),
            }
        except Exception as e:
            logger.error(f"/api/scheduling/status error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/scheduling/auto-start")
    async def api_scheduling_auto_start(request: Request):
        try:
            from bs_algo.engine.scheduler import Scheduler
            body = await request.json()
            enable = body.get("enable", False)

            if enable:
                python_path = sys.executable
                main_path = os.path.join(os.environ.get("BS_ALGO_BASE_DIR", ""), "bs_algo", "main.py")
                project_dir = os.environ.get("BS_ALGO_BASE_DIR", "")
                result = Scheduler.enable_auto_start(python_path, main_path, project_dir)
            else:
                result = Scheduler.disable_auto_start()

            if result["success"]:
                state.settings.update_setting("auto_start", enable)
            return result
        except Exception as e:
            logger.error(f"/api/scheduling/auto-start error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/scheduling/auto-stop")
    async def api_scheduling_auto_stop(request: Request):
        try:
            body = await request.json()
            enable = body.get("enable", True)
            state.settings.update_setting("auto_stop", enable)
            return {"success": True}
        except Exception as e:
            logger.error(f"/api/scheduling/auto-stop error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/notifications/settings")
    async def api_notification_settings_get():
        try:
            return {
                "toast_enabled": state.settings.get_setting("notification_toast_enabled", True),
                "sound_enabled": state.settings.get_setting("notification_sound_enabled", True),
                "events": state.settings.get_setting("notification_events", {}),
            }
        except Exception as e:
            logger.error(f"/api/notifications/settings GET error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.post("/api/notifications/settings")
    async def api_notification_settings_update(request: Request):
        try:
            body = await request.json()
            state.settings.update_settings_bulk(body)
            return {"success": True}
        except Exception as e:
            logger.error(f"/api/notifications/settings POST error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/api/notifications/summaries")
    async def api_notification_summaries():
        try:
            import glob as glob_mod
            import json as json_mod
            logs_dir = os.path.join(state.data_dir, "logs")
            files = sorted(glob_mod.glob(os.path.join(logs_dir, "daily_summary_*.json")), reverse=True)
            summaries = []
            for f in files[:30]:
                try:
                    with open(f) as fh:
                        summaries.append(json_mod.load(fh))
                except Exception:
                    pass
            return {"summaries": summaries}
        except Exception as e:
            logger.error(f"/api/notifications/summaries error: {e}", exc_info=True)
            raise HTTPException(status_code=500, detail=str(e))

    # ===================================================================
    # API — Market Holidays
    # ===================================================================

    @app.get("/api/holidays")
    async def api_holidays():
        from bs_algo.engine.signal_manager import NSE_HOLIDAYS_2026
        from datetime import date, datetime

        today = date.today()
        holiday_names = {
            (2026, 1, 15): "Maharashtra Municipal Elections",
            (2026, 1, 26): "Republic Day",
            (2026, 3, 3): "Holi",
            (2026, 3, 26): "Shri Ram Navami",
            (2026, 3, 31): "Shri Mahavir Jayanti",
            (2026, 4, 3): "Good Friday",
            (2026, 4, 14): "Dr. Ambedkar Jayanti",
            (2026, 5, 1): "Maharashtra Day",
            (2026, 5, 28): "Bakri Id",
            (2026, 6, 26): "Muharram",
            (2026, 9, 14): "Ganesh Chaturthi",
            (2026, 10, 2): "Gandhi Jayanti",
            (2026, 10, 20): "Dussehra",
            (2026, 11, 10): "Diwali - Balipratipada",
            (2026, 12, 25): "Christmas",
        }

        is_holiday_today = (today.year, today.month, today.day) in NSE_HOLIDAYS_2026
        today_name = holiday_names.get((today.year, today.month, today.day), "")

        # Next upcoming holiday
        upcoming = []
        for y, m, d in sorted(NSE_HOLIDAYS_2026):
            hdate = date(y, m, d)
            if hdate >= today:
                upcoming.append({
                    "date": hdate.isoformat(),
                    "name": holiday_names.get((y, m, d), "Holiday"),
                    "days_away": (hdate - today).days,
                })

        return {
            "is_holiday_today": is_holiday_today,
            "today_name": today_name,
            "upcoming": upcoming,
            "all": [
                {"date": date(y, m, d).isoformat(), "name": holiday_names.get((y, m, d), "")}
                for y, m, d in sorted(NSE_HOLIDAYS_2026)
            ],
        }

    # ===================================================================
    # Admin dashboard
    # ===================================================================
    from bs_algo.web.admin.admin_routes import create_admin_router
    admin_router = create_admin_router(state, templates)
    app.include_router(admin_router)

    return app


# ---------------------------------------------------------------------------
# Convenience: create app instance for uvicorn
# ---------------------------------------------------------------------------

app = create_app()
