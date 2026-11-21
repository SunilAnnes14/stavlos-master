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
| D-016 | 3 | Advisor unavailable at checkpoint 3; adversarial self-review recorded (`docs/advisor/phase3-*`). | No credentials. |
| D-017 | 3 | Risk-appetite presets: **balanced = demo defaults** (20 USDC max position, 3% daily loss, 3 concurrent, 50 bps slippage). Conservative and aggressive bracket it. Hard limits: position 1–100 USDC, 1–60 trades/hour, stop-loss 5–20%. | Brief's demo defaults; hard limits are enforced in the Pydantic model so no caller can bypass them. |
| D-018 | 3 | Warn is fixed at 10% (capped at the stop level); escalation is fixed at 20% (or the stop level if higher). | Matches the brief; keeps the knobs to the ones the track asks for. |
| D-019 | 3 | `mode` cannot change via `SettingsStore.update`; only the live-arming gate can set it. | The copilot or an LLM must never be able to flip to live. |
| D-020 | 3 | Kill switch has three states: PAUSED blocks new entries but **exits continue**; HALTED blocks everything. | A pause must never strand open risk. HALTED is for a malfunctioning executor. |
| D-021 | 3 | Guardian REDUCE: reducible checks (max position, balance, daily-loss budget, live cap, regime size, committee REDUCE) propose a smaller size, rounded **down**. Costs are recomputed and **all** checks re-run, max 3 iterations, minimum trade $1. | Brief: "REDUCE means recalculate size and re-run all checks". Rounding down guarantees the size fits the limit. |
| D-022 | 3 | Committee REDUCE caps size at 50%. The Guardian never upgrades a committee REJECT/WAIT. | Committee can only make things safer; the Guardian has final veto. |
| D-023 | 3 | Directional entries reserve daily-loss budget: size × stop-loss% must fit the remaining budget. | Stops the last trade of the day from blowing through the daily limit at stop-out. |
| D-024 | 3 | Exits use a wider emergency slippage (4× max slippage, capped at 300 bps). | A too-tight min-out in a crash means repeated reverts and a stuck position. Documented tradeoff. |
| D-025 | 3 | Duplicate exits are prevented by a **SQLite partial unique index** (one PENDING/SUBMITTED exit per position) plus write-ahead persistence before broadcast. A missing receipt is reconciled by balance, never blindly resubmitted. | Idempotency enforced by the store, not by code discipline. |
| D-026 | 3 | Paper gas is deducted from paper USDC after the swap's balance deltas are verified. | Keeps fill verification exact and P&L honest about gas. |
| D-027 | 3 | v1 `AlertTriggerType` enum extended with guardian triggers (backward compatible); guardian alerts reuse v1 `AlertEvent` and dispatchers. | Reuse rule. |
| D-028 | 4 | Advisor unavailable at checkpoint 4; self-review recorded. | No credentials. |
| D-029 | 4 | Committee = Scout/Quant + Bear only. Bull and Regime agents **cut** (the regime is already deterministic). | Brief: keep it lean; cut optional agents first. |
| D-030 | 4 | Agents see only a deterministic **fact sheet** (numbers, enums, sanitized identifiers). No free feed text ever reaches a prompt. | Primary prompt-injection defense: remove the channel instead of filtering it. |
| D-031 | 4 | Orchestrator fails closed: any missing, malformed or injection-flagged agent → WAIT; facts ineligible → REJECT (facts override agents); a Scout numeric contradiction → WAIT. Bear REJECT vetoes only at confidence ≥ 0.6, otherwise it counts as REDUCE. | "Every thesis faces a challenge"; avoids a permanently-rejecting LLM Bear. |
| D-032 | 4 | Live LLM calls use `client.beta.messages.parse(output_format=AgentOutput)` plus server-side refusal fallbacks, then re-validate with our own Pydantic model. Default `AGENT_MODEL=claude-sonnet-5-5` per the brief. | Structured output, validated twice; refusals and truncation are treated as an unavailable agent. |
| D-033 | 4 | `LLM_MODE=auto` (default) uses live LLMs only if `ANTHROPIC_API_KEY` is set; tests force stub behaviour by injecting fakes. | Demo and CI need no network or keys. |
| D-034 | 5 | Live path = `ChainExecutor`: live gate → gas ceiling → allowance (never auto-approved) → `TxGuard` decodes the exact calldata and checks router, chainId, value=0, amountIn, amountOutMin>0, recipient=own wallet, path and deadline window → sign → submit → bounded receipt wait → receipt **and** balance-delta verification. | Brief: min-output and deadline on every swap; calldata, recipient and amount checks before signing. |
| D-035 | 5 | The signer (`src/execution/signer.py`) is imported only by `chain.py`; static AST tests enforce that agents, copilot, API, MCP and advisor cannot import the signer, chain executor or live gate. | LLMs never touch keys; boundary enforced by tests, not convention. |
| D-036 | 5 | Live arming needs settings mode=live (set only via `arm_live` with the exact phrase), env `STAVLOS_LIVE_ARMED`, and a `LIVE_MAX_TRADE_USDC` cap ≤ the 100 USDC hard max, plus a fully configured live adapter. `eth-account` is an optional dependency. | Rule 3: live is a separate gated path. |
| D-037 | 5 | Added Guardian rule `one_position_per_asset`: no stacking directional positions in the same asset. | Found in the replay dry run: momentum re-fired on the next tick and would have doubled exposure. |
| D-038 | 5 | An entry whose receipt stays pending pauses trading (unknown state) instead of guessing. | Fail safe. |
| D-039 | 5 | Portfolio equity = cash + holdings at **executable exit value** (after fees, impact, gas). P&L today = equity − start-of-day equity, so realized and unrealized both count. | Honest marks; feeds the daily-loss check. |
| D-040 | 5 | The replay scenario is synthetic, generated by `scripts/make_replay_scenario.py`, with pools labelled DEX `sim`. Our paper fills do not move the recorded market. | Determinism; no false claims of real HSKSwap data. |
| D-041 | 6 | Passport tamper evidence = sha256 doc hash + a hash-chained event log whose last payload must equal the stored doc. Whole-DB rewrites are not detectable without external anchoring; **on-chain anchoring not implemented** (optional, cut). | Detects edits to a doc or an event; honest about the limit. |
| D-042 | 6 | Counterfactuals: atomic = calculator net at the decision snapshot; directional = mark-to-market at +45 s, no stop simulated (labelled). Both losses avoided **and** profit missed are reported. | Can't cherry-pick its own record. |
| D-043 | 6 | Scorecard computed only from stored passports, exit orders and an `equity_curve` table, with a no-guarantee disclaimer. | Rule 6. |
| D-044 | 6 | Yield fallback reuses the v1 `RiskScorer` and `yields.db` unchanged; recommendation only (`executable: false`), flagged as other-chain, possibly stale data. | Reuse; no fake venue on HSK Chain. |
