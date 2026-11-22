# Stavlos AI: risk-first, explainable multi-agent DeFi trading

**Every trade has a thesis. Every thesis faces a challenge. Every execution has proof.**
*Most trading bots tell you what they bought. Stavlos tells you why it didn't.*

Stavlos AI is an autonomous DEX trading agent built for the "AI Agent Trading" track (target DEX: HSKSwap on HSK Chain). Each tick it:
1. monitors pools through a validated snapshot layer;
2. finds triangular, cross-pool and momentum opportunities and costs them honestly (fees, price impact, gas, MEV buffer);
3. has a **Scout/Quant** agent argue for each trade and a **Bear** agent argue against it;
4. lets a **deterministic Risk Guardian** (not an LLM) veto or shrink the trade;
5. executes in **paper mode by default**;
6. has an **Emergency Guardian** watch every position for stop-loss;
7. writes a verifiable **Trade Passport** for every candidate, including the rejected ones.

A **copilot** chat shows positions and live P&L and adjusts position size, trade frequency, risk appetite and target assets. Every change goes through an explicit confirmation step.

> ⚠️ **Status, honestly:** the end-to-end system runs in **PAPER mode** on a deterministic replay of **synthetic** pools. The HSKSwap adapter is a set of **placeholders**: no HSKSwap address, ABI or chain ID ships with this repo. A gated live path exists but has **not** been exercised against a real chain. Nothing here guarantees profit; the demo's only trade loses money, on purpose.

---

## One-command demo (no network, no API keys)
```bash
pip install -r requirements.txt && python -m src.cli.demo --replay
```
The demo configures the four knobs, scans, and debates. It **rejects** a trade that is +60 bps on raw prices but −$0.12 after costs, opens a paper position, survives a price drop through the stop-loss with a verified exit, shows Guardian vetoes of committee approvals, and prints the Passport hash verification and the scorecard. It exits non-zero if any story beat fails. Walkthrough: [docs/demo_guide.md](docs/demo_guide.md).

## Hosted static demo (Vercel)
The public deployment is a **recording** of the real system: `scripts/export_static_demo.py` runs the API in-process on the paper-mode replay and saves every response after each tick to `frontend/public/demo/`. Built with `NEXT_PUBLIC_STATIC_DEMO=1`, the dashboard steps through those recordings with **no backend**. Controls and confirmations are disabled, and the copilot answers recorded questions only. Regenerate the recordings after changing trading logic: `python scripts/export_static_demo.py`.

## Dashboard (live, local)
```bash
python -m uvicorn src.api.main:app --port 8000          # backend (paper + replay by default)
cd frontend && npm install && npm run dev                # http://localhost:3000/trading
```
Screens: **Command Center** (tick, regime, decisions, Guardian events, alerts), **Committee & Passports** (cost waterfall, Scout vs Bear, every Guardian check, execution evidence, hash verify), **Portfolio** (executable marks, scorecard, counterfactuals, idle-USDC yield fallback), and a **Copilot** panel. Also a PAPER/LIVE badge and a kill switch (PAUSE = no new entries, exits continue; HALT = stop everything). The v1 yield dashboard is still at `/`.

## Safety model
| Rule | How it is enforced |
|---|---|
| Paper is the default | `TradingSettings.mode="paper"`; the API runtime builds `PaperExecutor` unless every live gate passes |
| Live is a separate, gated path | settings mode via `python -m src.cli.live_arm` + phrase, `STAVLOS_LIVE_ARMED`, `LIVE_MAX_TRADE_USDC` ≤ 100, fully configured HSKSwap adapter ([threat model](docs/threat_model.md)) |
| LLMs never touch keys | the key is read only by `src/execution/signer.py`, imported only by the chain executor; AST tests forbid agents, copilot, API, MCP and advisor from importing it |
| LLMs never override risk | the Risk Guardian is deterministic and runs after the committee; tested to veto a unanimous approval |
| External text is untrusted | agents see a sanitized numeric fact sheet; outputs are Pydantic-validated, cross-checked against the calculator and scanned for injection; fail closed |
| Every swap is protected | fresh quote, `min_amount_out`, deadline; live txs are decoded by `TxGuard` (router, chain, recipient, amount, path, deadline) before signing |
| Exits are idempotent | one active exit per position (DB unique index), write-ahead, bounded retries, reconcile by balance on receipt timeout, verify receipt **and** balances |
| Settings changes are confirmed | the copilot can only *propose*; you confirm with a button or `confirm <id>`; hard limits are in the model; everything is audited |
| Honest metrics | the scorecard shows losses, rejections, failures, losses avoided **and** profit missed |

A stop-loss is an **execution attempt at the next available price, not a guaranteed price**.

## What is simulated vs real
| Real (runs here) | Simulated / placeholder |
|---|---|
| Net-profit math, scanners, regime rules, Risk and Emergency Guardians, exit state machine | Market: synthetic replay pools (`data/replay/demo_scenario.json`) |
| Paper ledger, receipt/balance verification, Passports + hash chain, scorecard | Fills: paper, at the fresh quote (no real slippage or latency) |
| Committee orchestration; stub agents | LLM agents/copilot: real calls only with `ANTHROPIC_API_KEY` (tested with fakes only) |
| TxGuard, live gate, chain executor (tested on a simulated chain) | HSKSwap: **all chain values are placeholders** in `.env.example` |
| v1 yield data and scoring (DeFiLlama snapshot in `data/yields.db`) | Yield fallback is a recommendation only; no venue on HSK Chain |

## Configure (optional)
Copy `.env.example` to `.env`. For real LLM agents: `ANTHROPIC_API_KEY` (`AGENT_MODEL` defaults to `claude-sonnet-5-5`). For live trading, fill every `HSK_*` / `HSKSWAP_*` value **from official HSKSwap / HashKey Chain documentation**, set `HSKSWAP_ROUTER_ABI_PROFILE=uniswap_v2` *only* if you have verified the router matches, install `eth-account`, then follow the arming steps in [docs/threat_model.md](docs/threat_model.md).

## Architecture
```
src/blockchain   DexAdapter, CPMM math, Simulated / Replay / HskSwap adapters, calldata
src/trading      snapshots + validation, net-profit calculator, scanners, regime rules, engine
src/agents       fact sheet, Scout + Bear agents (stub / Anthropic), fail-closed orchestrator
src/settings     4 knobs + stop-loss with hard limits, audited store
src/risk         Risk Guardian, pre-trade validator, kill switch
src/guardian     Emergency Guardian, idempotent exit state machine
src/execution    paper executor, chain executor, TxGuard, live gate, signer boundary
src/portfolio    positions, paper ledger, mark-to-market, scorecard
src/passport     Trade Passports, hash/verify, counterfactuals
src/copilot      fixed tools, proposals, confirmation, audit
src/runtime      TradingLoop (one tick) + process runtime
src/advisor      dev-time Fable advisor (never used at runtime)
```
Details: [docs/architecture.md §7](docs/architecture.md). Decisions: [docs/decisions.md](docs/decisions.md). Audit: [docs/audit.md](docs/audit.md).

## Tests
```bash
python -m pytest -q        # 199 tests: the 46 original v1 tests + 153 v2 unit, integration, safety and failure-injection tests
```
Coverage: P&L/fee/impact math, a raw-profitable/net-negative fixture, every Guardian limit and the REDUCE loop, stop-loss thresholds, gaps, partial fills, failed sells, retry bounds, duplicate exits, receipt timeouts, pause/halt, malformed/contradictory/unavailable agents, prompt injection, TxGuard tampering, the live gate, static signer-boundary checks, full replay lifecycle, passport tamper detection, copilot confirmation and audit, and v1 CLI regression.

---

## What changed from v1 to v2
**v1** (tag `v1-yield-optimizer`) was a stablecoin yield analytics platform: DeFiLlama ingestion, a 5-factor risk scorer, a backtester, alerting, a FastAPI + Next.js dashboard, and an MCP server that prepared **unsigned** lending/CCTP plans for the user's own wallet. It had no server-side key.

**v2** adds the trading agent described above. It **reuses** v1 storage (`DatabaseManager`), alerting (`AlertEvent` + dispatchers), the `RiskScorer` (idle-USDC yield fallback), the MCP server and API (extended) and the dashboard design system.

**Safety posture change:** v1 claimed zero signing capability. v2 contains a **gated, paper-first execution path with an LLM-free signer boundary**. A server-side key is used only in armed live mode, only by `src/execution/signer.py`, and only after deterministic checks and TxGuard. v1 lending flows still require your own wallet signature.

**Running v1 features:** `python -m src.cli.ingest | score | backtest | alert` work as before, and the v1 dashboard is at `/`. To get the exact original code: `git checkout v1-yield-optimizer`. Full details: [docs/v1_to_v2.md](docs/v1_to_v2.md).

## Honest limitations
- No real HSKSwap integration yet (placeholders); live path untested on a real chain.
- Synthetic replay data; paper fills ignore real slippage and latency; our trades don't move the replayed market.
- Constant-product (Uniswap-V2-style) math only; no concentrated liquidity; fixed trade size (no optimal sizing).
- Momentum is a simple, long-only heuristic. "Regime-aware" means a fixed rule table, not learning.
- No private mempool / MEV protection beyond buffers and min-out; MEV costs are estimates.
- API has no authentication: localhost only.
- Passport tamper evidence is local; no on-chain anchoring.
- Fable advisor checkpoints ran without credentials ("advisor unavailable"); self-reviews are recorded in `docs/advisor/`.
