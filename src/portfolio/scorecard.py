"""
Scorecard computed purely from stored data: passports, exit orders, equity curve.
Reports losses, rejections and failures alongside gains. No metric is hidden.
"""
from __future__ import annotations

import json

from pydantic import BaseModel

from src.passport.counterfactual import CounterfactualSummary
from src.passport.store import PassportStore
from src.storage.database import DatabaseManager


class Scorecard(BaseModel):
    candidates: int
    trades_taken: int
    trades_rejected: int
    trades_expired: int
    failed_executions: int
    exit_attempt_failures: int
    closed_trades: int
    wins: int
    losses: int
    win_rate_pct: float | None
    net_pnl_usdc: float
    realized_pnl_usdc: float
    fees_usd: float
    gas_usd: float
    avg_slippage_bps: float | None
    max_drawdown_pct: float
    equity_start_usdc: float | None
    equity_now_usdc: float | None
    counterfactuals: CounterfactualSummary | None
    disclaimer: str = ("Paper-mode results on a synthetic replay unless stated otherwise. Past or simulated "
                       "performance does not predict future results; nothing here guarantees profit.")


def max_drawdown_pct(equity: list[float]) -> float:
    peak, mdd = float("-inf"), 0.0
    for e in equity:
        peak = max(peak, e)
        if peak > 0:
            mdd = max(mdd, (peak - e) / peak * 100)
    return mdd


def compute_scorecard(db: DatabaseManager, passports: PassportStore, cf: CounterfactualSummary | None = None) -> Scorecard:
    pp = passports.list(limit=100_000)
    taken = [p for p in pp if p.status in ("EXECUTED", "OPEN", "CLOSED", "EXIT_FAILED")]
    finished = [p for p in pp if p.outcome is not None]
    wins = [p for p in finished if p.outcome.realized_pnl_usdc > 0]
    slips = [e.slippage_bps for p in pp for e in p.execution if e.slippage_bps is not None]
    with db.get_connection() as conn:
        eq = [r["equity_usdc"] for r in conn.execute("SELECT equity_usdc FROM equity_curve ORDER BY at").fetchall()]
        exit_fail = 0
        for r in conn.execute("SELECT data_json FROM exit_orders").fetchall():
            exit_fail += len(json.loads(r["data_json"]).get("errors", []))
        start_row = conn.execute("SELECT value_json FROM kv_state WHERE key='starting_equity'").fetchone()
    start = float(start_row["value_json"]) if start_row else (eq[0] if eq else None)
    now = eq[-1] if eq else None
    return Scorecard(
        candidates=len(pp), trades_taken=len(taken),
        trades_rejected=sum(1 for p in pp if p.status == "REJECTED"),
        trades_expired=sum(1 for p in pp if p.status == "EXPIRED"),
        failed_executions=sum(1 for p in pp if p.status in ("EXECUTION_FAILED", "EXIT_FAILED")),
        exit_attempt_failures=exit_fail, closed_trades=len(finished), wins=len(wins), losses=len(finished) - len(wins),
        win_rate_pct=(len(wins) / len(finished) * 100) if finished else None,
        net_pnl_usdc=(now - start) if (now is not None and start is not None) else 0.0,
        realized_pnl_usdc=sum(p.outcome.realized_pnl_usdc for p in finished),
        fees_usd=sum(p.outcome.fees_usd for p in finished), gas_usd=sum(e.gas_usd for p in pp for e in p.execution),
        avg_slippage_bps=(sum(slips) / len(slips)) if slips else None,
        max_drawdown_pct=max_drawdown_pct(([start] if start is not None else []) + eq),
        equity_start_usdc=start, equity_now_usdc=now, counterfactuals=cf)
