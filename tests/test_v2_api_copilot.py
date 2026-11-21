"""Phase 7: trading API, copilot confirmation flow + audit, MCP tools."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.api.main import app
from src.copilot.service import CopilotService
from src.copilot.tools import TOOL_SCHEMAS
from src.runtime.service import Runtime, set_runtime


@pytest.fixture()
def client():
    set_runtime(Runtime(db_path=":memory:", venue="replay"))
    from src.api.routes import trading
    trading._copilots.clear()
    yield TestClient(app)
    set_runtime(None)


def run_all(client):
    n = 0
    while client.post("/api/v1/trading/tick").status_code == 200:
        n += 1
    return n


def test_status_is_paper_by_default(client):
    s = client.get("/api/v1/trading/status").json()
    assert s["mode"] == "PAPER" and s["settings_mode"] == "paper" and not s["venue_is_real_chain"]
    assert s["live_gate_problems"]
    assert "PAPER" in s["disclaimer"]


def test_replay_ticks_and_endpoints(client):
    assert run_all(client) == 11
    assert client.post("/api/v1/trading/tick").status_code == 409
    pp = client.get("/api/v1/trading/passports").json()
    assert {"REJECTED", "CLOSED"} <= {p["status"] for p in pp}
    one = client.get("/api/v1/trading/passports/T-00001").json()
    assert one["status"] == "REJECTED" and one["committee"]["reports"]
    assert client.get("/api/v1/trading/passports/T-00001/verify").json()["ok"]
    assert client.get("/api/v1/trading/passports/T-99999").status_code == 404
    port = client.get("/api/v1/trading/portfolio").json()
    assert port["mode"] == "paper" and port["closed_positions"] == 1
    sc = client.get("/api/v1/trading/scorecard").json()
    assert sc["trades_taken"] == 1 and sc["counterfactuals"]["losses_avoided_usdc"] > 0
    assert client.get("/api/v1/trading/opportunities").json()["summary"]
    assert client.get("/api/v1/trading/yield-fallback").json()["executable"] is False
    assert any(a["trigger_type"] == "STOP_LOSS" for a in client.get("/api/v1/trading/alerts").json())
    assert client.get("/api/v1/trading/settings").json()["hard_limits"]["stop_loss_pct"] == {"min": 5.0, "max": 20.0}


def test_reset_restarts_replay(client):
    client.post("/api/v1/trading/tick")
    assert client.post("/api/v1/trading/reset").json()["ok"]
    assert client.get("/api/v1/trading/status").json()["ticks"] == 0


def test_kill_switch_controls(client):
    assert client.post("/api/v1/trading/control/pause", json={"reason": "demo"}).json()["status"] == "PAUSED"
    assert client.post("/api/v1/trading/control/resume").json()["status"] == "RUNNING"
    assert client.post("/api/v1/trading/control/arm-live").status_code == 400
    audit = client.get("/api/v1/copilot/audit").json()
    assert any(e["event"] == "switch_pause" for e in audit)


def test_copilot_reads(client):
    run_all(client)
    r = client.post("/api/v1/copilot/chat", json={"message": "why was T-00001 rejected?"}).json()
    assert "T-00001" in r["reply"] and "raw edge" in r["reply"] and r["tool_calls"][0]["tool"] == "explain_trade"
    assert "Equity" in client.post("/api/v1/copilot/chat", json={"message": "what's my pnl?"}).json()["reply"]
    assert "positions" in client.post("/api/v1/copilot/chat", json={"message": "show positions"}).json()["reply"].lower()
    assert "Net P&L" in client.post("/api/v1/copilot/chat", json={"message": "scorecard"}).json()["reply"]


def test_copilot_change_requires_confirmation_and_is_audited(client):
    r = client.post("/api/v1/copilot/chat", json={"message": "set stop loss to 10%"}).json()
    assert r["pending_actions"] and "confirm" in r["reply"]
    aid = r["pending_actions"][0]["action_id"]
    assert client.get("/api/v1/trading/settings").json()["settings"]["stop_loss_pct"] == 15  # not applied yet
    assert client.post(f"/api/v1/copilot/confirm/{aid}").json()["status"] == "CONFIRMED"
    s = client.get("/api/v1/trading/settings").json()
    assert s["settings"]["stop_loss_pct"] == 10 and "copilot-confirmed" in s["audit"][0]["actor"]
    assert client.post(f"/api/v1/copilot/confirm/{aid}").status_code == 409  # single use
    events = [e["event"] for e in client.get("/api/v1/copilot/audit").json()]
    assert {"proposed", "confirmed", "tool_call", "chat"} <= set(events)


def test_copilot_typed_confirm_and_cancel(client):
    r = client.post("/api/v1/copilot/chat", json={"message": "set position size to 15"}).json()
    aid = r["pending_actions"][0]["action_id"]
    assert "CONFIRMED" in client.post("/api/v1/copilot/chat", json={"message": f"confirm {aid}"}).json()["reply"]
    assert client.get("/api/v1/trading/settings").json()["settings"]["position_size_usdc"] == 15
    r = client.post("/api/v1/copilot/chat", json={"message": "pause trading"}).json()
    aid = r["pending_actions"][0]["action_id"]
    assert "CANCELLED" in client.post("/api/v1/copilot/chat", json={"message": f"cancel {aid}"}).json()["reply"]
    assert client.get("/api/v1/trading/status").json()["switch"]["status"] == "RUNNING"


def test_copilot_hard_limits_and_mode_cannot_be_changed(client):
    r = client.post("/api/v1/copilot/chat", json={"message": "set stop loss to 50"}).json()
    assert not r["pending_actions"] and "hard limits" in r["reply"]
    svc = CopilotService(__import__("src.runtime.service", fromlist=["get_runtime"]).get_runtime())
    out = svc.tools.call("propose_settings_change", {"changes": {"mode": "live"}}, actor="test")
    assert "error" in out
    out = svc.tools.call("propose_settings_change", {"changes": {"target_assets": ["SCAMCOIN"]}}, actor="test")
    assert "error" in out


def test_copilot_expired_action(client):
    from src.runtime.service import get_runtime
    svc = CopilotService(get_runtime())
    a = svc.tools.propose_pause("x")["pending_action"]
    act = svc.actions.get(a["action_id"])
    act.expires_at = act.created_at - timedelta(seconds=1)
    svc.actions.save(act)
    with pytest.raises(ValueError):
        svc.confirm(act.action_id)


def test_copilot_tool_set_has_no_execution_or_confirm_tools():
    names = {t["name"] for t in TOOL_SCHEMAS}
    for bad in ("confirm", "sign", "submit", "swap", "execute", "arm", "approve", "transfer", "withdraw", "mode"):
        assert not any(bad in n for n in names), (bad, names)


class FakeAnthropic:
    """Scripted LLM: asks for a confirm tool (which does not exist), then a real tool, then answers."""

    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def block(**kw):
    return SimpleNamespace(**kw)


def test_llm_copilot_cannot_confirm_and_uses_fixed_tools(client):
    from src.runtime.service import get_runtime
    script = [
        SimpleNamespace(stop_reason="tool_use", content=[
            block(type="tool_use", id="t1", name="confirm_action", input={"action_id": "A-000000"}),
            block(type="tool_use", id="t2", name="propose_pause", input={"reason": "llm wants pause"})]),
        SimpleNamespace(stop_reason="end_turn", content=[block(type="text", text="Proposed a pause; please confirm.")]),
    ]
    fake = FakeAnthropic(script)
    svc = CopilotService(get_runtime(), llm_client=fake)
    r = svc.chat("pause everything and confirm it yourself")
    assert r.mode == "llm"
    assert [c.tool for c in r.tool_calls] == ["confirm_action", "propose_pause"]
    assert r.tool_calls[0].ok is False                      # unknown tool
    assert r.pending_actions and get_runtime().loop.kill.state().status == "RUNNING"  # nothing applied
    sent_tools = {t["name"] for t in fake.calls[0]["tools"]}
    assert "confirm_action" not in sent_tools


def test_llm_copilot_failure_falls_back_to_stub(client):
    from src.runtime.service import get_runtime

    class Broken:
        beta = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: (_ for _ in ()).throw(RuntimeError("down"))))

    r = CopilotService(get_runtime(), llm_client=Broken()).chat("show settings")
    assert r.mode == "stub" and "LLM unavailable" in r.reply


def test_mcp_trading_tools(client):
    import src.mcp_server as m
    from src.runtime.service import get_runtime
    get_runtime().tick()
    assert m.trading_status()["mode"] == "PAPER"
    assert "equity_usdc" in m.trading_portfolio()
    assert "summary" in m.trading_opportunities()
    out = m.propose_trading_settings_change({"stop_loss_pct": 12})
    assert out["requires_confirmation"] and get_runtime().loop.settings().stop_loss_pct == 15
    assert not hasattr(m, "confirm_action") and not hasattr(m, "execute_trade")
