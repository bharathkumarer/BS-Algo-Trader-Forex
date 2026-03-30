"""Windows desktop notifications and sound alerts for trading events."""

import logging
import threading
import winsound
from typing import Optional

try:
    from winotify import Notification
    WINOTIFY_AVAILABLE = True
except ImportError:
    WINOTIFY_AVAILABLE = False

logger = logging.getLogger("bs_algo.notifications")

# Sound profiles: (frequency_hz, duration_ms)
SOUND_PROFILES = {
    "signal":       [(1200, 150), (1200, 150)],           # double beep
    "trade":        [(1000, 150), (1000, 150)],           # double beep lower
    "stop_loss":    [(600, 300)],                          # low long tone
    "target":       [(1500, 200), (1800, 200)],           # rising pleasant
    "connection":   [(900, 100), (900, 100), (900, 100)], # rapid triple
    "loss_limit":   [(500, 400)],                          # deep warning
    "market_close": [(800, 200)],                          # single soft
    "summary":      [(1000, 200)],                         # single neutral
}

APP_ID = "BS Algo Trader"


class NotificationManager:
    """Manages Windows toast notifications and sound alerts."""

    def __init__(self, settings):
        self.settings = settings

    # ── Public notification methods ──────────────────────────────

    def notify_signal_detected(self, signal_data: dict):
        direction = signal_data.get("direction", "")
        index = signal_data.get("index_name", "")
        price = signal_data.get("entry_price", "")
        self._dispatch(
            event="signal_detected",
            title=f"{direction} Signal — {index}",
            message=f"Entry: ₹{price}",
            sound_profile="signal",
        )

    def notify_trade_executed(self, signal_data: dict):
        direction = signal_data.get("direction", "")
        index = signal_data.get("index_name", "")
        self._dispatch(
            event="trade_executed",
            title=f"Trade Executed — {index}",
            message=f"{direction} order placed",
            sound_profile="trade",
        )

    def notify_stop_loss_hit(self, position_data: dict):
        index = position_data.get("index_name", "")
        pnl = position_data.get("pnl", 0)
        self._dispatch(
            event="stop_loss_hit",
            title=f"Stop-Loss Hit — {index}",
            message=f"P&L: ₹{pnl:,.0f}",
            sound_profile="stop_loss",
        )

    def notify_target_hit(self, position_data: dict):
        index = position_data.get("index_name", "")
        pnl = position_data.get("pnl", 0)
        self._dispatch(
            event="target_hit",
            title=f"Target Hit — {index}",
            message=f"P&L: ₹{pnl:,.0f}",
            sound_profile="target",
        )

    def notify_connection_lost(self):
        self._dispatch(
            event="connection_lost",
            title="Broker Connection Lost",
            message="Algo paused — reconnecting...",
            sound_profile="connection",
        )

    def notify_daily_loss_limit(self, loss_amount: float):
        self._dispatch(
            event="daily_loss_limit",
            title="Daily Loss Limit Exceeded",
            message=f"Loss: ₹{loss_amount:,.0f} — algo paused",
            sound_profile="loss_limit",
        )

    def notify_market_closing(self):
        self._dispatch(
            event="market_closing",
            title="Market Closing Soon",
            message="Market closes in 5 minutes",
            sound_profile="market_close",
        )

    def notify_daily_summary(self, summary: dict):
        signals = summary.get("signals", {}).get("total", 0)
        trades = summary.get("trades", {}).get("total", 0)
        pnl = summary.get("pnl", {}).get("net", 0)
        self._dispatch(
            event="daily_summary",
            title="Daily Summary",
            message=f"{signals} signals, {trades} trades, P&L: ₹{pnl:,.0f}",
            sound_profile="summary",
        )

    # ── Internal dispatch ────────────────────────────────────────

    def _dispatch(self, event: str, title: str, message: str, sound_profile: str):
        """Check toggles and dispatch toast + sound."""
        events = self.settings.get_setting("notification_events", {})
        event_config = events.get(event, {})

        toast_master = self.settings.get_setting("notification_toast_enabled", True)
        sound_master = self.settings.get_setting("notification_sound_enabled", True)

        if toast_master and event_config.get("toast", False):
            self._send_toast(title, message)

        if sound_master and event_config.get("sound", False):
            self._play_sound(sound_profile)

    def _send_toast(self, title: str, message: str):
        """Send a Windows toast notification via winotify."""
        if not WINOTIFY_AVAILABLE:
            logger.warning("winotify not installed — skipping toast")
            return
        try:
            toast = Notification(
                app_id=APP_ID,
                title=title,
                msg=message,
                duration="short",
            )
            toast.show()
        except Exception as e:
            logger.error(f"Toast notification failed: {e}")

    def _play_sound(self, profile: str):
        """Play sound alert in a background thread (non-blocking)."""
        tones = SOUND_PROFILES.get(profile, [(1000, 200)])
        thread = threading.Thread(target=self._beep_sequence, args=(tones,), daemon=True)
        thread.start()

    @staticmethod
    def _beep_sequence(tones: list):
        """Play a sequence of beeps. Runs in a thread."""
        for freq, duration in tones:
            try:
                winsound.Beep(freq, duration)
            except Exception:
                pass
