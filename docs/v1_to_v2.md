# What changed from v1 to v2

## v1: Cross-Chain Stablecoin Yield Optimizer (tag `v1-yield-optimizer`)
An analytics platform: ingest DeFiLlama stablecoin lending yields, normalize, store in SQLite, score with a deterministic 5-factor risk model, backtest yield rotation, alert on anomalies, and serve a FastAPI + Next.js dashboard. A lending/CCTP module and an MCP server prepared **unsigned** plans that the user signed in their own wallet. The server never held a key.

## v2: Stavlos AI, a risk-first, explainable multi-agent DEX trading agent (branch `hackathon/ai-trading`)
Built for the "AI Agent Trading" track (target DEX: HSKSwap on HSK Chain):
- **Market data:** `DexAdapter` (Simulated, Replay, HskSwap placeholders); validated snapshots with staleness, outlier and quality grading.
- **Intelligence:** net-profit calculator (fees, impact, gas, MEV buffer; no double counting), triangular, cross-pool and momentum scanners, versioned regime rules.
- **Committee:** Scout/Quant + Bear agents (stub or LLM) on a sanitized fact sheet; deterministic fail-closed orchestrator.
- **Risk:** deterministic Risk Guardian with a REDUCE loop, pre-trade fresh-quote validation, kill switch, settings with hard limits.
- **Emergency Guardian:** stop-loss monitoring at executable quotes, an idempotent exit state machine, escalation and pause.
- **Execution:** paper executor (default); gated live chain executor with TxGuard and an isolated signer.
- **Evidence:** Trade Passports for every candidate (hash + event chain + verify), counterfactuals, scorecard.
- **Surfaces:** trading API, copilot with a confirmation flow and audit log, MCP trading tools, a `/trading` dashboard, and the replay demo CLI.

## v1 modules reused, and how
| v1 module | v2 use |
|---|---|
| `storage.DatabaseManager` | connection layer for `data/trading.db` (same WAL/FK setup) |
| `alerting` (`AlertEvent`, dispatchers) | Emergency Guardian alerts; trigger enum extended |
| `scoring.RiskScorer` + `yields.db` | `yield_fallback`: best risk-adjusted home for idle USDC (recommendation only) |
| `normalizer` pattern | `SnapshotBuilder` is the same "validate at the boundary" idea |
| `lending` calldata + tx verification pattern | `calldata.py` and receipt/balance verification |
| `mcp_server.py` | extended with read-only trading tools + proposals |
| `api.main` | trading router mounted alongside v1 routes |
| frontend design system | `/trading` uses the same neo-brutalist components |

## Change in safety posture (read this)
| | v1 | v2 |
|---|---|---|
| Server-side key | none | **exists, live mode only**, read only by `src/execution/signer.py` |
| Who signs | the user's wallet | v1 lending: the user. v2 trading: paper (nobody) by default; live: operator hot wallet after arming |
| Autonomy | none (user approves each step) | autonomous **in paper mode**; live requires four gates and a per-trade cap |
| LLM authority | n/a | none over keys or limits; the deterministic Guardian has final veto |

The boundary is LLM-free: the signer is reachable only from the chain executor, which only the trading loop drives after the deterministic checks pass. AST tests enforce that agents, copilot, API, MCP and advisor code cannot import it.

## Running v1 features (unchanged)
```bash
python -m src.cli.ingest            # needs network (DeFiLlama)
python -m src.cli.score
python -m src.cli.backtest --days 180
python -m src.cli.alert --simulate
python -m uvicorn src.api.main:app --port 8000     # terminal 1
cd frontend && npm install && npm run dev           # terminal 2: v1 dashboard at http://localhost:3000/
git checkout v1-yield-optimizer     # the exact original code
```
Documented changes to v1 code: `mcp<2` pin (D-002), alert trigger enum extended (D-027), health `execution_capability` text and its test (D-045), in-memory SQLite `check_same_thread=False` (D-049), and disclaimer copy in the README, docs and dashboard.
