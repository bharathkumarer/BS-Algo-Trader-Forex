"""
Option chain analyzer — fetches option chain and selects optimal strike
based on Greeks (delta, theta) analysis using Black-Scholes.
"""
import math
import logging
from datetime import datetime, timedelta

logger = logging.getLogger("bs_algo.broker")

try:
    import mibian
    HAS_MIBIAN = True
except ImportError:
    HAS_MIBIAN = False
    logger.warning("mibian not installed — Greeks will be estimated")


class OptionChainAnalyzer:
    """Analyzes option chains and selects optimal strikes using Greeks."""

    def __init__(self, settings: dict):
        self.delta_min = settings.get("delta_min", 0.40)
        self.delta_max = settings.get("delta_max", 0.60)
        self.theta_max = settings.get("theta_max", 20.0)
        self.min_oi = settings.get("min_open_interest", 1000)
        self.max_spread = settings.get("max_bid_ask_spread", 5.0)

    def update_settings(self, settings: dict):
        self.delta_min = settings.get("delta_min", self.delta_min)
        self.delta_max = settings.get("delta_max", self.delta_max)
        self.theta_max = settings.get("theta_max", self.theta_max)
        self.min_oi = settings.get("min_open_interest", self.min_oi)
        self.max_spread = settings.get("max_bid_ask_spread", self.max_spread)

    def calculate_greeks(
        self,
        spot_price: float,
        strike_price: float,
        days_to_expiry: float,
        interest_rate: float = 10.0,
        option_price: float = None,
        option_type: str = "CE",
    ) -> dict:
        """Calculate Greeks using Black-Scholes (mibian library).

        Returns: {"delta", "theta", "gamma", "vega", "iv"}
        """
        if days_to_expiry <= 0:
            days_to_expiry = 0.1  # Avoid zero division

        try:
            if HAS_MIBIAN and option_price and option_price > 0:
                # Calculate IV from market price first
                if option_type == "CE":
                    bs_iv = mibian.BS(
                        [spot_price, strike_price, interest_rate, days_to_expiry],
                        callPrice=option_price,
                    )
                else:
                    bs_iv = mibian.BS(
                        [spot_price, strike_price, interest_rate, days_to_expiry],
                        putPrice=option_price,
                    )
                iv = bs_iv.impliedVolatility

                # Now calculate Greeks with the IV
                bs = mibian.BS(
                    [spot_price, strike_price, interest_rate, days_to_expiry],
                    volatility=iv,
                )

                if option_type == "CE":
                    return {
                        "delta": round(bs.callDelta, 4),
                        "theta": round(bs.callTheta, 4),
                        "gamma": round(bs.gamma, 6),
                        "vega": round(bs.vega, 4),
                        "iv": round(iv, 2),
                    }
                else:
                    return {
                        "delta": round(bs.putDelta, 4),
                        "theta": round(bs.putTheta, 4),
                        "gamma": round(bs.gamma, 6),
                        "vega": round(bs.vega, 4),
                        "iv": round(iv, 2),
                    }
            else:
                # Estimate Greeks without mibian or without option price
                return self._estimate_greeks(
                    spot_price, strike_price, days_to_expiry, option_type
                )
        except Exception as e:
            logger.warning(f"Greeks calculation error: {e}")
            return self._estimate_greeks(
                spot_price, strike_price, days_to_expiry, option_type
            )

    def _estimate_greeks(
        self,
        spot: float,
        strike: float,
        dte: float,
        option_type: str,
    ) -> dict:
        """Simple Greek estimation when mibian fails or is unavailable."""
        moneyness = spot / strike if strike > 0 else 1
        if option_type == "CE":
            # Delta roughly based on moneyness
            if moneyness > 1.05:
                delta = min(0.95, 0.5 + (moneyness - 1) * 5)
            elif moneyness < 0.95:
                delta = max(0.05, 0.5 - (1 - moneyness) * 5)
            else:
                delta = 0.45 + (moneyness - 0.95) * 0.5
        else:
            if moneyness > 1.05:
                delta = max(-0.95, -0.5 + (moneyness - 1) * 5)
            elif moneyness < 0.95:
                delta = min(-0.05, -0.5 - (1 - moneyness) * 5)
            else:
                delta = -0.55 + (moneyness - 0.95) * 0.5

        # Theta increases as expiry approaches
        theta = -(spot * 0.001 * (30 / max(dte, 1)))
        return {"delta": round(delta, 4), "theta": round(theta, 4), "gamma": 0, "vega": 0, "iv": 0}

    def select_strike(
        self,
        spot_price: float,
        option_chain_data: list,
        signal_direction: str,
        days_to_expiry: float,
        interest_rate: float = 10.0,
    ) -> dict | None:
        """Select the optimal strike from the option chain.

        Args:
            spot_price: Current index price
            option_chain_data: List of dicts with strike data from AngelOne
            signal_direction: "BUY" (pick CE) or "SELL" (pick PE)
            days_to_expiry: Days until expiry
            interest_rate: Risk-free rate (default 10% for India)

        Returns:
            Best strike dict with: strike_price, option_type, symbol, token,
            ltp, delta, theta, gamma, vega, iv, open_interest
            Or None if no suitable strike found.
        """
        option_type = "CE" if signal_direction == "BUY" else "PE"
        target_delta_min = self.delta_min
        target_delta_max = self.delta_max

        candidates = []

        for strike_data in option_chain_data:
            try:
                strike_price = float(strike_data.get("strikePrice", 0))
                if strike_price <= 0:
                    continue

                # Get the relevant option side data
                if option_type == "CE":
                    opt_data = strike_data.get("CE", strike_data)
                else:
                    opt_data = strike_data.get("PE", strike_data)

                if not opt_data:
                    continue

                ltp = float(opt_data.get("ltp", opt_data.get("lastPrice", 0)))
                oi = int(opt_data.get("openInterest", opt_data.get("oi", 0)))
                bid = float(opt_data.get("bidPrice", opt_data.get("bid", 0)))
                ask = float(opt_data.get("askPrice", opt_data.get("ask", 0)))

                # Liquidity filters
                if oi < self.min_oi:
                    continue
                if bid > 0 and ask > 0 and (ask - bid) > self.max_spread:
                    continue
                if ltp <= 0:
                    continue

                # Calculate Greeks
                greeks = self.calculate_greeks(
                    spot_price, strike_price, days_to_expiry,
                    interest_rate, ltp, option_type
                )

                delta_abs = abs(greeks["delta"])
                theta_abs = abs(greeks["theta"])

                # Delta filter
                if delta_abs < target_delta_min or delta_abs > target_delta_max:
                    continue

                # Theta filter
                if theta_abs > self.theta_max:
                    continue

                candidates.append({
                    "strike_price": strike_price,
                    "option_type": option_type,
                    "ltp": ltp,
                    "open_interest": oi,
                    "bid_ask_spread": ask - bid if bid > 0 and ask > 0 else 0,
                    "symbol": opt_data.get("tradingSymbol", opt_data.get("symbol", "")),
                    "token": opt_data.get("symbolToken", opt_data.get("token", "")),
                    **greeks,
                    # Score: prefer delta closest to 0.50, lowest theta, highest OI
                    "_score": (
                        -abs(delta_abs - 0.50) * 100  # Delta closeness to 0.50
                        - theta_abs * 2               # Lower theta preferred
                        + math.log(oi + 1) * 0.5      # Higher OI preferred
                    ),
                })
            except (ValueError, TypeError, KeyError) as e:
                continue

        if not candidates:
            # Fallback: pick ATM strike without strict filters
            return self._fallback_atm(spot_price, option_chain_data, option_type)

        # Sort by score (highest is best)
        candidates.sort(key=lambda x: x["_score"], reverse=True)
        best = candidates[0]
        del best["_score"]

        logger.info(
            f"Selected strike: {best['strike_price']} {option_type} "
            f"delta={best['delta']} theta={best['theta']} OI={best['open_interest']}"
        )
        return best

    def _fallback_atm(
        self, spot_price: float, chain_data: list, option_type: str
    ) -> dict | None:
        """Fallback: pick the nearest ATM strike."""
        best = None
        best_diff = float("inf")

        for strike_data in chain_data:
            try:
                strike = float(strike_data.get("strikePrice", 0))
                diff = abs(strike - spot_price)
                if diff < best_diff:
                    opt_data = strike_data.get(option_type, strike_data)
                    if opt_data:
                        ltp = float(opt_data.get("ltp", opt_data.get("lastPrice", 0)))
                        if ltp > 0:
                            best_diff = diff
                            best = {
                                "strike_price": strike,
                                "option_type": option_type,
                                "ltp": ltp,
                                "open_interest": int(
                                    opt_data.get("openInterest", opt_data.get("oi", 0))
                                ),
                                "symbol": opt_data.get(
                                    "tradingSymbol", opt_data.get("symbol", "")
                                ),
                                "token": opt_data.get(
                                    "symbolToken", opt_data.get("token", "")
                                ),
                                "delta": 0.50 if option_type == "CE" else -0.50,
                                "theta": 0,
                                "gamma": 0,
                                "vega": 0,
                                "iv": 0,
                                "bid_ask_spread": 0,
                            }
            except (ValueError, TypeError):
                continue

        if best:
            logger.warning(
                f"Fallback ATM strike: {best['strike_price']} {option_type}"
            )
        return best


def get_days_to_expiry(expiry_date_str: str) -> float:
    """Calculate days to expiry from date string (YYYY-MM-DD or DD-MMM-YYYY)."""
    now = datetime.now()
    try:
        expiry = datetime.strptime(expiry_date_str, "%Y-%m-%d")
    except ValueError:
        try:
            expiry = datetime.strptime(expiry_date_str, "%d%b%Y")
        except ValueError:
            expiry = datetime.strptime(expiry_date_str, "%d-%b-%Y")

    # Set expiry to end of day
    expiry = expiry.replace(hour=15, minute=30)
    delta = expiry - now
    return max(delta.total_seconds() / 86400, 0.01)
