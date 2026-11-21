"""Regression: the v1 CLI commands (ingest, score, backtest, alert) still run after the v2 changes."""
import shutil
from pathlib import Path

import pytest

import src.cli.alert as alert_cli
from src.cli.backtest import run_backtest_cli
from src.cli.ingest import run_ingestion
from src.cli.score import run_scorer
from src.ingestion.client import DeFiLlamaClient
from src.storage.database import DatabaseManager

YIELDS_DB = Path(__file__).resolve().parents[1] / "data" / "yields.db"


@pytest.fixture()
def db_copy(tmp_path):
    dst = tmp_path / "yields.db"
    shutil.copy(YIELDS_DB, dst)
    return dst


def test_v1_ingest_runs(tmp_path, monkeypatch):
    raw = [{"pool": "11111111-2222-3333-4444-555555555555", "chain": "Ethereum", "project": "aave-v3", "symbol": "USDC",
            "tvlUsd": 150_000_000.0, "apy": 4.2, "apyBase": 4.0, "apyReward": 0.2, "count": 400, "sigma": 0.1,
            "apyMean30d": 4.1}]
    monkeypatch.setattr(DeFiLlamaClient, "fetch_yield_pools_sync", lambda self: raw)
    summary = run_ingestion(db_path=tmp_path / "ingest.db")
    assert summary.success and summary.persisted_pools == 1


def test_v1_score_runs(db_copy, capsys):
    assert run_scorer(db_path=db_copy, limit=5) == 0
    assert "Score" in capsys.readouterr().out


def test_v1_backtest_runs(db_copy):
    assert run_backtest_cli(db_path=db_copy, days=60, output_json=True) == 0


def test_v1_alert_simulate_runs(db_copy, monkeypatch):
    monkeypatch.setattr(alert_cli, "DatabaseManager", lambda *a, **k: DatabaseManager(db_copy))
    assert alert_cli.run_alert_cli(simulate=True) == 0
