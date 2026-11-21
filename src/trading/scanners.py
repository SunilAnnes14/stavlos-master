"""
Opportunity scanners. Each one is pure: (snapshot[, history], size) -> list[Opportunity].
Finding nothing profitable is the normal outcome, not an error.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta
from itertools import permutations

from src.blockchain.models import Hop, PoolState, Route
from src.trading.costs import NetProfitCalculator, reverse_route
from src.trading.models import Opportunity, StrategyRef
from src.trading.snapshot import MarketSnapshot

OPPORTUNITY_TTL_SECONDS = 30


def _opp_id(kind: str, route: Route, snapshot_id: str) -> str:
    h = hashlib.sha256(f"{kind}|{route.model_dump_json()}|{snapshot_id}".encode()).hexdigest()[:10]
    return f"opp-{kind[:3]}-{h}"


def _pools_for(pools: list[PoolState], a: str, b: str) -> list[PoolState]:
    return [p for p in pools if p.has(a) and p.has(b)]


class TriangularScanner:
    strategy = StrategyRef(name="triangular_arb", version="1.0.0")

    def __init__(self, calc: NetProfitCalculator, base: str = "USDC"):
        self.calc, self.base = calc, base

    def scan(self, snap: MarketSnapshot, size: float, assets: list[str]) -> list[Opportunity]:
        pools = snap.tradeable_pools()
        tokens = sorted({t for p in pools for t in (p.token0, p.token1)} - {self.base})
        tokens = [t for t in tokens if t in assets]
        out = []
        for a, b in permutations(tokens, 2):
            for p1 in _pools_for(pools, self.base, a):
                for p2 in _pools_for(pools, a, b):
                    for p3 in _pools_for(pools, b, self.base):
                        route = Route(hops=[Hop(pool_id=p1.pool_id, token_in=self.base, token_out=a),
                                            Hop(pool_id=p2.pool_id, token_in=a, token_out=b),
                                            Hop(pool_id=p3.pool_id, token_in=b, token_out=self.base)])
                        atomic = len({p1.dex, p2.dex, p3.dex}) == 1
                        costs = self.calc.atomic(snap, route, size, atomic=atomic)
                        out.append(Opportunity(
                            opportunity_id=_opp_id("triangular", route, snap.snapshot_id), kind="triangular",
                            strategy=self.strategy, route=route, amount_in=size, token_in=self.base, atomic=atomic,
                            costs=costs, signal={"raw_edge_bps": costs.raw_edge_bps}, snapshot_id=snap.snapshot_id,
                            created_at=snap.taken_at, expires_at=snap.taken_at + timedelta(seconds=OPPORTUNITY_TTL_SECONDS)))
        return out


class CrossPoolScanner:
    """Buy token X in the cheaper pool, sell it back in the dearer pool of the same pair."""
    strategy = StrategyRef(name="cross_pool_arb", version="1.0.0")

    def __init__(self, calc: NetProfitCalculator, base: str = "USDC"):
        self.calc, self.base = calc, base

    def scan(self, snap: MarketSnapshot, size: float, assets: list[str]) -> list[Opportunity]:
        pools = snap.tradeable_pools()
        out = []
        for asset in assets:
            group = _pools_for(pools, self.base, asset)
            for buy, sell in permutations(group, 2):
                route = Route(hops=[Hop(pool_id=buy.pool_id, token_in=self.base, token_out=asset),
                                    Hop(pool_id=sell.pool_id, token_in=asset, token_out=self.base)])
                atomic = buy.dex == sell.dex
                costs = self.calc.atomic(snap, route, size, atomic=atomic)
                out.append(Opportunity(
                    opportunity_id=_opp_id("cross_pool", route, snap.snapshot_id), kind="cross_pool",
                    strategy=self.strategy, route=route, amount_in=size, token_in=self.base, target_asset=asset,
                    atomic=atomic, costs=costs, signal={"raw_edge_bps": costs.raw_edge_bps},
                    snapshot_id=snap.snapshot_id, created_at=snap.taken_at,
                    expires_at=snap.taken_at + timedelta(seconds=OPPORTUNITY_TTL_SECONDS)))
        return out


class MomentumScanner:
    """
    Long-only momentum on spot: if an asset rose more than `threshold_bps` over `lookback`
    snapshots, expect a fraction (`continuation`) of that move to continue, capped. This is a
    directional bet with stop-loss protection, not risk-free arbitrage.
    """
    strategy = StrategyRef(name="momentum_long", version="1.0.0")

    def __init__(self, calc: NetProfitCalculator, base: str = "USDC", lookback: int = 3,
                 threshold_bps: float = 300.0, continuation: float = 0.5, cap: float = 0.05):
        self.calc, self.base = calc, base
        self.lookback, self.threshold_bps, self.continuation, self.cap = lookback, threshold_bps, continuation, cap

    def scan(self, snap: MarketSnapshot, history: list[MarketSnapshot], size: float, assets: list[str]) -> list[Opportunity]:
        if len(history) < self.lookback:
            return []
        past = history[-self.lookback]
        out = []
        for asset in assets:
            p_now, p_then = snap.prices_usd.get(asset), past.prices_usd.get(asset)
            if not p_now or not p_then:
                continue
            ret = p_now / p_then - 1
            if ret * 10_000 < self.threshold_bps:
                continue
            group = _pools_for(snap.tradeable_pools(), self.base, asset)
            if not group:
                continue
            best = max(group, key=lambda p: p.reserves_for(self.base)[0])  # deepest pool
            entry = Route(hops=[Hop(pool_id=best.pool_id, token_in=self.base, token_out=asset)])
            expected = min(self.cap, self.continuation * ret)
            costs = self.calc.directional(snap, entry, size, expected)
            out.append(Opportunity(
                opportunity_id=_opp_id("momentum", entry, snap.snapshot_id), kind="momentum",
                strategy=self.strategy, route=entry, exit_route=reverse_route(entry), amount_in=size,
                token_in=self.base, target_asset=asset, directional=True, costs=costs,
                signal={"lookback_return_pct": ret * 100, "expected_move_pct": expected * 100,
                        "lookback_snapshots": float(self.lookback)},
                snapshot_id=snap.snapshot_id, created_at=snap.taken_at,
                expires_at=snap.taken_at + timedelta(seconds=OPPORTUNITY_TTL_SECONDS)))
        return out
