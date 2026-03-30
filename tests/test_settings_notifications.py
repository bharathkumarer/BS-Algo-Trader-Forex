# tests/test_settings_notifications.py
import os, sys, tempfile, json, pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from bs_algo.config.settings_manager import SettingsManager


@pytest.fixture
def sm(tmp_path):
    return SettingsManager(config_dir=str(tmp_path))


def test_notification_defaults_exist(sm):
    """All notification event toggles should exist with correct defaults."""
    events = sm.get_setting("notification_events")
    assert isinstance(events, dict)
    assert events["signal_detected"] == {"toast": True, "sound": True}
    assert events["market_closing"] == {"toast": True, "sound": False}
    assert events["daily_summary"] == {"toast": True, "sound": False}


def test_scheduling_defaults_exist(sm):
    """Scheduling settings should have correct defaults."""
    assert sm.get_setting("auto_start") is False
    assert sm.get_setting("auto_stop") is True


def test_notification_master_toggles(sm):
    """Master toast/sound toggles should default to True."""
    assert sm.get_setting("notification_toast_enabled") is True
    assert sm.get_setting("notification_sound_enabled") is True


def test_deep_merge_preserves_nested(sm):
    """Updating one nested notification event should not wipe others."""
    sm.update_settings_bulk({
        "notification_events": {
            "signal_detected": {"toast": False, "sound": True}
        }
    })
    events = sm.get_setting("notification_events")
    # Updated event
    assert events["signal_detected"] == {"toast": False, "sound": True}
    # Other events untouched
    assert events["trade_executed"] == {"toast": True, "sound": True}
    assert events["daily_summary"] == {"toast": True, "sound": False}
