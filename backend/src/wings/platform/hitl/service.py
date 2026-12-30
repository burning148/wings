"""快速同步 HITL 审批动作与人工接管答复服务（零 LLM 调用）。

位于 `wings.platform.hitl`（零 FastAPI 导入、零 `domain_ledger` 导入）。
在跨活跃 `WorkItemHandle`、`ApprovalRequest`/`DispositionPlan` 与
`delivery_and_audit` 的单一 PostgreSQL ACID 事务中执行每次裁决。
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Protocol, cast, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.delivery_and_audit import (
    DeliveryAuditRepository,
    EditDiffResult,
    HighSignalCategory,
    SecurityAuditService,
    compute_edit_diff,
)
from wings.platform.hitl.models import ApprovalRequest, DispositionPlan
from wings.platform.hitl.work_item import WorkItemRegistry, WorkItemType
from wings.shared import (
    ActorRole,
    ActorType,
    ApprovalAction,
    ApprovalStatus,
    AuthorizationError,
    ComplianceVerdict,
    DataScope,
    DomainValidationError,
    EntityNotFoundError,
    IdempotencyConflictError,
    IdempotencyKey,
    OutboundOrigin,
    PermissionCode,
    PiiRedactor,
    RiskLevel,
    resolve_required_permission_for_role,
)


def _finalize_compliance_reply(reply: str, verdict: ComplianceVerdict | None) -> str:
    """将已批准的旧版拦截草稿转换为正式通知。"""
    if verdict == ComplianceVerdict.BLOCK and reply.startswith("【合规预审拦截建议】"):
        return reply.replace("【合规预审拦截建议】", "【合规预审拦截通知】", 1).replace(
            "，当前拟议拦截（block），", "。本批次未通过合规预审。", 1
        )
    return reply


@runtime_checkable
class StaffAuthContext(Protocol):
    """HITL 服务校验所需的已认证员工主体最小只读协议（避免与 workspace 循环导入）。"""

    @property
    def id(self) -> str: ...

    @property
    def permissions(self) -> frozenset[str]: ...

    @property
    def data_scope(self) -> DataScope: ...

    @property
    def role(self) -> ActorRole | None: ...

    @property
    def display_role_code(self) -> str: ...


class ApprovalActionRequest(BaseModel):
    """覆盖全部 4 种同步 HITL 审批动作的统一请求载荷。"""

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
    """执行 4 种 HITL 审批动作之一后的同步返回结果。"""

    model_config = ConfigDict(extra="forbid")

    approval_id: str
    action: ApprovalAction
    approval_status: ApprovalStatus
    entity_type: WorkItemType
    entity_id: str
    turn_no: int
    entity_status: str
    risk_level: RiskLevel
    assigned_role: ActorRole
    initiated_by_actor_type: ActorType
    initiated_by_actor_id: str | None
    decided_by_staff_id: str | None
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
    """人工撰写的答复内容，用于办结处于 `human_takeover` 状态的处置事项（WorkItem）。"""

    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, description="Human-authored formal reply body.")
    decision_note: str | None = Field(default=None, max_length=1000)
    verdict: ComplianceVerdict | None = None


class TakeoverReplyResponse(BaseModel):
    """提交人工接管答复后的返回结果。"""

    model_config = ConfigDict(extra="forbid")

    entity_type: WorkItemType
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
    """闭环后追加更正（`Reopen & Amend`）的请求载荷。"""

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
    """追加更正（`Reopen & Amend`）操作的返回结果。"""

    model_config = ConfigDict(extra="forbid")

    entity_type: WorkItemType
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
    """旧角色头兼容模式：高风险事项仅允许风控审核员操作；低/中风险允许任一岗位角色。"""
    if entity_risk == RiskLevel.HIGH and actor_role != ActorRole.COMPLIANCE_REVIEWER:
        raise AuthorizationError(
            "Role gate violation: high-risk entities may only be finalized or amended "
            "by ComplianceReviewer."
        )


def _enforce_approval_role_gate(
    *,
    approval: ApprovalRequest,
    actor_role: ActorRole,
    action: ApprovalAction,
) -> None:
    """旧角色头兼容模式：actor_role 必须等于 approval.assigned_role；升级仅限处置专员。"""
    if actor_role.value != approval.assigned_role:
        raise AuthorizationError(
            f"Role gate violation: ApprovalRequest '{approval.id}' is assigned to "
            f"'{approval.assigned_role}', not '{actor_role.value}'."
        )
    if action == ApprovalAction.ESCALATE and actor_role != ActorRole.CASE_SPECIALIST:
        raise AuthorizationError(
            "Role gate violation: only CaseSpecialist may escalate an ApprovalRequest "
            "to ComplianceReviewer."
        )


def _check_staff_approval_access(
    *,
    approval: ApprovalRequest,
    client_id: str | None,
    site_id: str | None,
    staff: StaffAuthContext,
    action: ApprovalAction,
) -> tuple[str | None, str | None]:
    """校验操作员同时满足「required_permission AND DataScope」，返回 `(原因, 权限)`。"""
    required_perm = (
        approval.required_permission
        or resolve_required_permission_for_role(approval.assigned_role).value
    )
    if required_perm not in staff.permissions:
        return (
            f"缺少审批权限 '{required_perm}'，无权处理人工审批单 '{approval.id}'。",
            required_perm,
        )
    if (
        action == ApprovalAction.ESCALATE
        and PermissionCode.APPROVAL_RISK_HIGH.value in staff.permissions
    ):
        return (
            "当前账号已持有高危风控审批权限，无需再次升级转交。",
            PermissionCode.APPROVAL_TICKET_STANDARD.value,
        )
    if not staff.data_scope.covers(client_id, site_id):
        return (
            f"数据域范围未覆盖该单据 (client_id={client_id}, site_id={site_id})，无权审批。",
            required_perm,
        )
    return None, required_perm


def _check_staff_entity_access(
    *,
    entity_risk: RiskLevel,
    client_id: str | None,
    site_id: str | None,
    staff: StaffAuthContext,
    operation: str,
) -> tuple[str | None, str]:
    """校验人工接管答复或重开更正操作的功能权限码与三级 DataScope。"""
    if operation == "reopen_amend":
        allowed = PermissionCode.WORK_ITEM_REOPEN_AMEND.value in staff.permissions or (
            entity_risk != RiskLevel.HIGH
            and PermissionCode.APPROVAL_TICKET_STANDARD.value in staff.permissions
        )
        req_perm = (
            PermissionCode.WORK_ITEM_REOPEN_AMEND.value
            if entity_risk == RiskLevel.HIGH
            else PermissionCode.APPROVAL_TICKET_STANDARD.value
        )
    elif entity_risk == RiskLevel.HIGH:
        allowed = PermissionCode.APPROVAL_RISK_HIGH.value in staff.permissions
        req_perm = PermissionCode.APPROVAL_RISK_HIGH.value
    else:
        allowed = (
            PermissionCode.APPROVAL_TICKET_STANDARD.value in staff.permissions
            or PermissionCode.APPROVAL_RISK_HIGH.value in staff.permissions
        )
        req_perm = PermissionCode.APPROVAL_TICKET_STANDARD.value

    if not allowed:
        return f"缺少操作权限 '{req_perm}'，无权执行 {operation}。", req_perm
    if not staff.data_scope.covers(client_id, site_id):
        return (
            f"数据域未覆盖该事项 (client_id={client_id}, site_id={site_id})，"
            f"无权执行 {operation}。",
            req_perm,
        )
    return None, req_perm


class HitlApprovalService:
    """同步 ACID HITL 审批与人工接管编排服务（零 LLM 调用）。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        work_item_registry: WorkItemRegistry,
        audit_repo: DeliveryAuditRepository | None = None,
        security_audit: SecurityAuditService | None = None,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._work_items = work_item_registry
        self._audit_repo = audit_repo or DeliveryAuditRepository()
        self._redactor = redactor or PiiRedactor()
        self._security_audit = security_audit or SecurityAuditService(
            audit_repo=self._audit_repo,
            redactor=self._redactor,
        )

    async def record_access_denied(
        self,
        *,
        actor_staff_id: str | None,
        actor_role: str | None,
        resource_type: str,
        resource_id: str,
        reason: str,
        required_permission: str | None = None,
        data_scope: DataScope | None = None,
    ) -> None:
        """在独立事务中持久化越权拦截安全审计事件（主业务事务零写变更）。"""
        async with self._session_factory() as audit_session, audit_session.begin():
            await self._security_audit.record_access_denied(
                audit_session,
                actor_staff_id=actor_staff_id,
                actor_role=actor_role,
                resource_type=resource_type,
                resource_id=resource_id,
                reason=reason,
                required_permission=required_permission,
                data_scope_summary=data_scope.to_summary_dict() if data_scope is not None else None,
            )

    async def execute_approval_action(
        self,
        *,
        approval_id: str,
        actor_role: ActorRole | None = None,
        staff: StaffAuthContext | None = None,
        payload: ApprovalActionRequest,
    ) -> ApprovalActionResponse:
        """原子执行 approve / edit_and_approve / reject_and_takeover / escalate。"""
        if staff is None and actor_role is None:
            raise AuthorizationError("Approval action requires authenticated staff or actor_role")

        now = datetime.now(tz=UTC)
        denied_info: tuple[str, str | None] | None = None
        actor_role_label = (
            staff.display_role_code
            if staff is not None
            else (actor_role.value if actor_role is not None else "")
        )
        effective_actor_enum: ActorRole | None = (
            staff.role if staff is not None else actor_role
        )
        decided_by_role_str = (actor_role_label or "")[:32] or None

        async with self._session_factory() as session, session.begin():
            approval = (
                await session.execute(
                    select(ApprovalRequest)
                    .where(ApprovalRequest.id == approval_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if approval is None:
                raise EntityNotFoundError(f"ApprovalRequest '{approval_id}' not found")

            entity_type = self._work_items.normalize_type(approval.entity_type)
            entity = await self._work_items.load_for_update(
                session,
                work_item_type=entity_type,
                work_item_id=approval.entity_id,
            )

            if staff is not None:
                reason, req_perm = _check_staff_approval_access(
                    approval=approval,
                    client_id=entity.client_id,
                    site_id=entity.site_id,
                    staff=staff,
                    action=payload.action,
                )
                if reason is not None:
                    denied_info = (reason, req_perm)
            else:
                assert actor_role is not None
                try:
                    _enforce_approval_role_gate(
                        approval=approval,
                        actor_role=actor_role,
                        action=payload.action,
                    )
                except AuthorizationError as exc:
                    denied_info = (
                        exc.message,
                        approval.required_permission
                        or resolve_required_permission_for_role(approval.assigned_role).value,
                    )

            if denied_info is None:
                if approval.status != ApprovalStatus.PENDING.value:
                    raise IdempotencyConflictError(
                        f"ApprovalRequest '{approval_id}' is already in status "
                        f"'{approval.status}' and cannot accept '{payload.action.value}'."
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
                    self._redactor.redact_text(
                        payload.decision_note.strip(), known_names=known_names
                    )
                    if payload.decision_note and payload.decision_note.strip()
                    else None
                )
            else:
                plan = None
                known_names = []
                aht_seconds = 0
                redacted_note = None

            if denied_info is not None:
                pass
            else:
                assert plan is not None

                # 动作 1：直接批准（APPROVE）
                if payload.action == ApprovalAction.APPROVE:
                    proposed_verdict: ComplianceVerdict | None = None
                    if entity_type == "ComplianceReview" and isinstance(
                        plan.reconcile_action, dict
                    ):
                        raw_pv = plan.reconcile_action.get("proposed_verdict")
                        if isinstance(raw_pv, str) and raw_pv in {
                            v.value for v in ComplianceVerdict
                        }:
                            proposed_verdict = ComplianceVerdict(raw_pv)

                    raw_reply = _finalize_compliance_reply(
                        plan.proposed_reply.strip(), proposed_verdict
                    )
                    redacted_check = self._redactor.redact_text(raw_reply, known_names=known_names)
                    pii_redacted = redacted_check != raw_reply

                    outbound = await self._audit_repo.append_outbound_message(
                        session,
                        entity_type=entity_type,
                        entity_id=entity.work_item_id,
                        turn_no=approval.turn_no,
                        origin=OutboundOrigin.AI_APPROVED,
                        body=raw_reply,
                        idempotency_key=IdempotencyKey(
                            entity_type,
                            entity.work_item_id,
                            approval.turn_no,
                            f"outbound_approve_{approval.id}",
                        ),
                        known_names=known_names,
                        created_at=now,
                    )
                    entity.append_timeline_message(
                        session,
                        role="assistant",
                        content_redacted=outbound.content,
                        now=now,
                    )

                    approval.status = ApprovalStatus.APPROVED.value
                    approval.decided_by_role = decided_by_role_str
                    approval.decided_by_staff_id = staff.id if staff is not None else None
                    approval.decided_at = now
                    approval.decision_note = redacted_note
                    approval.has_new_pending_message = False
                    approval.updated_at = now

                    entity.mark_resolved(now=now, verdict=proposed_verdict)

                    audit_payload: dict[str, Any] = {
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
                    }
                    if staff is not None:
                        audit_payload["actor_staff_id"] = staff.id

                    audit = await self._audit_repo.append_audit_event(
                        session,
                        entity_type=entity_type,
                        entity_id=entity.work_item_id,
                        turn_no=approval.turn_no,
                        event_type="approval_approved",
                        actor_type=ActorType.INTERNAL_STAFF,
                        actor_id=staff.id if staff is not None else None,
                        actor_role=decided_by_role_str,
                        payload=audit_payload,
                        idempotency_key=IdempotencyKey(
                            entity_type,
                            entity.work_item_id,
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
                        entity_id=entity.work_item_id,
                        turn_no=approval.turn_no,
                        entity_status=entity.status,
                        risk_level=RiskLevel(approval.risk_level),
                        assigned_role=ActorRole(approval.assigned_role),
                        initiated_by_actor_type=ActorType(approval.initiated_by_actor_type),
                        initiated_by_actor_id=approval.initiated_by_actor_id,
                        decided_by_staff_id=approval.decided_by_staff_id,
                        decided_by_role=effective_actor_enum,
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

                # 动作 2：编辑并批准（EDIT_AND_APPROVE）
                if payload.action == ApprovalAction.EDIT_AND_APPROVE:
                    if payload.proposed_reply is None or not payload.proposed_reply.strip():
                        raise DomainValidationError(
                            "edit_and_approve requires a non-empty proposed_reply"
                        )

                    current_approval_risk = RiskLevel(approval.risk_level)
                    if (
                        payload.risk_level is not None
                        and RiskLevel.escalate(current_approval_risk, payload.risk_level)
                        != payload.risk_level
                    ):
                        raise DomainValidationError(
                            "Risk downgrade forbidden: cannot lower risk_level from "
                            f"'{current_approval_risk.value}' to '{payload.risk_level.value}' "
                            "during edit_and_approve."
                        )

                    effective_risk = payload.risk_level or current_approval_risk
                    has_high_risk_perm = (
                        PermissionCode.APPROVAL_RISK_HIGH.value in staff.permissions
                        if staff is not None
                        else actor_role == ActorRole.COMPLIANCE_REVIEWER
                    )
                    if effective_risk == RiskLevel.HIGH and not has_high_risk_perm:
                        denied_info = (
                            "缺少高危风控审批权限 'approval:risk:high'，"
                            "不能通过 edit_and_approve 批准高风险方案；请使用 'escalate' 升级。",
                            PermissionCode.APPROVAL_RISK_HIGH.value,
                        )
                    else:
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
                        original_verdict_raw: Any = entity.verdict
                        if original_verdict_raw is None and isinstance(
                            plan.reconcile_action, dict
                        ):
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
                            else (
                                original_verdict if entity_type == "ComplianceReview" else None
                            )
                        )
                        raw_edited_reply = _finalize_compliance_reply(
                            payload.proposed_reply.strip(),
                            effective_verdict if entity_type == "ComplianceReview" else None,
                        )
                        redacted_final_reply = self._redactor.redact_text(
                            raw_edited_reply, known_names=known_names
                        )
                        pii_redacted = redacted_final_reply != raw_edited_reply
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
                            entity_id=entity.work_item_id,
                            turn_no=approval.turn_no,
                            origin=OutboundOrigin.AI_EDITED_APPROVED,
                            body=raw_edited_reply,
                            idempotency_key=IdempotencyKey(
                                entity_type,
                                entity.work_item_id,
                                approval.turn_no,
                                f"outbound_edit_approve_{approval.id}",
                            ),
                            known_names=known_names,
                            created_at=now,
                        )
                        entity.append_timeline_message(
                            session,
                            role="operator",
                            content_redacted=outbound.content,
                            now=now,
                        )

                        edited_disposition: dict[str, Any] = {
                            "proposed_reply": redacted_final_reply,
                            "risk_level": effective_risk.value,
                            "reconcile_action": (
                                redacted_reconcile
                                if redacted_reconcile is not None
                                else plan.reconcile_action
                            ),
                            "rewrite_suggestions": redacted_rewrites,
                            "verdict": (
                                payload.verdict.value if payload.verdict is not None else None
                            ),
                        }

                        approval.status = ApprovalStatus.EDITED_APPROVED.value
                        approval.risk_level = effective_risk.value
                        approval.edited_disposition = edited_disposition
                        approval.decided_by_role = decided_by_role_str
                        approval.decided_by_staff_id = staff.id if staff is not None else None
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

                        edit_audit_payload: dict[str, Any] = {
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
                        }
                        if staff is not None:
                            edit_audit_payload["actor_staff_id"] = staff.id

                        audit = await self._audit_repo.append_audit_event(
                            session,
                            entity_type=entity_type,
                            entity_id=entity.work_item_id,
                            turn_no=approval.turn_no,
                            event_type="approval_edited_approved",
                            actor_type=ActorType.INTERNAL_STAFF,
                            actor_id=staff.id if staff is not None else None,
                            actor_role=decided_by_role_str,
                            payload=edit_audit_payload,
                            idempotency_key=IdempotencyKey(
                                entity_type,
                                entity.work_item_id,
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
                            entity_id=entity.work_item_id,
                            turn_no=approval.turn_no,
                            entity_status=entity.status,
                            risk_level=effective_risk,
                            assigned_role=ActorRole(approval.assigned_role),
                            initiated_by_actor_type=ActorType(approval.initiated_by_actor_type),
                            initiated_by_actor_id=approval.initiated_by_actor_id,
                            decided_by_staff_id=approval.decided_by_staff_id,
                            decided_by_role=effective_actor_enum,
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

                # 动作 3：驳回并人工接管（REJECT_AND_TAKEOVER）
                elif payload.action == ApprovalAction.REJECT_AND_TAKEOVER:
                    approval.status = ApprovalStatus.REJECTED_TAKEOVER.value
                    approval.decided_by_role = decided_by_role_str
                    approval.decided_by_staff_id = staff.id if staff is not None else None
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
                            entity_id=entity.work_item_id,
                            turn_no=approval.turn_no,
                            origin=OutboundOrigin.HUMAN_TAKEOVER,
                            body=raw_human_reply,
                            idempotency_key=IdempotencyKey(
                                entity_type,
                                entity.work_item_id,
                                approval.turn_no,
                                f"outbound_takeover_{approval.id}",
                            ),
                            known_names=known_names,
                            created_at=now,
                        )
                        entity.append_timeline_message(
                            session,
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

                    reject_audit_payload: dict[str, Any] = {
                        "approval_request_id": approval.id,
                        "disposition_plan_id": plan.id,
                        "decision_note": redacted_note,
                        "risk_level": approval.risk_level,
                        "aht_seconds": aht_seconds,
                        "outbound_message_id": outbound_id,
                        "finalized_immediately": outbound_id is not None,
                        "pii_redacted_in_outbound": pii_redacted,
                    }
                    if staff is not None:
                        reject_audit_payload["actor_staff_id"] = staff.id

                    audit = await self._audit_repo.append_audit_event(
                        session,
                        entity_type=entity_type,
                        entity_id=entity.work_item_id,
                        turn_no=approval.turn_no,
                        event_type="approval_rejected_takeover",
                        actor_type=ActorType.INTERNAL_STAFF,
                        actor_id=staff.id if staff is not None else None,
                        actor_role=decided_by_role_str,
                        payload=reject_audit_payload,
                        idempotency_key=IdempotencyKey(
                            entity_type,
                            entity.work_item_id,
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
                        entity_id=entity.work_item_id,
                        turn_no=approval.turn_no,
                        entity_status=entity.status,
                        risk_level=RiskLevel(approval.risk_level),
                        assigned_role=ActorRole(approval.assigned_role),
                        initiated_by_actor_type=ActorType(approval.initiated_by_actor_type),
                        initiated_by_actor_id=approval.initiated_by_actor_id,
                        decided_by_staff_id=approval.decided_by_staff_id,
                        decided_by_role=effective_actor_enum,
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

                # 动作 4：升级转交（ESCALATE）
                else:
                    new_risk = (
                        RiskLevel.escalate(RiskLevel(approval.risk_level), payload.risk_level)
                        if payload.risk_level is not None
                        else RiskLevel(approval.risk_level)
                    )
                    approval.assigned_role = ActorRole.COMPLIANCE_REVIEWER.value
                    approval.required_permission = PermissionCode.APPROVAL_RISK_HIGH.value
                    approval.risk_level = new_risk.value
                    approval.decision_note = redacted_note
                    approval.updated_at = now
                    entity.escalate_risk(risk_level=new_risk, now=now)
                    # 局部导入轻量唤醒模块以避免 platform.workspace 与 platform.hitl 之间的循环导入
                    from wings.platform.workspace.view_state import wake_thread_for_pending

                    await wake_thread_for_pending(
                        session,
                        entity_type=entity_type,
                        entity_id=entity.work_item_id,
                    )

                    esc_audit_payload: dict[str, Any] = {
                        "approval_request_id": approval.id,
                        "disposition_plan_id": plan.id,
                        "from_role": decided_by_role_str or ActorRole.CASE_SPECIALIST.value,
                        "to_role": ActorRole.COMPLIANCE_REVIEWER.value,
                        "reason": redacted_note or "Escalated to ComplianceReviewer",
                        "risk_level": new_risk.value,
                        "aht_seconds": aht_seconds,
                    }
                    if staff is not None:
                        esc_audit_payload["actor_staff_id"] = staff.id

                    audit = await self._audit_repo.append_audit_event(
                        session,
                        entity_type=entity_type,
                        entity_id=entity.work_item_id,
                        turn_no=approval.turn_no,
                        event_type="approval_escalated",
                        actor_type=ActorType.INTERNAL_STAFF,
                        actor_id=staff.id if staff is not None else None,
                        actor_role=decided_by_role_str,
                        payload=esc_audit_payload,
                        idempotency_key=IdempotencyKey(
                            entity_type,
                            entity.work_item_id,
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
                        entity_id=entity.work_item_id,
                        turn_no=approval.turn_no,
                        entity_status=entity.status,
                        risk_level=new_risk,
                        assigned_role=ActorRole.COMPLIANCE_REVIEWER,
                        initiated_by_actor_type=ActorType(approval.initiated_by_actor_type),
                        initiated_by_actor_id=approval.initiated_by_actor_id,
                        decided_by_staff_id=None,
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

        assert denied_info is not None
        deny_reason, deny_perm = denied_info
        await self.record_access_denied(
            actor_staff_id=staff.id if staff is not None else None,
            actor_role=decided_by_role_str,
            resource_type="ApprovalRequest",
            resource_id=approval_id,
            reason=deny_reason,
            required_permission=deny_perm,
            data_scope=staff.data_scope if staff is not None else None,
        )
        raise AuthorizationError(deny_reason)

    async def submit_takeover_reply(
        self,
        *,
        raw_entity_type: str,
        entity_id: str,
        actor_role: ActorRole | None = None,
        staff: StaffAuthContext | None = None,
        payload: TakeoverReplyRequest,
    ) -> TakeoverReplyResponse:
        """为处于 human_takeover 状态的事项提交人工对外答复并使其办结。"""
        if staff is None and actor_role is None:
            raise AuthorizationError("Takeover reply requires authenticated staff or actor_role")
        entity_type = self._work_items.normalize_type(raw_entity_type)
        raw_body = payload.content.strip()
        if not raw_body:
            raise DomainValidationError("Takeover reply content must not be blank")
        now = datetime.now(tz=UTC)
        denied_info: tuple[str, str | None] | None = None
        actor_role_label = (
            staff.display_role_code
            if staff is not None
            else (actor_role.value if actor_role is not None else "")
        )
        effective_actor_enum = (
            (staff.role or ActorRole.CASE_SPECIALIST) if staff is not None else actor_role
        )
        assert effective_actor_enum is not None

        async with self._session_factory() as session, session.begin():
            entity = await self._work_items.load_for_update(
                session,
                work_item_type=entity_type,
                work_item_id=entity_id,
            )
            if staff is not None:
                reason, req_perm = _check_staff_entity_access(
                    entity_risk=entity.risk_level,
                    client_id=entity.client_id,
                    site_id=entity.site_id,
                    staff=staff,
                    operation="takeover_reply",
                )
                if reason is not None:
                    denied_info = (reason, req_perm)
            else:
                assert actor_role is not None
                try:
                    _enforce_entity_role_gate(entity_risk=entity.risk_level, actor_role=actor_role)
                except AuthorizationError as exc:
                    denied_info = (exc.message, PermissionCode.APPROVAL_RISK_HIGH.value)

            if denied_info is None:
                if entity.status != entity.human_takeover_status_value:
                    raise IdempotencyConflictError(
                        f"{entity_type} '{entity_id}' is in status '{entity.status}', "
                        "expected 'human_takeover' before submitting a takeover reply."
                    )

                known_names = entity.known_names
                redacted_check = self._redactor.redact_text(raw_body, known_names=known_names)
                pii_redacted = redacted_check != raw_body
                redacted_note = (
                    self._redactor.redact_text(
                        payload.decision_note.strip(), known_names=known_names
                    )
                    if payload.decision_note and payload.decision_note.strip()
                    else None
                )

                op_token = uuid.uuid4().hex[:8]
                outbound = await self._audit_repo.append_outbound_message(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.work_item_id,
                    turn_no=entity.turn_no,
                    origin=OutboundOrigin.HUMAN_TAKEOVER,
                    body=raw_body,
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.work_item_id,
                        entity.turn_no,
                        f"outbound_human_takeover_{op_token}",
                    ),
                    known_names=known_names,
                    created_at=now,
                )
                entity.append_timeline_message(
                    session,
                    role="operator",
                    content_redacted=outbound.content,
                    now=now,
                )
                entity.mark_resolved(now=now, verdict=payload.verdict)

                tk_audit_payload: dict[str, Any] = {
                    "outbound_message_id": outbound.id,
                    "outbound_origin": OutboundOrigin.HUMAN_TAKEOVER.value,
                    "ai_label": outbound.ai_label,
                    "decision_note": redacted_note,
                    "pii_redacted_in_outbound": pii_redacted,
                }
                if staff is not None:
                    tk_audit_payload["actor_staff_id"] = staff.id

                audit = await self._audit_repo.append_audit_event(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.work_item_id,
                    turn_no=entity.turn_no,
                    event_type="human_takeover_resolved",
                    actor_type=ActorType.INTERNAL_STAFF,
                    actor_id=staff.id if staff is not None else None,
                    actor_role=actor_role_label[:32] or None,
                    payload=tk_audit_payload,
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.work_item_id,
                        entity.turn_no,
                        f"audit_human_takeover_resolved_{op_token}",
                    ),
                    high_signal_tag=None,
                    known_names=known_names,
                    created_at=now,
                )

                return TakeoverReplyResponse(
                    entity_type=entity_type,
                    entity_id=entity.work_item_id,
                    turn_no=entity.turn_no,
                    entity_status=entity.status,
                    actor_role=effective_actor_enum,
                    outbound_message_id=outbound.id,
                    outbound_origin=OutboundOrigin.HUMAN_TAKEOVER,
                    outbound_ai_label=outbound.ai_label,
                    outbound_content=outbound.content,
                    audit_event_id=audit.id,
                    pii_redacted_in_outbound=pii_redacted,
                )

        assert denied_info is not None
        deny_reason, deny_perm = denied_info
        await self.record_access_denied(
            actor_staff_id=staff.id if staff is not None else None,
            actor_role=actor_role_label[:32] or None,
            resource_type=entity_type,
            resource_id=entity_id,
            reason=deny_reason,
            required_permission=deny_perm,
            data_scope=staff.data_scope if staff is not None else None,
        )
        raise AuthorizationError(deny_reason)

    async def reopen_and_amend(
        self,
        *,
        raw_entity_type: str,
        entity_id: str,
        actor_role: ActorRole | None = None,
        staff: StaffAuthContext | None = None,
        payload: ReopenAmendRequest,
    ) -> ReopenAmendResponse:
        """将已闭环事项重开为 human_takeover 并追加一条更正性对外答复。"""
        if staff is None and actor_role is None:
            raise AuthorizationError("Reopen & Amend requires authenticated staff or actor_role")
        entity_type = self._work_items.normalize_type(raw_entity_type)
        raw_reason = payload.reason.strip()
        if not raw_reason:
            raise DomainValidationError("Reopen & Amend reason must not be blank")
        if payload.amended_reply is not None and not payload.amended_reply.strip():
            raise DomainValidationError("amended_reply must not be blank when provided")
        now = datetime.now(tz=UTC)
        denied_info: tuple[str, str | None] | None = None
        actor_role_label = (
            staff.display_role_code
            if staff is not None
            else (actor_role.value if actor_role is not None else "")
        )
        effective_actor_enum = (
            (staff.role or ActorRole.COMPLIANCE_REVIEWER) if staff is not None else actor_role
        )
        assert effective_actor_enum is not None

        async with self._session_factory() as session, session.begin():
            entity = await self._work_items.load_for_update(
                session,
                work_item_type=entity_type,
                work_item_id=entity_id,
            )
            if staff is not None:
                reason, req_perm = _check_staff_entity_access(
                    entity_risk=entity.risk_level,
                    client_id=entity.client_id,
                    site_id=entity.site_id,
                    staff=staff,
                    operation="reopen_amend",
                )
                if reason is not None:
                    denied_info = (reason, req_perm)
            else:
                assert actor_role is not None
                try:
                    _enforce_entity_role_gate(entity_risk=entity.risk_level, actor_role=actor_role)
                except AuthorizationError as exc:
                    denied_info = (exc.message, PermissionCode.APPROVAL_RISK_HIGH.value)

            if denied_info is None:
                if not entity.is_closed:
                    raise IdempotencyConflictError(
                        f"{entity_type} '{entity_id}' is in status '{entity.status}'. "
                        "Reopen & Amend is only allowed on resolved/completed entities."
                    )

                previous_status = entity.status
                known_names = entity.known_names
                redacted_reason = self._redactor.redact_text(raw_reason, known_names=known_names)

                amended_from_id: str | None = None
                if payload.amends_message_id is not None and payload.amends_message_id.strip():
                    target_msg = await self._audit_repo.get_outbound_message_by_id(
                        session, payload.amends_message_id.strip()
                    )
                    if (
                        target_msg is None
                        or target_msg.entity_type != entity_type
                        or target_msg.entity_id != entity.work_item_id
                    ):
                        raise EntityNotFoundError(
                            f"OutboundMessage '{payload.amends_message_id}' not found on "
                            f"{entity_type} '{entity_id}'"
                        )
                    amended_from_id = target_msg.id
                else:
                    latest_msg = await self._audit_repo.get_latest_outbound_message(
                        session,
                        entity_type=entity_type,
                        entity_id=entity.work_item_id,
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
                    redacted_check = self._redactor.redact_text(
                        raw_amend_body, known_names=known_names
                    )
                    pii_redacted = redacted_check != raw_amend_body

                    outbound = await self._audit_repo.append_outbound_message(
                        session,
                        entity_type=entity_type,
                        entity_id=entity.work_item_id,
                        turn_no=entity.turn_no,
                        origin=OutboundOrigin.HUMAN_AMEND,
                        body=raw_amend_body,
                        idempotency_key=IdempotencyKey(
                            entity_type,
                            entity.work_item_id,
                            entity.turn_no,
                            f"outbound_human_amend_{op_token}",
                        ),
                        known_names=known_names,
                        amended_from_message_id=amended_from_id,
                        created_at=now,
                    )
                    entity.append_timeline_message(
                        session,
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

                amend_audit_payload: dict[str, Any] = {
                    "previous_status": previous_status,
                    "new_status": entity.status,
                    "reason": redacted_reason,
                    "amended_from_message_id": amended_from_id,
                    "outbound_message_id": outbound_id,
                    "outbound_origin": outbound_origin.value if outbound_origin else None,
                    "ai_label": outbound_label,
                    "pii_redacted_in_outbound": pii_redacted,
                }
                if staff is not None:
                    amend_audit_payload["actor_staff_id"] = staff.id

                audit = await self._audit_repo.append_audit_event(
                    session,
                    entity_type=entity_type,
                    entity_id=entity.work_item_id,
                    turn_no=entity.turn_no,
                    event_type="reopen_and_amend",
                    actor_type=ActorType.INTERNAL_STAFF,
                    actor_id=staff.id if staff is not None else None,
                    actor_role=actor_role_label[:32] or None,
                    payload=amend_audit_payload,
                    idempotency_key=IdempotencyKey(
                        entity_type,
                        entity.work_item_id,
                        entity.turn_no,
                        f"audit_reopen_amend_{op_token}",
                    ),
                    high_signal_tag=HighSignalCategory.REOPEN_AND_AMEND.value,
                    known_names=known_names,
                    created_at=now,
                )

                return ReopenAmendResponse(
                    entity_type=entity_type,
                    entity_id=entity.work_item_id,
                    turn_no=entity.turn_no,
                    previous_status=previous_status,
                    entity_status=entity.status,
                    actor_role=effective_actor_enum,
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

        assert denied_info is not None
        deny_reason, deny_perm = denied_info
        await self.record_access_denied(
            actor_staff_id=staff.id if staff is not None else None,
            actor_role=actor_role_label[:32] or None,
            resource_type=entity_type,
            resource_id=entity_id,
            reason=deny_reason,
            required_permission=deny_perm,
            data_scope=staff.data_scope if staff is not None else None,
        )
        raise AuthorizationError(deny_reason)
