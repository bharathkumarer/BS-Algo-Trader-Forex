"""
AngelOne SmartAPI client — handles authentication, orders, positions, and fund data.
"""
import pyotp
import logging
from datetime import datetime, timedelta, timezone
from SmartApi import SmartConnect

logger = logging.getLogger("bs_algo.broker")


class AngelClient:
    """Wrapper around AngelOne SmartAPI with auto-TOTP and session management."""

    # IST offset: UTC+5:30
    _IST = timezone(timedelta(hours=5, minutes=30))

    def __init__(self):
        self.smart_api = None
        self.session_data = None
        self.auth_token = None
        self.feed_token = None
        self.client_id = None
        self.is_connected = False
        self._account_info = None
        self._credentials: dict = {}
        self._login_time: datetime | None = None

    def connect(self, client_id: str, pin: str, totp_key: str, api_key: str) -> bool:
        """Connect to AngelOne with auto-TOTP generation."""
        try:
            self.smart_api = SmartConnect(api_key=api_key)
            totp = pyotp.TOTP(totp_key).now()

            self.session_data = self.smart_api.generateSession(
                clientCode=client_id, password=pin, totp=totp
            )

            if self.session_data.get("status"):
                self.auth_token = self.session_data["data"]["jwtToken"]
                self.feed_token = self.smart_api.getfeedToken()
                self.client_id = client_id
                self.is_connected = True
                self._login_time = datetime.now(self._IST)
                self._credentials = {
                    "client_id": client_id,
                    "pin": pin,
                    "totp_key": totp_key,
                    "api_key": api_key,
                }
                logger.info(f"Connected to AngelOne: {client_id}")
                return True
            else:
                logger.error(
                    f"AngelOne login failed: {self.session_data.get('message')}"
                )
                return False
        except Exception as e:
            logger.error(f"AngelOne connection error: {e}")
            self.is_connected = False
            return False

    def disconnect(self):
        """Logout from AngelOne."""
        try:
            if self.smart_api and self.is_connected:
                self.smart_api.terminateSession(self.client_id)
        except Exception as e:
            logger.warning(f"Disconnect error: {e}")
        finally:
            self.is_connected = False
            self.smart_api = None

    def refresh_session(self, totp_key: str, api_key: str, pin: str) -> bool:
        """Re-authenticate if session expires."""
        if not self.client_id:
            return False
        return self.connect(self.client_id, pin, totp_key, api_key)

    # ── Reliability / Reconnection ──

    # Session refresh threshold: refresh proactively before AngelOne's ~6hr expiry
    SESSION_MAX_AGE_MINUTES = 300  # 5 hours — refresh well before 6hr limit

    def _session_age_minutes(self) -> float:
        """How many minutes since last login."""
        if self._login_time is None:
            return 0
        return (datetime.now(self._IST) - self._login_time).total_seconds() / 60.0

    def ensure_connected(self) -> bool:
        """Check whether the session is alive; reconnect automatically if not.

        Also proactively refreshes if session is older than SESSION_MAX_AGE_MINUTES.
        Returns True when a usable session is available, False otherwise.
        """
        if not self.is_connected or self.smart_api is None:
            logger.info("ensure_connected: not connected, attempting reconnect")
            return self.auto_reconnect()

        # Proactive refresh if session is getting old
        age = self._session_age_minutes()
        if age > self.SESSION_MAX_AGE_MINUTES:
            logger.info(f"ensure_connected: session age {age:.0f}min > {self.SESSION_MAX_AGE_MINUTES}min, refreshing proactively")
            if self.auto_reconnect():
                return True
            # If refresh failed, try the probe anyway — session might still work

        # Lightweight probe to verify the token is still accepted
        try:
            profile = self.smart_api.getProfile(self._credentials.get("client_id", self.client_id))
            if profile and profile.get("status"):
                return True
        except Exception as e:
            logger.warning(f"ensure_connected: session probe failed ({e}), reconnecting")

        # Session is stale — try to refresh
        return self.auto_reconnect()

    def auto_reconnect(self) -> bool:
        """Re-authenticate using credentials stored from the last successful connect.

        Returns True on success, False if no stored credentials or login fails.
        """
        if not self._credentials:
            logger.error("auto_reconnect: no stored credentials available")
            return False
        logger.info("auto_reconnect: re-authenticating with stored credentials")
        return self.connect(
            client_id=self._credentials["client_id"],
            pin=self._credentials["pin"],
            totp_key=self._credentials["totp_key"],
            api_key=self._credentials["api_key"],
        )

    # ── Market Hours ──

    @staticmethod
    def is_market_open() -> bool:
        """Return True if current IST time is within NSE trading hours (Mon-Fri 09:15–15:30)."""
        now = datetime.now(AngelClient._IST)
        # Monday=0 … Friday=4
        if now.weekday() > 4:
            return False
        market_open = now.replace(hour=9, minute=15, second=0, microsecond=0)
        market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
        return market_open <= now <= market_close

    @staticmethod
    def minutes_to_close() -> int:
        """Return minutes remaining until 15:30 IST today (0 if market is already closed)."""
        now = datetime.now(AngelClient._IST)
        market_close = now.replace(hour=15, minute=30, second=0, microsecond=0)
        if now >= market_close or now.weekday() > 4:
            return 0
        delta = market_close - now
        return int(delta.total_seconds() // 60)

    # ── Health Check ──

    def check_health(self) -> dict:
        """Return a diagnostic dict describing the current connection and market state."""
        session_age: float = 0.0
        if self._login_time is not None:
            session_age = (datetime.now(self._IST) - self._login_time).total_seconds() / 60.0

        return {
            "connected": self.is_connected,
            "session_age_minutes": round(session_age, 1),
            "market_open": self.is_market_open(),
            "minutes_to_close": self.minutes_to_close(),
        }

    # ── Fund & Account Info ──

    def get_funds(self) -> dict:
        """Get account fund details (margin, balance)."""
        if not self.is_connected or not self.smart_api:
            return {"available_margin": 0, "used_margin": 0, "total_balance": 0}
        try:
            rms = self.smart_api.rmsLimit()
            if rms.get("status"):
                data = rms["data"]
                return {
                    "available_margin": float(data.get("availablecash", 0)),
                    "used_margin": float(data.get("utiliseddebits", 0)),
                    "total_balance": float(data.get("net", 0)),
                }
        except Exception as e:
            logger.error(f"Error fetching funds: {e}")
        return {"available_margin": 0, "used_margin": 0, "total_balance": 0}

    # ── Market Data ──

    def get_candle_data(
        self,
        symbol_token: str,
        exchange: str,
        interval: str,
        from_date: str,
        to_date: str,
    ) -> list:
        """Fetch historical candle data.

        Args:
            symbol_token: AngelOne symbol token
            exchange: NSE, BSE, NFO, etc.
            interval: ONE_MINUTE, THREE_MINUTE, FIVE_MINUTE, FIFTEEN_MINUTE,
                      THIRTY_MINUTE, ONE_HOUR, ONE_DAY
            from_date: YYYY-MM-DD HH:MM
            to_date: YYYY-MM-DD HH:MM
        """
        import time as _time
        params = {
            "exchange": exchange,
            "symboltoken": symbol_token,
            "interval": interval,
            "fromdate": from_date,
            "todate": to_date,
        }
        # Retry with backoff on rate limiting AND transient errors
        for attempt in range(4):
            try:
                response = self.smart_api.getCandleData(params)
                if response.get("status"):
                    data = response.get("data", [])
                    return data if data else []
                msg = response.get("message", "unknown")
                if "many requests" in msg.lower() or "rate" in msg.lower():
                    wait = 5 * (attempt + 1)
                    logger.warning(f"Rate limited on candle fetch, waiting {wait}s (attempt {attempt+1}/4)")
                    _time.sleep(wait)
                    continue
                elif "access denied" in msg.lower():
                    wait = 8 * (attempt + 1)
                    logger.warning(f"Access denied on candle fetch, waiting {wait}s (attempt {attempt+1}/4)")
                    _time.sleep(wait)
                    continue
                else:
                    logger.warning(f"getCandleData failed: {msg} | params: {params}")
                    break
            except Exception as e:
                error_msg = str(e).lower()
                # Retry on connection/DNS/timeout errors
                if any(k in error_msg for k in ["resolve", "connection", "timeout", "reset", "refused"]):
                    wait = 5 * (attempt + 1)
                    logger.warning(f"Transient error fetching candles (attempt {attempt+1}/4): {e}, retrying in {wait}s")
                    _time.sleep(wait)
                    continue
                logger.error(f"Error fetching candle data: {e}")
                break
        return []

    def get_ltp(self, exchange: str, symbol: str, symbol_token: str) -> float:
        """Get last traded price for a symbol."""
        try:
            data = self.smart_api.ltpData(exchange, symbol, symbol_token)
            if data.get("status"):
                return float(data["data"]["ltp"])
        except Exception as e:
            logger.error(f"Error fetching LTP: {e}")
        return 0.0

    # ── Option Chain ──

    def get_option_chain(self, symbol: str, exchange: str, expiry: str) -> list:
        """Fetch option chain for an index using searchScrip + optionGreek.

        Returns list of dicts with strike data for CE and PE options.
        """
        try:
            # Search for all option contracts for this symbol
            # Format: NIFTY29MAR25 or similar
            results = []

            for opt_type in ["CE", "PE"]:
                search_query = f"{symbol} {expiry} {opt_type}" if expiry else symbol
                search_result = self.smart_api.searchScrip("NFO", search_query)

                if search_result and search_result.get("status") and search_result.get("data"):
                    for item in search_result["data"]:
                        trading_symbol = item.get("tradingsymbol", "")
                        symbol_token = item.get("symboltoken", "")

                        # Get LTP and market data
                        try:
                            market_data = self.smart_api.ltpData("NFO", trading_symbol, symbol_token)
                            ltp = float(market_data["data"]["ltp"]) if market_data.get("status") else 0
                        except Exception:
                            ltp = 0

                        # Extract strike price from trading symbol
                        strike_price = self._extract_strike(trading_symbol, symbol)

                        results.append({
                            "strikePrice": strike_price,
                            "tradingSymbol": trading_symbol,
                            "symbolToken": symbol_token,
                            "optionType": opt_type,
                            "ltp": ltp,
                            "lastPrice": ltp,
                            opt_type: {
                                "tradingSymbol": trading_symbol,
                                "symbolToken": symbol_token,
                                "ltp": ltp,
                                "lastPrice": ltp,
                                "openInterest": 0,  # Will be populated from market data if available
                                "bidPrice": 0,
                                "askPrice": 0,
                            }
                        })

            return results
        except Exception as e:
            logger.error(f"Error fetching option chain: {e}")
        return []

    def get_option_greeks(self, symbol: str, expiry: str) -> dict:
        """Fetch option Greeks using AngelOne's optionGreek API."""
        try:
            params = {
                "name": symbol,
                "expirydate": expiry,
            }
            response = self.smart_api.optionGreek(params)
            if response and response.get("status"):
                return response.get("data", {})
        except Exception as e:
            logger.error(f"Error fetching option Greeks: {e}")
        return {}

    def _extract_strike(self, trading_symbol: str, index_symbol: str) -> float:
        """Extract strike price from trading symbol like NIFTY29MAR2524850CE."""
        try:
            # Remove the index name prefix
            remaining = trading_symbol.replace(index_symbol, "")
            # Remove CE/PE suffix
            remaining = remaining.replace("CE", "").replace("PE", "")
            # The remaining part should contain date + strike
            # Extract numbers from the end
            digits = ""
            for ch in reversed(remaining):
                if ch.isdigit():
                    digits = ch + digits
                else:
                    break
            return float(digits) if digits else 0
        except Exception:
            return 0

    # ── Order Management ──

    def place_order(
        self,
        symbol_token: str,
        exchange: str = "NFO",
        transaction_type: str = "BUY",
        order_type: str = "MARKET",
        quantity: int = 1,
        price: float = 0,
        trigger_price: float = 0,
        product_type: str = "INTRADAY",
        variety: str = "NORMAL",
        trading_symbol: str = "",
    ) -> dict:
        """Place an order on AngelOne.

        Returns: {"order_id": str, "status": bool, "message": str}
        """
        try:
            order_params = {
                "variety": variety,
                "tradingsymbol": trading_symbol,
                "symboltoken": symbol_token,
                "transactiontype": transaction_type,
                "exchange": exchange,
                "ordertype": order_type,
                "producttype": product_type,
                "duration": "DAY",
                "price": str(price) if price else "0",
                "triggerprice": str(trigger_price) if trigger_price else "0",
                "quantity": str(quantity),
            }
            response = self.smart_api.placeOrder(order_params)
            if response:
                return {
                    "order_id": response,
                    "status": True,
                    "message": "Order placed",
                }
        except Exception as e:
            logger.error(f"Order placement error: {e}")
            return {"order_id": None, "status": False, "message": str(e)}
        return {"order_id": None, "status": False, "message": "Unknown error"}

    def place_stoploss_order(
        self,
        symbol_token: str,
        exchange: str,
        transaction_type: str,
        quantity: int,
        trigger_price: float,
        price: float,
        trading_symbol: str = "",
    ) -> dict:
        """Place a stop-loss order."""
        return self.place_order(
            symbol_token=symbol_token,
            exchange=exchange,
            transaction_type=transaction_type,
            order_type="STOPLOSS_LIMIT",
            quantity=quantity,
            price=price,
            trigger_price=trigger_price,
            trading_symbol=trading_symbol,
            variety="STOPLOSS",
        )

    def modify_order(
        self,
        order_id: str,
        variety: str = "STOPLOSS",
        order_type: str = "STOPLOSS_LIMIT",
        price: float = 0,
        trigger_price: float = 0,
        quantity: int = None,
    ) -> bool:
        """Modify an existing order (primarily for trailing SL updates)."""
        try:
            params = {
                "variety": variety,
                "orderid": order_id,
                "ordertype": order_type,
                "price": str(price),
                "triggerprice": str(trigger_price),
            }
            if quantity:
                params["quantity"] = str(quantity)
            response = self.smart_api.modifyOrder(params)
            return bool(response)
        except Exception as e:
            logger.error(f"Order modification error: {e}")
            return False

    def cancel_order(self, order_id: str, variety: str = "NORMAL") -> bool:
        """Cancel an order."""
        try:
            response = self.smart_api.cancelOrder(order_id, variety)
            return bool(response)
        except Exception as e:
            logger.error(f"Order cancellation error: {e}")
            return False

    # ── Position & Order Book ──

    def get_positions(self) -> list:
        """Get current positions."""
        try:
            response = self.smart_api.position()
            if response.get("status") and response.get("data"):
                return response["data"]
        except Exception as e:
            logger.error(f"Error fetching positions: {e}")
        return []

    def get_order_book(self) -> list:
        """Get order book."""
        try:
            response = self.smart_api.orderBook()
            if response.get("status") and response.get("data"):
                return response["data"]
        except Exception as e:
            logger.error(f"Error fetching order book: {e}")
        return []

    # ── Symbol Lookup ──

    def search_symbol(self, exchange: str, symbol: str) -> dict:
        """Search for a symbol token."""
        try:
            response = self.smart_api.searchScrip(exchange, symbol)
            if response.get("status") and response.get("data"):
                return response["data"][0] if response["data"] else {}
        except Exception as e:
            logger.error(f"Symbol search error: {e}")
        return {}
