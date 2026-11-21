"""
OPERATOR-ONLY: arm or disarm live trading. Not reachable from the API, MCP server or copilot.

    STAVLOS_LIVE_ARMED=I_UNDERSTAND_THIS_USES_REAL_FUNDS LIVE_MAX_TRADE_USDC=5 \
        python -m src.cli.live_arm --arm --confirm I_UNDERSTAND_THIS_USES_REAL_FUNDS
    python -m src.cli.live_arm --disarm
    python -m src.cli.live_arm --status
"""
from __future__ import annotations

import argparse

from src.blockchain.hskswap import HskSwapAdapter
from src.execution.live_gate import arm_live, disarm, live_problems
from src.settings.store import SettingsStore
from src.storage.trading_db import open_trading_db


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--arm", action="store_true")
    g.add_argument("--disarm", action="store_true")
    g.add_argument("--status", action="store_true")
    ap.add_argument("--confirm", default="")
    ap.add_argument("--db-path", default=None)
    a = ap.parse_args(argv)
    store = SettingsStore(open_trading_db(a.db_path))
    if a.disarm:
        print("mode:", disarm(store, "operator-cli").mode)
        return 0
    if a.arm:
        try:
            s = arm_live(store, a.confirm, "operator-cli")
        except PermissionError as e:
            print("refused:", e)
            return 2
        print("settings.mode =", s.mode)
    problems = live_problems(store.get(), HskSwapAdapter())
    print("live execution available" if not problems else "live execution NOT available:\n  - " + "\n  - ".join(problems))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
