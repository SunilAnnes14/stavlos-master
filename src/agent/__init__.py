"""
Stavlos Autonomous Chain Optimizer Agent.
Analyzes cross-chain stablecoin yields, identifies the best performing chain,
and prepares rotation plans that only the user's own wallet can sign.
"""
from src.agent.chain_optimizer import ChainOptimizerAgent

__all__ = ["ChainOptimizerAgent"]
