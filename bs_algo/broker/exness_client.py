"""
Exness (MetaTrader 5) client — handles authentication, orders, positions, and fund data.
Mimics the interface of AngelClient for seamless integration.
"""
import logging
from datetime import datetime, timedelta, timezone
import MetaTrader5 as mt5

logger = logging.getLogger("bs_algo.broker")

class ExnessClient:
    """Wrapper around MetaTrader5 specifically designed to match AngelClient's interface."""

    # We use UTC for MT5 typically
    _UTC = timezone.utc

    def __init__(self):
        self.is_connected = False
        self.client_id = None
        self._credentials: dict = {}
        self._login_time: datetime | None = None

    def connect(self, client_id: str, pin: str, totp_key: str, api_key: str) -> bool:
        """Connect to MT5.
        Maps to MT5 credentials:
            client_id -> MT5 Login (int)
            pin -> MT5 Password (str)
            totp_key -> MT5 Server (str)
            api_key -> unused (dummy)
        """
        try:
            path = r"C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"
            if not mt5.initialize(path=path, timeout=5000):
                # Fallback if path changes
                if not mt5.initialize(timeout=5000):
                    logger.error(f"MT5 initialize() failed, error code = {mt5.last_error()}")
                    return False

            mt5_login = int(client_id)
            mt5_password = pin
            mt5_server = totp_key

            authorized = mt5.login(
                login=mt5_login,
                password=mt5_password,
                server=mt5_server
            )

            if authorized:
                self.client_id = client_id
                self.is_connected = True
                self._login_time = datetime.now(self._UTC)
                self._credentials = {
                    "client_id": client_id,
                    "pin": pin,
                    "totp_key": totp_key,
                    "api_key": api_key,
                }
                logger.info(f"Connected to MT5 (Exness): {client_id}")
                return True
            else:
                logger.error(f"MT5 login failed: {mt5.last_error()}")
                return False
        except Exception as e:
            logger.error(f"MT5 connection error: {e}")
            self.is_connected = False
            return False

    def disconnect(self):
        """Logout from MT5."""
        if self.is_connected:
            mt5.shutdown()
            self.is_connected = False

    def refresh_session(self, totp_key: str, api_key: str, pin: str) -> bool:
        """Re-authenticate if session expires."""
        if not self.client_id:
            return False
        return self.connect(self.client_id, pin, totp_key, api_key)

    def ensure_connected(self) -> bool:
        """Check whether the session is alive; reconnect automatically if not."""
        if not self.is_connected:
            return self.auto_reconnect()
            
        terminal_info = mt5.terminal_info()
        if terminal_info is None or not terminal_info.connected:
            return self.auto_reconnect()
            
        return True

    def auto_reconnect(self) -> bool:
        """Re-authenticate using credentials stored from the last successful connect."""
        if not self._credentials:
            return False
        return self.connect(
            client_id=self._credentials["client_id"],
            pin=self._credentials["pin"],
            totp_key=self._credentials["totp_key"],
            api_key=self._credentials["api_key"],
        )

    @staticmethod
    def is_market_open() -> bool:
        """Return True indefinitely. MT5 market hours vary by symbol, but forex runs 24/5."""
        now = datetime.now(timezone.utc)
        if now.weekday() > 4: # Weekend
            return False
        return True

    @staticmethod
    def minutes_to_close() -> int:
        """Dummy implementation returning a large number. Exness Forex is 24/5."""
        return 1440

    def check_health(self) -> dict:
        """Return a diagnostic dict describing the current connection and market state."""
        session_age: float = 0.0
        if self._login_time is not None:
            session_age = (datetime.now(self._UTC) - self._login_time).total_seconds() / 60.0

        return {
            "connected": self.is_connected,
            "session_age_minutes": round(session_age, 1),
            "market_open": self.is_market_open(),
            "minutes_to_close": self.minutes_to_close(),
        }

    def get_funds(self) -> dict:
        """Get account fund details (margin, balance)."""
        if not self.ensure_connected():
            return {"available_margin": 0, "used_margin": 0, "total_balance": 0}
            
        account_info = mt5.account_info()
        if account_info is None:
            return {"available_margin": 0, "used_margin": 0, "total_balance": 0}
            
        return {
            "available_margin": float(account_info.margin_free),
            "used_margin": float(account_info.margin),
            "total_balance": float(account_info.balance),
        }

    def _convert_interval(self, interval: str):
        """Convert AngelOne interval string to MT5 timeframe."""
        mapping = {
            "ONE_MINUTE": mt5.TIMEFRAME_M1,
            "THREE_MINUTE": mt5.TIMEFRAME_M3,
            "FIVE_MINUTE": mt5.TIMEFRAME_M5,
            "FIFTEEN_MINUTE": mt5.TIMEFRAME_M15,
            "THIRTY_MINUTE": mt5.TIMEFRAME_M30,
            "ONE_HOUR": mt5.TIMEFRAME_H1,
            "ONE_DAY": mt5.TIMEFRAME_D1,
        }
        return mapping.get(interval, mt5.TIMEFRAME_M5)

    def get_candle_data(
        self,
        symbol_token: str,
        exchange: str,
        interval: str,
        from_date: str,
        to_date: str,
    ) -> list:
        """Fetch historical candle data. symbol_token is used as symbol string here."""
        if not self.ensure_connected():
            return []

        mt5_interval = self._convert_interval(interval)
        try:
            # Parse dates
            from_dt = datetime.strptime(from_date, "%Y-%m-%d %H:%M")
            to_dt = datetime.strptime(to_date, "%Y-%m-%d %H:%M")
            
            # Ensure symbol is active in MT5 Market Watch
            mt5.symbol_select(symbol_token, True)
            
            rates = mt5.copy_rates_range(symbol_token, mt5_interval, from_dt, to_dt)
            if rates is None or len(rates) == 0:
                logger.error(f"Failed to fetch rates for {symbol_token}: {mt5.last_error()}")
                return []
                
            # Convert to Angel format [timestamp, open, high, low, close, volume]
            angel_data = []
            for rate in rates:
                # MT5 posix timestamp -> ISO format string as expected by engine, or whatever angel uses
                ts_str = datetime.fromtimestamp(rate['time'], timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
                # Alternatively just appending list structure for Angel
                angel_data.append([
                    ts_str,
                    rate['open'],
                    rate['high'],
                    rate['low'],
                    rate['close'],
                    rate['tick_volume']
                ])
            return angel_data
        except Exception as e:
            logger.error(f"MT5 get_candle_data error: {e}")
            return []

    def get_ltp(self, exchange: str, symbol: str, symbol_token: str) -> float:
        """Get last traded price for a symbol."""
        if not self.ensure_connected():
            return 0.0
            
        try:
            mt5.symbol_select(symbol_token, True)
            tick = mt5.symbol_info_tick(symbol_token)
            if tick is not None:
                return float(tick.last) if getattr(tick, 'last', 0) > 0 else float(tick.bid)
        except Exception as e:
            logger.error(f"Error fetching LTP: {e}")
        return 0.0
        
    def get_option_chain(self, symbol: str, exchange: str, expiry: str) -> list:
        return []
        
    def get_option_greeks(self, symbol: str, expiry: str) -> dict:
        return {}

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
        """Place an order in MT5."""
        if not self.ensure_connected():
            return {"order_id": None, "status": False, "message": "MT5 not connected"}
            
        symbol = symbol_token # mt5 uses the symbol string
        
        # Ensure symbol is selected
        if not mt5.symbol_select(symbol, True):
            logger.error(f"symbol_select({symbol}) failed")
            return {"order_id": None, "status": False, "message": "Symbol not found"}
            
        # Volume conversion - MT5 uses lot sizing. Assuming quantity passed corresponds to lots.
        # This may need adjustment depending on how the engine sends quantity
        volume = float(quantity)

        # Order type mapping
        if transaction_type.upper() == "BUY":
            mt_order_type = mt5.ORDER_TYPE_BUY
            if order_type == "LIMIT":
                mt_order_type = mt5.ORDER_TYPE_BUY_LIMIT
            elif order_type == "STOPLOSS_LIMIT":
                mt_order_type = mt5.ORDER_TYPE_BUY_STOP
        else:
            mt_order_type = mt5.ORDER_TYPE_SELL
            if order_type == "LIMIT":
                mt_order_type = mt5.ORDER_TYPE_SELL_LIMIT
            elif order_type == "STOPLOSS_LIMIT":
                mt_order_type = mt5.ORDER_TYPE_SELL_STOP

        tick = mt5.symbol_info_tick(symbol)
        
        request = {
            "action": mt5.TRADE_ACTION_DEAL if "LIMIT" not in order_type and "STOP" not in order_type else mt5.TRADE_ACTION_PENDING,
            "symbol": symbol,
            "volume": volume,
            "type": mt_order_type,
            "price": price if price > 0 else (tick.ask if mt_order_type == mt5.ORDER_TYPE_BUY else tick.bid),
            "deviation": 20,
            "magic": 234000,
            "comment": "bs_algo_trader",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }

        try:
            result = mt5.order_send(request)
            if result.retcode != mt5.TRADE_RETCODE_DONE:
                logger.error(f"Order failed, retcode={result.retcode}")
                return {"order_id": None, "status": False, "message": f"MT5 RetCode: {result.retcode}"}

            return {
                "order_id": str(result.order),
                "status": True,
                "message": "Order placed",
            }
        except Exception as e:
            logger.error(f"MT5 Order placement error: {e}")
            return {"order_id": None, "status": False, "message": str(e)}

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
        """Modify an existing pending order in MT5."""
        if not self.ensure_connected():
            return False
            
        try:
            ticket = int(order_id)
            # Find the order
            orders = mt5.orders_get(ticket=ticket)
            if not orders:
                # Might be a position modification instead of an order
                positions = mt5.positions_get(ticket=ticket)
                if not positions:
                    return False
                    
                position = positions[0]
                request = {
                    "action": mt5.TRADE_ACTION_SLTP,
                    "position": ticket,
                    "symbol": position.symbol,
                    "sl": trigger_price, # Assuming trigger price is the SL
                    "tp": position.tp,
                }
                result = mt5.order_send(request)
                return result.retcode == mt5.TRADE_RETCODE_DONE
                
            order = orders[0]
            request = {
                "action": mt5.TRADE_ACTION_MODIFY,
                "order": ticket,
                "price": price if price > 0 else order.price_open,
                "sl": trigger_price, # Adjusting SL
                "tp": order.tp,
            }
            if quantity:
                request["volume"] = float(quantity)
                
            result = mt5.order_send(request)
            return result.retcode == mt5.TRADE_RETCODE_DONE
        except Exception as e:
            logger.error(f"MT5 Order modification error: {e}")
            return False

    def cancel_order(self, order_id: str, variety: str = "NORMAL") -> bool:
        """Cancel a pending order."""
        if not self.ensure_connected():
            return False
            
        try:
            ticket = int(order_id)
            orders = mt5.orders_get(ticket=ticket)
            if not orders:
                # If it's a position and they want to cancel, we close the position
                positions = mt5.positions_get(ticket=ticket)
                if positions:
                    position = positions[0]
                    tick = mt5.symbol_info_tick(position.symbol)
                    request = {
                        "action": mt5.TRADE_ACTION_DEAL,
                        "position": ticket,
                        "symbol": position.symbol,
                        "volume": position.volume,
                        "type": mt5.ORDER_TYPE_SELL if position.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY,
                        "price": tick.bid if position.type == mt5.ORDER_TYPE_BUY else tick.ask,
                        "deviation": 20,
                        "magic": 234000,
                        "comment": "Close from bs_algo",
                        "type_time": mt5.ORDER_TIME_GTC,
                        "type_filling": mt5.ORDER_FILLING_IOC,
                    }
                    result = mt5.order_send(request)
                    return result.retcode == mt5.TRADE_RETCODE_DONE
                return False
                
            order = orders[0]
            request = {
                "action": mt5.TRADE_ACTION_REMOVE,
                "order": ticket,
            }
            result = mt5.order_send(request)
            return result.retcode == mt5.TRADE_RETCODE_DONE
        except Exception as e:
            logger.error(f"MT5 Order cancellation error: {e}")
            return False

    def get_positions(self) -> list:
        """Get current positions."""
        if not self.ensure_connected():
            return []
            
        try:
            positions = mt5.positions_get()
            if positions is None:
                return []
                
            angel_positions = []
            for pos in positions:
                angel_positions.append({
                    "symboltoken": pos.symbol,
                    "tradingsymbol": pos.symbol,
                    "netqty": pos.volume if pos.type == mt5.POSITION_TYPE_BUY else -pos.volume,
                    "netprice": pos.price_open,
                    "pnl": pos.profit,
                    "realised": 0.0,
                    "unrealised": pos.profit,
                })
            return angel_positions
        except Exception as e:
            logger.error(f"MT5 Error fetching positions: {e}")
            return []

    def get_order_book(self) -> list:
        """Get order book (pending orders and history)."""
        if not self.ensure_connected():
            return []
            
        try:
            orders = mt5.orders_get()
            angel_orders = []
            if orders:
                for ord in orders:
                    angel_orders.append({
                        "orderid": str(ord.ticket),
                        "tradingsymbol": ord.symbol,
                        "symboltoken": ord.symbol,
                        "transactiontype": "BUY" if ord.type in [mt5.ORDER_TYPE_BUY, mt5.ORDER_TYPE_BUY_LIMIT, mt5.ORDER_TYPE_BUY_STOP] else "SELL",
                        "ordertype": "LIMIT" if "LIMIT" in str(ord.type) else "MARKET",
                        "quantity": ord.volume_initial,
                        "price": ord.price_open,
                        "status": "OPEN",
                    })
            return angel_orders
        except Exception as e:
            logger.error(f"MT5 Error fetching order book: {e}")
            return []

    def search_symbol(self, exchange: str, symbol: str) -> dict:
        """Search for a symbol in MT5."""
        if not self.ensure_connected():
            return {}
            
        try:
            info = mt5.symbol_info(symbol)
            if info:
                return {
                    "symboltoken": info.name,
                    "tradingsymbol": info.name,
                    "exchange": "MT5",
                }
        except Exception as e:
            logger.error(f"MT5 Symbol search error: {e}")
        return {}
