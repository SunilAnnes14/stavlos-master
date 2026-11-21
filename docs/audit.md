# Phase 0 Audit: Stavlos v1 → Stavlos AI (v2)

Date: 2026-11-21. Branch: `hackathon/ai-trading`. Baseline tag: `v1-yield-optimizer`.

## 1. Repository state at import

- The folder was **not a git repository** (a GitHub-style zip download, `stavlos-master`). I ran `git init`, committed the untouched code as the baseline on `master`, tagged it `v1-yield-optimizer`, and branched. There is no git remote, so pushing and opening a PR need a remote first (see `docs/decisions.md` D-001).
- Python 3.11.9, Node 24, npm 12, `gh` 2.104 installed.
- **Tests:** 46 tests. They **did not collect** on a fresh install because `mcp>=1.2.0` was unpinned and resolved to `mcp` 2.x, which renamed `FastMCP`. I pinned `mcp>=1.2.0,<2` and all 46 pass (D-002).
- **CI** (`.github/workflows/python-package-conda.yml`) runs `conda env update --file environment.yml`, but `environment.yml` does not exist, so CI could never have passed. To be replaced with a pip workflow (D-003).
- Tests read the committed `data/yields.db` (1.9 MB SQLite DB holding real DeFiLlama snapshots). They pass offline.

## 2. What exists (v1)

| Module | What it does | Quality | Reuse in v2 |
|---|---|---|---|
| `src/ingestion` | DeFiLlama yields client, tenacity retries | Good | Unchanged; used only by the v1 yield pipeline and yield fallback |
| `src/normalizer` | Pydantic validation, TVL and stablecoin filter, dedup | Good | Pattern reused for snapshot validation (validate at the boundary, reject malformed data) |
| `src/storage` | SQLite manager (WAL, FKs, `:memory:` shared connection), repository | Good | `DatabaseManager` reused as the connection layer for a **separate** `data/trading.db` with its own schema |
| `src/scoring` | Deterministic 5-factor risk scorer with plain-English explanations | Good | Reused as-is by `src/yield_fallback` (idle-USDC recommendation). The "deterministic + explanation" style is the template for the Risk Guardian |
| `src/backtest` | Historical yield-rotation simulator with friction | OK | Not reused directly (it models lending APY, not swaps). Its metric helpers inspired the scorecard |
| `src/alerting` | Rule evaluator + Console/DB/Webhook dispatchers | Good | **Reused**: Emergency Guardian alerts go through `AlertEvent` + dispatchers |
| `src/lending` | Non-custodial USDC lending/CCTP plans: builds **unsigned** txs, verifies user-signed hashes on chain | Good | Reused patterns: calldata building with `eth_abi`, tx verification. Its tx-verification approach is the model for receipt checks |
| `src/agent` | Rule-based "chain optimizer" (not an LLM) | OK | Kept for v1. v2 committee agents live in `src/agents` |
| `src/mcp_server.py` | FastMCP server: yield analysis + plan preparation, no execution tool | Good | **Exists**: extended with read-only trading tools and *proposal-only* control tools |
| `src/api` | FastAPI: pools, backtest, agent, lending | Good | Extended with a `trading` router |
| `frontend/` | Next.js 14 single-page dashboard (neo-brutalist), wagmi-less viem wallet reads | Good | v1 page stays at `/`. A new `/trading` route adds Command Center, Committee & Passports, Portfolio and a Copilot panel in the same visual language |

## 3. Honest safety-posture note

The README says "zero signature requests and zero transaction broadcast mechanisms". That was **already only half true in v1**: the lending module prepares unsigned transactions that the *user* signs in their own wallet. The server never held a key, though. v2 adds a **gated live execution path with a server-side signer**. That is a real change in safety posture, and every document has to say so (rule 9).

## 4. What is missing for the track

| Track requirement | v1 status | v2 work |
|---|---|---|
| Monitor markets / on-chain data | Lending APYs only, daily resolution | DexAdapter, snapshots, staleness and outlier validation |
| Identify signals / arbitrage | None | Triangular, cross-pool and momentum scanners; net-profit calculator |
| Execute orders autonomously | None (user signs) | Paper executor (default); gated live executor |
| Strict risk controls / stop-loss | Scoring only | Deterministic Risk Guardian, Emergency Guardian, kill switch |
| Conversational interface | MCP tools for an external LLM | Copilot with fixed tools and a confirmation flow |
| Positions / live P&L | None | Portfolio with mark-to-market at executable exit quotes |
| Adjust size / frequency / risk / assets | None | Settings schema with hard limits, audited changes |
| HSKSwap integration | None; **no HSKSwap facts in the repo** | `HskSwapAdapter` with every chain value an explicit placeholder |

## 5. Gaps I cannot close honestly

- **No verified HSKSwap data.** Chain ID, RPC, router/factory addresses, router ABI and token addresses all have to be supplied by the operator. Until then the live adapter refuses to run (`NotConfiguredError`). The demo runs on a deterministic replay of *synthetic* pools.
- **No Anthropic API key in the build environment.** The Fable advisor checkpoints are logged as "advisor unavailable". The LLM agents and copilot run in stub mode in tests and demo. The live LLM code paths are written against the SDK but not exercised end to end here.
- **Live signing is untested against a real chain.** Pre-sign checks are unit-tested; broadcast is tested only against the simulated chain.

## 6. Reuse plan and phase plan

- **P1 Market data:** `src/blockchain` (models, AMM math, `DexAdapter`, Simulated/Replay/HskSwap adapters), `src/trading/snapshot.py` (validation, staleness, outliers, quality flag). Injectable clock for deterministic replay.
- **P2 Intelligence:** `src/trading/costs.py` (net-profit calculator with a fees / price-impact / gas / MEV-buffer breakdown), `scanners.py`, `regime.py` (versioned rule table), `engine.py` (opportunity reports).
- **P3 Risk:** `src/settings` (four knobs plus stop-loss, with hard bounds), `src/risk` (Guardian, kill switch, daily loss, exposure), `src/guardian` (Emergency Guardian with an idempotent exit state machine).
- **P4 Committee:** `src/agents` (Scout/Quant, Bear, deterministic orchestrator, stub + Anthropic LLM clients, injection defenses, numeric cross-checks against the calculator).
- **P5 Execution:** `src/execution` (paper executor; live executor with `TxGuard` pre-sign checks; signer boundary), `src/portfolio`.
- **P6 Evidence:** `src/passport` (hash-chained events + doc hash + verify), counterfactuals, scorecard, `src/yield_fallback` (reuses `RiskScorer`).
- **P7 Surfaces:** API router, copilot, MCP tools, `/trading` frontend route, truthful mode banner.
- **P8 Demo and docs:** `python -m src.cli.demo --replay`, threat model, demo guide, v1→v2 doc, README.
- **P9 Ship:** final test run and PR (or ready-to-paste commands if there is no remote).

**Storage decision:** trading state lives in `data/trading.db` (gitignored), separate from the v1 `yields.db`, so v1 data and tests are never touched.
