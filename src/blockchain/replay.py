"""
ReplayAdapter: plays back recorded or seeded pool snapshots tick by tick.

Scenario JSON:
  {"name": "...", "description": "...",
   "ticks": [{"t": "<iso>", "block": 100, "note": "...",
              "rpc_error": false,            # optional: this tick's pool read fails
              "observed_lag_seconds": 0,     # optional: pool observations are this old
              "pools": [ {raw pool record}, ... ]}, ...]}

On each tick the venue state is reset to the recorded reserves, so our own paper trades do
not move the recorded market (fine for small sizes, and stated in the demo guide).
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from src.blockchain.adapter import RpcError
from src.blockchain.clock import ManualClock
from src.blockchain.models import PoolState
from src.blockchain.simulated import SimulatedDexAdapter


class ReplayAdapter(SimulatedDexAdapter):
    name = "replay"

    def __init__(self, scenario: dict[str, Any], gas_cost_usd_per_hop: float = 0.02):
        self.scenario = scenario
        self.ticks: list[dict[str, Any]] = scenario["ticks"]
        if not self.ticks:
            raise ValueError("scenario has no ticks")
        self.tick_index = -1
        self._raw_pools: list[dict[str, Any]] = []
        self._tick_rpc_error = False
        super().__init__(pools=[], clock=ManualClock(), gas_cost_usd_per_hop=gas_cost_usd_per_hop)
        self.advance()

    @classmethod
    def from_file(cls, path: str | Path, **kw: Any) -> "ReplayAdapter":
        return cls(json.loads(Path(path).read_text(encoding="utf-8")), **kw)

    @property
    def current_tick(self) -> dict[str, Any]:
        return self.ticks[self.tick_index]

    def has_next(self) -> bool:
        return self.tick_index + 1 < len(self.ticks)

    def advance(self) -> bool:
        if not self.has_next():
            return False
        self.tick_index += 1
        tick = self.ticks[self.tick_index]
        t = datetime.fromisoformat(tick["t"])
        assert isinstance(self.clock, ManualClock)
        self.clock.set(t)
        self.block_number = int(tick.get("block", self.tick_index + 1))
        lag = float(tick.get("observed_lag_seconds", 0))
        observed = (t - timedelta(seconds=lag)).isoformat()
        self._raw_pools = [{**p, "observed_at": p.get("observed_at", observed), "block_number": self.block_number}
                           for p in tick.get("pools", [])]
        self._tick_rpc_error = bool(tick.get("rpc_error", False))
        # Reset executable state to the recorded reserves (valid records only).
        self._pools = {}
        for raw in self._raw_pools:
            try:
                ps = PoolState.model_validate(raw)
                self._pools[ps.pool_id] = ps
            except Exception:
                pass  # malformed records stay in the raw feed so the snapshot validator flags them
        return True

    def get_pools(self) -> list[dict[str, Any]]:
        if self._tick_rpc_error or self._take_failure("rpc_error"):
            raise RpcError(f"replay tick {self.tick_index}: RPC unavailable")
        return [dict(p) for p in self._raw_pools]
