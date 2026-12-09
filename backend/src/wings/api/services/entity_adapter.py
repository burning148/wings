"""Canonical entity lookup and state-transition adapter for Ticket and ComplianceReview.

Designed so `Ticket` works immediately and `ComplianceReview` plugs in seamlessly once merged.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal, cast

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings import domain_ledger
from wings.domain_ledger import Client, Site, Ticket, TicketMessage, Worker
from wings.shared import (
    ComplianceReviewStatus,
    ComplianceVerdict,
    RiskLevel,
    TicketStatus,
)

CanonicalEntityType = Literal["Ticket", "ComplianceReview"]

_ENTITY_TYPE_ALIASES: dict[str, CanonicalEntityType] = {
    "ticket": "Ticket",
    "tickets": "Ticket",
    "compliance_review": "ComplianceReview",
    "compliancereview": "ComplianceReview",
    "compliance-review": "ComplianceReview",
    "compliance_reviews": "ComplianceReview",
}


def normalize_entity_type(raw: str) -> CanonicalEntityType:
    """Normalize URL/query entity_type aliases to canonical GLOSSARY.md names."""
    key = raw.strip().lower()
    if key in _ENTITY_TYPE_ALIASES:
        return _ENTITY_TYPE_ALIASES[key]
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=f"Unsupported entity_type '{raw}'. Expected 'Ticket' or 'ComplianceReview'.",
    )


def get_compliance_review_model() -> type[Any] | None:
    """Return ComplianceReview ORM model if present in domain_ledger (plugged in by T6)."""
    return getattr(domain_ledger, "ComplianceReview", None)


@dataclass(slots=True)
class LoadedEntity:
    """Unified handle over a Ticket or ComplianceReview row inside an active AsyncSession."""

    entity_type: CanonicalEntityType
    entity_id: str
    record: Any
    known_names: list[str]
    subject_code: str
    subject_masked_name: str
    site_code: str | None
    site_name: str | None
    client_code: str | None

    @property
    def status(self) -> str:
        return str(self.record.status)

    @property
    def risk_level(self) -> RiskLevel:
        return RiskLevel(str(self.record.risk_level))

    @property
    def turn_no(self) -> int:
        return int(getattr(self.record, "turn_no", 1))

    @property
    def resolved_status_value(self) -> str:
        if self.entity_type == "Ticket":
            return TicketStatus.RESOLVED.value
        return ComplianceReviewStatus.COMPLETED.value

    @property
    def human_takeover_status_value(self) -> str:
        if self.entity_type == "Ticket":
            return TicketStatus.HUMAN_TAKEOVER.value
        return ComplianceReviewStatus.HUMAN_TAKEOVER.value

    @property
    def is_closed(self) -> bool:
        return self.status in (
            TicketStatus.RESOLVED.value,
            ComplianceReviewStatus.COMPLETED.value,
        )

    def mark_resolved(
        self,
        *,
        now: datetime,
        risk_level: RiskLevel | None = None,
        verdict: ComplianceVerdict | None = None,
        is_high_signal: bool = False,
        high_signal_reason: str | None = None,
    ) -> None:
        self.record.status = self.resolved_status_value
        if risk_level is not None:
            self.record.risk_level = risk_level.value
        if verdict is not None and hasattr(self.record, "verdict"):
            self.record.verdict = verdict.value
        if is_high_signal and hasattr(self.record, "is_high_signal"):
            self.record.is_high_signal = True
            if high_signal_reason and not getattr(self.record, "high_signal_reason", None):
                self.record.high_signal_reason = high_signal_reason
        self.record.updated_at = now

    def mark_human_takeover(
        self,
        *,
        now: datetime,
        high_signal_reason: str | None = None,
    ) -> None:
        self.record.status = self.human_takeover_status_value
        if hasattr(self.record, "is_high_signal"):
            self.record.is_high_signal = True
            if high_signal_reason and not getattr(self.record, "high_signal_reason", None):
                self.record.high_signal_reason = high_signal_reason
        self.record.updated_at = now


async def load_entity_for_update(
    session: AsyncSession,
    *,
    entity_type: CanonicalEntityType,
    entity_id: str,
) -> LoadedEntity:
    """Load Ticket or ComplianceReview (with row lock) plus subject metadata for redaction."""
    if entity_type == "Ticket":
        row = (
            await session.execute(
                select(Ticket, Worker, Site, Client)
                .join(Worker, Ticket.worker_id == Worker.id)
                .outerjoin(Site, Ticket.site_id == Site.id)
                .outerjoin(Client, Ticket.client_id == Client.id)
                .where(Ticket.id == entity_id)
                .with_for_update(of=Ticket)
            )
        ).first()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Ticket '{entity_id}' not found",
            )
        ticket, worker, site_raw, client_raw = row
        site = cast(Site | None, site_raw)
        client = cast(Client | None, client_raw)
        return LoadedEntity(
            entity_type="Ticket",
            entity_id=ticket.id,
            record=ticket,
            known_names=[worker.real_name],
            subject_code=worker.worker_code,
            subject_masked_name=worker.masked_name,
            site_code=site.site_code if site is not None else None,
            site_name=site.name if site is not None else None,
            client_code=client.client_code if client is not None else None,
        )

    cr_model = get_compliance_review_model()
    if cr_model is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"ComplianceReview '{entity_id}' not found",
        )
    cr_row = (
        await session.execute(select(cr_model).where(cr_model.id == entity_id).with_for_update())
    ).scalar_one_or_none()
    if cr_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"ComplianceReview '{entity_id}' not found",
        )
    client_obj: Client | None = None
    client_id = getattr(cr_row, "client_id", None)
    if isinstance(client_id, str):
        client_obj = (
            await session.execute(select(Client).where(Client.id == client_id))
        ).scalar_one_or_none()
    site_obj: Site | None = None
    site_id = getattr(cr_row, "site_id", None)
    if isinstance(site_id, str):
        site_obj = (
            await session.execute(select(Site).where(Site.id == site_id))
        ).scalar_one_or_none()

    return LoadedEntity(
        entity_type="ComplianceReview",
        entity_id=str(cr_row.id),
        record=cr_row,
        known_names=[],
        subject_code=client_obj.client_code if client_obj is not None else str(cr_row.id),
        subject_masked_name=client_obj.name if client_obj is not None else "Client",
        site_code=site_obj.site_code if site_obj is not None else None,
        site_name=site_obj.name if site_obj is not None else None,
        client_code=client_obj.client_code if client_obj is not None else None,
    )


def append_ticket_timeline_message(
    session: AsyncSession,
    *,
    entity: LoadedEntity,
    role: Literal["assistant", "operator"],
    content_redacted: str,
    now: datetime,
) -> None:
    """Append a redacted timeline entry when the entity is a Ticket."""
    if entity.entity_type != "Ticket":
        return
    session.add(
        TicketMessage(
            id=f"MSG-{uuid.uuid4().hex[:12]}",
            ticket_id=entity.entity_id,
            turn_no=entity.turn_no,
            role=role,
            content_redacted=content_redacted,
            event_id=None,
            occurred_at=now,
            created_at=now,
        )
    )
