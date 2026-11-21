"""
Pre-trade validator: runs immediately before execution with a FRESH adapter quote.
An approval made on a snapshot is only valid if the live venue still supports it.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import BaseModel

from src.blockchain.models import Quote
from src.risk.guardian import CheckResult
from src.settings.schema import RiskLimits
from src.trading.costs import NetProfitCalculator
from src.trading.models import Opportunity

DEADLINE_SECONDS = 60
EMERGENCY_SLIPPAGE_MULT = 4.0
EMERGENCY_SLIPPAGE_CAP_BPS = 300.0


class PreTradeResult(BaseModel):
    ok: bool
    checks: list[CheckResult]
    min_amount_out: float
    deadline: datetime
    fresh_net_usd: float | None = None


def min_out(quote: Quote, slippage_bps: float) -> float:
    return quote.amount_out * (1 - slippage_bps / 10_000)


def emergency_slippage_bps(limits: RiskLimits) -> float:
    return min(limits.max_slippage_bps * EMERGENCY_SLIPPAGE_MULT, EMERGENCY_SLIPPAGE_CAP_BPS)


class PreTradeValidator:
    def __init__(self, limits: RiskLimits, calc: NetProfitCalculator | None = None):
        self.limits = limits
        self.calc = calc or NetProfitCalculator()

    def validate_entry(self, opp: Opportunity, size: float, quote: Quote, prices_usd: dict[str, float],
                       now: datetime) -> PreTradeResult:
        checks: list[CheckResult] = []
        age = (now - quote.quoted_at).total_seconds()
        checks.append(CheckResult(name="fresh_quote_age", passed=age <= self.limits.max_quote_age_seconds,
                                  detail=f"quote age {age:.0f}s", value=age, limit=self.limits.max_quote_age_seconds))
        checks.append(CheckResult(name="fresh_quote_size", passed=abs(quote.amount_in - size) < 1e-9,
                                  detail="quote is for the approved size"))
        fresh_net = None
        if opp.directional:
            # Directional: the fresh entry fill must not suffer more price impact than allowed.
            checks.append(CheckResult(name="fresh_price_impact",
                                      passed=quote.price_impact_bps <= self.limits.max_slippage_bps,
                                      detail=f"fresh price impact {quote.price_impact_bps:.1f} bps",
                                      value=quote.price_impact_bps, limit=self.limits.max_slippage_bps))
        else:
            fresh = self.calc.from_quote(quote, prices_usd)
            fresh_net = fresh.net_profit_usd
            checks.append(CheckResult(name="fresh_net_profit",
                                      passed=fresh.eligible and fresh.net_profit_usd >= self.limits.min_net_profit_usd,
                                      detail=f"fresh net ${fresh.net_profit_usd:+.4f}", value=fresh.net_profit_usd,
                                      limit=self.limits.min_net_profit_usd))
        return PreTradeResult(ok=all(c.passed for c in checks), checks=checks,
                              min_amount_out=min_out(quote, self.limits.max_slippage_bps),
                              deadline=now + timedelta(seconds=DEADLINE_SECONDS), fresh_net_usd=fresh_net)
