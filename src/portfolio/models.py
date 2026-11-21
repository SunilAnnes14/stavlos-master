"""Portfolio models: directional positions opened by approved trades."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.blockchain.models import Route

PositionStatus = Literal["OPEN", "EXITING", "CLOSED", "EXIT_FAILED"]
AlertLevel = Literal["NONE", "WARN", "STOP", "ESCALATED"]


class Position(BaseModel):
    position_id: str
    trade_id: str
    asset: str
    quantity: float = Field(ge=0)           # currently held
    initial_quantity: float = Field(gt=0)
    entry_cost_usdc: float = Field(gt=0)    # USDC spent, including entry gas
    opened_at: datetime
    status: PositionStatus = "OPEN"
    exit_route: Route
    exit_asset: str = "USDC"
    alert_level: AlertLevel = "NONE"
    realized_proceeds_usdc: float = 0.0     # exit proceeds net of exit gas
    realized_pnl_usdc: float | None = None
    closed_at: datetime | None = None
    exit_reason: str | None = None
    last_mark_usdc: float | None = None
    last_loss_pct: float | None = None
    max_loss_pct_seen: float = 0.0
    mark_unavailable: bool = False
    history: list[str] = Field(default_factory=list)

    @property
    def open_cost_basis_usdc(self) -> float:
        """Cost basis attributable to the quantity still held."""
        return self.entry_cost_usdc * (self.quantity / self.initial_quantity)

    @property
    def is_active(self) -> bool:
        return self.status in ("OPEN", "EXITING", "EXIT_FAILED")

    def note(self, at: datetime, msg: str) -> None:
        self.history.append(f"{at.isoformat()} {msg}")
