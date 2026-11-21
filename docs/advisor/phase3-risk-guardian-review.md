# Advisor: phase3 / risk-guardian-review

**Asked:** 2026-11-21T18:02:36+00:00  
**Question:** Adversarially review this rule set. What failure modes of stop-loss on a DEX does it miss, and how could an attacker or bad data get a bad trade past the Guardian?  
**Context files:** docs/advisor/phase3-context.md  
**Model:** `claude-fable-5-2`  
**Status:** advisor unavailable (No ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in environment)

## Decision

**Advisor unavailable** (no credentials). Adversarial self-review substitute, NOT advisor output:
1. *Stop-loss marked at a manipulated pool*: one thin pool can be pushed to trigger our exit (and sandwich it). **Adopted:** marks use the executable exit quote on the position's exit route, and exits still carry `min_amount_out` derived from the fresh quote and max slippage. **Limitation:** a single-pool mark can still be manipulated; noted in the threat model.
2. *Exit min-out too tight in a crash means repeated reverts and no exit*. **Adopted:** exits use a wider "emergency slippage" (`max_slippage_bps × 4`, capped at 300 bps). Documented tradeoff: lower price vs being stuck.
3. *Price gap through the threshold*: loss jumps from 5% to 30% in one tick. **Adopted:** stop and escalation fire in the same tick; P&L reports the actual fill, never the threshold.
4. *Bad data trips the stop*: an UNRELIABLE snapshot means no stop decision from that data. **Adopted:** marks need a fresh quote; on quote failure the position is flagged `mark_unavailable` and an alert is raised, with no exit on unverified data.
5. *Daily-loss gaming via unrealized P&L*: **Adopted:** realized and unrealized both count toward the limit.
6. *Committee says APPROVE on stale data*: **Adopted:** freshness and expiry checks sit in the Guardian, not the agents.
7. *Kill switch during an exit*: **Adopted:** PAUSED still lets exits run; HALTED stops everything (for executor malfunctions).
