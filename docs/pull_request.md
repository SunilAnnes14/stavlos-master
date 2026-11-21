# Stavlos AI v2: risk-first, explainable multi-agent DEX trading agent (paper-first)

**Base:** `master` (= tag `v1-yield-optimizer`) · **Head:** `hackathon/ai-trading` · **Do not merge without review.**

## Summary
Turns the v1 stablecoin yield optimizer into an autonomous, explainable trading agent for the "AI Agent Trading" track (target DEX: HSKSwap on HSK Chain). Each tick: validated market snapshot → regime rules → triangular / cross-pool / momentum scanners with full cost breakdowns → Scout/Quant vs Bear committee → **deterministic Risk Guardian** (final veto, REDUCE loop) → fresh-quote pre-trade checks → **paper execution by default** → Emergency Guardian stop-loss monitoring → a **Trade Passport** (sha256 + hash-chained events) for every candidate, including rejections.

## Highlights
- One-command offline demo: `pip install -r requirements.txt && python -m src.cli.demo --replay`. It rejects a +60 bps raw / −$0.12 net trade, opens a paper position, exits after a −16% drop with verified balances, shows Guardian vetoes of committee approvals, and verifies Passport hashes.
- `/trading` dashboard: Command Center, Committee & Passports, Portfolio, Copilot, PAPER/LIVE badge, kill switch.
- Copilot with a fixed tool set; changes are proposals that need explicit user confirmation and are audited.
- MCP server extended with read-only trading tools plus proposals.

## Safety posture change (important)
v1 had no server-side key. v2 adds a **gated live path** with an **LLM-free signer boundary**: `src/execution/signer.py`, imported only by the chain executor (AST-tested). Live requires the operator CLI arming phrase, `STAVLOS_LIVE_ARMED`, a `LIVE_MAX_TRADE_USDC` cap, and a fully configured HSKSwap adapter. `TxGuard` decodes calldata before signing. Paper is the default everywhere. All docs and UI were updated so none still claims "zero execution".

## Not included / honest status
- HSKSwap: **placeholders only**; no addresses, ABI or chain ID shipped. Live path untested on a real chain.
- Demo data is a synthetic replay; paper fills ignore real slippage.
- LLM agents and copilot run in stub mode without `ANTHROPIC_API_KEY`; LLM paths are tested with fake clients.
- Fable advisor checkpoints: unavailable (no credentials); self-reviews recorded in `docs/advisor/`.

## Changes to v1 code (all documented in `docs/decisions.md`)
`mcp<2` pin (fixes v1 test collection), CI workflow replaced (old one referenced a missing `environment.yml`), alert trigger enum extended, health `execution_capability` text and its test, in-memory SQLite `check_same_thread=False`, disclaimer copy. v1 CLIs and dashboard still work (regression tests added).

## Testing
- `python -m pytest -q` → **199 passed** (the 46 original v1 tests + 153 new).
- `python -m src.cli.demo --replay` → all 5 story beats ✓ (also runs in CI).
- `npm run build` (frontend) → passes type check; `/` and `/trading` smoke-tested against the API.

## Docs
`docs/audit.md`, `docs/architecture.md` §7, `docs/decisions.md`, `docs/threat_model.md`, `docs/demo_guide.md`, `docs/v1_to_v2.md`, `docs/advisor/`.

🤖 Generated with [Claude Code](https://claude.com/claude-code)
