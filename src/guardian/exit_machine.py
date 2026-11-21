"""
Idempotent exit state machine.

    PENDING ──submit──▶ SUBMITTED ──receipt+balances verified──▶ CONFIRMED
       ▲                    │  └─ receipt missing past max_polls ─▶ reconcile by balance
       └── retry (backoff) ─┴─ failure ──▶ attempts >= max ──▶ ABANDONED

Guarantees:
  * At most one active (PENDING/SUBMITTED) exit per position, enforced by a DB partial
    unique index, so duplicate or conflicting sells cannot be created.
  * A missing receipt is NEVER blindly resubmitted: the wallet balance is checked first.
  * A position is reduced/closed only after receipt AND balance deltas are verified.
  * Retries are bounded. On final failure the position stays OPEN (EXIT_FAILED) and the
    caller alerts and pauses trading.
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta
from typing import Callable, Literal

from pydantic import BaseModel

from src.blockchain.adapter import DexAdapter, DexError
from src.blockchain.clock import Clock
from src.blockchain.models import SwapRequest
from src.execution.base import ExecutionResult, Executor
from src.portfolio.models import Position
from src.storage.database import DatabaseManager

ExitStatus = Literal["PENDING", "SUBMITTED", "CONFIRMED", "ABANDONED"]
DUST = 1e-9


class ExitOrder(BaseModel):
    exit_id: str
    position_id: str
    status: ExitStatus = "PENDING"
    reason: str
    quantity: float
    attempts: int = 0
    max_attempts: int = 3
    polls: int = 0
    tx_hash: str | None = None
    client_order_id: str | None = None
    request: SwapRequest | None = None
    balance_before_asset: float | None = None
    balance_before_exit: float | None = None
    next_attempt_at: datetime | None = None
    last_error: str | None = None
    errors: list[str] = []
    sold_quantity: float = 0.0
    proceeds_usdc: float = 0.0
    gas_usd: float = 0.0
    created_at: datetime
    updated_at: datetime


class ExitStep(BaseModel):
    order: ExitOrder
    outcome: Literal["waiting", "submitted", "pending", "confirmed", "partial", "retry", "abandoned", "noop"]
    detail: str = ""


class ExitStore:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def _write(self, o: ExitOrder, insert: bool) -> None:
        with self.db.get_connection() as conn:
            if insert:
                conn.execute("INSERT INTO exit_orders(exit_id, position_id, status, created_at, updated_at, data_json) "
                             "VALUES(?,?,?,?,?,?)", (o.exit_id, o.position_id, o.status, o.created_at.isoformat(),
                                                     o.updated_at.isoformat(), o.model_dump_json()))
            else:
                conn.execute("UPDATE exit_orders SET status=?, updated_at=?, data_json=? WHERE exit_id=?",
                             (o.status, o.updated_at.isoformat(), o.model_dump_json(), o.exit_id))
            conn.commit()

    def create(self, o: ExitOrder) -> ExitOrder:
        try:
            self._write(o, insert=True)
            return o
        except sqlite3.IntegrityError:
            existing = self.active_for(o.position_id)
            if existing is None:  # pragma: no cover - race with completion
                raise
            return existing

    def save(self, o: ExitOrder) -> None:
        self._write(o, insert=False)

    def active_for(self, position_id: str) -> ExitOrder | None:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT data_json FROM exit_orders WHERE position_id=? AND status IN ('PENDING','SUBMITTED')",
                               (position_id,)).fetchone()
        return ExitOrder.model_validate_json(row["data_json"]) if row else None

    def for_position(self, position_id: str) -> list[ExitOrder]:
        with self.db.get_connection() as conn:
            rows = conn.execute("SELECT data_json FROM exit_orders WHERE position_id=? ORDER BY created_at",
                                (position_id,)).fetchall()
        return [ExitOrder.model_validate_json(r["data_json"]) for r in rows]


class ExitManager:
    def __init__(self, db: DatabaseManager, executor: Executor, adapter: DexAdapter, clock: Clock,
                 slippage_bps: float | Callable[[], float], max_attempts: int = 3, backoff_seconds: float = 15.0, max_polls: int = 2,
                 deadline_seconds: float = 60.0):
        self.store = ExitStore(db)
        self.executor, self.adapter, self.clock = executor, adapter, clock
        self._slippage = slippage_bps  # a callable reads the CURRENT settings on every exit
        self.max_attempts, self.backoff_seconds, self.max_polls = max_attempts, backoff_seconds, max_polls
        self.deadline_seconds = deadline_seconds

    @property
    def slippage_bps(self) -> float:
        return float(self._slippage() if callable(self._slippage) else self._slippage)

    def request(self, position: Position, reason: str, quantity: float | None = None) -> ExitOrder:
        """Idempotent: returns the already-active exit for this position if there is one."""
        existing = self.store.active_for(position.position_id)
        if existing:
            return existing
        now = self.clock.now()
        qty = min(quantity if quantity is not None else position.quantity, position.quantity)
        return self.store.create(ExitOrder(exit_id=f"exit-{uuid.uuid4().hex[:10]}", position_id=position.position_id,
                                           reason=reason, quantity=qty, max_attempts=self.max_attempts,
                                           created_at=now, updated_at=now))

    def step(self, order: ExitOrder, position: Position) -> ExitStep:
        now = self.clock.now()
        if order.status in ("CONFIRMED", "ABANDONED"):
            return ExitStep(order=order, outcome="noop")
        if order.status == "PENDING":
            if order.next_attempt_at and now < order.next_attempt_at:
                return ExitStep(order=order, outcome="waiting", detail=f"retry at {order.next_attempt_at.isoformat()}")
            return self._submit(order, position, now)
        return self._poll(order, position, now)

    # ── internals ──
    def _submit(self, order: ExitOrder, position: Position, now: datetime) -> ExitStep:
        qty = min(order.quantity, position.quantity)
        try:
            quote = self.adapter.get_quote(position.exit_route, qty)
        except DexError as e:
            return self._fail(order, now, f"exit quote failed: {e}")
        attempt = order.attempts + 1
        req = SwapRequest(route=position.exit_route, amount_in=qty,
                          min_amount_out=max(quote.amount_out * (1 - self.slippage_bps / 10_000), 1e-12),
                          deadline=now + timedelta(seconds=self.deadline_seconds),
                          recipient=self.executor.wallet, client_order_id=f"{order.exit_id}-a{attempt}")
        # Write-ahead: persist SUBMITTED + balances BEFORE broadcasting, so a crash cannot cause a blind resubmit.
        order.request, order.client_order_id = req, req.client_order_id
        order.balance_before_asset = self.executor.balance(position.asset)
        order.balance_before_exit = self.executor.balance(position.exit_asset)
        order.status, order.polls, order.updated_at = "SUBMITTED", 0, now
        self.store.save(order)
        result = self.executor.submit(req)
        order.tx_hash = result.tx_hash
        return self._handle(order, position, result, now, fresh=True)

    def _poll(self, order: ExitOrder, position: Position, now: datetime) -> ExitStep:
        assert order.request is not None
        result = self.executor.poll(order.tx_hash or "", order.request)
        return self._handle(order, position, result, now, fresh=False)

    def _handle(self, order: ExitOrder, position: Position, result: ExecutionResult, now: datetime, fresh: bool) -> ExitStep:
        if result.status == "CONFIRMED":
            return self._settle(order, result.amount_in, result.amount_out, result.gas_usd, now,
                                "receipt + balance verified: " + "; ".join(result.verification))
        if result.status == "FAILED":
            return self._fail(order, now, result.error or "execution failed")
        # PENDING
        if not fresh:
            order.polls += 1
        if order.polls < self.max_polls:
            order.updated_at = now
            self.store.save(order)
            return ExitStep(order=order, outcome="pending", detail=f"receipt pending (poll {order.polls}/{self.max_polls})")
        return self._reconcile(order, position, now)

    def _reconcile(self, order: ExitOrder, position: Position, now: datetime) -> ExitStep:
        """Receipt never arrived. Decide from balances whether the sell happened: never resubmit blindly."""
        sold = (order.balance_before_asset or 0.0) - self.executor.balance(position.asset)
        got = self.executor.balance(position.exit_asset) - (order.balance_before_exit or 0.0)
        if sold > DUST:
            return self._settle(order, sold, max(got, 0.0), 0.0, now,
                                f"receipt timeout; reconciled by balance: sold {sold:.6f} {position.asset}, received {got:.6f}")
        return self._fail(order, now, "receipt timeout and wallet balance unchanged: safe to retry")

    def _settle(self, order: ExitOrder, sold: float, proceeds: float, gas: float, now: datetime, detail: str) -> ExitStep:
        order.status, order.updated_at = "CONFIRMED", now
        order.sold_quantity, order.proceeds_usdc, order.gas_usd = sold, proceeds, gas
        self.store.save(order)
        partial = sold < order.quantity - 1e-9
        return ExitStep(order=order, outcome="partial" if partial else "confirmed",
                        detail=("PARTIAL FILL " if partial else "") + detail)

    def _fail(self, order: ExitOrder, now: datetime, err: str) -> ExitStep:
        order.attempts += 1
        order.last_error = err
        order.errors = order.errors + [f"attempt {order.attempts}: {err}"]
        order.updated_at = now
        if order.attempts >= order.max_attempts:
            order.status = "ABANDONED"
            self.store.save(order)
            return ExitStep(order=order, outcome="abandoned", detail=f"gave up after {order.attempts} attempts: {err}")
        order.status = "PENDING"
        order.tx_hash = None
        order.next_attempt_at = now + timedelta(seconds=self.backoff_seconds * order.attempts)
        self.store.save(order)
        return ExitStep(order=order, outcome="retry", detail=f"attempt {order.attempts} failed ({err}); retry scheduled")
