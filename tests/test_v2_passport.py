"""Phase 6: passport reconstruction + hash verification, counterfactuals, scorecard, yield fallback."""
import json

import pytest

from src.blockchain import amm
from src.blockchain.models import PoolState
from src.portfolio.scorecard import max_drawdown_pct
from src.trading.costs import CostConfig, NetProfitCalculator
from src.trading.snapshot import MarketSnapshot, PoolSnapshot
from src.yield_fallback.recommend import recommend_idle_usdc
from tests.test_v2_lifecycle import run_replay


@pytest.fixture(scope="module")
def replay():
    return run_replay()


def test_every_candidate_has_a_passport_with_a_terminal_status(replay):
    loop, reps = replay
    ids = [d.trade_id for r in reps for d in r.decisions]
    assert ids and len(ids) == len(set(ids))
    for tid in ids:
        p = loop.passports.get(tid)
        assert p.status in ("REJECTED", "EXPIRED", "EXECUTED", "CLOSED", "OPEN", "EXECUTION_FAILED", "EXIT_FAILED")
        assert p.decision_summary and p.committee and p.risk_verdict
        assert p.strategy.version and p.regime.rules_version == "regime-rules-v1"


def test_any_trade_id_reconstructs_snapshot_decision_and_outcome(replay):
    loop, _ = replay
    for p in loop.passports.list():
        pools = [PoolSnapshot.model_validate(d) for d in p.snapshot["route_pools"]]
        c = p.snapshot["compact"]
        snap = MarketSnapshot(snapshot_id=c["snapshot_id"], taken_at=c["taken_at"], source="passport",
                              pools=pools, prices_usd=c["prices_usd"], quality=c["quality"])
        calc = NetProfitCalculator(CostConfig(gas_usd_per_hop=0.02))
        o = p.opportunity
        again = (calc.directional(snap, o.route, o.amount_in, o.signal["expected_move_pct"] / 100)
                 if o.directional else calc.atomic(snap, o.route, o.amount_in, atomic=o.atomic))
        assert again.net_profit_usd == pytest.approx(o.costs.net_profit_usd, rel=1e-6, abs=1e-6), p.trade_id
        assert p.risk_verdict.checks  # decision reasons are stored, not just the verdict
    closed = [p for p in loop.passports.list() if p.status == "CLOSED"][0]
    assert closed.outcome.realized_pnl_usdc < 0 and closed.outcome.exit_reason


def test_hash_verifies_and_detects_doc_tampering(replay):
    loop, _ = replay
    for p in loop.passports.list():
        v = loop.passports.verify(p.trade_id)
        assert v.ok, (p.trade_id, v.problems)
        assert v.events >= 2 and v.chain_ok
    tid = loop.passports.list()[0].trade_id
    with loop.db.get_connection() as conn:
        doc = json.loads(conn.execute("SELECT doc_json FROM passports WHERE trade_id=?", (tid,)).fetchone()["doc_json"])
        doc["decision_summary"] = "APPROVED, trust me"
        conn.execute("UPDATE passports SET doc_json=? WHERE trade_id=?", (json.dumps(doc), tid))
        conn.commit()
    v = loop.passports.verify(tid)
    assert not v.ok and any("evidence hash mismatch" in x for x in v.problems)


def test_event_chain_tampering_detected():
    loop, _ = run_replay()
    tid = loop.passports.list()[-1].trade_id
    with loop.db.get_connection() as conn:
        conn.execute("UPDATE passport_events SET event_type='approved' WHERE trade_id=? AND seq=1", (tid,))
        conn.commit()
    v = loop.passports.verify(tid)
    assert not v.ok and not v.chain_ok


def test_counterfactuals_for_rejected_trades(replay):
    loop, _ = replay
    rejected = loop.passports.list(status="REJECTED")
    assert rejected and all(p.counterfactual is not None for p in rejected if not p.opportunity.directional)
    first = loop.passports.get("T-00001")
    assert first.counterfactual.would_have_pnl_usdc == pytest.approx(first.opportunity.costs.net_profit_usd)
    s = loop.counterfactuals.summary()
    assert s.losses_avoided_usdc > 0      # the raw-attractive trade would have lost money
    assert s.profit_missed_usdc > 0       # honest: the post-loss veto also skipped a profitable arb
    assert s.net_counterfactual_usdc == pytest.approx(s.profit_missed_usdc - s.losses_avoided_usdc)


def test_directional_counterfactual_marks_at_horizon(replay):
    loop, _ = replay
    stacked = [p for p in loop.passports.list(status="REJECTED") if p.opportunity.directional]
    assert stacked and stacked[0].counterfactual is not None
    assert "no stop simulated" in stacked[0].counterfactual.method
    assert stacked[0].counterfactual.would_have_pnl_usdc < 0  # HSK fell afterwards


def test_scorecard_from_data(replay):
    loop, reps = replay
    sc = loop.scorecard()
    assert sc.candidates == len(loop.passports.list())
    assert sc.trades_taken == 1 and sc.closed_trades == 1 and sc.losses == 1 and sc.win_rate_pct == 0
    assert sc.trades_rejected >= 4
    assert sc.net_pnl_usdc == pytest.approx(reps[-1].portfolio.total_pnl_usdc, abs=1e-6)
    assert sc.max_drawdown_pct > 3
    assert sc.avg_slippage_bps is not None and sc.gas_usd > 0
    assert sc.counterfactuals.losses_avoided_usdc > 0
    assert "guarantees" in sc.disclaimer


def test_max_drawdown():
    assert max_drawdown_pct([100, 110, 99, 120]) == pytest.approx(10)
    assert max_drawdown_pct([]) == 0


def test_yield_fallback_reuses_v1_scoring():
    rec = recommend_idle_usdc(100.0, top=3)
    assert not rec.executable and "Recommendation only" in rec.note
    assert rec.ideas, "v1 yields.db should contain USDC pools"
    assert all(i.symbol == "USDC" for i in rec.ideas)
    apys = [i.risk_adjusted_apy for i in rec.ideas]
    assert apys == sorted(apys, reverse=True)
    assert rec.ideas[0].est_annual_usdc == pytest.approx(100 * rec.ideas[0].risk_adjusted_apy / 100)


def test_yield_fallback_without_data(tmp_path):
    rec = recommend_idle_usdc(50, yields_db=tmp_path / "missing.db")
    assert rec.ideas == [] and "No v1 yield data" in rec.note


def test_amm_roundtrip_sanity():
    p = PoolState(pool_id="x", dex="sim", token0="USDC", token1="HSK", reserve0=1000, reserve1=2000, fee_bps=30,
                  observed_at="2026-01-01T00:00:00+00:00")
    new, out = amm.apply_swap(p, "USDC", 10)
    assert new.reserve0 * new.reserve1 >= p.reserve0 * p.reserve1  # k never decreases (fees accrue)
    assert out > 0
