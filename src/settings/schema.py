"""
Trading settings: the four track knobs (position size, trade frequency, risk appetite,
target assets) plus stop-loss and exit behaviour. Every field has a HARD min/max that no
caller (UI, copilot, API, LLM) can bypass: values are validated here, at the model.
"""
from __future__ import annotations

import os
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# field -> (min, max). Single source of truth for hard limits (also shown in the UI).
HARD_LIMITS: dict[str, tuple[float, float]] = {
    "position_size_usdc": (1.0, 100.0),
    "max_trades_per_hour": (1, 60),
    "stop_loss_pct": (5.0, 20.0),
    "partial_exit_fraction": (0.1, 0.9),
}
ESCALATION_PCT = 20.0           # still open at this loss -> pause + alert (fixed)
WARN_PCT = 10.0                 # warn + closer monitoring (fixed, capped at the stop level)
MAX_TARGET_ASSETS = 5


def asset_allowlist() -> list[str]:
    return [a.strip().upper() for a in os.getenv("STAVLOS_ASSET_ALLOWLIST", "HSK,WETH,USDT").split(",") if a.strip()]


def dex_allowlist() -> list[str]:
    # "sim" = simulated/replay pools; "hskswap" = the live adapter. Router addresses live in .env.
    return [a.strip() for a in os.getenv("STAVLOS_DEX_ALLOWLIST", "sim,hskswap").split(",") if a.strip()]


def exit_asset_allowlist() -> list[str]:
    # USDT only if explicitly configured as an exit asset.
    return [a.strip().upper() for a in os.getenv("STAVLOS_EXIT_ASSETS", "USDC").split(",") if a.strip()]


class RiskAppetite(str, Enum):
    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    AGGRESSIVE = "aggressive"


class RiskLimits(BaseModel):
    model_config = ConfigDict(frozen=True)
    max_position_usdc: float
    max_daily_loss_pct: float
    max_concurrent_positions: int
    max_slippage_bps: float
    min_liquidity_usd: float
    max_quote_age_seconds: float
    min_net_profit_usd: float


# Balanced = the demo defaults from the brief.
PRESETS: dict[RiskAppetite, RiskLimits] = {
    RiskAppetite.CONSERVATIVE: RiskLimits(max_position_usdc=10, max_daily_loss_pct=2.0, max_concurrent_positions=2,
                                          max_slippage_bps=30, min_liquidity_usd=20_000, max_quote_age_seconds=20,
                                          min_net_profit_usd=0.10),
    RiskAppetite.BALANCED: RiskLimits(max_position_usdc=20, max_daily_loss_pct=3.0, max_concurrent_positions=3,
                                      max_slippage_bps=50, min_liquidity_usd=10_000, max_quote_age_seconds=30,
                                      min_net_profit_usd=0.05),
    RiskAppetite.AGGRESSIVE: RiskLimits(max_position_usdc=50, max_daily_loss_pct=5.0, max_concurrent_positions=5,
                                        max_slippage_bps=100, min_liquidity_usd=5_000, max_quote_age_seconds=45,
                                        min_net_profit_usd=0.02),
}


class TradingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    version: int = 1
    mode: Literal["paper", "live"] = "paper"
    position_size_usdc: float = 20.0
    max_trades_per_hour: int = 12
    risk_appetite: RiskAppetite = RiskAppetite.BALANCED
    target_assets: list[str] = Field(default_factory=lambda: ["HSK", "WETH"])
    stop_loss_pct: float = 15.0
    exit_asset: str = "USDC"
    exit_mode: Literal["full", "partial"] = "full"
    partial_exit_fraction: float = 0.5

    @field_validator("position_size_usdc", "max_trades_per_hour", "stop_loss_pct", "partial_exit_fraction")
    @classmethod
    def _hard_limits(cls, v, info):
        lo, hi = HARD_LIMITS[info.field_name]
        if not (lo <= v <= hi):
            raise ValueError(f"{info.field_name}={v} outside hard limits [{lo}, {hi}]")
        return v

    @field_validator("target_assets")
    @classmethod
    def _assets(cls, v: list[str]) -> list[str]:
        allow = asset_allowlist()
        clean = []
        for a in v:
            s = str(a).strip().upper()
            if s not in allow:
                raise ValueError(f"asset {s[:12]!r} not in allowlist {allow}")
            if s not in clean:
                clean.append(s)
        if not 1 <= len(clean) <= MAX_TARGET_ASSETS:
            raise ValueError(f"target_assets must have 1..{MAX_TARGET_ASSETS} entries")
        return clean

    @field_validator("exit_asset")
    @classmethod
    def _exit_asset(cls, v: str) -> str:
        s = v.strip().upper()
        if s not in exit_asset_allowlist():
            raise ValueError(f"exit asset {s!r} not configured (allowed: {exit_asset_allowlist()})")
        return s

    def limits(self) -> RiskLimits:
        return PRESETS[self.risk_appetite]

    @property
    def warn_pct(self) -> float:
        return min(WARN_PCT, self.stop_loss_pct)

    @property
    def escalation_pct(self) -> float:
        return max(ESCALATION_PCT, self.stop_loss_pct)

    def effective_position_usdc(self) -> float:
        """Requested size capped by the risk-appetite preset."""
        return min(self.position_size_usdc, self.limits().max_position_usdc)


def describe_limits() -> dict:
    return {
        "hard_limits": {k: {"min": lo, "max": hi} for k, (lo, hi) in HARD_LIMITS.items()},
        "risk_presets": {k.value: v.model_dump() for k, v in PRESETS.items()},
        "asset_allowlist": asset_allowlist(),
        "exit_assets": exit_asset_allowlist(),
        "warn_pct": WARN_PCT,
        "escalation_pct": ESCALATION_PCT,
    }
