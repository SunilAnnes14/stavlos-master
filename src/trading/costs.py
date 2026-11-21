"""
Net-profit calculator.

    Net = FinalExpectedValue - InitialValue - TradingFees - GasCost - OtherExecutionCosts

Executable amounts come from constant-product math on validated snapshot reserves (or from
a fresh adapter quote), never from mid prices. A trade is eligible only if net clears both
an absolute and a relative minimum.
"""
from __future__ import annotations

from dataclasses import dataclass

from src.blockchain import amm
from src.blockchain.models import Hop, Quote, Route
from src.trading.models import CostBreakdown
from src.trading.snapshot import MarketSnapshot


@dataclass
class CostConfig:
    min_net_profit_usd: float = 0.05
    min_net_bps: float = 10.0
    mev_buffer_bps: float = 5.0           # sandwich / ordering haircut on notional
    non_atomic_leg_risk_bps: float = 25.0  # extra haircut when legs cannot settle in one tx
    gas_usd_per_hop: float = 0.02


def reverse_route(route: Route) -> Route:
    return Route(hops=[Hop(pool_id=h.pool_id, token_in=h.token_out, token_out=h.token_in) for h in reversed(route.hops)])


class NetProfitCalculator:
    def __init__(self, config: CostConfig | None = None):
        self.config = config or CostConfig()

    def _finish(self, initial, raw, gross, impact, fees, gas, other, notes) -> CostBreakdown:
        net = gross - initial - fees - gas - other
        net_bps = net / initial * 10_000 if initial > 0 else 0.0
        raw_bps = (raw - initial) / initial * 10_000 if initial > 0 else 0.0
        reasons = []
        if net < self.config.min_net_profit_usd:
            reasons.append(f"net ${net:.4f} below minimum ${self.config.min_net_profit_usd:.2f}")
        if net_bps < self.config.min_net_bps:
            reasons.append(f"net {net_bps:.1f} bps below minimum {self.config.min_net_bps:.1f} bps")
        if raw_bps > 0 and net <= 0:
            reasons.append("positive on raw prices, negative after costs")
        return CostBreakdown(
            initial_value_usd=initial, raw_value_usd=raw, final_value_gross_usd=gross,
            price_impact_usd=impact, trading_fees_usd=fees, gas_usd=gas, other_costs_usd=other,
            net_profit_usd=net, raw_edge_bps=raw_bps, net_return_bps=net_bps,
            eligible=not reasons, reasons=reasons or ["net clears all minimums"], notes=notes,
        )

    def atomic(self, snapshot: MarketSnapshot, route: Route, amount_in: float, atomic: bool = True) -> CostBreakdown:
        """Cyclic or point-to-point swap whose value is realized in one transaction."""
        pools = snapshot.pool_map(tradeable_only=False)
        p_in = snapshot.prices_usd[route.token_in]
        p_out = snapshot.prices_usd[route.token_out]
        net_out, no_fee, mid = amm.route_amounts(pools, route, amount_in)
        initial = amount_in * p_in
        raw, gross = mid * p_out, no_fee * p_out
        fees = (no_fee - net_out) * p_out
        gas = self.config.gas_usd_per_hop * len(route.hops)
        other = initial * self.config.mev_buffer_bps / 10_000
        notes = [f"MEV buffer {self.config.mev_buffer_bps:.0f} bps"]
        if not atomic:
            other += initial * self.config.non_atomic_leg_risk_bps / 10_000
            notes.append(f"non-atomic legs: +{self.config.non_atomic_leg_risk_bps:.0f} bps leg-risk haircut")
        return self._finish(initial, raw, gross, raw - gross, fees, gas, other, notes)

    def directional(self, snapshot: MarketSnapshot, entry: Route, amount_in: float, expected_move: float) -> CostBreakdown:
        """
        Buy now, sell later. Round-trip costs (entry + exit fees, impact, gas) are charged up
        front at today's reserves; the exit value is scaled by the EXPECTED move, which is a
        model estimate, not a guarantee.
        """
        pools = snapshot.pool_map(tradeable_only=False)
        exit_route = reverse_route(entry)
        p_in = snapshot.prices_usd[entry.token_in]
        held_net, _, _ = amm.route_amounts(pools, entry, amount_in)
        back_net, _, _ = amm.route_amounts(pools, exit_route, held_net)
        back_nofee_nofee = _no_fee_round_trip(pools, entry, exit_route, amount_in)
        scale = 1.0 + expected_move
        initial = amount_in * p_in
        raw = initial * scale
        gross = back_nofee_nofee * p_in * scale
        fees = (back_nofee_nofee - back_net) * p_in * scale
        gas = self.config.gas_usd_per_hop * (len(entry.hops) + len(exit_route.hops))
        other = initial * self.config.mev_buffer_bps / 10_000 * 2  # two exposures to ordering
        notes = [f"expected move {expected_move * 100:+.2f}% (model estimate, not guaranteed)",
                 "round-trip fees, impact and gas included", f"MEV buffer {self.config.mev_buffer_bps:.0f} bps per leg"]
        return self._finish(initial, raw, gross, raw - gross, fees, gas, other, notes)

    def from_quote(self, quote: Quote, prices_usd: dict[str, float]) -> CostBreakdown:
        """Re-validation from a fresh adapter quote (used right before execution)."""
        p_in, p_out = prices_usd[quote.route.token_in], prices_usd[quote.route.token_out]
        initial = quote.amount_in * p_in
        raw, gross = quote.amount_out_mid * p_out, quote.amount_out_no_fee * p_out
        fees = (quote.amount_out_no_fee - quote.amount_out) * p_out
        other = initial * self.config.mev_buffer_bps / 10_000
        return self._finish(initial, raw, gross, raw - gross, fees, quote.gas_cost_usd, other, ["fresh adapter quote"])


def _no_fee_round_trip(pools, entry: Route, exit_route: Route, amount_in: float) -> float:
    """Round trip with price impact but zero LP fees, used to isolate the fee component."""
    amt = amount_in
    for hop in list(entry.hops) + list(exit_route.hops):
        p = pools[hop.pool_id]
        r_in, r_out = p.reserves_for(hop.token_in)
        amt = amm.amount_out(amt, r_in, r_out, 0)
    return amt
