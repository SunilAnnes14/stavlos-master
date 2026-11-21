"""Executor interface shared by the paper executor and the gated live (chain) executor."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal

from pydantic import BaseModel, Field

from src.blockchain.models import SwapReceipt, SwapRequest


class ExecutionResult(BaseModel):
    status: Literal["CONFIRMED", "PENDING", "FAILED"]
    tx_hash: str | None = None
    receipt: SwapReceipt | None = None
    error: str | None = None
    amount_in: float = 0.0
    amount_out: float = 0.0
    gas_usd: float = 0.0
    verified: bool = False
    verification: list[str] = Field(default_factory=list)


class Executor(ABC):
    mode: str = "abstract"
    wallet: str = ""

    @abstractmethod
    def submit(self, request: SwapRequest) -> ExecutionResult:
        """Submit a swap and wait (bounded) for its receipt. PENDING if not yet available."""

    @abstractmethod
    def poll(self, tx_hash: str, request: SwapRequest) -> ExecutionResult:
        """Re-check a previously submitted swap."""

    @abstractmethod
    def balance(self, token: str) -> float:
        ...


def verify_fill(receipt: SwapReceipt, request: SwapRequest, before_in: float, before_out: float,
                after_in: float, after_out: float, tol: float = 1e-6) -> tuple[bool, list[str]]:
    """A fill counts only if the receipt succeeded AND the wallet's balances moved by the receipt amounts."""
    notes = []
    ok = True
    if receipt.status != "success":
        return False, [f"receipt status {receipt.status}: {receipt.revert_reason}"]
    if receipt.client_order_id and receipt.client_order_id != request.client_order_id:
        ok = False
        notes.append("receipt client_order_id mismatch")
    if request.route.token_in == request.route.token_out:
        # Cyclic route (e.g. USDC -> HSK -> WETH -> USDC): one balance, net delta must match.
        delta, expected = after_out - before_out, receipt.amount_out - receipt.amount_in
        if abs(delta - expected) > tol * max(1.0, receipt.amount_in):
            ok = False
            notes.append(f"balance delta {delta:.8f} != receipt net {expected:.8f}")
        if receipt.amount_out < request.min_amount_out * (receipt.amount_in / request.amount_in) - tol:
            ok = False
            notes.append("amount_out below min_amount_out")
        if ok:
            notes.append("receipt success; net balance delta matches receipt")
        return ok, notes
    spent, got = before_in - after_in, after_out - before_out
    if abs(spent - receipt.amount_in) > tol * max(1.0, receipt.amount_in):
        ok = False
        notes.append(f"balance delta {spent:.8f} {request.route.token_in} != receipt amount_in {receipt.amount_in:.8f}")
    if abs(got - receipt.amount_out) > tol * max(1.0, receipt.amount_out):
        ok = False
        notes.append(f"balance delta {got:.8f} {request.route.token_out} != receipt amount_out {receipt.amount_out:.8f}")
    if receipt.amount_in > 0 and receipt.amount_out < request.min_amount_out * (receipt.amount_in / request.amount_in) - tol:
        ok = False
        notes.append("amount_out below min_amount_out")
    if ok:
        notes.append("receipt success; balances moved by receipt amounts")
    return ok, notes
