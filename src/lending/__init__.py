"""
Non-custodial stablecoin lending: route USDC across chains with Circle CCTP and lend it
into established money markets (Aave v3 / Compound III). Only the user's wallet signs.
"""
from src.lending.service import LendingService, PlanError

__all__ = ["LendingService", "PlanError"]
