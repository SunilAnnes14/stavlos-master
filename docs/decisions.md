# Decision Log (Stavlos AI v2)

Every non-obvious call made during the build, with its reason. "Advisor" means the Fable dev-time advisor (`scripts/ask_fable.py`). Its output is input to these decisions, never instructions.

| ID | Phase | Decision | Why |
|---|---|---|---|
| D-001 | 0 | Imported folder was not a git repo. Ran `git init`, committed it as-is on `master`, tagged `v1-yield-optimizer`, branched `hackathon/ai-trading`. | The git-safety steps assume a repo. This is the least destructive way to get one. With no remote, push/PR can't happen automatically; ready-to-paste commands are provided instead. |
| D-002 | 0 | Pinned `mcp>=1.2.0,<2`. | `mcp` 2.x renamed `FastMCP`; a fresh install broke v1 test collection. v1 code targets the 1.x API. |
| D-003 | 0 | Replaced the conda CI workflow with a pip workflow (same file name). | The old workflow referenced a missing `environment.yml`, so it could never pass. |
| D-004 | 0 | Fable advisor **unavailable** at checkpoint 1: no `ANTHROPIC_API_KEY`/auth in the build environment. Continued on my own judgment and wrote a clearly labelled self-review in `docs/advisor/`. | Rule: the advisor must never block progress. |
| D-005 | 0 | Trading state goes in a separate `data/trading.db` (gitignored, `TRADING_DB_PATH`). | Keeps the v1 `yields.db` and its tests untouched. |
| D-006 | 1 | `DexAdapter.get_pools()` returns **raw dicts**; `SnapshotBuilder` is the only validation boundary. | Mirrors v1 ingestion→normalizer. Keeps malformed or untrusted feed data from reaching strategy code. |
| D-007 | 1 | Injectable `Clock`; replay sets the clock from tick timestamps. | Deterministic staleness checks in tests and the demo. |
| D-008 | 1 | HskSwap adapter: every chain value comes from env, nothing defaulted. The router ABI is an opt-in *profile* (`uniswap_v2` is the only one), and Stavlos does not claim HSKSwap uses it. | Rule 2: never invent HSKSwap facts. |
| D-009 | 1 | Cross-pool outlier detection needs ≥3 same-pair pools; with two, the disagreement *is* the arbitrage signal and we can't tell which pool is wrong. | Avoids flagging every genuine arb as an outlier. |
| D-010 | 2 | `FinalExpectedValue` = value after price impact but **before LP fees**; fees are then subtracted once. Net equals executable output − initial − gas − other. | The prompt's formula would double-count fees if final value came from a fee-inclusive quote. Tested as an identity. |
| D-011 | 2 | Other execution costs = MEV/sandwich buffer (5 bps per leg) plus a 25 bps leg-risk haircut on non-atomic (multi-DEX) routes. | Conservative; ordering risk is real on public mempools. |
| D-012 | 2 | Committee screening uses **raw** edge (≥10 bps), so trades that look attractive but lose after costs still get a Passport and a visible rejection. Max 3 per tick. | Pitch: "tells you why it didn't." Bounds LLM cost. |
| D-013 | 2 | Momentum is long-only spot, expected move = 0.5 × lookback return, capped at 5%, labelled a model estimate. | No shorting on spot DEX; honest about directional risk. |
| D-014 | 2 | Fixed trade size from settings (no optimal-size search). | Time; the Guardian can REDUCE. Listed as a limitation. |
| D-015 | 2 | Advisor unavailable at checkpoint 2; self-review recorded. | No credentials. |
