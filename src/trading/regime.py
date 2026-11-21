"""
Regime-aware strategy selection: a small, versioned, rule-based table.
This is NOT learning. The same inputs always give the same regime.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from enum import Enum

from pydantic import BaseModel

from src.trading.snapshot import DataQuality, MarketSnapshot

RULES_VERSION = "regime-rules-v1"


class Regime(str, Enum):
    TREND = "TREND"
    RANGE = "RANGE"
    HIGH_VOL = "HIGH_VOL"
    EXTREME_VOL = "EXTREME_VOL"
    UNRELIABLE_DATA = "UNRELIABLE_DATA"


class RegimePolicy(BaseModel):
    allowed_strategies: list[str]
    size_multiplier: float
    pause_new_entries: bool


# The table. Exits are ALWAYS allowed in every regime; this only governs new entries.
POLICY_TABLE: dict[Regime, RegimePolicy] = {
    Regime.TREND: RegimePolicy(allowed_strategies=["triangular", "cross_pool", "momentum"], size_multiplier=1.0, pause_new_entries=False),
    Regime.RANGE: RegimePolicy(allowed_strategies=["triangular", "cross_pool"], size_multiplier=1.0, pause_new_entries=False),
    Regime.HIGH_VOL: RegimePolicy(allowed_strategies=["triangular", "cross_pool"], size_multiplier=0.5, pause_new_entries=False),
    Regime.EXTREME_VOL: RegimePolicy(allowed_strategies=[], size_multiplier=0.0, pause_new_entries=True),
    Regime.UNRELIABLE_DATA: RegimePolicy(allowed_strategies=[], size_multiplier=0.0, pause_new_entries=True),
}


class RegimeState(BaseModel):
    regime: Regime
    rules_version: str = RULES_VERSION
    policy: RegimePolicy
    volatility_pct: float | None = None   # stdev of per-snapshot returns, max across assets
    trend_pct: float | None = None        # largest |cumulative return| over the window
    reasons: list[str]


@dataclass
class RegimeConfig:
    window: int = 4
    trend_pct: float = 3.0
    high_vol_pct: float = 3.0
    extreme_vol_pct: float = 8.0
    assets: list[str] = field(default_factory=lambda: ["HSK", "WETH"])


class RegimeClassifier:
    def __init__(self, config: RegimeConfig | None = None):
        self.config = config or RegimeConfig()

    def classify(self, snap: MarketSnapshot, history: list[MarketSnapshot]) -> RegimeState:
        if snap.quality == DataQuality.UNRELIABLE:
            return self._state(Regime.UNRELIABLE_DATA, None, None, ["snapshot quality UNRELIABLE: " + "; ".join(snap.issues[:3])])
        series = [h for h in history if h.quality != DataQuality.UNRELIABLE][-self.config.window:] + [snap]
        if len(series) < 3:
            st = self._state(Regime.RANGE, None, None, [f"insufficient history ({len(series)} snapshots): default RANGE, momentum off"])
        else:
            vols, trends = [], []
            for a in self.config.assets:
                px = [s.prices_usd.get(a) for s in series]
                if any(p is None or p <= 0 for p in px):
                    continue
                rets = [(b / a_ - 1) * 100 for a_, b in zip(px, px[1:])]
                vols.append(statistics.pstdev(rets) if len(rets) > 1 else abs(rets[0]))
                trends.append((px[-1] / px[0] - 1) * 100)
            vol = max(vols) if vols else 0.0
            trend = max(trends, key=abs) if trends else 0.0
            c = self.config
            if vol >= c.extreme_vol_pct:
                st = self._state(Regime.EXTREME_VOL, vol, trend, [f"volatility {vol:.2f}% >= extreme {c.extreme_vol_pct}%: pause entries"])
            elif vol >= c.high_vol_pct:
                st = self._state(Regime.HIGH_VOL, vol, trend, [f"volatility {vol:.2f}% >= {c.high_vol_pct}%: atomic only, half size"])
            elif abs(trend) >= c.trend_pct:
                st = self._state(Regime.TREND, vol, trend, [f"trend {trend:+.2f}% over {len(series)} snapshots"])
            else:
                st = self._state(Regime.RANGE, vol, trend, [f"trend {trend:+.2f}% below {c.trend_pct}%: range"])
        if snap.quality == DataQuality.DEGRADED and not st.policy.pause_new_entries:
            pol = st.policy.model_copy(update={"size_multiplier": st.policy.size_multiplier * 0.5})
            st = st.model_copy(update={"policy": pol, "reasons": st.reasons + ["data DEGRADED: size halved"]})
        return st

    @staticmethod
    def _state(regime: Regime, vol, trend, reasons) -> RegimeState:
        return RegimeState(regime=regime, policy=POLICY_TABLE[regime], volatility_pct=vol, trend_pct=trend, reasons=reasons)
