# Advisor: phase2 / net-profit-scanners

**Asked:** 2026-11-21T17:59:15+00:00  
**Question:** What edge cases am I missing in the net-profit calculator and arbitrage scanner (price impact, fee tiers, stale quotes, ordering, MEV/sandwich exposure)?  
**Context files:** docs/advisor/phase2-context.md  
**Model:** `claude-fable-5-2`  
**Status:** advisor unavailable (No ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in environment)

## Decision

**Advisor unavailable** (no credentials). Self-review substitute, NOT advisor output:
1. *Non-atomic triangular legs*: on a DEX router a multi-hop swap is one transaction, so it is atomic. Modelled as one route with one `min_amount_out` on the final token. **Adopted.**
2. *Cross-pool 2-hop routes need both pools in one router path.* If the router can't route through a specific pool (a V2 router picks pairs by factory), cross-pool arb across different DEXes is NOT atomic. **Adopted:** cross-pool candidates whose pools are on different `dex` values are flagged `non_atomic` and pay an extra leg-risk haircut.
3. *Sandwich exposure scales with size and slippage tolerance.* **Adopted:** an MEV buffer in bps is charged as an execution cost, and max slippage is enforced by the Guardian.
4. *Stale quote at execution*: **Adopted:** fresh re-quote immediately before execution; abort if net falls below the minimum.
5. *Fee tiers*: fee is per pool (`fee_bps`), so 5 bps and 30 bps pools coexist. **Adopted.**
6. *Optimal sizing*: arb profit is concave in size. **Rejected for now:** fixed size from settings, Guardian can REDUCE. Documented as a limitation.
