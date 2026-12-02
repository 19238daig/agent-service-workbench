"""Semantic envelopes reuse the validated business and retrieval contracts."""
from typing import Any, Literal

from pydantic import Field

from smart_cs.schemas.actions import Contract, PlanValidation
from smart_cs.schemas.self_service import ModelNumber
from smart_cs.schemas.tasks import Slots, TaskKind

SEMANTIC_VERSION = 'after-sales-v1'


class SemanticRequest(Contract):
    operation: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any]


class SemanticResult(Contract):
    semantic_version: Literal['after-sales-v1'] = SEMANTIC_VERSION
    operation: str
    status: Literal['read_ready', 'draft_validated', 'needs_information', 'rejected']
    data: dict | list | None = None
    reason_codes: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    fact_versions: dict[str, int] = Field(default_factory=dict)
    policy_version: str | None = None
    validation: PlanValidation


class ResolvedProposal(Contract):
    tasks: list[TaskKind] = Field(default_factory=list)
    slots: Slots = Field(default_factory=Slots)
    clarification: str | None = None


class PolicyArguments(Contract):
    query: str = Field(min_length=1, max_length=20000)
    candidate_k: int = Field(ge=1, le=100)
    context_k: int = Field(ge=1, le=100)


class PolicyCandidates(Contract):
    semantic_version: Literal['after-sales-v1'] = SEMANTIC_VERSION
    retrieved_count: int
    documents: list[dict]


class ManualArguments(Contract):
    model_number: ModelNumber

    @property
    def source_key(self) -> str:
        return 'manual:' + self.model_number.lower()


class TicketStatusDefinition(Contract):
    code: str
    label: str


class OperationDescription(Contract):
    name: str
    label: str
    description: str
    mode: Literal['read', 'draft', 'self_service']
    input_schema: dict


class ConceptDescription(Contract):
    name: str
    label: str
    source: str
    schema_name: str


class SemanticCatalog(Contract):
    enabled: bool
    semantic_version: Literal['after-sales-v1'] = SEMANTIC_VERSION
    concepts: list[ConceptDescription] = Field(default_factory=list)
    operations: list[OperationDescription] = Field(default_factory=list)
    ticket_statuses: list[TicketStatusDefinition] = Field(default_factory=list)
