"""Phase 2: net-profit math, scanners, regime rules, opportunity reports."""
from datetime import timedelta

import pytest

from src.blockchain.clock import ManualClock
from src.blockchain.models import Hop, Route
from src.trading.costs import CostConfig, NetProfitCalculator
from src.trading.engine import OpportunityEngine
from src.trading.regime import Regime, RegimeClassifier
from src.trading.snapshot import DataQuality, SnapshotBuilder
from tests.fixtures_v2 import T0, consistent_pools, make_adapter, pool

TRI = Route(hops=[Hop(pool_id="usdc_hsk", token_in="USDC", token_out="HSK"),
                  Hop(pool_id="hsk_weth", token_in="HSK", token_out="WETH"),
                  Hop(pool_id="weth_usdc", token_in="WETH", token_out="USDC")])


def snap_with(pools, clock=None):
    clock = clock or ManualClock(T0)
    a = make_adapter(pools, clock)
    return SnapshotBuilder(a, clock).build(), a


def pools_weth_rich(usdc_reserve):
    """WETH trades rich in weth_usdc vs the HSK leg: a triangular raw edge appears."""
    p = consistent_pools()
    p[2] = pool("weth_usdc", "WETH", "USDC", 25, usdc_reserve)
    return p


def test_net_profit_identity_and_no_double_count():
    snap, a = snap_with(pools_weth_rich(51_000))
    c = NetProfitCalculator().atomic(snap, TRI, 20.0)
    assert c.net_profit_usd == pytest.approx(
        c.final_value_gross_usd - c.initial_value_usd - c.trading_fees_usd - c.gas_usd - c.other_costs_usd)
    q = a.get_quote(TRI, 20.0)
    # net equals executable output minus initial, gas and other: fees counted once
    assert c.net_profit_usd == pytest.approx(q.amount_out - 20.0 - c.gas_usd - c.other_costs_usd)
    assert c.price_impact_usd == pytest.approx(c.raw_value_usd - c.final_value_gross_usd)


def test_single_hop_fee_is_30bps_of_output():
    snap, _ = snap_with(consistent_pools())
    r = Route(hops=[Hop(pool_id="usdc_hsk", token_in="USDC", token_out="HSK")])
    c = NetProfitCalculator().atomic(snap, r, 10.0)
    assert c.trading_fees_usd == pytest.approx(c.final_value_gross_usd * 0.003, rel=0.01)


def test_price_impact_grows_with_size():
    snap, _ = snap_with(consistent_pools())
    calc = NetProfitCalculator()
    small = calc.atomic(snap, TRI, 10).price_impact_usd / 10
    big = calc.atomic(snap, TRI, 5_000).price_impact_usd / 5_000
    assert big > small * 50


def test_raw_profitable_but_net_negative_fixture():
    """GATE fixture: +0.6% on mid prices, negative after 3 x 30 bps fees + gas + MEV buffer."""
    snap, _ = snap_with(pools_weth_rich(50_300))
    c = NetProfitCalculator().atomic(snap, TRI, 20.0)
    assert c.raw_edge_bps == pytest.approx(60, abs=2)
    assert c.net_profit_usd < 0
    assert not c.eligible
    assert "positive on raw prices, negative after costs" in c.reasons


def test_genuine_triangular_edge_is_eligible():
    snap, _ = snap_with(pools_weth_rich(51_000))
    c = NetProfitCalculator().atomic(snap, TRI, 20.0)
    assert c.net_profit_usd > 0.05 and c.eligible


def test_from_quote_matches_snapshot_math():
    snap, a = snap_with(pools_weth_rich(51_000))
    calc = NetProfitCalculator(CostConfig(gas_usd_per_hop=a.gas_cost_usd_per_hop))
    c1 = calc.atomic(snap, TRI, 20.0)
    c2 = calc.from_quote(a.get_quote(TRI, 20.0), snap.prices_usd)
    assert c1.net_profit_usd == pytest.approx(c2.net_profit_usd)


def test_engine_no_opportunity_is_normal_outcome():
    snap, _ = snap_with(consistent_pools())
    rep = OpportunityEngine().run(snap, [], 20.0, ["HSK", "WETH"])
    assert rep.candidates  # it scanned
    assert not any(o.costs.eligible for o in rep.candidates)
    assert rep.screened == []
    assert "0 eligible" in rep.summary


def test_engine_screens_raw_attractive_trade_for_committee():
    snap, _ = snap_with(pools_weth_rich(50_300))
    rep = OpportunityEngine().run(snap, [], 20.0, ["HSK", "WETH"])
    assert rep.screened and rep.screened[0].kind == "triangular"
    assert not rep.screened[0].costs.eligible


def test_report_is_repeatable():
    s1, _ = snap_with(pools_weth_rich(51_000))
    s2, _ = snap_with(pools_weth_rich(51_000))
    r1 = OpportunityEngine().run(s1, [], 20.0, ["HSK", "WETH"])
    r2 = OpportunityEngine().run(s2, [], 20.0, ["HSK", "WETH"])
    assert r1.model_dump_json() == r2.model_dump_json()


def test_target_assets_restrict_scan():
    snap, _ = snap_with(pools_weth_rich(51_000))
    rep = OpportunityEngine().run(snap, [], 20.0, ["HSK"])
    assert all("WETH" not in o.route.label() for o in rep.candidates)


def test_cross_pool_non_atomic_haircut():
    pools = consistent_pools()
    pools[3] = pool("usdc_hsk_b", "USDC", "HSK", 20_000, 40_000, fee=5, dex="other_dex")
    snap, _ = snap_with(pools)
    from src.trading.scanners import CrossPoolScanner
    opps = CrossPoolScanner(NetProfitCalculator()).scan(snap, 20, ["HSK"])
    assert opps and all(not o.atomic for o in opps)
    assert any("non-atomic" in n for n in opps[0].costs.notes)


def _history(prices):
    """Snapshots where HSK moves through `prices` (USDC per HSK)."""
    clock = ManualClock(T0)
    snaps = []
    for i, px in enumerate(prices):
        clock.set(T0 + timedelta(seconds=15 * i))
        p = consistent_pools(observed=clock.now())
        p[0] = pool("usdc_hsk", "USDC", "HSK", 50_000, 50_000 / px, observed=clock.now())
        p[3] = pool("usdc_hsk_b", "USDC", "HSK", 20_000, 20_000 / px, fee=5, observed=clock.now())
        p[1] = pool("hsk_weth", "HSK", "WETH", 100_000, 100_000 * px / 2000, observed=clock.now())
        a = make_adapter(p, clock)
        snaps.append(SnapshotBuilder(a, clock).build(snaps[-1] if snaps else None))
    return snaps


def test_momentum_candidate_in_trend():
    snaps = _history([0.50, 0.51, 0.52, 0.535, 0.55])
    rep = OpportunityEngine().run(snaps[-1], snaps[:-1], 20.0, ["HSK"])
    assert rep.regime.regime == Regime.TREND
    mom = [o for o in rep.candidates if o.kind == "momentum"]
    assert mom and mom[0].directional and mom[0].exit_route is not None
    assert mom[0].signal["expected_move_pct"] <= 5.0
    assert any("not guaranteed" in n for n in mom[0].costs.notes)


def test_regime_range_blocks_momentum():
    snaps = _history([0.50, 0.501, 0.502, 0.501, 0.502])
    st = RegimeClassifier().classify(snaps[-1], snaps[:-1])
    assert st.regime == Regime.RANGE and "momentum" not in st.policy.allowed_strategies


def test_regime_high_and_extreme_vol():
    hv = _history([0.50, 0.53, 0.50, 0.53, 0.50])
    st = RegimeClassifier().classify(hv[-1], hv[:-1])
    assert st.regime == Regime.HIGH_VOL and st.policy.size_multiplier == 0.5
    ev = _history([0.50, 0.58, 0.48, 0.58, 0.48])
    st = RegimeClassifier().classify(ev[-1], ev[:-1])
    assert st.regime == Regime.EXTREME_VOL and st.policy.pause_new_entries


def test_regime_unreliable_data_pauses():
    a = make_adapter()
    a.inject_failure("rpc_error")
    snap = SnapshotBuilder(a, a.clock).build()
    st = RegimeClassifier().classify(snap, [])
    assert st.regime == Regime.UNRELIABLE_DATA and st.policy.pause_new_entries
    assert snap.quality == DataQuality.UNRELIABLE
