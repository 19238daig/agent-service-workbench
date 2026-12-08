"""Filesystem-backed prompt registry with explicit version selection.

Resolution order for a version:
1. explicit ``version`` argument;
2. ``PROMPT_VERSION_<ROLE>_<NAME>`` environment variable;
3. ``PROMPT_VERSION_<ROLE>`` environment variable;
4. ``v1``.

The default deliberately stays at ``v1`` instead of "latest" so adding a new
experimental prompt file cannot silently change production behavior.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import ValidationError

from smart_cs.prompts.spec import PromptSpec

DEFAULT_VERSION = "v1"
_VERSION_FILE = re.compile(r"^(v[0-9]+)\.ya?ml$")


class PromptNotFound(LookupError):
    """Raised when a role/name/version combination has no prompt file."""


def prompt_root() -> Path:
    override = os.getenv("SMART_CS_PROMPT_ROOT", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    # Container installs the wheel into site-packages; the project root is
    # mounted/copied separately and must win over the package location.
    project = os.getenv("SMART_CS_PROJECT_ROOT", "").strip()
    if project:
        return Path(project).expanduser().resolve() / "prompts"
    # src/smart_cs/prompts/registry.py -> repository root
    return Path(__file__).resolve().parents[3] / "prompts"


def _env_key(role: str, name: str) -> str:
    return f"PROMPT_VERSION_{role.upper()}_{name.upper()}"


def _role_env_key(role: str) -> str:
    return f"PROMPT_VERSION_{role.upper()}"


def resolve_version(role: str, name: str = "system", version: str | None = None) -> str:
    if version:
        return version
    return (
        os.getenv(_env_key(role, name), "").strip()
        or os.getenv(_role_env_key(role), "").strip()
        or DEFAULT_VERSION
    )


def _prompt_path(role: str, name: str, version: str) -> Path:
    return prompt_root() / role / name / f"{version}.yaml"


@lru_cache(maxsize=64)
def _load(role: str, name: str, version: str) -> PromptSpec:
    path = _prompt_path(role, name, version)
    if not path.is_file():
        available = ", ".join(list_versions(role, name)) or "none"
        raise PromptNotFound(
            f"prompt {role}.{name}@{version} not found at {path}; available: {available}"
        )
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ValueError(f"invalid YAML in {path}: {error}") from error
    if not isinstance(raw, dict):
        raise ValueError(f"prompt file must contain a mapping: {path}")
    try:
        spec = PromptSpec.model_validate(raw)
    except ValidationError as error:
        raise ValueError(f"invalid prompt spec in {path}: {error}") from error
    if (spec.role, spec.name, spec.version) != (role, name, version):
        raise ValueError(
            f"prompt identity mismatch in {path}: "
            f"file says {spec.role}.{spec.name}@{spec.version}"
        )
    return spec


def list_versions(role: str, name: str = "system") -> list[str]:
    folder = prompt_root() / role / name
    if not folder.is_dir():
        return []
    versions = [m.group(1) for path in folder.iterdir() if (m := _VERSION_FILE.match(path.name))]
    return sorted(versions, key=lambda value: int(value[1:]))


def get_prompt(role: str, name: str = "system", version: str | None = None) -> PromptSpec:
    return _load(role, name, resolve_version(role, name, version))


def get_prompt_text(role: str, name: str = "system", version: str | None = None) -> str:
    return get_prompt(role, name, version).system


def active_prompt_versions() -> dict[str, str]:
    """Return the resolved version for every prompt file currently on disk."""
    root = prompt_root()
    if not root.is_dir():
        return {}
    active: dict[str, str] = {}
    for role_dir in sorted(path for path in root.iterdir() if path.is_dir()):
        for name_dir in sorted(path for path in role_dir.iterdir() if path.is_dir()):
            versions = list_versions(role_dir.name, name_dir.name)
            if not versions:
                continue
            active[f"{role_dir.name}.{name_dir.name}"] = resolve_version(role_dir.name, name_dir.name)
    return active


def prompt_manifest() -> dict[str, dict[str, str]]:
    """Version + hash for every active prompt, safe to persist with a run."""
    manifest: dict[str, dict[str, str]] = {}
    for key, version in active_prompt_versions().items():
        role, name = key.split(".", 1)
        spec = get_prompt(role, name, version)
        manifest[key] = {"version": spec.version, "sha256": spec.sha256}
    return manifest


def reload_prompts() -> None:
    """Clear the cache (used by tests and by the A/B runner)."""
    _load.cache_clear()