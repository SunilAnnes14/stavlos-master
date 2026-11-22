# Demo Guide: Stavlos AI

> "Most trading bots tell you what they bought. Stavlos tells you why it didn't."

Everything below runs **offline, with no API keys, in PAPER mode**, on a deterministic replay of **synthetic** pools (DEX label `sim`). This is not real HSKSwap data.

## 0. Setup (one command)
```bash
pip install -r requirements.txt && python -m src.cli.demo --replay
```

## 1. Terminal demo (3 minutes)
`python -m src.cli.demo --replay` prints the whole story and ends with a self-check (exit code 1 if any beat fails):

| Step | What you see | Talking point |
|---|---|---|
| 1 Configure | size $20, 12 trades/h, balanced, HSK+WETH, stop 15%; a stop-loss of 50% is **refused** | The four track knobs have hard limits enforced in the model; no caller can bypass them |
| 2 Discover | tick 1: "0 eligible after all costs" | Finding nothing is a normal outcome |
| 3–4 Debate + reject | tick 2: triangular USDC→HSK→WETH→USDC is **+60 bps on raw prices** but **−$0.116 net** after fees ($0.13), impact, gas and the MEV buffer. Scout and Bear both REJECT; the Passport explains why | The cost waterfall is the product |
| 5 Execute (paper) | tick 4: TREND regime, momentum on HSK, committee APPROVE, Guardian APPROVE, paper entry with a verified fill | Every approval needs a fresh quote, min-out and deadline |
| 5b Guardian veto | tick 5: momentum fires again; committee says APPROVE; **Guardian rejects: one position per asset** | Deterministic code beats a unanimous committee |
| 6 Drop + exit | ticks 6–8: −10% WARN, then −16% STOP, then exit CONFIRMED, receipt and balances verified, position CLOSED at **−$3.23 (−16.1%)** | A stop-loss is an *execution attempt*; the loss is reported at the actual fill (16.1%, not the 15% threshold) |
| 6b Daily loss | tick 9: a genuinely profitable arb (+$0.16 net), committee APPROVE, **Guardian veto: daily-loss limit** | Risk rules hold even when it costs profit |
| 6c Bad data | tick 10: RPC outage, UNRELIABLE, no entries | Data quality gates trading |
| 7 Proof | Passport of T-00003 with entry/exit evidence, sha256, event chain **VERIFIED**; scorecard | Every execution has proof |

**Be upfront about the result:** the only trade *lost* money. That is deliberate: the demo shows the downside path working. The scorecard puts it next to **losses avoided ≈ $3.82** (rejected trades that would have lost) and **profit missed ≈ $0.28** (the vetoed arb). We report both.

## 2. Dashboard demo
```bash
python -m uvicorn src.api.main:app --port 8000      # terminal 1 (paper + replay by default)
cd frontend && npm install && npm run dev            # terminal 2
```
Open http://localhost:3000/trading:
1. Note the **PAPER MODE** badge and the truthful banner.
2. Press **NEXT TICK** step by step (or **RUN ALL**). Watch the Command Center decisions and Guardian events.
3. Click a decision → **Committee & Passports**: cost waterfall, Scout thesis vs Bear objections, every Guardian check ✓/✗, execution evidence, **VERIFY HASH + EVENT CHAIN**.
4. **Portfolio**: executable marks, trade history, scorecard, counterfactuals, idle-USDC yield fallback (v1 scorer, recommendation only).
5. **Copilot**: "why was T-00001 rejected?", "set stop loss to 10%" (creates a *pending* action; nothing changes until you click **CONFIRM**), "set stop loss to 50" (refused by hard limits).
6. **Kill switch**: PAUSE stops new entries (exits keep running); KILL (HALT) stops everything.
7. **RESET** restarts the replay (paper only). The v1 yield dashboard is still at http://localhost:3000/.

## 2b. Hosted static demo
The Vercel deployment replays a recording of this exact run (no backend, nothing executes). NEXT TICK / RUN ALL / RESET work; pause, halt and copilot confirmations are disabled; the copilot answers the recorded questions shown as chips. For the interactive version, run it locally as above.

## 3. What judges may probe (and honest answers)
- *Real HSKSwap?* No. The demo is synthetic. `HskSwapAdapter` exists, but every chain value is a placeholder you must fill from official docs; it refuses to run until then.
- *Real LLMs?* The demo uses deterministic stubs (printed as "stub mode"). With `ANTHROPIC_API_KEY` set, `--live-llm` and the API use `AGENT_MODEL` (default `claude-sonnet-5-5`). LLM code paths are tested with fake clients, not against the live API.
- *Can the LLM or copilot trade live?* No. There is no tool or endpoint for it; AST tests enforce the signer boundary; `mode` can only change via the operator CLI with an arming phrase and env vars.
- *Slippage 0 bps?* Paper fills at the fresh pre-trade quote; real slippage is not modelled.
- *Guaranteed stop?* No. It is an execution attempt; gaps are reported at the actual fill.
