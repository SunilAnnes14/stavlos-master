"""Opportunity and cost models shared by scanners, committee, risk and passports."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.blockchain.models import Route

OpportunityKind = Literal["triangular", "cross_pool", "momentum"]


class StrategyRef(BaseModel):
    name: str
    version: str


class CostBreakdown(BaseModel):
    """
    All values in USD.
      net = final_value_gross - initial_value - trading_fees - gas - other_costs
    final_value_gross is the value after price impact but BEFORE LP fees, so fees are not
    double counted (see docs/decisions.md D-010).
    """
    initial_value_usd: float
    raw_value_usd: float            # at mid prices: the "looks attractive" number
    final_value_gross_usd: float
    price_impact_usd: float
    trading_fees_usd: float
    gas_usd: float
    other_costs_usd: float          # MEV/sandwich buffer, non-atomic leg risk
    net_profit_usd: float
    raw_edge_bps: float
    net_return_bps: float
    eligible: bool
    reasons: list[str] = Field(default_factory=list)   # why it is or isn't eligible
    notes: list[str] = Field(default_factory=list)

    @property
    def raw_edge_usd(self) -> float:
        return self.raw_value_usd - self.initial_value_usd


class Opportunity(BaseModel):
    opportunity_id: str
    kind: OpportunityKind
    strategy: StrategyRef
    route: Route
    exit_route: Route | None = None   # directional trades only
    amount_in: float
    token_in: str
    target_asset: str | None = None
    directional: bool = False
    atomic: bool = True
    costs: CostBreakdown
    signal: dict[str, float] = Field(default_factory=dict)
    snapshot_id: str
    created_at: datetime
    expires_at: datetime

    def summary(self) -> str:
        c = self.costs
        return (f"{self.kind} {self.route.label()} size ${self.initial_value():.2f}: raw edge "
                f"{c.raw_edge_bps:+.1f} bps, net ${c.net_profit_usd:+.4f} ({c.net_return_bps:+.1f} bps)")

    def initial_value(self) -> float:
        return self.costs.initial_value_usd
