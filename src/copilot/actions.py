"""
Pending actions and the copilot audit log.

The copilot (LLM or stub) can only PROPOSE a change. A proposal becomes real only when the
user confirms it: via the dashboard button (POST /copilot/confirm/{id}) or by typing
`confirm <id>`, which is parsed deterministically before any LLM sees the message. There is
no confirm tool. Every proposal, confirmation, cancellation and failure is audited.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from pydantic import BaseModel

from src.storage.database import DatabaseManager

ActionKind = Literal["settings", "pause", "resume"]
TTL_SECONDS = 300


class PendingAction(BaseModel):
    action_id: str
    kind: ActionKind
    payload: dict[str, Any]
    summary: str
    status: Literal["PENDING", "CONFIRMED", "CANCELLED", "EXPIRED", "FAILED"] = "PENDING"
    created_at: datetime
    expires_at: datetime
    result: str | None = None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ActionStore:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def audit(self, actor: str, event: str, data: dict) -> None:
        with self.db.get_connection() as conn:
            conn.execute("INSERT INTO copilot_audit(at, actor, event, data_json) VALUES(?,?,?,?)",
                         (utcnow().isoformat(), actor, event, json.dumps(data, default=str)[:20_000]))
            conn.commit()

    def audit_log(self, limit: int = 100) -> list[dict]:
        with self.db.get_connection() as conn:
            rows = conn.execute("SELECT * FROM copilot_audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{**dict(r), "data": json.loads(r["data_json"])} for r in rows]

    def create(self, kind: ActionKind, payload: dict, summary: str, actor: str) -> PendingAction:
        now = utcnow()
        a = PendingAction(action_id=f"A-{secrets.token_hex(3)}", kind=kind, payload=payload, summary=summary,
                          created_at=now, expires_at=now + timedelta(seconds=TTL_SECONDS))
        self._save(a, insert=True)
        self.audit(actor, "proposed", a.model_dump(mode="json"))
        return a

    def _save(self, a: PendingAction, insert: bool = False) -> None:
        with self.db.get_connection() as conn:
            if insert:
                conn.execute("INSERT INTO copilot_pending(action_id, created_at, expires_at, status, data_json) VALUES(?,?,?,?,?)",
                             (a.action_id, a.created_at.isoformat(), a.expires_at.isoformat(), a.status, a.model_dump_json()))
            else:
                conn.execute("UPDATE copilot_pending SET status=?, data_json=? WHERE action_id=?",
                             (a.status, a.model_dump_json(), a.action_id))
            conn.commit()

    def save(self, a: PendingAction) -> None:
        self._save(a)

    def get(self, action_id: str) -> PendingAction | None:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT data_json FROM copilot_pending WHERE action_id=?", (action_id,)).fetchone()
        return PendingAction.model_validate_json(row["data_json"]) if row else None

    def pending(self) -> list[PendingAction]:
        with self.db.get_connection() as conn:
            rows = conn.execute("SELECT data_json FROM copilot_pending WHERE status='PENDING' ORDER BY created_at DESC").fetchall()
        out = []
        for r in rows:
            a = PendingAction.model_validate_json(r["data_json"])
            if a.expires_at < utcnow():
                a.status = "EXPIRED"
                self.save(a)
            else:
                out.append(a)
        return out
