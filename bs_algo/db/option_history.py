"""Option chain history — stores snapshots of option prices for accurate backtesting.

Saves ATM option premiums every signal scan so future backtests can use
real premiums instead of estimates.
"""
import logging
import os
import sqlite3
from datetime import datetime

logger = logging.getLogger("bs_algo.db")


class OptionHistoryDB:
    """SQLite store for historical option chain snapshots."""

    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._create_tables()

    def _create_tables(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS option_snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                index_name TEXT NOT NULL,
                spot_price REAL NOT NULL,
                strike_price REAL NOT NULL,
                option_type TEXT NOT NULL,
                ltp REAL,
                delta REAL,
                theta REAL,
                iv REAL,
                open_interest INTEGER,
                volume INTEGER,
                expiry_date TEXT
            )
        """)
        self.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_snap_time_index
            ON option_snapshots(timestamp, index_name)
        """)
        self.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_snap_date
            ON option_snapshots(date(timestamp), index_name, strike_price, option_type)
        """)
        self.conn.commit()

    def save_snapshot(
        self,
        index_name: str,
        spot_price: float,
        strike_price: float,
        option_type: str,
        ltp: float,
        delta: float = None,
        theta: float = None,
        iv: float = None,
        open_interest: int = None,
        volume: int = None,
        expiry_date: str = None,
        timestamp: str = None,
    ):
        """Save a single option price snapshot."""
        ts = timestamp or datetime.now().isoformat()
        self.conn.execute(
            """INSERT INTO option_snapshots
               (timestamp, index_name, spot_price, strike_price, option_type,
                ltp, delta, theta, iv, open_interest, volume, expiry_date)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (ts, index_name, spot_price, strike_price, option_type,
             ltp, delta, theta, iv, open_interest, volume, expiry_date),
        )
        self.conn.commit()

    def save_chain_snapshot(self, index_name: str, spot_price: float, chain: list, expiry_date: str = None):
        """Save multiple strikes from an option chain at once.

        Args:
            chain: list of dicts with keys: strike_price, option_type, ltp, delta, theta, iv, oi, volume
        """
        ts = datetime.now().isoformat()
        rows = []
        for opt in chain:
            rows.append((
                ts, index_name, spot_price,
                opt.get("strike_price", 0), opt.get("option_type", "CE"),
                opt.get("ltp", 0), opt.get("delta"), opt.get("theta"),
                opt.get("iv"), opt.get("oi", opt.get("open_interest")),
                opt.get("volume"), expiry_date,
            ))
        if rows:
            self.conn.executemany(
                """INSERT INTO option_snapshots
                   (timestamp, index_name, spot_price, strike_price, option_type,
                    ltp, delta, theta, iv, open_interest, volume, expiry_date)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                rows,
            )
            self.conn.commit()
            logger.debug(f"Saved {len(rows)} option snapshots for {index_name}")

    def get_nearest_snapshot(
        self, index_name: str, timestamp: str, strike_price: float, option_type: str
    ) -> dict | None:
        """Get the closest option snapshot to a given timestamp.

        Used by backtester to get real premium instead of estimate.
        """
        row = self.conn.execute(
            """SELECT * FROM option_snapshots
               WHERE index_name = ? AND strike_price = ? AND option_type = ?
               AND timestamp <= ?
               ORDER BY timestamp DESC LIMIT 1""",
            (index_name, strike_price, option_type, timestamp),
        ).fetchone()
        return dict(row) if row else None

    def get_atm_snapshot(self, index_name: str, timestamp: str, spot_price: float, option_type: str = "CE") -> dict | None:
        """Get ATM option snapshot nearest to given spot price and time.

        Finds the strike closest to spot_price.
        """
        row = self.conn.execute(
            """SELECT * FROM option_snapshots
               WHERE index_name = ? AND option_type = ?
               AND timestamp <= ?
               AND ABS(strike_price - ?) = (
                   SELECT MIN(ABS(strike_price - ?)) FROM option_snapshots
                   WHERE index_name = ? AND option_type = ? AND timestamp <= ?
               )
               ORDER BY timestamp DESC LIMIT 1""",
            (index_name, option_type, timestamp, spot_price, spot_price,
             index_name, option_type, timestamp),
        ).fetchone()
        return dict(row) if row else None

    def get_snapshots_for_date(self, index_name: str, date_str: str) -> list:
        """Get all snapshots for an index on a given date."""
        rows = self.conn.execute(
            """SELECT * FROM option_snapshots
               WHERE index_name = ? AND date(timestamp) = ?
               ORDER BY timestamp, strike_price""",
            (index_name, date_str),
        ).fetchall()
        return [dict(r) for r in rows]

    def has_data_for_date(self, index_name: str, date_str: str) -> bool:
        """Check if we have option data stored for a given date."""
        row = self.conn.execute(
            "SELECT COUNT(*) as cnt FROM option_snapshots WHERE index_name = ? AND date(timestamp) = ?",
            (index_name, date_str),
        ).fetchone()
        return row["cnt"] > 0

    def get_date_range(self) -> tuple:
        """Return (earliest_date, latest_date) of stored data."""
        row = self.conn.execute(
            "SELECT MIN(date(timestamp)) as min_d, MAX(date(timestamp)) as max_d FROM option_snapshots"
        ).fetchone()
        return (row["min_d"], row["max_d"]) if row else (None, None)

    def get_stats(self) -> dict:
        """Return storage statistics."""
        row = self.conn.execute("SELECT COUNT(*) as total FROM option_snapshots").fetchone()
        dates = self.conn.execute("SELECT COUNT(DISTINCT date(timestamp)) as days FROM option_snapshots").fetchone()
        indices = self.conn.execute("SELECT COUNT(DISTINCT index_name) as idx FROM option_snapshots").fetchone()
        return {
            "total_snapshots": row["total"],
            "days_stored": dates["days"],
            "indices_tracked": indices["idx"],
        }
