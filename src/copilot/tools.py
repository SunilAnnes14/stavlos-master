"""
The copilot's FIXED tool set. Read tools return data; proposal tools only create pending
actions. There is deliberately no tool that confirms, signs, submits, swaps, arms live mode
or changes trading mode (tests/test_v2_copilot.py asserts this).
"""
from __future__ import annotations

from typing import Any, Callable

from src.copilot.actions import ActionStore
from src.settings.schema import describe_limits
from src.yield_fallback.recommend import recommend_idle_usdc

SETTING_FIELDS = {
    "position_size_usdc": {"type": "number", "description": "USDC per trade (hard limits 1-100)"},
    "max_trades_per_hour": {"type": "integer", "description": "trade frequency cap (hard limits 1-60)"},
    "risk_appetite": {"type": "string", "enum": ["conservative", "balanced", "aggressive"]},
    "target_assets": {"type": "array", "items": {"type": "string"}, "description": "subset of the asset allowlist"},
    "stop_loss_pct": {"type": "number", "description": "stop-loss threshold % (hard limits 5-20)"},
    "exit_mode": {"type": "string", "enum": ["full", "partial"]},
    "partial_exit_fraction": {"type": "number", "description": "0.1-0.9"},
    "exit_asset": {"type": "string"},
}

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {"name": "get_positions", "description": "Open and recent positions with executable marks and unrealized P&L.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_pnl", "description": "Equity, P&L today, realized and unrealized P&L.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "list_opportunities", "description": "Latest scan: regime, candidates and their net-after-cost numbers.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "explain_trade", "description": "Explain a trade decision from its Trade Passport.",
     "input_schema": {"type": "object", "properties": {"trade_id": {"type": "string"}}, "required": ["trade_id"],
                      "additionalProperties": False}},
    {"name": "list_trades", "description": "Recent Trade Passports, optionally filtered by status.",
     "input_schema": {"type": "object", "properties": {"status": {"type": "string"}}, "additionalProperties": False}},
    {"name": "get_settings", "description": "Current settings, hard limits and risk presets.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_scorecard", "description": "Scorecard: net P&L, drawdown, win rate, rejections, counterfactuals.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "get_yield_fallback", "description": "Where idle USDC could earn risk-adjusted yield (recommendation only).",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "propose_settings_change", "description": "PROPOSE a settings change. It is validated against hard limits and "
     "only takes effect after the user confirms it.",
     "input_schema": {"type": "object", "properties": {"changes": {"type": "object", "properties": SETTING_FIELDS,
                                                                   "additionalProperties": False},
                                                       "reason": {"type": "string"}},
                      "required": ["changes"], "additionalProperties": False}},
    {"name": "propose_pause", "description": "PROPOSE pausing new trades (exits keep running). Needs user confirmation.",
     "input_schema": {"type": "object", "properties": {"reason": {"type": "string"}}, "additionalProperties": False}},
    {"name": "propose_resume", "description": "PROPOSE resuming trading. Needs user confirmation.",
     "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}},
    {"name": "propose_stop_loss", "description": "PROPOSE a new stop-loss % (5-20). Needs user confirmation.",
     "input_schema": {"type": "object", "properties": {"stop_loss_pct": {"type": "number"}}, "required": ["stop_loss_pct"],
                      "additionalProperties": False}},
]


class CopilotTools:
    def __init__(self, runtime, actions: ActionStore):
        self.rt, self.actions = runtime, actions

    @property
    def loop(self):
        return self.rt.loop

    def registry(self) -> dict[str, Callable[..., dict]]:
        return {"get_positions": self.get_positions, "get_pnl": self.get_pnl, "list_opportunities": self.list_opportunities,
                "explain_trade": self.explain_trade, "list_trades": self.list_trades, "get_settings": self.get_settings,
                "get_scorecard": self.get_scorecard, "get_yield_fallback": self.get_yield_fallback,
                "propose_settings_change": self.propose_settings_change, "propose_pause": self.propose_pause,
                "propose_resume": self.propose_resume, "propose_stop_loss": self.propose_stop_loss}

    def call(self, name: str, args: dict | None, actor: str) -> dict:
        fn = self.registry().get(name)
        if fn is None:
            return {"error": f"unknown tool {name!r}"}
        try:
            out = fn(**(args or {}), actor=actor) if name.startswith("propose_") else fn(**(args or {}))
        except TypeError as e:
            out = {"error": f"bad arguments: {e}"}
        self.actions.audit(actor, "tool_call", {"tool": name, "args": args, "ok": "error" not in out})
        return out

    # ── read tools ──
    def _view(self):
        return self.loop.portfolio.view(self.loop.clock.now())

    def get_positions(self) -> dict:
        v = self._view()
        return {"mode": v.mode, "positions": [{"position_id": p.position.position_id, "trade_id": p.position.trade_id,
                                               "asset": p.position.asset, "quantity": p.position.quantity,
                                               "status": p.position.status, "entry_cost_usdc": p.position.entry_cost_usdc,
                                               "mark_usdc": p.mark_usdc, "unrealized_pnl_usdc": p.unrealized_pnl_usdc,
                                               "loss_pct": p.loss_pct} for p in v.positions],
                "closed_positions": v.closed_positions}

    def get_pnl(self) -> dict:
        v = self._view()
        return {k: getattr(v, k) for k in ("mode", "equity_usdc", "cash_usdc", "pnl_today_usdc", "total_pnl_usdc",
                                            "realized_pnl_usdc", "unrealized_pnl_usdc", "valuation_warnings")}

    def list_opportunities(self) -> dict:
        r = self.loop.last_opportunity_report
        if r is None:
            return {"summary": "no scan yet"}
        return {"summary": r.summary, "regime": r.regime.regime.value, "regime_reasons": r.regime.reasons,
                "candidates": [{"opportunity_id": o.opportunity_id, "kind": o.kind, "route": o.route.label(),
                                "raw_edge_bps": round(o.costs.raw_edge_bps, 2), "net_profit_usd": round(o.costs.net_profit_usd, 4),
                                "eligible": o.costs.eligible} for o in r.candidates[:10]]}

    def explain_trade(self, trade_id: str) -> dict:
        p = self.loop.passports.get(str(trade_id).strip().upper())
        if p is None:
            return {"error": f"no passport {trade_id}"}
        c = p.opportunity.costs
        return {"trade_id": p.trade_id, "status": p.status, "kind": p.kind, "route": p.opportunity.route.label(),
                "decision_summary": p.decision_summary,
                "costs": {"raw_edge_bps": c.raw_edge_bps, "trading_fees_usd": c.trading_fees_usd,
                          "price_impact_usd": c.price_impact_usd, "gas_usd": c.gas_usd, "other_costs_usd": c.other_costs_usd,
                          "net_profit_usd": c.net_profit_usd, "reasons": c.reasons},
                "committee": p.committee.recommendation if p.committee else None,
                "committee_rationale": p.committee.rationale if p.committee else [],
                "bear_objections": next((r.output.objections for r in (p.committee.reports if p.committee else [])
                                         if r.role == "bear" and r.output), []),
                "risk_decision": p.risk_verdict.decision if p.risk_verdict else None,
                "risk_vetoes": p.risk_verdict.veto_reasons if p.risk_verdict else [],
                "outcome": p.outcome.model_dump(mode="json") if p.outcome else None,
                "counterfactual": p.counterfactual.model_dump(mode="json") if p.counterfactual else None,
                "evidence_hash": p.evidence_hash}

    def list_trades(self, status: str | None = None) -> dict:
        return {"trades": [{"trade_id": p.trade_id, "status": p.status, "kind": p.kind, "route": p.opportunity.route.label(),
                            "net_profit_usd": round(p.opportunity.costs.net_profit_usd, 4), "summary": p.decision_summary[:200]}
                           for p in self.loop.passports.list(status=status.upper() if status else None, limit=20)]}

    def get_settings(self) -> dict:
        s = self.loop.settings()
        return {"settings": s.model_dump(mode="json"), "effective_limits": s.limits().model_dump(),
                "switch": self.loop.kill.state().model_dump(), **describe_limits()}

    def get_scorecard(self) -> dict:
        return self.loop.scorecard().model_dump(mode="json")

    def get_yield_fallback(self) -> dict:
        return recommend_idle_usdc(self._view().cash_usdc).model_dump(mode="json")

    # ── proposal tools (never apply anything) ──
    def propose_settings_change(self, changes: dict, reason: str = "", actor: str = "copilot") -> dict:
        try:
            new = self.loop.settings_store.validate_changes(changes)
        except Exception as e:
            self.actions.audit(actor, "proposal_rejected", {"changes": changes, "error": str(e)})
            return {"error": f"rejected by hard limits/validation: {e}"}
        cur = self.loop.settings()
        diff = ", ".join(f"{k}: {getattr(cur, k)} → {getattr(new, k)}" for k in changes)
        a = self.actions.create("settings", {"changes": changes, "reason": reason}, f"Change settings: {diff}", actor)
        return {"pending_action": a.model_dump(mode="json"), "requires_confirmation": True}

    def propose_stop_loss(self, stop_loss_pct: float, actor: str = "copilot") -> dict:
        return self.propose_settings_change({"stop_loss_pct": stop_loss_pct}, "stop-loss change", actor)

    def propose_pause(self, reason: str = "user request via copilot", actor: str = "copilot") -> dict:
        a = self.actions.create("pause", {"reason": reason}, "Pause new trading (exits keep running)", actor)
        return {"pending_action": a.model_dump(mode="json"), "requires_confirmation": True}

    def propose_resume(self, actor: str = "copilot") -> dict:
        a = self.actions.create("resume", {}, "Resume trading", actor)
        return {"pending_action": a.model_dump(mode="json"), "requires_confirmation": True}
