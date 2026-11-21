"""
Rejected-trade counterfactuals: what would a rejected or expired trade have earned or lost?

  atomic (triangular / cross-pool): the calculator's net at the decision snapshot (what an
      immediate execution at those reserves would have realized after all costs).
  directional (momentum): buy at the decision snapshot's reserves, then mark the position at
      the executable exit value `horizon_seconds` later, net of fees and gas. No stop-loss is
      simulated, which is stated in the method label.

Totals: losses_avoided = sum of negative counterfactuals, profit_missed = sum of positives.
Both are reported, so the system cannot cherry-pick its record.
"""
from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from src.blockchain import amm
from src.blockchain.clock import Clock
from src.blockchain.models import PoolState
from src.passport.models import Counterfactual
from src.passport.store import PassportStore
from src.trading.costs import reverse_route
from src.trading.snapshot import MarketSnapshot


class CounterfactualSummary(BaseModel):
    evaluated: int
    pending: int
    losses_avoided_usdc: float
    profit_missed_usdc: float
    net_counterfactual_usdc: float


class CounterfactualTracker:
    def __init__(self, passports: PassportStore, clock: Clock, horizon_seconds: float = 45.0, gas_usd_per_hop: float = 0.02):
        self.passports, self.clock = passports, clock
        self.horizon_seconds, self.gas = horizon_seconds, gas_usd_per_hop

    def attach(self, loop) -> "CounterfactualTracker":
        loop.counterfactuals = self
        return self

    def update(self, snap: MarketSnapshot) -> int:
        n = 0
        for status in ("REJECTED", "EXPIRED"):
            for p in self.passports.list(status=status, limit=500):
                if p.counterfactual is not None:
                    continue
                cf = self._evaluate(p, snap)
                if cf is None:
                    continue

                def setcf(doc, cf=cf):
                    doc.counterfactual = cf
                self.passports.update(p.trade_id, setcf, "counterfactual", self.clock.now())
                n += 1
        return n

    def _evaluate(self, p, snap: MarketSnapshot) -> Counterfactual | None:
        now: datetime = self.clock.now()
        opp = p.opportunity
        if not opp.directional:
            return Counterfactual(evaluated_at=now, method="atomic: calculator net at decision snapshot",
                                  would_have_pnl_usdc=opp.costs.net_profit_usd,
                                  note="Immediate execution at decision-time reserves, after fees, impact, gas and MEV buffer")
        if (snap.taken_at - opp.created_at).total_seconds() < self.horizon_seconds:
            return None
        if snap.quality.value == "UNRELIABLE":
            return None  # wait for usable data rather than guess
        entry_pools = {d["pool"]["pool_id"]: PoolState.model_validate(d["pool"]) for d in p.snapshot.get("route_pools", [])}
        try:
            qty, _, _ = amm.route_amounts(entry_pools, opp.route, opp.amount_in)
            exit_route = opp.exit_route or reverse_route(opp.route)
            out, _, _ = amm.route_amounts(snap.pool_map(tradeable_only=False), exit_route, qty)
        except (KeyError, ValueError):
            return None
        pnl = out - opp.amount_in - self.gas * (len(opp.route.hops) + len(exit_route.hops))
        return Counterfactual(evaluated_at=now, method=f"directional: mark-to-market after {self.horizon_seconds:.0f}s, no stop simulated",
                              would_have_pnl_usdc=pnl,
                              note=f"Bought {qty:.6f} {opp.route.token_out} at decision reserves; executable exit value at {snap.snapshot_id}")

    def summary(self) -> CounterfactualSummary:
        vals, pending = [], 0
        for status in ("REJECTED", "EXPIRED"):
            for p in self.passports.list(status=status, limit=5000):
                if p.counterfactual is None:
                    pending += 1
                else:
                    vals.append(p.counterfactual.would_have_pnl_usdc)
        avoided = -sum(v for v in vals if v < 0)
        missed = sum(v for v in vals if v > 0)
        return CounterfactualSummary(evaluated=len(vals), pending=pending, losses_avoided_usdc=avoided,
                                     profit_missed_usdc=missed, net_counterfactual_usdc=missed - avoided)
