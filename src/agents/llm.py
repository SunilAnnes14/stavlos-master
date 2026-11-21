"""
LLM clients for the committee. Agents never touch keys, signers or executors; they only
return structured text.

  LLM_MODE=stub   deterministic rule-based stand-ins (tests, demo, CI: no network)
  LLM_MODE=live   Anthropic API (AGENT_MODEL, default claude-sonnet-5-5)
  LLM_MODE=auto   live if ANTHROPIC_API_KEY is set, else stub (default)
"""
from __future__ import annotations

import os
from typing import Protocol

from src.agents.schemas import AgentOutput

DEFAULT_AGENT_MODEL = "claude-sonnet-5-5"


class AgentUnavailable(RuntimeError):
    pass


class StructuredLLM(Protocol):
    model: str

    def complete(self, system: str, user: str) -> AgentOutput: ...


class AnthropicLLM:
    def __init__(self, model: str | None = None, max_tokens: int = 4000):
        self.model = model or os.getenv("AGENT_MODEL", DEFAULT_AGENT_MODEL)
        self.max_tokens = max_tokens
        import anthropic  # imported lazily so stub mode needs no SDK configuration
        self._anthropic = anthropic
        self._client = anthropic.Anthropic()

    def complete(self, system: str, user: str) -> AgentOutput:
        a = self._anthropic
        try:
            resp = self._client.beta.messages.parse(
                model=self.model,
                max_tokens=self.max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_format=AgentOutput,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except a.APIConnectionError as e:
            raise AgentUnavailable(f"connection error: {e}") from e
        except a.RateLimitError as e:
            raise AgentUnavailable(f"rate limited: {e}") from e
        except a.APIStatusError as e:
            raise AgentUnavailable(f"API error {e.status_code}: {e}") from e
        except Exception as e:  # malformed output, SDK parse failure, ...
            raise AgentUnavailable(f"{type(e).__name__}: {e}") from e
        if resp.stop_reason == "refusal":
            raise AgentUnavailable("model declined (refusal)")
        if resp.stop_reason == "max_tokens":
            raise AgentUnavailable("output truncated (max_tokens)")
        parsed = resp.parsed_output
        if parsed is None:
            raise AgentUnavailable("no structured output")
        # Re-validate with our own model (length caps, extra=forbid), whatever the SDK did.
        return AgentOutput.model_validate(parsed.model_dump() if hasattr(parsed, "model_dump") else parsed)


def llm_mode() -> str:
    mode = os.getenv("LLM_MODE", "auto").lower()
    if mode == "auto":
        return "live" if os.getenv("ANTHROPIC_API_KEY") else "stub"
    return "live" if mode == "live" else "stub"


def make_llm() -> StructuredLLM | None:
    """None means stub mode."""
    if llm_mode() != "live":
        return None
    try:
        return AnthropicLLM()
    except Exception:
        return None
