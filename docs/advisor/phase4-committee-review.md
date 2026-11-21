# Advisor: phase4 / committee-review

**Asked:** 2026-11-21T18:10:10+00:00  
**Question:** Review agent roles, output schemas and prompt-injection defenses. What would you change?  
**Context files:** docs/advisor/phase4-context.md  
**Model:** `claude-fable-5-2`  
**Status:** advisor unavailable (No ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in environment)

## Decision

**Advisor unavailable** (no credentials). Self-review substitute, NOT advisor output:
1. *Bear always says REJECT in live mode*, so the system never trades. **Adopted:** Bear REJECT needs confidence ≥ 0.6; otherwise it downgrades to REDUCE. The prompt asks for calibrated confidence.
2. *LLM restates numbers wrongly*: the narrative could mislead users even if the Guardian is right. **Adopted:** claimed numbers are cross-checked, mismatches are flagged in the Passport, and the UI shows calculator numbers, never LLM numbers.
3. *Injection via feed text*: **Adopted:** no free feed text reaches prompts; identifiers are regex-sanitized; facts are framed as data; output is scanned for injection markers.
4. *Copilot shares the agents' model*: chat text is user-controlled. **Adopted** (Phase 7): the copilot cannot call a confirm tool; confirmation is a separate deterministic step.
5. *Cost and latency*: at most 3 candidates per tick, 2 agents each. **Adopted.**
6. *Bull/Regime agents*: **Rejected for now** (time); the regime is already deterministic.
