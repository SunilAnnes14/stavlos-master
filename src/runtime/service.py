"""
Process-wide runtime used by the API, MCP server and copilot.

Venue (STAVLOS_VENUE):
  replay     (default) deterministic synthetic scenario; each tick advances one step
  simulated  static simulated pools
  hskswap    real adapter; requires every placeholder in .env, refuses otherwise
Execution defaults to PAPER. The live ChainExecutor is only built when the live gate passes.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

from src.agents.llm import llm_mode, make_llm
from src.blockchain.clock import SystemClock
from src.blockchain.replay import ReplayAdapter
from src.blockchain.simulated import SimulatedDexAdapter
from src.runtime.loop import TickReport, TradingLoop
from src.storage.trading_db import default_trading_db_path, open_trading_db

DEFAULT_SCENARIO = Path(__file__).resolve().parents[2] / "data" / "replay" / "demo_scenario.json"


class Runtime:
    def __init__(self, db_path: str | Path | None = None, venue: str | None = None, scenario: str | Path | None = None):
        self.venue = (venue or os.getenv("STAVLOS_VENUE", "replay")).lower()
        self.db_path = db_path if db_path is not None else default_trading_db_path()
        self.scenario = Path(scenario or os.getenv("STAVLOS_REPLAY_SCENARIO", DEFAULT_SCENARIO))
        self.lock = threading.RLock()
        self.last_report: TickReport | None = None
        self._build()

    def _build(self) -> None:
        self.db = open_trading_db(self.db_path)
        if self.venue == "replay":
            self.adapter = ReplayAdapter.from_file(self.scenario)
            clock = self.adapter.clock
        elif self.venue == "hskswap":
            from src.blockchain.hskswap import HskSwapAdapter  # refuses to operate until configured
            self.adapter = HskSwapAdapter()
            clock = SystemClock()
        else:
            first = ReplayAdapter.from_file(self.scenario)  # static pools taken from the scenario's first tick
            self.adapter = SimulatedDexAdapter(first.get_pools(), clock=first.clock)
            clock = self.adapter.clock
        self.loop = TradingLoop(self.db, self.adapter, clock, llm=make_llm())
        self.loop.bootstrap_paper(float(os.getenv("PAPER_STARTING_USDC", "100")))
        self.ticks_done = 0

    @property
    def llm_mode(self) -> str:
        return llm_mode()

    def tick(self) -> TickReport:
        with self.lock:
            if self.venue == "replay" and self.ticks_done > 0:
                if not self.adapter.advance():
                    raise StopIteration("replay finished; POST /trading/reset to start over")
            self.last_report = self.loop.tick()
            self.ticks_done += 1
            return self.last_report

    def live_gate_problems(self) -> list[str]:
        """Read-only: why live execution is (not) available. Arming is CLI-only."""
        from src.execution.live_gate import live_problems
        return live_problems(self.loop.settings(), self.adapter if self.adapter.is_live else None)

    def replay_position(self) -> dict | None:
        if self.venue != "replay":
            return None
        return {"tick_index": self.adapter.tick_index, "total_ticks": len(self.adapter.ticks),
                "note": self.adapter.current_tick.get("note", ""), "has_next": self.adapter.has_next(),
                "ticks_done": self.ticks_done}

    def reset(self) -> None:
        """Demo convenience: wipe the trading DB and restart the replay. Paper mode only."""
        with self.lock:
            if self.loop.settings().mode != "paper":
                raise PermissionError("reset is only allowed in paper mode")
            if isinstance(self.db_path, (str, Path)) and str(self.db_path) != ":memory:":
                for suffix in ("", "-wal", "-shm"):
                    p = Path(str(self.db_path) + suffix)
                    if p.exists():
                        p.unlink()
            self.last_report = None
            self._build()


_runtime: Runtime | None = None
_guard = threading.Lock()


def get_runtime() -> Runtime:
    global _runtime
    with _guard:
        if _runtime is None:
            _runtime = Runtime()
        return _runtime


def set_runtime(rt: Runtime | None) -> None:
    """Tests inject an isolated runtime."""
    global _runtime
    with _guard:
        _runtime = rt
