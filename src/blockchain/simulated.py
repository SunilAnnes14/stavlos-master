"""
SimulatedDexAdapter: deterministic in-memory constant-product pools.

It also acts as a *simulated chain*: `submit_swap` mutates reserves and balances and
produces receipts. That lets the live-executor code path (allowances, reverts, receipt
timeouts, partial fills, gas spikes) be tested without any network. Failure injection is
explicit and test-controlled.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from src.blockchain import amm
from src.blockchain.adapter import (
    DexAdapter,
    InsufficientAllowanceError,
    InsufficientBalanceError,
    QuoteError,
    RpcError,
)
from src.blockchain.clock import Clock, ManualClock
from src.blockchain.models import PoolState, Quote, Route, SwapReceipt, SwapRequest, SwapSimulation

SIM_ROUTER = "SIM:ROUTER"


@dataclass
class _Failure:
    kind: str            # rpc_error | revert | timeout | partial | gas_spike
    remaining: int = 1
    fill_ratio: float = 0.5
    gas_multiplier: float = 50.0


class SimulatedDexAdapter(DexAdapter):
    name = "simulated"
    is_live = False

    def __init__(
        self,
        pools: list[PoolState] | list[dict[str, Any]],
        clock: Clock | None = None,
        gas_cost_usd_per_hop: float = 0.02,
        base_gas_price_gwei: float = 1.0,
        receipt_delay_polls: int = 0,
        block_number: int = 1,
    ):
        self.clock = clock or ManualClock()
        self._pools: dict[str, PoolState] = {}
        for p in pools:
            ps = p if isinstance(p, PoolState) else PoolState.model_validate(p)
            self._pools[ps.pool_id] = ps
        self.gas_cost_usd_per_hop = gas_cost_usd_per_hop
        self.base_gas_price_gwei = base_gas_price_gwei
        self.receipt_delay_polls = receipt_delay_polls
        self.block_number = block_number
        self._balances: dict[tuple[str, str], float] = defaultdict(float)
        self._allowances: dict[tuple[str, str, str], float] = defaultdict(float)
        self._receipts: dict[str, SwapReceipt] = {}
        self._pending_polls: dict[str, int] = {}
        self._failures: list[_Failure] = []
        self.submitted: list[SwapRequest] = []

    # ── failure injection (tests / demo only) ──
    def inject_failure(self, kind: str, times: int = 1, **kw: float) -> None:
        self._failures.append(_Failure(kind=kind, remaining=times, **kw))

    def _take_failure(self, *kinds: str) -> _Failure | None:
        for f in self._failures:
            if f.kind in kinds and f.remaining > 0:
                f.remaining -= 1
                return f
        return None

    # ── state helpers ──
    def set_pool(self, pool: PoolState) -> None:
        self._pools[pool.pool_id] = pool

    def pool(self, pool_id: str) -> PoolState:
        return self._pools[pool_id]

    def fund(self, owner: str, token: str, amount: float) -> None:
        self._balances[(owner, token)] += amount

    def approve(self, owner: str, token: str, spender: str, amount: float) -> None:
        self._allowances[(owner, token, spender)] = amount

    # ── DexAdapter ──
    def get_pools(self) -> list[dict[str, Any]]:
        if self._take_failure("rpc_error"):
            raise RpcError("simulated RPC failure")
        return [p.model_dump(mode="json") for p in self._pools.values()]

    def get_quote(self, route: Route, amount_in: float) -> Quote:
        if amount_in <= 0:
            raise QuoteError("amount_in must be positive")
        missing = [h.pool_id for h in route.hops if h.pool_id not in self._pools]
        if missing:
            raise QuoteError(f"unknown pools {missing}")
        try:
            net, no_fee, mid = amm.route_amounts(self._pools, route, amount_in)
        except (ValueError, KeyError) as e:
            raise QuoteError(str(e)) from e
        impact_bps = (mid - no_fee) / mid * 10_000 if mid > 0 else 0.0
        return Quote(
            route=route,
            amount_in=amount_in,
            amount_out=net,
            amount_out_no_fee=no_fee,
            amount_out_mid=mid,
            price_impact_bps=impact_bps,
            gas_cost_usd=self.gas_cost_usd_per_hop * len(route.hops) * self._gas_multiplier_peek(),
            quoted_at=self.clock.now(),
            block_number=self.block_number,
            source=self.name,
        )

    def _gas_multiplier_peek(self) -> float:
        for f in self._failures:
            if f.kind == "gas_spike" and f.remaining > 0:
                return f.gas_multiplier
        return 1.0

    def gas_price_gwei(self) -> float:
        return self.base_gas_price_gwei * self._gas_multiplier_peek()

    def simulate_swap(self, request: SwapRequest) -> SwapSimulation:
        try:
            q = self.get_quote(request.route, request.amount_in)
        except QuoteError as e:
            return SwapSimulation(ok=False, reason=str(e))
        if request.deadline < self.clock.now():
            return SwapSimulation(ok=False, quote=q, reason="deadline passed")
        if q.amount_out < request.min_amount_out:
            return SwapSimulation(ok=False, quote=q, reason="output below min_amount_out")
        return SwapSimulation(ok=True, quote=q)

    def submit_swap(self, request: SwapRequest, signed_tx: Any = None) -> str:
        if self._take_failure("rpc_error"):
            raise RpcError("simulated RPC failure on submit")
        owner, token_in = request.recipient, request.route.token_in
        if self._allowances[(owner, token_in, SIM_ROUTER)] < request.amount_in - 1e-12:
            raise InsufficientAllowanceError(f"{token_in} allowance too low for router")
        if self._balances[(owner, token_in)] < request.amount_in - 1e-12:
            raise InsufficientBalanceError(f"{token_in} balance too low")

        self.submitted.append(request)
        self.block_number += 1
        tx_hash = "0x" + hashlib.sha256(
            f"{request.client_order_id}:{self.block_number}:{len(self.submitted)}".encode()
        ).hexdigest()
        now = self.clock.now()
        gas = self.gas_cost_usd_per_hop * len(request.route.hops)

        fail = self._take_failure("revert", "partial", "timeout")
        if fail and fail.kind == "revert":
            self._receipts[tx_hash] = SwapReceipt(
                tx_hash=tx_hash, status="reverted", client_order_id=request.client_order_id,
                amount_in=0, amount_out=0, token_in=token_in, token_out=request.route.token_out,
                gas_cost_usd=gas, block_number=self.block_number, timestamp=now, revert_reason="simulated revert",
            )
            return tx_hash
        spend = request.amount_in * (fail.fill_ratio if fail and fail.kind == "partial" else 1.0)

        # Execute hop by hop against live reserves (the market may have moved since the quote).
        amt = spend
        new_pools = dict(self._pools)
        for hop in request.route.hops:
            new_pool, amt = amm.apply_swap(new_pools[hop.pool_id], hop.token_in, amt)
            new_pools[hop.pool_id] = new_pool
        if request.deadline < now or amt < request.min_amount_out * (spend / request.amount_in):
            self._receipts[tx_hash] = SwapReceipt(
                tx_hash=tx_hash, status="reverted", client_order_id=request.client_order_id,
                amount_in=0, amount_out=0, token_in=token_in, token_out=request.route.token_out,
                gas_cost_usd=gas, block_number=self.block_number, timestamp=now,
                revert_reason="INSUFFICIENT_OUTPUT_AMOUNT" if request.deadline >= now else "EXPIRED",
            )
            return tx_hash

        self._pools = new_pools
        self._balances[(owner, token_in)] -= spend
        self._balances[(owner, request.route.token_out)] += amt
        self._allowances[(owner, token_in, SIM_ROUTER)] -= spend
        self._receipts[tx_hash] = SwapReceipt(
            tx_hash=tx_hash, status="success", client_order_id=request.client_order_id,
            amount_in=spend, amount_out=amt, token_in=token_in, token_out=request.route.token_out,
            gas_cost_usd=gas, block_number=self.block_number, timestamp=now,
        )
        if fail and fail.kind == "timeout":
            self._pending_polls[tx_hash] = 10**9  # never confirms within any bounded wait
        else:
            self._pending_polls[tx_hash] = self.receipt_delay_polls
        return tx_hash

    def get_receipt(self, tx_hash: str) -> SwapReceipt | None:
        left = self._pending_polls.get(tx_hash, 0)
        if left > 0:
            self._pending_polls[tx_hash] = left - 1
            return None
        return self._receipts.get(tx_hash)

    def get_balance(self, owner: str, token: str) -> float:
        return self._balances[(owner, token)]

    def get_allowance(self, owner: str, token: str, spender: str = SIM_ROUTER) -> float:
        return self._allowances[(owner, token, spender)]
