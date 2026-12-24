"""处置事项（WorkItem）协议、投影 DTO 与插件注册表（ADR-0008）。"""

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
    """由各 WorkItemPlugin 产出的统一工作空间摘要卡片投影。"""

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
    """在活跃 AsyncSession 中对已加锁垂直领域处置事项（WorkItem）的统一操作句柄。"""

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
    def client_id(self) -> str | None: ...

    @property
    def site_id(self) -> str | None: ...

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
    """由各垂直领域处置事项（WorkItem）包实现的插件契约（ADR-0008）。"""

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
    """进程内注册表，将规范 WorkItem 类型及其别名映射到对应插件。"""

    def __init__(self) -> None:
        self._plugins: dict[str, WorkItemPlugin] = {}
        self._alias_map: dict[str, str] = {}

    def register(self, plugin: WorkItemPlugin) -> None:
        """注册具有唯一规范类型与别名的 WorkItemPlugin。"""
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
        """将 URL/查询类型或别名规范化为已注册的规范 WorkItemType。"""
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
        """按规范名称或别名查找已注册的 WorkItemPlugin。"""
        canonical = self.normalize_type(raw_or_canonical)
        return self._plugins[canonical]

    def registered_types(self) -> tuple[WorkItemType, ...]:
        """按注册顺序返回已注册的规范 WorkItem 类型。"""
        return tuple(self._plugins.keys())

    def list_plugins(self) -> tuple[WorkItemPlugin, ...]:
        """按注册顺序返回所有已注册的 WorkItemPlugin 实例。"""
        return tuple(self._plugins.values())

    async def load_for_update(
        self,
        session: AsyncSession,
        *,
        work_item_type: str,
        work_item_id: str,
    ) -> WorkItemHandle:
        """规范化 work_item_type 并委托对应插件执行行锁加载。"""
        plugin = self.get(work_item_type)
        return await plugin.load_for_update(session, work_item_id)
