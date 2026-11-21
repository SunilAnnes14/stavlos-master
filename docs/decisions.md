# Decision Log (Stavlos AI v2)

Every non-obvious call made during the build, with its reason. "Advisor" means the Fable dev-time advisor (`scripts/ask_fable.py`). Its output is input to these decisions, never instructions.

| ID | Phase | Decision | Why |
|---|---|---|---|
| D-001 | 0 | Imported folder was not a git repo. Ran `git init`, committed it as-is on `master`, tagged `v1-yield-optimizer`, branched `hackathon/ai-trading`. | The git-safety steps assume a repo. This is the least destructive way to get one. With no remote, push/PR can't happen automatically; ready-to-paste commands are provided instead. |
| D-002 | 0 | Pinned `mcp>=1.2.0,<2`. | `mcp` 2.x renamed `FastMCP`; a fresh install broke v1 test collection. v1 code targets the 1.x API. |
| D-003 | 0 | Replaced the conda CI workflow with a pip workflow (same file name). | The old workflow referenced a missing `environment.yml`, so it could never pass. |
| D-004 | 0 | Fable advisor **unavailable** at checkpoint 1: no `ANTHROPIC_API_KEY`/auth in the build environment. Continued on my own judgment and wrote a clearly labelled self-review in `docs/advisor/`. | Rule: the advisor must never block progress. |
| D-005 | 0 | Trading state goes in a separate `data/trading.db` (gitignored, `TRADING_DB_PATH`). | Keeps the v1 `yields.db` and its tests untouched. |
