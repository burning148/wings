"""ComplianceReview vertical ingestion service (`/api/v1/events/compliance-reviews`, ADR-0008)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.compliance_knowledge import ComplianceKnowledgeService
from wings.domain_ledger import Client, ComplianceReview, IngestedEvent, Site, Worker
from wings.intake_and_guard import prescreen_compliance_review
from wings.platform.agent_runtime import WorkflowDependencies
from wings.shared import (
    ActorRole,
    ComplianceReviewStatus,
    ComplianceReviewType,
    ComplianceVerdict,
    ComplianceViolation,
    DomainValidationError,
    EntityNotFoundError,
    EvidenceCitation,
    IdempotencyConflictError,
    OutboundOrigin,
    PreviousViolationCheck,
    RiskLevel,
)
from wings.verticals.compliance_reviews.workflow import (
    ComplianceReviewRunInput,
    run_compliance_review_turn,
)


def _empty_citations() -> list[EvidenceCitation]:
    return []


def _empty_violations() -> list[ComplianceViolation]:
    return []


def _empty_previous_checks() -> list[PreviousViolationCheck]:
    return []


class ComplianceReviewEventRequest(BaseModel):
    """Standard event payload for ingesting a B-side Client ComplianceReview request."""

    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(min_length=1, max_length=128)
    client_code: str = Field(min_length=1, max_length=64)
    review_type: ComplianceReviewType
    target_text: str | None = Field(default=None)
    settlement_batch_code: str | None = Field(default=None, max_length=64)
    site_code: str | None = Field(default=None, max_length=64)
    previous_review_id: str | None = Field(default=None, max_length=64)
    occurred_at: datetime | None = Field(default=None)
    execution: Literal["sync", "deferred"] = "sync"

    @model_validator(mode="after")
    def _validate_payload_by_review_type(self) -> ComplianceReviewEventRequest:
        if self.review_type in (
            ComplianceReviewType.JOB_POSTING,
            ComplianceReviewType.MANAGEMENT_SCRIPT,
        ):
            if self.target_text is None or not self.target_text.strip():
                raise ValueError(
                    f"target_text is required when review_type is '{self.review_type.value}'"
                )
        elif self.review_type == ComplianceReviewType.SETTLEMENT_BATCH and (
            self.settlement_batch_code is None or not self.settlement_batch_code.strip()
        ):
            raise ValueError(
                "settlement_batch_code is required when review_type is 'settlement_batch'"
            )
        return self


class ComplianceReviewEventResponse(BaseModel):
    """Unified response for sync (200 OK) and deferred (202 Accepted) review intake."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    idempotent_replay: bool = False
    execution: Literal["sync", "deferred"]
    entity_type: Literal["ComplianceReview"] = "ComplianceReview"
    entity_id: str
    review_id: str
    review_code: str
    review_type: ComplianceReviewType
    previous_review_id: str | None = None
    turn_no: int = 1
    thread_id: str
    status: ComplianceReviewStatus
    verdict: ComplianceVerdict | None = None
    proposed_verdict: ComplianceVerdict | None = None
    prescreen_risk_level: RiskLevel
    risk_level: RiskLevel
    guardrail_reasons: list[str]
    violations: list[ComplianceViolation] = Field(default_factory=_empty_violations)
    previous_violation_checks: list[PreviousViolationCheck] = Field(
        default_factory=_empty_previous_checks
    )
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


class ComplianceReviewIntakeService:
    """Idempotent ComplianceReview ingestion, prescreening, and workflow dispatch."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        get_workflow_deps: Callable[[], WorkflowDependencies],
    ) -> None:
        self._session_factory = session_factory
        self._get_workflow_deps = get_workflow_deps

    async def ingest(
        self,
        payload: ComplianceReviewEventRequest,
    ) -> tuple[int, ComplianceReviewEventResponse]:
        """Ingest a B-side ComplianceReview event and return `(http_status_code, response)`."""
        now = datetime.now(tz=UTC)
        occurred_at = payload.occurred_at or now
        batch_code = (
            payload.settlement_batch_code.strip()
            if payload.settlement_batch_code and payload.settlement_batch_code.strip()
            else None
        )

        async with self._session_factory() as session, session.begin():
            existing_event = (
                await session.execute(
                    select(IngestedEvent).where(IngestedEvent.event_id == payload.event_id)
                )
            ).scalar_one_or_none()
            if existing_event is not None:
                if existing_event.stream_type != "compliance_review":
                    raise IdempotencyConflictError(
                        f"event_id '{payload.event_id}' already ingested for stream "
                        f"'{existing_event.stream_type}'"
                    )
                replayed = ComplianceReviewEventResponse.model_validate(
                    existing_event.response_payload
                )
                return existing_event.response_status_code, replayed.model_copy(
                    update={"idempotent_replay": True}
                )

            client_key = payload.client_code.strip()
            client_row = (
                await session.execute(
                    select(Client).where(
                        or_(
                            Client.client_code == client_key,
                            Client.id == client_key,
                        )
                    )
                )
            ).scalar_one_or_none()
            if client_row is None:
                raise EntityNotFoundError(f"Client '{payload.client_code}' not found")

            site: Site | None = None
            if payload.site_code is not None and payload.site_code.strip():
                site_key = payload.site_code.strip()
                site = (
                    await session.execute(
                        select(Site).where(or_(Site.site_code == site_key, Site.id == site_key))
                    )
                ).scalar_one_or_none()
                if site is None:
                    raise EntityNotFoundError(f"Site '{payload.site_code}' not found")
                if site.client_id != client_row.id:
                    raise DomainValidationError(
                        f"Site '{payload.site_code}' does not belong to Client "
                        f"'{client_row.client_code}'"
                    )

            resolved_previous_review_id: str | None = None
            if payload.previous_review_id is not None and payload.previous_review_id.strip():
                prev_key = payload.previous_review_id.strip()
                prior_review = (
                    await session.execute(
                        select(ComplianceReview).where(
                            or_(
                                ComplianceReview.id == prev_key,
                                ComplianceReview.review_code == prev_key,
                            )
                        )
                    )
                ).scalar_one_or_none()
                if prior_review is None:
                    raise EntityNotFoundError(
                        f"Previous ComplianceReview '{payload.previous_review_id}' not found"
                    )
                if prior_review.client_id != client_row.id:
                    raise DomainValidationError(
                        f"Previous ComplianceReview '{payload.previous_review_id}' does not "
                        f"belong to Client '{client_row.client_code}'"
                    )
                resolved_previous_review_id = prior_review.id

            worker_names = list(
                dict.fromkeys(
                    name
                    for name in (
                        await session.execute(
                            select(Worker.real_name)
                            .join(Site, Worker.primary_site_id == Site.id)
                            .where(Site.client_id == client_row.id)
                        )
                    )
                    .scalars()
                    .all()
                    if name
                )
            )

            city_code = site.city_code if site is not None else client_row.city_code
            knowledge_service = ComplianceKnowledgeService(session)
            prescreen = await prescreen_compliance_review(
                raw_content=payload.target_text,
                review_type=payload.review_type,
                known_names=worker_names,
                city_code=city_code,
                knowledge_service=knowledge_service,
                settlement_batch_code=batch_code,
            )

            review_id = f"CR-{uuid.uuid4().hex[:10].upper()}"
            turn_no = 1
            thread_id = f"compliance_review:{review_id}:turn:{turn_no}"
            prescreen_dump = prescreen.model_dump(mode="json")
            execute_inline = (
                payload.execution == "sync"
                or prescreen.direct_human_takeover
                or prescreen.is_overlength
            )

            db_review = ComplianceReview(
                id=review_id,
                review_code=review_id,
                client_id=client_row.id,
                site_id=site.id if site is not None else None,
                review_type=payload.review_type.value,
                target_text_redacted=(
                    prescreen.redacted_content if payload.target_text is not None else None
                ),
                settlement_batch_code=batch_code,
                previous_review_id=resolved_previous_review_id,
                status=ComplianceReviewStatus.PROCESSING.value,
                verdict=None,
                risk_level=prescreen.risk_floor.value,
                prescreen_risk_level=prescreen.risk_floor.value,
                city_code=city_code,
                thread_id=thread_id,
                latest_prescreen_payload=prescreen_dump,
                guardrail_reasons=list(prescreen.guardrail_reasons),
                violations_json=[],
                run_claimed_turn_no=1 if execute_inline else 0,
                cumulative_cost_cny=Decimal("0"),
                is_high_signal=False,
                high_signal_reason=None,
                created_at=now,
                updated_at=now,
            )
            session.add(db_review)
            await session.flush()

            initial_resp = ComplianceReviewEventResponse(
                event_id=payload.event_id,
                idempotent_replay=False,
                execution=payload.execution,
                entity_id=review_id,
                review_id=review_id,
                review_code=review_id,
                review_type=payload.review_type,
                previous_review_id=resolved_previous_review_id,
                turn_no=turn_no,
                thread_id=thread_id,
                status=ComplianceReviewStatus.PROCESSING,
                verdict=None,
                proposed_verdict=None,
                prescreen_risk_level=prescreen.risk_floor,
                risk_level=prescreen.risk_floor,
                guardrail_reasons=list(prescreen.guardrail_reasons),
                rule_set_version=prescreen.rule_set_version,
            )

            session.add(
                IngestedEvent(
                    id=f"EVT-{uuid.uuid4().hex[:12]}",
                    event_id=payload.event_id,
                    stream_type="compliance_review",
                    entity_type="ComplianceReview",
                    entity_id=review_id,
                    turn_no=turn_no,
                    thread_id=thread_id,
                    execution_mode=payload.execution,
                    response_status_code=200 if execute_inline else 202,
                    response_payload=initial_resp.model_dump(mode="json"),
                    occurred_at=occurred_at,
                    created_at=now,
                )
            )

        if not execute_inline:
            return 202, initial_resp

        deps = self._get_workflow_deps()
        run_result = await run_compliance_review_turn(
            deps=deps,
            run_input=ComplianceReviewRunInput(review_id=review_id, turn_no=turn_no),
        )

        final_resp = ComplianceReviewEventResponse(
            event_id=payload.event_id,
            idempotent_replay=False,
            execution=payload.execution,
            entity_id=run_result.entity_id,
            review_id=run_result.review_id,
            review_code=run_result.review_code,
            review_type=run_result.review_type,
            previous_review_id=run_result.previous_review_id,
            turn_no=run_result.turn_no,
            thread_id=run_result.thread_id,
            status=run_result.status,
            verdict=run_result.verdict,
            proposed_verdict=run_result.proposed_verdict,
            prescreen_risk_level=run_result.prescreen_risk_level,
            risk_level=run_result.risk_level,
            guardrail_reasons=list(run_result.guardrail_reasons),
            violations=list(run_result.violations),
            previous_violation_checks=list(run_result.previous_violation_checks),
            disposition_plan_id=run_result.disposition_plan_id,
            approval_request_id=run_result.approval_request_id,
            assigned_role=run_result.assigned_role,
            due_at=run_result.due_at,
            outbound_message_id=run_result.outbound_message_id,
            outbound_content=run_result.outbound_content,
            outbound_origin=run_result.outbound_origin,
            trace_id=run_result.trace_id,
            evidence_citations=list(run_result.evidence_citations),
            prompt_version=run_result.prompt_version,
            rule_set_version=run_result.rule_set_version,
        )

        async with self._session_factory() as session, session.begin():
            evt_row = (
                await session.execute(
                    select(IngestedEvent).where(IngestedEvent.event_id == payload.event_id)
                )
            ).scalar_one()
            evt_row.response_status_code = 200
            evt_row.response_payload = final_resp.model_dump(mode="json")

        return 200, final_resp
