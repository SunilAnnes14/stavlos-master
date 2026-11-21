"""
Schema for v2 trading state, in a separate SQLite file (default data/trading.db).
The v1 schema is also applied, so v1 components (e.g. the alert DatabaseDispatcher) work here.
"""
from __future__ import annotations

import os
from pathlib import Path

from src.storage.database import DatabaseManager

TRADING_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv_state (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT,
    version INTEGER NOT NULL,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS positions (
    position_id TEXT PRIMARY KEY,
    trade_id TEXT NOT NULL,
    status TEXT NOT NULL,
    asset TEXT NOT NULL,
    opened_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_positions_status ON positions(status);

CREATE TABLE IF NOT EXISTS fills (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT NOT NULL,
    position_id TEXT,
    side TEXT NOT NULL,
    tx_hash TEXT UNIQUE NOT NULL,
    at TEXT NOT NULL,
    data_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exit_orders (
    exit_id TEXT PRIMARY KEY,
    position_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    data_json TEXT NOT NULL
);
-- At most ONE active exit per position: duplicate/conflicting sells are impossible at the DB level.
CREATE UNIQUE INDEX IF NOT EXISTS ux_one_active_exit
    ON exit_orders(position_id) WHERE status IN ('PENDING', 'SUBMITTED');

CREATE TABLE IF NOT EXISTS paper_balances (
    token TEXT PRIMARY KEY,
    amount REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS passports (
    trade_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    kind TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    evidence_hash TEXT NOT NULL,
    doc_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_passports_status ON passports(status, created_at);

CREATE TABLE IF NOT EXISTS passport_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    at TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    event_hash TEXT NOT NULL,
    UNIQUE(trade_id, seq)
);

CREATE TABLE IF NOT EXISTS equity_curve (
    at TEXT PRIMARY KEY,
    equity_usdc REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS copilot_pending (
    action_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    status TEXT NOT NULL,
    data_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS copilot_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    event TEXT NOT NULL,
    data_json TEXT NOT NULL
);
"""


def default_trading_db_path() -> Path:
    return Path(os.getenv("TRADING_DB_PATH", "data/trading.db"))


def open_trading_db(path: str | Path | None = None) -> DatabaseManager:
    db = DatabaseManager(path if path is not None else default_trading_db_path())
    db.initialize_schema()
    with db.get_connection() as conn:
        conn.executescript(TRADING_SCHEMA)
        conn.commit()
    return db
