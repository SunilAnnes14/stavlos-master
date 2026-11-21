"""
Risk Guardian: DETERMINISTIC final authority on every new entry. Not an LLM.

It can REJECT, or REDUCE size (recompute costs at the smaller size, then re-run EVERY
check). It can never approve something the committee rejected, and no committee output
can override one of its vetoes.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Callable, Literal

from pydantic import BaseModel, Field

from src.settings.schema import TradingSettings
from src.trading.costs import NetProfitCalculator
from src.trading.models import CostBreakdown, Opportunity
from src.trading.regime import RegimeState
from src.trading.snapshot import DataQuality, MarketSnapshot

POLICY_VERSION = "risk-guardian-v1"
MIN_TRADE_USDC = 1.0
MAX_REDUCE_ITERATIONS = 3
# Checks whose failure can be fixed by trading smaller. Everything else is a hard veto.
REDUCIBLE = {"max_position", "balance", "daily_loss_budget", "live_trade_cap", "regime_size", "committee_reduce"}


class CheckResult(BaseModel):
    name: str
    passed: bool
    detail: str
    value: float | None = None
    limit: float | None = None
    suggested_size: float | None = None


class RiskVerdict(BaseModel):
    decision: Literal["APPROVE", "REDUCE", "REJECT"]
    requested_size: float
    approved_size: float
    checks: list[CheckResult]
    veto_reasons: list[str] = Field(default_factory=list)
    iterations: int = 1
    costs_at_approved_size: CostBreakdown | None = None
    policy_version: str = POLICY_VERSION

    @property
    def approved(self) -> bool:
        return self.decision in ("APPROVE", "REDUCE")


class AllowLists(BaseModel):
    tokens: set[str]
    dexes: set[str]
    pools: set[str] | None = None   # None = any pool seen in a validated snapshot


class RiskContext(BaseModel):
    now: datetime
    mode: Literal["paper", "live"] = "paper"
    switch_status: str = "RUNNING"
    equity_usdc: float
    start_of_day_equity_usdc: float
    pnl_today_usdc: float                    # realized + unrealized since start of day
    open_positions: int
    open_assets: list[str] = Field(default_factory=list)   # assets with an active directional position
    trades_last_hour: int
    balance_token_in: float
    allowance_token_in: float | None = None  # None in paper mode (no approvals needed)
    gas_price_gwei: float | None = None
    max_gas_price_gwei: float | None = None
    live_max_trade_usdc: float | None = None
    regime: RegimeState


Recompute = Callable[[Opportunity, float], CostBreakdown]


class RiskGuardian:
    def __init__(self, settings: TradingSettings, allow: AllowLists, calc: NetProfitCalculator | None = None,
                 base_token: str = "USDC"):
        self.settings = settings
        self.limits = settings.limits()
        self.allow = allow
        self.calc = calc or NetProfitCalculator()
        self.base = base_token

    # ── cost recomputation at a new size ──
    def recompute(self, opp: Opportunity, snap: MarketSnapshot, size: float) -> CostBreakdown:
        if opp.directional:
            return self.calc.directional(snap, opp.route, size, opp.signal.get("expected_move_pct", 0.0) / 100)
        return self.calc.atomic(snap, opp.route, size, atomic=opp.atomic)

    def evaluate(self, opp: Opportunity, snap: MarketSnapshot, ctx: RiskContext,
                 committee_recommendation: str = "APPROVE") -> RiskVerdict:
        requested = opp.amount_in
        size = requested
        if committee_recommendation in ("REJECT", "WAIT"):
            checks = [CheckResult(name="committee", passed=False,
                                  detail=f"committee recommended {committee_recommendation}; Guardian never upgrades a rejection")]
            return RiskVerdict(decision="REJECT", requested_size=requested, approved_size=0.0, checks=checks,
                               veto_reasons=[checks[0].detail])
        committee_cap = requested * 0.5 if committee_recommendation == "REDUCE" else None

        checks: list[CheckResult] = []
        for it in range(1, MAX_REDUCE_ITERATIONS + 1):
            costs = self.recompute(opp, snap, size) if size != requested else opp.costs
            checks = self._run_checks(opp, snap, ctx, size, costs, committee_cap)
            hard = [c for c in checks if not c.passed and c.name not in REDUCIBLE]
            if hard:
                return self._reject(requested, checks, it)
            soft = [c for c in checks if not c.passed]
            if not soft:
                decision = "APPROVE" if size == requested else "REDUCE"
                return RiskVerdict(decision=decision, requested_size=requested, approved_size=size, checks=checks,
                                   iterations=it, costs_at_approved_size=costs)
            new_size = min(c.suggested_size for c in soft if c.suggested_size is not None)
            new_size = math.floor(new_size * 1e6) / 1e6  # round DOWN so the reduced size fits the limit
            if new_size < MIN_TRADE_USDC:
                checks.append(CheckResult(name="min_trade_size", passed=False,
                                          detail=f"reduced size ${new_size:.2f} below minimum ${MIN_TRADE_USDC:.2f}",
                                          value=new_size, limit=MIN_TRADE_USDC))
                return self._reject(requested, checks, it)
            size = new_size
        checks.append(CheckResult(name="reduce_convergence", passed=False, detail="size reduction did not converge"))
        return self._reject(requested, checks, MAX_REDUCE_ITERATIONS)

    @staticmethod
    def _reject(requested: float, checks: list[CheckResult], it: int) -> RiskVerdict:
        return RiskVerdict(decision="REJECT", requested_size=requested, approved_size=0.0, checks=checks,
                           veto_reasons=[f"{c.name}: {c.detail}" for c in checks if not c.passed], iterations=it)

    def _run_checks(self, opp, snap, ctx, size, costs: CostBreakdown, committee_cap) -> list[CheckResult]:
        L, S = self.limits, self.settings
        out: list[CheckResult] = []

        def add(name, ok, detail, value=None, limit=None, suggest=None):
            out.append(CheckResult(name=name, passed=bool(ok), detail=detail, value=value, limit=limit,
                                   suggested_size=None if ok else suggest))

        add("kill_switch", ctx.switch_status == "RUNNING", f"trading switch is {ctx.switch_status}")
        pol = ctx.regime.policy
        add("regime_pause", not pol.pause_new_entries, f"regime {ctx.regime.regime.value} ({ctx.regime.rules_version})")
        add("regime_strategy", opp.kind in pol.allowed_strategies,
            f"strategy {opp.kind} {'allowed' if opp.kind in pol.allowed_strategies else 'not allowed'} in {ctx.regime.regime.value}")
        regime_size = S.effective_position_usdc() * pol.size_multiplier
        add("regime_size", size <= regime_size + 1e-9, f"regime size multiplier {pol.size_multiplier}",
            size, regime_size, regime_size)
        add("data_quality", snap.quality != DataQuality.UNRELIABLE, f"snapshot quality {snap.quality.value}")
        age = (ctx.now - snap.taken_at).total_seconds()
        add("quote_freshness", age <= L.max_quote_age_seconds, f"snapshot age {age:.0f}s", age, L.max_quote_age_seconds)
        add("not_expired", ctx.now <= opp.expires_at, f"opportunity expires {opp.expires_at.isoformat()}")

        tokens = {opp.route.token_in} | {h.token_out for h in opp.route.hops}
        allowed_tokens = (self.allow.tokens & (set(S.target_assets) | {self.base}))
        bad = sorted(tokens - allowed_tokens)
        add("token_allowlist", not bad, f"tokens outside allowlist/targets: {bad}" if bad else "all tokens allowlisted")
        pmap = {p.pool.pool_id: p for p in snap.pools}
        pools = [pmap.get(h.pool_id) for h in opp.route.hops]
        missing = [h.pool_id for h, p in zip(opp.route.hops, pools) if p is None]
        pool_bad = missing + [p.pool.pool_id for p in pools if p and self.allow.pools is not None and p.pool.pool_id not in self.allow.pools]
        add("pool_allowlist", not pool_bad, f"pools not allowlisted/unknown: {pool_bad}" if pool_bad else "pools allowlisted")
        dex_bad = sorted({p.pool.dex for p in pools if p and p.pool.dex not in self.allow.dexes})
        add("dex_router_allowlist", not dex_bad, f"DEX/router not allowlisted: {dex_bad}" if dex_bad else "DEX allowlisted")
        untradeable = [p.pool.pool_id for p in pools if p and not p.tradeable]
        add("pool_tradeable", not untradeable, f"pools flagged stale/illiquid/outlier: {untradeable}" if untradeable else "pools clean")
        min_liq = min((p.liquidity_usd for p in pools if p), default=0.0)
        add("min_liquidity", min_liq >= L.min_liquidity_usd, f"thinnest pool ${min_liq:,.0f}", min_liq, L.min_liquidity_usd)

        add("net_profit", costs.eligible and costs.net_profit_usd >= L.min_net_profit_usd,
            f"net ${costs.net_profit_usd:+.4f} ({costs.net_return_bps:+.1f} bps) after all costs",
            costs.net_profit_usd, L.min_net_profit_usd)
        impact_bps = costs.price_impact_usd / costs.initial_value_usd * 10_000 if costs.initial_value_usd else 0.0
        add("max_slippage", impact_bps <= L.max_slippage_bps, f"price impact {impact_bps:.1f} bps",
            impact_bps, L.max_slippage_bps)

        cap = min(L.max_position_usdc, S.position_size_usdc)
        add("max_position", size <= cap + 1e-9, f"size ${size:.2f}", size, cap, cap)
        if opp.directional:
            add("max_concurrent", ctx.open_positions < L.max_concurrent_positions,
                f"{ctx.open_positions} open positions", ctx.open_positions, L.max_concurrent_positions)
            dup = opp.target_asset in ctx.open_assets
            add("one_position_per_asset", not dup,
                f"already holding an open {opp.target_asset} position (no stacking)" if dup else "no existing position in asset")

        max_loss = ctx.start_of_day_equity_usdc * L.max_daily_loss_pct / 100
        add("daily_loss_limit", ctx.pnl_today_usdc > -max_loss, f"P&L today ${ctx.pnl_today_usdc:+.2f}",
            ctx.pnl_today_usdc, -max_loss)
        if opp.directional:
            budget = max(0.0, max_loss + ctx.pnl_today_usdc)
            worst = size * S.stop_loss_pct / 100
            add("daily_loss_budget", worst <= budget + 1e-9,
                f"worst case at stop ${worst:.2f} vs remaining loss budget ${budget:.2f}",
                worst, budget, budget / (S.stop_loss_pct / 100))

        add("balance", ctx.balance_token_in >= size - 1e-9, f"{opp.route.token_in} balance {ctx.balance_token_in:.4f}",
            ctx.balance_token_in, size, ctx.balance_token_in)
        if ctx.mode == "live":
            allowance_ok = ctx.allowance_token_in is not None and ctx.allowance_token_in >= size
            add("allowance", allowance_ok, f"router allowance {ctx.allowance_token_in} (approvals are never automatic)",
                ctx.allowance_token_in, size)
            gas_ok = ctx.gas_price_gwei is not None and ctx.max_gas_price_gwei is not None and ctx.gas_price_gwei <= ctx.max_gas_price_gwei
            add("gas_price", gas_ok, f"gas {ctx.gas_price_gwei} gwei", ctx.gas_price_gwei, ctx.max_gas_price_gwei)
            lcap = ctx.live_max_trade_usdc or 0.0
            add("live_trade_cap", size <= lcap, f"live per-trade cap ${lcap:.2f}", size, lcap, lcap)
        add("trade_frequency", ctx.trades_last_hour < S.max_trades_per_hour,
            f"{ctx.trades_last_hour} trades in the last hour", ctx.trades_last_hour, S.max_trades_per_hour)
        if committee_cap is not None:
            add("committee_reduce", size <= committee_cap + 1e-9, "committee recommended REDUCE (50%)",
                size, committee_cap, committee_cap)
        return out
