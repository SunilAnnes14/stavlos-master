"""Phase 5: chain executor failure modes, TxGuard pre-sign checks, live gate, safety boundaries."""
import ast
from datetime import timedelta
from pathlib import Path

import pytest

from src.blockchain.calldata import encode_swap
from src.blockchain.hskswap import HskSwapAdapter, HskSwapConfig
from src.blockchain.models import Hop, Route, SwapRequest
from src.blockchain.simulated import SIM_ROUTER
from src.execution.chain import ChainExecutor
from src.execution.live_gate import ARM_PHRASE, LiveNotArmed, arm_live, live_problems
from src.execution.tx_guard import TxExpectation, verify_swap_tx
from src.settings.schema import TradingSettings
from src.settings.store import SettingsStore
from src.storage.trading_db import open_trading_db
from tests.fixtures_v2 import T0, make_adapter

W = "wallet-1"
BUY = Route(hops=[Hop(pool_id="usdc_hsk", token_in="USDC", token_out="HSK")])


def rig(fund=100.0, approve=100.0, **kw):
    a = make_adapter(**kw)
    a.fund(W, "USDC", fund)
    a.approve(W, "USDC", SIM_ROUTER, approve)
    ex = ChainExecutor(a, W, SIM_ROUTER, a.clock, lambda: TradingSettings(), max_gas_price_gwei=5)
    return a, ex


def req(a, amount=10.0, min_out=None, deadline=None, recipient=W):
    q = a.get_quote(BUY, amount)
    return SwapRequest(route=BUY, amount_in=amount, min_amount_out=min_out or q.amount_out * 0.995,
                       deadline=deadline or a.clock.now() + timedelta(seconds=60), recipient=recipient, client_order_id="c1")


def test_chain_executor_success_verifies_receipt_and_balances():
    a, ex = rig()
    r = ex.submit(req(a))
    assert r.status == "CONFIRMED" and r.verified
    assert a.get_balance(W, "USDC") == pytest.approx(90)
    assert a.get_balance(W, "HSK") == pytest.approx(r.amount_out)


def test_insufficient_allowance_is_never_auto_approved():
    a, ex = rig(approve=1)
    r = ex.submit(req(a))
    assert r.status == "FAILED" and "allowance" in r.error
    assert a.get_allowance(W, "USDC") == 1 and not a.submitted


def test_revert_is_failed_not_filled():
    a, ex = rig()
    a.inject_failure("revert")
    r = ex.submit(req(a))
    assert r.status == "FAILED" and "reverted" in r.error
    assert a.get_balance(W, "USDC") == 100


def test_gas_spike_refused_before_submit():
    a, ex = rig()
    a.inject_failure("gas_spike", gas_multiplier=50)
    r = ex.submit(req(a))
    assert r.status == "FAILED" and "gas spike" in r.error and not a.submitted


def test_receipt_timeout_returns_pending_then_poll():
    a, ex = rig()
    a.inject_failure("timeout")
    rq = req(a)
    r = ex.submit(rq)
    assert r.status == "PENDING" and r.tx_hash
    assert ex.poll(r.tx_hash, rq).status == "PENDING"


def test_partial_fill_reported_honestly():
    a, ex = rig()
    a.inject_failure("partial", fill_ratio=0.5)
    r = ex.submit(req(a))
    assert r.status == "CONFIRMED" and r.amount_in == pytest.approx(5)


def test_slippage_protection_reverts_when_market_moves():
    a, ex = rig()
    rq = req(a, min_out=a.get_quote(BUY, 10).amount_out * 1.05)  # demands more than the market gives
    r = ex.submit(rq)
    assert r.status == "FAILED" and "INSUFFICIENT_OUTPUT" in r.error


def test_rpc_error_and_expired_deadline_and_wrong_recipient():
    a, ex = rig()
    a.inject_failure("rpc_error")
    assert "rpc error" in ex.submit(req(a)).error
    assert "deadline" in ex.submit(req(a, deadline=a.clock.now() - timedelta(seconds=1))).error
    assert "recipient" in ex.submit(req(a, recipient="attacker")).error


# ── TxGuard ──
ROUTER, TOK_A, TOK_B, ME = "0x" + "11" * 20, "0x" + "22" * 20, "0x" + "33" * 20, "0x" + "44" * 20


def exp(**kw):
    base = dict(router=ROUTER, chain_id=999, recipient=ME, path=[TOK_A, TOK_B], amount_in_units=5_000_000,
                min_amount_out_units=9_000_000, max_amount_in_units=5_000_000, max_gas_price_wei=5 * 10**9, now=T0)
    base.update(kw)
    return TxExpectation(**base)


def tx(amount=5_000_000, min_out=9_000_000, to=ME, deadline=None, router=ROUTER, chain=999, gas=10**9, path=None):
    data = encode_swap(amount, min_out, path or [TOK_A, TOK_B], to, deadline or int(T0.timestamp()) + 60)
    return {"to": router, "chainId": chain, "value": 0, "gasPrice": gas, "data": data}


def test_txguard_accepts_exact_intent():
    assert verify_swap_tx(tx(), exp()) == []


@pytest.mark.parametrize("kw,needle", [
    ({"to": "0x" + "66" * 20}, "recipient"),
    ({"amount": 50_000_000}, "amountIn"),
    ({"min_out": 0}, "amountOutMin"),
    ({"min_out": 1}, "below the validated minimum"),
    ({"deadline": int(T0.timestamp()) - 1}, "deadline"),
    ({"deadline": int(T0.timestamp()) + 99_999}, "deadline"),
    ({"router": "0x" + "77" * 20}, "router"),
    ({"chain": 1}, "chainId"),
    ({"gas": 100 * 10**9}, "gas price"),
    ({"path": [TOK_A, "0x" + "88" * 20]}, "path"),
])
def test_txguard_blocks_tampered_transactions(kw, needle):
    problems = verify_swap_tx(tx(**kw), exp())
    assert any(needle in p for p in problems), problems


def test_txguard_rejects_non_swap_calldata():
    bad = {"to": ROUTER, "chainId": 999, "value": 0, "gasPrice": 10**9, "data": "0x095ea7b3" + "00" * 64}
    assert any("does not decode" in p for p in verify_swap_tx(bad, exp()))


# ── live gate ──
def test_live_gate_requires_every_condition(monkeypatch):
    db = open_trading_db(":memory:")
    store = SettingsStore(db)
    assert live_problems(store.get())  # paper by default
    with pytest.raises(LiveNotArmed):
        arm_live(store, ARM_PHRASE, "op")  # env not armed
    monkeypatch.setenv("STAVLOS_LIVE_ARMED", ARM_PHRASE)
    monkeypatch.setenv("LIVE_MAX_TRADE_USDC", "5")
    with pytest.raises(LiveNotArmed):
        arm_live(store, "yes please", "op")  # wrong phrase
    s = arm_live(store, ARM_PHRASE, "op")
    assert s.mode == "live"
    problems = live_problems(s, HskSwapAdapter(HskSwapConfig()))
    assert any("not configured" in p for p in problems)
    monkeypatch.setenv("LIVE_MAX_TRADE_USDC", "1000")
    assert any("LIVE_MAX_TRADE_USDC" in p for p in live_problems(s))


def test_live_executor_refuses_when_not_armed():
    a = HskSwapAdapter(HskSwapConfig())
    ex = ChainExecutor(a, ME, ROUTER, make_adapter().clock, lambda: TradingSettings(), max_gas_price_gwei=5)
    r = ex.submit(SwapRequest(route=BUY, amount_in=1, min_amount_out=1, deadline=T0 + timedelta(minutes=1),
                              recipient=ME, client_order_id="x"))
    assert r.status == "FAILED" and "live gate" in r.error


# ── static safety boundaries ──
SRC = Path(__file__).resolve().parents[1] / "src"


def imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def files(*parts):
    for p in parts:
        target = SRC / p
        yield from ([target] if target.suffix == ".py" else target.rglob("*.py"))


def test_only_chain_executor_imports_the_signer():
    offenders = [str(f) for f in SRC.rglob("*.py")
                 if "src.execution.signer" in imports_of(f) and f.name != "chain.py"]
    assert offenders == []


def test_llm_facing_code_cannot_reach_signing_or_live_arming():
    forbidden = {"src.execution.signer", "src.execution.chain", "src.execution.live_gate", "eth_account"}
    for f in files("agents", "copilot", "advisor", "mcp_server.py", "api"):
        bad = imports_of(f) & forbidden
        assert not bad, f"{f} imports {bad}"


def test_runtime_never_uses_the_advisor():
    for f in SRC.rglob("*.py"):
        if "advisor" in f.parts:
            continue
        assert not any(m.startswith("src.advisor") for m in imports_of(f)), f
