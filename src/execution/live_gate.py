"""
Live-mode gate. Live execution requires ALL of:
  1. settings.mode == "live", set only through `arm_live()` with the exact confirmation phrase
  2. env STAVLOS_LIVE_ARMED == ARM_PHRASE
  3. env LIVE_MAX_TRADE_USDC set, > 0 and <= the position-size hard max
  4. a live adapter (HskSwapAdapter) with no missing configuration
The copilot, API, MCP server and LLM agents have no code path to arm_live().
"""
from __future__ import annotations

import os

from src.settings.schema import HARD_LIMITS, TradingSettings
from src.settings.store import SettingsStore

ARM_PHRASE = "I_UNDERSTAND_THIS_USES_REAL_FUNDS"


class LiveNotArmed(PermissionError):
    pass


def live_cap_usdc() -> float | None:
    raw = os.getenv("LIVE_MAX_TRADE_USDC", "").strip()
    try:
        v = float(raw)
    except ValueError:
        return None
    return v if 0 < v <= HARD_LIMITS["position_size_usdc"][1] else None


def live_problems(settings: TradingSettings, adapter=None) -> list[str]:
    p = []
    if settings.mode != "live":
        p.append("settings.mode is not 'live' (paper is the default)")
    if os.getenv("STAVLOS_LIVE_ARMED", "") != ARM_PHRASE:
        p.append("STAVLOS_LIVE_ARMED is not set to the arming phrase")
    if live_cap_usdc() is None:
        p.append("LIVE_MAX_TRADE_USDC missing or out of range")
    if adapter is not None:
        if not getattr(adapter, "is_live", False):
            p.append("adapter is not a live adapter")
        missing = getattr(getattr(adapter, "config", None), "missing", lambda: [])()
        if missing:
            p.append("adapter not configured: " + ", ".join(missing))
    return p


def assert_live_armed(settings: TradingSettings, adapter=None) -> None:
    problems = live_problems(settings, adapter)
    if problems:
        raise LiveNotArmed("; ".join(problems))


def arm_live(store: SettingsStore, confirmation: str, actor: str) -> TradingSettings:
    """Operator-only (CLI). Flips settings to live after explicit confirmation."""
    if confirmation != ARM_PHRASE:
        raise LiveNotArmed("confirmation phrase mismatch")
    if os.getenv("STAVLOS_LIVE_ARMED", "") != ARM_PHRASE:
        raise LiveNotArmed("STAVLOS_LIVE_ARMED env not set")
    if live_cap_usdc() is None:
        raise LiveNotArmed("LIVE_MAX_TRADE_USDC missing or out of range")
    return store.set_mode("live", actor=actor, reason="armed via live gate")


def disarm(store: SettingsStore, actor: str) -> TradingSettings:
    return store.set_mode("paper", actor=actor, reason="disarmed")
