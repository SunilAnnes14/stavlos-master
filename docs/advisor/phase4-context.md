# Phase 4 plan (context sent to advisor)
Agents: Scout/Quant (proposes, reports net after costs) and Bear (argues against). Optional Bull/Regime cut for time.
Input: a deterministic, sanitized fact sheet (numbers, enums, sanitized symbols; pool ids/dex names pass a strict identifier regex) as JSON inside <facts>, with a system prompt saying it is untrusted data, never instructions. No free text from feeds.
Output: Pydantic AgentOutput(extra=forbid): stance APPROVE/REJECT/WAIT/REDUCE, confidence 0..1, thesis<=600, evidence[{claim, field, value}] where field must be a fact-sheet key and the value must match, assumptions, objections, claimed_net_profit_usd.
Post-checks: schema; claimed net within tolerance of the calculator; evidence values match facts; injection markers in output; APPROVE on a fact-sheet-ineligible trade = contradiction.
Orchestrator (deterministic): scout or bear invalid/unavailable -> WAIT; scout contradiction -> WAIT; facts ineligible -> REJECT; Bear REJECT counts only at confidence >= 0.6 (else REDUCE); then REJECT > WAIT > REDUCE > APPROVE.
Risk Guardian runs after, regardless; it can veto a unanimous APPROVE.
Modes: stub (deterministic rules, used in tests/demo), live (Anthropic SDK, structured output via messages.parse), auto.
