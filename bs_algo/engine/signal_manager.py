"""
Signal manager — orchestrates the full signal loop.
Fetches candle data, runs all engines, checks for signals, and triggers execution.
"""
import asyncio
import logging
import os
import threading
import numpy as np
import pandas as pd
from datetime import datetime, timedelta, timezone
from typing import Optional

# IST timezone (UTC+5:30)
IST = timezone(timedelta(hours=5, minutes=30))

MARKET_OPEN = (9, 15)   # 9:15 AM IST
MARKET_CLOSE = (15, 30)  # 3:30 PM IST

# NSE trading holidays 2026 (market closed on these dates)
NSE_HOLIDAYS_2026 = {
    (2026, 1, 15),   # Maharashtra Municipal Elections
    (2026, 1, 26),   # Republic Day
    (2026, 3, 3),    # Holi
    (2026, 3, 26),   # Shri Ram Navami
    (2026, 3, 31),   # Shri Mahavir Jayanti
    (2026, 4, 3),    # Good Friday
    (2026, 4, 14),   # Dr. Baba Saheb Ambedkar Jayanti
    (2026, 5, 1),    # Maharashtra Day
    (2026, 5, 28),   # Bakri Id
    (2026, 6, 26),   # Muharram
    (2026, 9, 14),   # Ganesh Chaturthi
    (2026, 10, 2),   # Mahatma Gandhi Jayanti
    (2026, 10, 20),  # Dussehra
    (2026, 11, 10),  # Diwali - Balipratipada
    (2026, 12, 25),  # Christmas
}

from bs_algo.engine.indicators import IndicatorEngine
from bs_algo.engine.ut_bot import UTBotEngine
from bs_algo.engine.market_structure import MarketStructureEngine
from bs_algo.engine.confluence import ConfluenceEngine
from bs_algo.engine.entry_engine import EntryEngine
from bs_algo.broker.angel_client import AngelClient
from bs_algo.broker.option_chain import OptionChainAnalyzer, get_days_to_expiry
from bs_algo.trading.order_executor import OrderExecutor
from bs_algo.trading.position_manager import PositionManager
from bs_algo.config.settings_manager import SettingsManager
from bs_algo.db.database import Database
from bs_algo.engine.notifications import NotificationManager

logger = logging.getLogger("bs_algo.engine")

# AngelOne interval mapping
TIMEFRAME_MAP = {
    "1": "ONE_MINUTE",
    "3": "THREE_MINUTE",
    "5": "FIVE_MINUTE",
    "15": "FIFTEEN_MINUTE",
    "30": "THIRTY_MINUTE",
    "60": "ONE_HOUR",
    "1D": "ONE_DAY",
}


class AlgoState:
    STOPPED = "stopped"
    RUNNING = "running"
    PAUSED = "paused"


class SignalManager:
    """Main orchestrator — runs the signal engine loop."""

    def __init__(
        self,
        settings: SettingsManager,
        angel_client: AngelClient,
        position_manager: PositionManager,
        order_executor: OrderExecutor,
        option_analyzer: OptionChainAnalyzer,
        database: Database,
        data_dir: str = "",
    ):
        self.data_dir = data_dir
        self.settings = settings
        self.client = angel_client
        self.positions = position_manager
        self.executor = order_executor
        self.options = option_analyzer
        self.db = database

        # Engines
        self.indicators = IndicatorEngine(settings.settings)
        self.ut_bot = UTBotEngine(settings.settings)
        self.structure = MarketStructureEngine(settings.settings)
        self.confluence = ConfluenceEngine(settings.settings)
        self.entry_engine = EntryEngine(settings.settings)

        # State
        self.state = AlgoState.STOPPED
        self.pending_signals = []  # Signals waiting for user confirmation
        self._signal_lock = threading.Lock()  # Thread-safe access to pending_signals
        self.latest_data = {}  # {index: latest computed data}
        self.callbacks = []  # UI notification callbacks
        self._loop_task = None
        self._token_cache = {}  # {(exchange, symbol): token_info} — avoids repeated API calls
        self.notifier = NotificationManager(settings)

    def reload_settings(self):
        """Reload settings into all engines."""
        s = self.settings.settings
        self.indicators = IndicatorEngine(s)
        self.ut_bot = UTBotEngine(s)
        self.structure = MarketStructureEngine(s)
        self.confluence = ConfluenceEngine(s)
        self.entry_engine = EntryEngine(s)
        self.options.update_settings(s)

    def on_signal(self, callback):
        """Register callback for new signals: callback(signal_data)."""
        self.callbacks.append(callback)

    def _notify(self, signal_data: dict):
        for cb in self.callbacks:
            try:
                cb(signal_data)
            except Exception as e:
                logger.debug(f"Signal callback error: {e}")

    # ── Time helpers ──

    @staticmethod
    def _ist_now() -> datetime:
        """Return current time in IST."""
        return datetime.now(IST)

    @staticmethod
    def _is_market_open() -> bool:
        """True if IST time is Mon-Fri 9:15 AM - 3:30 PM, excluding NSE holidays."""
        now = datetime.now(IST)
        if now.weekday() >= 5:  # Saturday=5, Sunday=6
            return False
        # Check NSE holidays
        if (now.year, now.month, now.day) in NSE_HOLIDAYS_2026:
            return False
        market_open = now.replace(hour=MARKET_OPEN[0], minute=MARKET_OPEN[1], second=0, microsecond=0)
        market_close = now.replace(hour=MARKET_CLOSE[0], minute=MARKET_CLOSE[1], second=0, microsecond=0)
        return market_open <= now <= market_close

    @staticmethod
    def _is_expiry_day() -> bool:
        """True if today is Thursday (weekly expiry day)."""
        return datetime.now(IST).weekday() == 3  # Thursday

    # ── Control ──

    async def start(self):
        """Start the algo engine."""
        if self.state == AlgoState.RUNNING:
            return
        self.state = AlgoState.RUNNING
        self.positions.reset_daily()

        # ── Position recovery from AngelOne ──
        try:
            if self.client and self.client.is_connected:
                raw_positions = self.client.get_positions()
                recovered = 0
                if raw_positions:
                    from bs_algo.trading.position_manager import Position

                    # Get open trades from database to match
                    db_open_trades = self.db.get_trades(
                        paper=False, limit=100
                    )
                    db_by_symbol = {}
                    for t in db_open_trades:
                        if t.get("status") == "open" and t.get("trading_symbol"):
                            db_by_symbol[t["trading_symbol"]] = t

                    for p in raw_positions:
                        net_qty = int(p.get("netqty", p.get("quantity", 0)))
                        if net_qty == 0:
                            continue

                        trading_symbol = p.get("tradingsymbol", "")
                        symbol_token = str(p.get("symboltoken", ""))
                        direction = "BUY" if net_qty > 0 else "SELL"
                        entry_price = float(p.get("avgnetprice", p.get("buyavgprice", 0)))
                        option_type = p.get("optiontype", "CE")
                        strike_str = f"{p.get('strikeprice', '')} {option_type}"

                        # Try to match to existing database trade
                        db_trade = db_by_symbol.get(trading_symbol)
                        if db_trade:
                            trade_id = db_trade["id"]
                            sl_price = db_trade.get("sl_price", 0) or 0
                            tp_price = db_trade.get("tp_price", 0) or 0
                            signal_path = db_trade.get("signal_path", "recovered")
                            index_name = db_trade.get("index_name", p.get("symbolname", "UNKNOWN"))
                        else:
                            # No matching DB trade — create with negative ID to distinguish
                            trade_id = -abs(hash(trading_symbol)) % 100000
                            sl_price = 0
                            tp_price = 0
                            signal_path = "recovered_from_broker"
                            index_name = p.get("symbolname", p.get("tradingsymbol", "UNKNOWN"))

                        pos = Position(
                            trade_id=trade_id,
                            index_name=index_name,
                            strike=strike_str,
                            option_type=option_type,
                            direction=direction,
                            entry_price=entry_price,
                            sl_price=sl_price,
                            tp_price=tp_price,
                            quantity=abs(net_qty),
                            symbol_token=symbol_token,
                            trading_symbol=trading_symbol,
                            signal_path=signal_path,
                        )
                        self.positions.add_position(pos)

                        # Subscribe to price feed for recovered position
                        if self.executor.price_feed and symbol_token:
                            try:
                                self.executor.price_feed.subscribe([
                                    {"exchangeType": 2, "tokens": [symbol_token]}
                                ])
                            except Exception:
                                pass

                        recovered += 1
                    if recovered:
                        logger.info(f"Recovered {recovered} positions from AngelOne")
        except Exception as e:
            logger.warning(f"Position recovery failed: {e}")

        logger.info("Algo engine STARTED")
        self._loop_task = asyncio.create_task(self._run_loop())

    async def pause(self):
        """Pause — stop taking new signals but keep managing positions."""
        self.state = AlgoState.PAUSED
        logger.info("Algo engine PAUSED")

    async def resume(self):
        """Resume from paused state."""
        if self.state == AlgoState.PAUSED:
            self.state = AlgoState.RUNNING
            logger.info("Algo engine RESUMED")

    async def stop(self):
        """Stop the algo completely."""
        self.state = AlgoState.STOPPED
        if self._loop_task:
            self._loop_task.cancel()
            self._loop_task = None
        logger.info("Algo engine STOPPED")

    # ── Main Loop ──

    async def _run_loop(self):
        """Main signal loop — runs at candle interval."""
        while self.state != AlgoState.STOPPED:
            try:
                # ── Connection health check ──
                if self.client and hasattr(self.client, "ensure_connected"):
                    try:
                        connected = self.client.ensure_connected()
                        if connected is False:
                            if self.state == AlgoState.RUNNING:
                                await self.pause()
                                logger.warning("Connection lost — algo paused")
                                self._notify({"type": "alert", "message": "Broker connection lost — algo paused"})
                                self.notifier.notify_connection_lost()
                    except Exception as e:
                        logger.warning(f"Connection health check error: {e}")

                # ── Market close guard ──
                await self._check_market_close()

                if self.state == AlgoState.RUNNING:
                    await self._process_all_indices()
                elif self.state == AlgoState.PAUSED:
                    # Still update positions P&L even when paused
                    pass

                # Check SL/TP on active positions (always, even when paused)
                await self._check_positions()

                # Check daily loss limit
                await self._check_daily_loss_limit()

                # Wait for next candle interval — use shortest timeframe across all enabled indices
                indices = self.settings.get_tradeable_indices()
                if indices:
                    min_tf = min(int(cfg.get("timeframe", "5")) for cfg in indices.values())
                else:
                    min_tf = int(self.settings.get_setting("candle_timeframe", "5"))
                interval_seconds = max(min_tf * 60, 60)  # minimum 60 seconds
                await asyncio.sleep(interval_seconds)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Signal loop error: {e}", exc_info=True)
                await asyncio.sleep(10)

    async def _process_all_indices(self):
        """Process signals for all enabled tradeable indices."""
        if not self._is_market_open():
            logger.info("Market closed, skipping signal scan")
            return

        indices = self.settings.get_tradeable_indices()

        for i, (symbol, config) in enumerate(indices.items()):
            try:
                if i > 0:
                    await asyncio.sleep(5)  # Rate-limit protection between indices (AngelOne limits)
                await self._process_index(symbol, config)
            except Exception as e:
                logger.error(f"Error processing {symbol}: {e}", exc_info=True)

    async def _process_index(self, symbol: str, config: dict):
        """Process one index — fetch data, compute indicators, check signals."""
        timeframe = config.get("timeframe", self.settings.get_setting("candle_timeframe", "5"))
        interval = TIMEFRAME_MAP.get(timeframe, "FIVE_MINUTE")
        tf_minutes = int(timeframe) if timeframe != "1D" else 1440

        # Fetch candle data (500 candles for EMA200 warm-up)
        candles = await self._fetch_candles(symbol, config["exchange"], interval)
        if candles is None or len(candles) < 200:
            logger.warning(f"Insufficient candle data for {symbol}: {len(candles) if candles is not None else 0}")
            return

        df = self._candles_to_dataframe(candles)

        # Run all engines
        try:
            ind = self.indicators.compute(df, tf_minutes)
            ut = self.ut_bot.compute(df)
            ms = self.structure.compute(df, ind["atr_val"], ind["ema200"])
        except (KeyError, ValueError, TypeError) as e:
            logger.error(f"Engine compute error for {symbol}: {e}", exc_info=True)
            return

        # Confluence expects 4 separate dicts with specific keys
        # Add OHLCV data to indicators dict (confluence needs it)
        ind_for_conf = {**ind}
        ind_for_conf["close"] = df["close"].values
        ind_for_conf["open"] = df["open"].values
        ind_for_conf["high"] = df["high"].values
        ind_for_conf["low"] = df["low"].values
        ind_for_conf["volume"] = df["volume"].values

        # Map indicator keys to aliases confluence may expect
        # IndicatorEngine returns: fast_ema, mid_ema, ema50, ema200, rsi_val, atr_val, vwap_val
        # Confluence may look for either name via _get() fallbacks
        key_aliases = {
            "ema_fast": "fast_ema", "ema_mid": "mid_ema", "ema_slow": "ema50",
            "ema_htf": "ema200", "rsi": "rsi_val", "atr": "atr_val",
            "vwap": "vwap_val",
        }
        for alias, source in key_aliases.items():
            if source in ind_for_conf and alias not in ind_for_conf:
                ind_for_conf[alias] = ind_for_conf[source]
        # Ensure 'atr' key exists (some engines use 'atr', others use 'atr_val')
        if "atr" not in ind_for_conf and "atr_val" in ind_for_conf:
            ind_for_conf["atr"] = ind_for_conf["atr_val"]

        # Structure dict needs specific keys
        struct_for_conf = {**ms}

        # Price action data (already in ind from indicators engine)
        pa_for_conf = {k: ind[k] for k in ind if any(p in k for p in [
            "bull_ob", "bear_ob", "bull_fvg", "bear_fvg", "bull_liq", "bear_liq",
            "bull_rejection", "bear_rejection", "strong_bull", "strong_bear",
            "pa_score", "body_size", "upper_wick", "lower_wick", "total_range"
        ])}

        try:
            conf = self.confluence.compute(ind_for_conf, ut, struct_for_conf, pa_for_conf)
        except Exception as e:
            logger.error(f"Confluence compute error for {symbol}: {e}", exc_info=True)
            return

        # EntryEngine expects single-bar scalar dicts, extract last bar
        last_idx = len(df) - 1
        bar_data = {
            "close": float(df["close"].iloc[last_idx]),
            "open": float(df["open"].iloc[last_idx]),
            "high": float(df["high"].iloc[last_idx]),
            "low": float(df["low"].iloc[last_idx]),
        }

        def _last(series_or_val):
            if series_or_val is None:
                return 0.0
            # Handle booleans before any array check
            if isinstance(series_or_val, (bool, np.bool_)):
                return float(series_or_val)
            # pandas Series
            if hasattr(series_or_val, "iloc"):
                v = series_or_val.iloc[-1] if len(series_or_val) > 0 else 0.0
                if isinstance(v, (bool, np.bool_)):
                    return float(v)
                return float(v)
            # numpy array
            if isinstance(series_or_val, np.ndarray):
                if series_or_val.ndim == 0:
                    return float(series_or_val.item())
                if len(series_or_val) == 0:
                    return 0.0
                v = series_or_val.flat[-1]
                return float(v)
            # list or other sequence
            if hasattr(series_or_val, "__len__") and not isinstance(series_or_val, str):
                if len(series_or_val) == 0:
                    return 0.0
                return float(series_or_val[-1])
            return float(series_or_val)

        ind_last = {k: _last(v) for k, v in ind.items()}
        ut_last = {k: _last(v) for k, v in ut.items()}

        # Map indicator keys to what EntryEngine expects
        ind_last["fast_ema"] = ind_last.get("ema_fast", ind_last.get("fast_ema", 0))
        ind_last["mid_ema"] = ind_last.get("ema_mid", ind_last.get("mid_ema", 0))
        ind_last["ema50"] = ind_last.get("ema_slow", ind_last.get("ema50", 0))
        ind_last["atr_val"] = ind_last.get("atr", ind_last.get("atr_val", 0))
        ind_last["rsi_val"] = ind_last.get("rsi", ind_last.get("rsi_val", 0))
        ind_last["vwap_val"] = ind_last.get("vwap", ind_last.get("vwap_val", 0))
        # Recent swing low/high from last 10 bars
        if len(df) >= 10:
            ind_last["recent_swing_low"] = float(df["low"].iloc[-10:].min())
            ind_last["recent_swing_high"] = float(df["high"].iloc[-10:].max())
        else:
            ind_last["recent_swing_low"] = bar_data["low"]
            ind_last["recent_swing_high"] = bar_data["high"]

        try:
            entry = self.entry_engine.compute(bar_data, ind_last, ut_last)
        except Exception as e:
            logger.error(f"Entry engine error for {symbol}: {e}", exc_info=True)
            return

        # Store latest data for UI
        self.latest_data[symbol] = {
            "indicators": ind_last,
            "ut_bot": ut_last,
            "structure": {k: _last(v) if not isinstance(v, (str, bool)) else v for k, v in ms.items()},
            "confluence": {k: _last(v) if not isinstance(v, (str, bool)) else v for k, v in conf.items()},
            "entry": entry,
            "timestamp": datetime.now().isoformat(),
            "close_latest": bar_data["close"],
            "df": df,  # Store DataFrame for ticker prices
        }

        # Check for signals on last bar
        buy_signal = _last(conf.get("buy_signal", False))
        sell_signal = _last(conf.get("sell_signal", False))

        # ── Diagnostic logging ──
        bull_conf_score = _last(conf.get("bull_conf", 0))
        bear_conf_score = _last(conf.get("bear_conf", 0))
        bull_factors = _last(conf.get("bull_factors", 0))
        bear_factors = _last(conf.get("bear_factors", 0))
        bull_rr_raw = entry.get("bull_rr", 0)
        bear_rr_raw = entry.get("bear_rr", 0)
        signal_path = _last(conf.get("signal_path", 0))
        logger.info(
            f"[SCAN] {symbol}: buy={buy_signal} sell={sell_signal} | "
            f"bull_conf={bull_conf_score:.0f}% factors={bull_factors:.0f} rr={bull_rr_raw:.2f} | "
            f"bear_conf={bear_conf_score:.0f}% factors={bear_factors:.0f} rr={bear_rr_raw:.2f} | "
            f"path={signal_path:.0f} price={bar_data['close']:.2f}"
        )

        # R:R enforcement
        min_rr = self.settings.get_min_rr()
        if buy_signal:
            bull_rr = entry.get("bull_rr", 0)
            if bull_rr < min_rr:
                logger.info(f"[FILTER] {symbol} BUY rejected: R:R {bull_rr:.2f} < min {min_rr:.2f}")
                buy_signal = False

        if sell_signal:
            bear_rr = entry.get("bear_rr", 0)
            if bear_rr < min_rr:
                logger.info(f"[FILTER] {symbol} SELL rejected: R:R {bear_rr:.2f} < min {min_rr:.2f}")
                sell_signal = False

        # Max positions check
        max_positions = self.settings.get_setting("max_open_positions", 10)
        if self.positions.open_count >= max_positions:
            if buy_signal or sell_signal:
                logger.info(f"[FILTER] {symbol} signal ignored — max positions ({max_positions}) reached")
            return

        # Process signal
        if buy_signal:
            await self._handle_signal(symbol, config, "BUY", entry, conf)
        elif sell_signal:
            await self._handle_signal(symbol, config, "SELL", entry, conf)

    async def _handle_signal(
        self, symbol: str, config: dict, direction: str,
        entry_data: dict, conf_data: dict
    ):
        """Handle a new signal — either auto-execute or queue for confirmation."""
        # ── No new trades in last 15 minutes of market ──
        now_ist = self._ist_now()
        close_time = now_ist.replace(hour=15, minute=15, second=0, microsecond=0)
        if now_ist >= close_time:
            logger.info(f"Signal ignored — too close to market close ({symbol} {direction})")
            return

        if direction == "BUY":
            entry_price = float(entry_data.get("bull_entry", 0))
            sl_price = float(entry_data.get("bull_sl", 0))
            tp_price = float(entry_data.get("bull_tp", 0))
            rr = float(entry_data.get("bull_rr", 0))
            momentum = float(entry_data.get("bull_momentum", 0))
        else:
            entry_price = float(entry_data.get("bear_entry", 0))
            sl_price = float(entry_data.get("bear_sl", 0))
            tp_price = float(entry_data.get("bear_tp", 0))
            rr = float(entry_data.get("bear_rr", 0))
            momentum = float(entry_data.get("bear_momentum", 0))

        bull_conf = float(conf_data.get("bull_conf", 0)) if direction == "BUY" else float(conf_data.get("bear_conf", 0))
        factors = int(conf_data.get("bull_factors", 0)) if direction == "BUY" else int(conf_data.get("bear_factors", 0))
        signal_path = conf_data.get("signal_path", "unknown")

        signal_data = {
            "index_name": symbol,
            "direction": direction,
            "entry_price": round(entry_price, 2),
            "sl_price": round(sl_price, 2),
            "tp_price": round(tp_price, 2),
            "rr": round(rr, 2),
            "momentum": round(momentum, 2),
            "confluence_score": round(bull_conf, 1),
            "factor_count": factors,
            "signal_path": signal_path,
            "timestamp": datetime.now().isoformat(),
            "lots": config.get("lots", self.settings.get_setting("default_lots", 1)),
            "lot_size": config.get("lot_size", 25),
        }

        # Log signal
        self.db.insert_signal({
            "timestamp": signal_data["timestamp"],
            "index_name": symbol,
            "direction": direction,
            "signal_path": signal_path,
            "confluence_score": bull_conf,
            "factor_count": factors,
            "was_executed": 0,
            "was_skipped": 0,
        })

        logger.info(
            f"SIGNAL: {direction} {symbol} | Entry: {entry_price:.2f} | "
            f"SL: {sl_price:.2f} | TP: {tp_price:.2f} | RR: {rr:.1f} | "
            f"Conf: {bull_conf:.0f}% | Factors: {factors}"
        )

        # Notify UI
        self._notify(signal_data)
        self.notifier.notify_signal_detected(signal_data)

        # Auto-execute or queue
        auto_execute = self.settings.get_setting("auto_execute", False)
        if auto_execute:
            await self._execute_signal(signal_data, config)
        else:
            self.pending_signals.append(signal_data)

    async def _execute_signal(self, signal_data: dict, config: dict):
        """Execute a signal — select strike and place order."""
        # ── Theta decay protection on expiry day ──
        if self._is_expiry_day():
            now_ist = self._ist_now()
            two_hrs_before_close = now_ist.replace(hour=13, minute=30, second=0, microsecond=0)
            after_2pm = now_ist.replace(hour=14, minute=0, second=0, microsecond=0)
            if now_ist >= two_hrs_before_close:
                signal_data["warning"] = "Expiry day - high theta decay"
            if now_ist >= after_2pm:
                conf_score = signal_data.get("confluence_score", 0)
                if conf_score <= 70:
                    logger.info(
                        f"Signal skipped on expiry day after 2 PM — confluence {conf_score:.1f}% <= 70 "
                        f"({signal_data.get('index_name', '')} {signal_data.get('direction', '')})"
                    )
                    return

        try:
            # Get option chain and select strike
            spot_price = signal_data["entry_price"]

            if self.client and self.client.is_connected:
                # Calculate nearest expiry and days to expiry
                nearest_expiry, dte = self._get_nearest_expiry(
                    signal_data["index_name"],
                    config.get("expiry_preference", "weekly")
                )

                chain = self.client.get_option_chain(
                    signal_data["index_name"],
                    config["exchange"],
                    nearest_expiry,
                )
                strike = self.options.select_strike(
                    spot_price, chain if isinstance(chain, list) else [],
                    signal_data["direction"],
                    max(dte, 1),  # At least 1 DTE for Greeks calculation
                )
            else:
                # Paper mode without connection — create synthetic strike
                strike = self._create_synthetic_strike(signal_data)

            if not strike:
                logger.warning(f"No suitable strike found for {signal_data['index_name']}")
                return

            position = self.executor.execute_signal(
                index_name=signal_data["index_name"],
                direction=signal_data["direction"],
                strike_data=strike,
                entry_price=signal_data["entry_price"],
                sl_price=signal_data["sl_price"],
                tp_price=signal_data["tp_price"],
                lots=signal_data["lots"],
                lot_size=signal_data["lot_size"],
                signal_path=signal_data["signal_path"],
                confluence_score=signal_data["confluence_score"],
                factor_count=signal_data["factor_count"],
            )

            if position:
                # Update signal as executed
                logger.info(f"Signal executed: {signal_data['direction']} {signal_data['index_name']}")
                self.notifier.notify_trade_executed(signal_data)
        except Exception as e:
            logger.error(f"Signal execution error: {e}", exc_info=True)

    def _get_nearest_expiry(self, index_name: str, preference: str = "weekly") -> tuple:
        """Calculate nearest expiry date and days to expiry.

        Indian index options expiry schedule:
        - NIFTY: Every Thursday (weekly)
        - BANKNIFTY: Every Wednesday (weekly)
        - FINNIFTY: Every Tuesday (weekly)
        - MIDCPNIFTY: Every Monday (weekly)
        - Monthly: Last Thursday of month

        Returns: (expiry_date_str "YYYY-MM-DD", days_to_expiry int)
        """
        from datetime import date

        today = self._ist_now().date()

        # Weekly expiry day of week: Mon=0, Tue=1, Wed=2, Thu=3
        expiry_days = {
            "NIFTY": 3,       # Thursday
            "BANKNIFTY": 2,   # Wednesday
            "FINNIFTY": 1,    # Tuesday
            "MIDCPNIFTY": 0,  # Monday
            "SENSEX": 4,      # Friday (BSE)
        }

        if preference == "monthly":
            # Find last Thursday of current month
            import calendar
            year, month = today.year, today.month
            # Get last day of month
            last_day = calendar.monthrange(year, month)[1]
            last_date = date(year, month, last_day)
            # Walk back to find last Thursday
            while last_date.weekday() != 3:
                last_date -= timedelta(days=1)
            if last_date < today:
                # Move to next month
                if month == 12:
                    year, month = year + 1, 1
                else:
                    month += 1
                last_day = calendar.monthrange(year, month)[1]
                last_date = date(year, month, last_day)
                while last_date.weekday() != 3:
                    last_date -= timedelta(days=1)
            dte = (last_date - today).days
            return last_date.strftime("%Y-%m-%d"), dte

        # Weekly expiry
        target_weekday = expiry_days.get(index_name, 3)  # Default Thursday
        days_ahead = target_weekday - today.weekday()
        if days_ahead < 0:
            days_ahead += 7
        elif days_ahead == 0:
            # It's expiry day — use today if before 3:30 PM, else next week
            now = self._ist_now()
            if now.hour >= 15 and now.minute >= 30:
                days_ahead = 7

        expiry_date = today + timedelta(days=days_ahead)
        dte = (expiry_date - today).days

        # For next_weekly preference, skip to the week after
        if preference == "next_weekly":
            expiry_date += timedelta(days=7)
            dte += 7

        return expiry_date.strftime("%Y-%m-%d"), dte

    def _create_synthetic_strike(self, signal_data: dict) -> dict:
        """Create a synthetic strike for paper trading without API connection."""
        price = signal_data["entry_price"]
        option_type = "CE" if signal_data["direction"] == "BUY" else "PE"
        index_name = signal_data["index_name"]
        # Round to nearest 50 for Nifty, 100 for Bank Nifty
        step = 100 if "BANK" in index_name else 50

        # If price looks like an index price (>1000), derive option price
        # If price is already option-level (<1000), use it directly
        if price > 1000:
            strike_price = round(price / step) * step
            option_ltp = round(price * 0.01, 2)
        else:
            # Price is already an option price
            index_approx = {"NIFTY": 23500, "BANKNIFTY": 49800, "FINNIFTY": 23000, "MIDCPNIFTY": 12000}
            idx_price = index_approx.get(index_name, 23500)
            strike_price = round(idx_price / step) * step
            option_ltp = price

        return {
            "strike_price": strike_price,
            "option_type": option_type,
            "ltp": option_ltp,
            "symbol": f"{signal_data['index_name']}{strike_price}{option_type}",
            "token": "0",
            "delta": 0.50 if option_type == "CE" else -0.50,
            "theta": -5.0,
            "gamma": 0,
            "vega": 0,
            "iv": 0,
            "open_interest": 10000,
        }

    async def confirm_signal(self, signal_index: int) -> bool:
        """Confirm a pending signal for execution."""
        with self._signal_lock:
            if signal_index < len(self.pending_signals):
                signal = self.pending_signals.pop(signal_index)
            else:
                return False
        config = self.settings.indices.get(signal["index_name"], {})
        await self._execute_signal(signal, config)
        return True

    async def skip_signal(self, signal_index: int):
        """Skip a pending signal."""
        with self._signal_lock:
            if signal_index < len(self.pending_signals):
                signal = self.pending_signals.pop(signal_index)
                logger.info(f"Signal skipped: {signal['direction']} {signal['index_name']}")

    def _generate_daily_summary(self) -> dict:
        """Generate end-of-day summary data."""
        from datetime import date
        today = date.today().isoformat()

        signals = self.db.get_todays_signals()
        trades = self.db.get_todays_trades()

        buy_count = sum(1 for s in signals if s.get("direction") == "BUY")
        sell_count = sum(1 for s in signals if s.get("direction") == "SELL")

        pnls = [t.get("pnl", 0) for t in trades]
        wins = sum(1 for t in trades if t.get("result") == "win")
        losses = sum(1 for t in trades if t.get("result") == "loss")
        net_pnl = sum(pnls) if pnls else 0
        best = max(pnls) if pnls else 0
        worst = min(pnls) if pnls else 0

        mode = self.settings.get_setting("mode", "Swing")
        indices = [v["name"] for v in self.settings.get_enabled_indices().values()]

        return {
            "date": today,
            "signals": {"total": len(signals), "buy": buy_count, "sell": sell_count},
            "trades": {"total": len(trades), "wins": wins, "losses": losses},
            "pnl": {"net": float(net_pnl), "best_trade": best, "worst_trade": worst, "currency": "INR"},
            "mode": mode,
            "indices_active": indices,
        }

    def _save_daily_summary(self, summary: dict):
        """Save daily summary to JSON log file."""
        import json as json_mod
        logs_dir = os.path.join(self.data_dir, "logs")
        os.makedirs(logs_dir, exist_ok=True)
        path = os.path.join(logs_dir, f"daily_summary_{summary['date']}.json")
        with open(path, "w") as f:
            json_mod.dump(summary, f, indent=2)
        logger.info(f"Daily summary saved to {path}")

    async def _check_market_close(self):
        """Market close handling — warn at 3:25 PM, stop scanning after 3:30 PM.
        Auto-exit is optional (controlled by settings)."""
        now_ist = self._ist_now()
        hm = (now_ist.hour, now_ist.minute)

        if hm == (15, 25):
            logger.warning("Market closing in 5 minutes")
            self._notify({"type": "alert", "message": "Market closing in 5 minutes"})
            self.notifier.notify_market_closing()

        if hm >= (15, 29) and hm < (15, 30):
            # Only auto-exit if user has enabled it in settings
            auto_exit = self.settings.get_setting("auto_exit_at_close", False)
            if auto_exit and self.positions.open_count > 0:
                logger.warning("Auto-exit enabled — exiting all positions at market close")
                self.executor.exit_all_positions(reason="market_close")
                self._notify({"type": "alert", "message": "All positions exited — market close"})
            elif self.positions.open_count > 0:
                logger.info(f"Market closing — {self.positions.open_count} positions will carry forward (auto-exit OFF)")
                self._notify({"type": "alert", "message": f"{self.positions.open_count} position(s) will carry forward overnight"})

        if hm >= (15, 30):
            if self.state != AlgoState.STOPPED:
                logger.info("Market closed — stopping algo (positions remain if any)")
                # Generate and dispatch daily summary
                try:
                    summary = self._generate_daily_summary()
                    self._save_daily_summary(summary)
                    self.notifier.notify_daily_summary(summary)
                except Exception as e:
                    logger.error(f"Daily summary failed: {e}")
                await self.stop()

                # Schedule server shutdown at 3:35 PM if auto-started
                auto_stop = self.settings.get_setting("auto_stop", True)
                if auto_stop:
                    try:
                        import bs_algo.web.app as web_app
                        if getattr(web_app, "is_scheduled", False):
                            server = getattr(web_app, "uvicorn_server", None)
                            if server:
                                logger.info("Auto-stop: shutting down server in 5 minutes")
                                asyncio.get_running_loop().call_later(
                                    300,  # 5 minutes = 300 seconds
                                    self._trigger_shutdown, server
                                )
                    except Exception as e:
                        logger.error(f"Auto-stop scheduling failed: {e}")

    @staticmethod
    def _trigger_shutdown(server):
        """Set uvicorn server to exit."""
        logger = logging.getLogger("bs_algo.engine")
        logger.info("Auto-stop: shutting down server now")
        server.should_exit = True

    async def _check_positions(self):
        """Check SL/TP on all active positions."""
        for trade_id, pos in list(self.positions.positions.items()):
            exit_reason = pos.check_sl_tp(pos.current_ltp)
            if exit_reason:
                self.executor.exit_position(trade_id, exit_reason)
                if exit_reason in ("sl_hit", "trailing_sl"):
                    self.notifier.notify_stop_loss_hit({"index_name": pos.index_name, "pnl": getattr(pos, "pnl", 0)})
                elif exit_reason == "tp_hit":
                    self.notifier.notify_target_hit({"index_name": pos.index_name, "pnl": getattr(pos, "pnl", 0)})

            # Trailing stop (recalculate on each candle)
            if self.settings.get_setting("use_trailing", True):
                # Simple ATR-based trailing
                data = self.latest_data.get(pos.index_name, {})
                if data and "indicators" in data:
                    atr = data["indicators"].get("atr_val", data["indicators"].get("atr_latest", 0))
                    if hasattr(atr, '__len__'):
                        atr = float(atr.iloc[-1]) if len(atr) > 0 else 0
                    multiplier = self.settings.get_setting("atr_multi", 2.5)
                    if atr > 0:
                        if pos.direction == "BUY":
                            new_sl = pos.current_ltp - atr * multiplier
                        else:
                            new_sl = pos.current_ltp + atr * multiplier
                        self.executor.update_trailing_sl(trade_id, new_sl)

    async def _check_daily_loss_limit(self):
        """Auto-pause if daily loss limit exceeded."""
        max_loss = self.settings.get_setting("max_daily_loss", 10000)
        if self.positions.total_pnl_today < -max_loss:
            if self.state == AlgoState.RUNNING:
                await self.pause()
                logger.warning(
                    f"DAILY LOSS LIMIT hit ({self.positions.total_pnl_today:.2f}). "
                    f"Algo paused."
                )
                self._notify({
                    "type": "alert",
                    "message": f"Daily loss limit exceeded: ₹{abs(self.positions.total_pnl_today):.0f}",
                })
                self.notifier.notify_daily_loss_limit(abs(self.positions.total_pnl_today))

    async def _fetch_candles(self, symbol: str, exchange: str, interval: str) -> list:
        """Fetch historical candle data from AngelOne."""
        if not self.client or not self.client.is_connected:
            return []

        # Calculate date range (500 candles) — use IST for Indian market
        # Market hours: 9:15–15:30 = 375 minutes/day
        # Must go back enough calendar days to cover 500 candles including non-market hours/weekends
        to_date = self._ist_now()
        minute_map = {"ONE": 1, "THREE": 3, "FIVE": 5, "FIFTEEN": 15, "THIRTY": 30}
        if "MINUTE" in interval:
            word = interval.split("_")[0]
            minutes_per_candle = int(word) if word.isdigit() else minute_map.get(word, 5)
            candles_per_day = 375 // minutes_per_candle  # market minutes per day
            days_needed = max(3, (500 // candles_per_day) + 2)  # +2 for weekends/holidays
            from_date = to_date - timedelta(days=days_needed)
        elif interval == "ONE_HOUR":
            from_date = to_date - timedelta(days=90)
        else:
            from_date = to_date - timedelta(days=500)

        # Get symbol token for candle data
        # Use NFO futures for index symbols (has real volume data)
        # Fall back to NSE spot index if futures lookup fails
        symbol_token, use_exchange = self._resolve_candle_token(symbol, exchange)
        if not symbol_token:
            logger.warning(f"No token found for {symbol}")
            return []
        exchange = use_exchange  # may have switched to NFO

        logger.debug(
            f"Fetching candles: {symbol} token={symbol_token} "
            f"interval={interval} from={from_date.strftime('%Y-%m-%d %H:%M')} "
            f"to={to_date.strftime('%Y-%m-%d %H:%M')}"
        )

        candles = self.client.get_candle_data(
            symbol_token=symbol_token,
            exchange=exchange,
            interval=interval,
            from_date=from_date.strftime("%Y-%m-%d %H:%M"),
            to_date=to_date.strftime("%Y-%m-%d %H:%M"),
        )
        logger.info(f"Candles fetched for {symbol}: {len(candles) if candles else 0}")
        return candles

    def _candles_to_dataframe(self, candles: list) -> pd.DataFrame:
        """Convert AngelOne candle data to pandas DataFrame."""
        if not candles:
            return pd.DataFrame()

        df = pd.DataFrame(candles, columns=["datetime", "open", "high", "low", "close", "volume"])
        df["datetime"] = pd.to_datetime(df["datetime"])
        for col in ["open", "high", "low", "close"]:
            df[col] = df[col].astype(float)
        df["volume"] = df["volume"].astype(int)
        df = df.sort_values("datetime").reset_index(drop=True)
        return df

    def _resolve_candle_token(self, symbol: str, exchange: str) -> tuple:
        """Resolve the best symbol token for candle data.

        For index symbols (NIFTY, BANKNIFTY, etc.), use NFO futures
        because they have real volume data. Falls back to NSE spot index.

        Returns (symbol_token, exchange) tuple.
        """
        from bs_algo.config.settings_manager import INDEX_TOKENS

        # Check if we already resolved this symbol
        cache_key = f"resolved_{symbol}"
        if cache_key in self._token_cache:
            return self._token_cache[cache_key]

        # For index symbols, try NFO futures first (has volume)
        if symbol in INDEX_TOKENS:
            try:
                fut_token = self._find_futures_token(symbol)
                if fut_token:
                    result = (fut_token, "NFO")
                    self._token_cache[cache_key] = result
                    logger.info(f"Using NFO futures for {symbol}: token={fut_token}")
                    return result
            except Exception as e:
                logger.warning(f"Failed to find futures token for {symbol}: {e}")

            # Fallback to spot index (no volume)
            result = (INDEX_TOKENS[symbol], exchange)
            self._token_cache[cache_key] = result
            logger.info(f"Using spot index for {symbol}: token={INDEX_TOKENS[symbol]} (no volume)")
            return result

        # Non-index symbols: use searchScrip
        token_info = self.client.search_symbol(exchange, symbol) if self.client else {}
        if token_info:
            result = (token_info.get("symboltoken", ""), exchange)
            self._token_cache[cache_key] = result
            return result

        return ("", exchange)

    def _find_futures_token(self, symbol: str) -> str:
        """Find the current month futures contract token for an index symbol."""
        if not self.client:
            return ""

        # Try searchScrip for nearest futures contract
        try:
            # AngelOne searchScrip can find futures with "FUT" suffix
            result = self.client.smart_api.searchScrip("NFO", f"{symbol} FUT")
            if result and result.get("status") and result.get("data"):
                # Filter for FUTIDX type and find nearest expiry
                futures = [
                    s for s in result["data"]
                    if "FUT" in s.get("tradingsymbol", "")
                    and s.get("instrumenttype", "") in ("FUTIDX", "")
                ]
                if futures:
                    # First result is usually the nearest expiry
                    token = futures[0].get("symboltoken", "")
                    logger.info(f"Found futures: {futures[0].get('tradingsymbol', '')} token={token}")
                    return token
        except Exception as e:
            logger.warning(f"searchScrip for {symbol} futures failed: {e}")

        return ""

    def get_market_sentiment(self) -> dict:
        """Get market sentiment for Nifty, Bank Nifty, Sensex."""
        sentiment = {}
        for symbol in ["NIFTY", "BANKNIFTY", "SENSEX"]:
            data = self.latest_data.get(symbol, {})
            if data and "indicators" in data:
                ind = data["indicators"]
                def _last(val, default=0):
                    """Extract last value from Series/array or return scalar."""
                    if hasattr(val, 'iloc'):
                        return float(val.iloc[-1]) if len(val) > 0 else default
                    if hasattr(val, '__len__') and not isinstance(val, str):
                        return float(val[-1]) if len(val) > 0 else default
                    return float(val) if val else default

                ema9 = _last(ind.get("fast_ema", ind.get("ema_fast_latest", 0)))
                ema21 = _last(ind.get("mid_ema", ind.get("ema_mid_latest", 0)))
                ema50 = _last(ind.get("ema50", ind.get("ema_slow_latest", 0)))
                ema200 = _last(ind.get("ema200", ind.get("ema_htf_latest", 0)))
                close = _last(ind.get("close", ind.get("close_latest", 0)))

                strong_bull = ema9 > ema21 and close > ema50 and close > ema200
                strong_bear = ema9 < ema21 and close < ema50 and close < ema200
                bull = ema9 > ema21 and close > ema50
                bear = ema9 < ema21 and close < ema50

                if strong_bull:
                    text, code = "STRONG BULL", 2
                elif strong_bear:
                    text, code = "STRONG BEAR", -2
                elif bull:
                    text, code = "BULLISH", 1
                elif bear:
                    text, code = "BEARISH", -1
                else:
                    text, code = "NEUTRAL", 0

                sentiment[symbol] = {"text": text, "code": code}
            else:
                sentiment[symbol] = {"text": "NO DATA", "code": 0}

        # Overall
        total = sum(s["code"] for s in sentiment.values())
        if total >= 4:
            overall = "STRONG BULL"
        elif total >= 2:
            overall = "BULLISH"
        elif total <= -4:
            overall = "STRONG BEAR"
        elif total <= -2:
            overall = "BEARISH"
        else:
            overall = "NEUTRAL"

        sentiment["overall"] = {"text": overall, "code": total}
        return sentiment

    def get_index_tickers(self) -> list:
        """Get ticker data for all indices with latest prices and sentiment."""
        tickers = []
        indices = self.settings.get_enabled_indices()
        for symbol, config in indices.items():
            if not config.get("enabled", False):
                continue
            data = self.latest_data.get(symbol, {})
            ticker = {"name": symbol, "price": 0, "open": 0, "change_pct": 0, "sentiment": "NO DATA", "code": 0}

            if data and "df" in data and len(data["df"]) > 0:
                df = data["df"]
                ticker["price"] = float(df["close"].iloc[-1])
                ticker["open"] = float(df["open"].iloc[0])
                if ticker["open"] > 0:
                    ticker["change_pct"] = ((ticker["price"] - ticker["open"]) / ticker["open"]) * 100

            if data and "indicators" in data:
                ind = data["indicators"]
                def _last(val, default=0):
                    if hasattr(val, 'iloc'):
                        return float(val.iloc[-1]) if len(val) > 0 else default
                    if hasattr(val, '__len__') and not isinstance(val, str):
                        return float(val[-1]) if len(val) > 0 else default
                    return float(val) if val else default

                ema9 = _last(ind.get("fast_ema", ind.get("ema_fast", 0)))
                ema21 = _last(ind.get("mid_ema", ind.get("ema_mid", 0)))
                close = _last(ind.get("close", 0))
                ema50 = _last(ind.get("ema50", ind.get("ema_slow", 0)))
                ema200 = _last(ind.get("ema200", ind.get("ema_htf", 0)))

                if ema9 > ema21 and close > ema50 and close > ema200:
                    ticker["sentiment"], ticker["code"] = "STRONG BULL", 2
                elif ema9 < ema21 and close < ema50 and close < ema200:
                    ticker["sentiment"], ticker["code"] = "STRONG BEAR", -2
                elif ema9 > ema21 and close > ema50:
                    ticker["sentiment"], ticker["code"] = "BULLISH", 1
                elif ema9 < ema21 and close < ema50:
                    ticker["sentiment"], ticker["code"] = "BEARISH", -1
                else:
                    ticker["sentiment"], ticker["code"] = "NEUTRAL", 0

            tickers.append(ticker)
        return tickers
