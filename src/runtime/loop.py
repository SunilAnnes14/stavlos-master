"""
TradingLoop: one tick = snapshot → Emergency Guardian (exits first, always) → counterfactual
updates → scan → for each screened candidate: Passport → committee → Risk Guardian →
fresh-quote pre-trade validation → execution → portfolio. Every candidate ends with a Passport,
whatever the outcome.
"""
from __future__ import annotations

from collections import deque
from datetime import timedelta
from typing import Callable

from pydantic import BaseModel

from src.agents.committee import Committee
from src.agents.facts import build_facts
from src.agents.llm import StructuredLLM
from src.alerting.dispatchers import DatabaseDispatcher
from src.alerting.models import AlertEvent, AlertSeverity, AlertTriggerType
from src.blockchain.adapter import DexAdapter, DexError
from src.blockchain.clock import Clock
from src.blockchain.models import Hop, Route, SwapRequest
from src.execution.base import Executor
from src.execution.live_gate import live_cap_usdc
from src.execution.paper import PaperExecutor
from src.guardian.emergency import EmergencyGuardian, GuardianEvent
from src.guardian.exit_machine import ExitManager
from src.passport.models import ExecutionEvidence, Outcome, TradePassport
from src.passport.counterfactual import CounterfactualTracker
from src.passport.store import PassportStore
from src.portfolio.scorecard import Scorecard, compute_scorecard
from src.portfolio.models import Position
from src.portfolio.service import PortfolioService, PortfolioView
from src.portfolio.store import PortfolioStore
from src.risk.guardian import AllowLists, RiskContext, RiskGuardian
from src.risk.kill_switch import KillSwitch
from src.risk.pretrade import PreTradeValidator, emergency_slippage_bps
from src.settings.schema import TradingSettings, asset_allowlist, dex_allowlist
from src.settings.store import SettingsStore
from src.storage.database import DatabaseManager
from src.storage.repository import YieldRepository
from src.trading.costs import CostConfig
from src.trading.engine import OpportunityEngine
from src.trading.models import Opportunity
from src.trading.regime import RegimeState
from src.trading.snapshot import MarketSnapshot, SnapshotBuilder, SnapshotConfig


class Decision(BaseModel):
    trade_id: str
    kind: str
    route: str
    raw_edge_bps: float
    net_profit_usd: float
    committee: str
    risk: str
    status: str
    why: str


class TickReport(BaseModel):
    tick: int
    at: str
    snapshot_id: str
    data_quality: str
    data_issues: list[str]
    regime: RegimeState
    engine_summary: str
    decisions: list[Decision]
    guardian_events: list[GuardianEvent]
    portfolio: PortfolioView
    switch: dict


class TradingLoop:
    def __init__(self, db: DatabaseManager, adapter: DexAdapter, clock: Clock, executor: Executor | None = None,
                 llm: StructuredLLM | None = None, allow: AllowLists | None = None, base: str = "USDC",
                 alert_sinks: list[Callable[[AlertEvent], None]] | None = None,
                 snapshot_config: SnapshotConfig | None = None):
        self.db, self.adapter, self.clock, self.base = db, adapter, clock, base
        self.settings_store = SettingsStore(db)
        self.kill = KillSwitch(db)
        self.portfolio_store = PortfolioStore(db)
        self.passports = PassportStore(db)
        self.executor = executor or PaperExecutor(adapter, self.portfolio_store, clock)
        self.builder = SnapshotBuilder(adapter, clock, snapshot_config)
        gas = getattr(adapter, "gas_cost_usd_per_hop", 0.02)
        self.cost_config = CostConfig(gas_usd_per_hop=gas)
        self.engine = OpportunityEngine(self.cost_config, base=base)
        self.committee = Committee(llm=llm)
        self.allow = allow or AllowLists(tokens=set(asset_allowlist()) | {base}, dexes=set(dex_allowlist()))
        self.history: deque[MarketSnapshot] = deque(maxlen=30)
        self.last_snapshot: MarketSnapshot | None = None
        self.tick_count = 0
        self.last_opportunity_report = None
        self.alerts: list[AlertEvent] = []
        db_dispatch = DatabaseDispatcher(YieldRepository(db))  # v1 alerting reused
        self._sinks = [self.alerts.append, db_dispatch.dispatch] + list(alert_sinks or [])
        self.exits = ExitManager(db, self.executor, adapter, clock,
                                 slippage_bps=lambda: emergency_slippage_bps(self.settings().limits()))
        self.emergency = EmergencyGuardian(self.portfolio_store, self.exits, adapter, self.kill, self.settings, clock,
                                           alert=self._alert)
        self.portfolio = PortfolioService(self.portfolio_store, self._balances, self._value, self.executor.mode, base)
        self.counterfactuals = CounterfactualTracker(self.passports, clock, gas_usd_per_hop=gas)

    def scorecard(self) -> Scorecard:
        return compute_scorecard(self.db, self.passports, self.counterfactuals.summary())

    # ── helpers ──
    def settings(self) -> TradingSettings:
        return self.settings_store.get()

    def _alert(self, e: AlertEvent) -> None:
        for s in self._sinks:
            try:
                s(e)
            except Exception:  # alert delivery must never break the loop
                pass

    def _balances(self) -> dict[str, float]:
        if isinstance(self.executor, PaperExecutor):
            return self.portfolio_store.paper_balances()
        toks = {self.base} | set(self.settings().target_assets)
        return {t: self.executor.balance(t) for t in toks}

    def _value(self, token: str, qty: float) -> tuple[float, float] | None:
        """Executable exit value of `qty` token in the base currency, via the deepest direct pool."""
        snap = self.last_snapshot
        if snap is None:
            return None
        pools = [p for p in snap.tradeable_pools() if p.has(token) and p.has(self.base)]
        if not pools:
            return None
        best = max(pools, key=lambda p: p.reserves_for(self.base)[0])
        route = Route(hops=[Hop(pool_id=best.pool_id, token_in=token, token_out=self.base)])
        try:
            q = self.adapter.get_quote(route, qty)
        except DexError:
            return None
        return max(q.amount_out - q.gas_cost_usd, 0.0), q.amount_out_mid

    def bootstrap_paper(self, starting_usdc: float) -> None:
        if isinstance(self.executor, PaperExecutor) and not self.portfolio_store.paper_balances():
            self.portfolio_store.seed_paper({self.base: starting_usdc})
            self.portfolio.set_starting_equity(starting_usdc, self.clock.now())

    def _risk_ctx(self, snap: MarketSnapshot, regime: RegimeState, opp: Opportunity, view: PortfolioView) -> RiskContext:
        now = self.clock.now()
        s = self.settings()
        live = s.mode == "live"
        trades = (self.portfolio_store.fills_since(now - timedelta(hours=1), "entry")
                  + self.portfolio_store.fills_since(now - timedelta(hours=1), "atomic"))
        active = self.portfolio_store.list(active_only=True)
        ctx = dict(now=now, mode=s.mode, switch_status=self.kill.state().status, equity_usdc=view.equity_usdc,
                   start_of_day_equity_usdc=view.start_of_day_equity_usdc, pnl_today_usdc=view.pnl_today_usdc,
                   open_positions=len(active), open_assets=sorted({p.asset for p in active}), trades_last_hour=trades,
                   balance_token_in=self.executor.balance(opp.route.token_in), regime=regime)
        if live:
            router = getattr(getattr(self.adapter, "config", None), "router", "")
            try:
                ctx.update(allowance_token_in=self.adapter.get_allowance(self.executor.wallet, opp.route.token_in, router),
                           gas_price_gwei=self.adapter.gas_price_gwei())
            except DexError:
                pass
            ctx.update(max_gas_price_gwei=getattr(getattr(self.adapter, "config", None), "max_gas_price_gwei", None),
                       live_max_trade_usdc=live_cap_usdc())
        return RiskContext(**ctx)

    # ── main tick ──
    def tick(self) -> TickReport:
        self.tick_count += 1
        prev = self.history[-1] if self.history else None
        snap = self.builder.build(prev)
        self.last_snapshot = snap
        settings = self.settings()

        gevents = self.emergency.run()          # exits first, every tick, regardless of regime
        self._sync_positions(gevents)
        if self.counterfactuals is not None:
            self.counterfactuals.update(snap)

        report = self.engine.run(snap, list(self.history), settings.effective_position_usdc(), settings.target_assets)
        self.last_opportunity_report = report
        if report.regime.policy.pause_new_entries and snap.quality.value == "UNRELIABLE":
            self._alert(AlertEvent(timestamp=self.clock.now(), pool_id="market", project="stavlos-data", symbol="*",
                                   chain="simulated" if not self.adapter.is_live else "HSK Chain",
                                   trigger_type=AlertTriggerType.TRADING_PAUSED, severity=AlertSeverity.WARNING,
                                   title="Data unreliable: no new entries", message="; ".join(snap.issues[:3])))
        decisions = []
        for opp in report.screened:
            view = self.portfolio.view(self.clock.now())
            decisions.append(self._decide(opp, snap, report.regime, view))
        self.history.append(snap)
        view = self.portfolio.view(self.clock.now())
        with self.db.get_connection() as conn:
            conn.execute("INSERT OR REPLACE INTO equity_curve(at, equity_usdc) VALUES(?,?)",
                         (self.clock.now().isoformat(), view.equity_usdc))
            conn.commit()
        return TickReport(tick=self.tick_count, at=self.clock.now().isoformat(), snapshot_id=snap.snapshot_id,
                          data_quality=snap.quality.value, data_issues=snap.issues[:10], regime=report.regime,
                          engine_summary=report.summary, decisions=decisions, guardian_events=gevents, portfolio=view,
                          switch=self.kill.state().model_dump())

    def _decide(self, opp: Opportunity, snap: MarketSnapshot, regime: RegimeState, view: PortfolioView) -> Decision:
        now = self.clock.now()
        s = self.settings()
        tid = self.passports.next_trade_id()
        route_pools = [p.model_dump(mode="json") for h in opp.route.hops if (p := snap.pool_snapshot(h.pool_id))]
        facts = build_facts(opp, snap, regime, s)
        pp = TradePassport(trade_id=tid, status="CANDIDATE", created_at=now, updated_at=now, mode=s.mode, kind=opp.kind,
                           strategy=opp.strategy, opportunity=opp, regime=regime, facts=facts,
                           snapshot={"compact": snap.compact(), "route_pools": route_pools})
        self.passports.create(pp, now)

        committee = self.committee.deliberate(facts)
        ctx = self._risk_ctx(snap, regime, opp, view)
        verdict = RiskGuardian(s, self.allow, self.engine.calc, self.base).evaluate(opp, snap, ctx, committee.recommendation)

        def mk(status, why):
            return Decision(trade_id=tid, kind=opp.kind, route=opp.route.label(), raw_edge_bps=opp.costs.raw_edge_bps,
                            net_profit_usd=opp.costs.net_profit_usd, committee=committee.recommendation,
                            risk=verdict.decision, status=status, why=why)

        if not verdict.approved:
            if committee.recommendation in ("REJECT", "WAIT"):
                why = f"Committee {committee.recommendation}: {committee.rationale[-1]}"
                if not opp.costs.eligible:
                    why += f". Calculator: {'; '.join(opp.costs.reasons)}"
            else:
                why = "Risk Guardian veto: " + "; ".join(verdict.veto_reasons[:3])

            def rej(p):
                p.status, p.committee, p.risk_verdict, p.decision_summary = "REJECTED", committee, verdict, why
            self.passports.update(tid, rej, "rejected", now)
            return mk("REJECTED", why)

        size = verdict.approved_size
        try:
            fresh = self.adapter.get_quote(opp.route, size)
        except DexError as e:
            return self._expire(tid, committee, verdict, None, f"no fresh quote at execution: {e}", mk)
        pre = PreTradeValidator(s.limits(), self.engine.calc).validate_entry(opp, size, fresh, snap.prices_usd, now)
        if not pre.ok:
            bad = [c.detail for c in pre.checks if not c.passed]
            return self._expire(tid, committee, verdict, pre, "fresh quote no longer supports the trade: " + "; ".join(bad), mk)

        def appr(p):
            p.status, p.committee, p.risk_verdict, p.pretrade = "APPROVED", committee, verdict, pre
        self.passports.update(tid, appr, "approved", now)

        req = SwapRequest(route=opp.route, amount_in=size, min_amount_out=pre.min_amount_out, deadline=pre.deadline,
                          recipient=self.executor.wallet, client_order_id=tid)
        res = self.executor.submit(req)
        slip = (fresh.amount_out - res.amount_out) / fresh.amount_out * 10_000 if res.status == "CONFIRMED" and fresh.amount_out else None
        ev = ExecutionEvidence(side="entry" if opp.directional else "atomic", at=now, mode=self.executor.mode,
                               status=res.status, tx_hash=res.tx_hash, amount_in=res.amount_in, amount_out=res.amount_out,
                               gas_usd=res.gas_usd, verified=res.verified, slippage_bps=slip,
                               notes=res.verification + ([res.error] if res.error else []) +
                               ([f"fill slippage vs fresh quote {slip:.2f} bps"] if slip is not None else []))
        if res.status != "CONFIRMED":
            if res.status == "PENDING":
                self.kill.pause(f"{tid}: entry receipt pending; state must be reconciled", "trading_loop")
            why = f"execution {res.status}: {res.error or 'receipt pending'}"

            def failed(p):
                p.status, p.decision_summary = "EXECUTION_FAILED", why
                p.execution.append(ev)
            self.passports.update(tid, failed, "execution_failed", now)
            return mk("EXECUTION_FAILED", why)

        self.portfolio_store.record_fill(tid, None, ev.side, res.tx_hash or tid, now, ev.model_dump(mode="json"))
        if opp.directional:
            pos = Position(position_id=f"P-{tid}", trade_id=tid, asset=opp.route.token_out, quantity=res.amount_out,
                           initial_quantity=res.amount_out, entry_cost_usdc=res.amount_in + res.gas_usd, opened_at=now,
                           exit_route=opp.exit_route, exit_asset=s.exit_asset)
            pos.note(now, f"opened: {res.amount_out:.6f} {pos.asset} for ${pos.entry_cost_usdc:.4f} incl. gas")
            self.portfolio_store.save(pos)
            why = (f"Approved ({verdict.decision}{f' to ${size:.2f}' if verdict.decision == 'REDUCE' else ''}): "
                   f"{committee.rationale[-1]}. Position open; stop-loss {s.stop_loss_pct}% monitored.")

            def opened(p):
                p.status, p.position_id, p.decision_summary = "OPEN", pos.position_id, why
                p.execution.append(ev)
            self.passports.update(tid, opened, "entry_filled", now)
            return mk("OPEN", why)

        pnl = res.amount_out - res.amount_in - res.gas_usd
        why = f"Approved and executed atomically: realized ${pnl:+.4f} after fees and gas"

        def executed(p):
            p.status, p.decision_summary = "EXECUTED", why
            p.execution.append(ev)
            p.outcome = Outcome(realized_pnl_usdc=pnl, return_pct=pnl / res.amount_in * 100,
                                fees_usd=verdict.costs_at_approved_size.trading_fees_usd if verdict.costs_at_approved_size else 0.0,
                                gas_usd=res.gas_usd, exit_reason="atomic", closed_at=now, slippage_bps=slip)
        self.passports.update(tid, executed, "executed", now)
        return mk("EXECUTED", why)

    def _expire(self, tid, committee, verdict, pre, why, mk) -> Decision:
        def exp(p):
            p.status, p.committee, p.risk_verdict, p.pretrade, p.decision_summary = "EXPIRED", committee, verdict, pre, why
        self.passports.update(tid, exp, "expired", self.clock.now())
        return mk("EXPIRED", why)

    def _sync_positions(self, events: list[GuardianEvent]) -> None:
        """Copy guardian exits/closures into the owning Passport."""
        now = self.clock.now()
        touched = {e.trade_id for e in events if e.kind in ("EXIT_CONFIRMED", "EXIT_PARTIAL", "CLOSED", "EXIT_FAILED",
                                                              "STOP_TRIGGERED", "ESCALATED", "WARN")}
        for tid in touched:
            pos = next((p for p in self.portfolio_store.list() if p.trade_id == tid), None)
            pp = self.passports.get(tid)
            if pos is None or pp is None:
                continue
            orders = [o for o in self.exits.store.for_position(pos.position_id) if o.status == "CONFIRMED"]
            notes = [f"{e.kind}: {e.detail}" for e in events if e.trade_id == tid and e.kind != "MARK"]

            def upd(p, pos=pos, orders=orders, notes=notes):
                known = {x.tx_hash for x in p.execution}
                for o in orders:
                    if o.tx_hash not in known:
                        p.execution.append(ExecutionEvidence(side="exit", at=o.updated_at, mode=self.executor.mode,
                                                             status="CONFIRMED", tx_hash=o.tx_hash, amount_in=o.sold_quantity,
                                                             amount_out=o.proceeds_usdc, gas_usd=o.gas_usd, verified=True,
                                                             notes=[o.reason]))
                        self.portfolio_store.record_fill(tid, pos.position_id, "exit", o.tx_hash or o.exit_id, o.updated_at,
                                                         {"sold": o.sold_quantity, "proceeds": o.proceeds_usdc})
                p.timeline.extend(f"{now.isoformat()} {n}" for n in notes)
                if pos.status == "CLOSED":
                    p.status = "CLOSED"
                    gas = sum(x.gas_usd for x in p.execution)
                    p.outcome = Outcome(realized_pnl_usdc=pos.realized_pnl_usdc or 0.0,
                                        return_pct=(pos.realized_pnl_usdc or 0.0) / pos.entry_cost_usdc * 100,
                                        fees_usd=p.opportunity.costs.trading_fees_usd, gas_usd=gas,
                                        exit_reason=pos.exit_reason, closed_at=pos.closed_at,
                                        max_loss_pct_seen=pos.max_loss_pct_seen)
                    p.decision_summary += (f" Closed by Emergency Guardian ({pos.exit_reason}): realized "
                                           f"${pos.realized_pnl_usdc:+.4f}. A stop-loss is an execution attempt, not a guaranteed price.")
                elif pos.status == "EXIT_FAILED":
                    p.status = "EXIT_FAILED"
            self.passports.update(tid, upd, "position_update", now)
