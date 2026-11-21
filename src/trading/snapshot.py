"""
Market snapshots: the ONLY market input downstream components consume.

SnapshotBuilder validates raw adapter records (schema, reserves), marks stale, illiquid
and outlier pools, derives USD prices from the quote currency, and grades overall quality.
A failed read still yields a snapshot (quality=UNRELIABLE) so the system can pause safely
instead of crashing.
"""
from __future__ import annotations

import hashlib
import json
import statistics
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field, ValidationError

from src.blockchain.adapter import DexAdapter, DexError
from src.blockchain.clock import Clock
from src.blockchain.models import PoolState

NON_TRADEABLE_FLAGS = {"stale", "illiquid", "outlier_jump", "outlier_cross", "unpriced"}


class DataQuality(str, Enum):
    OK = "OK"
    DEGRADED = "DEGRADED"        # some pools excluded; the rest is usable
    UNRELIABLE = "UNRELIABLE"    # do not open new positions on this data


class PoolSnapshot(BaseModel):
    pool: PoolState
    liquidity_usd: float = 0.0
    flags: list[str] = Field(default_factory=list)

    @property
    def tradeable(self) -> bool:
        return not (set(self.flags) & NON_TRADEABLE_FLAGS)


class MarketSnapshot(BaseModel):
    snapshot_id: str
    taken_at: datetime
    source: str
    block_number: int | None = None
    quote_currency: str = "USDC"
    pools: list[PoolSnapshot] = Field(default_factory=list)
    prices_usd: dict[str, float] = Field(default_factory=dict)
    quality: DataQuality = DataQuality.OK
    issues: list[str] = Field(default_factory=list)

    def tradeable_pools(self) -> list[PoolState]:
        return [p.pool for p in self.pools if p.tradeable]

    def pool_map(self, tradeable_only: bool = True) -> dict[str, PoolState]:
        return {p.pool.pool_id: p.pool for p in self.pools if (p.tradeable or not tradeable_only)}

    def pool_snapshot(self, pool_id: str) -> PoolSnapshot | None:
        return next((p for p in self.pools if p.pool.pool_id == pool_id), None)

    def compact(self) -> dict:
        """Small, LLM-safe summary (numbers and sanitized symbols only)."""
        return {
            "snapshot_id": self.snapshot_id,
            "taken_at": self.taken_at.isoformat(),
            "quality": self.quality.value,
            "prices_usd": {k: round(v, 6) for k, v in self.prices_usd.items()},
            "issues": self.issues[:10],
            "pools": [
                {"pool_id": p.pool.pool_id, "pair": f"{p.pool.token0}/{p.pool.token1}", "fee_bps": p.pool.fee_bps,
                 "liquidity_usd": round(p.liquidity_usd, 2), "flags": p.flags}
                for p in self.pools
            ],
        }


@dataclass
class SnapshotConfig:
    max_age_seconds: float = 30.0
    min_liquidity_usd: float = 2_000.0
    outlier_jump_bps: float = 2_500.0     # >25% move vs previous snapshot of the same pool
    outlier_cross_bps: float = 1_000.0    # >10% from the median of same-pair pools
    min_tradeable_fraction: float = 0.5   # below this share of tradeable pools -> UNRELIABLE


class SnapshotBuilder:
    def __init__(self, adapter: DexAdapter, clock: Clock, config: SnapshotConfig | None = None,
                 quote_currency: str = "USDC"):
        self.adapter = adapter
        self.clock = clock
        self.config = config or SnapshotConfig()
        self.quote_currency = quote_currency

    def build(self, previous: MarketSnapshot | None = None) -> MarketSnapshot:
        now = self.clock.now()
        issues: list[str] = []
        try:
            raw = self.adapter.get_pools()
        except DexError as e:
            return self._finish(now, [], {}, [f"rpc_error: {e}"], DataQuality.UNRELIABLE, None)

        pools: list[PoolSnapshot] = []
        seen: set[str] = set()
        for rec in raw:
            pid = str(rec.get("pool_id", "?"))[:80] if isinstance(rec, dict) else "?"
            try:
                ps = PoolState.model_validate(rec)
            except ValidationError as e:
                fields = ",".join(str(err["loc"][0]) for err in e.errors() if err.get("loc"))
                issues.append(f"invalid_pool:{pid}:{fields or 'schema'}")
                continue
            if ps.pool_id in seen:
                issues.append(f"duplicate_pool:{pid}")
                continue
            seen.add(ps.pool_id)
            flags = []
            if (now - ps.observed_at).total_seconds() > self.config.max_age_seconds:
                flags.append("stale")
            pools.append(PoolSnapshot(pool=ps, flags=flags))

        prices = self._derive_prices([p for p in pools if "stale" not in p.flags])
        for p in pools:
            t0, t1 = p.pool.token0, p.pool.token1
            if t0 not in prices or t1 not in prices:
                p.flags.append("unpriced")
                continue
            p.liquidity_usd = p.pool.reserve0 * prices[t0] + p.pool.reserve1 * prices[t1]
            if p.liquidity_usd < self.config.min_liquidity_usd:
                p.flags.append("illiquid")

        self._flag_outliers(pools, previous)

        for p in pools:
            for f in p.flags:
                issues.append(f"{f}:{p.pool.pool_id}")

        tradeable = sum(1 for p in pools if p.tradeable)
        if not pools or tradeable == 0:
            quality = DataQuality.UNRELIABLE
            issues.append("no_tradeable_pools")
        elif tradeable / len(pools) < self.config.min_tradeable_fraction:
            quality = DataQuality.UNRELIABLE
        elif tradeable < len(pools) or any(i.startswith(("invalid_pool", "duplicate_pool")) for i in issues):
            quality = DataQuality.DEGRADED
        else:
            quality = DataQuality.OK
        block = max((p.pool.block_number or 0 for p in pools), default=None) or None
        return self._finish(now, pools, prices, issues, quality, block)

    def _derive_prices(self, pools: list[PoolSnapshot]) -> dict[str, float]:
        """USD price per token, from the deepest pool vs the quote currency (assumed $1), then one hop out."""
        q = self.quote_currency
        prices: dict[str, float] = {q: 1.0}
        for _ in range(2):  # direct quote pools first, then tokens one hop away
            best: dict[str, tuple[float, float]] = {}
            for p in pools:
                for tok in (p.pool.token0, p.pool.token1):
                    other = p.pool.other(tok)
                    if tok in prices or other not in prices:
                        continue
                    _, r_other = p.pool.reserves_for(tok)
                    depth = r_other * prices[other]
                    px = p.pool.mid_price(tok) * prices[other]
                    if tok not in best or depth > best[tok][1]:
                        best[tok] = (px, depth)
            for tok, (px, _) in best.items():
                prices[tok] = px
        return prices

    def _flag_outliers(self, pools: list[PoolSnapshot], previous: MarketSnapshot | None) -> None:
        prev = {p.pool.pool_id: p.pool for p in previous.pools} if previous else {}
        for p in pools:
            old = prev.get(p.pool.pool_id)
            if old and old.token0 == p.pool.token0:
                a, b = old.mid_price(old.token0), p.pool.mid_price(p.pool.token0)
                if a > 0 and abs(b / a - 1) * 10_000 > self.config.outlier_jump_bps:
                    p.flags.append("outlier_jump")
        by_pair: dict[tuple[str, str], list[PoolSnapshot]] = {}
        for p in pools:
            if "stale" in p.flags:
                continue
            key = tuple(sorted((p.pool.token0, p.pool.token1)))
            by_pair.setdefault(key, []).append(p)  # type: ignore[arg-type]
        for (base, _), group in by_pair.items():
            if len(group) < 3:
                continue  # with two pools we cannot tell which one is the outlier
            mids = [g.pool.mid_price(base) for g in group]
            med = statistics.median(mids)
            for g, m in zip(group, mids):
                if med > 0 and abs(m / med - 1) * 10_000 > self.config.outlier_cross_bps:
                    g.flags.append("outlier_cross")

    def _finish(self, now, pools, prices, issues, quality, block) -> MarketSnapshot:
        digest = hashlib.sha256(json.dumps(
            {"t": now.isoformat(), "pools": [p.model_dump(mode="json") for p in pools]}, sort_keys=True
        ).encode()).hexdigest()[:12]
        return MarketSnapshot(
            snapshot_id=f"snap-{block or 0}-{digest}", taken_at=now, source=self.adapter.name,
            block_number=block, quote_currency=self.quote_currency, pools=pools, prices_usd=prices,
            quality=quality, issues=issues,
        )
