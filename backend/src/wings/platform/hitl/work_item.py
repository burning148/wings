"""WorkItem Protocol, projection DTO, and plugin registry (ADR-0008)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from wings.shared import ComplianceVerdict, DomainValidationError, RiskLevel

WorkItemType = str


def _empty_metadata() -> dict[str, Any]:
    return {}


class WorkItemSummaryProjection(BaseModel):
    """Uniform workspace summary card projection produced by each WorkItemPlugin."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    work_item_type: WorkItemType
    work_item_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    subtitle: str = ""
    status: str = Field(min_length=1)
    risk_level: RiskLevel
    subject_code: str = Field(min_length=1)
    subject_masked_name: str = Field(min_length=1)
    updated_at: datetime
    metadata: dict[str, Any] = Field(default_factory=_empty_metadata)


@runtime_checkable
class WorkItemHandle(Protocol):
    """Unified handle over a locked vertical WorkItem inside an active AsyncSession."""

    @property
    def work_item_type(self) -> WorkItemType: ...

    @property
    def work_item_id(self) -> str: ...

    @property
    def status(self) -> str: ...

    @property
    def risk_level(self) -> RiskLevel: ...

    @property
    def turn_no(self) -> int: ...

    @property
    def known_names(self) -> list[str]: ...

    @property
    def subject_code(self) -> str: ...

    @property
    def subject_masked_name(self) -> str: ...

    @property
    def site_code(self) -> str | None: ...

    @property
    def site_name(self) -> str | None: ...

    @property
    def client_code(self) -> str | None: ...

    @property
    def verdict(self) -> str | None: ...

    @property
    def resolved_status_value(self) -> str: ...

    @property
    def human_takeover_status_value(self) -> str: ...

    @property
    def is_closed(self) -> bool: ...

    def mark_resolved(
        self,
        *,
        now: datetime,
        risk_level: RiskLevel | None = None,
        verdict: ComplianceVerdict | None = None,
        is_high_signal: bool = False,
        high_signal_reason: str | None = None,
    ) -> None: ...

    def mark_human_takeover(
        self,
        *,
        now: datetime,
        high_signal_reason: str | None = None,
    ) -> None: ...

    def escalate_risk(
        self,
        *,
        risk_level: RiskLevel,
        now: datetime,
    ) -> None: ...

    def append_timeline_message(
        self,
        session: AsyncSession,
        *,
        role: Literal["assistant", "operator"],
        content_redacted: str,
        now: datetime,
    ) -> None: ...


@runtime_checkable
class WorkItemPlugin(Protocol):
    """Plugin contract implemented by each vertical WorkItem package (ADR-0008)."""

    @property
    def work_item_type(self) -> WorkItemType: ...

    @property
    def aliases(self) -> tuple[str, ...]: ...

    async def load_for_update(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> WorkItemHandle: ...

    def project_summary(self, handle: WorkItemHandle) -> WorkItemSummaryProjection: ...


class WorkItemRegistry:
    """In-process registry mapping canonical WorkItem types and aliases to plugins."""

    def __init__(self) -> None:
        self._plugins: dict[str, WorkItemPlugin] = {}
        self._alias_map: dict[str, str] = {}

    def register(self, plugin: WorkItemPlugin) -> None:
        """Register a WorkItemPlugin with unique canonical type and aliases."""
        canonical = plugin.work_item_type.strip()
        if not canonical:
            raise DomainValidationError("WorkItemPlugin.work_item_type must not be empty")
        if canonical in self._plugins:
            raise DomainValidationError(
                f"Duplicate WorkItemPlugin registration for '{canonical}'",
                details={"work_item_type": canonical},
            )

        canonical_key = canonical.lower()
        if canonical_key in self._alias_map:
            raise DomainValidationError(
                f"WorkItemPlugin type '{canonical}' collides with existing alias",
                details={"work_item_type": canonical, "owner": self._alias_map[canonical_key]},
            )

        normalized_aliases: list[str] = [canonical_key]
        for raw_alias in plugin.aliases:
            alias_key = raw_alias.strip().lower()
            if not alias_key:
                raise DomainValidationError(
                    f"Empty alias in WorkItemPlugin '{canonical}'",
                    details={"work_item_type": canonical},
                )
            if alias_key in self._alias_map and self._alias_map[alias_key] != canonical:
                raise DomainValidationError(
                    f"Alias '{raw_alias}' for '{canonical}' conflicts with "
                    f"'{self._alias_map[alias_key]}'",
                    details={"alias": raw_alias, "work_item_type": canonical},
                )
            if alias_key not in normalized_aliases:
                normalized_aliases.append(alias_key)

        self._plugins[canonical] = plugin
        for alias_key in normalized_aliases:
            self._alias_map[alias_key] = canonical

    def normalize_type(self, raw: str) -> WorkItemType:
        """Normalize a URL/query type or alias to its registered canonical WorkItemType."""
        key = raw.strip().lower()
        canonical = self._alias_map.get(key)
        if canonical is None:
            supported = ", ".join(self._plugins.keys()) or "<none>"
            raise DomainValidationError(
                f"Unsupported work_item_type '{raw}'. Registered types: {supported}.",
                details={"work_item_type": raw},
            )
        return canonical

    def get(self, raw_or_canonical: str) -> WorkItemPlugin:
        """Look up a registered WorkItemPlugin by canonical name or alias."""
        canonical = self.normalize_type(raw_or_canonical)
        return self._plugins[canonical]

    def registered_types(self) -> tuple[WorkItemType, ...]:
        """Return registered canonical WorkItem types in registration order."""
        return tuple(self._plugins.keys())

    def list_plugins(self) -> tuple[WorkItemPlugin, ...]:
        """Return all registered WorkItemPlugin instances in registration order."""
        return tuple(self._plugins.values())

    async def load_for_update(
        self,
        session: AsyncSession,
        *,
        work_item_type: str,
        work_item_id: str,
    ) -> WorkItemHandle:
        """Normalize work_item_type and delegate row-locked loading to its plugin."""
        plugin = self.get(work_item_type)
        return await plugin.load_for_update(session, work_item_id)
