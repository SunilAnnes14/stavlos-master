"""
Phase 5 gate: full simulated lifecycle
scan → committee → approve → execute → monitor → stop-loss exit → closed with verified balances.
"""
from pathlib import Path

import pytest

from src.blockchain.replay import ReplayAdapter
from src.runtime.loop import TradingLoop
from src.storage.trading_db import open_trading_db
from tests.fixtures_v2 import consistent_pools, make_adapter, pool

SCENARIO = Path(__file__).resolve().parents[1] / "data" / "replay" / "demo_scenario.json"


def run_replay():
    db = open_trading_db(":memory:")
    a = ReplayAdapter.from_file(SCENARIO)
    loop = TradingLoop(db, a, a.clock)
    loop.bootstrap_paper(100.0)
    reports = []
    while True:
        reports.append(loop.tick())
        if not a.advance():
            break
    return loop, reports


@pytest.fixture(scope="module")
def replay():
    return run_replay()


def test_replay_story_rejects_raw_attractive_trade(replay):
    loop, reps = replay
    p = loop.passports.get("T-00001")
    assert p.status == "REJECTED" and p.kind == "triangular"
    assert p.opportunity.costs.raw_edge_bps > 0 and p.opportunity.costs.net_profit_usd < 0
    assert "negative after costs" in " ".join(p.opportunity.costs.reasons)
    assert p.committee.recommendation == "REJECT" and p.risk_verdict.decision == "REJECT"


def test_replay_full_lifecycle_entry_to_stop_loss_close(replay):
    loop, reps = replay
    opened = [p for p in loop.passports.list() if p.kind == "momentum" and p.position_id]
    assert len(opened) == 1
    p = opened[0]
    assert p.status == "CLOSED"
    assert p.committee.recommendation == "APPROVE" and p.risk_verdict.approved
    sides = [e.side for e in p.execution]
    assert sides == ["entry", "exit"] and all(e.verified for e in p.execution)
    assert p.outcome.realized_pnl_usdc < 0 and p.outcome.exit_reason.startswith("stop_loss")
    pos = loop.portfolio_store.get(p.position_id)
    assert pos.status == "CLOSED" and pos.quantity == 0
    assert any("WARN" in h for h in pos.history) and any("STOP_TRIGGERED" in h for h in pos.history)
    bals = loop.portfolio_store.paper_balances()
    assert bals.get("HSK", 0) == pytest.approx(0, abs=1e-9)
    final = reps[-1].portfolio
    assert final.equity_usdc == pytest.approx(bals["USDC"])
    assert final.total_pnl_usdc == pytest.approx(p.outcome.realized_pnl_usdc, abs=1e-6)


def test_replay_no_position_stacking(replay):
    loop, _ = replay
    stacked = [p for p in loop.passports.list() if p.kind == "momentum" and p.status == "REJECTED"]
    assert stacked and any("one_position_per_asset" in r for r in stacked[0].risk_verdict.veto_reasons)


def test_replay_guardian_vetoes_committee_approval_after_daily_loss(replay):
    loop, _ = replay
    vetoed = [p for p in loop.passports.list() if p.committee and p.committee.recommendation == "APPROVE"
              and p.risk_verdict and p.risk_verdict.decision == "REJECT" and p.kind == "triangular"]
    assert vetoed
    assert any("daily_loss_limit" in r for r in vetoed[0].risk_verdict.veto_reasons)


def test_replay_unreliable_tick_makes_no_decisions(replay):
    _, reps = replay
    bad = [r for r in reps if r.data_quality == "UNRELIABLE"]
    assert bad and all(not r.decisions for r in bad)
    assert bad[0].regime.regime.value == "UNRELIABLE_DATA"


def test_replay_is_deterministic():
    _, a = run_replay()
    _, b = run_replay()
    assert [d.model_dump() for r in a for d in r.decisions] == [d.model_dump() for r in b for d in r.decisions]


def test_atomic_arbitrage_executes_in_paper_mode():
    p = consistent_pools()
    p[2] = pool("weth_usdc", "WETH", "USDC", 25, 51_500)
    a = make_adapter(p)
    db = open_trading_db(":memory:")
    loop = TradingLoop(db, a, a.clock)
    loop.bootstrap_paper(100.0)
    rep = loop.tick()
    executed = [d for d in rep.decisions if d.status == "EXECUTED"]
    assert executed
    pp = loop.passports.get(executed[0].trade_id)
    assert pp.outcome.realized_pnl_usdc > 0 and pp.execution[0].verified
    assert loop.portfolio_store.paper_balance("USDC") == pytest.approx(100 + sum(
        loop.passports.get(d.trade_id).outcome.realized_pnl_usdc for d in executed))
