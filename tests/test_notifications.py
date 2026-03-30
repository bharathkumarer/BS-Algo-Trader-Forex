# tests/test_notifications.py
import os, sys, pytest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from bs_algo.engine.notifications import NotificationManager


@pytest.fixture
def mock_settings():
    settings = MagicMock()
    settings.get_setting.side_effect = lambda key, default=None: {
        "notification_toast_enabled": True,
        "notification_sound_enabled": True,
        "notification_events": {
            "signal_detected": {"toast": True, "sound": True},
            "trade_executed": {"toast": True, "sound": True},
            "stop_loss_hit": {"toast": True, "sound": True},
            "target_hit": {"toast": True, "sound": True},
            "connection_lost": {"toast": True, "sound": True},
            "daily_loss_limit": {"toast": True, "sound": True},
            "market_closing": {"toast": True, "sound": False},
            "daily_summary": {"toast": True, "sound": False},
        },
    }.get(key, default)
    return settings


@pytest.fixture
def nm(mock_settings):
    return NotificationManager(mock_settings)


@patch("bs_algo.engine.notifications.NotificationManager._send_toast")
@patch("bs_algo.engine.notifications.NotificationManager._play_sound")
def test_signal_detected_fires_both(mock_sound, mock_toast, nm):
    nm.notify_signal_detected({"index_name": "NIFTY 50", "direction": "BUY", "entry_price": 22500})
    mock_toast.assert_called_once()
    mock_sound.assert_called_once()


@patch("bs_algo.engine.notifications.NotificationManager._send_toast")
@patch("bs_algo.engine.notifications.NotificationManager._play_sound")
def test_market_closing_no_sound(mock_sound, mock_toast, nm):
    """Market closing event has sound=False by default."""
    nm.notify_market_closing()
    mock_toast.assert_called_once()
    mock_sound.assert_not_called()


@patch("bs_algo.engine.notifications.NotificationManager._send_toast")
@patch("bs_algo.engine.notifications.NotificationManager._play_sound")
def test_master_toast_off_disables_all(mock_sound, mock_toast, nm):
    """When master toast toggle is off, no toasts fire."""
    nm.settings.get_setting.side_effect = lambda key, default=None: {
        "notification_toast_enabled": False,
        "notification_sound_enabled": True,
        "notification_events": {
            "signal_detected": {"toast": True, "sound": True},
        },
    }.get(key, default)
    nm.notify_signal_detected({"index_name": "NIFTY 50", "direction": "BUY", "entry_price": 22500})
    mock_toast.assert_not_called()
    mock_sound.assert_called_once()


@patch("bs_algo.engine.notifications.NotificationManager._send_toast")
@patch("bs_algo.engine.notifications.NotificationManager._play_sound")
def test_event_toast_off(mock_sound, mock_toast, nm):
    """When specific event toast is off, that toast does not fire."""
    nm.settings.get_setting.side_effect = lambda key, default=None: {
        "notification_toast_enabled": True,
        "notification_sound_enabled": True,
        "notification_events": {
            "signal_detected": {"toast": False, "sound": True},
        },
    }.get(key, default)
    nm.notify_signal_detected({"index_name": "NIFTY 50", "direction": "BUY", "entry_price": 22500})
    mock_toast.assert_not_called()
    mock_sound.assert_called_once()
