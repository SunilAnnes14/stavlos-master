"""
FastAPI Routes for AI Chain Optimizer Agent.
Provides endpoints for autonomous yield analysis, transfer simulation, and preparing
rotation plans that the user signs in their own wallet.
"""
from typing import Any
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from src.agent.chain_optimizer import ChainOptimizerAgent
from src.lending.service import PlanError
from src.storage.database import DatabaseManager

router = APIRouter(prefix="/agent", tags=["agent"])
agent_instance = ChainOptimizerAgent(DatabaseManager())


class SimulateRequest(BaseModel):
    source_chain: str = Field(default="Ethereum")
    destination_chain: str = Field(default="Arbitrum")
    token: str = Field(default="USDC")
    amount: float = Field(default=10_000.0, ge=1.0)


class RotationPlanRequest(BaseModel):
    wallet_address: str
    source_chain: str
    amount: float = Field(..., gt=0)
    destination_chain: str | None = Field(default=None, description="Defaults to the agent's best executable chain")
    withdraw_from_source_market: bool = False
    deposit_on_destination: bool = True


@router.get("/analyze")
def analyze_chains(
    symbol: str | None = Query(default=None, description="Optional symbol filter e.g. USDC, USDT"),
    min_tvl: float = Query(default=20_000_000.0, description="Minimum TVL"),
) -> dict[str, Any]:
    """
    Returns the agent's evaluation of the best performing chain and competitive breakdown.
    """
    res = agent_instance.analyze_chains(symbol=symbol, min_tvl=min_tvl)
    return res.model_dump(mode="json")


@router.post("/simulate")
def simulate_rotation(payload: SimulateRequest) -> dict[str, Any]:
    """
    Simulates rotating stablecoins from source to destination chain.
    Calculates gas, bridge fees, APY gain, and payback period.
    """
    sim = agent_instance.simulate_transfer(
        source_chain=payload.source_chain,
        destination_chain=payload.destination_chain,
        token=payload.token,
        amount=payload.amount,
    )
    return sim.model_dump(mode="json")


@router.post("/plans/rotation")
def prepare_rotation(payload: RotationPlanRequest) -> dict[str, Any]:
    """
    Prepares an unsigned CCTP bridge + lending plan. Nothing executes until the user
    signs each step in their wallet and submits the hash to /lending/plans/{id}/steps/{i}.
    """
    try:
        plan = agent_instance.prepare_rotation(
            wallet_address=payload.wallet_address,
            source_chain=payload.source_chain,
            amount=payload.amount,
            destination_chain=payload.destination_chain,
            withdraw_from_source_market=payload.withdraw_from_source_market,
            deposit_on_destination=payload.deposit_on_destination,
        )
    except PlanError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return plan.model_dump(mode="json")
