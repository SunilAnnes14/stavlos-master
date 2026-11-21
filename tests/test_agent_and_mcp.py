"""
Tests for Chain Yield Optimizer Agent and Model Context Protocol (MCP) Server.
Verifies autonomous chain analysis and strict human consent enforcement.
"""
import pytest
from fastapi.testclient import TestClient

from src.agent.chain_optimizer import ChainOptimizerAgent
from src.api.main import app
from src.mcp_server import (
    analyze_chains_yield,
    get_best_performing_chain,
    simulate_stablecoin_transfer,
    prepare_stablecoin_rotation,
)
import src.mcp_server as mcp_server


@pytest.fixture
def agent():
    return ChainOptimizerAgent()


@pytest.fixture
def client():
    return TestClient(app)


def test_agent_analyze_chains(agent):
    res = agent.analyze_chains(symbol="USDC")
    assert res.best_chain is not None
    assert len(res.chains) > 0
    assert res.best_pool_score >= 0.0
    assert "best performing" in res.quant_rationale.lower() or len(res.quant_rationale) > 10


def test_agent_simulate_transfer(agent):
    sim = agent.simulate_transfer(
        source_chain="Ethereum",
        destination_chain="Arbitrum",
        token="USDC",
        amount=50_000.0,
    )
    assert sim.source_chain == "Ethereum"
    assert sim.destination_chain == "Arbitrum"
    assert sim.amount == 50_000.0
    assert sim.total_friction_usd > 0
    assert sim.bridge_fee_usd == 50_000.0 * 0.0005


def test_agent_has_no_signing_path(agent):
    # The agent can only prepare plans; the old boolean-consent execution is gone.
    assert not hasattr(agent, "execute_transfer_with_user_consent")
    assert not hasattr(mcp_server, "execute_chain_transfer")


def test_api_agent_endpoints(client):
    # 1. Analyze
    r_an = client.get("/api/v1/agent/analyze?symbol=USDC")
    assert r_an.status_code == 200
    data_an = r_an.json()
    assert "best_chain" in data_an
    assert "chains" in data_an

    # 2. Simulate
    r_sim = client.post(
        "/api/v1/agent/simulate",
        json={
            "source_chain": "Ethereum",
            "destination_chain": "Arbitrum",
            "token": "USDC",
            "amount": 10000.0,
        },
    )
    assert r_sim.status_code == 200
    data_sim = r_sim.json()
    assert "total_friction_usd" in data_sim

    # 3. Old execute endpoint no longer exists
    assert client.post("/api/v1/agent/execute", json={"auth_id": "x", "user_consent": True}).status_code == 404


def test_mcp_tools():
    # Verify MCP tools return valid dicts
    chains = analyze_chains_yield()
    assert "best_chain" in chains

    best = get_best_performing_chain()
    assert "best_chain" in best
    assert "headline_apy" in best

    sim = simulate_stablecoin_transfer("Ethereum", "Arbitrum", "USDC", 20000.0)
    assert sim["source_chain"] == "Ethereum"

    bad = prepare_stablecoin_rotation("not-an-address", "Ethereum", 10.0, "Arbitrum")
    assert "error" in bad
