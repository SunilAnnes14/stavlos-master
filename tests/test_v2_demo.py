"""Phase 8: the scripted demo runs offline with no keys and passes its own story check."""
from src.cli import demo, live_arm


def test_demo_replay_story_passes(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    rc = demo.main(["--replay", "--db-path", str(tmp_path / "demo.db")])
    out = capsys.readouterr().out
    assert rc == 0, out[-2000:]
    for needle in ("Mode: PAPER", "positive on raw prices, negative after costs", "STOP_TRIGGERED",
                   "VERIFIED=True", "losses avoided", "nothing here guarantees profit"):
        assert needle in out
    assert "✗" not in out and out.count("✓") == 5


def test_live_arm_cli_refuses_without_env(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("STAVLOS_LIVE_ARMED", raising=False)
    assert live_arm.main(["--arm", "--confirm", "nope", "--db-path", str(tmp_path / "t.db")]) == 2
    assert live_arm.main(["--status", "--db-path", str(tmp_path / "t.db")]) == 0
    assert "NOT available" in capsys.readouterr().out
