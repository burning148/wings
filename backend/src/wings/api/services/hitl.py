"""Fast synchronous HITL approval actions and human takeover reply service (ZERO LLM calls).

Executes every decision inside a single PostgreSQL ACID transaction shared across `domain_ledger`
and `delivery_and_audit`, enforcing `X-Wings-Actor-Role` boundaries and outbound PII re-check.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, cast

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.api.services.entity_adapter import (
    CanonicalEntityType,
    append_ticket_timeline_message,
    load_entity_for_update,
    normalize_entity_type,
)
from wings.delivery_and_audit import (
    DeliveryAuditRepository,
    EditDiffResult,
    HighSignalCategory,
    compute_edit_diff,
)
from wings.domain_ledger import ApprovalRequest, DispositionPlan
from wings.shared import (
    ActorRole,
    ApprovalAction,
    ApprovalStatus,
    ComplianceVerdict,
    IdempotencyKey,
    OutboundOrigin,
    PiiRedactor,
    RiskLevel,
)


class ApprovalActionRequest(BaseModel):
    """Unified request payload for all 4 synchronous HITL approval actions."""

    model_config = ConfigDict(extra="forbid")

    action: ApprovalAction
    proposed_reply: str | None = Field(
        default=None,
        description="Required for edit_and_approve; optional final reply for reject_and_takeover.",
    )
    risk_level: RiskLevel | None = Field(
        default=None,
        description="Optional edited risk_level (edit_and_approve) or upward escalation target.",
    )
    reconcile_action: dict[str, Any] | None = Field(
        default=None,
        description="Optional edited structured reconciliation suggestion.",
    )
    rewrite_suggestions: list[str] | None = Field(
        default=None,
        description="Optional edited rewrite suggestions (ComplianceReview edit_and_approve).",
    )
    verdict: ComplianceVerdict | None = Field(
        default=None,
        description="Optional edited ComplianceVerdict (ComplianceReview edit_and_approve).",
    )
    decision_note: str | None = Field(
        default=None,
        max_length=1000,
        description="Optional operator rationale, rejection reason, or escalation reason.",
    )
    finalize_takeover: bool = Field(
        default=False,
        description="When True on reject_and_takeover with proposed_reply, immediately finalize.",
    )


class ApprovalActionResponse(BaseModel):
    """Synchronous outcome of executing one of the 4 HITL approval actions."""

    model_config = ConfigDict(extra="forbid")

    approval_id: str
    action: ApprovalAction
    approval_status: ApprovalStatus
    entity_type: CanonicalEntityType
    entity_id: str
    turn_no: int
    entity_status: str
    risk_level: RiskLevel
    assigned_role: ActorRole
    decided_by_role: ActorRole | None = None
    decided_at: datetime | None = None
    decision_note: str | None = None
    aht_seconds: int
    outbound_message_id: str | None = None
    outbound_origin: OutboundOrigin | None = None
    outbound_ai_label: str | None = None
    outbound_content: str | None = None
    audit_event_id: str
    high_signal_tag: str | None = None
    edit_diff: EditDiffResult | None = None
    pii_redacted_in_outbound: bool = False


class TakeoverReplyRequest(BaseModel):
    """Human-authored reply finalizing an entity in `human_takeover` status."""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, description="Human-authored formal reply body.")
    decision_note: str | None = Field(default=None, max_length=1000)
    verdict: ComplianceVerdict | None = None


class TakeoverReplyResponse(BaseModel):
    """Outcome of submitting a human-authored takeover reply."""

    model_config = ConfigDict(extra="forbid")

    entity_type: CanonicalEntityType
    entity_id: str
    turn_no: int
    entity_status: str
    actor_role: ActorRole
    outbound_message_id: str
    outbound_origin: OutboundOrigin
    outbound_ai_label: str
    outbound_content: str
    audit_event_id: str
    pii_redacted_in_outbound: bool


class ReopenAmendRequest(BaseModel):
    """Append-Only post-closure correction request (`Reopen & Amend`)."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=1000)
    amended_reply: str | None = Field(
        default=None,
        description="Optional amending OutboundMessage text appended with origin=human_amend.",
    )
    amends_message_id: str | None = Field(
        default=None,
        max_length=64,
        description="Optional prior OutboundMessage ID being amended; defaults to latest.",
    )
    finalize_after_amend: bool = Field(
        default=False,
        description=(
            "When True (and amended_reply provided), immediately return entity "
            "to resolved/completed."
        ),
    )


class ReopenAmendResponse(BaseModel):
    """Outcome of Append-Only Reopen & Amend operation."""

    model_config = ConfigDict(extra="forbid")

    entity_type: CanonicalEntityType
    entity_id: str
    turn_no: int
    previous_status: str
    entity_status: str
    actor_role: ActorRole
    reason: str
    amended_from_message_id: str | None = None
    outbound_message_id: str | None = None
    outbound_origin: OutboundOrigin | None = None
    outbound_ai_label: str | None = None
    outbound_content: str | None = None
    audit_event_id: str
    high_signal_tag: str
    pii_redacted_in_outbound: bool = False


def _enforce_entity_role_gate(*, entity_risk: RiskLevel, actor_role: ActorRole) -> None:
    """High-risk entities require ComplianceReviewer; low/medium allow either role."""
    if entity_risk == RiskLevel.HIGH and actor_role != ActorRole.COMPLIANCE_REVIEWER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Role gate violation: high-risk entities may only be finalized or amended "
                "by ComplianceReviewer."
            ),
        )


def _enforce_approval_role_gate(
    *,
    approval: ApprovalRequest,
    actor_role: ActorRole,
    action: ApprovalAction,
) -> None:
    """Strict role gate: actor_role MUST equal approval.assigned_role; escalate is CS-only."""
    if actor_role.value != approval.assigned_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Role gate violation: ApprovalRequest '{approval.id}' is assigned to "
                f"'{approval.assigned_role}', not '{actor_role.value}'."
            ),
        )
    if action == ApprovalAction.ESCALATE and actor_role != ActorRole.CASE_SPECIALIST:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Role gate violation: only CaseSpecialist may escalate an ApprovalRequest "
                "to ComplianceReviewer."
            ),
        )


class HitlApprovalService:
    """Synchronous ACID HITL approval & takeover orchestration (ZERO LLM invocations)."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        audit_repo: DeliveryAuditRepository | None = None,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._audit_repo = audit_repo or DeliveryAuditRepository()
        self._redactor = redactor or PiiRedactor()

    async def execute_approval_action(
        self,
        *,
        approval_id: str,
        actor_role: ActorRole,
        payload: ApprovalActionRequest,
    ) -> ApprovalActionResponse:
        """Execute approve / edit_and_approve / reject_and_takeover / escalate atomically."""
        now = datetime.now(tz=UTC)

        async with self._session_factory() as session, session.begin():
            approval = (
                await session.execute(
                    select(ApprovalRequest)
                    .where(ApprovalRequest.id == approval_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if approval is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"ApprovalRequest '{approval_id}' not found",
                )

            # 1. Strict role gate BEFORE any state mutation
            _enforce_approval_role_gate(
                approval=approval,
                actor_role=actor_role,
                action=payload.action,
            )

            # 2. Must be pending (reject duplicate/stale decisions with 409)
            if approval.status != ApprovalStatus.PENDING.value:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"ApprovalRequest '{approval_id}' is already in status "
                        f"'{approval.status}' and cannot accept '{payload.action.value}'."
                    ),
                )

            entity_type = normalize_entity_type(approval.entity_type)
            entity = await load_entity_for_update(
                session,
                entity_type=entity_type,
                entity_id=approval.entity_id,
            )
            plan = (
                await session.execute(
                    select(DispositionPlan).where(
                        DispositionPlan.id == approval.disposition_plan_id
                    )
                )
            ).scalar_one()

            known_names = entity.known_names
            aht_seconds = max(int((now - approval.created_at).total_seconds()), 0)
            redacted_note = (
                self._redactor.redact_text(payload.decision_note.strip(), known_names=known_names)
                if payload.decision_note and payload.decision_note.strip()
                else None
            )

            # Action 1: APPROVE
            if payload.action == ApprovalAction.APPROVE:
                raw_reply = plan.proposed_reply.strip()
                redacted_check = self._redactor.redact_text(raw_reply, known_names=known_names)
                pii_redacted = redacted_check != raw_reply

                outbound = await self._audit_repo.append_outbound_message(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=approval.turn_no,
                    origin=OutboundOrigin.AI_APPROVED,
                    body=raw_reply,
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.entity_id,
                        approval.turn_no,
                        f"outbound_approve_{approval.id}",
                    ),
                    known_names=known_names,
                    created_at=now,
                )
                append_ticket_timeline_message(
                    session,
                    entity=entity,
                    role="assistant",
                    content_redacted=outbound.content,
                    now=now,
                )

                approval.status = ApprovalStatus.APPROVED.value
                approval.decided_by_role = actor_role.value
                approval.decided_at = now
                approval.decision_note = redacted_note
                approval.has_new_pending_message = False
                approval.updated_at = now

                proposed_verdict: ComplianceVerdict | None = None
                if entity_type == "ComplianceReview" and isinstance(plan.reconcile_action, dict):
                    raw_pv = plan.reconcile_action.get("proposed_verdict")
                    if isinstance(raw_pv, str) and raw_pv in {v.value for v in ComplianceVerdict}:
                        proposed_verdict = ComplianceVerdict(raw_pv)
                entity.mark_resolved(now=now, verdict=proposed_verdict)

                audit = await self._audit_repo.append_audit_event(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=approval.turn_no,
                    event_type="approval_approved",
                    actor_role=actor_role.value,
                    payload={
                        "approval_request_id": approval.id,
                        "disposition_plan_id": plan.id,
                        "outbound_message_id": outbound.id,
                        "outbound_origin": OutboundOrigin.AI_APPROVED.value,
                        "ai_label": outbound.ai_label,
                        "risk_level": approval.risk_level,
                        "decision_note": redacted_note,
                        "aht_seconds": aht_seconds,
                        "adopted_without_edit": True,
                        "pii_redacted_in_outbound": pii_redacted,
                    },
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.entity_id,
                        approval.turn_no,
                        f"audit_approve_{approval.id}",
                    ),
                    high_signal_tag=None,
                    known_names=known_names,
                    created_at=now,
                )

                return ApprovalActionResponse(
                    approval_id=approval.id,
                    action=payload.action,
                    approval_status=ApprovalStatus.APPROVED,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=approval.turn_no,
                    entity_status=entity.status,
                    risk_level=RiskLevel(approval.risk_level),
                    assigned_role=ActorRole(approval.assigned_role),
                    decided_by_role=actor_role,
                    decided_at=now,
                    decision_note=redacted_note,
                    aht_seconds=aht_seconds,
                    outbound_message_id=outbound.id,
                    outbound_origin=OutboundOrigin.AI_APPROVED,
                    outbound_ai_label=outbound.ai_label,
                    outbound_content=outbound.content,
                    audit_event_id=audit.id,
                    high_signal_tag=None,
                    edit_diff=None,
                    pii_redacted_in_outbound=pii_redacted,
                )

            # Action 2: EDIT_AND_APPROVE
            if payload.action == ApprovalAction.EDIT_AND_APPROVE:
                if payload.proposed_reply is None or not payload.proposed_reply.strip():
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail="edit_and_approve requires a non-empty proposed_reply",
                    )

                current_approval_risk = RiskLevel(approval.risk_level)
                if (
                    payload.risk_level is not None
                    and RiskLevel.escalate(current_approval_risk, payload.risk_level)
                    != payload.risk_level
                ):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                        detail=(
                            "Risk downgrade forbidden: cannot lower risk_level from "
                            f"'{current_approval_risk.value}' to '{payload.risk_level.value}' "
                            "during edit_and_approve."
                        ),
                    )

                effective_risk = payload.risk_level or current_approval_risk
                if actor_role == ActorRole.CASE_SPECIALIST and effective_risk == RiskLevel.HIGH:
                    raise HTTPException(
                        status_code=status.HTTP_403_FORBIDDEN,
                        detail=(
                            "Role gate violation: CaseSpecialist cannot approve a high-risk "
                            "disposition via edit_and_approve; use 'escalate' so "
                            "ComplianceReviewer approves high-risk dispositions."
                        ),
                    )

                raw_edited_reply = payload.proposed_reply.strip()
                redacted_final_reply = self._redactor.redact_text(
                    raw_edited_reply, known_names=known_names
                )
                pii_redacted = redacted_final_reply != raw_edited_reply

                redacted_reconcile = (
                    cast(
                        dict[str, Any],
                        self._redactor.redact_payload(
                            dict(payload.reconcile_action), known_names=known_names
                        ),
                    )
                    if payload.reconcile_action is not None
                    else None
                )
                redacted_rewrites = (
                    [
                        self._redactor.redact_text(item, known_names=known_names)
                        for item in payload.rewrite_suggestions
                    ]
                    if payload.rewrite_suggestions is not None
                    else None
                )

                original_risk = RiskLevel(plan.risk_level)
                original_verdict_raw = getattr(entity.record, "verdict", None)
                if original_verdict_raw is None and isinstance(plan.reconcile_action, dict):
                    original_verdict_raw = plan.reconcile_action.get("proposed_verdict")
                original_verdict = (
                    ComplianceVerdict(original_verdict_raw)
                    if isinstance(original_verdict_raw, str)
                    and original_verdict_raw in {v.value for v in ComplianceVerdict}
                    else None
                )
                effective_verdict = (
                    payload.verdict
                    if payload.verdict is not None
                    else (original_verdict if entity_type == "ComplianceReview" else None)
                )
                original_rewrites_raw: Any = getattr(plan, "rewrite_suggestions", None)
                original_rewrites: list[str] | None = (
                    [str(item) for item in cast(list[Any], original_rewrites_raw)]
                    if isinstance(original_rewrites_raw, list)
                    else None
                )

                edit_diff = compute_edit_diff(
                    original_reply=plan.proposed_reply,
                    final_reply=redacted_final_reply,
                    original_risk_level=original_risk,
                    final_risk_level=effective_risk,
                    original_reconcile_action=plan.reconcile_action,
                    final_reconcile_action=redacted_reconcile,
                    original_rewrite_suggestions=original_rewrites,
                    final_rewrite_suggestions=redacted_rewrites,
                    original_verdict=original_verdict,
                    final_verdict=payload.verdict,
                )

                high_signal_tag = (
                    HighSignalCategory.SUBSTANTIAL_EDIT_APPROVE.value
                    if edit_diff.is_substantial_edit
                    else None
                )

                outbound = await self._audit_repo.append_outbound_message(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=approval.turn_no,
                    origin=OutboundOrigin.AI_EDITED_APPROVED,
                    body=raw_edited_reply,
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.entity_id,
                        approval.turn_no,
                        f"outbound_edit_approve_{approval.id}",
                    ),
                    known_names=known_names,
                    created_at=now,
                )
                append_ticket_timeline_message(
                    session,
                    entity=entity,
                    role="operator",
                    content_redacted=outbound.content,
                    now=now,
                )

                edited_disposition: dict[str, Any] = {
                    "proposed_reply": redacted_final_reply,
                    "risk_level": effective_risk.value,
                    "reconcile_action": redacted_reconcile
                    if redacted_reconcile is not None
                    else plan.reconcile_action,
                    "rewrite_suggestions": redacted_rewrites,
                    "verdict": payload.verdict.value if payload.verdict is not None else None,
                }

                approval.status = ApprovalStatus.EDITED_APPROVED.value
                approval.risk_level = effective_risk.value
                approval.edited_disposition = edited_disposition
                approval.decided_by_role = actor_role.value
                approval.decided_at = now
                approval.decision_note = redacted_note
                approval.has_new_pending_message = False
                approval.updated_at = now

                entity.mark_resolved(
                    now=now,
                    risk_level=effective_risk,
                    verdict=effective_verdict,
                    is_high_signal=edit_diff.is_substantial_edit,
                    high_signal_reason=(
                        HighSignalCategory.SUBSTANTIAL_EDIT_APPROVE.value
                        if edit_diff.is_substantial_edit
                        else None
                    ),
                )

                audit = await self._audit_repo.append_audit_event(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=approval.turn_no,
                    event_type="approval_edited_approved",
                    actor_role=actor_role.value,
                    payload={
                        "approval_request_id": approval.id,
                        "disposition_plan_id": plan.id,
                        "outbound_message_id": outbound.id,
                        "outbound_origin": OutboundOrigin.AI_EDITED_APPROVED.value,
                        "ai_label": outbound.ai_label,
                        "risk_level": effective_risk.value,
                        "decision_note": redacted_note,
                        "aht_seconds": aht_seconds,
                        "adopted_without_edit": False,
                        "is_substantial_edit": edit_diff.is_substantial_edit,
                        "edit_diff": edit_diff.model_dump(mode="json"),
                        "edited_disposition": edited_disposition,
                        "pii_redacted_in_outbound": pii_redacted,
                    },
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.entity_id,
                        approval.turn_no,
                        f"audit_edit_approve_{approval.id}",
                    ),
                    high_signal_tag=high_signal_tag,
                    known_names=known_names,
                    created_at=now,
                )

                return ApprovalActionResponse(
                    approval_id=approval.id,
                    action=payload.action,
                    approval_status=ApprovalStatus.EDITED_APPROVED,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=approval.turn_no,
                    entity_status=entity.status,
                    risk_level=effective_risk,
                    assigned_role=ActorRole(approval.assigned_role),
                    decided_by_role=actor_role,
                    decided_at=now,
                    decision_note=redacted_note,
                    aht_seconds=aht_seconds,
                    outbound_message_id=outbound.id,
                    outbound_origin=OutboundOrigin.AI_EDITED_APPROVED,
                    outbound_ai_label=outbound.ai_label,
                    outbound_content=outbound.content,
                    audit_event_id=audit.id,
                    high_signal_tag=high_signal_tag,
                    edit_diff=edit_diff,
                    pii_redacted_in_outbound=pii_redacted,
                )

            # Action 3: REJECT_AND_TAKEOVER
            if payload.action == ApprovalAction.REJECT_AND_TAKEOVER:
                approval.status = ApprovalStatus.REJECTED_TAKEOVER.value
                approval.decided_by_role = actor_role.value
                approval.decided_at = now
                approval.decision_note = redacted_note
                approval.has_new_pending_message = False
                approval.updated_at = now

                entity.mark_human_takeover(
                    now=now,
                    high_signal_reason=HighSignalCategory.REJECT_AND_TAKEOVER.value,
                )

                outbound_id: str | None = None
                outbound_origin: OutboundOrigin | None = None
                outbound_label: str | None = None
                outbound_content: str | None = None
                pii_redacted = False

                if (
                    payload.finalize_takeover
                    and payload.proposed_reply is not None
                    and payload.proposed_reply.strip()
                ):
                    raw_human_reply = payload.proposed_reply.strip()
                    redacted_check = self._redactor.redact_text(
                        raw_human_reply, known_names=known_names
                    )
                    pii_redacted = redacted_check != raw_human_reply
                    outbound = await self._audit_repo.append_outbound_message(
                        session,
                        entity_type=entity_type,
                        entity_id=entity.entity_id,
                        turn_no=approval.turn_no,
                        origin=OutboundOrigin.HUMAN_TAKEOVER,
                        body=raw_human_reply,
                        idempotency_key=IdempotencyKey(
                            entity_type,
                            entity.entity_id,
                            approval.turn_no,
                            f"outbound_takeover_{approval.id}",
                        ),
                        known_names=known_names,
                        created_at=now,
                    )
                    append_ticket_timeline_message(
                        session,
                        entity=entity,
                        role="operator",
                        content_redacted=outbound.content,
                        now=now,
                    )
                    entity.mark_resolved(
                        now=now,
                        verdict=payload.verdict,
                        is_high_signal=True,
                        high_signal_reason=HighSignalCategory.REJECT_AND_TAKEOVER.value,
                    )
                    outbound_id = outbound.id
                    outbound_origin = OutboundOrigin.HUMAN_TAKEOVER
                    outbound_label = outbound.ai_label
                    outbound_content = outbound.content

                audit = await self._audit_repo.append_audit_event(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=approval.turn_no,
                    event_type="approval_rejected_takeover",
                    actor_role=actor_role.value,
                    payload={
                        "approval_request_id": approval.id,
                        "disposition_plan_id": plan.id,
                        "decision_note": redacted_note,
                        "risk_level": approval.risk_level,
                        "aht_seconds": aht_seconds,
                        "outbound_message_id": outbound_id,
                        "finalized_immediately": outbound_id is not None,
                        "pii_redacted_in_outbound": pii_redacted,
                    },
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.entity_id,
                        approval.turn_no,
                        f"audit_reject_takeover_{approval.id}",
                    ),
                    high_signal_tag=HighSignalCategory.REJECT_AND_TAKEOVER.value,
                    known_names=known_names,
                    created_at=now,
                )

                return ApprovalActionResponse(
                    approval_id=approval.id,
                    action=payload.action,
                    approval_status=ApprovalStatus.REJECTED_TAKEOVER,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=approval.turn_no,
                    entity_status=entity.status,
                    risk_level=RiskLevel(approval.risk_level),
                    assigned_role=ActorRole(approval.assigned_role),
                    decided_by_role=actor_role,
                    decided_at=now,
                    decision_note=redacted_note,
                    aht_seconds=aht_seconds,
                    outbound_message_id=outbound_id,
                    outbound_origin=outbound_origin,
                    outbound_ai_label=outbound_label,
                    outbound_content=outbound_content,
                    audit_event_id=audit.id,
                    high_signal_tag=HighSignalCategory.REJECT_AND_TAKEOVER.value,
                    edit_diff=None,
                    pii_redacted_in_outbound=pii_redacted,
                )

            # Action 4: ESCALATE (in-place reassignment CaseSpecialist -> ComplianceReviewer)
            new_risk = (
                RiskLevel.escalate(RiskLevel(approval.risk_level), payload.risk_level)
                if payload.risk_level is not None
                else RiskLevel(approval.risk_level)
            )
            approval.assigned_role = ActorRole.COMPLIANCE_REVIEWER.value
            approval.risk_level = new_risk.value
            approval.decision_note = redacted_note
            approval.updated_at = now
            entity.record.risk_level = new_risk.value
            entity.record.updated_at = now

            audit = await self._audit_repo.append_audit_event(
                session,
                entity_type=entity_type,
                entity_id=entity.entity_id,
                turn_no=approval.turn_no,
                event_type="approval_escalated",
                actor_role=actor_role.value,
                payload={
                    "approval_request_id": approval.id,
                    "disposition_plan_id": plan.id,
                    "from_role": ActorRole.CASE_SPECIALIST.value,
                    "to_role": ActorRole.COMPLIANCE_REVIEWER.value,
                    "reason": redacted_note or "Escalated to ComplianceReviewer",
                    "risk_level": new_risk.value,
                    "aht_seconds": aht_seconds,
                },
                idempotency_key=IdempotencyKey(
                    entity_type,
                    entity.entity_id,
                    approval.turn_no,
                    f"audit_escalate_{approval.id}_{uuid.uuid4().hex[:8]}",
                ),
                high_signal_tag=None,
                known_names=known_names,
                created_at=now,
            )

            return ApprovalActionResponse(
                approval_id=approval.id,
                action=payload.action,
                approval_status=ApprovalStatus.PENDING,
                entity_type=entity_type,
                entity_id=entity.entity_id,
                turn_no=approval.turn_no,
                entity_status=entity.status,
                risk_level=new_risk,
                assigned_role=ActorRole.COMPLIANCE_REVIEWER,
                decided_by_role=None,
                decided_at=None,
                decision_note=redacted_note,
                aht_seconds=aht_seconds,
                outbound_message_id=None,
                outbound_origin=None,
                outbound_ai_label=None,
                outbound_content=None,
                audit_event_id=audit.id,
                high_signal_tag=None,
                edit_diff=None,
                pii_redacted_in_outbound=False,
            )

    async def submit_takeover_reply(
        self,
        *,
        raw_entity_type: str,
        entity_id: str,
        actor_role: ActorRole,
        payload: TakeoverReplyRequest,
    ) -> TakeoverReplyResponse:
        """Submit human-authored OutboundMessage for an entity in human_takeover and resolve it."""
        entity_type = normalize_entity_type(raw_entity_type)
        raw_body = payload.content.strip()
        if not raw_body:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Takeover reply content must not be blank",
            )
        now = datetime.now(tz=UTC)

        async with self._session_factory() as session, session.begin():
            entity = await load_entity_for_update(
                session,
                entity_type=entity_type,
                entity_id=entity_id,
            )
            _enforce_entity_role_gate(entity_risk=entity.risk_level, actor_role=actor_role)

            if entity.status != entity.human_takeover_status_value:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"{entity_type} '{entity_id}' is in status '{entity.status}', "
                        "expected 'human_takeover' before submitting a takeover reply."
                    ),
                )

            known_names = entity.known_names
            redacted_check = self._redactor.redact_text(raw_body, known_names=known_names)
            pii_redacted = redacted_check != raw_body
            redacted_note = (
                self._redactor.redact_text(payload.decision_note.strip(), known_names=known_names)
                if payload.decision_note and payload.decision_note.strip()
                else None
            )

            op_token = uuid.uuid4().hex[:8]
            outbound = await self._audit_repo.append_outbound_message(
                session,
                entity_type=entity_type,
                entity_id=entity.entity_id,
                turn_no=entity.turn_no,
                origin=OutboundOrigin.HUMAN_TAKEOVER,
                body=raw_body,
                idempotency_key=IdempotencyKey(
                    entity_type,
                    entity.entity_id,
                    entity.turn_no,
                    f"outbound_human_takeover_{op_token}",
                ),
                known_names=known_names,
                created_at=now,
            )
            append_ticket_timeline_message(
                session,
                entity=entity,
                role="operator",
                content_redacted=outbound.content,
                now=now,
            )

            entity.mark_resolved(now=now, verdict=payload.verdict)

            audit = await self._audit_repo.append_audit_event(
                session,
                entity_type=entity_type,
                entity_id=entity.entity_id,
                turn_no=entity.turn_no,
                event_type="human_takeover_resolved",
                actor_role=actor_role.value,
                payload={
                    "outbound_message_id": outbound.id,
                    "outbound_origin": OutboundOrigin.HUMAN_TAKEOVER.value,
                    "ai_label": outbound.ai_label,
                    "decision_note": redacted_note,
                    "pii_redacted_in_outbound": pii_redacted,
                },
                idempotency_key=IdempotencyKey(
                    entity_type,
                    entity.entity_id,
                    entity.turn_no,
                    f"audit_human_takeover_resolved_{op_token}",
                ),
                high_signal_tag=None,
                known_names=known_names,
                created_at=now,
            )

            return TakeoverReplyResponse(
                entity_type=entity_type,
                entity_id=entity.entity_id,
                turn_no=entity.turn_no,
                entity_status=entity.status,
                actor_role=actor_role,
                outbound_message_id=outbound.id,
                outbound_origin=OutboundOrigin.HUMAN_TAKEOVER,
                outbound_ai_label=outbound.ai_label,
                outbound_content=outbound.content,
                audit_event_id=audit.id,
                pii_redacted_in_outbound=pii_redacted,
            )

    async def reopen_and_amend(
        self,
        *,
        raw_entity_type: str,
        entity_id: str,
        actor_role: ActorRole,
        payload: ReopenAmendRequest,
    ) -> ReopenAmendResponse:
        """Reopen a closed entity into human_takeover and append an amending OutboundMessage."""
        entity_type = normalize_entity_type(raw_entity_type)
        raw_reason = payload.reason.strip()
        if not raw_reason:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Reopen & Amend reason must not be blank",
            )
        if payload.amended_reply is not None and not payload.amended_reply.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="amended_reply must not be blank when provided",
            )
        now = datetime.now(tz=UTC)

        async with self._session_factory() as session, session.begin():
            entity = await load_entity_for_update(
                session,
                entity_type=entity_type,
                entity_id=entity_id,
            )
            _enforce_entity_role_gate(entity_risk=entity.risk_level, actor_role=actor_role)

            if not entity.is_closed:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"{entity_type} '{entity_id}' is in status '{entity.status}'. "
                        "Reopen & Amend is only allowed on resolved/completed entities."
                    ),
                )

            previous_status = entity.status
            known_names = entity.known_names
            redacted_reason = self._redactor.redact_text(raw_reason, known_names=known_names)

            # Resolve prior OutboundMessage linkage (never mutating or deleting prior rows!)
            amended_from_id: str | None = None
            if payload.amends_message_id is not None and payload.amends_message_id.strip():
                target_msg = await self._audit_repo.get_outbound_message_by_id(
                    session, payload.amends_message_id.strip()
                )
                if (
                    target_msg is None
                    or target_msg.entity_type != entity_type
                    or target_msg.entity_id != entity.entity_id
                ):
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=(
                            f"OutboundMessage '{payload.amends_message_id}' not found on "
                            f"{entity_type} '{entity_id}'"
                        ),
                    )
                amended_from_id = target_msg.id
            else:
                latest_msg = await self._audit_repo.get_latest_outbound_message(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                )
                amended_from_id = latest_msg.id if latest_msg is not None else None

            entity.mark_human_takeover(
                now=now,
                high_signal_reason=HighSignalCategory.REOPEN_AND_AMEND.value,
            )

            op_token = uuid.uuid4().hex[:8]
            outbound_id: str | None = None
            outbound_origin: OutboundOrigin | None = None
            outbound_label: str | None = None
            outbound_content: str | None = None
            pii_redacted = False

            if payload.amended_reply is not None:
                raw_amend_body = payload.amended_reply.strip()
                redacted_check = self._redactor.redact_text(raw_amend_body, known_names=known_names)
                pii_redacted = redacted_check != raw_amend_body

                outbound = await self._audit_repo.append_outbound_message(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.entity_id,
                    turn_no=entity.turn_no,
                    origin=OutboundOrigin.HUMAN_AMEND,
                    body=raw_amend_body,
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.entity_id,
                        entity.turn_no,
                        f"outbound_human_amend_{op_token}",
                    ),
                    known_names=known_names,
                    amended_from_message_id=amended_from_id,
                    created_at=now,
                )
                append_ticket_timeline_message(
                    session,
                    entity=entity,
                    role="operator",
                    content_redacted=outbound.content,
                    now=now,
                )
                outbound_id = outbound.id
                outbound_origin = OutboundOrigin.HUMAN_AMEND
                outbound_label = outbound.ai_label
                outbound_content = outbound.content

                if payload.finalize_after_amend:
                    entity.mark_resolved(
                        now=now,
                        is_high_signal=True,
                        high_signal_reason=HighSignalCategory.REOPEN_AND_AMEND.value,
                    )

            audit = await self._audit_repo.append_audit_event(
                session,
                entity_type=entity_type,
                entity_id=entity.entity_id,
                turn_no=entity.turn_no,
                event_type="reopen_and_amend",
                actor_role=actor_role.value,
                payload={
                    "previous_status": previous_status,
                    "new_status": entity.status,
                    "reason": redacted_reason,
                    "amended_from_message_id": amended_from_id,
                    "outbound_message_id": outbound_id,
                    "outbound_origin": outbound_origin.value if outbound_origin else None,
                    "ai_label": outbound_label,
                    "pii_redacted_in_outbound": pii_redacted,
                },
                idempotency_key=IdempotencyKey(
                    entity_type,
                    entity.entity_id,
                    entity.turn_no,
                    f"audit_reopen_amend_{op_token}",
                ),
                high_signal_tag=HighSignalCategory.REOPEN_AND_AMEND.value,
                known_names=known_names,
                created_at=now,
            )

            return ReopenAmendResponse(
                entity_type=entity_type,
                entity_id=entity.entity_id,
                turn_no=entity.turn_no,
                previous_status=previous_status,
                entity_status=entity.status,
                actor_role=actor_role,
                reason=redacted_reason,
                amended_from_message_id=amended_from_id,
                outbound_message_id=outbound_id,
                outbound_origin=outbound_origin,
                outbound_ai_label=outbound_label,
                outbound_content=outbound_content,
                audit_event_id=audit.id,
                high_signal_tag=HighSignalCategory.REOPEN_AND_AMEND.value,
                pii_redacted_in_outbound=pii_redacted,
            )
