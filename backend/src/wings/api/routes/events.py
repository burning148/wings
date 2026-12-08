"""Standard event ingestion endpoints (`POST /api/v1/events/ticket-messages`)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow import (
    TicketTurnInput,
    TicketWorkflowDependencies,
    run_ticket_turn,
)
from wings.compliance_knowledge import ComplianceKnowledgeService
from wings.domain_ledger import IngestedEvent, Site, Ticket, TicketMessage, Worker
from wings.intake_and_guard import prescreen_ticket_message
from wings.shared import (
    ActorRole,
    EvidenceCitation,
    OutboundOrigin,
    RiskLevel,
    TicketStatus,
)


def _empty_citations() -> list[EvidenceCitation]:
    return []


class TicketMessageEventRequest(BaseModel):
    """Standard event payload for ingesting a Worker Ticket message."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=128)
    worker_code: str = Field(min_length=1, max_length=64)
    content: str = Field(min_length=1)
    occurred_at: datetime
    ticket_id: str | None = Field(default=None, max_length=64)
    site_code: str | None = Field(default=None, max_length=64)
    execution: Literal["sync", "deferred"] = "sync"


class TicketMessageEventResponse(BaseModel):
    """Unified response returned for both sync (200 OK) and deferred (202 Accepted) intake."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    idempotent_replay: bool = False
    execution: Literal["sync", "deferred"]
    entity_type: Literal["Ticket"] = "Ticket"
    entity_id: str
    ticket_id: str
    turn_no: int
    thread_id: str
    status: TicketStatus
    prescreen_risk_level: RiskLevel
    risk_level: RiskLevel
    guardrail_reasons: list[str]
    disposition_plan_id: str | None = None
    approval_request_id: str | None = None
    assigned_role: ActorRole | None = None
    due_at: datetime | None = None
    outbound_message_id: str | None = None
    outbound_content: str | None = None
    outbound_origin: OutboundOrigin | None = None
    trace_id: str | None = None
    evidence_citations: list[EvidenceCitation] = Field(default_factory=_empty_citations)
    prompt_version: str | None = None
    rule_set_version: str | None = None


def build_events_router(
    *,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    get_workflow_deps: Callable[[], TicketWorkflowDependencies],
    verify_token: Callable[[Request], Awaitable[None]],
) -> APIRouter:
    """Create the standard event ingestion router."""
    router = APIRouter(prefix="/api/v1/events", tags=["events"])

    @router.post(
        "/ticket-messages",
        response_model=TicketMessageEventResponse,
        responses={
            200: {"model": TicketMessageEventResponse},
            202: {"model": TicketMessageEventResponse},
        },
        operation_id="ingestTicketMessageEvent",
        dependencies=[Depends(verify_token)],
    )
    async def ingest_ticket_message_event(
        payload: TicketMessageEventRequest,
        response: Response,
    ) -> TicketMessageEventResponse:
        session_factory = get_session_factory()
        now = datetime.now(tz=UTC)

        # 1. Global event_id idempotency check + inline zero-cost deterministic prescreen
        async with session_factory() as session, session.begin():
            existing_event = (
                await session.execute(
                    select(IngestedEvent).where(IngestedEvent.event_id == payload.event_id)
                )
            ).scalar_one_or_none()
            if existing_event is not None:
                response.status_code = existing_event.response_status_code
                replayed = TicketMessageEventResponse.model_validate(
                    existing_event.response_payload
                )
                return replayed.model_copy(update={"idempotent_replay": True})

            worker = (
                await session.execute(
                    select(Worker).where(
                        or_(
                            Worker.worker_code == payload.worker_code,
                            Worker.id == payload.worker_code,
                        )
                    )
                )
            ).scalar_one_or_none()
            if worker is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Worker '{payload.worker_code}' not found",
                )

            site: Site | None = None
            if payload.site_code is not None and payload.site_code.strip():
                site_key = payload.site_code.strip()
                site = (
                    await session.execute(
                        select(Site).where(or_(Site.site_code == site_key, Site.id == site_key))
                    )
                ).scalar_one_or_none()
            elif worker.primary_site_id is not None:
                site = (
                    await session.execute(select(Site).where(Site.id == worker.primary_site_id))
                ).scalar_one_or_none()

            city_code = site.city_code if site is not None else worker.primary_city_code
            client_id = site.client_id if site is not None else None
            site_id = site.id if site is not None else worker.primary_site_id

            knowledge_service = ComplianceKnowledgeService(session)
            prescreen = await prescreen_ticket_message(
                raw_content=payload.content,
                known_names=[worker.real_name],
                city_code=city_code,
                knowledge_service=knowledge_service,
            )

            ticket_id = (
                payload.ticket_id.strip()
                if payload.ticket_id and payload.ticket_id.strip()
                else f"TKT-{uuid.uuid4().hex[:10].upper()}"
            )
            turn_no = 1
            thread_id = f"ticket:{ticket_id}:turn:{turn_no}"
            prescreen_dump = prescreen.model_dump(mode="json")

            db_ticket = (
                await session.execute(select(Ticket).where(Ticket.id == ticket_id))
            ).scalar_one_or_none()
            if db_ticket is None:
                db_ticket = Ticket(
                    id=ticket_id,
                    worker_id=worker.id,
                    client_id=client_id,
                    site_id=site_id,
                    status=TicketStatus.PROCESSING.value,
                    turn_no=turn_no,
                    run_claimed_turn_no=1 if payload.execution == "sync" else 0,
                    risk_level=prescreen.risk_floor.value,
                    prescreen_risk_level=prescreen.risk_floor.value,
                    city_code=city_code,
                    thread_id=thread_id,
                    latest_prescreen_payload=prescreen_dump,
                    guardrail_reasons=list(prescreen.guardrail_reasons),
                    cumulative_cost_cny=Decimal("0"),
                    is_high_signal=False,
                    high_signal_reason=None,
                    created_at=now,
                    updated_at=now,
                )
                session.add(db_ticket)
                await session.flush()
            else:
                turn_no = db_ticket.turn_no + 1
                thread_id = f"ticket:{ticket_id}:turn:{turn_no}"
                db_ticket.turn_no = turn_no
                db_ticket.thread_id = thread_id
                db_ticket.status = TicketStatus.PROCESSING.value
                db_ticket.prescreen_risk_level = prescreen.risk_floor.value
                db_ticket.risk_level = RiskLevel.escalate(
                    RiskLevel(db_ticket.risk_level), prescreen.risk_floor
                ).value
                db_ticket.latest_prescreen_payload = prescreen_dump
                db_ticket.guardrail_reasons = list(prescreen.guardrail_reasons)
                if payload.execution == "sync":
                    db_ticket.run_claimed_turn_no = turn_no
                db_ticket.updated_at = now

            session.add(
                TicketMessage(
                    id=f"MSG-{uuid.uuid4().hex[:12]}",
                    ticket_id=ticket_id,
                    turn_no=turn_no,
                    role="worker",
                    content_redacted=prescreen.redacted_content,
                    event_id=payload.event_id,
                    occurred_at=payload.occurred_at,
                    created_at=now,
                )
            )

            initial_resp = TicketMessageEventResponse(
                event_id=payload.event_id,
                idempotent_replay=False,
                execution=payload.execution,
                entity_id=ticket_id,
                ticket_id=ticket_id,
                turn_no=turn_no,
                thread_id=thread_id,
                status=TicketStatus.PROCESSING,
                prescreen_risk_level=prescreen.risk_floor,
                risk_level=prescreen.risk_floor,
                guardrail_reasons=list(prescreen.guardrail_reasons),
                rule_set_version=prescreen.rule_set_version,
            )

            ingested_id = f"EVT-{uuid.uuid4().hex[:12]}"
            session.add(
                IngestedEvent(
                    id=ingested_id,
                    event_id=payload.event_id,
                    stream_type="ticket_message",
                    entity_type="Ticket",
                    entity_id=ticket_id,
                    turn_no=turn_no,
                    thread_id=thread_id,
                    execution_mode=payload.execution,
                    response_status_code=(
                        status.HTTP_202_ACCEPTED
                        if payload.execution == "deferred"
                        else status.HTTP_200_OK
                    ),
                    response_payload=initial_resp.model_dump(mode="json"),
                    occurred_at=payload.occurred_at,
                    created_at=now,
                )
            )

        # 2. Deferred mode: return 202 Accepted immediately (<50ms, zero LLM)
        if payload.execution == "deferred":
            response.status_code = status.HTTP_202_ACCEPTED
            return initial_resp

        # 3. Sync mode: run full LangGraph turn synchronously and cache final redacted response
        deps = get_workflow_deps()
        turn_result = await run_ticket_turn(
            deps=deps,
            turn_input=TicketTurnInput(ticket_id=ticket_id, turn_no=turn_no),
        )

        final_resp = TicketMessageEventResponse(
            event_id=payload.event_id,
            idempotent_replay=False,
            execution="sync",
            entity_id=turn_result.entity_id,
            ticket_id=turn_result.ticket_id,
            turn_no=turn_result.turn_no,
            thread_id=turn_result.thread_id,
            status=turn_result.status,
            prescreen_risk_level=turn_result.prescreen_risk_level,
            risk_level=turn_result.risk_level,
            guardrail_reasons=list(turn_result.guardrail_reasons),
            disposition_plan_id=turn_result.disposition_plan_id,
            approval_request_id=turn_result.approval_request_id,
            assigned_role=turn_result.assigned_role,
            due_at=turn_result.due_at,
            outbound_message_id=turn_result.outbound_message_id,
            outbound_content=turn_result.outbound_content,
            outbound_origin=turn_result.outbound_origin,
            trace_id=turn_result.trace_id,
            evidence_citations=list(turn_result.evidence_citations),
            prompt_version=turn_result.prompt_version,
            rule_set_version=turn_result.rule_set_version,
        )

        async with session_factory() as session, session.begin():
            evt_row = (
                await session.execute(
                    select(IngestedEvent).where(IngestedEvent.event_id == payload.event_id)
                )
            ).scalar_one()
            evt_row.response_status_code = status.HTTP_200_OK
            evt_row.response_payload = final_resp.model_dump(mode="json")

        response.status_code = status.HTTP_200_OK
        return final_resp

    return router
