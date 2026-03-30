# Auto-Scheduling & Notifications Design

**Date:** 2026-03-30
**Status:** Final

## Problem

The app requires manual startup every morning. If the user isn't at their desk at 9:15 AM, they miss signals. There are no desktop notifications or sound alerts — the user must be watching the dashboard to know what's happening.

## Goals

1. App auto-starts before market open and auto-stops after market close on weekdays
2. Windows desktop toast notifications + sound alerts for key trading events
3. Daily summary at market close (toast + log file)
4. All notifications individually toggleable from a dedicated Notifications page
5. Scheduling controls added to existing Execution Settings page

---

## 1. Auto-Start (Windows Task Scheduler)

### Behavior

- **Toggle:** "Enable Auto-Start" in Execution Settings page
- **When enabled:** Creates a Windows Task Scheduler task `BS_Algo_Trader` via `schtasks`
  - Runs `python main.py --scheduled` at **9:10 AM**, Monday–Friday
  - Uses the current Python executable path and project directory
- **When disabled:** Removes the `BS_Algo_Trader` scheduled task
- **Status display:** Shows "Scheduled for 9:10 AM weekdays" or "Not scheduled"

### Implementation

- New file: `bs_algo/engine/scheduler.py`
  - `enable_auto_start()` — creates the scheduled task, returns success/failure + error message
  - `disable_auto_start()` — removes the scheduled task
  - `is_auto_start_enabled()` — checks if the task exists
- **Working directory:** The scheduled task MUST set the working directory to the project root, otherwise the app will fail to find config, templates, databases, etc.
- **Run-as user:** Task runs as current user (not SYSTEM) so toast notifications are visible
- **PyInstaller detection:** If `sys.frozen` is set, use the `.exe` path instead of `python main.py`
- Task creation command wraps with `cmd /c "cd /d <project_dir> && <python_or_exe> <main_path> --scheduled"` to ensure correct working directory
- Removal: `schtasks /delete /tn "BS_Algo_Trader" /f`
- **Error handling:** Capture `subprocess` return code and stderr. If `schtasks` fails (e.g., corporate Group Policy, insufficient permissions), return the error to the frontend for display

---

## 2. Auto-Stop

### Behavior

- **Toggle:** "Enable Auto-Stop" in Execution Settings page (only relevant when auto-started)
- **When enabled + app was auto-started (`--scheduled` flag):**
  1. At 3:30 PM: Generate and send daily summary
  2. At 3:35 PM: Gracefully shut down the server
- **When manually started:** Auto-stop does NOT trigger (no surprise shutdowns)
- **Shutdown sequence:** Stop signal engine → close WebSocket connections → stop Uvicorn

### Implementation

- **`argparse` added to `main.py`:** Currently `main.py` has no argument parser. Add `argparse` with `--scheduled` flag.
  - When `--scheduled` is passed: suppress `webbrowser.open()` (no user present), enable auto-stop logic
  - Store the `--scheduled` state in a module-level variable accessible to `signal_manager.py`
- **Uvicorn refactor:** Currently `main.py` uses `uvicorn.run()` (blocking). Refactor to use `uvicorn.Config` + `uvicorn.Server` so we hold a reference to the server instance. Shutdown via `server.should_exit = True`.
- **Modified 3:30 PM sequence in `signal_manager._check_market_close()`:**
  1. Generate daily summary (notifications + log file)
  2. Stop signal engine (existing logic)
  3. If `--scheduled` + auto-stop enabled: set `server.should_exit = True` after 5-minute delay (3:35 PM)
- Auto-stop setting stored in `settings.json` under `scheduling.auto_stop`

---

## 3. Notifications System

### Architecture

- New file: `bs_algo/engine/notifications.py`
  - `NotificationManager` class
  - Sends Windows toast notifications via `winotify` (pure Python, pip-installable, no admin needed, supports Windows 10/11 natively)
  - Plays sound alerts via `winsound.PlaySound()` with `SND_ASYNC` flag (non-blocking) using custom WAV files, or `winsound.Beep()` via `asyncio.to_thread()` to avoid blocking the event loop
  - Checks per-event toggle settings before firing

### 8 Notification Events

| # | Event | Default Toast | Default Sound | Trigger Location |
|---|-------|:---:|:---:|---|
| 1 | New signal detected (BUY/SELL) | ON | ON | `signal_manager._notify()` |
| 2 | Trade executed | ON | ON | `signal_manager._execute_signal()` |
| 3 | Stop-loss hit | ON | ON | `signal_manager._check_positions()` SL detection |
| 4 | Target hit | ON | ON | `signal_manager._check_positions()` TP detection |
| 5 | Broker connection lost | ON | ON | `signal_manager` connection alert |
| 6 | Daily loss limit exceeded | ON | ON | `signal_manager` loss limit check |
| 7 | Market closing in 5 min | ON | OFF | `signal_manager` market close warning |
| 8 | Daily summary | ON | OFF | New: 3:30 PM summary generation |

### Toast Notification Details

- Uses `winotify` Python library (pure Python, pip install, Windows 10/11 native toasts)
- App name shown: "BS Algo Trader"
- Toast includes: event type, index name, direction, price (where applicable)

### Sound Alert Details

- Uses `winsound.Beep(frequency, duration)` from Python stdlib
- Different tones for different event types:
  - Signal/Trade: short double beep
  - SL/Loss limit: lower tone, longer
  - TP: higher tone, pleasant
  - Connection lost: rapid triple beep
  - Market closing: single soft beep

### Integration

- `NotificationManager` registers as a callback via `signal_manager.on_signal()`
- SL/TP notifications hook into `signal_manager._check_positions()` (where SL/TP detection actually happens), NOT `position_manager.py` directly
- Each event handler checks its individual toggle before firing

---

## 4. Daily Summary

### Content

Generated at 3:30 PM IST:
- Total signals fired (count by direction)
- Trades executed (count)
- Wins / Losses
- Net P&L (₹)
- Best trade / Worst trade

### Output

1. **Windows toast notification** — condensed one-liner: "3 signals, 2 trades, P&L: ₹1,250"
2. **Log file** — `data/logs/daily_summary_YYYY-MM-DD.json` with full details

### Daily Summary JSON Schema

```json
{
  "date": "2026-03-30",
  "signals": {
    "total": 3,
    "buy": 2,
    "sell": 1
  },
  "trades": {
    "total": 2,
    "wins": 1,
    "losses": 1
  },
  "pnl": {
    "net": 1250.00,
    "best_trade": 2000.00,
    "worst_trade": -750.00,
    "currency": "INR"
  },
  "mode": "paper",
  "indices_active": ["NIFTY 50", "BANK NIFTY"]
}
```

### Past Summaries

- Viewable from the Notifications page
- Simple list showing date, signal count, trade count, P&L
- Reads from `data/logs/daily_summary_*.json` files

---

## 5. UI Changes

### Execution Settings Page (existing — add section)

Add at the bottom, clearly separated:

**Scheduling section:**
- "Auto-Start" toggle — with status text ("Scheduled for 9:10 AM weekdays" / "Not scheduled")
- "Auto-Stop" toggle — with note: "Only applies when auto-started"

### Notifications Page (new sidebar tab)

**Layout:**

```
┌─────────────────────────────────────────────┐
│  Notifications                              │
├─────────────────────────────────────────────┤
│  Master Toggles                             │
│  [All Toast: ON/OFF]  [All Sound: ON/OFF]   │
├─────────────────────────────────────────────┤
│  Event                    │ Toast │ Sound   │
│  ─────────────────────────┼───────┼──────── │
│  New signal detected      │  ●    │  ●      │
│  Trade executed            │  ●    │  ●      │
│  Stop-loss hit             │  ●    │  ●      │
│  Target hit                │  ●    │  ●      │
│  Broker connection lost    │  ●    │  ●      │
│  Daily loss limit exceeded │  ●    │  ●      │
│  Market closing in 5 min   │  ●    │  ○      │
│  Daily summary             │  ●    │  ○      │
├─────────────────────────────────────────────┤
│  Daily Summary                              │
│  Today: 3 signals, 2 trades, P&L: ₹1,250   │
│  [View Past Summaries]                      │
└─────────────────────────────────────────────┘
```

● = enabled, ○ = disabled

**Master toggle behavior:**
- Turning "All Toast" OFF disables all toast toggles
- Turning "All Toast" ON enables all toast toggles
- Individual toggles still work independently after

---

## 6. Settings Persistence

All new settings stored in `config/settings.json` via `settings_manager.py`.

**Note:** The existing `SettingsManager` uses flat `dict.update()` merging. Since notification settings use nested structures, `SettingsManager` needs a `_deep_merge()` utility added so that updating one nested key doesn't overwrite the entire `notifications` object.

Schema:

```json
{
  "scheduling": {
    "auto_start": false,
    "auto_stop": true
  },
  "notifications": {
    "toast_enabled": true,
    "sound_enabled": true,
    "events": {
      "signal_detected": { "toast": true, "sound": true },
      "trade_executed": { "toast": true, "sound": true },
      "stop_loss_hit": { "toast": true, "sound": true },
      "target_hit": { "toast": true, "sound": true },
      "connection_lost": { "toast": true, "sound": true },
      "daily_loss_limit": { "toast": true, "sound": true },
      "market_closing": { "toast": true, "sound": false },
      "daily_summary": { "toast": true, "sound": false }
    }
  }
}
```

---

## 7. New Files

| File | Purpose |
|------|---------|
| `bs_algo/engine/scheduler.py` | Windows Task Scheduler create/remove |
| `bs_algo/engine/notifications.py` | NotificationManager: toast + sound + toggles |

## 8. Modified Files

| File | Changes |
|------|---------|
| `bs_algo/main.py` | Add `--scheduled` flag, auto-stop logic |
| `bs_algo/engine/signal_manager.py` | Hook NotificationManager, daily summary generation |
| `bs_algo/trading/position_manager.py` | (no changes — SL/TP hooks go through signal_manager) |
| `bs_algo/config/settings_manager.py` | Add scheduling + notification settings |
| `bs_algo/web/app.py` | API endpoints for notification/scheduling settings |
| `bs_algo/web/templates/dashboard.html` | Notifications page, scheduling UI in Execution Settings |

---

## 9. Dependencies

- `winsound` — Python stdlib (no install needed)
- `winotify` — pip install (`pip install winotify`) — pure Python Windows toast notifications
- `argparse` — Python stdlib (no install needed)
- No other new packages required
