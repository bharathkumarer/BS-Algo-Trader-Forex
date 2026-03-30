# tests/test_daily_summary.py
import os, sys, json, pytest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))


def make_mock_signal_manager(tmp_path):
    from bs_algo.engine.signal_manager import SignalManager
    sm = MagicMock(spec=SignalManager)
    sm.data_dir = str(tmp_path)
    sm.db = MagicMock()
    sm.settings = MagicMock()
    sm._generate_daily_summary = SignalManager._generate_daily_summary.__get__(sm)
    sm._save_daily_summary = SignalManager._save_daily_summary.__get__(sm)
    return sm


def test_generate_daily_summary_structure(tmp_path):
    sm = make_mock_signal_manager(tmp_path)
    sm.db.get_todays_signals.return_value = [
        {"direction": "BUY"}, {"direction": "BUY"}, {"direction": "SELL"}
    ]
    sm.db.get_todays_trades.return_value = [
        {"pnl": 2000, "result": "win"},
        {"pnl": -750, "result": "loss"},
    ]
    sm.settings.get_setting.return_value = "paper"
    sm.settings.get_enabled_indices.return_value = {
        "NIFTY": {"name": "NIFTY 50"}, "BANKNIFTY": {"name": "BANK NIFTY"}
    }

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
