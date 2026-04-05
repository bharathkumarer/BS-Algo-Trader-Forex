"""
Settings manager — handles indicator settings, presets, and index configuration.
All settings map 1:1 to Pine Script inputs.
"""
import json
import os
from pathlib import Path
from copy import deepcopy

# Default settings matching Pine Script defaults exactly
DEFAULT_SETTINGS = {
    # Trading Mode
    "mode": "Swing",  # Scalping, Swing, Positional, Investment
    "risk_unit": 1.0,
    "reward_unit": 2.0,
    "min_confluence": 2,
    "filter_low_volume": True,

    # UT Bot
    "ut_key_value": 3.0,
    "ut_atr_period": 10,
    "ut_bot_as_filter": True,
    "ut_bot_signals": True,

    # Trend / EMAs
    "ema_fast": 9,
    "ema_mid": 21,
    "ema_slow": 50,
    "ema_htf": 200,

    # Structure
    "struct_len": 10,

    # Indicators
    "rsi_len": 14,
    "rsi_ob": 70,
    "rsi_os": 30,
    "rsi_div_lookback": 14,
    "macd_fast": 12,
    "macd_slow": 26,
    "macd_signal": 9,

    # Volume
    "vol_avg_len": 20,
    "vol_spike_thresh": 1.4,

    # Risk / ATR
    "atr_len": 14,
    "sl_mult": 1.5,
    "atr_multi": 2.5,
    "use_trailing": True,

    # Quality Filters
    "require_trend_align": True,
    "require_candle_conf": True,
    "block_ranging": True,
    "div_freshness": 10,

    # Options (new - not in Pine Script)
    "delta_min": 0.40,
    "delta_max": 0.60,
    "theta_max": 20.0,  # Max daily theta decay in rupees
    "expiry_preference": "weekly",  # weekly, next_weekly, monthly
    "min_open_interest": 1000,
    "max_bid_ask_spread": 5.0,

    # Execution
    "auto_execute": False,  # Start in confirm mode
    "max_daily_loss": 10000.0,
    "max_open_positions": 10,
    "default_lots": 1,
    "fallback_to_market": False,
    "auto_exit_at_close": False,  # If True, exit all positions at 3:29 PM. If False, carry forward overnight.
    "max_loss_per_trade": 5000,  # Max risk per single trade (₹). 0 = unlimited.
    "paper_balance": 1000000,  # Virtual balance for paper trading (₹10,00,000)

    # App
    "theme": "light",
    "candle_timeframe": "5",  # minutes as string

    # Scheduling
    "auto_start": False,
    "auto_stop": True,

    # Debug
    "debug_force_market_open": False,  # True = bypass 9:15–3:30 IST check (for testing only)

    # Notifications — master toggles
    "notification_toast_enabled": True,
    "notification_sound_enabled": True,

    # Notifications — per-event toggles
    "notification_events": {
        "signal_detected":    {"toast": True, "sound": True},
        "trade_executed":     {"toast": True, "sound": True},
        "stop_loss_hit":      {"toast": True, "sound": True},
        "target_hit":         {"toast": True, "sound": True},
        "connection_lost":    {"toast": True, "sound": True},
        "daily_loss_limit":   {"toast": True, "sound": True},
        "market_closing":     {"toast": True, "sound": False},
        "daily_summary":      {"toast": True, "sound": False},
    },
}

# AngelOne SmartAPI symbol tokens for indices (not discoverable via searchScrip)
INDEX_TOKENS = {
    # Primary tradeable indices
    "NIFTY": "99926000",
    "BANKNIFTY": "99926009",
    "FINNIFTY": "99926037",
    "MIDCPNIFTY": "99926074",
    # BSE indices
    "SENSEX": "99919000",
    "BANKEX": "99919015",
    # Broad market indices
    "NIFTY NEXT 50": "99926013",
    "NIFTY 100": "99926047",
    "NIFTY 200": "99926025",
    "NIFTY 500": "99926026",
    # Sectoral indices
    "NIFTY IT": "99926004",
    "NIFTY BANK": "99926011",
    "NIFTY INFRA": "99926029",
    "NIFTY ENERGY": "99926018",
    "NIFTY FMCG": "99926020",
    "NIFTY METAL": "99926033",
    "NIFTY PHARMA": "99926036",
    "NIFTY REALTY": "99926041",
    "NIFTY AUTO": "99926051",
    "NIFTY MEDIA": "99926019",
    "NIFTY PSE": "99926038",
    "NIFTY CPSE": "99926063",
}

DEFAULT_INDICES = {
    "NIFTY": {
        "symbol": "NIFTY",
        "symbol_token": "99926000",
        "exchange": "NSE",
        "name": "Nifty 50",
        "enabled": True,
        "trade_enabled": True,
        "is_default": True,
        "lot_size": 25,
        "lots": 1,
        "timeframe": "5",
        "expiry_preference": "weekly",
    },
    "BANKNIFTY": {
        "symbol": "BANKNIFTY",
        "symbol_token": "99926009",
        "exchange": "NSE",
        "name": "Bank Nifty",
        "enabled": True,
        "trade_enabled": True,
        "is_default": True,
        "lot_size": 15,
        "lots": 1,
        "timeframe": "5",
        "expiry_preference": "weekly",
    },
    "SENSEX": {
        "symbol": "SENSEX",
        "symbol_token": "99919000",
        "exchange": "BSE",
        "name": "Sensex",
        "enabled": True,
        "trade_enabled": False,  # Monitor only
        "is_default": False,
        "lot_size": 10,
        "lots": 1,
        "timeframe": "5",
        "expiry_preference": "monthly",
    },
    "FINNIFTY": {
        "symbol": "FINNIFTY",
        "symbol_token": "99926037",
        "exchange": "NSE",
        "name": "Nifty Financial Services",
        "enabled": False,
        "trade_enabled": False,
        "is_default": False,
        "lot_size": 25,
        "lots": 1,
        "timeframe": "5",
        "expiry_preference": "weekly",
    },
    "MIDCPNIFTY": {
        "symbol": "MIDCPNIFTY",
        "symbol_token": "99926074",
        "exchange": "NSE",
        "name": "Nifty Midcap Select",
        "enabled": False,
        "trade_enabled": False,
        "is_default": False,
        "lot_size": 50,
        "lots": 1,
        "timeframe": "15",
        "expiry_preference": "weekly",
    },
    "BANKEX": {
        "symbol": "BANKEX",
        "symbol_token": "99919015",
        "exchange": "BSE",
        "name": "BSE Bankex",
        "enabled": False,
        "trade_enabled": False,
        "is_default": False,
        "lot_size": 15,
        "lots": 1,
        "timeframe": "15",
        "expiry_preference": "monthly",
    },
}


class SettingsManager:
    """Manages all app settings with file persistence."""

    def __init__(self, config_dir: str):
        self.config_dir = config_dir
        os.makedirs(config_dir, exist_ok=True)
        self.settings_path = os.path.join(config_dir, "settings.json")
        self.indices_path = os.path.join(config_dir, "indices.json")
        self.presets_path = os.path.join(config_dir, "presets.json")

        self.settings = self._load_settings()
        self.indices = self._load_indices()
        self.presets = self._load_presets()

    @staticmethod
    def _deep_merge(base: dict, override: dict) -> dict:
        """Recursively merge override into base. Returns new dict."""
        result = base.copy()
        for key, val in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(val, dict):
                result[key] = SettingsManager._deep_merge(result[key], val)
            else:
                result[key] = val
        return result

    def _load_settings(self) -> dict:
        from copy import deepcopy
        merged = deepcopy(DEFAULT_SETTINGS)
        path = os.path.join(self.config_dir, "settings.json")
        if os.path.exists(path):
            with open(path, "r") as f:
                saved = json.load(f)
            merged = self._deep_merge(merged, saved)
        return merged

    def _load_indices(self) -> dict:
        if os.path.exists(self.indices_path):
            with open(self.indices_path, "r") as f:
                saved = json.load(f)
            # Ensure defaults are always present
            merged = deepcopy(DEFAULT_INDICES)
            merged.update(saved)
            # Nifty and Bank Nifty cannot be removed
            merged["NIFTY"]["is_default"] = True
            merged["BANKNIFTY"]["is_default"] = True
            return merged
        return deepcopy(DEFAULT_INDICES)

    def _load_presets(self) -> dict:
        if os.path.exists(self.presets_path):
            with open(self.presets_path, "r") as f:
                return json.load(f)
        return {}

    def save_settings(self):
        with open(self.settings_path, "w") as f:
            json.dump(self.settings, f, indent=2)

    def save_indices(self):
        with open(self.indices_path, "w") as f:
            json.dump(self.indices, f, indent=2)

    def save_presets(self):
        with open(self.presets_path, "w") as f:
            json.dump(self.presets, f, indent=2)

    def update_setting(self, key: str, value) -> tuple:
        """Update a setting. Returns (old_value, new_value)."""
        old = self.settings.get(key)
        self.settings[key] = value
        self.save_settings()
        return (old, value)

    def update_settings_bulk(self, updates: dict):
        """Update multiple settings at once."""
        self.settings = self._deep_merge(self.settings, updates)
        self.save_settings()

    def get_setting(self, key: str, default=None):
        return self.settings.get(key, default)

    # ── Index management ──

    def add_index(self, symbol: str, config: dict):
        self.indices[symbol] = config
        self.save_indices()

    def remove_index(self, symbol: str) -> bool:
        if symbol in self.indices and not self.indices[symbol].get("is_default"):
            del self.indices[symbol]
            self.save_indices()
            return True
        return False  # Cannot remove default indices

    def update_index(self, symbol: str, updates: dict):
        if symbol in self.indices:
            self.indices[symbol].update(updates)
            # Protect defaults from being disabled
            if self.indices[symbol].get("is_default"):
                self.indices[symbol]["enabled"] = True
            self.save_indices()

    def get_enabled_indices(self) -> dict:
        return {k: v for k, v in self.indices.items() if v.get("enabled")}

    def get_tradeable_indices(self) -> dict:
        return {
            k: v
            for k, v in self.indices.items()
            if v.get("enabled") and v.get("trade_enabled")
        }

    # ── Presets ──

    def save_preset(self, name: str):
        """Save current settings as a named preset."""
        self.presets[name] = deepcopy(self.settings)
        self.save_presets()

    def load_preset(self, name: str) -> bool:
        if name in self.presets:
            self.settings = deepcopy(self.presets[name])
            self.save_settings()
            return True
        return False

    def delete_preset(self, name: str) -> bool:
        if name in self.presets:
            del self.presets[name]
            self.save_presets()
            return True
        return False

    def get_min_rr(self) -> float:
        return self.settings["reward_unit"] / self.settings["risk_unit"]
