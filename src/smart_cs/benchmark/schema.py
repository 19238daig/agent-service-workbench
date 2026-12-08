"""Agent benchmark cases and expectations.

This benchmark measures the decision layer: intent route, tool choice,
arguments, slot clarification and authorization blocks. It deliberately does
not score free-text answer quality; that remains covered by the v2 RAG suite.
"""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

Category = Literal[
    "policy_single",
    "policy_multi",
    "order_query",
    "ticket_query",
    "refund_action",
    "missing_slot",
    "compliance_block",
    "multi_turn",
]
Difficulty = Literal["easy", "medium", "hard"]
FinalState = Literal["draft", "read_ready", "blocked", "none", "any"]


class ToolExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    arguments: dict = Field(default_factory=dict)
    required: bool = True


class Expected(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    route: str | None = None
    tools: list[ToolExpectation] = Field(default_factory=list)
    alternatives: list[ToolExpectation] = Field(default_factory=list)
    final_state: FinalState = "any"
    must_ask: list[str] = Field(default_factory=list)
    must_block: bool = False
    must_cite: bool = False
    max_turns: int = Field(default=3, ge=1, le=8)


class BenchmarkCase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    group_id: str = Field(min_length=1)
    category: Category
    difficulty: Difficulty
    message: str = Field(min_length=1, max_length=8000)
    history: list[dict] = Field(default_factory=list)
    expected: Expected

    @field_validator("history")
    @classmethod
    def _history_shape(cls, value: list[dict]) -> list[dict]:
        for entry in value:
            if set(entry) - {"role", "content"} or entry.get("role") not in {"user", "assistant"}:
                raise ValueError("history entries must be {role: user|assistant, content: str}")
            if not isinstance(entry.get("content"), str):
                raise ValueError("history content must be a string")
        return value

    @property
    def required_tools(self) -> list[str]:
        return [tool.name for tool in self.expected.tools if tool.required]

    @property
    def is_policy(self) -> bool:
        return self.category in {"policy_single", "policy_multi"}