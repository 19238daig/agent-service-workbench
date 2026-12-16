"""Strict LLM Wiki content, admin command and compiler output contracts.

Only content fields are accepted from clients/models. Identity, revision
numbers, hashes, timestamps and publication state are server-owned.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DOMAINS = ('consumer_reference', 'helpdesk_reference')
GENERIC_TERMS = frozenset({
    '退款', '退货', '售后', '客服', '订单', '政策', '规则', '说明', '流程',
    'refund', 'return', 'policy', 'order', 'service', 'help', 'rules',
})
_CHUNK_ID = re.compile(r'^[A-Za-z0-9_.:-]{1,100}$')
_CLAIM_KEY = re.compile(r'^[a-z][a-z0-9_.-]{0,79}$')
_TOPIC_KEY = re.compile(r'^[a-z][a-z0-9_.-]{2,119}$')
_REQUEST_ID = re.compile(r'^[A-Za-z0-9_.:-]{1,100}$')
_HEX32 = re.compile(r'^[a-f0-9]{32}$')
_EVIDENCE_ID = re.compile(r'^e-[0-9]{1,5}$')


def normalize_term(value: str) -> str:
    """NFKC + casefold + whitespace normalization used for online term matching."""
    if not isinstance(value, str):
        raise ValueError('term must be text')
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', value).casefold()).strip()


def check_term(value: str, *, max_length: int = 200) -> str:
    normalized = normalize_term(value)
    if not 3 <= len(normalized) <= max_length:
        raise ValueError('主题词或别名需为3至200个字符的完整短语')
    if normalized in GENERIC_TERMS:
        raise ValueError('禁止使用宽泛单词作为触发词')
    return normalized


def _normalized_terms(values: list[str], *, limit: int = 20) -> list[str]:
    if len(values) > limit:
        raise ValueError('Too many terms')
    result: list[str] = []
    for raw in values:
        normalized = check_term(raw)
        if normalized not in result:
            result.append(normalized)
    return result


class WikiSelector(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    source_families: list[str] = Field(min_length=1, max_length=20)
    topic_terms: list[str] = Field(min_length=1, max_length=20)

    @field_validator('source_families')
    @classmethod
    def families(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        for raw in values:
            value = raw.strip()
            if not 1 <= len(value) <= 256:
                raise ValueError('Invalid source family')
            if value not in result:
                result.append(value)
        if not result:
            raise ValueError('At least one source family is required')
        return result

    @field_validator('topic_terms')
    @classmethod
    def terms(cls, values: list[str]) -> list[str]:
        return _normalized_terms(values)


class WikiTopicCreate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    domain: Literal['consumer_reference', 'helpdesk_reference']
    topic_key: str = Field(pattern=_TOPIC_KEY.pattern)
    selector: WikiSelector


class WikiEvidenceDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    chunk_id: str = Field(pattern=_CHUNK_ID.pattern)
    quote: str = Field(min_length=1, max_length=4000)
    start_offset: int | None = Field(default=None, ge=0, le=10_000_000)
    end_offset: int | None = Field(default=None, ge=1, le=10_000_000)

    @model_validator(mode='after')
    def offsets(self):
        if (self.start_offset is None) != (self.end_offset is None):
            raise ValueError('Both offsets must be provided together')
        if self.start_offset is not None and self.end_offset <= self.start_offset:
            raise ValueError('end_offset must be greater than start_offset')
        if not self.quote.strip():
            raise ValueError('Quote cannot be blank')
        return self


class WikiClaimDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    key: str = Field(pattern=_CLAIM_KEY.pattern)
    statement: str = Field(min_length=1, max_length=2000)
    conditions: list[str] = Field(default_factory=list, max_length=20)
    exceptions: list[str] = Field(default_factory=list, max_length=20)
    evidence: list[WikiEvidenceDraft] = Field(min_length=1, max_length=8)

    @field_validator('statement')
    @classmethod
    def statement_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Claim statement cannot be blank')
        return value

    @field_validator('conditions', 'exceptions')
    @classmethod
    def short_items(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        for raw in values:
            value = raw.strip()
            if not 1 <= len(value) <= 500:
                raise ValueError('Conditions and exceptions must be 1-500 characters')
            result.append(value)
        return result


class WikiConflictDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    keys: list[str] = Field(min_length=1, max_length=8)
    reason: str = Field(min_length=1, max_length=500)


class WikiExtractOutput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    claims: list[WikiClaimDraft] = Field(default_factory=list, max_length=24)
    open_questions: list[str] = Field(default_factory=list, max_length=20)
    conflicts: list[WikiConflictDraft] = Field(default_factory=list, max_length=20)

    @field_validator('open_questions')
    @classmethod
    def questions(cls, values: list[str]) -> list[str]:
        return [value.strip()[:500] for value in values if value.strip()][:20]


class WikiMergedClaim(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    key: str = Field(pattern=_CLAIM_KEY.pattern)
    statement: str = Field(min_length=1, max_length=2000)
    conditions: list[str] = Field(default_factory=list, max_length=20)
    exceptions: list[str] = Field(default_factory=list, max_length=20)
    evidence_ids: list[str] = Field(min_length=1, max_length=8)

    @field_validator('statement')
    @classmethod
    def statement_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Claim statement cannot be blank')
        return value

    @field_validator('evidence_ids')
    @classmethod
    def ids(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)) or not all(_EVIDENCE_ID.match(value) for value in values):
            raise ValueError('Invalid or repeated evidence reference')
        return values


class WikiMergeOutput(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    title: str = Field(min_length=1, max_length=300)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    claims: list[WikiMergedClaim] = Field(min_length=1, max_length=24)
    related_topics: list[str] = Field(default_factory=list, max_length=20)
    open_questions: list[str] = Field(default_factory=list, max_length=20)
    conflicts: list[WikiConflictDraft] = Field(default_factory=list, max_length=20)

    @field_validator('title')
    @classmethod
    def title_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Topic title cannot be blank')
        return value

    @field_validator('aliases')
    @classmethod
    def aliases(cls, values: list[str]) -> list[str]:
        return _normalized_terms(values)

    @field_validator('related_topics')
    @classmethod
    def related(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            if not _TOPIC_KEY.match(value):
                raise ValueError('Invalid related topic key')
            if value not in result:
                result.append(value)
        return result

    @field_validator('open_questions')
    @classmethod
    def questions(cls, values: list[str]) -> list[str]:
        return [value.strip()[:500] for value in values if value.strip()][:20]


class WikiManualRevisionRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    base_revision_id: str = Field(pattern=_HEX32.pattern)
    client_request_id: str = Field(pattern=_REQUEST_ID.pattern)
    title: str = Field(min_length=1, max_length=300)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    claims: list[WikiClaimDraft] = Field(min_length=1, max_length=24)
    related_topics: list[str] = Field(default_factory=list, max_length=20)
    open_questions: list[str] = Field(default_factory=list, max_length=20)
    note: str = Field(default='', max_length=500)

    @field_validator('title')
    @classmethod
    def title_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError('Topic title cannot be blank')
        return value

    @field_validator('aliases')
    @classmethod
    def aliases(cls, values: list[str]) -> list[str]:
        return _normalized_terms(values)

    @field_validator('related_topics')
    @classmethod
    def related(cls, values: list[str]) -> list[str]:
        result: list[str] = []
        for value in values:
            if not _TOPIC_KEY.match(value):
                raise ValueError('Invalid related topic key')
            if value not in result:
                result.append(value)
        return result

    @field_validator('open_questions')
    @classmethod
    def questions(cls, values: list[str]) -> list[str]:
        return [value.strip()[:500] for value in values if value.strip()][:20]


class WikiPublishRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_active_revision_id: str | None = Field(default=None, pattern=_HEX32.pattern)
    expected_index_id: str = Field(min_length=1, max_length=80)
    client_request_id: str = Field(pattern=_REQUEST_ID.pattern)
    review_note: str = Field(default='', max_length=500)


class WikiWithdrawRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_active_revision_id: str = Field(pattern=_HEX32.pattern)
    client_request_id: str = Field(pattern=_REQUEST_ID.pattern)
    reason: str = Field(min_length=1, max_length=500)
    reason_code: Literal['manual_withdraw', 'policy_change', 'source_issue', 'other'] = 'manual_withdraw'
