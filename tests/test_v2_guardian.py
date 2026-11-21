"""Phase 3b: Emergency Guardian and the idempotent exit state machine."""
from datetime import timedelta

import pytest

from src.blockchain.models import Hop, Route
from src.execution.paper import PaperExecutor
from src.guardian.emergency import EmergencyGuardian
from src.guardian.exit_machine import ExitManager, ExitOrder
from src.portfolio.models import Position
from src.portfolio.store import PortfolioStore
from src.risk.kill_switch import KillSwitch
from src.settings.schema import TradingSettings
from src.storage.trading_db import open_trading_db
from tests.fixtures_v2 import T0, make_adapter, pool

EXIT = Route(hops=[Hop(pool_id="usdc_hsk", token_in="HSK", token_out="USDC")])


class Rig:
    def __init__(self, settings=None, **exit_kw):
        self.db = open_trading_db(":memory:")
        self.adapter = make_adapter()
        self.clock = self.adapter.clock
        self.store = PortfolioStore(self.db)
        self.store.seed_paper({"USDC": 80.0, "HSK": 40.0})
        self.executor = PaperExecutor(self.adapter, self.store, self.clock)
        self.kill = KillSwitch(self.db)
        self.settings = settings or TradingSettings()
        self.exits = ExitManager(self.db, self.executor, self.adapter, self.clock, slippage_bps=200, **exit_kw)
        self.alerts = []
        self.guardian = EmergencyGuardian(self.store, self.exits, self.adapter, self.kill, lambda: self.settings,
                                          self.clock, alert=self.alerts.append)
        self.pos = Position(position_id="pos-1", trade_id="T-1", asset="HSK", quantity=40, initial_quantity=40,
                            entry_cost_usdc=20.0, opened_at=T0, exit_route=EXIT)
        self.store.save(self.pos)

    def set_hsk_price(self, px):
        self.adapter.set_pool(pool("usdc_hsk", "USDC", "HSK", 50_000, 50_000 / px, observed=self.clock.now()))

    def run(self):
        self.clock.advance(15)
        return self.guardian.run()

    def p(self):
        return self.store.get("pos-1")


def kinds(events):
    return [e.kind for e in events]


def test_no_action_when_healthy():
    r = Rig()
    ev = r.run()
    assert kinds(ev) == ["MARK"] and r.p().status == "OPEN"


def test_warn_at_10pct_without_exit():
    r = Rig()
    r.set_hsk_price(0.445)
    ev = r.run()
    assert "WARN" in kinds(ev) and "STOP_TRIGGERED" not in kinds(ev)
    assert r.p().alert_level == "WARN" and r.p().status == "OPEN"
    assert len([e for e in ev if e.kind == "WARN"]) == 1
    assert "WARN" not in kinds(r.run())  # warns once


def test_stop_loss_exits_and_verifies_balances():
    r = Rig()
    r.set_hsk_price(0.42)
    usdc_before = r.store.paper_balance("USDC")
    ev = r.run()
    assert {"STOP_TRIGGERED", "EXIT_CONFIRMED", "CLOSED"} <= set(kinds(ev))
    p = r.p()
    assert p.status == "CLOSED" and p.quantity == 0
    assert p.realized_pnl_usdc < 0
    assert r.store.paper_balance("HSK") == pytest.approx(0)
    assert r.store.paper_balance("USDC") == pytest.approx(usdc_before + p.realized_proceeds_usdc)
    assert any("not a guaranteed price" in e.detail for e in ev)
    assert r.kill.state().status == "RUNNING"  # 16% < 20% escalation


def test_price_gap_through_threshold_reports_actual_loss_and_pauses():
    r = Rig()
    r.set_hsk_price(0.32)  # -36% in a single tick
    ev = r.run()
    assert {"WARN", "STOP_TRIGGERED", "ESCALATED", "CLOSED"} <= set(kinds(ev))
    p = r.p()
    assert p.realized_pnl_usdc / p.entry_cost_usdc < -0.30  # honest: not the 15% threshold
    assert r.kill.state().status == "PAUSED"


def test_custom_stop_threshold():
    r = Rig(settings=TradingSettings(stop_loss_pct=5))
    r.set_hsk_price(0.47)
    assert "STOP_TRIGGERED" in kinds(r.run())


def test_partial_exit_mode():
    r = Rig(settings=TradingSettings(exit_mode="partial", partial_exit_fraction=0.5))
    r.set_hsk_price(0.42)
    r.run()
    p = r.p()
    assert p.quantity == pytest.approx(20) and p.status == "OPEN" and p.alert_level == "STOP"
    r.set_hsk_price(0.38)  # deeper: escalation sells the rest and pauses
    r.run()
    assert r.p().status == "CLOSED" and r.kill.state().status == "PAUSED"


def test_unplanned_partial_fill_continues_with_remainder():
    r = Rig()
    r.executor.inject("partial", fill_ratio=0.4)
    r.set_hsk_price(0.42)
    ev = r.run()
    assert "EXIT_PARTIAL" in kinds(ev)
    assert r.p().quantity == pytest.approx(24) and r.p().status == "EXITING"
    ev2 = r.run()
    assert "CLOSED" in kinds(ev2) and r.p().quantity == 0


def test_failed_sell_bounded_retries_then_exit_failed():
    r = Rig(max_attempts=3, backoff_seconds=10)
    for _ in range(3):
        r.executor.inject("revert")
    r.set_hsk_price(0.42)
    ev = r.run()
    assert "EXIT_RETRY" in kinds(ev)
    # backoff respected: an immediate re-run does not resubmit
    r.guardian.run()
    order = r.exits.store.active_for("pos-1")
    assert order.attempts == 1
    for _ in range(4):
        r.clock.advance(30)
        ev = r.guardian.run()
    p = r.p()
    assert p.status == "EXIT_FAILED" and p.quantity == 40  # position stays open
    assert r.kill.state().status == "PAUSED"
    orders = r.exits.store.for_position("pos-1")
    assert orders[-1].status == "ABANDONED" and orders[-1].attempts == 3
    assert any(a.trigger_type.value == "EXIT_FAILED" for a in r.alerts)
    assert r.exits.store.active_for("pos-1") is None  # no further automatic sells


def test_manual_exit_rearms_exit_failed_position():
    r = Rig(max_attempts=1)
    r.executor.inject("revert")
    r.set_hsk_price(0.42)
    r.run()
    assert r.p().status == "EXIT_FAILED"
    r.guardian.manual_exit("pos-1")
    r.run()
    assert r.p().status == "CLOSED"


def test_duplicate_exit_prevention():
    r = Rig()
    a = r.exits.request(r.pos, "stop")
    b = r.exits.request(r.pos, "stop again")
    assert a.exit_id == b.exit_id
    dup = ExitOrder(exit_id="exit-dup", position_id="pos-1", reason="conflict", quantity=40,
                    created_at=T0, updated_at=T0)
    assert r.exits.store.create(dup).exit_id == a.exit_id  # DB unique index blocks a second active exit
    with r.db.get_connection() as conn:
        n = conn.execute("SELECT COUNT(*) AS n FROM exit_orders WHERE position_id='pos-1' "
                         "AND status IN ('PENDING','SUBMITTED')").fetchone()["n"]
    assert n == 1


def test_receipt_timeout_reconciles_by_balance_without_resubmitting():
    r = Rig(max_polls=2)
    r.executor.inject("timeout")
    r.set_hsk_price(0.42)
    ev = r.run()
    assert "EXIT_PENDING" in kinds(ev)
    submits_before = r.executor._n
    r.run()  # poll 1 (still pending)
    ev = r.run()  # poll 2 -> reconcile: balance shows the sell happened
    assert r.executor._n == submits_before  # never resubmitted
    assert r.p().status == "CLOSED"
    assert any("reconciled by balance" in e.detail for e in ev)


def test_receipt_timeout_with_unchanged_balance_is_safe_retry():
    r = Rig(max_polls=1)
    r.set_hsk_price(0.42)
    pos = r.p()
    pos.status = "EXITING"
    r.store.save(pos)
    order = r.exits.request(pos, "stop")
    order.status, order.tx_hash = "SUBMITTED", "lost-tx"
    from src.blockchain.models import SwapRequest
    order.request = SwapRequest(route=EXIT, amount_in=40, min_amount_out=1, deadline=T0 + timedelta(hours=1),
                                recipient="paper-wallet", client_order_id="x")
    order.balance_before_asset, order.balance_before_exit = 40, 80
    r.exits.store.save(order)
    r.run()
    o = r.exits.store.for_position("pos-1")[0]
    assert o.attempts >= 1 and "balance unchanged" in o.errors[0]


def test_manual_pause_still_allows_exits_but_halt_does_not():
    r = Rig()
    r.kill.pause("user pause", "test")
    r.set_hsk_price(0.42)
    r.run()
    assert r.p().status == "CLOSED"

    r2 = Rig()
    r2.kill.halt("executor misbehaving", "test")
    r2.set_hsk_price(0.42)
    ev = r2.run()
    assert "HALTED_SKIP" in kinds(ev) and r2.p().quantity == 40
    assert r2.kill.pause("x", "y").status == "HALTED"  # a pause never downgrades a halt


def test_mark_unavailable_makes_no_stop_decision():
    r = Rig()
    r.adapter._pools.pop("usdc_hsk")
    ev = r.run()
    assert kinds(ev) == ["MARK_UNAVAILABLE"] and r.p().status == "OPEN"
    assert any(a.trigger_type.value == "MARK_UNAVAILABLE" for a in r.alerts)


def test_exit_slippage_follows_current_settings():
    from src.runtime.loop import TradingLoop
    r = Rig()
    loop = TradingLoop(r.db, r.adapter, r.clock)
    assert loop.exits.slippage_bps == 200  # balanced: 50 bps x 4
    loop.settings_store.update({"risk_appetite": "conservative"}, actor="test")
    assert loop.exits.slippage_bps == 120  # conservative: 30 bps x 4, picked up without restart
