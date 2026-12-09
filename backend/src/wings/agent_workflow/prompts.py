"""Git-versioned static Prompt registry with SHA-256 content fingerprints (ADR-0006)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field

from wings.shared import ConfigurationError

_REQUIRED_UNTRUSTED_TAGS: dict[str, str] = {
    "ticket_triage": "<untrusted_worker_message>",
    "compliance_review": "<untrusted_client_submission>",
}


class PromptTemplate(BaseModel):
    """Immutable Git-versioned prompt definition with startup content hash fingerprint."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    description: str = Field(min_length=1)
    system_prompt: str = Field(min_length=1)
    content_sha256: str = Field(min_length=64, max_length=64)
    prompt_version: str = Field(min_length=1)
    source_file: str

    @property
    def key(self) -> str:
        return f"{self.name}_{self.version}"


class PromptRegistry:
    """Read-only registry of Git-versioned PromptTemplates loaded from `config/prompts/`."""

    def __init__(self, prompts: dict[str, PromptTemplate]) -> None:
        self._prompts = dict(prompts)

    @classmethod
    def load_from_dir(cls, prompts_dir: Path) -> PromptRegistry:
        """Load and validate all YAML prompt templates under `prompts_dir`."""
        if not prompts_dir.is_dir():
            raise ConfigurationError(
                f"Prompt directory not found: {prompts_dir}",
                details={"prompts_dir": str(prompts_dir)},
            )

        loaded: dict[str, PromptTemplate] = {}
        for yaml_file in sorted(prompts_dir.glob("*.yaml")):
            raw_text = yaml_file.read_text(encoding="utf-8")
            parsed: Any = yaml.safe_load(raw_text)
            if not isinstance(parsed, dict):
                raise ConfigurationError(
                    f"Prompt YAML must be a mapping: {yaml_file}",
                    details={"file": str(yaml_file)},
                )
            parsed_map = cast(dict[str, Any], parsed)

            name = str(parsed_map.get("name") or "").strip()
            version = str(parsed_map.get("version") or "").strip()
            description = str(parsed_map.get("description") or "").strip()
            system_prompt = str(parsed_map.get("system_prompt") or "").strip()

            if not name or not version or not system_prompt:
                raise ConfigurationError(
                    f"Prompt YAML missing required fields (name/version/system_prompt): "
                    f"{yaml_file}",
                    details={"file": str(yaml_file)},
                )
            required_tag = _REQUIRED_UNTRUSTED_TAGS.get(name)
            if required_tag is not None and required_tag not in system_prompt:
                raise ConfigurationError(
                    f"Prompt '{name}_{version}' must declare untrusted-data delimiter "
                    f"'{required_tag}'",
                    details={"file": str(yaml_file)},
                )

            canonical_payload = f"{name}\n{version}\n{system_prompt}".encode()
            digest = hashlib.sha256(canonical_payload).hexdigest()
            prompt_version = f"{name}_{version}@{digest[:8]}"

            tpl = PromptTemplate(
                name=name,
                version=version,
                description=description or f"{name} {version}",
                system_prompt=system_prompt,
                content_sha256=digest,
                prompt_version=prompt_version,
                source_file=yaml_file.name,
            )
            if tpl.key in loaded:
                raise ConfigurationError(
                    f"Duplicate prompt key '{tpl.key}' in {prompts_dir}",
                    details={"key": tpl.key},
                )
            loaded[tpl.key] = tpl

        if not loaded:
            raise ConfigurationError(
                f"No prompt YAML files found in {prompts_dir}",
                details={"prompts_dir": str(prompts_dir)},
            )
        return cls(loaded)

    def get(self, key: str) -> PromptTemplate:
        """Retrieve a PromptTemplate by canonical key (e.g. 'ticket_triage_v1')."""
        if key not in self._prompts:
            raise ConfigurationError(
                f"Prompt '{key}' is not registered in PromptRegistry",
                details={"key": key, "available": sorted(self._prompts.keys())},
            )
        return self._prompts[key]

    def list_prompts(self) -> list[PromptTemplate]:
        """Return all registered PromptTemplates sorted by key (read-only view)."""
        return [self._prompts[k] for k in sorted(self._prompts.keys())]

    def get_by_version(self, prompt_version: str) -> PromptTemplate | None:
        """Lookup a PromptTemplate by exact `name_vN@sha256[:8]` fingerprint or canonical key."""
        normalized = prompt_version.strip()
        if not normalized:
            return None
        if normalized in self._prompts:
            return self._prompts[normalized]
        for tpl in self._prompts.values():
            if tpl.prompt_version == normalized:
                return tpl
        return None
