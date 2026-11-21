# Advisor: phase8 / demo-critique

**Asked:** 2026-11-21T18:32:08+00:00  
**Question:** Critique this demo script. What will hackathon judges probe, and where does it look weak or overclaimed?  
**Context files:** docs/advisor/phase8-demo-transcript.txt  
**Model:** `claude-fable-5-2`  
**Status:** advisor unavailable (No ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in environment)

## Decision

**Advisor unavailable** (no credentials). Self-critique substitute, NOT advisor output. Likely judge probes and responses:
1. *"Is this really on HSKSwap?"* No. The demo runs on synthetic replay pools. **Adopted:** every surface says "synthetic, not real HSKSwap data"; the HSKSwap adapter is placeholders only. Said up front in the README and demo guide.
2. *"The only trade lost money. Is that a bad agent?"* **Adapted:** it is deliberate. The story shows the Guardian exit and the honest scorecard. The demo guide says so explicitly rather than hiding it, and the counterfactual shows the rejections avoided more loss than the trade cost.
3. *"Paper slippage is 0 bps."* **Adopted:** labelled in the demo output and the docs (paper fills at the fresh quote).
4. *"Are the agents real LLMs?"* In the demo, no (stub mode). **Adopted:** the mode is printed; `--live-llm` uses real calls when a key is set; LLM paths are covered by fake-client tests only.
5. *"Can the copilot or an LLM flip to live or sign?"* **Adopted:** AST boundary tests, no confirm tool, mode locked from `SettingsStore.update`; shown in the threat model.
6. *"Profit missed?"* **Adopted:** shown next to losses avoided.
7. *Scenario notes said 'APPROVE expected' on the stacking tick.* **Fixed:** the notes now match behaviour.
