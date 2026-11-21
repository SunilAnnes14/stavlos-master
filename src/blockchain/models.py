"""
Chain-agnostic DEX data models.

Amounts are human token units (floats) inside the simulator. Adapters that talk to a real
chain convert to and from integer base units using each token's decimals.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,12}$")


def sanitize_symbol(raw: object) -> str:
    """Token symbols come from untrusted metadata. Allow only [A-Z0-9]{1,12}, else reject."""
    s = str(raw).strip().upper()
    if not SYMBOL_RE.match(s):
        raise ValueError(f"invalid token symbol {s[:20]!r}")
    return s


class Token(BaseModel):
    model_config = ConfigDict(frozen=True)
    symbol: str
    address: str
    decimals: int = Field(default=18, ge=0, le=36)

    @field_validator("symbol", mode="before")
    @classmethod
    def _clean_symbol(cls, v: object) -> str:
        return sanitize_symbol(v)


class PoolState(BaseModel):
    """A validated constant-product pool observation."""
    model_config = ConfigDict(frozen=True, extra="ignore")

    pool_id: str = Field(min_length=1, max_length=80)
    dex: str = Field(min_length=1, max_length=40)
    token0: str
    token1: str
    reserve0: float = Field(gt=0)
    reserve1: float = Field(gt=0)
    fee_bps: int = Field(ge=0, le=1000)
    observed_at: datetime
    block_number: int | None = None
    volume_24h_usd: float | None = Field(default=None, ge=0)

    @field_validator("token0", "token1", mode="before")
    @classmethod
    def _clean_tokens(cls, v: object) -> str:
        return sanitize_symbol(v)

    @model_validator(mode="after")
    def _distinct(self) -> "PoolState":
        if self.token0 == self.token1:
            raise ValueError("pool tokens must differ")
        return self

    def has(self, token: str) -> bool:
        return token in (self.token0, self.token1)

    def other(self, token: str) -> str:
        if token == self.token0:
            return self.token1
        if token == self.token1:
            return self.token0
        raise KeyError(f"{token} not in pool {self.pool_id}")

    def reserves_for(self, token_in: str) -> tuple[float, float]:
        if token_in == self.token0:
            return self.reserve0, self.reserve1
        if token_in == self.token1:
            return self.reserve1, self.reserve0
        raise KeyError(f"{token_in} not in pool {self.pool_id}")

    def mid_price(self, token_in: str) -> float:
        """Units of the other token per 1 unit of token_in, at the pool's mid price."""
        r_in, r_out = self.reserves_for(token_in)
        return r_out / r_in


class Hop(BaseModel):
    model_config = ConfigDict(frozen=True)
    pool_id: str
    token_in: str
    token_out: str


class Route(BaseModel):
    model_config = ConfigDict(frozen=True)
    hops: list[Hop] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def _connected(self) -> "Route":
        for a, b in zip(self.hops, self.hops[1:]):
            if a.token_out != b.token_in:
                raise ValueError("route hops are not connected")
        return self

    @property
    def token_in(self) -> str:
        return self.hops[0].token_in

    @property
    def token_out(self) -> str:
        return self.hops[-1].token_out

    def label(self) -> str:
        return " → ".join([self.hops[0].token_in] + [h.token_out for h in self.hops])


class Quote(BaseModel):
    """Executable quote. All *_out amounts are in route.token_out units."""
    route: Route
    amount_in: float = Field(gt=0)
    amount_out: float = Field(ge=0)          # after LP fees and price impact (executable)
    amount_out_no_fee: float = Field(ge=0)   # with price impact, without LP fees
    amount_out_mid: float = Field(ge=0)      # at mid prices: no fee, no impact
    price_impact_bps: float
    gas_cost_usd: float = Field(ge=0)
    quoted_at: datetime
    block_number: int | None = None
    source: str


class SwapRequest(BaseModel):
    route: Route
    amount_in: float = Field(gt=0)
    min_amount_out: float = Field(gt=0)  # every swap MUST carry a minimum output
    deadline: datetime                    # and a deadline
    recipient: str
    client_order_id: str = Field(min_length=1, max_length=96)


class SwapSimulation(BaseModel):
    ok: bool
    quote: Quote | None = None
    reason: str | None = None


class SwapReceipt(BaseModel):
    tx_hash: str
    status: Literal["success", "reverted"]
    client_order_id: str
    amount_in: float = Field(ge=0)   # actually spent (may be < requested on a partial fill)
    amount_out: float = Field(ge=0)
    token_in: str
    token_out: str
    gas_cost_usd: float = Field(ge=0)
    block_number: int | None = None
    timestamp: datetime
    revert_reason: str | None = None
