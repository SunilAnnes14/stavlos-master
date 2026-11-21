"""
Fable advisor client (DEV-TIME ONLY).

A thin wrapper that sends a focused design question plus a compact context summary to
the advisor model and returns text advice. It is used only by `scripts/ask_fable.py`
during the build.

HARD RULE: nothing in the runtime trading path (agents, risk, guardian, execution,
copilot, API) may import this module. `tests/test_safety_boundaries.py` enforces it.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass

logger = logging.getLogger(__name__)

DEFAULT_ADVISOR_MODEL = "claude-fable-5-2"

# Never send anything that looks like a secret to the advisor.
_SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_\-]+"),
    re.compile(r"0x[a-fA-F0-9]{64}"),  # raw private keys
    re.compile(r"(?im)^\s*[A-Z0-9_]*(KEY|SECRET|TOKEN|PASSWORD|MNEMONIC)[A-Z0-9_]*\s*=.*$"),
]


class AdvisorUnavailable(RuntimeError):
    """Raised when the advisor cannot be reached; callers must continue without it."""


def redact(text: str) -> str:
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


@dataclass
class AdvisorResponse:
    model: str
    text: str


class FableAdvisor:
    def __init__(self, model: str | None = None, max_context_chars: int = 60_000):
        self.model = model or os.getenv("ADVISOR_MODEL", DEFAULT_ADVISOR_MODEL)
        self.max_context_chars = max_context_chars

    def ask(self, topic: str, question: str, context: str) -> AdvisorResponse:
        if not (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")):
            raise AdvisorUnavailable("No ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN in environment")
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover
            raise AdvisorUnavailable(f"anthropic SDK not installed: {e}") from e

        context = redact(context)[: self.max_context_chars]
        question = redact(question)
        system = (
            "You are a senior reviewer advising an engineer who is building a risk-first, "
            "explainable DeFi trading agent for a hackathon. Give concrete, prioritized, "
            "critical advice. Point out gaps, risks and overclaims. Be concise."
        )
        user = f"Topic: {topic}\n\n<context>\n{context}\n</context>\n\nQuestion: {question}"
        try:
            client = anthropic.Anthropic()
            resp = client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": "high"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except Exception as e:  # any API/network failure -> advisor unavailable
            raise AdvisorUnavailable(f"{type(e).__name__}: {e}") from e

        if resp.stop_reason == "refusal":
            raise AdvisorUnavailable("advisor declined the request (refusal)")
        text = "\n".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        return AdvisorResponse(model=resp.model, text=text)
