"""
Global trading switch, persisted in the DB.

  RUNNING  normal operation
  PAUSED   no NEW entries. Exits and stop-losses keep running (so a pause never strands risk).
  HALTED   nothing executes, not even exits. Use only if the executor itself is misbehaving.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel

from src.storage.database import DatabaseManager

Status = Literal["RUNNING", "PAUSED", "HALTED"]
_KEY = "kill_switch"


class SwitchState(BaseModel):
    status: Status = "RUNNING"
    reason: str = ""
    actor: str = "system"
    at: str = ""

    @property
    def allows_entries(self) -> bool:
        return self.status == "RUNNING"

    @property
    def allows_exits(self) -> bool:
        return self.status != "HALTED"


class KillSwitch:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def state(self) -> SwitchState:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT value_json FROM kv_state WHERE key = ?", (_KEY,)).fetchone()
        return SwitchState.model_validate(json.loads(row["value_json"])) if row else SwitchState()

    def _set(self, status: Status, reason: str, actor: str) -> SwitchState:
        st = SwitchState(status=status, reason=reason, actor=actor, at=datetime.now(timezone.utc).isoformat())
        with self.db.get_connection() as conn:
            conn.execute(
                "INSERT INTO kv_state(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (_KEY, st.model_dump_json(), st.at),
            )
            conn.commit()
        return st

    def pause(self, reason: str, actor: str) -> SwitchState:
        if self.state().status == "HALTED":
            return self.state()  # never downgrade a halt to a pause
        return self._set("PAUSED", reason, actor)

    def halt(self, reason: str, actor: str) -> SwitchState:
        return self._set("HALTED", reason, actor)

    def resume(self, actor: str, reason: str = "manual resume") -> SwitchState:
        return self._set("RUNNING", reason, actor)
