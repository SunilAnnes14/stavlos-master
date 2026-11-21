"""
Emergency Guardian: monitors open positions with FRESH executable exit quotes, net of fees
and gas, and drives exits through the idempotent ExitManager.

  loss >= warn (10%)        warn, monitor closely
  loss >= stop (5-20%)      attempt the configured exit (full, or partial fraction)
  loss >= escalation (20%)  still open: exit everything, PAUSE new trading, alert

A stop-loss here is an execution ATTEMPT at the next available price, not a guaranteed
price. Gaps through the threshold are reported at the actual fill.
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Literal

from pydantic import BaseModel

from src.alerting.models import AlertEvent, AlertSeverity, AlertTriggerType
from src.blockchain.adapter import DexAdapter, DexError
from src.blockchain.clock import Clock
from src.guardian.exit_machine import ExitManager
from src.portfolio.models import Position
from src.portfolio.store import PortfolioStore
from src.risk.kill_switch import KillSwitch
from src.settings.schema import TradingSettings

EventKind = Literal["MARK", "WARN", "STOP_TRIGGERED", "ESCALATED", "EXIT_SUBMITTED", "EXIT_PENDING", "EXIT_CONFIRMED",
                    "EXIT_PARTIAL", "EXIT_RETRY", "EXIT_FAILED", "MARK_UNAVAILABLE", "HALTED_SKIP", "CLOSED"]


class GuardianEvent(BaseModel):
    at: datetime
    position_id: str
    trade_id: str
    kind: EventKind
    loss_pct: float | None = None
    detail: str = ""


class EmergencyGuardian:
    def __init__(self, portfolio: PortfolioStore, exits: ExitManager, adapter: DexAdapter, kill_switch: KillSwitch,
                 settings_fn: Callable[[], TradingSettings], clock: Clock,
                 alert: Callable[[AlertEvent], None] | None = None):
        self.portfolio, self.exits, self.adapter, self.kill = portfolio, exits, adapter, kill_switch
        self.settings_fn, self.clock = settings_fn, clock
        self.alert = alert or (lambda e: None)

    def mark(self, pos: Position) -> tuple[float, float] | None:
        """(mark_value_usdc, loss_pct) from a fresh executable exit quote net of fees and gas."""
        if pos.quantity <= 0:
            return None
        try:
            q = self.adapter.get_quote(pos.exit_route, pos.quantity)
        except DexError:
            return None
        value = max(q.amount_out - q.gas_cost_usd, 0.0)
        basis = pos.open_cost_basis_usdc
        return value, (basis - value) / basis * 100 if basis > 0 else 0.0

    def _alert(self, pos: Position, trig: AlertTriggerType, sev: AlertSeverity, title: str, msg: str, **metrics) -> None:
        self.alert(AlertEvent(timestamp=self.clock.now(), pool_id=pos.position_id, project="stavlos-guardian",
                              symbol=pos.asset, chain="HSK Chain" if self.adapter.is_live else "simulated",
                              trigger_type=trig, severity=sev, title=title, message=msg, metrics=metrics))

    def run(self) -> list[GuardianEvent]:
        events: list[GuardianEvent] = []
        s = self.settings_fn()
        switch = self.kill.state()
        for pos in self.portfolio.list(active_only=True):
            events += self._run_position(pos, s, switch.allows_exits)
        return events

    def _run_position(self, pos: Position, s: TradingSettings, exits_allowed: bool) -> list[GuardianEvent]:
        now = self.clock.now()
        ev: list[GuardianEvent] = []

        def emit(kind, detail="", loss=None):
            ev.append(GuardianEvent(at=now, position_id=pos.position_id, trade_id=pos.trade_id, kind=kind,
                                    loss_pct=loss, detail=detail))
            pos.note(now, f"{kind} {detail}".strip())

        m = self.mark(pos)
        if m is None:
            if not pos.mark_unavailable:
                self._alert(pos, AlertTriggerType.MARK_UNAVAILABLE, AlertSeverity.WARNING, "Position mark unavailable",
                            "No fresh executable quote; no stop decision is made on unverified data.")
            pos.mark_unavailable = True
            emit("MARK_UNAVAILABLE", "no fresh executable exit quote; holding, alerting")
            loss = pos.last_loss_pct
        else:
            pos.mark_unavailable = False
            pos.last_mark_usdc, loss = m[0], m[1]
            pos.last_loss_pct = loss
            pos.max_loss_pct_seen = max(pos.max_loss_pct_seen, loss)
            emit("MARK", f"mark ${m[0]:.4f} vs basis ${pos.open_cost_basis_usdc:.4f}", loss)

        if m is not None and loss is not None:
            if loss >= s.warn_pct and pos.alert_level == "NONE":
                pos.alert_level = "WARN"
                emit("WARN", f"loss {loss:.2f}% >= warn {s.warn_pct}%: monitoring closely", loss)
                self._alert(pos, AlertTriggerType.LOSS_WARNING, AlertSeverity.WARNING, "Position loss warning",
                            f"{pos.asset} position down {loss:.2f}%", loss_pct=loss)
            if loss >= s.stop_loss_pct and pos.alert_level in ("NONE", "WARN") and pos.status == "OPEN":
                pos.alert_level = "STOP"
                escalate_now = loss >= s.escalation_pct
                full = s.exit_mode == "full" or escalate_now
                qty = pos.quantity if full else pos.quantity * s.partial_exit_fraction
                emit("STOP_TRIGGERED", f"loss {loss:.2f}% >= stop {s.stop_loss_pct}%: attempting "
                     f"{'full' if full else f'partial ({s.partial_exit_fraction:.0%})'} exit to {pos.exit_asset} "
                     "(an execution attempt, not a guaranteed price)", loss)
                self._alert(pos, AlertTriggerType.STOP_LOSS, AlertSeverity.CRITICAL, "Stop-loss triggered",
                            f"{pos.asset} down {loss:.2f}%; exiting", loss_pct=loss)
                pos.status = "EXITING"
                self.exits.request(pos, reason=f"stop_loss {loss:.2f}%", quantity=qty)
            if loss >= s.escalation_pct and pos.alert_level != "ESCALATED":
                pos.alert_level = "ESCALATED"
                self.kill.pause(f"Emergency Guardian: {pos.position_id} down {loss:.2f}% (>= {s.escalation_pct}%)",
                                "emergency_guardian")
                emit("ESCALATED", f"loss {loss:.2f}% >= escalation {s.escalation_pct}%: new trading PAUSED", loss)
                self._alert(pos, AlertTriggerType.GUARDIAN_ESCALATION, AlertSeverity.CRITICAL, "Guardian escalation",
                            f"{pos.asset} down {loss:.2f}% and still open; trading paused", loss_pct=loss)
                if pos.status in ("OPEN", "EXITING"):
                    active = self.exits.store.active_for(pos.position_id)
                    if active is None:
                        pos.status = "EXITING"
                        self.exits.request(pos, reason=f"escalation {loss:.2f}%", quantity=pos.quantity)

        # Partially exited position with nothing in flight: keep exiting the remainder.
        if pos.status == "EXITING" and self.exits.store.active_for(pos.position_id) is None and pos.quantity > 0:
            self.exits.request(pos, reason="continue exit (remainder)", quantity=pos.quantity)

        order = self.exits.store.active_for(pos.position_id)
        if order is not None:
            if not exits_allowed:
                emit("HALTED_SKIP", "trading HALTED: exit not executed; manual intervention required", loss)
            else:
                step = self.exits.step(order, pos)
                kind = {"submitted": "EXIT_SUBMITTED", "pending": "EXIT_PENDING", "confirmed": "EXIT_CONFIRMED",
                        "partial": "EXIT_PARTIAL", "retry": "EXIT_RETRY", "abandoned": "EXIT_FAILED",
                        "waiting": "EXIT_RETRY"}.get(step.outcome)
                if step.outcome in ("confirmed", "partial"):
                    o = step.order
                    pos.quantity = max(0.0, pos.quantity - o.sold_quantity)
                    pos.realized_proceeds_usdc += o.proceeds_usdc - o.gas_usd
                    emit(kind, f"sold {o.sold_quantity:.6f} {pos.asset} for {o.proceeds_usdc:.4f} {pos.exit_asset} "
                               f"(gas ${o.gas_usd:.4f}); {step.detail}", loss)
                    if pos.quantity <= 1e-9:
                        pos.status = "CLOSED"
                        pos.closed_at = now
                        pos.realized_pnl_usdc = pos.realized_proceeds_usdc - pos.entry_cost_usdc
                        pos.exit_reason = o.reason
                        emit("CLOSED", f"realized P&L ${pos.realized_pnl_usdc:+.4f} "
                                       f"({pos.realized_pnl_usdc / pos.entry_cost_usdc * 100:+.2f}%)", loss)
                    elif step.outcome == "confirmed" and s.exit_mode == "partial" and pos.alert_level == "STOP":
                        pos.status = "OPEN"  # planned partial exit done; remainder stays monitored
                elif step.outcome == "abandoned":
                    pos.status = "EXIT_FAILED"
                    self.kill.pause(f"exit failed for {pos.position_id}", "emergency_guardian")
                    emit("EXIT_FAILED", f"{step.detail}. Position stays OPEN; trading paused; manual action required", loss)
                    self._alert(pos, AlertTriggerType.EXIT_FAILED, AlertSeverity.CRITICAL, "Exit failed",
                                step.detail, attempts=step.order.attempts)
                elif kind:
                    emit(kind, step.detail, loss)
        self.portfolio.save(pos)
        return ev

    def manual_exit(self, position_id: str, reason: str = "manual exit") -> str:
        """Operator-requested exit (also re-arms an EXIT_FAILED position). Idempotent."""
        pos = self.portfolio.get(position_id)
        if pos is None or not pos.is_active:
            raise ValueError(f"no active position {position_id}")
        pos.status = "EXITING"
        order = self.exits.request(pos, reason=reason, quantity=pos.quantity)
        self.portfolio.save(pos)
        return order.exit_id
