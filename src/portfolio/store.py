"""Persistence for positions, fills and the paper ledger."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from src.portfolio.models import Position
from src.storage.database import DatabaseManager


class PortfolioStore:
    def __init__(self, db: DatabaseManager):
        self.db = db

    # ── positions ──
    def save(self, p: Position) -> None:
        with self.db.get_connection() as conn:
            conn.execute(
                "INSERT INTO positions(position_id, trade_id, status, asset, opened_at, updated_at, data_json) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(position_id) DO UPDATE SET status=excluded.status, "
                "updated_at=excluded.updated_at, data_json=excluded.data_json",
                (p.position_id, p.trade_id, p.status, p.asset, p.opened_at.isoformat(),
                 datetime.now(timezone.utc).isoformat(), p.model_dump_json()),
            )
            conn.commit()

    def get(self, position_id: str) -> Position | None:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT data_json FROM positions WHERE position_id=?", (position_id,)).fetchone()
        return Position.model_validate_json(row["data_json"]) if row else None

    def list(self, active_only: bool = False) -> list[Position]:
        q = "SELECT data_json FROM positions"
        if active_only:
            q += " WHERE status IN ('OPEN','EXITING','EXIT_FAILED')"
        with self.db.get_connection() as conn:
            rows = conn.execute(q + " ORDER BY opened_at").fetchall()
        return [Position.model_validate_json(r["data_json"]) for r in rows]

    # ── fills ──
    def record_fill(self, trade_id: str, position_id: str | None, side: str, tx_hash: str, at: datetime, data: dict) -> None:
        with self.db.get_connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO fills(trade_id, position_id, side, tx_hash, at, data_json) VALUES(?,?,?,?,?,?)",
                (trade_id, position_id, side, tx_hash, at.isoformat(), json.dumps(data, default=str)),
            )
            conn.commit()

    def fills(self) -> list[dict]:
        with self.db.get_connection() as conn:
            rows = conn.execute("SELECT * FROM fills ORDER BY id").fetchall()
        return [{**dict(r), "data": json.loads(r["data_json"])} for r in rows]

    def fills_since(self, since: datetime, side: str = "entry") -> int:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM fills WHERE side=? AND at >= ?", (side, since.isoformat())).fetchone()
        return int(row["n"])

    # ── paper ledger ──
    def paper_balance(self, token: str) -> float:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT amount FROM paper_balances WHERE token=?", (token,)).fetchone()
        return float(row["amount"]) if row else 0.0

    def paper_balances(self) -> dict[str, float]:
        with self.db.get_connection() as conn:
            return {r["token"]: float(r["amount"]) for r in conn.execute("SELECT * FROM paper_balances").fetchall()}

    def paper_adjust(self, token: str, delta: float) -> float:
        new = self.paper_balance(token) + delta
        if new < -1e-9:
            raise ValueError(f"paper balance for {token} would go negative ({new})")
        with self.db.get_connection() as conn:
            conn.execute("INSERT INTO paper_balances(token, amount) VALUES(?,?) "
                         "ON CONFLICT(token) DO UPDATE SET amount=excluded.amount", (token, max(new, 0.0)))
            conn.commit()
        return new

    def seed_paper(self, balances: dict[str, float]) -> None:
        with self.db.get_connection() as conn:
            conn.execute("DELETE FROM paper_balances")
            for t, a in balances.items():
                conn.execute("INSERT INTO paper_balances(token, amount) VALUES(?,?)", (t, a))
            conn.commit()
