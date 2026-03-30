"""
WebSocket live price feed from AngelOne.
Provides real-time tick data for index prices and position P&L tracking.
"""
import asyncio
import json
import logging
import threading
from datetime import datetime
from SmartApi.smartWebSocketV2 import SmartWebSocketV2

logger = logging.getLogger("bs_algo.broker")


class PriceFeed:
    """Real-time price feed via AngelOne WebSocket."""

    def __init__(self):
        self.ws = None
        self.prices = {}  # {token: {"ltp": float, "timestamp": str, ...}}
        self.callbacks = []  # Functions to call on price update
        self.is_running = False
        self._thread = None
        self._subscribed_tokens = []
        self._correlation_id = "default"

    def start(self, auth_token: str, api_key: str, client_id: str, feed_token: str):
        """Start WebSocket connection in background thread."""
        if self.is_running:
            return

        self._correlation_id = client_id

        try:
            self.ws = SmartWebSocketV2(auth_token, api_key, client_id, feed_token)

            self.ws.on_open = self._on_open
            self.ws.on_data = self._on_data
            self.ws.on_error = self._on_error
            self.ws.on_close = self._on_close

            self.is_running = True
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
            logger.info("WebSocket price feed started")
        except Exception as e:
            logger.error(f"WebSocket start error: {e}")
            self.is_running = False

    def _run(self):
        try:
            self.ws.connect()
        except Exception as e:
            logger.error(f"WebSocket connection error: {e}")
            self.is_running = False

    def _on_open(self, wsapp):
        logger.info("WebSocket connected")
        if self._subscribed_tokens:
            self._subscribe_internal()

    def _on_data(self, wsapp, message):
        try:
            if isinstance(message, str):
                message = json.loads(message)
            if isinstance(message, dict):
                token = str(message.get("token", ""))
                if token:
                    self.prices[token] = {
                        "ltp": float(message.get("last_traded_price", 0)) / 100,
                        "open": float(message.get("open_price_of_the_day", 0)) / 100,
                        "high": float(message.get("high_price_of_the_day", 0)) / 100,
                        "low": float(message.get("low_price_of_the_day", 0)) / 100,
                        "close": float(message.get("closed_price", 0)) / 100,
                        "volume": int(message.get("volume_trade_for_the_day", 0)),
                        "timestamp": datetime.now().isoformat(),
                    }
                    # Notify callbacks
                    for cb in self.callbacks:
                        try:
                            cb(token, self.prices[token])
                        except Exception as e:
                            logger.debug(f"Callback error: {e}")
        except Exception as e:
            logger.debug(f"Price data parse error: {e}")

    def _on_error(self, wsapp, error):
        logger.error(f"WebSocket error: {error}")

    def _on_close(self, wsapp):
        logger.warning("WebSocket closed")
        self.is_running = False

    def subscribe(self, tokens: list):
        """Subscribe to price updates for given tokens.

        Args:
            tokens: List of dicts [{"exchangeType": 1, "tokens": ["26000", "26009"]}]
                    exchangeType: 1=NSE, 2=NFO, 3=BSE
        """
        self._subscribed_tokens = tokens
        if self.is_running and self.ws:
            self._subscribe_internal()

    def _subscribe_internal(self):
        try:
            # Mode 2 = Quote (LTP + OHLC + volume)
            self.ws.subscribe(self._correlation_id, 2, self._subscribed_tokens)
        except Exception as e:
            logger.error(f"Subscribe error: {e}")

    def unsubscribe(self, tokens: list):
        try:
            if self.ws and self.is_running:
                self.ws.unsubscribe(self._correlation_id, 2, tokens)
        except Exception as e:
            logger.error(f"Unsubscribe error: {e}")

    def get_ltp(self, token: str) -> float:
        """Get last traded price for a token."""
        return self.prices.get(token, {}).get("ltp", 0.0)

    def get_price_data(self, token: str) -> dict:
        """Get full price data for a token."""
        return self.prices.get(token, {})

    def on_price_update(self, callback):
        """Register a callback for price updates. callback(token, price_data)."""
        self.callbacks.append(callback)

    def stop(self):
        """Stop the WebSocket connection."""
        self.is_running = False
        try:
            if self.ws:
                self.ws.close_connection()
        except Exception:
            pass
        logger.info("WebSocket price feed stopped")
