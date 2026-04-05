"""
Position manager — tracks active positions, manages SL/TP, trailing stops.
"""
import logging
from datetime import datetime
from typing import Optional

logger = logging.getLogger("bs_algo.trading")


class Position:
    """Represents a single active trading position."""

    def __init__(
        self,
        trade_id: int,
        index_name: str,
        strike: str,
        option_type: str,
        direction: str,
        entry_price: float,
        sl_price: float,
        tp_price: float,
        quantity: int,
        symbol_token: str = "",
        trading_symbol: str = "",
        sl_order_id: str = None,
        signal_path: str = "",
        confluence_score: float = 0,
        factor_count: int = 0,
        delta: float = 0,
        theta: float = 0,
        is_paper: bool = False,
        db_signal_id: int = None,
    ):
        self.trade_id = trade_id
        self.db_signal_id = db_signal_id
        self.index_name = index_name
        self.strike = strike
        self.option_type = option_type
        self.direction = direction
        self.entry_price = entry_price
        self.sl_price = sl_price
        self.tp_price = tp_price
        self.initial_sl = sl_price
        self.quantity = quantity
        self.symbol_token = symbol_token
        self.trading_symbol = trading_symbol
        self.sl_order_id = sl_order_id
        self.signal_path = signal_path
        self.confluence_score = confluence_score
        self.factor_count = factor_count
        self.delta = delta
        self.theta = theta
        self.is_paper = is_paper

        self.current_ltp = entry_price
        self.unrealised_pnl = 0.0
        self.opened_at = datetime.now().isoformat()

    @property
    def pnl_percent(self) -> float:
        if self.entry_price <= 0:
            return 0
        return (self.unrealised_pnl / (self.entry_price * self.quantity)) * 100

    def update_ltp(self, ltp: float):
        """Update current LTP and recalculate P&L."""
        self.current_ltp = ltp
        if self.is_paper:
            # Paper mode: we always BUY the option (CE for bullish, PE for bearish).
            # Profit when option price rises above entry_price.
            self.unrealised_pnl = (ltp - self.entry_price) * self.quantity
        elif self.direction == "BUY":
            self.unrealised_pnl = (ltp - self.entry_price) * self.quantity
        else:
            self.unrealised_pnl = (self.entry_price - ltp) * self.quantity

    def check_sl_tp(self, ltp: float) -> Optional[str]:
        """Check if SL or TP has been hit. Returns exit reason or None."""
        if self.direction == "BUY":
            if ltp <= self.sl_price:
                return "sl_hit"
            if ltp >= self.tp_price:
                return "tp_hit"
        else:  # SELL
            if ltp >= self.sl_price:
                return "sl_hit"
            if ltp <= self.tp_price:
                return "tp_hit"
        return None

    def update_trailing_sl(self, new_sl: float) -> bool:
        """Update trailing SL. Only moves in favorable direction.
        Returns True if SL was actually updated."""
        if self.direction == "BUY":
            # For long: SL only moves UP
            if new_sl > self.sl_price:
                self.sl_price = new_sl
                return True
        else:
            # For short: SL only moves DOWN
            if new_sl < self.sl_price:
                self.sl_price = new_sl
                return True
        return False

    def to_dict(self) -> dict:
        return {
            "trade_id": self.trade_id,
            "index_name": self.index_name,
            "strike": self.strike,
            "option_type": self.option_type,
            "direction": self.direction,
            "entry_price": self.entry_price,
            "sl_price": self.sl_price,
            "tp_price": self.tp_price,
            "initial_sl": self.initial_sl,
            "quantity": self.quantity,
            "symbol_token": self.symbol_token,
            "trading_symbol": self.trading_symbol,
            "sl_order_id": self.sl_order_id,
            "signal_path": self.signal_path,
            "confluence_score": self.confluence_score,
            "factor_count": self.factor_count,
            "delta": self.delta,
            "theta": self.theta,
            "is_paper": self.is_paper,
            "current_ltp": self.current_ltp,
            "unrealised_pnl": round(self.unrealised_pnl, 2),
            "pnl_percent": round(self.pnl_percent, 2),
            "opened_at": self.opened_at,
        }


class PositionManager:
    """Manages all active positions and tracks P&L."""

    def __init__(self):
        self.positions: dict[int, Position] = {}  # trade_id -> Position
        self.realised_pnl_today = 0.0
        self.closed_today = 0
        self.wins_today = 0
        self.losses_today = 0

    def add_position(self, position: Position):
        self.positions[position.trade_id] = position
        logger.info(
            f"Position opened: {position.direction} {position.strike} "
            f"{position.option_type} @ {position.entry_price}"
        )

    def remove_position(self, trade_id: int, pnl: float = 0):
        if trade_id in self.positions:
            pos = self.positions[trade_id]
            self.realised_pnl_today += pnl
            self.closed_today += 1
            if pnl > 0:
                self.wins_today += 1
            elif pnl < 0:
                self.losses_today += 1
            del self.positions[trade_id]
            logger.info(
                f"Position closed: {pos.direction} {pos.strike} "
                f"P&L: {pnl:.2f}"
            )

    def get_position(self, trade_id: int) -> Optional[Position]:
        return self.positions.get(trade_id)

    def get_all_positions(self) -> list[dict]:
        return [p.to_dict() for p in self.positions.values()]

    def get_positions_for_index(self, index_name: str) -> list[Position]:
        return [
            p for p in self.positions.values() if p.index_name == index_name
        ]

    @property
    def open_count(self) -> int:
        return len(self.positions)

    @property
    def unrealised_pnl(self) -> float:
        return sum(p.unrealised_pnl for p in self.positions.values())

    @property
    def total_pnl_today(self) -> float:
        return self.realised_pnl_today + self.unrealised_pnl

    @property
    def win_rate(self) -> float:
        total = self.wins_today + self.losses_today
        return (self.wins_today / total * 100) if total > 0 else 0

    def get_day_summary(self) -> dict:
        from bs_algo.trading.brokerage import calculate_charges

        # Estimate charges based on trades today
        total_trades = self.closed_today + self.open_count
        if total_trades > 0:
            # Use average entry price from current positions, or default ~200
            avg_premium = 200
            avg_qty = 25
            if self.positions:
                prices = [p.entry_price for p in self.positions.values() if p.entry_price > 0]
                qtys = [p.quantity for p in self.positions.values() if p.quantity > 0]
                if prices:
                    avg_premium = sum(prices) / len(prices)
                if qtys:
                    avg_qty = sum(qtys) / len(qtys)
            charges = calculate_charges(avg_premium, avg_qty, total_trades)
            est_charges = charges["total"]
        else:
            est_charges = 0

        gross = round(self.total_pnl_today, 2)
        return {
            "realised_pnl": round(self.realised_pnl_today, 2),
            "unrealised_pnl": round(self.unrealised_pnl, 2),
            "total_pnl": gross,
            "net_pnl": round(gross - est_charges, 2),
            "est_charges": round(est_charges, 2),
            "open_positions": self.open_count,
            "closed_today": self.closed_today,
            "wins": self.wins_today,
            "losses": self.losses_today,
            "win_rate": round(self.win_rate, 1),
        }

    def reset_daily(self):
        """Reset daily counters (call at start of new trading day)."""
        self.realised_pnl_today = 0.0
        self.closed_today = 0
        self.wins_today = 0
        self.losses_today = 0
