"""
Mark-to-market portfolio view.

Holdings are valued at EXECUTABLE exit quotes (what we would actually receive after fees,
price impact and gas), not at mid prices. P&L today = equity now - equity at start of day,
so it includes realized AND unrealized results.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Callable

from pydantic import BaseModel

from src.portfolio.models import Position
from src.portfolio.store import PortfolioStore


class HoldingView(BaseModel):
    token: str
    quantity: float
    value_usdc: float | None        # executable exit value; None if no fresh quote
    mid_value_usdc: float | None = None


class PositionView(BaseModel):
    position: Position
    mark_usdc: float | None
    unrealized_pnl_usdc: float | None
    loss_pct: float | None


class PortfolioView(BaseModel):
    at: datetime
    mode: str
    cash_usdc: float
    holdings: list[HoldingView]
    positions: list[PositionView]
    closed_positions: int
    equity_usdc: float
    starting_equity_usdc: float
    start_of_day_equity_usdc: float
    pnl_today_usdc: float
    total_pnl_usdc: float
    unrealized_pnl_usdc: float
    realized_pnl_usdc: float
    valuation_warnings: list[str]


# token, qty -> (executable value, mid value) or None
Valuer = Callable[[str, float], tuple[float, float] | None]


class PortfolioService:
    def __init__(self, store: PortfolioStore, balances: Callable[[], dict[str, float]], valuer: Valuer, mode: str,
                 base: str = "USDC"):
        self.store, self.balances, self.valuer, self.mode, self.base = store, balances, valuer, mode, base

    def _kv(self, key: str):
        with self.store.db.get_connection() as conn:
            row = conn.execute("SELECT value_json FROM kv_state WHERE key=?", (key,)).fetchone()
        return json.loads(row["value_json"]) if row else None

    def _set_kv(self, key: str, value, at: datetime) -> None:
        with self.store.db.get_connection() as conn:
            conn.execute("INSERT INTO kv_state(key, value_json, updated_at) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                         "value_json=excluded.value_json, updated_at=excluded.updated_at", (key, json.dumps(value), at.isoformat()))
            conn.commit()

    def set_starting_equity(self, equity: float, at: datetime) -> None:
        if self._kv("starting_equity") is None:
            self._set_kv("starting_equity", equity, at)

    def view(self, at: datetime) -> PortfolioView:
        bals = self.balances()
        warnings: list[str] = []
        cash = bals.get(self.base, 0.0)
        holdings, equity = [], cash
        for tok, qty in sorted(bals.items()):
            if tok == self.base or qty <= 1e-12:
                continue
            v = self.valuer(tok, qty)
            if v is None:
                warnings.append(f"{tok}: no fresh executable quote; valued at last position mark")
                last = sum((p.last_mark_usdc or 0.0) for p in self.store.list(active_only=True) if p.asset == tok)
                holdings.append(HoldingView(token=tok, quantity=qty, value_usdc=None))
                equity += last
            else:
                holdings.append(HoldingView(token=tok, quantity=qty, value_usdc=v[0], mid_value_usdc=v[1]))
                equity += v[0]
        pviews, unrealized = [], 0.0
        all_pos = self.store.list()
        for p in all_pos:
            if not p.is_active:
                continue
            v = self.valuer(p.asset, p.quantity) if p.quantity > 0 else (0.0, 0.0)
            mark = v[0] if v else p.last_mark_usdc
            upnl = None if mark is None else mark + p.realized_proceeds_usdc - p.entry_cost_usdc
            if upnl is not None:
                unrealized += upnl
            loss = None if mark is None or p.open_cost_basis_usdc <= 0 else (p.open_cost_basis_usdc - mark) / p.open_cost_basis_usdc * 100
            pviews.append(PositionView(position=p, mark_usdc=mark, unrealized_pnl_usdc=upnl, loss_pct=loss))

        start = self._kv("starting_equity")
        if start is None:
            self.set_starting_equity(equity, at)
            start = equity
        day = self._kv("day_start")
        if day is None or day.get("date") != at.date().isoformat():
            day = {"date": at.date().isoformat(), "equity": equity}  # new UTC day: reset the baseline
            self._set_kv("day_start", day, at)
        total = equity - start
        return PortfolioView(
            at=at, mode=self.mode, cash_usdc=cash, holdings=holdings, positions=pviews,
            closed_positions=sum(1 for p in all_pos if p.status == "CLOSED"), equity_usdc=equity,
            starting_equity_usdc=start, start_of_day_equity_usdc=day["equity"], pnl_today_usdc=equity - day["equity"],
            total_pnl_usdc=total, unrealized_pnl_usdc=unrealized, realized_pnl_usdc=total - unrealized,
            valuation_warnings=warnings)
