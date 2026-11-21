"""
v2 trading API: status, ticks (replay), opportunities, passports, portfolio, scorecard,
yield fallback, kill switch and copilot.

There is NO endpoint that arms live mode, signs, or submits arbitrary transactions.
Settings changes from the copilot need a separate confirm call.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from src.copilot.service import CopilotService
from src.execution.paper import PaperExecutor
from src.runtime.service import get_runtime
from src.settings.schema import describe_limits
from src.yield_fallback.recommend import recommend_idle_usdc

router = APIRouter(tags=["trading-v2"])
_copilots: dict[int, CopilotService] = {}


def copilot() -> CopilotService:
    rt = get_runtime()
    key = id(rt.loop)
    if key not in _copilots:
        _copilots.clear()
        _copilots[key] = CopilotService(rt)
    return _copilots[key]


@router.get("/trading/status")
def status() -> dict[str, Any]:
    rt = get_runtime()
    s = rt.loop.settings()
    paper = isinstance(rt.loop.executor, PaperExecutor)
    return {
        "mode": "PAPER" if paper else "LIVE",
        "settings_mode": s.mode,
        "venue": rt.venue,
        "venue_is_real_chain": bool(rt.adapter.is_live),
        "llm_mode": rt.llm_mode,
        "switch": rt.loop.kill.state().model_dump(),
        "live_gate_problems": rt.live_gate_problems(),
        "replay": rt.replay_position(),
        "ticks": rt.ticks_done,
        "disclaimer": ("PAPER mode: simulated fills on synthetic replay data, no keys, nothing broadcast."
                       if paper else "LIVE mode: real funds, capped per trade. Stop-loss is an execution attempt."),
    }


@router.post("/trading/tick")
def tick() -> dict[str, Any]:
    rt = get_runtime()
    try:
        return rt.tick().model_dump(mode="json")
    except StopIteration as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/trading/reset")
def reset() -> dict[str, Any]:
    rt = get_runtime()
    try:
        rt.reset()
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    _copilots.clear()
    return {"ok": True}


@router.get("/trading/last-tick")
def last_tick() -> dict[str, Any] | None:
    r = get_runtime().last_report
    return r.model_dump(mode="json") if r else None


@router.get("/trading/opportunities")
def opportunities() -> dict[str, Any]:
    rep = get_runtime().loop.last_opportunity_report
    if rep is None:
        return {"summary": "no scan yet", "candidates": [], "screened": [], "regime": None}
    return {"summary": rep.summary, "regime": rep.regime.model_dump(mode="json"),
            "blocked_by_regime": rep.blocked_by_regime,
            "candidates": [o.model_dump(mode="json") for o in rep.candidates[:20]],
            "screened": [o.opportunity_id for o in rep.screened]}


@router.get("/trading/passports")
def passports(status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
    out = []
    for p in get_runtime().loop.passports.list(status=status.upper() if status else None, limit=min(limit, 500)):
        out.append({"trade_id": p.trade_id, "status": p.status, "kind": p.kind, "created_at": p.created_at,
                    "route": p.opportunity.route.label(), "size_usd": p.opportunity.costs.initial_value_usd,
                    "raw_edge_bps": p.opportunity.costs.raw_edge_bps, "net_profit_usd": p.opportunity.costs.net_profit_usd,
                    "committee": p.committee.recommendation if p.committee else None,
                    "risk": p.risk_verdict.decision if p.risk_verdict else None, "summary": p.decision_summary,
                    "realized_pnl_usdc": p.outcome.realized_pnl_usdc if p.outcome else None,
                    "counterfactual_pnl_usdc": p.counterfactual.would_have_pnl_usdc if p.counterfactual else None,
                    "evidence_hash": p.evidence_hash})
    return out


@router.get("/trading/passports/{trade_id}")
def passport(trade_id: str) -> dict[str, Any]:
    p = get_runtime().loop.passports.get(trade_id.upper())
    if p is None:
        raise HTTPException(status_code=404, detail="unknown trade id")
    return p.model_dump(mode="json")


@router.get("/trading/passports/{trade_id}/verify")
def verify(trade_id: str) -> dict[str, Any]:
    return get_runtime().loop.passports.verify(trade_id.upper()).model_dump()


@router.get("/trading/portfolio")
def portfolio() -> dict[str, Any]:
    rt = get_runtime()
    return rt.loop.portfolio.view(rt.loop.clock.now()).model_dump(mode="json")


@router.get("/trading/scorecard")
def scorecard() -> dict[str, Any]:
    return get_runtime().loop.scorecard().model_dump(mode="json")


@router.get("/trading/yield-fallback")
def yield_fallback() -> dict[str, Any]:
    rt = get_runtime()
    cash = rt.loop.portfolio.view(rt.loop.clock.now()).cash_usdc
    return recommend_idle_usdc(cash).model_dump(mode="json")


@router.get("/trading/settings")
def settings() -> dict[str, Any]:
    rt = get_runtime()
    s = rt.loop.settings()
    return {"settings": s.model_dump(mode="json"), "effective_limits": s.limits().model_dump(),
            "audit": rt.loop.settings_store.audit(20), **describe_limits()}


@router.get("/trading/alerts")
def alerts(limit: int = 50) -> list[dict[str, Any]]:
    return [a.model_dump(mode="json") for a in get_runtime().loop.alerts[-limit:]][::-1]


class SwitchBody(BaseModel):
    reason: str = Field(default="dashboard kill switch", max_length=200)


@router.post("/trading/control/{action}")
def control(action: str, body: SwitchBody | None = None) -> dict[str, Any]:
    """Direct user control from the dashboard (the user clicking IS the confirmation)."""
    rt = get_runtime()
    reason = (body.reason if body else "dashboard")
    ks = rt.loop.kill
    if action == "pause":
        st = ks.pause(reason, "dashboard-user")
    elif action == "halt":
        st = ks.halt(reason, "dashboard-user")
    elif action == "resume":
        st = ks.resume("dashboard-user", reason)
    else:
        raise HTTPException(status_code=400, detail="action must be pause | halt | resume")
    copilot().actions.audit("dashboard-user", f"switch_{action}", st.model_dump())
    return st.model_dump()


# ── copilot ──
class ChatBody(BaseModel):
    message: str = Field(max_length=2000)


@router.post("/copilot/chat")
def chat(body: ChatBody) -> dict[str, Any]:
    with get_runtime().lock:
        return copilot().chat(body.message).model_dump(mode="json")


@router.get("/copilot/pending")
def pending() -> list[dict[str, Any]]:
    return [a.model_dump(mode="json") for a in copilot().actions.pending()]


@router.post("/copilot/confirm/{action_id}")
def confirm(action_id: str) -> dict[str, Any]:
    try:
        with get_runtime().lock:
            return copilot().confirm(action_id, actor="dashboard-user").model_dump(mode="json")
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/copilot/cancel/{action_id}")
def cancel(action_id: str) -> dict[str, Any]:
    try:
        return copilot().cancel(action_id, actor="dashboard-user").model_dump(mode="json")
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.get("/copilot/audit")
def audit(limit: int = 100) -> list[dict[str, Any]]:
    return copilot().actions.audit_log(limit)
