"""
Passport storage with tamper evidence.

* `evidence_hash` = sha256 of the canonical JSON of the passport (minus the hash field).
* Every change appends an event whose payload is the full passport after the change.
  Events are hash-chained: event_hash = sha256(prev_hash | seq | type | payload).
* verify() recomputes the doc hash, walks the chain, and checks the latest event payload
  equals the stored passport. Editing either the doc or any event is detected.
  (Rewriting the whole DB consistently is NOT detected without external anchoring of the head
  hash; on-chain anchoring is optional and not implemented. See docs/threat_model.md.)
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Callable

from pydantic import BaseModel

from src.passport.models import TradePassport
from src.storage.database import DatabaseManager

GENESIS = "0" * 64


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)


def doc_hash(p: TradePassport) -> str:
    d = p.model_dump(mode="json")
    d.pop("evidence_hash", None)
    return hashlib.sha256(canonical(d).encode()).hexdigest()


def event_hash(prev: str, seq: int, etype: str, payload_json: str) -> str:
    return hashlib.sha256(f"{prev}|{seq}|{etype}|{payload_json}".encode()).hexdigest()


class VerifyResult(BaseModel):
    trade_id: str
    ok: bool
    evidence_hash: str
    recomputed_hash: str
    chain_ok: bool
    events: int
    problems: list[str]


class PassportStore:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def next_trade_id(self) -> str:
        with self.db.get_connection() as conn:
            n = conn.execute("SELECT COUNT(*) AS n FROM passports").fetchone()["n"]
        return f"T-{n + 1:05d}"

    def _append(self, conn, p: TradePassport, etype: str, at: datetime) -> None:
        last = conn.execute("SELECT seq, event_hash FROM passport_events WHERE trade_id=? ORDER BY seq DESC LIMIT 1",
                            (p.trade_id,)).fetchone()
        seq = (last["seq"] + 1) if last else 1
        prev = last["event_hash"] if last else GENESIS
        payload = canonical(p.model_dump(mode="json"))
        conn.execute("INSERT INTO passport_events(trade_id, seq, at, event_type, payload_json, prev_hash, event_hash) "
                     "VALUES(?,?,?,?,?,?,?)", (p.trade_id, seq, at.isoformat(), etype, payload, prev,
                                               event_hash(prev, seq, etype, payload)))

    def create(self, p: TradePassport, at: datetime) -> TradePassport:
        p.evidence_hash = doc_hash(p)
        with self.db.get_connection() as conn:
            conn.execute("INSERT INTO passports(trade_id, status, kind, created_at, updated_at, evidence_hash, doc_json) "
                         "VALUES(?,?,?,?,?,?,?)", (p.trade_id, p.status, p.kind, p.created_at.isoformat(),
                                                   p.updated_at.isoformat(), p.evidence_hash, p.model_dump_json()))
            self._append(conn, p, "created", at)
            conn.commit()
        return p

    def update(self, trade_id: str, mutate: Callable[[TradePassport], None], etype: str, at: datetime) -> TradePassport:
        p = self.get(trade_id)
        if p is None:
            raise KeyError(trade_id)
        mutate(p)
        p.updated_at = at
        p.timeline.append(f"{at.isoformat()} {etype}")
        p.evidence_hash = doc_hash(p)
        with self.db.get_connection() as conn:
            conn.execute("UPDATE passports SET status=?, updated_at=?, evidence_hash=?, doc_json=? WHERE trade_id=?",
                         (p.status, p.updated_at.isoformat(), p.evidence_hash, p.model_dump_json(), trade_id))
            self._append(conn, p, etype, at)
            conn.commit()
        return p

    def get(self, trade_id: str) -> TradePassport | None:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT doc_json FROM passports WHERE trade_id=?", (trade_id,)).fetchone()
        return TradePassport.model_validate_json(row["doc_json"]) if row else None

    def list(self, status: str | None = None, limit: int = 200) -> list[TradePassport]:
        q, args = "SELECT doc_json FROM passports", []
        if status:
            q += " WHERE status=?"
            args.append(status)
        q += " ORDER BY created_at DESC, trade_id DESC LIMIT ?"
        args.append(limit)
        with self.db.get_connection() as conn:
            rows = conn.execute(q, args).fetchall()
        return [TradePassport.model_validate_json(r["doc_json"]) for r in rows]

    def events(self, trade_id: str) -> list[dict]:
        with self.db.get_connection() as conn:
            rows = conn.execute("SELECT * FROM passport_events WHERE trade_id=? ORDER BY seq", (trade_id,)).fetchall()
        return [dict(r) for r in rows]

    def verify(self, trade_id: str) -> VerifyResult:
        problems: list[str] = []
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT doc_json, evidence_hash FROM passports WHERE trade_id=?", (trade_id,)).fetchone()
        if row is None:
            return VerifyResult(trade_id=trade_id, ok=False, evidence_hash="", recomputed_hash="", chain_ok=False,
                                events=0, problems=["unknown trade id"])
        p = TradePassport.model_validate_json(row["doc_json"])
        recomputed = doc_hash(p)
        if recomputed != row["evidence_hash"] or p.evidence_hash != row["evidence_hash"]:
            problems.append("evidence hash mismatch: passport content was modified")
        evs = self.events(trade_id)
        prev, chain_ok = GENESIS, True
        for i, e in enumerate(evs, start=1):
            if e["seq"] != i or e["prev_hash"] != prev or event_hash(prev, i, e["event_type"], e["payload_json"]) != e["event_hash"]:
                chain_ok = False
                problems.append(f"event chain broken at seq {e['seq']}")
                break
            prev = e["event_hash"]
        if evs and canonical(json.loads(evs[-1]["payload_json"])) != canonical(p.model_dump(mode="json")):
            problems.append("latest event does not match the stored passport")
        return VerifyResult(trade_id=trade_id, ok=not problems, evidence_hash=row["evidence_hash"],
                            recomputed_hash=recomputed, chain_ok=chain_ok, events=len(evs), problems=problems)
