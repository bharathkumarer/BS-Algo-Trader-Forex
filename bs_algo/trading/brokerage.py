"""Brokerage calculator — April 2026 AngelOne rates for options."""


def calculate_charges(premium: float, quantity: int, trades: int = 1) -> dict:
    """Calculate all charges for option trades.

    Args:
        premium: Option premium per unit (LTP at entry).
        quantity: Total quantity (lots x lot_size).
        trades: Number of round-trip trades.

    Returns:
        Dict with brokerage, stt, exchange, gst, stamp, total, per_trade.
    """
    buy_value = premium * quantity * trades
    sell_value = buy_value  # approximate (exit price unknown at open)
    turnover = buy_value + sell_value

    brokerage = trades * 40  # Rs.20 per order x 2 (buy + sell)
    stt = sell_value * 0.0015  # 0.15% on sell side (April 2026)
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
