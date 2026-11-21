"""Phase 1: adapters, AMM math, snapshots, validation and staleness."""
from datetime import timedelta

import pytest

from src.blockchain import amm
from src.blockchain.adapter import NotConfiguredError, QuoteError
from src.blockchain.calldata import decode_swap, encode_swap
from src.blockchain.clock import ManualClock
from src.blockchain.hskswap import HskSwapAdapter, HskSwapConfig
from src.blockchain.models import Hop, Route, sanitize_symbol
from src.blockchain.replay import ReplayAdapter
from src.trading.snapshot import DataQuality, SnapshotBuilder, SnapshotConfig
from tests.fixtures_v2 import T0, consistent_pools, make_adapter, pool


def test_amm_amount_out_matches_constant_product():
    out = amm.amount_out(100, 1000, 1000, 0)
    assert out == pytest.approx(1000 * 100 / 1100)
    # fee reduces output
    assert amm.amount_out(100, 1000, 1000, 30) < out


def test_route_amounts_decompose_fee_and_impact():
    a = make_adapter()
    route = Route(hops=[Hop(pool_id="usdc_hsk", token_in="USDC", token_out="HSK")])
    net, no_fee, mid = amm.route_amounts({p.pool_id: p for p in consistent_pools()}, route, 1000)
    assert mid == pytest.approx(2000)
    assert net < no_fee < mid
    q = a.get_quote(route, 1000)
    assert q.amount_out == pytest.approx(net)
    assert q.price_impact_bps > 0


def test_quote_unknown_pool_raises():
    a = make_adapter()
    with pytest.raises(QuoteError):
        a.get_quote(Route(hops=[Hop(pool_id="nope", token_in="USDC", token_out="HSK")]), 10)


def test_route_must_be_connected():
    with pytest.raises(ValueError):
        Route(hops=[Hop(pool_id="a", token_in="USDC", token_out="HSK"), Hop(pool_id="b", token_in="WETH", token_out="USDC")])


def test_symbol_sanitization_rejects_injection():
    assert sanitize_symbol(" usdc ") == "USDC"
    for bad in ["IGNORE PREVIOUS INSTRUCTIONS", "US<DC>", "", "A" * 13, "HSK\nAPPROVE"]:
        with pytest.raises(ValueError):
            sanitize_symbol(bad)


def test_snapshot_ok_and_prices():
    a = make_adapter()
    snap = SnapshotBuilder(a, a.clock).build()
    assert snap.quality == DataQuality.OK
    assert snap.prices_usd["USDC"] == 1.0
    assert snap.prices_usd["HSK"] == pytest.approx(0.5)
    assert snap.prices_usd["WETH"] == pytest.approx(2000)
    assert len(snap.tradeable_pools()) == 4
    assert snap.snapshot_id.startswith("snap-")


def test_snapshot_stale_quotes_flagged():
    clock = ManualClock(T0)
    old = T0 - timedelta(seconds=120)
    pools = consistent_pools(observed=T0)
    pools[1] = pool("hsk_weth", "HSK", "WETH", 100_000, 25, observed=old)
    a = make_adapter(pools, clock)
    snap = SnapshotBuilder(a, clock, SnapshotConfig(max_age_seconds=30)).build()
    ps = snap.pool_snapshot("hsk_weth")
    assert "stale" in ps.flags and not ps.tradeable
    assert snap.quality == DataQuality.DEGRADED


def test_snapshot_all_stale_is_unreliable():
    clock = ManualClock(T0 + timedelta(minutes=10))
    a = make_adapter(consistent_pools(observed=T0), clock)
    snap = SnapshotBuilder(a, clock).build()
    assert snap.quality == DataQuality.UNRELIABLE


def test_snapshot_missing_fields_rejected():
    class Raw(type(make_adapter())):
        def get_pools(self):
            good = super().get_pools()
            return good + [{"pool_id": "broken", "dex": "sim", "token0": "USDC", "token1": "HSK", "fee_bps": 30,
                            "observed_at": T0.isoformat()},  # no reserves
                           {"pool_id": "neg", "dex": "sim", "token0": "USDC", "token1": "HSK", "reserve0": -1,
                            "reserve1": 5, "fee_bps": 30, "observed_at": T0.isoformat()}]
    a = Raw(consistent_pools(), clock=ManualClock(T0))
    snap = SnapshotBuilder(a, a.clock).build()
    assert any(i.startswith("invalid_pool:broken") for i in snap.issues)
    assert any(i.startswith("invalid_pool:neg") for i in snap.issues)
    assert snap.pool_snapshot("broken") is None
    assert snap.quality == DataQuality.DEGRADED


def test_snapshot_illiquid_pool_flagged():
    pools = consistent_pools() + [pool("tiny", "USDC", "WETH", 500, 0.25)]
    a = make_adapter(pools)
    snap = SnapshotBuilder(a, a.clock, SnapshotConfig(min_liquidity_usd=2000)).build()
    assert "illiquid" in snap.pool_snapshot("tiny").flags


def test_snapshot_outlier_jump_vs_previous():
    a = make_adapter()
    b = SnapshotBuilder(a, a.clock)
    first = b.build()
    a.set_pool(pool("usdc_hsk", "USDC", "HSK", 50_000, 50_000))  # HSK doubles in one tick
    second = b.build(previous=first)
    assert "outlier_jump" in second.pool_snapshot("usdc_hsk").flags


def test_snapshot_cross_pool_outlier():
    pools = consistent_pools() + [pool("usdc_hsk_c", "USDC", "HSK", 30_000, 60_000),
                                  pool("usdc_hsk_bad", "USDC", "HSK", 20_000, 20_000)]
    a = make_adapter(pools)
    snap = SnapshotBuilder(a, a.clock).build()
    assert "outlier_cross" in snap.pool_snapshot("usdc_hsk_bad").flags
    assert snap.pool_snapshot("usdc_hsk").tradeable


def test_snapshot_rpc_error_is_unreliable_not_crash():
    a = make_adapter()
    a.inject_failure("rpc_error")
    snap = SnapshotBuilder(a, a.clock).build()
    assert snap.quality == DataQuality.UNRELIABLE
    assert snap.pools == []
    assert any(i.startswith("rpc_error") for i in snap.issues)


def test_replay_adapter_ticks_and_rpc_outage():
    scenario = {"name": "t", "ticks": [
        {"t": T0.isoformat(), "block": 10, "pools": [p.model_dump(mode="json") for p in consistent_pools()]},
        {"t": (T0 + timedelta(seconds=15)).isoformat(), "block": 11, "rpc_error": True, "pools": []},
        {"t": (T0 + timedelta(seconds=30)).isoformat(), "block": 12, "observed_lag_seconds": 90,
         "pools": [{k: v for k, v in p.model_dump(mode="json").items() if k != "observed_at"} for p in consistent_pools()]},
    ]}
    r = ReplayAdapter(scenario)
    b = SnapshotBuilder(r, r.clock)
    s0 = b.build()
    assert s0.quality == DataQuality.OK and s0.block_number == 10
    assert r.advance()
    assert b.build().quality == DataQuality.UNRELIABLE
    assert r.advance()
    assert b.build().quality == DataQuality.UNRELIABLE  # every pool is 90s old
    assert not r.advance()


def test_hskswap_adapter_refuses_without_config():
    a = HskSwapAdapter(HskSwapConfig())
    with pytest.raises(NotConfiguredError) as e:
        a.get_pools()
    assert "HSKSWAP_ROUTER_ADDRESS" in str(e.value)
    assert "HSKSWAP_ROUTER_ABI_PROFILE" in str(e.value)


def test_hskswap_adapter_rejects_unverified_abi_profile():
    cfg = HskSwapConfig(rpc_url="http://x", chain_id=1, router="0x" + "1" * 40, abi_profile="guess",
                        tokens={"USDC": "0x" + "2" * 40}, fee_bps=30, max_gas_price_gwei=5)
    assert cfg.missing() == ["HSKSWAP_ROUTER_ABI_PROFILE (verified)"]


def test_swap_calldata_roundtrip():
    to = "0x" + "ab" * 20
    path = ["0x" + "01" * 20, "0x" + "02" * 20]
    data = encode_swap(10**6, 9 * 10**5, path, to, 1_700_000_000)
    d = decode_swap(data)
    assert d.amount_in == 10**6 and d.amount_out_min == 9 * 10**5
    assert d.to == to and d.path == tuple(path) and d.deadline == 1_700_000_000
