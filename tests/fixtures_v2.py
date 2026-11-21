"""Shared deterministic fixtures for v2 tests."""
from __future__ import annotations

from datetime import datetime, timezone

from src.blockchain.clock import ManualClock
from src.blockchain.models import PoolState
from src.blockchain.simulated import SimulatedDexAdapter

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=timezone.utc)


def pool(pid, t0, t1, r0, r1, fee=30, observed=T0, dex="sim"):
    return PoolState(pool_id=pid, dex=dex, token0=t0, token1=t1, reserve0=r0, reserve1=r1,
                     fee_bps=fee, observed_at=observed)


def consistent_pools(observed=T0):
    """HSK = $0.50, WETH = $2000. No arbitrage beyond fees."""
    return [
        pool("usdc_hsk", "USDC", "HSK", 50_000, 100_000, observed=observed),
        pool("hsk_weth", "HSK", "WETH", 100_000, 25, observed=observed),
        pool("weth_usdc", "WETH", "USDC", 25, 50_000, observed=observed),
        pool("usdc_hsk_b", "USDC", "HSK", 20_000, 40_000, fee=5, observed=observed),
    ]


def make_adapter(pools=None, clock=None, **kw):
    clock = clock or ManualClock(T0)
    return SimulatedDexAdapter(pools if pools is not None else consistent_pools(clock.now()), clock=clock, **kw)
