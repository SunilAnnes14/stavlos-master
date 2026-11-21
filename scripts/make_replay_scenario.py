"""
Generate the deterministic replay scenario used by the demo and the lifecycle tests.

The pools are SYNTHETIC ("sim" DEX) and the tokens are labels. Nothing here is real
HSKSwap data. Regenerate with:  python scripts/make_replay_scenario.py
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

START = datetime(2026, 3, 2, 14, 0, tzinfo=timezone.utc)
STEP = 15  # seconds per tick
WETH = 2000.0

# (HSK price, WETH-USDC pool USDC reserve, note, extra)
STORY = [
    (0.500, 50_000, "calm market: no opportunity clears costs (a normal outcome)", {}),
    (0.505, 50_300, "WETH trades rich in one pool: +0.6% on raw prices, negative after fees: REJECT expected", {}),
    (0.510, 50_000, "market consistent again", {}),
    (0.520, 50_000, "HSK up 4% over 3 ticks: TREND regime, momentum candidate: APPROVE + paper entry expected", {}),
    (0.530, 50_000, "trend continues; momentum fires again: Guardian must block stacking a 2nd HSK position", {}),
    (0.515, 50_000, "HSK pulls back", {}),
    (0.470, 50_000, "HSK drops: position loss > 10%: Guardian WARN expected", {}),
    (0.440, 50_000, "HSK drops further: loss > 15% stop: Emergency Guardian exit expected", {}),
    (0.450, 51_000, "genuine triangular edge appears, but the daily-loss limit is hit: Guardian VETO expected", {}),
    (0.450, 50_000, "RPC outage: data UNRELIABLE: no new entries", {"rpc_error": True}),
    (0.452, 50_000, "data recovers; quiet market", {}),
]


def pools(hsk: float, weth_usdc_reserve: float) -> list[dict]:
    return [
        {"pool_id": "sim-usdc-hsk-30", "dex": "sim", "token0": "USDC", "token1": "HSK",
         "reserve0": 50_000.0, "reserve1": round(50_000.0 / hsk, 6), "fee_bps": 30},
        {"pool_id": "sim-usdc-hsk-05", "dex": "sim", "token0": "USDC", "token1": "HSK",
         "reserve0": 20_000.0, "reserve1": round(20_000.0 / hsk, 6), "fee_bps": 5},
        {"pool_id": "sim-hsk-weth-30", "dex": "sim", "token0": "HSK", "token1": "WETH",
         "reserve0": 100_000.0, "reserve1": round(100_000.0 * hsk / WETH, 8), "fee_bps": 30},
        {"pool_id": "sim-weth-usdc-30", "dex": "sim", "token0": "WETH", "token1": "USDC",
         "reserve0": 25.0, "reserve1": float(weth_usdc_reserve), "fee_bps": 30},
    ]


def build() -> dict:
    ticks = []
    for i, (hsk, wu, note, extra) in enumerate(STORY):
        tick = {"t": (START + timedelta(seconds=STEP * i)).isoformat(), "block": 1000 + i, "note": note,
                "pools": [] if extra.get("rpc_error") else pools(hsk, wu)}
        tick.update(extra)
        ticks.append(tick)
    return {"name": "stavlos-demo-v1",
            "description": "Synthetic, deterministic replay for the Stavlos AI demo. Not real HSKSwap data.",
            "ticks": ticks}


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "data/replay/demo_scenario.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build(), indent=1), encoding="utf-8")
    print(f"wrote {out}")
