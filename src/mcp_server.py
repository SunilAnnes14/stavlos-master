"""
Model Context Protocol (MCP) Server for Stavlos Quant Yield Engine.

Lets AI agents analyze cross-chain stablecoin yields, find the best performing chain,
and PREPARE rotations and lending deposits. There is deliberately no execution tool:
an AI client cannot move funds. Every plan returns a signing_url where the user reviews
and signs each step in their own wallet ("with the user's consent alone").
"""
import sys
import os
from typing import Any

# Ensure project root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from mcp.server.fastmcp import FastMCP
from src.agent.chain_optimizer import ChainOptimizerAgent
from src.lending.networks import get_network_mode, list_deployments
from src.lending.service import LendingService, PlanError

mcp = FastMCP(
    "stavlos-yield-optimizer",
    instructions=(
        "Stavlos analyzes stablecoin yields and prepares non-custodial USDC rotations and "
        "lending deposits. You cannot execute transactions. After preparing a plan, give the "
        "user its signing_url and tell them they must review and sign each step in their own "
        "wallet. Never claim funds have moved unless get_plan_status reports confirmed steps."
    ),
)

agent = ChainOptimizerAgent()
lending: LendingService = agent.lending


def _plan_result(fn, *args, **kwargs) -> dict[str, Any]:
    try:
        return fn(*args, **kwargs).model_dump(mode="json")
    except PlanError as e:
        return {"error": str(e)}


# ─── Analysis ───

@mcp.tool()
def analyze_chains_yield(symbol: str = "USDC", min_tvl: float = 20_000_000.0) -> dict[str, Any]:
    """
    Analyzes and compares stablecoin yield metrics across supported blockchains
    (Ethereum, Arbitrum, Optimism, Base, Solana).
    Returns rankings, TVL depth, risk scores, and the top recommended pool on each chain.
    """
    return agent.analyze_chains(symbol=symbol, min_tvl=min_tvl).model_dump(mode="json")


@mcp.tool()
def get_best_performing_chain(symbol: str = "USDC") -> dict[str, Any]:
    """
    Determines the single best performing blockchain for stablecoin yield allocation,
    combining risk-adjusted score, TVL depth, consensus security tier, and APY.
    Also reports the best chain that Stavlos can actually route USDC to and lend on.
    """
    analysis = agent.analyze_chains(symbol=symbol)
    try:
        executable = agent.best_executable_chain(symbol)
    except PlanError:
        executable = None
    return {
        "best_chain": analysis.best_chain,
        "best_pool": analysis.best_pool_name,
        "headline_apy": analysis.best_pool_apy,
        "risk_score": analysis.best_pool_score,
        "quant_rationale": analysis.quant_rationale,
        "best_executable_chain": executable,
    }


@mcp.tool()
def simulate_stablecoin_transfer(
    source_chain: str,
    destination_chain: str,
    token: str = "USDC",
    amount: float = 10_000.0,
) -> dict[str, Any]:
    """
    Simulates a cross-chain transfer of stablecoins from source_chain to destination_chain.
    Calculates gas costs, bridge fees, yield delta, and break-even payback days.
    """
    return agent.simulate_transfer(source_chain, destination_chain, token, amount).model_dump(mode="json")


# ─── Lending ───

@mcp.tool()
def list_lending_markets() -> dict[str, Any]:
    """
    Lists the USDC lending markets users can lend into (Aave v3 / Compound III per chain),
    with live on-chain supply APR/APY. network_mode says whether these are testnets.
    """
    return {
        "network_mode": get_network_mode(),
        "markets": [m.model_dump(mode="json") for m in lending.list_markets()],
    }


@mcp.tool()
def get_lending_positions(wallet_address: str) -> dict[str, Any]:
    """
    Returns a wallet's USDC lending positions on every supported chain: supplied balance
    (principal + accrued interest), lifetime interest earned, live APY and projected annual interest.
    """
    try:
        positions = lending.get_positions(wallet_address)
    except ValueError as e:
        return {"error": str(e)}
    return {"wallet": wallet_address, "positions": [p.model_dump(mode="json") for p in positions]}


@mcp.tool()
def prepare_lending_deposit(wallet_address: str, chain: str, amount: float) -> dict[str, Any]:
    """
    Prepares (does NOT execute) an unsigned plan to lend `amount` USDC on `chain`'s lending
    market. Returns a signing_url the user must open to approve and sign in their wallet.
    """
    return _plan_result(lending.plan_deposit, wallet_address, chain, amount)


@mcp.tool()
def prepare_lending_withdrawal(wallet_address: str, chain: str, amount: float = 0.0) -> dict[str, Any]:
    """
    Prepares (does NOT execute) an unsigned plan to withdraw lent USDC plus interest on `chain`.
    amount=0 withdraws the entire balance. The user signs via the returned signing_url.
    """
    return _plan_result(lending.plan_withdraw, wallet_address, chain, amount or None)


@mcp.tool()
def prepare_stablecoin_rotation(
    wallet_address: str,
    source_chain: str,
    amount: float,
    destination_chain: str = "",
    withdraw_from_source_market: bool = False,
    deposit_on_destination: bool = True,
) -> dict[str, Any]:
    """
    Prepares (does NOT execute) a plan to move USDC to the best performing chain via
    Circle CCTP and lend it there. destination_chain defaults to the agent's top
    executable pick. Includes the friction/payback simulation. The user must review
    and sign every step themselves at the returned signing_url.
    """
    return _plan_result(
        agent.prepare_rotation,
        wallet_address=wallet_address,
        source_chain=source_chain,
        amount=amount,
        destination_chain=destination_chain or None,
        withdraw_from_source_market=withdraw_from_source_market,
        deposit_on_destination=deposit_on_destination,
    )


@mcp.tool()
def get_plan_status(plan_id: str) -> dict[str, Any]:
    """
    Returns a plan's live progress. Re-verifies submitted transactions on chain and polls
    Circle's attestation service for bridge steps. Only 'confirmed' steps have happened.
    """
    return _plan_result(lending.get_plan, plan_id)


# ─── v2 trading agent: read-only tools + proposal-only controls ───
# There is no MCP tool that confirms a proposal, signs, submits, or arms live mode.
# Proposals must be confirmed by the user in the dashboard or via the copilot confirm step.

def _rt():
    from src.runtime.service import get_runtime
    return get_runtime()


def _copilot_tools():
    from src.copilot.actions import ActionStore
    from src.copilot.tools import CopilotTools
    rt = _rt()
    return CopilotTools(rt, ActionStore(rt.loop.db))


@mcp.tool()
def trading_status() -> dict[str, Any]:
    """v2 trading agent status: PAPER/LIVE mode, kill switch, venue, replay position."""
    rt = _rt()
    from src.execution.paper import PaperExecutor
    return {"mode": "PAPER" if isinstance(rt.loop.executor, PaperExecutor) else "LIVE", "venue": rt.venue,
            "switch": rt.loop.kill.state().model_dump(), "replay": rt.replay_position()}


@mcp.tool()
def trading_portfolio() -> dict[str, Any]:
    """Positions and P&L (marked at executable exit quotes, net of fees)."""
    t = _copilot_tools()
    return {**t.get_pnl(), **t.get_positions()}


@mcp.tool()
def trading_opportunities() -> dict[str, Any]:
    """Latest scan: regime and candidates with net-after-cost numbers."""
    return _copilot_tools().list_opportunities()


@mcp.tool()
def list_trade_passports(status: str = "") -> dict[str, Any]:
    """Recent Trade Passports (every candidate, including rejected ones)."""
    return _copilot_tools().list_trades(status or None)


@mcp.tool()
def explain_trade(trade_id: str) -> dict[str, Any]:
    """Why a trade was taken, rejected or closed, from its Trade Passport."""
    return _copilot_tools().explain_trade(trade_id)


@mcp.tool()
def verify_trade_passport(trade_id: str) -> dict[str, Any]:
    """Recompute a passport's sha256 evidence hash and event chain."""
    return _rt().loop.passports.verify(trade_id.upper()).model_dump()


@mcp.tool()
def trading_scorecard() -> dict[str, Any]:
    """Net P&L after costs, drawdown, win rate, rejections, counterfactual losses avoided / profit missed."""
    return _copilot_tools().get_scorecard()


@mcp.tool()
def propose_trading_settings_change(changes: dict[str, Any], reason: str = "") -> dict[str, Any]:
    """
    PROPOSE (does not apply) a settings change: position_size_usdc, max_trades_per_hour, risk_appetite,
    target_assets, stop_loss_pct, exit_mode. Validated against hard limits. The user must confirm it in
    the dashboard. This tool cannot confirm.
    """
    return _copilot_tools().propose_settings_change(changes, reason, actor="mcp")


@mcp.tool()
def propose_trading_pause(reason: str = "requested via MCP") -> dict[str, Any]:
    """PROPOSE pausing new trades (exits keep running). The user must confirm in the dashboard."""
    return _copilot_tools().propose_pause(reason, actor="mcp")


@mcp.resource("stavlos://chains/supported")
def get_supported_chains() -> str:
    """Returns the monitored chains, security tiers, and executable lending routes."""
    routes = "\n".join(
        f"- {d.key}: {d.display_name} (chain id {d.chain_id}), lends via {d.market.protocol}"
        for d in list_deployments()
    )
    return (
        "Analyzed chains:\n"
        "1. Ethereum (Tier 1 - L1 Settlement & Consensus Anchor)\n"
        "2. Arbitrum (Tier 2 - Nitro Optimistic Rollup)\n"
        "3. Optimism (Tier 2 - OP Stack Rollup)\n"
        "4. Base (Tier 2 - OP Stack Rollup, Coinbase Sequencer)\n"
        "5. Solana (Tier 3 - Monolithic Proof of History; analysis only, not executable)\n\n"
        f"Executable USDC routes ({get_network_mode()}):\n{routes}"
    )


if __name__ == "__main__":
    mcp.run()
