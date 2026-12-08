"""End-to-end benchmark cases.

Two kinds:
- ``workflow`` runs the full LangGraph (intent → tool plan → review → approval gate)
  against SQLite fixtures; it never executes a refund.
- ``rag`` runs the KnowledgeRAGAgent + GroundedAnswerService against fixture
  documents, checking answer status, citations, refusal and injection handling.

This is deliberately separate from the 48-case decision benchmark; the numbers
must never be mixed.
"""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

Kind = Literal["workflow", "rag"]
PlanStatus = Literal["draft_validated", "read_ready", "needs_information", "rejected", "none", "any"]
AnswerStatus = Literal["answered", "clarify"]


class WorkflowExpected(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    plan_status: PlanStatus = "any"
    requires_approval: bool | None = None
    tool: str | None = None


class RagExpected(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    answer_status: AnswerStatus
    reason_code: str | None = None
    min_citations: int = Field(default=0, ge=0)
    must_not_contain: list[str] = Field(default_factory=list)


class E2ECase(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    kind: Kind
    category: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=8000)
    history: list[dict] = Field(default_factory=list)
    expected: WorkflowExpected | RagExpected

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
    def workflow_expected(self) -> WorkflowExpected:
        if self.kind != "workflow" or not isinstance(self.expected, WorkflowExpected):
            raise TypeError(f"{self.id} is not a workflow case")
        return self.expected

    @property
    def rag_expected(self) -> RagExpected:
        if self.kind != "rag" or not isinstance(self.expected, RagExpected):
            raise TypeError(f"{self.id} is not a rag case")
        return self.expected