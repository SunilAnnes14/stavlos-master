"""
Yield fallback: when no trade passes, where could idle USDC earn the best RISK-ADJUSTED yield?
Reuses the v1 ingestion data and RiskScorer unchanged.

RECOMMENDATION ONLY. No execution: Stavlos has no supported yield venue configured on
HSK Chain. The v1 data is a DeFiLlama snapshot from other chains and may be stale. The
output says so.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel

from src.config import config
from src.scoring.engine import RiskScorer
from src.storage.database import DatabaseManager
from src.storage.repository import YieldRepository


class YieldIdea(BaseModel):
    project: str
    chain: str
    symbol: str
    headline_apy: float
    risk_adjusted_apy: float
    composite_score: float
    est_annual_usdc: float
    explanation: str


class YieldRecommendation(BaseModel):
    idle_usdc: float
    ideas: list[YieldIdea]
    data_as_of: str | None
    executable: bool = False
    note: str


def recommend_idle_usdc(idle_usdc: float, yields_db: str | Path | None = None, top: int = 3,
                        min_tvl: float = 20_000_000.0) -> YieldRecommendation:
    note = ("Recommendation only, nothing is executed: no yield venue is configured on HSK Chain. Source: v1 "
            "DeFiLlama snapshot (other chains); may be stale; bridging costs and risks not included.")
    path = Path(yields_db) if yields_db else config.default_db_path
    if not path.exists():
        return YieldRecommendation(idle_usdc=idle_usdc, ideas=[], data_as_of=None, note=note + " No v1 yield data found.")
    repo = YieldRepository(DatabaseManager(path))
    snaps = [s for s in repo.get_latest_snapshots() if str(s.get("symbol", "")).upper() == "USDC"
             and float(s.get("tvl_usd") or 0) >= min_tvl]
    if not snaps:
        return YieldRecommendation(idle_usdc=idle_usdc, ideas=[], data_as_of=None, note=note + " No USDC pools in v1 data.")
    scored = sorted(RiskScorer().score_pools(snaps), key=lambda s: s.risk_adjusted_apy, reverse=True)[:top]
    as_of = max(str(s.get("timestamp")) for s in snaps)
    ideas = [YieldIdea(project=s.project, chain=s.chain, symbol=s.symbol, headline_apy=s.headline_apy,
                       risk_adjusted_apy=s.risk_adjusted_apy, composite_score=s.composite_score,
                       est_annual_usdc=idle_usdc * s.risk_adjusted_apy / 100, explanation=s.explanation) for s in scored]
    return YieldRecommendation(idle_usdc=idle_usdc, ideas=ideas, data_as_of=as_of, note=note)
