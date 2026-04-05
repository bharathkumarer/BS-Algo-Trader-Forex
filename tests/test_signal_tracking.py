"""Verify signal result tracking saves and updates correctly."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bs_algo.db.database import Database


def test_signal_insert_with_prices():
    db_path = os.path.join(tempfile.gettempdir(), "test_sig.db")
    try:
        db = Database(db_path)
        sig_id = db.insert_signal({
            "timestamp": "2026-04-02T10:00:00",
            "index_name": "NIFTY",
            "direction": "BUY",
            "signal_path": "ICT Confluence",
            "confluence_score": 65.0,
            "factor_count": 5,
            "entry_price": 23500.0,
            "sl_price": 23450.0,
            "tp_price": 23600.0,
            "rr": 2.0,
            "momentum": 0.65,
            "was_executed": 0,
            "was_skipped": 0,
        })
        assert sig_id > 0

        signals = db.get_signals(limit=1)
        sig = signals[0]
        assert sig["entry_price"] == 23500.0, f"entry_price is {sig['entry_price']}"
        assert sig["sl_price"] == 23450.0, f"sl_price is {sig['sl_price']}"
        assert sig["tp_price"] == 23600.0, f"tp_price is {sig['tp_price']}"
        assert sig["rr"] == 2.0
        assert sig["momentum"] == 0.65
        print("PASS: Signal prices saved correctly")

        db.update_signal_result(sig_id, "TP HIT", 100.0, close_price=23600.0)
        signals = db.get_signals(limit=1)
        sig = signals[0]
        assert sig["result"] == "TP HIT"
        assert sig["result_points"] == 100.0
        assert sig["close_price"] == 23600.0
        print("PASS: Signal result updated correctly")
    finally:
        try:
            os.remove(db_path)
        except Exception:
            pass


if __name__ == "__main__":
    test_signal_insert_with_prices()
    print("\nAll signal tracking tests PASSED")
