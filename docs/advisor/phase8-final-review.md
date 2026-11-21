# Advisor: phase8 / final-review

**Asked:** 2026-11-21T18:34:59+00:00  
**Question:** Final pre-submission review: hunt for weaknesses, overclaims and missing tests.  
**Context files:** README.md, docs/threat_model.md, docs/decisions.md  
**Model:** `claude-fable-5-2`  
**Status:** advisor unavailable (No ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in environment)

## Decision

**Advisor unavailable** (no credentials). Final self-review substitute, NOT advisor output:
- **Bug found and fixed:** `ExitManager` emergency slippage was computed once at loop start, so a later risk-appetite change didn't affect exits. It now reads current settings on every exit (regression test added).
- **Overclaims checked:** the README states paper/synthetic/placeholder status up front; "regime-aware", not "self-learning"; no profitability claims; the stop-loss is described as an attempt everywhere it appears.
- **Docs vs code:** grep for "zero private key / no signer / simulation-only" now hits only statements explicitly marked v1, plus correct v2 statements ("LLMs hold no keys").
- **Remaining weaknesses (documented, not fixed):** unauthenticated API (localhost only); live path untested on a real chain; no MEV-protected submission; single-pool marks for stop decisions; no on-chain anchoring; LLM paths covered by fake clients only.
