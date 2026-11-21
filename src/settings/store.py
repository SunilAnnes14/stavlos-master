"""Persistent settings with versioning and a per-field audit log."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from src.settings.schema import TradingSettings
from src.storage.database import DatabaseManager

_KEY = "trading_settings"


class SettingsStore:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def get(self) -> TradingSettings:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT value_json FROM kv_state WHERE key = ?", (_KEY,)).fetchone()
        return TradingSettings.model_validate_json(row["value_json"]) if row else TradingSettings()

    def _save(self, s: TradingSettings) -> None:
        with self.db.get_connection() as conn:
            conn.execute(
                "INSERT INTO kv_state(key, value_json, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (_KEY, s.model_dump_json(), datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()

    def validate_changes(self, changes: dict[str, Any]) -> TradingSettings:
        """Returns the would-be settings or raises ValueError. Does NOT persist."""
        if "version" in changes:
            raise ValueError("version cannot be set directly")
        if "mode" in changes:
            raise ValueError("mode can only be changed via the gated live-arming procedure")
        current = self.get()
        merged = {**current.model_dump(), **changes, "version": current.version + 1}
        return TradingSettings.model_validate(merged)

    def update(self, changes: dict[str, Any], actor: str, reason: str = "") -> TradingSettings:
        current = self.get()
        new = self.validate_changes(changes)
        now = datetime.now(timezone.utc).isoformat()
        with self.db.get_connection() as conn:
            for field, value in changes.items():
                conn.execute(
                    "INSERT INTO settings_audit(at, actor, field, old_value, new_value, version, reason) VALUES(?,?,?,?,?,?,?)",
                    (now, actor, field, json.dumps(getattr(current, field), default=str),
                     json.dumps(getattr(new, field), default=str), new.version, reason),
                )
            conn.commit()
        self._save(new)
        return new

    def set_mode(self, mode: str, actor: str, reason: str) -> TradingSettings:
        """Only called by the live-arming gate (src/execution/live_gate.py)."""
        current = self.get()
        new = TradingSettings.model_validate({**current.model_dump(), "mode": mode, "version": current.version + 1})
        with self.db.get_connection() as conn:
            conn.execute(
                "INSERT INTO settings_audit(at, actor, field, old_value, new_value, version, reason) VALUES(?,?,?,?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(), actor, "mode", current.mode, mode, new.version, reason),
            )
            conn.commit()
        self._save(new)
        return new

    def audit(self, limit: int = 50) -> list[dict]:
        with self.db.get_connection() as conn:
            rows = conn.execute("SELECT * FROM settings_audit ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
