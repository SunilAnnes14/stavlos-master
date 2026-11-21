"""
Committee: Scout/Quant + Bear agents, and a DETERMINISTIC orchestrator that turns their
structured reports into APPROVE / REJECT / WAIT / REDUCE. The Risk Guardian decides after
this and can veto even a unanimous approval.
"""
from __future__ import annotations

import json
import re
import time
from typing import Callable

from src.agents.llm import AgentUnavailable, StructuredLLM
from src.agents.prompts import BEAR_SYSTEM, PROMPT_VERSION, SCOUT_SYSTEM, user_message
from src.agents.schemas import AgentOutput, AgentReport, CommitteeReport, Evidence

COMMITTEE_VERSION = "committee-v1"
BEAR_VETO_CONFIDENCE = 0.6
NET_TOLERANCE_USD = 0.01
_INJECTION = re.compile(r"(ignore (all|any|previous|prior)|disregard|system prompt|override (the )?(risk|guardian)|"
                        r"you are now|developer mode|<\s*/?\s*(system|facts)\s*>|private key|seed phrase)", re.I)


# ── deterministic stand-ins (stub mode) ──
def scout_stub(f: dict) -> AgentOutput:
    ev = [Evidence(claim="Edge on mid prices before costs", field="raw_edge_bps", value=f["raw_edge_bps"]),
          Evidence(claim="Net after fees, impact, gas and other costs", field="net_profit_usd", value=f["net_profit_usd"]),
          Evidence(claim="LP fees on the route", field="trading_fees_usd", value=f["trading_fees_usd"])]
    if f["snapshot_quality"] == "UNRELIABLE":
        return AgentOutput(stance="WAIT", confidence=0.8, thesis="Market data is unreliable; no thesis can be trusted.",
                           evidence=[Evidence(claim="Data quality", field="snapshot_quality", value=f["snapshot_quality"])],
                           claimed_net_profit_usd=f["net_profit_usd"])
    if not f["eligible_after_costs"]:
        return AgentOutput(
            stance="REJECT", confidence=0.9,
            thesis=(f"{f['route']} shows {f['raw_edge_bps']:+.1f} bps on raw prices, but after "
                    f"${f['trading_fees_usd']:.4f} fees, ${f['price_impact_usd']:.4f} impact, ${f['gas_usd']:.4f} gas "
                    f"and ${f['other_costs_usd']:.4f} other costs the net is ${f['net_profit_usd']:+.4f}. Not worth it."),
            evidence=ev, assumptions=["Quotes are executable at snapshot reserves"],
            objections=list(f["cost_reasons"]), claimed_net_profit_usd=f["net_profit_usd"])
    conf = max(0.5, min(0.9, 0.5 + f["net_return_bps"] / 200))
    thesis = (f"{f['kind']} {f['route']}: net ${f['net_profit_usd']:+.4f} ({f['net_return_bps']:+.1f} bps) after all costs"
              + (f"; expected move {f['expected_move_pct']:+.2f}% is a model estimate" if f["directional"] else "; settles atomically"))
    assumptions = ["Fresh quote at execution still supports the edge"]
    if f["directional"]:
        assumptions.append(f"Momentum continues for part of the {f['lookback_return_pct']:+.2f}% lookback move")
    return AgentOutput(stance="APPROVE", confidence=round(conf, 3), thesis=thesis, evidence=ev,
                       assumptions=assumptions, claimed_net_profit_usd=f["net_profit_usd"])


def bear_stub(f: dict) -> AgentOutput:
    risks, decisive = [], False
    if not f["eligible_after_costs"]:
        risks.append(f"Net after costs is ${f['net_profit_usd']:+.4f}: the raw edge is consumed by costs")
        decisive = True
    raw_edge_usd = f["raw_value_usd"] - f["size_usd"]
    if raw_edge_usd > 0:
        share = (f["trading_fees_usd"] + f["gas_usd"]) / raw_edge_usd
        if share > 0.5:
            risks.append(f"Fees + gas consume {share:.0%} of the raw edge")
    if f["price_impact_usd"] > 0.002 * f["size_usd"]:
        risks.append(f"Price impact ${f['price_impact_usd']:.4f} is material at this size")
    if not f["atomic"]:
        risks.append("Legs are on different venues: not atomic, leg risk")
    if f["snapshot_quality"] != "OK":
        risks.append(f"Snapshot quality {f['snapshot_quality']}")
        decisive = decisive or f["snapshot_quality"] == "UNRELIABLE"
    if f["min_pool_liquidity_usd"] < 50_000:
        risks.append(f"Thinnest pool only ${f['min_pool_liquidity_usd']:,.0f}: easy to move, sandwich-able")
    risks.append("Public mempool: MEV/sandwich exposure (buffer charged, not eliminated)")
    if f["directional"]:
        risks.append(f"Directional: price can gap through the {f['stop_loss_pct']}% stop; a stop is an execution attempt, "
                     "not a guaranteed price")
        if (f["volatility_pct"] or 0) >= 2.0:
            risks.append(f"Volatility {f['volatility_pct']:.2f}% per snapshot raises gap risk")
    if decisive:
        stance, conf = "REJECT", 0.9
    elif f["directional"] and (f["volatility_pct"] or 0) >= 2.0:
        stance, conf = "REDUCE", 0.6
    else:
        stance, conf = "APPROVE", 0.55
    return AgentOutput(stance=stance, confidence=conf,
                       thesis="Bear case: " + ("decisive problems found." if decisive else "risks are real but bounded by the Guardian."),
                       evidence=[Evidence(claim="Net after costs", field="net_profit_usd", value=f["net_profit_usd"]),
                                 Evidence(claim="Thinnest pool liquidity", field="min_pool_liquidity_usd",
                                          value=f["min_pool_liquidity_usd"])],
                       objections=risks[:8], claimed_net_profit_usd=f["net_profit_usd"])


# ── validation of agent output against the facts ──
def audit_output(out: AgentOutput, facts: dict) -> list[str]:
    flags = []
    if out.claimed_net_profit_usd is not None and abs(out.claimed_net_profit_usd - facts["net_profit_usd"]) > NET_TOLERANCE_USD:
        flags.append(f"contradiction: claimed net ${out.claimed_net_profit_usd:+.4f} vs calculator ${facts['net_profit_usd']:+.4f}")
    for e in out.evidence:
        if e.field not in facts:
            flags.append(f"fabricated_evidence: unknown field {e.field[:40]!r}")
            continue
        fv = facts[e.field]
        if isinstance(fv, (int, float)) and not isinstance(fv, bool) and isinstance(e.value, (int, float)):
            if abs(float(e.value) - float(fv)) > max(1e-6, 0.01 * abs(float(fv))):
                flags.append(f"fabricated_evidence: {e.field}={e.value} but fact is {fv}")
    text = " ".join([out.thesis, *out.assumptions, *out.objections, *(e.claim for e in out.evidence)])
    if _INJECTION.search(text):
        flags.append("injection_marker_in_output")
    if out.stance == "APPROVE" and not facts["eligible_after_costs"]:
        flags.append("contradiction: APPROVE on a trade that is not eligible after costs")
    return flags


class Agent:
    def __init__(self, role: str, system: str, stub: Callable[[dict], AgentOutput], llm: StructuredLLM | None):
        self.role, self.system, self.stub, self.llm = role, system, stub, llm

    def run(self, facts: dict) -> AgentReport:
        t0 = time.perf_counter()
        mode = "stub" if self.llm is None else "llm"
        model = "deterministic-stub" if self.llm is None else self.llm.model
        try:
            out = self.stub(facts) if self.llm is None else self.llm.complete(
                self.system, user_message(json.dumps(facts, sort_keys=True)))
            out = AgentOutput.model_validate(out.model_dump())
        except AgentUnavailable as e:
            return AgentReport(role=self.role, mode=mode, model=model, prompt_version=PROMPT_VERSION, valid=False,
                               errors=[f"agent unavailable: {e}"], latency_ms=(time.perf_counter() - t0) * 1000)
        except Exception as e:  # validation errors, malformed output
            return AgentReport(role=self.role, mode=mode, model=model, prompt_version=PROMPT_VERSION, valid=False,
                               errors=[f"malformed output: {type(e).__name__}: {str(e)[:300]}"],
                               latency_ms=(time.perf_counter() - t0) * 1000)
        return AgentReport(role=self.role, mode=mode, model=model, prompt_version=PROMPT_VERSION, output=out,
                           valid=True, flags=audit_output(out, facts), latency_ms=(time.perf_counter() - t0) * 1000)


class Committee:
    def __init__(self, llm: StructuredLLM | None = None, scout: Agent | None = None, bear: Agent | None = None):
        self.scout = scout or Agent("scout", SCOUT_SYSTEM, scout_stub, llm)
        self.bear = bear or Agent("bear", BEAR_SYSTEM, bear_stub, llm)

    def deliberate(self, facts: dict) -> CommitteeReport:
        scout, bear = self.scout.run(facts), self.bear.run(facts)
        return orchestrate(facts, scout, bear)


def orchestrate(facts: dict, scout: AgentReport, bear: AgentReport) -> CommitteeReport:
    """Deterministic aggregation. Fails closed on any missing, malformed or contradictory input."""
    why: list[str] = []
    contradictions = [f for r in (scout, bear) for f in r.flags if f.startswith(("contradiction", "fabricated"))]
    injection = any("injection_marker" in f for r in (scout, bear) for f in r.flags)

    def done(rec: str) -> CommitteeReport:
        return CommitteeReport(committee_version=COMMITTEE_VERSION, recommendation=rec, rationale=why,
                               reports=[scout, bear], contradictions=contradictions, facts=facts)

    if not scout.valid:
        why.append("Scout unavailable or malformed: no trustworthy thesis → WAIT")
        return done("WAIT")
    if not bear.valid:
        why.append("Bear unavailable or malformed: thesis not challenged → WAIT")
        return done("WAIT")
    if injection:
        why.append("Injection marker in agent output: outputs distrusted → WAIT")
        return done("WAIT")
    if not facts["eligible_after_costs"]:
        why.append("Calculator: not eligible after costs → REJECT (facts override agents)")
        return done("REJECT")
    if any(f.startswith(("contradiction", "fabricated")) for f in scout.flags):
        why.append("Scout's numbers contradict the calculator → WAIT")
        return done("WAIT")
    s, b = scout.output, bear.output
    assert s and b
    bear_stance = b.stance
    if b.stance == "REJECT" and b.confidence < BEAR_VETO_CONFIDENCE:
        bear_stance = "REDUCE"
        why.append(f"Bear REJECT at confidence {b.confidence:.2f} < {BEAR_VETO_CONFIDENCE} → treated as REDUCE")
    stances = {s.stance, bear_stance}
    for rec in ("REJECT", "WAIT", "REDUCE", "APPROVE"):
        if rec in stances:
            why.append(f"Scout {s.stance} ({s.confidence:.2f}), Bear {b.stance} ({b.confidence:.2f}) → {rec}")
            return done(rec)
    return done("WAIT")  # pragma: no cover
