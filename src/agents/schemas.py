"""Structured agent I/O. Anything that does not validate is rejected (fail closed)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Stance = Literal["APPROVE", "REJECT", "WAIT", "REDUCE"]


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claim: str = Field(max_length=300)
    field: str = Field(max_length=60, description="A key of the fact sheet this claim relies on")
    value: float | str | bool | None = None


class AgentOutput(BaseModel):
    """What an agent (LLM or stub) must return."""
    model_config = ConfigDict(extra="forbid")
    stance: Stance
    confidence: float = Field(ge=0.0, le=1.0)
    thesis: str = Field(max_length=600)
    evidence: list[Evidence] = Field(default_factory=list, max_length=8)
    assumptions: list[str] = Field(default_factory=list, max_length=8)
    objections: list[str] = Field(default_factory=list, max_length=8)
    claimed_net_profit_usd: float | None = None


class AgentReport(BaseModel):
    role: Literal["scout", "bear"]
    mode: Literal["stub", "llm"]
    model: str
    prompt_version: str
    output: AgentOutput | None = None
    valid: bool
    errors: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)   # contradictions, fabricated evidence, injection markers
    latency_ms: float = 0.0


class CommitteeReport(BaseModel):
    committee_version: str
    recommendation: Stance
    rationale: list[str]
    reports: list[AgentReport]
    contradictions: list[str] = Field(default_factory=list)
    facts: dict
