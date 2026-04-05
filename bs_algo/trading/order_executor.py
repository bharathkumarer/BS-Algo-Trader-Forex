"""
Order executor — routes orders to live (AngelOne) or paper trade engine.
Handles the full order lifecycle: entry, SL placement, trailing, exit.
"""
import logging
import time
from datetime import datetime
from typing import Optional

from bs_algo.broker.angel_client import AngelClient
from bs_algo.broker.option_chain import OptionChainAnalyzer
from bs_algo.trading.position_manager import Position, PositionManager
from bs_algo.db.database import Database

logger = logging.getLogger("bs_algo.trading")

MAX_SL_RETRIES = 3


class OrderExecutor:
    """Executes trades in live or paper mode."""

    def __init__(
        self,
        angel_client: AngelClient,
        position_manager: PositionManager,
        database: Database,
        is_paper: bool = True,
        settings=None,
    ):
        self.client = angel_client
        self.positions = position_manager
        self.db = database
        self.is_paper = is_paper
        self.settings = settings
        self.price_feed = None  # Set after init
        self.paper_balance = 1000000  # Default Rs.10,00,000
        self.paper_used_margin = 0.0  # Currently locked in open positions

    def _get_setting(self, key, default=None):
        if self.settings:
            return self.settings.get_setting(key, default)
        return default

    def set_mode(self, is_paper: bool):
        """Switch between paper and live mode."""
        self.is_paper = is_paper
        if is_paper:
            self.paper_balance = self._get_setting("paper_balance", 1000000)
            self.paper_used_margin = 0.0
        logger.info(f"Trading mode: {'PAPER' if is_paper else 'LIVE'}")

    def execute_signal(
        self,
        index_name: str,
        direction: str,
        strike_data: dict,
        entry_price: float,
        sl_price: float,
        tp_price: float,
        lots: int,
        lot_size: int,
        signal_path: str = "",
        confluence_score: float = 0,
        factor_count: int = 0,
        db_signal_id: int = None,
    ) -> Optional[Position]:
        """Execute a trade signal.

        Args:
            index_name: e.g., "NIFTY"
            direction: "BUY" or "SELL"
            strike_data: From OptionChainAnalyzer.select_strike()
            entry_price: Calculated entry price from smart entry engine
            sl_price: Stop loss price
            tp_price: Take profit price
            lots: Number of lots
            lot_size: Lot size for this index
            signal_path: Which signal path triggered
            confluence_score: Confluence score at signal time
            factor_count: Factor count at signal time

        Returns:
            Position object if successful, None if failed.
        """
        quantity = lots * lot_size
        option_type = strike_data["option_type"]
        strike = f"{int(strike_data['strike_price'])} {option_type}"
        trading_symbol = strike_data.get("symbol", "")
        symbol_token = strike_data.get("token", "")

        # Record trade in database
        trade_data = {
            "timestamp": datetime.now().isoformat(),
            "index_name": index_name,
            "strike": strike,
            "option_type": option_type,
            "direction": direction,
            "signal_path": signal_path,
            "entry_price": strike_data["ltp"],  # Use option LTP as entry
            "quantity": quantity,
            "sl_price": sl_price,
            "tp_price": tp_price,
            "confluence_score": confluence_score,
            "factor_count": factor_count,
            "delta_at_entry": strike_data.get("delta", 0),
            "theta_at_entry": strike_data.get("theta", 0),
            "status": "open",
            "account_id": self.client.client_id if self.client else None,
        }

        # Signal snapshot logging
        logger.info(f"EXECUTING: {direction} {index_name} | Strike: {strike_data['strike_price']} {strike_data['option_type']} | "
                    f"Entry: {entry_price:.2f} | SL: {sl_price:.2f} | TP: {tp_price:.2f} | "
                    f"Delta: {strike_data.get('delta', 0)} | Theta: {strike_data.get('theta', 0)} | "
                    f"Confluence: {confluence_score:.1f}% | Factors: {factor_count} | Path: {signal_path}")

        # ── Per-trade max loss check ──
        max_loss_per_trade = self._get_setting("max_loss_per_trade", 0)
        if max_loss_per_trade > 0:
            risk_per_trade = abs(entry_price - sl_price) * quantity
            if risk_per_trade > max_loss_per_trade:
                logger.warning(
                    f"TRADE REJECTED: Risk Rs.{risk_per_trade:.0f} exceeds max loss per trade Rs.{max_loss_per_trade:.0f} "
                    f"({direction} {index_name})"
                )
                return None

        # ── Margin/Funds check ──
        required_margin = strike_data["ltp"] * quantity
        if self.is_paper:
            available = self.paper_balance - self.paper_used_margin
            if required_margin > available:
                logger.warning(
                    f"TRADE REJECTED: Insufficient paper funds. Required: Rs.{required_margin:.0f}, "
                    f"Available: Rs.{available:.0f}"
                )
                return None
            return self._execute_paper(trade_data, strike_data, quantity, sl_price, tp_price, db_signal_id)
        else:
            # Check real margin from AngelOne
            if self.client and self.client.is_connected:
                funds = self.client.get_funds()
                available = funds.get("available_margin", 0)
                if required_margin > available:
                    logger.warning(
                        f"TRADE REJECTED: Insufficient funds. Required: Rs.{required_margin:.0f}, "
                        f"Available: Rs.{available:.0f}"
                    )
                    return None
            return self._execute_live(trade_data, strike_data, quantity, sl_price, tp_price, db_signal_id)

    def _execute_paper(
        self, trade_data: dict, strike_data: dict, quantity: int,
        sl_price: float, tp_price: float, db_signal_id: int = None
    ) -> Optional[Position]:
        """Paper trade — record locally, no API calls."""
        trade_id = self.db.insert_trade(trade_data, paper=True)

        position = Position(
            trade_id=trade_id,
            index_name=trade_data["index_name"],
            strike=trade_data["strike"],
            option_type=trade_data["option_type"],
            direction=trade_data["direction"],
            entry_price=trade_data["entry_price"],
            sl_price=sl_price,
            tp_price=tp_price,
            quantity=quantity,
            symbol_token=strike_data.get("token", ""),
            trading_symbol=strike_data.get("symbol", ""),
            signal_path=trade_data["signal_path"],
            confluence_score=trade_data["confluence_score"],
            factor_count=trade_data["factor_count"],
            delta=strike_data.get("delta", 0),
            theta=strike_data.get("theta", 0),
            is_paper=True,
            db_signal_id=db_signal_id,
        )

        self.positions.add_position(position)

        # Subscribe to price feed for paper position (real prices when connected)
        if self.price_feed and position.symbol_token and position.symbol_token != "0":
            try:
                self.price_feed.subscribe([
                    {"exchangeType": 2, "tokens": [position.symbol_token]}
                ])
            except Exception:
                pass

        # Lock margin for paper trade
        margin_used = trade_data["entry_price"] * quantity
        self.paper_used_margin += margin_used
        logger.info(
            f"PAPER TRADE: {trade_data['direction']} {trade_data['strike']} @ {trade_data['entry_price']} | "
            f"Margin locked: Rs.{margin_used:.0f} | Available: Rs.{self.paper_balance - self.paper_used_margin:.0f}"
        )
        return position

    def _execute_live(
        self, trade_data: dict, strike_data: dict, quantity: int,
        sl_price: float, tp_price: float, db_signal_id: int = None
    ) -> Optional[Position]:
        """Live trade — place real orders via AngelOne."""
        if not self.client or not self.client.is_connected:
            logger.error("Cannot execute: AngelOne not connected")
            return None

        # Place main order with retry logic (up to 3 attempts)
        transaction = "BUY" if trade_data["direction"] == "BUY" else "SELL"
        result = None
        max_attempts = 3

        for attempt in range(max_attempts):
            result = self.client.place_order(
                symbol_token=strike_data.get("token", ""),
                exchange="NFO",
                transaction_type=transaction,
                order_type="MARKET",
                quantity=quantity,
                trading_symbol=strike_data.get("symbol", ""),
            )
            if result["status"]:
                break
            if attempt < max_attempts - 1:
                logger.warning(f"Order attempt {attempt + 1} failed: {result['message']} — retrying in 1s")
                time.sleep(1)
            else:
                logger.error(f"Order FAILED after {max_attempts} attempts: {result['message']}")
                return None

        order_id = result["order_id"]
        logger.info(f"LIVE ORDER placed: {order_id}")

        # Slippage tracking — check fill price after brief delay
        slippage = 0.0
        actual_fill = trade_data["entry_price"]
        try:
            time.sleep(1)
            order_book = self.client.get_order_book()
            if order_book:
                for order in order_book:
                    if str(order.get("orderid", "")) == str(order_id):
                        actual_fill = float(order.get("averageprice", 0) or order.get("price", 0))
                        break
            expected_entry = trade_data["entry_price"]
            slippage = actual_fill - expected_entry
            logger.info(f"SLIPPAGE: expected={expected_entry:.2f} actual={actual_fill:.2f} slip={slippage:.2f}")
            trade_data["slippage"] = slippage
            trade_data["actual_fill_price"] = actual_fill
        except Exception as e:
            logger.warning(f"Slippage check failed: {e}")

        # Record in database
        trade_id = self.db.insert_trade(trade_data, paper=False)

        # Place SL order
        sl_transaction = "SELL" if transaction == "BUY" else "BUY"
        sl_order_id = None

        for attempt in range(MAX_SL_RETRIES):
            sl_result = self.client.place_stoploss_order(
                symbol_token=strike_data.get("token", ""),
                exchange="NFO",
                transaction_type=sl_transaction,
                quantity=quantity,
                trigger_price=sl_price,
                # SL SELL: limit BELOW trigger (sell at worst this price)
                # SL BUY: limit ABOVE trigger (buy at worst this price)
                price=round(sl_price * (0.98 if sl_transaction == "SELL" else 1.02), 2),
                trading_symbol=strike_data.get("symbol", ""),
            )
            if sl_result["status"]:
                sl_order_id = sl_result["order_id"]
                logger.info(f"SL order placed: {sl_order_id}")
                break
            else:
                logger.warning(f"SL order attempt {attempt + 1} failed: {sl_result['message']}")
                time.sleep(1)

        if not sl_order_id:
            logger.error("SL ORDER FAILED after retries — exiting position for safety")
            # SAFETY: Exit the main order immediately — never hold a naked position
            exit_tx = "SELL" if transaction == "BUY" else "BUY"
            self.client.place_order(
                symbol_token=strike_data.get("token", ""),
                exchange="NFO",
                transaction_type=exit_tx,
                order_type="MARKET",
                quantity=quantity,
                trading_symbol=strike_data.get("symbol", ""),
            )
            self.db.close_trade(trade_id, trade_data["entry_price"], "sl_placement_failed", paper=False)
            return None

        position = Position(
            trade_id=trade_id,
            index_name=trade_data["index_name"],
            strike=trade_data["strike"],
            option_type=trade_data["option_type"],
            direction=trade_data["direction"],
            entry_price=trade_data["entry_price"],
            sl_price=sl_price,
            tp_price=tp_price,
            quantity=quantity,
            symbol_token=strike_data.get("token", ""),
            trading_symbol=strike_data.get("symbol", ""),
            sl_order_id=sl_order_id,
            signal_path=trade_data["signal_path"],
            confluence_score=trade_data["confluence_score"],
            factor_count=trade_data["factor_count"],
            delta=strike_data.get("delta", 0),
            theta=strike_data.get("theta", 0),
            is_paper=False,
            db_signal_id=db_signal_id,
        )

        self.positions.add_position(position)

        # Subscribe to live price feed for this option token
        if self.price_feed and position.symbol_token:
            try:
                self.price_feed.subscribe([
                    {"exchangeType": 2, "tokens": [position.symbol_token]}
                ])
                logger.info(f"Subscribed to price feed for token {position.symbol_token}")
            except Exception as e:
                logger.warning(f"Failed to subscribe to price feed: {e}")

        return position

    def exit_position(self, trade_id: int, reason: str = "manual_exit") -> float:
        """Exit a position. Returns P&L."""
        position = self.positions.get_position(trade_id)
        if not position:
            logger.warning(f"Position {trade_id} not found")
            return 0

        exit_price = position.current_ltp

        if not position.is_paper and self.client and self.client.is_connected:
            # Cancel SL order first
            if position.sl_order_id:
                self.client.cancel_order(position.sl_order_id, "STOPLOSS")

            # Place exit order
            exit_transaction = "SELL" if position.direction == "BUY" else "BUY"
            result = self.client.place_order(
                symbol_token=position.symbol_token,
                exchange="NFO",
                transaction_type=exit_transaction,
                order_type="MARKET",
                quantity=position.quantity,
                trading_symbol=position.trading_symbol,
            )
            if not result["status"]:
                logger.error(f"Exit order failed: {result['message']}")
                return 0

            # Fetch actual fill price from order book
            try:
                time.sleep(1)
                order_book = self.client.get_order_book()
                if order_book:
                    exit_order_id = result.get("order_id", "")
                    for order in order_book:
                        if str(order.get("orderid", "")) == str(exit_order_id):
                            actual_fill = float(order.get("averageprice", 0) or order.get("price", 0))
                            if actual_fill > 0:
                                exit_price = actual_fill
                                logger.info(f"Exit fill price: {exit_price:.2f}")
                            break
            except Exception as e:
                logger.warning(f"Could not fetch exit fill price: {e}")

        # Close in database
        pnl = self.db.close_trade(
            trade_id, exit_price, reason, paper=position.is_paper
        )

        # Release paper margin and apply P&L to paper balance
        if position.is_paper:
            margin_locked = position.entry_price * position.quantity
            self.paper_used_margin = max(0, self.paper_used_margin - margin_locked)
            self.paper_balance += pnl
            logger.info(
                f"PAPER EXIT: P&L Rs.{pnl:.2f} | Balance: Rs.{self.paper_balance:.0f} | "
                f"Available: Rs.{self.paper_balance - self.paper_used_margin:.0f}"
            )

        self.positions.remove_position(trade_id, pnl)
        return pnl

    def exit_all_positions(self, reason: str = "manual_exit_all") -> float:
        """Exit all open positions. Returns total P&L."""
        total_pnl = 0
        trade_ids = list(self.positions.positions.keys())
        for tid in trade_ids:
            pnl = self.exit_position(tid, reason)
            total_pnl += pnl
        return total_pnl

    def update_trailing_sl(self, trade_id: int, new_sl: float) -> bool:
        """Update trailing stop for a position."""
        position = self.positions.get_position(trade_id)
        if not position:
            return False

        if not position.update_trailing_sl(new_sl):
            return False  # SL didn't change (not favorable direction)

        # Update SL order on AngelOne
        if not position.is_paper and position.sl_order_id and self.client:
            success = self.client.modify_order(
                order_id=position.sl_order_id,
                trigger_price=new_sl,
                price=new_sl * (0.99 if position.direction == "BUY" else 1.01),
            )
            if not success:
                logger.warning(f"Failed to update trailing SL on AngelOne for trade {trade_id}")

        # Update in database
        self.db.update_trade(
            trade_id, {"sl_price": new_sl}, paper=position.is_paper
        )
        logger.info(f"Trailing SL updated: trade {trade_id} -> {new_sl:.2f}")
        return True

    def recover_positions_from_broker(self) -> int:
        """Recover open positions from broker on restart.

        Queries AngelOne for all current positions and recreates
        Position objects in the position manager for any with
        non-zero quantity.

        Returns:
            Count of recovered positions.
        """
        if not self.client or not self.client.is_connected:
            logger.error("Cannot recover positions: AngelOne not connected")
            return 0

        try:
            broker_positions = self.client.get_positions()
        except Exception as e:
            logger.error(f"Failed to fetch positions from broker: {e}")
            return 0

        if not broker_positions:
            logger.info("No positions found on broker")
            return 0

        recovered = 0
        for bp in broker_positions:
            net_qty = int(bp.get("netqty", 0) or 0)
            if net_qty == 0:
                continue

            direction = "BUY" if net_qty > 0 else "SELL"
            trading_symbol = bp.get("tradingsymbol", "")
            symbol_token = bp.get("symboltoken", "")
            avg_price = float(bp.get("averageprice", 0) or bp.get("netprice", 0) or 0)
            option_type = bp.get("optiontype", "CE")

            position = Position(
                trade_id=-1,  # Unknown — not in our DB
                index_name=bp.get("symbolname", "UNKNOWN"),
                strike=f"{bp.get('strikeprice', '')} {option_type}",
                option_type=option_type,
                direction=direction,
                entry_price=avg_price,
                sl_price=0,
                tp_price=0,
                quantity=abs(net_qty),
                symbol_token=symbol_token,
                trading_symbol=trading_symbol,
                signal_path="recovered",
                confluence_score=0,
                factor_count=0,
                delta=0,
                theta=0,
                is_paper=False,
            )

            self.positions.add_position(position)
            recovered += 1
            logger.info(f"RECOVERED position: {direction} {trading_symbol} qty={abs(net_qty)} @ {avg_price:.2f}")

        logger.info(f"Position recovery complete: {recovered} positions recovered")
        return recovered
