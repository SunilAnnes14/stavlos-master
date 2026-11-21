"""Trade Passport: the complete, verifiable story of every candidate trade, including rejected ones."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.agents.schemas import CommitteeReport
from src.risk.guardian import RiskVerdict
from src.risk.pretrade import PreTradeResult
from src.trading.models import Opportunity, StrategyRef
from src.trading.regime import RegimeState

PassportStatus = Literal["CANDIDATE", "REJECTED", "EXPIRED", "APPROVED", "EXECUTED", "EXECUTION_FAILED",
                         "OPEN", "CLOSED", "EXIT_FAILED"]


class ExecutionEvidence(BaseModel):
    side: Literal["entry", "exit", "atomic"]
    at: datetime
    mode: str
    status: str
    tx_hash: str | None = None
    amount_in: float = 0.0
    amount_out: float = 0.0
    gas_usd: float = 0.0
    verified: bool = False
    slippage_bps: float | None = None   # actual fill vs the fresh pre-trade quote
    notes: list[str] = Field(default_factory=list)


class Outcome(BaseModel):
    realized_pnl_usdc: float
    return_pct: float
    fees_usd: float
    gas_usd: float
    exit_reason: str | None = None
    closed_at: datetime | None = None
    max_loss_pct_seen: float | None = None
    slippage_bps: float | None = None


class Counterfactual(BaseModel):
    evaluated_at: datetime
    method: str
    would_have_pnl_usdc: float
    note: str


class TradePassport(BaseModel):
    trade_id: str
    status: PassportStatus
    created_at: datetime
    updated_at: datetime
    mode: str
    kind: str
    strategy: StrategyRef
    decision_summary: str = ""
    opportunity: Opportunity
    snapshot: dict[str, Any]                 # compact snapshot + full reserves of the route's pools
    regime: RegimeState
    facts: dict[str, Any] = Field(default_factory=dict)
    committee: CommitteeReport | None = None
    risk_verdict: RiskVerdict | None = None
    pretrade: PreTradeResult | None = None
    execution: list[ExecutionEvidence] = Field(default_factory=list)
    position_id: str | None = None
    outcome: Outcome | None = None
    counterfactual: Counterfactual | None = None
    timeline: list[str] = Field(default_factory=list)
    evidence_hash: str = ""
