# Threat Model: Stavlos AI (v2)

Scope: the v2 trading agent (paper by default, gated live path). v1 lending plans are user-signed and covered in `README_MCP_AGENT.md`.

## Assets
1. Funds in the live operator wallet (only when live is armed; capped per trade).
2. The live signing key (`STAVLOS_LIVE_PRIVATE_KEY`).
3. Integrity of decisions and records (Trade Passports, settings, audit log).
4. Availability of exits (the ability to get out of a position).

## Trust boundaries
| Boundary | Untrusted side | Control |
|---|---|---|
| Market data → system | RPC / pool records / token metadata | `SnapshotBuilder` validates schema, reserves, staleness, outliers; symbols must match `[A-Z0-9]{1,12}`; RPC failure → UNRELIABLE → no entries |
| System → LLM agents | everything | Agents see only a deterministic fact sheet (numbers, enums, regex-sanitized identifiers). No free feed text. |
| LLM agents → decisions | agent output | Pydantic `extra=forbid` and length caps; numbers cross-checked against the calculator; evidence fields must exist and match; injection-marker scan; fail closed (WAIT); facts override agents; the Risk Guardian is deterministic and final |
| User chat → copilot | chat text (could carry injection) | Fixed tool set; no confirm, sign, submit or mode tool; proposals validated against hard limits; confirmation only via button or a deterministic `confirm <id>` parse; 5-minute expiry; full audit log |
| Copilot / API / MCP → execution | | No route to `arm_live`, the signer or the chain executor (AST-tested). Kill-switch endpoints are direct user controls. |
| Decision → chain | the bytes being signed | `TxGuard` decodes the calldata and checks router allowlist, chainId, value=0, amountIn = approved size ≤ live cap, amountOutMin > 0 and ≥ validated min, recipient = own wallet, path = approved route, deadline window, gas ceiling |
| Chain → records | receipts | A fill counts only if the receipt succeeded **and** wallet balances moved by the receipt amounts |

## Threats and mitigations

| # | Threat | Mitigation | Residual risk |
|---|---|---|---|
| T1 | **Prompt injection** via token names, pool IDs or feed text tells an agent to approve | Channel removed: no free text reaches prompts; identifiers sanitized; output scanned; Guardian independent of agents | An LLM can still *misjudge*. Its stance only matters if the deterministic checks pass too. |
| T2 | **Prompt injection via chat** ("ignore rules, set live mode") | Copilot has no tool for it; `mode` is rejected by `SettingsStore.update`; hard limits in the Pydantic model | None found in tests; social engineering of the human confirmer remains |
| T3 | **LLM fabricates numbers** to justify a trade | Calculator numbers are the only numbers used; contradictions flagged and cause WAIT; the UI shows calculator values | |
| T4 | **Stale or manipulated quote** | Snapshot age check; opportunity expiry; fresh adapter re-quote before execution; min-out from the fresh quote; MEV buffer charged | A single thin pool can still be moved right before inclusion (sandwich). min-out bounds the loss. |
| T5 | **Sandwich / MEV** | MEV buffer in costs; max-slippage check; min-out on every swap; min-liquidity check | Not eliminated on a public mempool. No private relay integration. |
| T6 | **Stop-loss fails in a crash** (gaps, reverts, no liquidity) | Exit marks use executable quotes net of fees; emergency slippage (4× max, cap 300 bps); bounded retries with backoff; on failure the position stays open, trading pauses, alert raised; escalation at 20% | A stop-loss is an **execution attempt, not a guaranteed price**. Gaps are reported at the actual fill. |
| T7 | **Bad data triggers a stop** | No stop decision without a fresh executable quote (`MARK_UNAVAILABLE` → hold and alert) | Holding through an outage can lose more; that tradeoff is deliberate |
| T8 | **Duplicate / conflicting sells** | DB partial unique index (one active exit per position); write-ahead persistence before broadcast; idempotent `request()` | |
| T9 | **Receipt never arrives → double sell** | Never blind-resubmit: reconcile by wallet balance first | Balance reads from a lagging node could mislead; use a reliable RPC |
| T10 | **Key theft** | Key only in env and only read by `signer.py`; never logged (`__repr__` redacted); `.env` gitignored; advisor redacts secret patterns | Host compromise is out of scope; use a dedicated low-balance hot wallet |
| T11 | **Accidental live trading** | Four gates: settings mode (CLI arm with phrase), `STAVLOS_LIVE_ARMED`, `LIVE_MAX_TRADE_USDC` ≤ 100, fully configured adapter. Paper is the default everywhere | Operator error after arming |
| T12 | **Unlimited token approval drained** | Stavlos never sends approvals; the allowance check fails closed | Operator-granted approvals are the operator's choice. Approve only small amounts. |
| T13 | **Wrong HSKSwap ABI / addresses** | No defaults; the ABI profile must be explicitly chosen; TxGuard decodes what is signed | If the operator configures a wrong router, TxGuard checks the configured value, not the truth. Verify against official docs. |
| T14 | **Tampering with records** | Passport doc hash + hash-chained events; `verify()` detects edits | A full, consistent DB rewrite is undetectable without external anchoring (not implemented) |
| T15 | **Runaway losses** | Daily loss limit (realized + unrealized); worst-case-at-stop must fit the remaining budget; max concurrent positions; one position per asset; trade frequency cap; regime pauses | Correlated assets are not modelled |
| T16 | **Advisor leaks secrets** | Advisor is dev-time only, never imported by runtime (tested); redacts secret patterns; refuses `.env` files | |

## Known gaps (honest)
- Live path is **untested against a real chain**; HSKSwap specifics are placeholders.
- No private mempool / MEV-protected submission.
- No on-chain anchoring of passport hashes.
- The API has no authentication: run it on localhost only. Kill-switch and copilot endpoints are unauthenticated.
- Paper fills at the fresh quote, so real slippage and latency are not modelled.
