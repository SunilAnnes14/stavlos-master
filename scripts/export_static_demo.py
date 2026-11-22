"""
Record the replay demo as static JSON for the Vercel (no-backend) deployment.

Runs the REAL API in-process (FastAPI TestClient, paper mode, stub agents, in-memory DB),
steps through every replay tick, and saves the API responses after each step:

    frontend/public/demo/manifest.json
    frontend/public/demo/state-00.json ... state-NN.json   (00 = before the first tick)
    frontend/src/data/v1_static.json                       (v1 dashboard snapshot)

The frontend serves these when built with NEXT_PUBLIC_STATIC_DEMO=1. Regenerate after any
change to the trading logic or scenario:   python scripts/export_static_demo.py
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["LLM_MODE"] = "stub"  # deterministic, no keys, no network
os.environ.pop("ANTHROPIC_API_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402

from src.api.main import app  # noqa: E402
from src.api.routes import trading  # noqa: E402
from src.runtime.service import Runtime, set_runtime  # noqa: E402

OUT = ROOT / "frontend" / "public" / "demo"
V1_OUT = ROOT / "frontend" / "src" / "data" / "v1_static.json"

BASE_QUESTIONS = [
    "show positions",
    "what's my pnl?",
    "scorecard",
    "what are the opportunities?",
    "show settings",
    "where should idle usdc go?",
    "set stop loss to 10%",
    "set position size to 15",
    "set stop loss to 50",
    "pause trading",
]
STATIC_NOTE = " (Static demo: confirmations are disabled. Run it locally to try the full confirm flow.)"


def norm(q: str) -> str:
    return re.sub(r"[^a-z0-9%\- ]", "", q.lower()).strip()


def main() -> int:
    set_runtime(Runtime(db_path=":memory:", venue="replay"))
    trading._copilots.clear()
    c = TestClient(app)
    get = lambda p: c.get(f"/api/v1{p}").json()  # noqa: E731

    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("state-*.json"):
        old.unlink()

    total = get("/trading/status")["replay"]["total_ticks"]
    questions_seen: list[str] = []
    step = 0
    while True:
        passports = get("/trading/passports")
        ids = [p["trade_id"] for p in passports]
        questions = BASE_QUESTIONS + [f"why was {i} rejected?" if p["status"] == "REJECTED" else f"explain {i}"
                                      for i, p in zip(ids, passports)]
        copilot = {}
        for q in questions:
            r = c.post("/api/v1/copilot/chat", json={"message": q}).json()
            if r.get("pending_actions"):
                r["reply"] = re.sub(r"A-[0-9a-f]{6}", "A-demo", r["reply"]) + STATIC_NOTE
                r["pending_actions"] = []
            copilot[norm(q)] = r
        # proposals created above are never confirmed; cancel them so they don't linger
        for a in get("/copilot/pending"):
            c.post(f"/api/v1/copilot/cancel/{a['action_id']}")
        for q in questions:
            if q not in questions_seen:
                questions_seen.append(q)

        state = {
            "step": step,
            "status": get("/trading/status"),
            "last_tick": get("/trading/last-tick"),
            "passports": passports,
            "passport_docs": {i: get(f"/trading/passports/{i}") for i in ids},
            "verify": {i: get(f"/trading/passports/{i}/verify") for i in ids},
            "portfolio": get("/trading/portfolio"),
            "scorecard": get("/trading/scorecard"),
            "alerts": get("/trading/alerts"),
            "opportunities": get("/trading/opportunities"),
            "settings": get("/trading/settings"),
            "yield_fallback": get("/trading/yield-fallback"),
            "copilot": copilot,
        }
        (OUT / f"state-{step:02d}.json").write_text(json.dumps(state, separators=(",", ":"), default=str), encoding="utf-8")
        if step >= total:
            break
        r = c.post("/api/v1/trading/tick")
        assert r.status_code == 200, r.text
        step += 1

    (OUT / "manifest.json").write_text(json.dumps({
        "total_ticks": total,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "questions": BASE_QUESTIONS[:6] + ["why was T-00001 rejected?", "set stop loss to 10%"],
        "all_questions": questions_seen,
        "note": "Recorded paper-mode replay of synthetic pools. Not real HSKSwap data. Nothing executes.",
    }, indent=1), encoding="utf-8")

    health = get("/health")
    health["status"] = "static-demo"
    V1_OUT.parent.mkdir(parents=True, exist_ok=True)
    V1_OUT.write_text(json.dumps({
        "pools": get("/pools/ranked?limit=50"),
        "backtest": get("/backtest/run?days=180&rebalance_freq=7&min_holding=7&churn_penalty=0.75"),
        "trends": get("/pools/historical?days=90"),
        "health": health,
    }, separators=(",", ":"), default=str), encoding="utf-8")

    set_runtime(None)
    size = sum(f.stat().st_size for f in OUT.glob("*.json")) / 1024
    print(f"exported {total + 1} states ({size:.0f} KB) to {OUT} and v1 snapshot to {V1_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
