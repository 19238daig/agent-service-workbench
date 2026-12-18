"""Validated answer feedback submission."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

FeedbackReason = Literal[
    'irrelevant_citation', 'outdated_policy', 'not_resolved',
    'misunderstood', 'unsafe', 'other',
]


class FeedbackSubmission(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_id: str = Field(min_length=8, max_length=32, pattern=r'^[A-Za-z0-9_-]+$')
    rating: Literal['up', 'down']
    reasons: list[FeedbackReason] = Field(default_factory=list, max_length=6)
    comment: str = Field(default='', max_length=500)

    @field_validator('comment')
    @classmethod
    def clean_comment(cls, value: str) -> str:
        value = value.strip()
        if any(ord(char) < 32 and char not in {'\n', '\t'} for char in value):
            raise ValueError('评论包含不可用字符')
        return value
