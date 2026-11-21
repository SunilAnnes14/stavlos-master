# Advisor: phase0 / audit-review

**Asked:** 2026-11-21T17:53:36+00:00  
**Question:** Review this reuse plan and phase plan for a risk-first multi-agent DeFi trading system. What gaps, risks or ordering problems do you see?  
**Context files:** docs/audit.md  
**Model:** `claude-fable-5-2`  
**Status:** advisor unavailable (No ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in environment)

## Decision

**Advisor unavailable**: no Anthropic credentials in the build environment. Continuing on my own judgment (see `docs/decisions.md` D-004).

### Self-review substitute (NOT advisor output)
Gaps I checked the plan against myself:
1. *Clock and determinism*: replay must not use wall-clock time, or staleness checks become flaky. **Adopted:** injectable `Clock`.
2. *Double-counting fees*: if "final value" comes from a fee-inclusive quote, subtracting fees again understates profit. **Adopted:** gross/net decomposition (D-010).
3. *Ordering*: the Risk Guardian needs portfolio state (exposure, daily P&L) before P5 exists. **Adapted:** the Guardian takes a `RiskContext` value object; the portfolio fills it in later.
4. *Stop-loss on a DEX is not a resting order*: it needs a monitor loop and exit quotes net of fees. **Adopted** in P3.
5. *Prompt injection via token symbols*: symbols reach prompts. **Adopted:** strict symbol sanitization plus allowlists before anything reaches an LLM.
