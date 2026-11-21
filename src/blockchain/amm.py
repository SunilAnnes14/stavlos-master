"""Constant-product (x*y=k) AMM math. Pure functions, no I/O."""
from __future__ import annotations

from src.blockchain.models import PoolState, Route


def amount_out(amount_in: float, reserve_in: float, reserve_out: float, fee_bps: float) -> float:
    if amount_in <= 0:
        return 0.0
    eff = amount_in * (1.0 - fee_bps / 10_000.0)
    return eff * reserve_out / (reserve_in + eff)


def route_amounts(pools: dict[str, PoolState], route: Route, amount_in: float) -> tuple[float, float, float]:
    """
    Returns (net_out, no_fee_out, mid_out) for a route:
      net_out     executable output: fees + price impact
      no_fee_out  output with price impact but zero LP fee (isolates the fee component)
      mid_out     output at mid prices (no fee, no impact): the "looks attractive" number
    """
    net = no_fee = mid = amount_in
    for hop in route.hops:
        pool = pools[hop.pool_id]
        if not (pool.has(hop.token_in) and pool.other(hop.token_in) == hop.token_out):
            raise ValueError(f"hop {hop.token_in}->{hop.token_out} not in pool {pool.pool_id}")
        r_in, r_out = pool.reserves_for(hop.token_in)
        net = amount_out(net, r_in, r_out, pool.fee_bps)
        no_fee = amount_out(no_fee, r_in, r_out, 0)
        mid = mid * (r_out / r_in)
    return net, no_fee, mid


def apply_swap(pool: PoolState, token_in: str, amount_in: float) -> tuple[PoolState, float]:
    """Executes a swap against a pool, returning the new pool state and the output amount."""
    r_in, r_out = pool.reserves_for(token_in)
    out = amount_out(amount_in, r_in, r_out, pool.fee_bps)
    if token_in == pool.token0:
        new = pool.model_copy(update={"reserve0": pool.reserve0 + amount_in, "reserve1": pool.reserve1 - out})
    else:
        new = pool.model_copy(update={"reserve1": pool.reserve1 + amount_in, "reserve0": pool.reserve0 - out})
    return new, out
