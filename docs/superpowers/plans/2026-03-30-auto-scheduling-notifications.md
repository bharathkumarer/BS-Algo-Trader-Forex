# Auto-Scheduling & Notifications Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Auto-start the app before market open on weekdays, auto-stop after market close, and notify the user of trading events via Windows toast notifications and sound alerts — all individually toggleable from a dedicated Notifications page.

**Architecture:** New `scheduler.py` handles Windows Task Scheduler integration. New `notifications.py` manages toast (via `winotify`) and sound (via `winsound`) alerts. `main.py` refactored to use `uvicorn.Server` for programmatic shutdown. `signal_manager.py` extended with daily summary generation and notification hooks. New `notifications.html` page added to the dashboard sidebar.

**Tech Stack:** Python 3.12, FastAPI, `winotify` (pip), `winsound` (stdlib), `argparse` (stdlib), Windows Task Scheduler (`schtasks`)

**Spec:** `docs/superpowers/specs/2026-03-30-auto-scheduling-notifications-design.md`

---

## File Map

### New Files
| File | Responsibility |
|------|---------------|
| `bs_algo/engine/scheduler.py` | Create/remove Windows Task Scheduler task for auto-start |
| `bs_algo/engine/notifications.py` | NotificationManager: toast + sound dispatch with per-event toggles |
| `bs_algo/web/templates/notifications.html` | Notifications page: toggle table, daily summary display |
| `tests/test_scheduler.py` | Tests for scheduler module |
| `tests/test_notifications.py` | Tests for notification manager |
| `tests/test_daily_summary.py` | Tests for daily summary generation |

### Modified Files
| File | What Changes |
|------|-------------|
| `bs_algo/main.py` | Add `argparse` with `--scheduled` flag, refactor to `uvicorn.Server`, auto-stop shutdown |
| `bs_algo/config/settings_manager.py` | Add scheduling + notification defaults, add `_deep_merge()` |
| `bs_algo/engine/signal_manager.py` | Hook notifications, generate daily summary at 3:30 PM, modified market close sequence |
| `bs_algo/web/app.py` | API endpoints for notifications/scheduling settings, serve notifications page |
| `bs_algo/web/templates/execution.html` | Add Scheduling section (auto-start/auto-stop toggles) |
| `bs_algo/web/templates/dashboard.html` | Add "Notifications" sidebar nav item |

---

## Task 1: Install `winotify` dependency

**Files:**
- Modify: (project environment)

- [ ] **Step 1: Install winotify**

```bash
pip install winotify
```

- [ ] **Step 2: Verify installation**

```bash
python -c "from winotify import Notification; print('winotify OK')"
```

Expected: `winotify OK`

- [ ] **Step 3: Commit**

```bash
git add -A
git commit -m "chore: add winotify dependency for Windows toast notifications"
```

---

## Task 2: Add notification & scheduling settings to SettingsManager

**Files:**
- Modify: `bs_algo/config/settings_manager.py:11-80` (DEFAULT_SETTINGS) and `160-215` (load/update methods)
- Test: `tests/test_settings_notifications.py`

- [ ] **Step 1: Write failing test for new settings**

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_settings_notifications.py -v
```

Expected: FAIL — `notification_events` key not in DEFAULT_SETTINGS

- [ ] **Step 3: Add new defaults to DEFAULT_SETTINGS**

In `bs_algo/config/settings_manager.py`, add these keys to `DEFAULT_SETTINGS` dict (after the existing `theme` and `candle_timeframe` keys, around line 78):

```python
    # Scheduling
    "auto_start": False,
    "auto_stop": True,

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
```

- [ ] **Step 4: Add `_deep_merge()` to SettingsManager and update `_load_settings()` and `update_settings_bulk()`**

Add this static method to the `SettingsManager` class:

```python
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
```

Update `_load_settings()` (around line 160) to use deep merge instead of flat `update()`. **Keep the existing return-based pattern** (the `__init__` does `self.settings = self._load_settings()`). Use `deepcopy` not `dict()` since DEFAULT_SETTINGS now has nested dicts:

```python
    def _load_settings(self):
        from copy import deepcopy
        merged = deepcopy(DEFAULT_SETTINGS)
        path = os.path.join(self.config_dir, "settings.json")
        if os.path.exists(path):
            with open(path, "r") as f:
                saved = json.load(f)
            merged = self._deep_merge(merged, saved)
        return merged
```

Update `update_settings_bulk()` (around line 208) to use deep merge:

```python
    def update_settings_bulk(self, updates: dict):
        self.settings = self._deep_merge(self.settings, updates)
        self.save_settings()
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
pytest tests/test_settings_notifications.py -v
```

Expected: All 4 tests PASS

- [ ] **Step 6: Commit**

```bash
git add bs_algo/config/settings_manager.py tests/test_settings_notifications.py
git commit -m "feat: add notification and scheduling settings with deep merge support"
```

---

## Task 3: Create NotificationManager

**Files:**
- Create: `bs_algo/engine/notifications.py`
- Test: `tests/test_notifications.py`

- [ ] **Step 1: Write failing tests**

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_notifications.py -v
```

Expected: FAIL — `bs_algo.engine.notifications` module not found

- [ ] **Step 3: Implement NotificationManager**

Create `bs_algo/engine/notifications.py`:

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_notifications.py -v
```

Expected: All 5 tests PASS

- [ ] **Step 5: Commit**

```bash
git add bs_algo/engine/notifications.py tests/test_notifications.py
git commit -m "feat: add NotificationManager with toast and sound alerts for 8 trading events"
```

---

## Task 4: Create Scheduler module

**Files:**
- Create: `bs_algo/engine/scheduler.py`
- Test: `tests/test_scheduler.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/test_scheduler.py
import os, sys, pytest
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from bs_algo.engine.scheduler import Scheduler


@patch("bs_algo.engine.scheduler.subprocess.run")
def test_enable_auto_start_calls_schtasks(mock_run):
    mock_run.return_value = MagicMock(returncode=0, stderr="")
    result = Scheduler.enable_auto_start(
        python_path="/usr/bin/python",
        main_path="/app/main.py",
        project_dir="/app"
    )
    assert result["success"] is True
    mock_run.assert_called_once()
    call_args = mock_run.call_args[0][0]
    assert "schtasks" in call_args[0].lower() or call_args[0] == "schtasks"
    # Verify the command string contains key parts
    cmd_str = " ".join(call_args)
    assert "BS_Algo_Trader" in cmd_str
    assert "--scheduled" in cmd_str


@patch("bs_algo.engine.scheduler.subprocess.run")
def test_disable_auto_start_calls_schtasks_delete(mock_run):
    mock_run.return_value = MagicMock(returncode=0, stderr="")
    result = Scheduler.disable_auto_start()
    assert result["success"] is True
    call_args = mock_run.call_args[0][0]
    cmd_str = " ".join(call_args)
    assert "/delete" in cmd_str.lower()
    assert "BS_Algo_Trader" in cmd_str


@patch("bs_algo.engine.scheduler.subprocess.run")
def test_enable_returns_error_on_failure(mock_run):
    mock_run.return_value = MagicMock(returncode=1, stderr="Access denied")
    result = Scheduler.enable_auto_start(
        python_path="/usr/bin/python",
        main_path="/app/main.py",
        project_dir="/app"
    )
    assert result["success"] is False
    assert "Access denied" in result["error"]


@patch("bs_algo.engine.scheduler.subprocess.run")
def test_is_auto_start_enabled(mock_run):
    mock_run.return_value = MagicMock(returncode=0)
    assert Scheduler.is_auto_start_enabled() is True

    mock_run.return_value = MagicMock(returncode=1)
    assert Scheduler.is_auto_start_enabled() is False


@patch("bs_algo.engine.scheduler.sys")
@patch("bs_algo.engine.scheduler.subprocess.run")
def test_frozen_exe_uses_exe_path(mock_run, mock_sys):
    """When running as PyInstaller exe, use the exe path directly."""
    mock_sys.frozen = True
    mock_sys.executable = "C:\\App\\BS_Algo.exe"
    mock_run.return_value = MagicMock(returncode=0, stderr="")

    result = Scheduler.enable_auto_start(
        python_path="C:\\App\\BS_Algo.exe",
        main_path="",
        project_dir="C:\\App"
    )
    assert result["success"] is True
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_scheduler.py -v
```

Expected: FAIL — module not found

- [ ] **Step 3: Implement Scheduler**

Create `bs_algo/engine/scheduler.py`:

```python
"""Windows Task Scheduler integration for auto-start."""

import logging
import subprocess
import sys

logger = logging.getLogger("bs_algo.scheduler")

TASK_NAME = "BS_Algo_Trader"


class Scheduler:
    """Create / remove a Windows Task Scheduler entry."""

    @staticmethod
    def enable_auto_start(python_path: str, main_path: str, project_dir: str) -> dict:
        """Create a scheduled task to run the app at 9:10 AM on weekdays.

        Returns {"success": True} or {"success": False, "error": "..."}.
        """
        # Build the command that Task Scheduler will run
        if getattr(sys, "frozen", False):
            # PyInstaller exe — run the exe directly
            run_cmd = f'"{python_path}" --scheduled'
        else:
            run_cmd = f'"{python_path}" "{main_path}" --scheduled'

        # Wrap in cmd /c with cd to set working directory
        task_cmd = f'cmd /c "cd /d {project_dir} && {run_cmd}"'

        args = [
            "schtasks", "/create",
            "/tn", TASK_NAME,
            "/tr", task_cmd,
            "/sc", "weekly",
            "/d", "MON,TUE,WED,THU,FRI",
            "/st", "09:10",
            "/f",  # force overwrite if exists
        ]

        try:
            result = subprocess.run(args, capture_output=True, text=True)
            if result.returncode == 0:
                logger.info("Auto-start scheduled task created")
                return {"success": True}
            else:
                error = result.stderr.strip() or "Unknown error"
                logger.error(f"Failed to create scheduled task: {error}")
                return {"success": False, "error": error}
        except Exception as e:
            logger.error(f"Failed to create scheduled task: {e}")
            return {"success": False, "error": str(e)}

    @staticmethod
    def disable_auto_start() -> dict:
        """Remove the scheduled task.

        Returns {"success": True} or {"success": False, "error": "..."}.
        """
        args = ["schtasks", "/delete", "/tn", TASK_NAME, "/f"]

        try:
            result = subprocess.run(args, capture_output=True, text=True)
            if result.returncode == 0:
                logger.info("Auto-start scheduled task removed")
                return {"success": True}
            else:
                error = result.stderr.strip() or "Unknown error"
                logger.error(f"Failed to remove scheduled task: {error}")
                return {"success": False, "error": error}
        except Exception as e:
            logger.error(f"Failed to remove scheduled task: {e}")
            return {"success": False, "error": str(e)}

    @staticmethod
    def is_auto_start_enabled() -> bool:
        """Check if the scheduled task exists."""
        args = ["schtasks", "/query", "/tn", TASK_NAME]
        try:
            result = subprocess.run(args, capture_output=True, text=True)
            return result.returncode == 0
        except Exception:
            return False
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_scheduler.py -v
```

Expected: All 5 tests PASS

- [ ] **Step 5: Commit**

```bash
git add bs_algo/engine/scheduler.py tests/test_scheduler.py
git commit -m "feat: add Scheduler for Windows Task Scheduler auto-start integration"
```

---

## Task 5: Create daily summary generator

**Files:**
- Modify: `bs_algo/engine/signal_manager.py` (add `data_dir` param + summary methods)
- Modify: `bs_algo/db/database.py` (add `get_todays_signals()` and `get_todays_trades()`)
- Modify: `bs_algo/web/app.py` (pass `data_dir` to SignalManager, store `self.data_dir` on AppState)
- Test: `tests/test_daily_summary.py`

**Pre-requisite wiring (do first):**

- [ ] **Step 0a: Add `data_dir` to SignalManager.__init__()**

In `bs_algo/engine/signal_manager.py`, add `data_dir` parameter to `__init__()` and store it:

```python
    def __init__(self, settings, angel_client, position_manager, order_executor, option_analyzer, database, data_dir):
        self.data_dir = data_dir
        # ... rest of existing init
```

- [ ] **Step 0b: Pass `data_dir` from AppState and store as instance attribute**

In `bs_algo/web/app.py`, in `AppState.__init__()`:
- Add `self.data_dir = data_dir` so it's accessible from API endpoints
- Pass `data_dir=data_dir` to the `SignalManager(...)` constructor call

- [ ] **Step 0c: Add `get_todays_signals()` and `get_todays_trades()` to Database**

In `bs_algo/db/database.py`, add these methods to the `Database` class:

```python
    def get_todays_signals(self) -> list:
        """Return all signals logged today."""
        from datetime import date
        today = date.today().isoformat()
        cursor = self.conn.execute(
            "SELECT * FROM signals WHERE date(timestamp) = ?", (today,)
        )
        return [dict(row) for row in cursor.fetchall()]

    def get_todays_trades(self) -> list:
        """Return all trades executed today."""
        from datetime import date
        today = date.today().isoformat()
        cursor = self.conn.execute(
            "SELECT * FROM trades WHERE date(timestamp) = ?", (today,)
        )
        return [dict(row) for row in cursor.fetchall()]
```

**Note:** Verify the actual table names and column names in `bs_algo/db/models.py` before implementing. The queries above assume `signals` and `trades` tables with a `timestamp` column. Adjust if the schema differs.

- [ ] **Step 1: Write failing tests**

```python
# tests/test_daily_summary.py
import os, sys, json, tempfile, pytest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def make_mock_signal_manager(tmp_path):
    """Create a SignalManager-like object with mocked dependencies for summary testing."""
    from bs_algo.engine.signal_manager import SignalManager

    sm = MagicMock(spec=SignalManager)
    sm.data_dir = str(tmp_path)
    sm._generate_daily_summary = SignalManager._generate_daily_summary.__get__(sm)
    sm._save_daily_summary = SignalManager._save_daily_summary.__get__(sm)
    return sm


def test_generate_daily_summary_structure(tmp_path):
    sm = make_mock_signal_manager(tmp_path)
    # Mock the DB to return test data
    sm.db.get_todays_signals.return_value = [
        {"direction": "BUY"}, {"direction": "BUY"}, {"direction": "SELL"}
    ]
    sm.db.get_todays_trades.return_value = [
        {"pnl": 2000, "result": "win"},
        {"pnl": -750, "result": "loss"},
    ]
    sm.settings.get_setting.return_value = "paper"

    summary = sm._generate_daily_summary()

    assert summary["signals"]["total"] == 3
    assert summary["signals"]["buy"] == 2
    assert summary["signals"]["sell"] == 1
    assert summary["trades"]["total"] == 2
    assert summary["trades"]["wins"] == 1
    assert summary["trades"]["losses"] == 1
    assert summary["pnl"]["net"] == 1250.0
    assert summary["pnl"]["best_trade"] == 2000
    assert summary["pnl"]["worst_trade"] == -750


def test_save_daily_summary_writes_json(tmp_path):
    sm = make_mock_signal_manager(tmp_path)
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    sm.data_dir = str(tmp_path)

    summary = {
        "date": "2026-03-30",
        "signals": {"total": 1, "buy": 1, "sell": 0},
        "trades": {"total": 0, "wins": 0, "losses": 0},
        "pnl": {"net": 0, "best_trade": 0, "worst_trade": 0, "currency": "INR"},
        "mode": "paper",
        "indices_active": [],
    }
    sm._save_daily_summary(summary)

    path = logs_dir / "daily_summary_2026-03-30.json"
    assert path.exists()
    data = json.loads(path.read_text())
    assert data["signals"]["total"] == 1
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_daily_summary.py -v
```

Expected: FAIL — `_generate_daily_summary` not found on SignalManager

- [ ] **Step 3: Add daily summary methods to SignalManager**

In `bs_algo/engine/signal_manager.py`, add these two methods to the `SignalManager` class (before `_check_market_close`):

```python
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
        import json
        logs_dir = os.path.join(self.data_dir, "logs")
        os.makedirs(logs_dir, exist_ok=True)
        path = os.path.join(logs_dir, f"daily_summary_{summary['date']}.json")
        with open(path, "w") as f:
            json.dump(summary, f, indent=2)
        logger.info(f"Daily summary saved to {path}")
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_daily_summary.py -v
```

Expected: All 2 tests PASS

- [ ] **Step 5: Commit**

```bash
git add bs_algo/engine/signal_manager.py tests/test_daily_summary.py
git commit -m "feat: add daily summary generation and JSON logging to signal manager"
```

---

## Task 6: Hook NotificationManager into SignalManager

**Files:**
- Modify: `bs_algo/engine/signal_manager.py` (multiple hook points)
- Modify: `bs_algo/web/app.py` (wire up NotificationManager at startup)

- [ ] **Step 1: Add NotificationManager as a dependency of SignalManager**

In `bs_algo/engine/signal_manager.py`, add to the imports at the top:

```python
from bs_algo.engine.notifications import NotificationManager
```

In the `__init__` method (around line 53), add after `self.callbacks = []`:

```python
        self.notifier = NotificationManager(settings)
```

- [ ] **Step 2: Hook notification calls at each trigger point**

**In `_handle_signal()` (around line 497, after the existing `_notify()` call):**

```python
        self.notifier.notify_signal_detected(signal_data)
```

**In `_execute_signal()` (after successful execution, around line 565):**

```python
            self.notifier.notify_trade_executed(signal_data)
```

**In `_check_positions()` (around line 720-741), where SL/TP exits happen — after each exit:**

For stop-loss hits:
```python
                self.notifier.notify_stop_loss_hit({"index_name": pos.get("index_name", ""), "pnl": pos.get("pnl", 0)})
```

For target hits:
```python
                self.notifier.notify_target_hit({"index_name": pos.get("index_name", ""), "pnl": pos.get("pnl", 0)})
```

**In the existing broker connection lost alert (around line 248):**

```python
        self.notifier.notify_connection_lost()
```

**In `_check_daily_loss_limit()` (around line 753-756):**

```python
            self.notifier.notify_daily_loss_limit(daily_loss)
```

**In `_check_market_close()` at the 3:25 PM warning (around line 700-702):**

```python
            self.notifier.notify_market_closing()
```

- [ ] **Step 3: Hook daily summary into market close sequence**

In `_check_market_close()`, modify the 3:30 PM block (around lines 715-718). **Before** `await self.stop()`, add:

```python
            # Generate and dispatch daily summary
            try:
                summary = self._generate_daily_summary()
                self._save_daily_summary(summary)
                self.notifier.notify_daily_summary(summary)
            except Exception as e:
                logger.error(f"Daily summary failed: {e}")
```

- [ ] **Step 4: Run existing tests to check nothing broke**

```bash
pytest tests/ -v
```

Expected: All tests PASS

- [ ] **Step 5: Commit**

```bash
git add bs_algo/engine/signal_manager.py
git commit -m "feat: hook NotificationManager into signal manager for all 8 trading events"
```

---

## Task 7: Refactor main.py for --scheduled flag and programmatic shutdown

**Files:**
- Modify: `bs_algo/main.py`

- [ ] **Step 1: Add argparse and --scheduled flag**

In `bs_algo/main.py`, add to imports:

```python
import argparse
```

At the top of `main()`, before the directory setup:

```python
    parser = argparse.ArgumentParser(description="BS Algo Trader")
    parser.add_argument("--scheduled", action="store_true",
                        help="Launched by Task Scheduler — enables auto-stop, suppresses browser")
    args = parser.parse_args()
```

- [ ] **Step 2: Suppress browser open when --scheduled**

Replace the browser-opening block (around lines 97-102):

```python
    if not args.scheduled:
        def _open():
            import time; time.sleep(1.5)
            webbrowser.open(url)
        threading.Thread(target=_open, daemon=True).start()
```

- [ ] **Step 3: Refactor uvicorn to use Server instance**

Replace the `uvicorn.run()` call (around lines 113-119) with:

```python
    config = uvicorn.Config(
        "bs_algo.web.app:app",
        host="127.0.0.1",
        port=port,
        log_level="warning",
        reload=False,
    )
    server = uvicorn.Server(config)

    # Store server reference and scheduled flag so signal_manager can trigger shutdown
    import bs_algo.web.app as web_app
    web_app.uvicorn_server = server
    web_app.is_scheduled = args.scheduled

    server.run()
```

- [ ] **Step 4: Test manually**

```bash
python bs_algo/main.py --scheduled
```

Expected: App starts without opening browser. Verify in logs: `Starting BS Algo Trader on http://localhost:5000`

```bash
python bs_algo/main.py
```

Expected: App starts AND opens browser as before.

- [ ] **Step 5: Commit**

```bash
git add bs_algo/main.py
git commit -m "feat: add --scheduled flag, refactor uvicorn for programmatic shutdown"
```

---

## Task 8: Implement auto-stop at 3:35 PM

**Files:**
- Modify: `bs_algo/engine/signal_manager.py` (market close method)
- Modify: `bs_algo/web/app.py` (expose shutdown reference)

- [ ] **Step 1: Add auto-stop logic to _check_market_close()**

In `bs_algo/engine/signal_manager.py`, in the `_check_market_close()` method, **after** the existing `await self.stop()` at 3:30 PM, add:

```python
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
```

Add a helper method to the class:

```python
    @staticmethod
    def _trigger_shutdown(server):
        """Set uvicorn server to exit."""
        logger.info("Auto-stop: shutting down server now")
        server.should_exit = True
```

- [ ] **Step 2: Add module-level variables to app.py**

In `bs_algo/web/app.py`, add near the top (after imports):

```python
# Set by main.py at startup — used by signal_manager for auto-stop
uvicorn_server = None
is_scheduled = False
```

- [ ] **Step 3: Run tests**

```bash
pytest tests/ -v
```

Expected: All tests PASS

- [ ] **Step 4: Commit**

```bash
git add bs_algo/engine/signal_manager.py bs_algo/web/app.py
git commit -m "feat: implement auto-stop server shutdown at 3:35 PM when auto-started"
```

---

## Task 9: Add scheduling + notification API endpoints

**Files:**
- Modify: `bs_algo/web/app.py`

- [ ] **Step 1: Add scheduling API endpoints**

In `bs_algo/web/app.py`, add these routes after the existing settings routes:

```python
@app.get("/api/scheduling/status")
async def get_scheduling_status():
    """Get current auto-start status."""
    from bs_algo.engine.scheduler import Scheduler
    return {
        "auto_start_enabled": Scheduler.is_auto_start_enabled(),
        "auto_stop": state.settings.get_setting("auto_stop", True),
    }


@app.post("/api/scheduling/auto-start")
async def toggle_auto_start(request: Request):
    """Enable or disable auto-start."""
    from bs_algo.engine.scheduler import Scheduler
    body = await request.json()
    enable = body.get("enable", False)

    if enable:
        import sys, os
        python_path = sys.executable
        main_path = os.path.join(os.environ.get("BS_ALGO_BASE_DIR", ""), "bs_algo", "main.py")
        project_dir = os.environ.get("BS_ALGO_BASE_DIR", "")
        result = Scheduler.enable_auto_start(python_path, main_path, project_dir)
    else:
        result = Scheduler.disable_auto_start()

    if result["success"]:
        state.settings.update_setting("auto_start", enable)
    return result


@app.post("/api/scheduling/auto-stop")
async def toggle_auto_stop(request: Request):
    """Enable or disable auto-stop."""
    body = await request.json()
    enable = body.get("enable", True)
    state.settings.update_setting("auto_stop", enable)
    return {"success": True}
```

- [ ] **Step 2: Add notification settings API endpoints**

```python
@app.get("/api/notifications/settings")
async def get_notification_settings():
    """Get all notification toggle states."""
    return {
        "toast_enabled": state.settings.get_setting("notification_toast_enabled", True),
        "sound_enabled": state.settings.get_setting("notification_sound_enabled", True),
        "events": state.settings.get_setting("notification_events", {}),
    }


@app.post("/api/notifications/settings")
async def update_notification_settings(request: Request):
    """Update notification toggle states."""
    body = await request.json()
    state.settings.update_settings_bulk(body)
    return {"success": True}


@app.get("/api/notifications/summaries")
async def get_daily_summaries():
    """Get list of past daily summaries."""
    import glob, json
    logs_dir = os.path.join(state.data_dir, "logs")
    files = sorted(glob.glob(os.path.join(logs_dir, "daily_summary_*.json")), reverse=True)
    summaries = []
    for f in files[:30]:  # last 30 days
        try:
            with open(f) as fh:
                summaries.append(json.load(fh))
        except Exception:
            pass
    return {"summaries": summaries}
```

- [ ] **Step 3: Add notifications page route**

```python
@app.get("/notifications", response_class=HTMLResponse)
async def notifications_page(request: Request):
    return templates.TemplateResponse("notifications.html", {"request": request})
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/ -v
```

Expected: All tests PASS

- [ ] **Step 5: Commit**

```bash
git add bs_algo/web/app.py
git commit -m "feat: add API endpoints for scheduling and notification settings"
```

---

## Task 10: Add scheduling UI to Execution Settings page

**Files:**
- Modify: `bs_algo/web/templates/execution.html`

- [ ] **Step 1: Add Scheduling section HTML**

In `bs_algo/web/templates/execution.html`, add a new card section **after** the Exit Rules section (after line 531):

```html
    <!-- ── Scheduling ────────────────────── -->
    <div class="card">
      <h3 class="section-title">Scheduling</h3>

      <div class="field-row" style="display:flex; align-items:center; justify-content:space-between;">
        <div>
          <label for="auto_start">Auto-Start (9:10 AM Weekdays)</label>
          <div class="hint" id="auto_start_status">Checking status...</div>
        </div>
        <label class="toggle">
          <input type="checkbox" id="auto_start" onchange="toggleAutoStart(this.checked)">
          <span class="slider"></span>
        </label>
      </div>

      <div class="field-row" style="display:flex; align-items:center; justify-content:space-between; margin-top:12px;">
        <div>
          <label for="auto_stop">Auto-Stop (3:35 PM)</label>
          <div class="hint">Only applies when auto-started via scheduler</div>
        </div>
        <label class="toggle">
          <input type="checkbox" id="auto_stop" onchange="toggleAutoStop(this.checked)">
          <span class="slider"></span>
        </label>
      </div>
    </div>
```

- [ ] **Step 2: Add scheduling JavaScript**

Add to the `<script>` section of `execution.html`:

```javascript
    // ── Scheduling ──────────────────────────────
    async function fetchSchedulingStatus() {
        try {
            const res = await fetch('/api/scheduling/status');
            const data = await res.json();
            document.getElementById('auto_start').checked = data.auto_start_enabled;
            document.getElementById('auto_stop').checked = data.auto_stop;
            document.getElementById('auto_start_status').textContent =
                data.auto_start_enabled ? 'Scheduled for 9:10 AM weekdays' : 'Not scheduled';
        } catch (e) {
            console.error('Failed to fetch scheduling status', e);
        }
    }

    async function toggleAutoStart(enable) {
        const statusEl = document.getElementById('auto_start_status');
        statusEl.textContent = enable ? 'Enabling...' : 'Disabling...';
        try {
            const res = await fetch('/api/scheduling/auto-start', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({enable})
            });
            const data = await res.json();
            if (data.success) {
                statusEl.textContent = enable ? 'Scheduled for 9:10 AM weekdays' : 'Not scheduled';
            } else {
                statusEl.textContent = 'Error: ' + (data.error || 'Unknown');
                document.getElementById('auto_start').checked = !enable;
            }
        } catch (e) {
            statusEl.textContent = 'Error: ' + e.message;
            document.getElementById('auto_start').checked = !enable;
        }
    }

    async function toggleAutoStop(enable) {
        try {
            await fetch('/api/scheduling/auto-stop', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({enable})
            });
        } catch (e) {
            console.error('Failed to toggle auto-stop', e);
        }
    }

    // Fetch on page load
    fetchSchedulingStatus();
```

- [ ] **Step 3: Test manually**

Start the app, navigate to Execution Settings. Verify:
- Scheduling section appears below Exit Rules
- Auto-Start toggle shows status text
- Auto-Stop toggle works

- [ ] **Step 4: Commit**

```bash
git add bs_algo/web/templates/execution.html
git commit -m "feat: add scheduling toggles to Execution Settings page"
```

---

## Task 11: Create Notifications page

**Files:**
- Create: `bs_algo/web/templates/notifications.html`
- Modify: `bs_algo/web/templates/dashboard.html` (add sidebar nav item)

- [ ] **Step 1: Create notifications.html**

Create `bs_algo/web/templates/notifications.html`. This should follow the exact same HTML structure, CSS variables, sidebar, and patterns used in `execution.html`. Key sections:

```html
{% extends "dashboard.html" %}
```

**If templates don't use extends** (they don't — each is a standalone page), create a full standalone page copying the same `<head>`, sidebar, and layout from `execution.html`, with these content changes:

**Page title:** "Notifications"

**Master Toggles section:**
```html
    <div class="card">
      <h3 class="section-title">Master Controls</h3>
      <div class="field-row" style="display:flex; align-items:center; justify-content:space-between;">
        <label>All Toast Notifications</label>
        <label class="toggle">
          <input type="checkbox" id="master_toast" onchange="toggleMasterToast(this.checked)">
          <span class="slider"></span>
        </label>
      </div>
      <div class="field-row" style="display:flex; align-items:center; justify-content:space-between; margin-top:12px;">
        <label>All Sound Alerts</label>
        <label class="toggle">
          <input type="checkbox" id="master_sound" onchange="toggleMasterSound(this.checked)">
          <span class="slider"></span>
        </label>
      </div>
    </div>
```

**Event Toggles table:**
```html
    <div class="card">
      <h3 class="section-title">Event Notifications</h3>
      <table class="notif-table" style="width:100%; border-collapse:collapse;">
        <thead>
          <tr>
            <th style="text-align:left; padding:8px;">Event</th>
            <th style="text-align:center; padding:8px;">Toast</th>
            <th style="text-align:center; padding:8px;">Sound</th>
          </tr>
        </thead>
        <tbody id="event_toggles">
          <!-- Populated by JS -->
        </tbody>
      </table>
    </div>
```

**Daily Summary section:**
```html
    <div class="card">
      <h3 class="section-title">Daily Summary</h3>
      <div id="today_summary">No summary available yet.</div>
      <button class="btn" onclick="showPastSummaries()" style="margin-top:12px;">View Past Summaries</button>
      <div id="past_summaries" style="display:none; margin-top:12px;"></div>
    </div>
```

**JavaScript for the page:**

```javascript
const EVENT_LABELS = {
    signal_detected: "New Signal Detected",
    trade_executed: "Trade Executed",
    stop_loss_hit: "Stop-Loss Hit",
    target_hit: "Target Hit",
    connection_lost: "Broker Connection Lost",
    daily_loss_limit: "Daily Loss Limit Exceeded",
    market_closing: "Market Closing in 5 min",
    daily_summary: "Daily Summary",
};

async function fetchNotificationSettings() {
    const res = await fetch('/api/notifications/settings');
    const data = await res.json();

    document.getElementById('master_toast').checked = data.toast_enabled;
    document.getElementById('master_sound').checked = data.sound_enabled;

    const tbody = document.getElementById('event_toggles');
    tbody.innerHTML = '';
    for (const [key, label] of Object.entries(EVENT_LABELS)) {
        const evt = data.events[key] || {toast: true, sound: false};
        tbody.innerHTML += `
            <tr>
                <td style="padding:8px;">${label}</td>
                <td style="text-align:center; padding:8px;">
                    <label class="toggle toggle-sm">
                        <input type="checkbox" data-event="${key}" data-type="toast"
                               ${evt.toast ? 'checked' : ''} onchange="saveEventToggle()">
                        <span class="slider"></span>
                    </label>
                </td>
                <td style="text-align:center; padding:8px;">
                    <label class="toggle toggle-sm">
                        <input type="checkbox" data-event="${key}" data-type="sound"
                               ${evt.sound ? 'checked' : ''} onchange="saveEventToggle()">
                        <span class="slider"></span>
                    </label>
                </td>
            </tr>`;
    }
}

async function saveEventToggle() {
    const events = {};
    document.querySelectorAll('#event_toggles input[type=checkbox]').forEach(el => {
        const event = el.dataset.event;
        const type = el.dataset.type;
        if (!events[event]) events[event] = {};
        events[event][type] = el.checked;
    });
    await fetch('/api/notifications/settings', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({notification_events: events})
    });
}

async function toggleMasterToast(enabled) {
    await fetch('/api/notifications/settings', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({notification_toast_enabled: enabled})
    });
    // Update all individual toast toggles visually
    document.querySelectorAll('#event_toggles input[data-type="toast"]').forEach(el => {
        el.checked = enabled;
    });
    await saveEventToggle();
}

async function toggleMasterSound(enabled) {
    await fetch('/api/notifications/settings', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({notification_sound_enabled: enabled})
    });
    document.querySelectorAll('#event_toggles input[data-type="sound"]').forEach(el => {
        el.checked = enabled;
    });
    await saveEventToggle();
}

async function fetchSummaries() {
    const res = await fetch('/api/notifications/summaries');
    const data = await res.json();
    if (data.summaries.length > 0) {
        const today = data.summaries[0];
        document.getElementById('today_summary').innerHTML =
            `<strong>${today.date}:</strong> ${today.signals.total} signals, ` +
            `${today.trades.total} trades, P&L: ₹${today.pnl.net.toLocaleString()}`;
    }
    return data.summaries;
}

let pastSummariesLoaded = false;
async function showPastSummaries() {
    const container = document.getElementById('past_summaries');
    if (container.style.display !== 'none') {
        container.style.display = 'none';
        return;
    }
    container.style.display = 'block';
    if (pastSummariesLoaded) return;

    const res = await fetch('/api/notifications/summaries');
    const data = await res.json();
    if (data.summaries.length === 0) {
        container.innerHTML = '<p>No summaries yet.</p>';
        return;
    }
    let html = '<table style="width:100%; border-collapse:collapse;">';
    html += '<tr><th style="text-align:left;padding:6px;">Date</th><th>Signals</th><th>Trades</th><th>P&L</th></tr>';
    for (const s of data.summaries) {
        const pnlColor = s.pnl.net >= 0 ? 'var(--green)' : 'var(--red)';
        html += `<tr>
            <td style="padding:6px;">${s.date}</td>
            <td style="text-align:center;">${s.signals.total}</td>
            <td style="text-align:center;">${s.trades.total}</td>
            <td style="text-align:center; color:${pnlColor};">₹${s.pnl.net.toLocaleString()}</td>
        </tr>`;
    }
    html += '</table>';
    container.innerHTML = html;
    pastSummariesLoaded = true;
}

// Load on page ready
fetchNotificationSettings();
fetchSummaries();
```

- [ ] **Step 2: Add "Notifications" to the sidebar in dashboard.html**

In `bs_algo/web/templates/dashboard.html`, in the sidebar nav (around lines 473-499), add after the "Performance" nav item:

```html
        <a href="/notifications" class="nav-item">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/>
            <path d="M13.73 21a2 2 0 0 1-3.46 0"/>
          </svg>
          Notifications
        </a>
```

Also add the same nav item to `notifications.html` sidebar (with `class="nav-item active"` on the Notifications link).

- [ ] **Step 3: Also add the sidebar Notifications link to execution.html and all other template pages**

Each template page has its own sidebar copy. Add the Notifications nav item to all of them so the sidebar is consistent across pages.

- [ ] **Step 4: Test manually**

Start the app, click "Notifications" in sidebar. Verify:
- Master toggles appear and work
- All 8 events listed with toggle switches
- Daily Summary section shows (empty initially)
- Past Summaries button works

- [ ] **Step 5: Commit**

```bash
git add bs_algo/web/templates/notifications.html bs_algo/web/templates/dashboard.html bs_algo/web/templates/execution.html
git commit -m "feat: add Notifications page with event toggles and daily summary display"
```

---

## Task 12: End-to-end manual testing

**Files:** None (testing only)

- [ ] **Step 1: Test notification system**

Start the app, then in a Python shell:

```python
import asyncio
from bs_algo.engine.notifications import NotificationManager
from unittest.mock import MagicMock

settings = MagicMock()
settings.get_setting.side_effect = lambda k, d=None: {
    "notification_toast_enabled": True,
    "notification_sound_enabled": True,
    "notification_events": {"signal_detected": {"toast": True, "sound": True}},
}.get(k, d)

nm = NotificationManager(settings)
nm.notify_signal_detected({"index_name": "NIFTY 50", "direction": "BUY", "entry_price": 22500})
```

Expected: Windows toast notification appears + double beep sound

- [ ] **Step 2: Test scheduling**

In Execution Settings, toggle Auto-Start ON. Verify:
- Status shows "Scheduled for 9:10 AM weekdays"
- Open Windows Task Scheduler (taskschd.msc) → confirm `BS_Algo_Trader` task exists
- Toggle OFF → task disappears from Task Scheduler

- [ ] **Step 3: Test notification toggles**

Go to Notifications page:
- Toggle "All Sound" OFF → verify no sound on next notification
- Toggle individual event toast OFF → verify no toast for that event
- Toggle back ON → verify restored

- [ ] **Step 4: Run full test suite**

```bash
pytest tests/ -v
```

Expected: All tests PASS

- [ ] **Step 5: Final commit**

```bash
git add -A
git commit -m "feat: complete auto-scheduling and notifications system"
```
