"""
SQLite database manager with schema versioning and migrations.
"""
import logging
import sqlite3
import os
import json
from datetime import datetime
from pathlib import Path

logger = logging.getLogger("bs_algo.db")

CURRENT_SCHEMA_VERSION = 2

SCHEMA_V1 = """
-- Schema version tracking
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

-- Live trades
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    index_name TEXT NOT NULL,
    strike TEXT NOT NULL,
    option_type TEXT NOT NULL,  -- CE or PE
    direction TEXT NOT NULL,    -- BUY or SELL
    signal_path TEXT,           -- ict_confluence, ema_crossover, ut_bot
    entry_price REAL NOT NULL,
    exit_price REAL,
    quantity INTEGER NOT NULL,
    sl_price REAL,
    tp_price REAL,
    pnl REAL,
    rr_achieved REAL,
    exit_reason TEXT,           -- sl_hit, tp_hit, manual_exit, trailing_sl, market_close
    confluence_score REAL,
    factor_count INTEGER,
    delta_at_entry REAL,
    theta_at_entry REAL,
    status TEXT NOT NULL DEFAULT 'open',  -- open, closed, cancelled
    closed_at TEXT,
    account_id TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Paper trades (same structure)
CREATE TABLE IF NOT EXISTS paper_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    index_name TEXT NOT NULL,
    strike TEXT NOT NULL,
    option_type TEXT NOT NULL,
    direction TEXT NOT NULL,
    signal_path TEXT,
    entry_price REAL NOT NULL,
    exit_price REAL,
    quantity INTEGER NOT NULL,
    sl_price REAL,
    tp_price REAL,
    pnl REAL,
    rr_achieved REAL,
    exit_reason TEXT,
    confluence_score REAL,
    factor_count INTEGER,
    delta_at_entry REAL,
    theta_at_entry REAL,
    status TEXT NOT NULL DEFAULT 'open',
    closed_at TEXT,
    account_id TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- All signals generated (including skipped)
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    index_name TEXT NOT NULL,
    direction TEXT NOT NULL,
    signal_path TEXT,
    confluence_score REAL,
    factor_count INTEGER,
    entry_price REAL,
    sl_price REAL,
    tp_price REAL,
    close_price REAL,
    rr REAL,
    momentum REAL,
    result TEXT,           -- 'TP HIT', 'SL HIT', or NULL (pending)
    result_points REAL,
    was_executed INTEGER NOT NULL DEFAULT 0,
    was_skipped INTEGER NOT NULL DEFAULT 0,
    skip_reason TEXT,
    indicator_snapshot TEXT,  -- JSON blob of all indicator values
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Daily performance summary
CREATE TABLE IF NOT EXISTS daily_summary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL UNIQUE,
    total_trades INTEGER DEFAULT 0,
    winning_trades INTEGER DEFAULT 0,
    losing_trades INTEGER DEFAULT 0,
    total_pnl REAL DEFAULT 0,
    realised_pnl REAL DEFAULT 0,
    best_trade_pnl REAL,
    worst_trade_pnl REAL,
    avg_rr REAL,
    is_paper INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Settings history
CREATE TABLE IF NOT EXISTS settings_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    setting_name TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- Create indices for common queries
CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status);
CREATE INDEX IF NOT EXISTS idx_trades_timestamp ON trades(timestamp);
CREATE INDEX IF NOT EXISTS idx_trades_index ON trades(index_name);
CREATE INDEX IF NOT EXISTS idx_paper_trades_status ON paper_trades(status);
CREATE INDEX IF NOT EXISTS idx_paper_trades_timestamp ON paper_trades(timestamp);
CREATE INDEX IF NOT EXISTS idx_signals_timestamp ON signals(timestamp);
CREATE INDEX IF NOT EXISTS idx_daily_summary_date ON daily_summary(date);
"""


class Database:
    """SQLite database manager with auto-migration."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    def _migrate(self):
        """Run migrations to bring DB up to current schema version."""
        cursor = self.conn.cursor()

        # Check if schema_version table exists
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
        )
        if not cursor.fetchone():
            # Fresh database — apply full schema
            self.conn.executescript(SCHEMA_V1)
            cursor.execute(
                "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                (1, datetime.now().isoformat()),
            )
            self.conn.commit()
            return

        # Check current version
        cursor.execute("SELECT MAX(version) FROM schema_version")
        current = cursor.fetchone()[0] or 0

        if current < CURRENT_SCHEMA_VERSION:
            if current < 2:
                self._migrate_v2()

    def _migrate_v2(self):
        """Add price/result columns to signals table."""
        new_columns = [
            ("entry_price", "REAL"),
            ("sl_price", "REAL"),
            ("tp_price", "REAL"),
            ("close_price", "REAL"),
            ("rr", "REAL"),
            ("momentum", "REAL"),
            ("result", "TEXT"),       # 'TP HIT', 'SL HIT', or NULL (pending)
            ("result_points", "REAL"),
        ]
        cursor = self.conn.cursor()
        for col_name, col_type in new_columns:
            try:
                cursor.execute(f"ALTER TABLE signals ADD COLUMN {col_name} {col_type}")
            except sqlite3.OperationalError:
                pass  # column already exists
        cursor.execute(
            "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
            (2, datetime.now().isoformat()),
        )
        self.conn.commit()

    # ── Trade operations ──

    def insert_trade(self, trade_data: dict, paper: bool = False) -> int:
        table = "paper_trades" if paper else "trades"
        columns = ", ".join(trade_data.keys())
        placeholders = ", ".join(["?"] * len(trade_data))
        cursor = self.conn.execute(
            f"INSERT INTO {table} ({columns}) VALUES ({placeholders})",
            list(trade_data.values()),
        )
        self.conn.commit()
        return cursor.lastrowid

    def update_trade(self, trade_id: int, updates: dict, paper: bool = False):
        table = "paper_trades" if paper else "trades"
        set_clause = ", ".join([f"{k} = ?" for k in updates.keys()])
        self.conn.execute(
            f"UPDATE {table} SET {set_clause} WHERE id = ?",
            list(updates.values()) + [trade_id],
        )
        self.conn.commit()

    def get_open_trades(self, paper: bool = False) -> list:
        table = "paper_trades" if paper else "trades"
        cursor = self.conn.execute(
            f"SELECT * FROM {table} WHERE status = 'open' ORDER BY timestamp DESC"
        )
        return [dict(row) for row in cursor.fetchall()]

    def get_trades(
        self,
        paper: bool = False,
        date_from: str = None,
        date_to: str = None,
        index_name: str = None,
        direction: str = None,
        profit_only: bool = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list:
        table = "paper_trades" if paper else "trades"
        conditions = []
        params = []

        if date_from:
            conditions.append("DATE(timestamp) >= ?")
            params.append(date_from)
        if date_to:
            conditions.append("DATE(timestamp) <= ?")
            params.append(date_to)
        if index_name:
            conditions.append("index_name = ?")
            params.append(index_name)
        if direction:
            conditions.append("direction = ?")
            params.append(direction)
        if profit_only is True:
            conditions.append("pnl > 0")
        elif profit_only is False:
            conditions.append("pnl < 0")

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        cursor = self.conn.execute(
            f"SELECT * FROM {table} {where} ORDER BY timestamp DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        )
        return [dict(row) for row in cursor.fetchall()]

    def close_trade(
        self,
        trade_id: int,
        exit_price: float,
        exit_reason: str,
        paper: bool = False,
    ):
        table = "paper_trades" if paper else "trades"
        # Get entry details to calculate P&L
        cursor = self.conn.execute(
            f"SELECT entry_price, quantity, direction, sl_price FROM {table} WHERE id = ?",
            (trade_id,),
        )
        row = cursor.fetchone()
        if row is None:
            logger.warning(f"close_trade: trade_id {trade_id} not found")
            return 0
        trade = dict(row)

        if trade["direction"] == "BUY":
            pnl = (exit_price - trade["entry_price"]) * trade["quantity"]
        else:
            pnl = (trade["entry_price"] - exit_price) * trade["quantity"]

        risk = abs(trade["entry_price"] - (trade["sl_price"] or trade["entry_price"]))
        reward = abs(exit_price - trade["entry_price"])
        rr = reward / risk if risk > 0 else 0

        self.conn.execute(
            f"""UPDATE {table} SET
                exit_price = ?, pnl = ?, rr_achieved = ?,
                exit_reason = ?, status = 'closed', closed_at = ?
                WHERE id = ?""",
            (exit_price, pnl, rr, exit_reason, datetime.now().isoformat(), trade_id),
        )
        self.conn.commit()
        return pnl

    # ── Signal operations ──

    def insert_signal(self, signal_data: dict) -> int:
        columns = ", ".join(signal_data.keys())
        placeholders = ", ".join(["?"] * len(signal_data))
        cursor = self.conn.execute(
            f"INSERT INTO signals ({columns}) VALUES ({placeholders})",
            list(signal_data.values()),
        )
        self.conn.commit()
        return cursor.lastrowid

    def update_signal_result(self, signal_id: int, result: str, result_points: float, close_price: float = None):
        """Update a signal row with its outcome (TP HIT / SL HIT)."""
        self.conn.execute(
            "UPDATE signals SET result = ?, result_points = ?, close_price = ? WHERE id = ?",
            (result, round(result_points, 2), close_price, signal_id),
        )
        self.conn.commit()

    def get_signals(
        self,
        date_from: str = None,
        date_to: str = None,
        index_name: str = None,
        direction: str = None,
        signal_path: str = None,
        status: str = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list:
        """Return signals with optional filters and pagination."""
        conditions = []
        params = []

        if date_from:
            conditions.append("DATE(timestamp) >= ?")
            params.append(date_from)
        if date_to:
            conditions.append("DATE(timestamp) <= ?")
            params.append(date_to)
        if index_name:
            conditions.append("index_name = ?")
            params.append(index_name)
        if direction:
            conditions.append("direction = ?")
            params.append(direction)
        if signal_path:
            conditions.append("signal_path = ?")
            params.append(signal_path)
        if status == "executed":
            conditions.append("was_executed = 1")
        elif status == "skipped":
            conditions.append("was_skipped = 1")
        elif status == "expired":
            conditions.append("was_executed = 0 AND was_skipped = 0")

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        cursor = self.conn.execute(
            f"SELECT * FROM signals {where} ORDER BY timestamp DESC LIMIT ? OFFSET ?",
            params + [limit, offset],
        )
        return [dict(row) for row in cursor.fetchall()]

    def get_signals_count(
        self,
        date_from: str = None,
        date_to: str = None,
        index_name: str = None,
        direction: str = None,
        signal_path: str = None,
        status: str = None,
    ) -> int:
        """Return total count of signals matching filters."""
        conditions = []
        params = []

        if date_from:
            conditions.append("DATE(timestamp) >= ?")
            params.append(date_from)
        if date_to:
            conditions.append("DATE(timestamp) <= ?")
            params.append(date_to)
        if index_name:
            conditions.append("index_name = ?")
            params.append(index_name)
        if direction:
            conditions.append("direction = ?")
            params.append(direction)
        if signal_path:
            conditions.append("signal_path = ?")
            params.append(signal_path)
        if status == "executed":
            conditions.append("was_executed = 1")
        elif status == "skipped":
            conditions.append("was_skipped = 1")
        elif status == "expired":
            conditions.append("was_executed = 0 AND was_skipped = 0")

        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        cursor = self.conn.execute(
            f"SELECT COUNT(*) FROM signals {where}",
            params,
        )
        return cursor.fetchone()[0]

    def get_todays_signals(self) -> list:
        """Return all signals logged today."""
        from datetime import date
        today = date.today().isoformat()
        cursor = self.conn.execute(
            "SELECT * FROM signals WHERE date(timestamp) = ?", (today,)
        )
        return [dict(row) for row in cursor.fetchall()]

    def get_todays_trades(self, paper: bool = False) -> list:
        """Return all closed trades from today."""
        from datetime import date
        today = date.today().isoformat()
        table = "paper_trades" if paper else "trades"
        cursor = self.conn.execute(
            f"SELECT * FROM {table} WHERE date(timestamp) = ? AND status = 'closed'",
            (today,),
        )
        return [dict(row) for row in cursor.fetchall()]

    # ── Daily summary ──

    def update_daily_summary(self, date: str, paper: bool = False):
        table = "paper_trades" if paper else "trades"
        cursor = self.conn.execute(
            f"""SELECT
                COUNT(*) as total,
                SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN pnl < 0 THEN 1 ELSE 0 END) as losses,
                SUM(COALESCE(pnl, 0)) as total_pnl,
                SUM(CASE WHEN status='closed' THEN COALESCE(pnl, 0) ELSE 0 END) as realised,
                MAX(pnl) as best,
                MIN(pnl) as worst,
                AVG(rr_achieved) as avg_rr
            FROM {table} WHERE DATE(timestamp) = ?""",
            (date,),
        )
        result = cursor.fetchone()
        if result is None:
            return
        row = dict(result)
        self.conn.execute(
            """INSERT OR REPLACE INTO daily_summary
               (date, total_trades, winning_trades, losing_trades, total_pnl,
                realised_pnl, best_trade_pnl, worst_trade_pnl, avg_rr, is_paper)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                date,
                row["total"],
                row["wins"],
                row["losses"],
                row["total_pnl"],
                row["realised"],
                row["best"],
                row["worst"],
                row["avg_rr"],
                1 if paper else 0,
            ),
        )
        self.conn.commit()

    def get_daily_summaries(self, days: int = 30, paper: bool = False) -> list:
        cursor = self.conn.execute(
            """SELECT * FROM daily_summary
               WHERE is_paper = ? ORDER BY date DESC LIMIT ?""",
            (1 if paper else 0, days),
        )
        return [dict(row) for row in cursor.fetchall()]

    # ── Settings history ──

    def log_setting_change(self, name: str, old_val, new_val):
        self.conn.execute(
            "INSERT INTO settings_history (timestamp, setting_name, old_value, new_value) VALUES (?, ?, ?, ?)",
            (datetime.now().isoformat(), name, str(old_val), str(new_val)),
        )
        self.conn.commit()

    # ── Performance stats ──

    def get_performance_stats(self, paper: bool = False) -> dict:
        table = "paper_trades" if paper else "trades"
        cursor = self.conn.execute(
            f"""SELECT
                COUNT(*) as total_trades,
                SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
                SUM(CASE WHEN pnl <= 0 THEN 1 ELSE 0 END) as losses,
                SUM(COALESCE(pnl, 0)) as total_pnl,
                AVG(CASE WHEN status='closed' THEN rr_achieved END) as avg_rr,
                MAX(pnl) as best_trade,
                MIN(pnl) as worst_trade
            FROM {table} WHERE status = 'closed'"""
        )
        result = cursor.fetchone()
        if result is None:
            return {"total": 0, "wins": 0, "losses": 0, "total_pnl": 0, "avg_rr": 0, "best_trade": 0, "worst_trade": 0, "win_rate": 0}
        row = dict(result)
        # Replace None with 0 for all numeric fields
        for key in row:
            if row[key] is None:
                row[key] = 0
        total = row["total_trades"]
        wins = row["wins"]
        row["win_rate"] = round((wins / total * 100), 1) if total > 0 else 0
        return row

    def close(self):
        self.conn.close()
