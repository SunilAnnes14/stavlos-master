"""
Scripted end-to-end demo: no network, no API keys (LLM stub mode), PAPER mode.

    python -m src.cli.demo --replay

Story: (1) configure → (2) discover → (3) debate → (4) a trade that looks attractive before
costs is REJECTED, with the Passport explaining why → (5) an approved trade executes in paper
mode → (6) the price drops and the Emergency Guardian exits → (7) Passport + scorecard.
The script checks each story beat and exits non-zero if the system behaved differently.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from src.blockchain.replay import ReplayAdapter
from src.runtime.loop import TradingLoop
from src.runtime.service import DEFAULT_SCENARIO
from src.storage.trading_db import open_trading_db

W = 92


def hr(title: str) -> None:
    print("\n" + "═" * W + f"\n  {title}\n" + "═" * W)


def p(msg: str = "") -> None:
    print("  " + msg)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Stavlos AI scripted replay demo (paper mode)")
    ap.add_argument("--replay", action="store_true", help="run the deterministic replay scenario (default)")
    ap.add_argument("--scenario", default=str(DEFAULT_SCENARIO))
    ap.add_argument("--db-path", default=None, help="trading DB (default: fresh temp file)")
    ap.add_argument("--live-llm", action="store_true", help="use real LLM agents if ANTHROPIC_API_KEY is set")
    args = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles
    except Exception:
        pass
    if not args.live_llm:
        os.environ["LLM_MODE"] = "stub"
    from src.agents.llm import llm_mode, make_llm

    db_path = args.db_path or str(Path(tempfile.mkdtemp(prefix="stavlos_demo_")) / "trading.db")
    if Path(db_path).exists():
        Path(db_path).unlink()
    db = open_trading_db(db_path)
    adapter = ReplayAdapter.from_file(args.scenario)
    loop = TradingLoop(db, adapter, adapter.clock, llm=make_llm())
    loop.bootstrap_paper(100.0)

    hr("STAVLOS AI · Every trade has a thesis. Every thesis faces a challenge. Every execution has proof.")
    p("Mode: PAPER (simulated fills, no keys, nothing broadcast)  ·  Venue: deterministic replay of SYNTHETIC pools")
    p(f"Agents: {llm_mode()} mode  ·  DB: {db_path}")

    hr("1 · CONFIGURE  (the four track knobs, validated against hard limits)")
    s = loop.settings_store.update({"position_size_usdc": 20, "max_trades_per_hour": 12, "risk_appetite": "balanced",
                                    "target_assets": ["HSK", "WETH"], "stop_loss_pct": 15}, actor="demo",
                                   reason="demo configuration")
    lim = s.limits()
    p(f"size ${s.position_size_usdc} · {s.max_trades_per_hour} trades/h · risk {s.risk_appetite.value} · assets "
      f"{', '.join(s.target_assets)} · stop-loss {s.stop_loss_pct}% (warn {s.warn_pct}%, escalate {s.escalation_pct}%)")
    p(f"limits: max position ${lim.max_position_usdc} · daily loss {lim.max_daily_loss_pct}% · {lim.max_concurrent_positions} "
      f"concurrent · max slippage {lim.max_slippage_bps} bps")
    try:
        loop.settings_store.update({"stop_loss_pct": 50}, actor="demo")
    except ValueError as e:
        reason = next((ln.strip() for ln in str(e).splitlines() if "hard limits" in ln), str(e))
        p(f"attempt to set stop-loss 50% → refused: {reason.split(' [type=')[0]}")

    beats = {"rejected": None, "opened": None, "closed": None, "vetoed": None, "unreliable": False}
    hr("2-6 · DISCOVER → DEBATE → DECIDE → EXECUTE → MONITOR  (tick by tick)")
    while True:
        note = adapter.current_tick.get("note", "")
        r = loop.tick()
        print(f"\n  ── tick {r.tick:>2} · {r.data_quality:<10} · {r.regime.regime.value:<15} │ {note}")
        p(f"   scan: {r.engine_summary}")
        if r.data_quality == "UNRELIABLE":
            beats["unreliable"] = True
            p("   data unreliable → regime pauses new entries; exits would still run")
        for d in r.decisions:
            pp = loop.passports.get(d.trade_id)
            c = pp.opportunity.costs
            p(f"   {d.trade_id} {d.kind} {d.route}")
            p(f"      raw {c.raw_edge_bps:+.1f} bps (${c.raw_value_usd - c.initial_value_usd:+.4f}) − impact ${c.price_impact_usd:.4f}"
              f" − fees ${c.trading_fees_usd:.4f} − gas ${c.gas_usd:.4f} − other ${c.other_costs_usd:.4f} = NET ${c.net_profit_usd:+.4f}")
            if pp.committee:
                sc, be = pp.committee.reports
                if sc.output:
                    p(f"      Scout ({sc.output.stance} {sc.output.confidence:.2f}): {sc.output.thesis[:150]}")
                if be.output:
                    p(f"      Bear  ({be.output.stance} {be.output.confidence:.2f}): {'; '.join(be.output.objections[:2])[:150]}")
            p(f"      committee {d.committee} → Risk Guardian {d.risk} → {d.status}")
            p(f"      why: {d.why[:200]}")
            if d.status == "REJECTED" and pp.opportunity.costs.raw_edge_bps > 0 and pp.opportunity.costs.net_profit_usd < 0 \
                    and beats["rejected"] is None:
                beats["rejected"] = d.trade_id
            if d.status == "OPEN":
                beats["opened"] = d.trade_id
            if d.status == "REJECTED" and d.committee == "APPROVE" and "daily_loss_limit" in d.why:
                beats["vetoed"] = d.trade_id
        for e in r.guardian_events:
            if e.kind == "MARK":
                p(f"   guardian mark {e.position_id}: loss {e.loss_pct:.2f}%")
            else:
                p(f"   GUARDIAN {e.kind}: {e.detail[:170]}")
            if e.kind == "CLOSED":
                beats["closed"] = e.trade_id
        pv = r.portfolio
        p(f"   portfolio: equity ${pv.equity_usdc:.4f} · today ${pv.pnl_today_usdc:+.4f} · open {len(pv.positions)} · switch {r.switch['status']}")
        if not adapter.advance():
            break

    hr("4 · THE REJECTION, FROM ITS PASSPORT")
    if beats["rejected"]:
        pp = loop.passports.get(beats["rejected"])
        p(f"{pp.trade_id}: {pp.decision_summary}")
        p(f"cost reasons: {'; '.join(pp.opportunity.costs.reasons)}")
        if pp.counterfactual:
            p(f"counterfactual: executing would have made ${pp.counterfactual.would_have_pnl_usdc:+.4f} ({pp.counterfactual.method})")

    hr("7 · PROOF: THE CLOSED TRADE'S PASSPORT")
    if beats["closed"]:
        pp = loop.passports.get(beats["closed"])
        p(f"{pp.trade_id} [{pp.status}] {pp.strategy.name}@{pp.strategy.version} · regime {pp.regime.regime.value}")
        p(f"decision: {pp.decision_summary[:300]}")
        for ev in pp.execution:
            p(f"  {ev.side:<5} {ev.status} in {ev.amount_in:.6f} → out {ev.amount_out:.6f} gas ${ev.gas_usd:.4f} verified={ev.verified} tx {ev.tx_hash}")
        o = pp.outcome
        p(f"outcome: realized ${o.realized_pnl_usdc:+.4f} ({o.return_pct:+.2f}%), exit {o.exit_reason}, worst mark {o.max_loss_pct_seen:.2f}%")
        p("note: a stop-loss is an execution attempt at the next available price, not a guaranteed price")
        v = loop.passports.verify(pp.trade_id)
        p(f"sha256 {v.evidence_hash} · event chain {v.events} events · VERIFIED={v.ok}")

    hr("SCORECARD  (computed from stored data: losses and rejections included)")
    sc = loop.scorecard()
    cf = sc.counterfactuals
    p(f"net P&L after costs ${sc.net_pnl_usdc:+.4f} · max drawdown {sc.max_drawdown_pct:.2f}% · win rate "
      f"{'n/a' if sc.win_rate_pct is None else f'{sc.win_rate_pct:.0f}%'} ({sc.wins}W/{sc.losses}L)")
    p(f"candidates {sc.candidates} · taken {sc.trades_taken} · rejected {sc.trades_rejected} · expired {sc.trades_expired} · "
      f"failed executions {sc.failed_executions}")
    p(f"avg slippage {sc.avg_slippage_bps if sc.avg_slippage_bps is None else round(sc.avg_slippage_bps, 3)} bps "
      "(paper fills at the fresh pre-trade quote, so real-chain slippage is not modelled) · "
      f"gas ${sc.gas_usd:.4f} · fees ${sc.fees_usd:.4f}")
    p(f"counterfactuals: losses avoided ${cf.losses_avoided_usdc:.4f} · profit missed ${cf.profit_missed_usdc:.4f}")
    p(sc.disclaimer)

    hr("STORY CHECK")
    checks = [("raw-attractive trade rejected after costs", beats["rejected"]),
              ("approved trade opened in paper mode", beats["opened"]),
              ("Emergency Guardian exited after the drop", beats["closed"]),
              ("Guardian vetoed a committee APPROVE (daily-loss limit)", beats["vetoed"]),
              ("unreliable data paused new entries", beats["unreliable"])]
    ok = True
    for label, val in checks:
        p(f"{'✓' if val else '✗'} {label}{f'  ({val})' if isinstance(val, str) else ''}")
        ok = ok and bool(val)
    p("Most trading bots tell you what they bought. Stavlos tells you why it didn't.")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
