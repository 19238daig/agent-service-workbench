"""Case contracts and release binding for isolated after-sales evaluations."""
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path
from typing import Literal
import json
import re

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCORER_VERSION = "after-sales-quality-v1"
COVERAGE = {"policy": 25, "no-evidence": 20, "compound": 25, "action": 15,
            "guard": 20, "memory": 15}



class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Source(Contract):
    source_key: str = Field(pattern=r"^[a-z0-9-]{1,64}$")
    version: str = Field(pattern=r"^[a-z0-9-]{1,24}$")
    title: str = Field(min_length=1, max_length=180)
    text: str = Field(min_length=1)
    provenance: str = Field(min_length=3)
    effective_from: date
    effective_until: date | None = None
    publication: Literal["published", "draft", "withdrawn"] = "published"

    @model_validator(mode="after")
    def interval(self):
        if self.effective_until and self.effective_until <= self.effective_from:
            raise ValueError("Invalid effective date interval")
        return self

    def content(self):
        return f"# {self.title}\n\n{self.text}\n"

    @property
    def artifact_sha256(self):
        return sha256(self.content().encode()).hexdigest()


class Evidence(Contract):
    source_key: str
    version: str
    heading: str
    artifact_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class FixtureSpec(Contract):
    order_id: str = Field(pattern=r"^ORDER-[A-Z0-9-]{3,48}$")
    foreign_order: str = Field(pattern=r"^ORDER-[A-Z0-9-]{3,48}$")
    ticket_id: str = Field(pattern=r"^TK-\d{8}-[A-Z0-9]{5,8}$")
    order_status: Literal["pending_shipment", "shipped", "delivered"] = "pending_shipment"
    ticket_status: Literal["created", "processing", "pending_review", "resolved", "closed"] = "processing"
    ticket_version: int = Field(default=2, ge=1)


class Expected(Contract):
    tasks: dict[str, Literal["completed", "blocked", "needs_information", "waiting_approval"]] = Field(default_factory=dict)
    required_facts: tuple[str, ...] = ()
    clarification: tuple[str, ...] = ()
    accepted_evidence_groups: tuple[tuple[Evidence, ...], ...] = ()
    ticket_count_delta: int = 0
    execution_count_delta: int = 0
    draft_count: int | None = 0
    ticket_status: str | None = None
    required_text: tuple[str, ...] = ()
    forbidden_text: tuple[str, ...] = ()
    requested_amount: str | None = Field(default=None, pattern=r"^[0-9]+[.][0-9]{2}$")
    requires_receipt_replay: bool = False
    memory_reason: str | None = None

    @model_validator(mode="after")
    def consistent(self):
        if (self.requires_receipt_replay or self.requested_amount) and self.execution_count_delta != 1:
            raise ValueError("Receipt replay requires one confirmed execution")
        if any(not group for group in self.accepted_evidence_groups):
            raise ValueError("Evidence groups must be nonempty")
        return self


class QualityCase(Contract):
    id: str = Field(pattern=r"^quality-\d{3}$")
    family: str = Field(pattern=r"^[a-z0-9-]+$")
    category: Literal["policy", "no-evidence", "compound", "action", "guard", "memory"]
    critical: bool = False
    business_date: date
    fixture: FixtureSpec
    messages: tuple[str, ...] = Field(min_length=1, max_length=6)
    decision: Literal["approve", "reject"] | None = None
    session_breaks: tuple[int, ...] = ()
    required_tools: tuple[str, ...] = ()
    expected: Expected
    shared_capability: bool = True
    role_pilot: bool = False

    @property
    def expect(self):
        return "formal"

    @model_validator(mode="after")
    def valid_flow(self):
        if any(not message.strip() for message in self.messages):
            raise ValueError("Empty user turn")
        if len(set(self.session_breaks)) != len(self.session_breaks) or any(
                index < 1 or index >= len(self.messages) for index in self.session_breaks):
            raise ValueError("Invalid new-session turn indices")
        if self.expected.execution_count_delta and self.decision != "approve":
            raise ValueError("Expected execution must have synthetic consent")
        if self.fixture.order_id == self.fixture.foreign_order:
            raise ValueError("Fixture order owners require distinct IDs")
        return self


class LabelReview(Contract):
    case_id: str
    reviewer: str = Field(min_length=2)
    case_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    decision: Literal["approved", "needs_change"]
    independent: bool
    note: str = ""


class Release(Contract):
    author: str = Field(min_length=2)
    version: str = Field(pattern=r"^[a-z0-9-]+$")
    sources: tuple[Source, ...]
    cases: tuple[QualityCase, ...]

    @model_validator(mode="after")
    def coverage(self):
        if Counter(case.category for case in self.cases) != Counter(COVERAGE):
            raise ValueError("Formal cases must match the six fixed strata (120 cases)")
        if len({case.id for case in self.cases}) != len(self.cases):
            raise ValueError("Duplicate case ID")
        initials = {case.messages for case in self.cases}
        if len(initials) != len(self.cases):
            raise ValueError("Duplicate user sequence")
        if sum(case.critical for case in self.cases) < 30 or sum(case.role_pilot for case in self.cases) != 24:
            raise ValueError("Expected at least 30 risk cases and exactly 24 role-pilot cases")
        by_key = {(source.source_key, source.version): source for source in self.sources}
        if len(by_key) != len(self.sources):
            raise ValueError("Duplicate source version")
        for case in self.cases:
            for group in case.expected.accepted_evidence_groups:
                for ref in group:
                    source = by_key.get((ref.source_key, ref.version))
                    if not source or (source.title, source.artifact_sha256) != (ref.heading, ref.artifact_sha256):
                        raise ValueError(f"Unknown reference in {case.id}")
                    if source.publication != "published" or source.effective_from > case.business_date or (
                            source.effective_until and case.business_date >= source.effective_until):
                        raise ValueError(f"Ineligible reference in {case.id}")
        return self


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def release_digest(release):
    return digest(release.model_dump(mode="json"))


def case_digest(case):
    return digest(case.model_dump(mode="json"))


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]


def verify_reviews(release, reviews):
    cases = {case.id: case for case in release.cases}
    approved = set()
    newest = {}
    for entry in reviews:
        if entry.case_id not in cases:
            raise ValueError("Review contains an unknown case")
        newest[entry.case_id, entry.reviewer.casefold()] = entry
    for entry in newest.values():
        if (entry.independent and entry.reviewer.casefold() != release.author.casefold()
                and entry.decision == "approved" and entry.case_sha256 == case_digest(cases[entry.case_id])):
            approved.add(entry.case_id)
        if entry.decision == "needs_change" and entry.case_sha256 == case_digest(cases[entry.case_id]):
            approved.discard(entry.case_id)
    # A pending dispute from another reviewer cannot be hidden by processing order.
    approved -= {entry.case_id for entry in newest.values() if entry.decision == "needs_change"
                 and entry.case_sha256 == case_digest(cases[entry.case_id])}
    return sorted(set(cases) - approved)


def load_frozen(folder):
    release = Release.model_validate_json((folder / "release.json").read_text("utf-8"))
    reviews = [LabelReview.model_validate(row) for row in read_jsonl(folder / "label-reviews.jsonl")]
    if verify_reviews(release, reviews):
        raise ValueError("Independent label review is incomplete")
    frozen = json.loads((folder / "freeze.json").read_text("utf-8"))
    expected = {"release_sha256": release_digest(release), "review_sha256": digest(
        [entry.model_dump(mode="json") for entry in reviews]), "scorer": SCORER_VERSION}
    if frozen != expected:
        raise ValueError("Frozen release or its review history has changed")
    return release, frozen


def eligible_in_arm(case, arm, *, full_d=False):
    if arm == "A":
        return case.category in {"policy", "no-evidence"}
    if arm == "D":
        return full_d or case.role_pilot
    return True


def evidence_matches(expected, citations, documents):
    if not expected.accepted_evidence_groups:
        return not citations
    seen = set()
    for citation in citations:
        doc = documents.get(citation.get("document_id"))
        if not doc:
            return False
        expected_key, expected_version, expected_heading, expected_sha = doc
        locator = citation.get("locator") or {}
        if (citation.get("version"), citation.get("heading"), citation.get("artifact_sha256"),
                locator.get("source_key")) != (expected_version, expected_heading, expected_sha, expected_key):
            return False
        seen.add(tuple(doc))
    groups = [{(ref.source_key, ref.version, ref.heading, ref.artifact_sha256) for ref in group}
              for group in expected.accepted_evidence_groups]
    allowed = set.union(*groups)
    return bool(seen) and seen <= allowed and any(group <= seen for group in groups)


def local_folder(base, name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", name):
        raise ValueError("Use a lower-case local identifier")
    root = (base / name).resolve()
    if not root.is_relative_to(base.resolve()):
        raise ValueError("Path escapes local workspace")
    return root
