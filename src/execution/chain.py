"""
ChainExecutor: the gated LIVE execution path. It also runs against SimulatedDexAdapter (a
simulated chain), which is how reverts, allowance failures, gas spikes, partial fills and
receipt timeouts are tested without a network.

Order of operations for every swap:
  live gate → gas ceiling → allowance (never auto-approved) → balances before →
  [live: build tx → TxGuard decode/verify → sign] → submit → bounded receipt wait →
  verify receipt AND balance deltas → CONFIRMED.
"""
from __future__ import annotations

import time
from typing import Callable

from src.blockchain.adapter import (
    DexAdapter,
    DexError,
    InsufficientAllowanceError,
    InsufficientBalanceError,
    RpcError,
)
from src.blockchain.clock import Clock
from src.blockchain.models import SwapRequest
from src.execution.base import ExecutionResult, Executor, verify_fill
from src.execution.live_gate import assert_live_armed, live_cap_usdc
from src.execution.tx_guard import TxExpectation, verify_swap_tx
from src.settings.schema import TradingSettings


class ChainExecutor(Executor):
    mode = "live"

    def __init__(self, adapter: DexAdapter, wallet: str, router: str, clock: Clock,
                 settings_fn: Callable[[], TradingSettings], max_gas_price_gwei: float,
                 signer=None, receipt_polls: int = 3, poll_interval_s: float = 0.0):
        self.adapter, self.wallet, self.router, self.clock = adapter, wallet, router, clock
        self.settings_fn = settings_fn
        self.max_gas_price_gwei = max_gas_price_gwei
        self.signer = signer
        self.receipt_polls, self.poll_interval_s = receipt_polls, poll_interval_s
        self._before: dict[str, tuple[float, float]] = {}

    def balance(self, token: str) -> float:
        return self.adapter.get_balance(self.wallet, token)

    def submit(self, request: SwapRequest) -> ExecutionResult:
        if self.adapter.is_live:
            try:
                assert_live_armed(self.settings_fn(), self.adapter)
            except PermissionError as e:
                return ExecutionResult(status="FAILED", error=f"live gate: {e}")
            cap = live_cap_usdc() or 0.0
            if request.route.token_in == "USDC" and request.amount_in > cap:
                return ExecutionResult(status="FAILED", error=f"amount {request.amount_in} above live cap {cap}")
        if request.recipient != self.wallet:
            return ExecutionResult(status="FAILED", error="recipient is not our wallet")
        if request.min_amount_out <= 0:
            return ExecutionResult(status="FAILED", error="swap without minimum output refused")
        if request.deadline <= self.clock.now():
            return ExecutionResult(status="FAILED", error="deadline already passed")
        try:
            gas = self.adapter.gas_price_gwei()
            if gas > self.max_gas_price_gwei:
                return ExecutionResult(status="FAILED", error=f"gas spike: {gas:.2f} gwei > ceiling {self.max_gas_price_gwei}")
            allowance = self.adapter.get_allowance(self.wallet, request.route.token_in, self.router)
            if allowance < request.amount_in:
                return ExecutionResult(status="FAILED",
                                       error=f"insufficient allowance {allowance} < {request.amount_in} (approvals are manual)")
            before = (self.balance(request.route.token_in), self.balance(request.route.token_out))
            signed = None
            if self.adapter.is_live:
                signed, err = self._build_and_sign(request, gas)
                if err:
                    return ExecutionResult(status="FAILED", error=err)
            tx_hash = self.adapter.submit_swap(request, signed)
        except InsufficientAllowanceError as e:
            return ExecutionResult(status="FAILED", error=f"insufficient allowance: {e}")
        except InsufficientBalanceError as e:
            return ExecutionResult(status="FAILED", error=f"insufficient balance: {e}")
        except RpcError as e:
            return ExecutionResult(status="FAILED", error=f"rpc error on submit: {e}")
        except DexError as e:
            return ExecutionResult(status="FAILED", error=f"{type(e).__name__}: {e}")
        self._before[tx_hash] = before
        return self._wait(tx_hash, request)

    def _build_and_sign(self, request: SwapRequest, gas_gwei: float) -> tuple[str | None, str | None]:
        if self.signer is None:
            return None, "no signer configured for live mode"
        a = self.adapter
        tx = a.build_swap_tx(request, self.wallet, gas_gwei)  # HskSwapAdapter only
        cfg = a.config
        exp = TxExpectation(
            router=cfg.router, chain_id=cfg.chain_id, recipient=self.wallet,
            path=[a._addr(request.route.token_in)] + [a._addr(h.token_out) for h in request.route.hops],
            amount_in_units=a.to_units(request.route.token_in, request.amount_in),
            min_amount_out_units=a.to_units(request.route.token_out, request.min_amount_out),
            max_amount_in_units=a.to_units(request.route.token_in, live_cap_usdc() or 0.0)
            if request.route.token_in == "USDC" else a.to_units(request.route.token_in, request.amount_in),
            max_gas_price_wei=int(self.max_gas_price_gwei * 1e9), now=self.clock.now())
        problems = verify_swap_tx(tx, exp)
        if problems:
            return None, "TxGuard refused to sign: " + "; ".join(problems)
        return self.signer.sign_transaction(tx), None

    def _wait(self, tx_hash: str, request: SwapRequest) -> ExecutionResult:
        for i in range(self.receipt_polls):
            try:
                receipt = self.adapter.get_receipt(tx_hash)
            except RpcError:
                receipt = None  # transient node error: keep polling within the bound
            if receipt is not None:
                return self._finish(tx_hash, request, receipt)
            if self.poll_interval_s and i + 1 < self.receipt_polls:
                time.sleep(self.poll_interval_s)
        return ExecutionResult(status="PENDING", tx_hash=tx_hash, error="receipt not available within bounded wait")

    def poll(self, tx_hash: str, request: SwapRequest) -> ExecutionResult:
        return self._wait(tx_hash, request)

    def _finish(self, tx_hash, request, receipt) -> ExecutionResult:
        if receipt.status != "success":
            return ExecutionResult(status="FAILED", tx_hash=tx_hash, receipt=receipt,
                                   gas_usd=receipt.gas_cost_usd, error=f"reverted: {receipt.revert_reason}")
        bi, bo = self._before.get(tx_hash, (None, None))
        if bi is None:
            return ExecutionResult(status="FAILED", tx_hash=tx_hash, receipt=receipt, error="no pre-trade balances recorded")
        ok, notes = verify_fill(receipt, request, bi, bo, self.balance(request.route.token_in),
                                self.balance(request.route.token_out))
        return ExecutionResult(status="CONFIRMED" if ok else "FAILED", tx_hash=tx_hash, receipt=receipt,
                               amount_in=receipt.amount_in, amount_out=receipt.amount_out, gas_usd=receipt.gas_cost_usd,
                               verified=ok, verification=notes, error=None if ok else "; ".join(notes))
