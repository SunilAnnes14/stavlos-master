"""Opportunity engine: snapshot + history -> regime + ranked, fully costed candidates."""
from __future__ import annotations

from pydantic import BaseModel

from src.trading.costs import CostConfig, NetProfitCalculator
from src.trading.models import Opportunity
from src.trading.regime import RegimeClassifier, RegimeState
from src.trading.scanners import CrossPoolScanner, MomentumScanner, TriangularScanner
from src.trading.snapshot import MarketSnapshot


class OpportunityReport(BaseModel):
    snapshot_id: str
    regime: RegimeState
    candidates: list[Opportunity]           # every candidate scanned, best net first
    screened: list[Opportunity]             # raw edge above screen and strategy allowed: goes to committee
    blocked_by_regime: list[str]
    summary: str


class OpportunityEngine:
    def __init__(self, cost_config: CostConfig | None = None, regime: RegimeClassifier | None = None,
                 screen_raw_edge_bps: float = 10.0, max_screened: int = 3, base: str = "USDC"):
        self.calc = NetProfitCalculator(cost_config)
        self.regime = regime or RegimeClassifier()
        self.screen_raw_edge_bps = screen_raw_edge_bps
        self.max_screened = max_screened
        self.triangular = TriangularScanner(self.calc, base)
        self.cross = CrossPoolScanner(self.calc, base)
        self.momentum = MomentumScanner(self.calc, base)

    def run(self, snap: MarketSnapshot, history: list[MarketSnapshot], size: float, assets: list[str]) -> OpportunityReport:
        regime = self.regime.classify(snap, history)
        cands: list[Opportunity] = []
        if snap.tradeable_pools():
            cands += self.triangular.scan(snap, size, assets)
            cands += self.cross.scan(snap, size, assets)
            cands += self.momentum.scan(snap, history, size, assets)
        cands.sort(key=lambda o: o.costs.net_profit_usd, reverse=True)

        allowed = set(regime.policy.allowed_strategies)
        blocked = sorted({o.kind for o in cands if o.kind not in allowed and o.costs.raw_edge_bps >= self.screen_raw_edge_bps})
        interesting = [o for o in cands if o.costs.raw_edge_bps >= self.screen_raw_edge_bps]
        # Screen by RAW edge so trades that look good before costs still get a Passport and a
        # visible rejection, then rank eligible ones first.
        interesting.sort(key=lambda o: (o.costs.eligible, o.costs.net_profit_usd), reverse=True)
        screened = [o for o in interesting if o.kind in allowed][: self.max_screened]

        n_pos_raw = sum(1 for o in cands if o.costs.raw_edge_bps > 0)
        n_elig = sum(1 for o in cands if o.costs.eligible)
        summary = (f"{regime.regime.value}: scanned {len(cands)} candidates; {n_pos_raw} positive on raw prices; "
                   f"{n_elig} eligible after all costs; {len(screened)} sent to committee"
                   + (f"; blocked by regime: {', '.join(blocked)}" if blocked else ""))
        return OpportunityReport(snapshot_id=snap.snapshot_id, regime=regime, candidates=cands,
                                 screened=screened, blocked_by_regime=blocked, summary=summary)
