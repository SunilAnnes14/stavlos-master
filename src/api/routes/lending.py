"""
FastAPI Routes for non-custodial USDC lending.
Markets and positions are read live from chain. Plans contain unsigned transactions;
the backend only records a step after verifying the user's signed transaction on chain.
"""
from typing import Any
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from src.lending.networks import get_network_mode
from src.lending.service import LendingService, PlanError
from src.api.routes.agent import agent_instance

router = APIRouter(prefix="/lending", tags=["lending"])


def _service() -> LendingService:
    return agent_instance.lending


class DepositPlanRequest(BaseModel):
    wallet_address: str
    chain: str
    amount: float = Field(..., gt=0)


class WithdrawPlanRequest(BaseModel):
    wallet_address: str
    chain: str
    amount: float | None = Field(default=None, gt=0, description="Omit to withdraw the full balance")


class SubmitStepRequest(BaseModel):
    tx_hash: str


def _run(fn, *args) -> dict[str, Any]:
    try:
        return fn(*args).model_dump(mode="json")
    except PlanError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/markets")
def list_markets() -> dict[str, Any]:
    """Live supply rates for each chain's USDC lending market."""
    return {
        "network_mode": get_network_mode(),
        "markets": [m.model_dump(mode="json") for m in _service().list_markets()],
    }


@router.get("/positions/{wallet_address}")
def get_positions(wallet_address: str) -> dict[str, Any]:
    """Supplied balance, lifetime interest earned and projected interest per chain."""
    try:
        positions = _service().get_positions(wallet_address)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"wallet": wallet_address, "positions": [p.model_dump(mode="json") for p in positions]}


@router.post("/plans/deposit")
def plan_deposit(payload: DepositPlanRequest) -> dict[str, Any]:
    return _run(_service().plan_deposit, payload.wallet_address, payload.chain, payload.amount)


@router.post("/plans/withdraw")
def plan_withdraw(payload: WithdrawPlanRequest) -> dict[str, Any]:
    return _run(_service().plan_withdraw, payload.wallet_address, payload.chain, payload.amount)


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str) -> dict[str, Any]:
    """Plan status; re-verifies pending transactions and polls CCTP attestations."""
    return _run(_service().get_plan, plan_id)


@router.post("/plans/{plan_id}/steps/{step_index}")
def submit_step(plan_id: str, step_index: int, payload: SubmitStepRequest) -> dict[str, Any]:
    """Records the hash of a step the user signed; verified against the chain before acceptance."""
    return _run(_service().submit_step, plan_id, step_index, payload.tx_hash)
