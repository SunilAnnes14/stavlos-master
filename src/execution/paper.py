"""
Paper executor (the DEFAULT). Fills at a fresh executable quote from the adapter, books the
result into a paper ledger, and produces a synthetic receipt. Nothing is broadcast and no key
is involved. It honours min_amount_out and deadline exactly like a chain would.

Test/demo failure injection: `inject(kind)` with kind in {"revert", "partial", "timeout"}.
"""
from __future__ import annotations

import hashlib

from src.blockchain.adapter import DexAdapter, DexError
from src.blockchain.clock import Clock
from src.blockchain.models import SwapReceipt, SwapRequest
from src.execution.base import ExecutionResult, Executor, verify_fill
from src.portfolio.store import PortfolioStore

PAPER_WALLET = "paper-wallet"


class PaperExecutor(Executor):
    mode = "paper"

    def __init__(self, adapter: DexAdapter, store: PortfolioStore, clock: Clock):
        self.adapter = adapter
        self.store = store
        self.clock = clock
        self.wallet = PAPER_WALLET
        self._injected: list[tuple[str, float]] = []
        self._pending: dict[str, tuple[SwapRequest, SwapReceipt]] = {}
        self._n = 0

    def inject(self, kind: str, fill_ratio: float = 0.5) -> None:
        self._injected.append((kind, fill_ratio))

    def balance(self, token: str) -> float:
        return self.store.paper_balance(token)

    def _hash(self, request: SwapRequest) -> str:
        self._n += 1
        return "paper-0x" + hashlib.sha256(f"{request.client_order_id}:{self._n}".encode()).hexdigest()[:40]

    def submit(self, request: SwapRequest) -> ExecutionResult:
        now = self.clock.now()
        kind, ratio = self._injected.pop(0) if self._injected else ("", 1.0)
        tx = self._hash(request)
        if request.deadline < now:
            return ExecutionResult(status="FAILED", tx_hash=tx, error="deadline passed")
        if kind == "revert":
            return ExecutionResult(status="FAILED", tx_hash=tx, error="simulated revert")
        spend = request.amount_in * (ratio if kind == "partial" else 1.0)
        if self.balance(request.route.token_in) < spend - 1e-12:
            return ExecutionResult(status="FAILED", tx_hash=tx, error=f"insufficient paper {request.route.token_in} balance")
        try:
            q = self.adapter.get_quote(request.route, spend)
        except DexError as e:
            return ExecutionResult(status="FAILED", tx_hash=tx, error=f"quote failed: {e}")
        if q.amount_out < request.min_amount_out * (spend / request.amount_in):
            return ExecutionResult(status="FAILED", tx_hash=tx,
                                   error=f"INSUFFICIENT_OUTPUT_AMOUNT: {q.amount_out:.6f} < min {request.min_amount_out:.6f}")
        receipt = SwapReceipt(tx_hash=tx, status="success", client_order_id=request.client_order_id, amount_in=spend,
                              amount_out=q.amount_out, token_in=request.route.token_in, token_out=request.route.token_out,
                              gas_cost_usd=q.gas_cost_usd, block_number=q.block_number, timestamp=now)
        before_in, before_out = self.balance(receipt.token_in), self.balance(receipt.token_out)
        self.store.paper_adjust(receipt.token_in, -spend)
        self.store.paper_adjust(receipt.token_out, q.amount_out)
        ok, notes = verify_fill(receipt, request, before_in, before_out,
                                self.balance(receipt.token_in), self.balance(receipt.token_out))
        # Gas is paid separately (in USDC terms in paper mode) after the swap deltas are verified.
        self.store.paper_adjust("USDC", -min(q.gas_cost_usd, self.balance("USDC")))
        if kind == "timeout":
            self._pending[tx] = (request, receipt)
            return ExecutionResult(status="PENDING", tx_hash=tx)
        return ExecutionResult(status="CONFIRMED" if ok else "FAILED", tx_hash=tx, receipt=receipt,
                               amount_in=receipt.amount_in, amount_out=receipt.amount_out, gas_usd=receipt.gas_cost_usd,
                               verified=ok, verification=notes, error=None if ok else "; ".join(notes))

    def poll(self, tx_hash: str, request: SwapRequest) -> ExecutionResult:
        # A "timed out" paper tx stays pending forever: it models a receipt that never arrives,
        # so the exit machine must reconcile by balance instead of resubmitting blindly.
        return ExecutionResult(status="PENDING", tx_hash=tx_hash)
