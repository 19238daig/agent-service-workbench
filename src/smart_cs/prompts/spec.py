"""Validated prompt specifications.

A prompt file is a small, versioned contract: role + name + version identify it,
and ``system`` is the exact text sent to the model. Dynamic suffixes that depend
on runtime schemas stay in code; the file only holds the stable instruction.
"""
from __future__ import annotations

import hashlib
import json
from pydantic import BaseModel, ConfigDict, Field, field_validator


class PromptSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    role: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    name: str = Field(default="system", pattern=r"^[a-z][a-z0-9_]*$")
    version: str = Field(pattern=r"^v[0-9]+$")
    description: str = ""
    created_at: str | None = None
    changelog: str = ""
    system: str = Field(min_length=1)
    variables: list[str] = Field(default_factory=list)
    few_shot: list[dict] = Field(default_factory=list)

    @field_validator("variables")
    @classmethod
    def _unique_variables(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("variables must be unique")
        return value

    @property
    def key(self) -> str:
        return f"{self.role}.{self.name}"

    @property
    def sha256(self) -> str:
        payload = json.dumps(
            {"system": self.system, "few_shot": self.few_shot},
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()