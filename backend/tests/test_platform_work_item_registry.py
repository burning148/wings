"""wings.platform.hitl.WorkItemRegistry 与 WorkItemPlugin 契约的单元测试（ADR-0008）。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from wings.platform.hitl import (
    WorkItemHandle,
    WorkItemPlugin,
    WorkItemRegistry,
    WorkItemSummaryProjection,
)
from wings.shared import (
    ComplianceVerdict,
    DomainValidationError,
    EntityNotFoundError,
    RiskLevel,
)


class _DummySession:
    pass


class _StubWorkItemHandle:
    def __init__(self, *, work_item_type: str, work_item_id: str) -> None:
        self._work_item_type = work_item_type
        self._work_item_id = work_item_id
        self._status = "open"
        self._risk_level = RiskLevel.LOW
        self._turn_no = 1
        self.messages: list[tuple[str, str]] = []

    @property
    def work_item_type(self) -> str:
        return self._work_item_type

    @property
    def work_item_id(self) -> str:
        return self._work_item_id

    @property
    def status(self) -> str:
        return self._status

    @property
    def risk_level(self) -> RiskLevel:
        return self._risk_level

    @property
    def turn_no(self) -> int:
        return self._turn_no

    @property
    def known_names(self) -> list[str]:
        return ["张三"]

    @property
    def subject_code(self) -> str:
        return "WK-1001"

    @property
    def subject_masked_name(self) -> str:
        return "张*"

    @property
    def site_code(self) -> str | None:
        return "ST-SH-01"

    @property
    def site_name(self) -> str | None:
        return "虹桥枢纽站"

    @property
    def client_id(self) -> str | None:
        return "CLI-001"

    @property
    def site_id(self) -> str | None:
        return "SITE-SH-01"

    @property
    def client_code(self) -> str | None:
        return "CL-001"

    @property
    def verdict(self) -> str | None:
        return None

    @property
    def resolved_status_value(self) -> str:
        return "resolved"

    @property
    def human_takeover_status_value(self) -> str:
        return "human_takeover"

    @property
    def is_closed(self) -> bool:
        return self._status == "resolved"

    def mark_resolved(
        self,
        *,
        now: datetime,
        risk_level: RiskLevel | None = None,
        verdict: ComplianceVerdict | None = None,
        is_high_signal: bool = False,
        high_signal_reason: str | None = None,
    ) -> None:
        _ = (now, verdict, is_high_signal, high_signal_reason)
        self._status = "resolved"
        if risk_level is not None:
            self._risk_level = risk_level

    def mark_human_takeover(
        self,
        *,
        now: datetime,
        high_signal_reason: str | None = None,
    ) -> None:
        _ = (now, high_signal_reason)
        self._status = "human_takeover"

    def escalate_risk(
        self,
        *,
        risk_level: RiskLevel,
        now: datetime,
    ) -> None:
        _ = now
        self._risk_level = risk_level

    def append_timeline_message(
        self,
        session: AsyncSession,
        *,
        role: Literal["assistant", "operator"],
        content_redacted: str,
        now: datetime,
    ) -> None:
        _ = (session, now)
        self.messages.append((role, content_redacted))


class _StubWorkItemPlugin:
    def __init__(
        self,
        *,
        work_item_type: str,
        aliases: tuple[str, ...],
        existing_ids: set[str] | None = None,
    ) -> None:
        self._work_item_type = work_item_type
        self._aliases = aliases
        self._existing_ids = existing_ids if existing_ids is not None else {"ITEM-1"}
        self.last_session: AsyncSession | None = None

    @property
    def work_item_type(self) -> str:
        return self._work_item_type

    @property
    def aliases(self) -> tuple[str, ...]:
        return self._aliases

    async def load_for_update(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> WorkItemHandle:
        self.last_session = session
        if work_item_id not in self._existing_ids:
            raise EntityNotFoundError(f"{self._work_item_type} '{work_item_id}' not found")
        return _StubWorkItemHandle(
            work_item_type=self._work_item_type,
            work_item_id=work_item_id,
        )

    def project_summary(self, handle: WorkItemHandle) -> WorkItemSummaryProjection:
        return WorkItemSummaryProjection(
            work_item_type=handle.work_item_type,
            work_item_id=handle.work_item_id,
            title=f"{handle.work_item_type} {handle.work_item_id}",
            subtitle=handle.site_name or "",
            status=handle.status,
            risk_level=handle.risk_level,
            subject_code=handle.subject_code,
            subject_masked_name=handle.subject_masked_name,
            updated_at=datetime(2026, 12, 18, 12, 0, tzinfo=UTC),
        )


async def test_work_item_registry_normalizes_aliases_and_delegates_load_and_projection() -> None:
    registry = WorkItemRegistry()
    ticket_plugin = _StubWorkItemPlugin(
        work_item_type="Ticket",
        aliases=("ticket", "tickets"),
        existing_ids={"TK-1001"},
    )
    review_plugin = _StubWorkItemPlugin(
        work_item_type="ComplianceReview",
        aliases=("compliance_review", "compliance-review"),
        existing_ids={"CR-2001"},
    )
    assert isinstance(ticket_plugin, WorkItemPlugin)

    registry.register(ticket_plugin)
    registry.register(review_plugin)

    assert registry.registered_types() == ("Ticket", "ComplianceReview")
    assert registry.normalize_type("TICKETS") == "Ticket"
    assert registry.normalize_type(" compliance-review ") == "ComplianceReview"
    assert registry.get("ticket") is ticket_plugin

    fake_session = cast(AsyncSession, _DummySession())
    handle = await registry.load_for_update(
        fake_session,
        work_item_type="tickets",
        work_item_id="TK-1001",
    )
    assert ticket_plugin.last_session is fake_session
    assert handle.work_item_type == "Ticket"
    assert handle.work_item_id == "TK-1001"

    projection = ticket_plugin.project_summary(handle)
    assert projection.title == "Ticket TK-1001"
    assert projection.subject_code == "WK-1001"

    with pytest.raises(EntityNotFoundError):
        await registry.load_for_update(
            fake_session,
            work_item_type="Ticket",
            work_item_id="TK-MISSING",
        )


def test_work_item_registry_rejects_duplicates_collisions_and_unknown_types() -> None:
    registry = WorkItemRegistry()
    registry.register(_StubWorkItemPlugin(work_item_type="Ticket", aliases=("tickets",)))

    with pytest.raises(DomainValidationError, match="Duplicate WorkItemPlugin"):
        registry.register(_StubWorkItemPlugin(work_item_type="Ticket", aliases=()))

    with pytest.raises(DomainValidationError, match="collides with existing alias"):
        registry.register(_StubWorkItemPlugin(work_item_type="Tickets", aliases=()))

    with pytest.raises(DomainValidationError, match="conflicts with 'Ticket'"):
        registry.register(
            _StubWorkItemPlugin(work_item_type="AttendanceAppeal", aliases=("tickets",))
        )

    with pytest.raises(DomainValidationError, match="Empty alias"):
        registry.register(_StubWorkItemPlugin(work_item_type="ContractReview", aliases=("   ",)))

    with pytest.raises(DomainValidationError, match="Unsupported work_item_type"):
        registry.normalize_type("UnknownItem")
