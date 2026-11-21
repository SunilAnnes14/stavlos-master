"""
FastAPI Analytical Gateway Main Entrypoint.
Provides stablecoin yield rankings, time-series, backtesting, and non-custodial lending plans.
The backend never holds keys or signs: it prepares unsigned transactions and verifies what users sign.
"""
from datetime import datetime, timezone
import logging
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routes import agent, backtest, lending, pools, trading
from src.storage.database import DatabaseManager
from src.storage.repository import YieldRepository

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("api_gateway")

app = FastAPI(
    title="Stavlos AI API (v1 yield optimizer + v2 risk-first trading agent)",
    description=(
        "REST API for tracking, risk-scoring and simulating cross-chain stablecoin yields, "
        "and for preparing non-custodial USDC lending and CCTP rotation plans (user-signed). "
        "v2 adds a risk-first DEX trading agent: PAPER by default; a gated live path with a "
        "server-side signer exists but is disarmed unless explicitly configured."
    ),
    version="2.0.0",
)

# Configure CORS for Next.js frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "*"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# Mount Route Handlers under /api/v1
app.include_router(pools.router, prefix="/api/v1")
app.include_router(backtest.router, prefix="/api/v1")
app.include_router(agent.router, prefix="/api/v1")
app.include_router(lending.router, prefix="/api/v1")
app.include_router(trading.router, prefix="/api/v1")


@app.get("/api/v1/health", tags=["system"])
def health_check() -> dict:
    """Returns system status, active database counts, and latest data timestamp."""
    try:
        repo = YieldRepository(DatabaseManager())
        pool_count = repo.get_pool_count()
        snap_count = repo.get_snapshot_count()
        latest_snaps = repo.get_latest_snapshots()
        latest_ts = latest_snaps[0]["timestamp"] if latest_snaps else None

        return {
            "status": "healthy",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "environment": "production-simulation",
            "execution_capability": "v1 lending: non-custodial (user-signed plans only); "
                                    "v2 trading: PAPER by default, live execution gated and capped",
            "monitored_pools": pool_count,
            "historical_snapshots": snap_count,
            "latest_data_point": latest_ts,
        }
    except Exception as e:
        logger.error("Health check error: %s", e)
        return {
            "status": "degraded",
            "error": str(e),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }


@app.get("/", tags=["system"])
def root_info() -> dict:
    return {
        "project": "Cross-Chain Stablecoin Yield Optimizer",
        "docs_url": "/docs",
        "api_v1": "/api/v1",
        "health": "/api/v1/health",
        "ranked_pools": "/api/v1/pools/ranked",
        "backtest_run": "/api/v1/backtest/run",
        "lending_markets": "/api/v1/lending/markets",
        "trading_v2": "/api/v1/trading/status",
        "disclaimer": ("v1 lending plans move funds only when the user signs in their own wallet. v2 trading runs in "
                       "PAPER mode by default; live execution is a separate, gated and capped path."),
    }
