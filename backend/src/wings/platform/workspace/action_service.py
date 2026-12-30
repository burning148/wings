"""平台工作会话（WorkThread）HITL 确认、指令路由与 SSE 进度服务（ADR-0008）。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.delivery_and_audit import OutboundMessageRecord, SecurityAuditService
from wings.platform.agent_runtime import (
    ActionProposalPayload,
    CallerTrustScope,
    ToolExecutionContext,
    ToolPolicyGate,
)
from wings.platform.agent_runtime.ag_ui import (
    DEFAULT_KEEPALIVE_SECONDS,
    format_sse_frame,
    stream_ag_ui_sse,
)
from wings.platform.agent_runtime.deps import WorkflowDependencies
from wings.platform.agent_runtime.stream import (
    DeltaCallback,
    ProgressCallback,
    StepEventCallback,
)
from wings.platform.hitl.models import ApprovalRequest, DispositionPlan
from wings.platform.hitl.service import (
    ApprovalActionRequest,
    HitlApprovalService,
    ReopenAmendRequest,
)
from wings.platform.hitl.work_item import WorkItemRegistry
from wings.platform.workspace.models import WorkThread, WorkThreadMessage
from wings.platform.workspace.plugin import (
    ThreadCommandRunner,
    WorkItemCommandContext,
    WorkItemWorkspacePlugin,
)
from wings.platform.workspace.principal import StaffPrincipal
from wings.platform.workspace.projection import (
    make_entity_thread_id,
    parse_entity_thread_id,
    truncate_text,
)
from wings.platform.workspace.run_runtime import (
    InMemoryThreadRunRuntime,
    ThreadRunHandle,
    ThreadRunRuntime,
    placeholder_for_finish_reason,
    stream_run_envelopes_sse,
)
from wings.platform.workspace.schemas import (
    ConfirmWorkThreadRequest,
    ResolveThreadActionRequest,
    SendThreadMessageRequest,
    ThreadCommandResult,
    TraceFinishReason,
    WorkspaceThreadMutationResponse,
    WorkThreadDetail,
    build_ledger_action_card,
)
from wings.platform.workspace.service import WorkspaceService
from wings.platform.workspace.trace_codec import (
    TraceStepCollector,
    sanitize_trace_for_persistence,
)
from wings.shared import (
    ApprovalAction,
    ApprovalStatus,
    AuthorizationError,
    DomainValidationError,
    EntityNotFoundError,
    EvidenceCitation,
    IdempotencyConflictError,
    InvalidOperationError,
    PiiRedactor,
    RiskLevel,
    ServiceUnavailableError,
    WingsError,
    resolve_required_permission_for_risk,
)

_STEP_PROGRESS_LABELS: dict[str, str] = {
    "prescreen": "正在进行前置合规风险快筛…",
    "reason_and_act": "正在检索业务台账与合规规则…",
    "post_guardrail": "正在复核合规护栏与引证一致性…",
    "persist_outcome": "正在整理核查结果并生成拟议方案…",
}

_TOOL_START_LABELS: dict[str, str] = {
    "get_worker_shift_attendance": "正在核对近 7 天班次与考勤记录…",
    "get_worker_payout_breakdown": "正在核对结算明细与扣款记录…",
    "get_worker_engagement_summary": "正在查询零工在岗与站点履约概况…",
    "search_compliance_rules": "正在对照合规规则条款…",
    "get_settlement_batch_audit": "正在核验结算批次四流合一与在册人员重叠…",
    "get_client_compliance_profile": "正在查阅用工企业合规档案与历史记录…",
}


def translate_ag_ui_event_to_progress(
    event: Mapping[str, Any],
    *,
    entity_type: str,
) -> str | None:
    """将内部原始 AG-UI 帧事件翻译为平稳、业务可读的进度文案。"""
    evt_type = str(event.get("type") or "")
    if evt_type == "RUN_STARTED":
        return "正在发起核查…"
    if evt_type == "STEP_STARTED":
        step_name = str(event.get("stepName") or "")
        return _STEP_PROGRESS_LABELS.get(step_name)
    if evt_type == "TOOL_CALL_START":
        tool_name = str(event.get("toolCallName") or "")
        return _TOOL_START_LABELS.get(tool_name, "正在核查业务与合规依据…")
    if evt_type == "TOOL_CALL_RESULT":
        tool_name = str(event.get("toolCallName") or "")
        evidence_count = int(event.get("evidenceCount") or 0)
        if tool_name == "get_worker_shift_attendance" and evidence_count > 0:
            return f"已核对 {evidence_count} 条考勤记录…"
        if tool_name == "get_worker_payout_breakdown" and evidence_count > 0:
            return f"已核对 {evidence_count} 条结算明细…"
        if tool_name == "get_settlement_batch_audit" and evidence_count > 0:
            return "已完成四流合一与在册人员交叉核验…"
        if tool_name == "search_compliance_rules" and evidence_count > 0:
            return f"已对照 {evidence_count} 条用工合规准则…"
        return None
    if evt_type == "INTERRUPT":
        return (
            "已识别关键核查依据，正在整理对外答复草稿…"
            if entity_type == "Ticket"
            else "已识别关键合规依据，正在整理预审意见草稿…"
        )
    if evt_type == "RUN_FINISHED":
        return "核查完成"

    return None


_STOPPED_EMPTY_PLACEHOLDER = "（已停止生成）"
logger = logging.getLogger(__name__)
_LEDGER_ACTION_STATUSES = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}


@dataclass(frozen=True, slots=True)
class _PreparedThreadCommand:
    """线程对话指令执行前已完成权限校验与上下文加载的快照。"""

    current_detail: WorkThreadDetail
    entity_type: str
    entity_id: str
    canonical_thread_id: str
    cmd_ctx: WorkItemCommandContext
    has_pending_approval: bool
    is_closed: bool
    current_draft: str | None
    existing_citations: list[EvidenceCitation]
    history: list[dict[str, str]]
    sent_summary: str | None


class WorkspaceActionService:
    """工作会话确认（HITL 委托执行）与人类可读 SSE 进度流服务。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        work_item_registry: WorkItemRegistry,
        get_workflow_deps: Callable[[], WorkflowDependencies] | None = None,
        thread_command_runner: ThreadCommandRunner | None = None,
        run_runtime: ThreadRunRuntime | None = None,
        policy_gate: ToolPolicyGate | None = None,
        keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._work_item_registry = work_item_registry
        self._get_workflow_deps = get_workflow_deps
        self._policy_gate = policy_gate
        self._thread_command_runner = thread_command_runner
        self._run_runtime = run_runtime or InMemoryThreadRunRuntime()
        self._keepalive_seconds = keepalive_seconds

    def _require_workspace_plugin(self, entity_type: str) -> WorkItemWorkspacePlugin:
        plugin = self._work_item_registry.get(entity_type)
        if not isinstance(plugin, WorkItemWorkspacePlugin):
            raise DomainValidationError(
                f"WorkItemPlugin '{entity_type}' does not implement WorkItemWorkspacePlugin"
            )
        return plugin

    def _workspace_service(self) -> WorkspaceService:
        return WorkspaceService(
            session_factory=self._session_factory,
            work_item_registry=self._work_item_registry,
        )

    async def confirm_thread(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        payload: ConfirmWorkThreadRequest | None = None,
    ) -> WorkThreadDetail:
        """通过 HitlApprovalService 确认待办服务工单或合规预审单草稿。"""
        edited_content = payload.edited_content if payload is not None else None
        decision_note = payload.decision_note if payload is not None else None

        if edited_content is not None and not edited_content.strip():
            raise DomainValidationError("确认发送内容不能为空")

        async with self._session_factory() as session:
            explicit = (
                await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
            ).scalar_one_or_none()

            entity_type: Literal["Ticket", "ComplianceReview"]
            entity_id: str
            if explicit is not None:
                if (
                    explicit.category == "Copilot"
                    or explicit.entity_type not in ("Ticket", "ComplianceReview")
                    or not explicit.entity_id
                ):
                    raise DomainValidationError("自由对话没有可确认的审批草稿")
                entity_type = (
                    "Ticket" if explicit.entity_type == "Ticket" else "ComplianceReview"
                )
                entity_id = explicit.entity_id
            else:
                parsed = parse_entity_thread_id(thread_id)
                if parsed is None:
                    raise EntityNotFoundError(f"WorkThread '{thread_id}' not found")
                entity_type, entity_id = parsed

            plugin = self._require_workspace_plugin(entity_type)
            title_hint, subtitle_hint = await plugin.load_summary_hints(session, entity_id)

            latest_appr = (
                (
                    await session.execute(
                        select(ApprovalRequest)
                        .where(
                            ApprovalRequest.entity_type == entity_type,
                            ApprovalRequest.entity_id == entity_id,
                        )
                        .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            if latest_appr is None:
                raise IdempotencyConflictError("当前事项没有待确认的人工审批单")
            required_perm = (
                latest_appr.required_permission
                or resolve_required_permission_for_risk(latest_appr.risk_level).value
            )
            if not staff.has_permission(required_perm):
                async with self._session_factory() as audit_session, audit_session.begin():
                    await SecurityAuditService().record_access_denied(
                        audit_session,
                        actor_staff_id=staff.id,
                        actor_role=staff.audit_actor_role,
                        resource_type="ApprovalRequest",
                        resource_id=latest_appr.id,
                        reason=f"缺少审批权限 '{required_perm}'，无权确认待办事项",
                        required_permission=required_perm,
                        data_scope_summary=staff.data_scope.to_summary_dict(),
                    )
                raise AuthorizationError("当前岗位无权确认此待办事项")
            if latest_appr.status != ApprovalStatus.PENDING.value:
                raise IdempotencyConflictError("该事项已完成确认，请勿重复提交")

            plan = (
                await session.execute(
                    select(DispositionPlan).where(
                        DispositionPlan.id == latest_appr.disposition_plan_id
                    )
                )
            ).scalar_one()

        original_plan_reply = plan.proposed_reply.strip()
        prior_edited_reply: str | None = None
        if isinstance(latest_appr.edited_disposition, dict):
            raw_prior = latest_appr.edited_disposition.get("proposed_reply")
            if isinstance(raw_prior, str) and raw_prior.strip():
                prior_edited_reply = raw_prior.strip()

        if edited_content is not None:
            trimmed_edited = edited_content.strip()
            if trimmed_edited != original_plan_reply:
                action = ApprovalAction.EDIT_AND_APPROVE
                proposed_reply: str | None = trimmed_edited
            else:
                action = ApprovalAction.APPROVE
                proposed_reply = None
        elif prior_edited_reply is not None and prior_edited_reply != original_plan_reply:
            action = ApprovalAction.EDIT_AND_APPROVE
            proposed_reply = prior_edited_reply
        else:
            action = ApprovalAction.APPROVE
            proposed_reply = None

        hitl_service = HitlApprovalService(
            session_factory=self._session_factory,
            work_item_registry=self._work_item_registry,
            policy_gate=self._policy_gate,
        )
        approval_resp = await hitl_service.execute_approval_action(
            approval_id=latest_appr.id,
            actor_role=staff.role,
            staff=staff,
            payload=ApprovalActionRequest(
                action=action,
                proposed_reply=proposed_reply,
                decision_note=decision_note,
                action_edits=payload.action_edits if payload is not None else {},
            ),
        )

        now = approval_resp.decided_at or datetime.now(tz=UTC)
        canonical_thread_id = (
            explicit.id if explicit is not None else make_entity_thread_id(entity_type, entity_id)
        )
        confirm_msg_text = plugin.confirm_success_message(
            edited=action == ApprovalAction.EDIT_AND_APPROVE
        )
        sys_msg_id = (
            f"sys-{approval_resp.outbound_message_id}"
            if approval_resp.outbound_message_id
            else f"sys-{uuid.uuid4().hex[:12]}"
        )

        async with self._session_factory() as session, session.begin():
            wt = (
                await session.execute(
                    select(WorkThread).where(
                        WorkThread.entity_type == entity_type,
                        WorkThread.entity_id == entity_id,
                    )
                )
            ).scalar_one_or_none()
            if wt is None:
                wt = WorkThread(
                    id=canonical_thread_id,
                    category=entity_type,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    owner_staff_id=None,
                    assigned_role=approval_resp.assigned_role.value,
                    title=title_hint,
                    subtitle=truncate_text(plan.summary or subtitle_hint),
                    status="resolved",
                    risk_level=approval_resp.risk_level.value,
                    created_at=now,
                    updated_at=now,
                )
                session.add(wt)
                await session.flush()
            else:
                wt.status = "resolved"
                wt.risk_level = approval_resp.risk_level.value
                wt.updated_at = now

            existing_sys = (
                await session.execute(
                    select(WorkThreadMessage).where(WorkThreadMessage.id == sys_msg_id)
                )
            ).scalar_one_or_none()
            if existing_sys is None:
                session.add(
                    WorkThreadMessage(
                        id=sys_msg_id,
                        thread_id=wt.id,
                        sender_type="system",
                        sender_name="系统",
                        content=confirm_msg_text,
                        created_at=now,
                    )
                )

        return await self._workspace_service().get_thread_detail(
            staff=staff,
            thread_id=canonical_thread_id,
        )

    async def _prepare_thread_command(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        raw_content: str,
    ) -> tuple[str, _PreparedThreadCommand]:
        cleaned_content = raw_content.strip()
        if not cleaned_content:
            raise DomainValidationError("消息内容不能为空")
        if self._get_workflow_deps is None or self._thread_command_runner is None:
            raise ServiceUnavailableError("Workflow dependencies unavailable")

        workspace_service = self._workspace_service()
        current_detail = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)
        if (
            current_detail.category == "Copilot"
            or current_detail.entity_type not in ("Ticket", "ComplianceReview")
            or not current_detail.entity_id
        ):
            raise InvalidOperationError("仅服务工单或合规预审会话支持对话操作指令")

        entity_type: Literal["Ticket", "ComplianceReview"] = (
            "Ticket" if current_detail.entity_type == "Ticket" else "ComplianceReview"
        )
        entity_id = current_detail.entity_id
        canonical_thread_id = current_detail.id
        plugin = self._require_workspace_plugin(entity_type)

        async with self._session_factory() as session:
            cmd_ctx = await plugin.load_command_context(session, entity_id)
            latest_appr = (
                (
                    await session.execute(
                        select(ApprovalRequest)
                        .where(
                            ApprovalRequest.entity_type == entity_type,
                            ApprovalRequest.entity_id == entity_id,
                        )
                        .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            latest_plan = (
                (
                    await session.execute(
                        select(DispositionPlan)
                        .where(
                            DispositionPlan.entity_type == entity_type,
                            DispositionPlan.entity_id == entity_id,
                        )
                        .order_by(DispositionPlan.turn_no.desc(), DispositionPlan.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            latest_outbound = (
                (
                    await session.execute(
                        select(OutboundMessageRecord)
                        .where(
                            OutboundMessageRecord.entity_type == entity_type,
                            OutboundMessageRecord.entity_id == entity_id,
                        )
                        .order_by(OutboundMessageRecord.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )

        has_pending_approval = (
            current_detail.status == "pending"
            and latest_appr is not None
            and latest_appr.status == ApprovalStatus.PENDING.value
            and staff.has_permission(
                latest_appr.required_permission
                or resolve_required_permission_for_risk(latest_appr.risk_level).value
            )
        )
        is_closed = current_detail.status in ("resolved", "auto_closed")
        current_draft = current_detail.draft.content if current_detail.draft is not None else None
        existing_citations = (
            [EvidenceCitation.model_validate(c) for c in latest_plan.evidence_citations or []]
            if latest_plan is not None
            else []
        )
        history = [
            {"sender_type": m.sender, "content": m.text}
            for m in current_detail.messages
            if m.sender in ("user", "ai", "incoming")
        ]
        prepared = _PreparedThreadCommand(
            current_detail=current_detail,
            entity_type=entity_type,
            entity_id=entity_id,
            canonical_thread_id=canonical_thread_id,
            cmd_ctx=cmd_ctx,
            has_pending_approval=has_pending_approval,
            is_closed=is_closed,
            current_draft=current_draft,
            existing_citations=existing_citations,
            history=history,
            sent_summary=(
                latest_outbound.content if latest_outbound else current_detail.sent_summary
            ),
        )
        return cleaned_content, prepared

    async def _ensure_wt_and_persist_command_user_msg(
        self,
        *,
        staff: StaffPrincipal,
        prepared: _PreparedThreadCommand,
        raw_content: str,
    ) -> str:
        """确保业务会话 `WorkThread` 行存在并先行原子落盘脱敏用户指令。"""
        now = datetime.now(tz=UTC)
        user_msg_id = f"WTM-{uuid.uuid4().hex[:12]}"
        redacted_content = PiiRedactor().redact_text(
            raw_content, known_names=prepared.cmd_ctx.known_names
        )
        current_detail = prepared.current_detail

        async with self._session_factory() as session, session.begin():
            wt = (
                await session.execute(
                    select(WorkThread)
                    .where(
                        WorkThread.entity_type == prepared.entity_type,
                        WorkThread.entity_id == prepared.entity_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if wt is None:
                wt = WorkThread(
                    id=prepared.canonical_thread_id,
                    category=prepared.entity_type,
                    entity_type=prepared.entity_type,
                    entity_id=prepared.entity_id,
                    owner_staff_id=None,
                    assigned_role=(
                        current_detail.assigned_role.value
                        if current_detail.assigned_role is not None
                        else (staff.role.value if staff.role is not None else None)
                    ),
                    title=current_detail.title or prepared.cmd_ctx.title_hint,
                    subtitle=truncate_text(
                        current_detail.subtitle or prepared.cmd_ctx.subtitle_hint
                    ),
                    status=current_detail.status,
                    risk_level=(
                        current_detail.risk_level
                        if current_detail.risk_level in ("low", "medium", "high", "neutral")
                        else "medium"
                    ),
                    created_at=now,
                    updated_at=now,
                )
                session.add(wt)
                await session.flush()
            else:
                wt.updated_at = now

            session.add(
                WorkThreadMessage(
                    id=user_msg_id,
                    thread_id=wt.id,
                    sender_type="user",
                    sender_name=staff.display_name,
                    content=redacted_content,
                    fact_card_json=None,
                    evidence_json=None,
                    action_confirm_json=None,
                    created_at=now,
                )
            )
        return user_msg_id

    async def _persist_thread_command_turn(
        self,
        *,
        staff: StaffPrincipal,
        prepared: _PreparedThreadCommand,
        cmd_result: ThreadCommandResult,
        trace_json: dict[str, Any] | None,
        existing_user_message_id: str | None = None,
    ) -> WorkspaceThreadMutationResponse:
        now = datetime.now(tz=UTC)
        ai_created_at = now + timedelta(milliseconds=1)
        current_detail = prepared.current_detail

        async with self._session_factory() as session, session.begin():
            wt = (
                await session.execute(
                    select(WorkThread)
                    .where(
                        WorkThread.entity_type == prepared.entity_type,
                        WorkThread.entity_id == prepared.entity_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if wt is None:
                wt = WorkThread(
                    id=prepared.canonical_thread_id,
                    category=prepared.entity_type,
                    entity_type=prepared.entity_type,
                    entity_id=prepared.entity_id,
                    owner_staff_id=None,
                    assigned_role=(
                        current_detail.assigned_role.value
                        if current_detail.assigned_role is not None
                        else (staff.role.value if staff.role is not None else None)
                    ),
                    title=current_detail.title or prepared.cmd_ctx.title_hint,
                    subtitle=truncate_text(
                        current_detail.subtitle or prepared.cmd_ctx.subtitle_hint
                    ),
                    status=current_detail.status,
                    risk_level=(
                        current_detail.risk_level
                        if current_detail.risk_level in ("low", "medium", "high", "neutral")
                        else "medium"
                    ),
                    created_at=now,
                    updated_at=ai_created_at,
                )
                session.add(wt)
                await session.flush()
            else:
                wt.updated_at = ai_created_at

            if cmd_result.intent == "rewrite_draft" and cmd_result.rewritten_draft:
                locked_appr = (
                    (
                        await session.execute(
                            select(ApprovalRequest)
                            .where(
                                ApprovalRequest.entity_type == prepared.entity_type,
                                ApprovalRequest.entity_id == prepared.entity_id,
                            )
                            .order_by(
                                ApprovalRequest.turn_no.desc(),
                                ApprovalRequest.created_at.desc(),
                            )
                            .limit(1)
                            .with_for_update()
                        )
                    )
                    .scalars()
                    .first()
                )
                if (
                    locked_appr is None
                    or locked_appr.status != ApprovalStatus.PENDING.value
                    or not staff.has_permission(
                        locked_appr.required_permission
                        or resolve_required_permission_for_risk(locked_appr.risk_level).value
                    )
                ):
                    raise IdempotencyConflictError("审批单状态已变化，无法更新草稿")
                next_ed = (
                    dict(locked_appr.edited_disposition)
                    if isinstance(locked_appr.edited_disposition, dict)
                    else {}
                )
                next_ed["proposed_reply"] = cmd_result.rewritten_draft
                next_ed["rewritten_by_command"] = True
                locked_appr.edited_disposition = next_ed
                if cmd_result.pii_redacted:
                    reasons = list(locked_appr.guardrail_reasons or [])
                    if "outbound_pii_redacted" not in reasons:
                        reasons.append("outbound_pii_redacted")
                    locked_appr.guardrail_reasons = reasons
                locked_appr.updated_at = ai_created_at

            confirm_payload: dict[str, Any] | None = None
            if cmd_result.pending_proposal is not None:
                confirm_payload = build_ledger_action_card(cmd_result.pending_proposal, staff.id)
            elif cmd_result.action_confirm is not None:
                confirm_payload = {
                    "id": cmd_result.action_confirm.id,
                    "kind": cmd_result.action_confirm.kind,
                    "title": cmd_result.action_confirm.title,
                    "description": cmd_result.action_confirm.description,
                    "confirm_label": cmd_result.action_confirm.confirm_label,
                    "resolved": False,
                    "_meta": dict(cmd_result.action_confirm.meta),
                }

            if existing_user_message_id is not None:
                locked_user_msg = (
                    await session.execute(
                        select(WorkThreadMessage).where(
                            WorkThreadMessage.id == existing_user_message_id
                        )
                    )
                ).scalar_one_or_none()
                if locked_user_msg is not None:
                    locked_user_msg.content = cmd_result.redacted_user_message
            else:
                session.add(
                    WorkThreadMessage(
                        id=f"WTM-{uuid.uuid4().hex[:12]}",
                        thread_id=wt.id,
                        sender_type="user",
                        sender_name=staff.display_name,
                        content=cmd_result.redacted_user_message,
                        fact_card_json=None,
                        evidence_json=None,
                        action_confirm_json=None,
                        created_at=now,
                    )
                )
            session.add(
                WorkThreadMessage(
                    id=f"WTM-{uuid.uuid4().hex[:12]}",
                    thread_id=wt.id,
                    sender_type="ai",
                    sender_name="Wings 助手",
                    content=cmd_result.reply_text,
                    fact_card_json=(
                        cmd_result.fact_summary_card.model_dump(mode="json")
                        if cmd_result.fact_summary_card is not None
                        else None
                    ),
                    evidence_json=(
                        [ev.model_dump(mode="json") for ev in cmd_result.evidence_items]
                        if cmd_result.evidence_items
                        else None
                    ),
                    action_confirm_json=confirm_payload,
                    trace_json=trace_json,
                    created_at=ai_created_at,
                )
            )

        refreshed = await self._workspace_service().get_thread_detail(
            staff=staff, thread_id=prepared.canonical_thread_id
        )
        return WorkspaceThreadMutationResponse(thread=refreshed)

    async def _persist_thread_command_interrupted_turn(
        self,
        *,
        staff: StaffPrincipal,
        prepared: _PreparedThreadCommand,
        run: ThreadRunHandle,
        finish_reason: TraceFinishReason = "stopped",
    ) -> dict[str, Any]:
        """停止或重启排水中断业务事项指令时，独立短事务落盘半截回复与终态轨迹。"""
        now = datetime.now(tz=UTC)
        placeholder = placeholder_for_finish_reason(finish_reason)
        partial_text = run.redacted_partial_text() or placeholder
        trace_json = run.build_trace_json(finish_reason=finish_reason)

        async with self._session_factory() as session, session.begin():
            wt = (
                await session.execute(
                    select(WorkThread)
                    .where(
                        WorkThread.entity_type == prepared.entity_type,
                        WorkThread.entity_id == prepared.entity_id,
                    )
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if wt is not None:
                wt.updated_at = now
                session.add(
                    WorkThreadMessage(
                        id=f"WTM-{uuid.uuid4().hex[:12]}",
                        thread_id=wt.id,
                        sender_type="ai",
                        sender_name="Wings 助手",
                        content=partial_text,
                        fact_card_json=None,
                        evidence_json=None,
                        action_confirm_json=None,
                        trace_json=trace_json,
                        created_at=now,
                    )
                )

        refreshed = await self._workspace_service().get_thread_detail(
            staff=staff, thread_id=prepared.canonical_thread_id
        )
        is_stopped = finish_reason == "stopped"
        event: dict[str, Any] = {
            "type": "done",
            "stopped": is_stopped,
            "finish_reason": finish_reason,
            "thread": refreshed.model_dump(mode="json"),
        }
        if not is_stopped:
            event["interrupted"] = True
        return event

    async def send_thread_message(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        payload: SendThreadMessageRequest,
        on_progress: ProgressCallback | None = None,
        on_delta: DeltaCallback | None = None,
        on_step: StepEventCallback | None = None,
    ) -> WorkspaceThreadMutationResponse:
        """编排服务工单或合规预审单上的自然语言「对话即操作」指令。"""
        cleaned_content, prepared = await self._prepare_thread_command(
            staff=staff,
            thread_id=thread_id,
            raw_content=payload.content,
        )
        assert self._get_workflow_deps is not None
        assert self._thread_command_runner is not None
        deps = self._get_workflow_deps()
        trace_collector = TraceStepCollector()

        async def _capture_step(event: dict[str, Any]) -> None:
            trace_collector.record(event)
            if on_step is not None:
                await on_step(event)

        current_detail = prepared.current_detail
        cmd_result = await self._thread_command_runner(
            deps=deps,
            staff_role=staff.role,
            entity_type=prepared.entity_type,
            entity_id=prepared.entity_id,
            thread_status=current_detail.status,
            risk_level=RiskLevel(
                current_detail.risk_level
                if current_detail.risk_level in ("low", "medium", "high")
                else "medium"
            ),
            is_read_only=bool(current_detail.read_only_reason),
            read_only_reason=current_detail.read_only_reason,
            has_pending_approval=prepared.has_pending_approval,
            is_closed=prepared.is_closed,
            current_draft=prepared.current_draft,
            existing_citations=prepared.existing_citations,
            known_names=prepared.cmd_ctx.known_names,
            user_message=cleaned_content,
            history=prepared.history,
            worker_id=prepared.cmd_ctx.worker_id,
            client_id=prepared.cmd_ctx.client_id,
            city_code=prepared.cmd_ctx.city_code,
            settlement_batch_code=prepared.cmd_ctx.settlement_batch_code,
            sent_summary=prepared.sent_summary,
            thread_id=prepared.canonical_thread_id,
            staff_account_id=staff.id,
            staff_permissions=staff.permissions,
            data_scope=staff.data_scope,
            actor_role_label=staff.display_role_code,
            on_progress=on_progress,
            on_delta=on_delta,
            on_step=_capture_step,
        )
        trace_json = sanitize_trace_for_persistence(
            trace_collector.steps,
            duration_seconds=trace_collector.elapsed_seconds(),
            finish_reason="completed",
            redactor=PiiRedactor(),
            known_names=prepared.cmd_ctx.known_names,
        )
        return await self._persist_thread_command_turn(
            staff=staff,
            prepared=prepared,
            cmd_result=cmd_result,
            trace_json=trace_json,
        )

    async def prepare_thread_message_stream(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        payload: SendThreadMessageRequest,
    ) -> AsyncIterator[str]:
        """前置校验工作会话指令与并发上限、先行落盘提问，并返回解耦的 SSE 订阅流。"""
        cleaned_content, prepared = await self._prepare_thread_command(
            staff=staff,
            thread_id=thread_id,
            raw_content=payload.content,
        )
        canonical_thread_id = prepared.canonical_thread_id
        self._run_runtime.acquire_sse_slot()
        slot_reserved = False
        try:
            await self._run_runtime.reserve_slot(thread_id=canonical_thread_id, staff_id=staff.id)
            slot_reserved = True
            user_message_id = await self._ensure_wt_and_persist_command_user_msg(
                staff=staff,
                prepared=prepared,
                raw_content=cleaned_content,
            )
            assert self._get_workflow_deps is not None
            assert self._thread_command_runner is not None
            deps = self._get_workflow_deps()
            command_runner = self._thread_command_runner
            current_detail = prepared.current_detail

            async def _runner(run: ThreadRunHandle) -> None:
                async def _on_progress(text: str) -> None:
                    await run.emit_progress(text)

                async def _on_step(event: dict[str, Any]) -> None:
                    await run.emit_step(event)

                async def _on_delta(text: str) -> None:
                    await run.emit_delta(text)

                try:
                    cmd_result = await command_runner(
                        deps=deps,
                        staff_role=staff.role,
                        entity_type=prepared.entity_type,
                        entity_id=prepared.entity_id,
                        thread_status=current_detail.status,
                        risk_level=RiskLevel(
                            current_detail.risk_level
                            if current_detail.risk_level in ("low", "medium", "high")
                            else "medium"
                        ),
                        is_read_only=bool(current_detail.read_only_reason),
                        read_only_reason=current_detail.read_only_reason,
                        has_pending_approval=prepared.has_pending_approval,
                        is_closed=prepared.is_closed,
                        current_draft=prepared.current_draft,
                        existing_citations=prepared.existing_citations,
                        known_names=prepared.cmd_ctx.known_names,
                        user_message=cleaned_content,
                        history=prepared.history,
                        worker_id=prepared.cmd_ctx.worker_id,
                        client_id=prepared.cmd_ctx.client_id,
                        city_code=prepared.cmd_ctx.city_code,
                        settlement_batch_code=prepared.cmd_ctx.settlement_batch_code,
                        sent_summary=prepared.sent_summary,
                        thread_id=canonical_thread_id,
                        staff_account_id=staff.id,
                        staff_permissions=staff.permissions,
                        data_scope=staff.data_scope,
                        actor_role_label=staff.display_role_code,
                        on_progress=_on_progress,
                        on_delta=_on_delta,
                        on_step=_on_step,
                    )
                    trace_json = run.build_trace_json(finish_reason="completed")
                    resp = await self._persist_thread_command_turn(
                        staff=staff,
                        prepared=prepared,
                        cmd_result=cmd_result,
                        trace_json=trace_json,
                        existing_user_message_id=user_message_id,
                    )
                    run.terminal_status = "completed"
                    await run.emit_event(
                        {
                            "type": "done",
                            "thread": resp.thread.model_dump(mode="json"),
                        }
                    )
                except asyncio.CancelledError:
                    if run.stop_requested or run.draining_cancelled:
                        interrupt_reason: TraceFinishReason = (
                            "stopped" if run.stop_requested else "interrupted_by_restart"
                        )
                        run.terminal_status = interrupt_reason
                        try:
                            await asyncio.shield(run.flush_deltas())
                            interrupted_evt = await asyncio.shield(
                                self._persist_thread_command_interrupted_turn(
                                    staff=staff,
                                    prepared=prepared,
                                    run=run,
                                    finish_reason=interrupt_reason,
                                )
                            )
                            await asyncio.shield(run.emit_event(interrupted_evt))
                        except Exception:
                            logger.exception(
                                "Failed to persist %s command turn for thread %s",
                                interrupt_reason,
                                canonical_thread_id,
                            )
                            err_msg = (
                                "停止生成后保存进度失败，请刷新确认"
                                if interrupt_reason == "stopped"
                                else "服务更新重启时保存进度失败，请刷新确认"
                            )
                            await asyncio.shield(
                                run.emit_event({"type": "error", "message": err_msg})
                            )
                    raise
                except WingsError as exc:
                    run.terminal_status = "failed"
                    await run.emit_event({"type": "error", "message": exc.message})
                except Exception:
                    run.terminal_status = "failed"
                    logger.exception(
                        "ThreadCommand background run failed for thread %s",
                        canonical_thread_id,
                    )
                    await run.emit_event({"type": "error", "message": "处理指令中断，请稍后重试"})

            _run, subscription = await self._run_runtime.start_run(
                thread_id=canonical_thread_id,
                staff_id=staff.id,
                user_message_id=user_message_id,
                coro_factory=_runner,
                known_names=tuple(prepared.cmd_ctx.known_names),
            )
        except BaseException:
            if slot_reserved:
                await self._run_runtime.release_slot(
                    thread_id=canonical_thread_id, staff_id=staff.id
                )
            self._run_runtime.release_sse_slot()
            raise

        return stream_run_envelopes_sse(
            subscription,
            keepalive_seconds=self._keepalive_seconds,
            on_close=self._run_runtime.release_sse_slot,
        )

    async def _resolve_ledger_action(
        self,
        *,
        staff: StaffPrincipal,
        detail: WorkThreadDetail,
        confirm_id: str,
        payload: ResolveThreadActionRequest,
    ) -> bool:
        """锁定会话消息并原子执行、拒绝或取消拟议动作。"""
        async with self._session_factory() as session, session.begin():
            thread = await session.scalar(
                select(WorkThread).where(WorkThread.id == detail.id).with_for_update()
            )
            if thread is None:
                return False
            message = await session.scalar(
                select(WorkThreadMessage)
                .where(
                    WorkThreadMessage.thread_id == detail.id,
                    WorkThreadMessage.action_confirm_json["id"].as_string() == confirm_id,
                    WorkThreadMessage.action_confirm_json["kind"].as_string() == "ledger_write",
                )
                .with_for_update()
            )
            if message is None or message.action_confirm_json is None:
                return False
            if thread.category == "Copilot" and thread.owner_staff_id != staff.id:
                raise AuthorizationError("无权操作此工作会话")
            if detail.read_only_reason:
                raise AuthorizationError(detail.read_only_reason)

            card = dict(message.action_confirm_json)
            proposal = ActionProposalPayload.model_validate(card.get("proposal"))
            if not proposal.can_view(staff.data_scope) and (
                payload.action != "approve" or card.get("resolved")
            ):
                raise AuthorizationError("当前数据域范围未覆盖台账目标")
            if card.get("resolved"):
                if card.get("status") == _LEDGER_ACTION_STATUSES[payload.action]:
                    return True
                raise IdempotencyConflictError("该拟议动作已处理")
            if payload.action == "approve":
                if self._policy_gate is None:
                    raise ServiceUnavailableError("台账审批执行服务不可用")
                result, final_args = await self._policy_gate.execute_approved(
                    tool_name=proposal.tool_name,
                    ctx=ToolExecutionContext(
                        trust_scope=CallerTrustScope.INTERNAL_STAFF,
                        staff_account_id=staff.id,
                        staff_permissions=staff.permissions,
                        actor_role=staff.role,
                        actor_role_label=staff.display_role_code,
                        data_scope=staff.data_scope,
                        work_item_type=detail.entity_type if detail.entity_id else None,
                        work_item_id=detail.entity_id,
                        thread_id=thread.id,
                        initiated_by_actor_type="internal_staff",
                        initiated_by_actor_id=card.get("_proposed_by_staff_id"),
                    ),
                    session=session,
                    proposal_id=proposal.proposal_id,
                    precondition_snapshot=proposal.precondition_snapshot,
                    original_arguments=proposal.arguments,
                    edited_fields=payload.edited_fields,
                    decision_note=payload.decision_note,
                )
                card["proposal"] = proposal.model_copy(
                    update={
                        "arguments": PiiRedactor().redact_payload(final_args),
                        "high_impact_flags": result.applied_high_impact_flags,
                        "preview": proposal.preview
                        | {key: result.data[key] for key in proposal.preview if key in result.data},
                    }
                ).model_dump(mode="json")
                card["execution_result"] = result.data
                card["success_message"] = "台账已更新"
            elif payload.edited_fields:
                raise DomainValidationError("仅批准动作可提交拟议动作改参")

            card.update(resolved=True, status=_LEDGER_ACTION_STATUSES[payload.action])
            message.action_confirm_json = card
            thread.updated_at = datetime.now(UTC)
            return True

    async def confirm_thread_action(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        confirm_id: str,
        payload: ResolveThreadActionRequest | None = None,
    ) -> WorkspaceThreadMutationResponse:
        """执行台账拟议动作或既有工作会话确认动作。"""
        workspace_service = self._workspace_service()
        current_detail = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)
        decision = payload or ResolveThreadActionRequest()
        if await self._resolve_ledger_action(
            staff=staff, detail=current_detail, confirm_id=confirm_id, payload=decision
        ):
            refreshed = await workspace_service.get_thread_detail(
                staff=staff, thread_id=current_detail.id
            )
            return WorkspaceThreadMutationResponse(thread=refreshed)
        if decision.action != "approve" or decision.edited_fields:
            raise EntityNotFoundError(f"Confirmation action '{confirm_id}' not found")
        if (
            current_detail.category == "Copilot"
            or current_detail.entity_type not in ("Ticket", "ComplianceReview")
            or not current_detail.entity_id
        ):
            raise InvalidOperationError("自由对话不支持确认卡片操作")
        if current_detail.read_only_reason:
            raise AuthorizationError(current_detail.read_only_reason)

        entity_type: Literal["Ticket", "ComplianceReview"] = (
            "Ticket" if current_detail.entity_type == "Ticket" else "ComplianceReview"
        )
        entity_id = current_detail.entity_id
        canonical_thread_id = current_detail.id

        async with self._session_factory() as session:
            wt = (
                await session.execute(
                    select(WorkThread).where(
                        WorkThread.entity_type == entity_type,
                        WorkThread.entity_id == entity_id,
                    )
                )
            ).scalar_one_or_none()
            if wt is None:
                raise EntityNotFoundError(f"Confirmation action '{confirm_id}' not found")
            wt_msgs = (
                (
                    await session.execute(
                        select(WorkThreadMessage).where(WorkThreadMessage.thread_id == wt.id)
                    )
                )
                .scalars()
                .all()
            )
            target_msg: WorkThreadMessage | None = None
            for msg in wt_msgs:
                if (
                    isinstance(msg.action_confirm_json, dict)
                    and msg.action_confirm_json.get("id") == confirm_id
                ):
                    target_msg = msg
                    break

            if target_msg is None or not isinstance(target_msg.action_confirm_json, dict):
                raise EntityNotFoundError(f"Confirmation action '{confirm_id}' not found")
            if bool(target_msg.action_confirm_json.get("resolved")):
                raise IdempotencyConflictError("该操作已确认执行，请勿重复提交")

            confirm_data = dict(target_msg.action_confirm_json)
            kind = str(confirm_data.get("kind") or "")
            meta = cast(
                dict[str, Any],
                confirm_data.get("_meta") if isinstance(confirm_data.get("_meta"), dict) else {},
            )

            latest_appr = (
                (
                    await session.execute(
                        select(ApprovalRequest)
                        .where(
                            ApprovalRequest.entity_type == entity_type,
                            ApprovalRequest.entity_id == entity_id,
                        )
                        .order_by(ApprovalRequest.turn_no.desc(), ApprovalRequest.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )

        hitl_service = HitlApprovalService(
            session_factory=self._session_factory,
            work_item_registry=self._work_item_registry,
        )
        now = datetime.now(tz=UTC)
        sys_msg_id: str
        sys_msg_text: str
        next_wt_status: str
        next_assigned_role: str | None = None
        next_risk_level: str | None = None

        if kind == "takeover":
            if latest_appr is None:
                raise IdempotencyConflictError("当前事项没有待确认的人工审批单")
            appr_resp = await hitl_service.execute_approval_action(
                approval_id=latest_appr.id,
                actor_role=staff.role,
                staff=staff,
                payload=ApprovalActionRequest(
                    action=ApprovalAction.REJECT_AND_TAKEOVER,
                    decision_note=str(meta.get("decision_note") or "对话指令触发人工接管"),
                    finalize_takeover=False,
                ),
            )
            now = appr_resp.decided_at or now
            sys_msg_id = f"sys-{appr_resp.audit_event_id}"
            sys_msg_text = "已确认人工接管，AI 拟议草稿已终止，请由人工专员继续跟进"
            next_wt_status = "human_takeover"
            next_assigned_role = appr_resp.assigned_role.value
            next_risk_level = appr_resp.risk_level.value
        elif kind == "amend":
            amended_reply = str(meta.get("amended_reply") or "").strip()
            reason = str(meta.get("reason") or "对话指令追加更正说明").strip()
            if not amended_reply:
                raise DomainValidationError("追加更正内容不能为空")
            amend_resp = await hitl_service.reopen_and_amend(
                raw_entity_type=entity_type,
                entity_id=entity_id,
                actor_role=staff.role,
                staff=staff,
                payload=ReopenAmendRequest(
                    reason=reason,
                    amended_reply=amended_reply,
                    finalize_after_amend=True,
                ),
            )
            sys_msg_id = (
                f"sys-{amend_resp.outbound_message_id}"
                if amend_resp.outbound_message_id
                else f"sys-{amend_resp.audit_event_id}"
            )
            sys_msg_text = "已追加发出更正说明并完成 Append-Only 存证留痕"
            next_wt_status = "resolved"
        else:
            raise DomainValidationError(f"不支持的确认动作类型: '{kind}'")

        async with self._session_factory() as session, session.begin():
            locked_wt = (
                await session.execute(
                    select(WorkThread).where(WorkThread.id == wt.id).with_for_update()
                )
            ).scalar_one()
            locked_msg = (
                await session.execute(
                    select(WorkThreadMessage)
                    .where(WorkThreadMessage.id == target_msg.id)
                    .with_for_update()
                )
            ).scalar_one()

            updated_confirm = dict(locked_msg.action_confirm_json or {})
            updated_confirm["resolved"] = True
            locked_msg.action_confirm_json = updated_confirm

            locked_wt.status = next_wt_status
            if next_assigned_role is not None:
                locked_wt.assigned_role = next_assigned_role
            if next_risk_level is not None:
                locked_wt.risk_level = next_risk_level
            locked_wt.updated_at = now

            existing_sys = (
                await session.execute(
                    select(WorkThreadMessage).where(WorkThreadMessage.id == sys_msg_id)
                )
            ).scalar_one_or_none()
            if existing_sys is None:
                session.add(
                    WorkThreadMessage(
                        id=sys_msg_id,
                        thread_id=locked_wt.id,
                        sender_type="system",
                        sender_name="系统",
                        content=sys_msg_text,
                        created_at=now,
                    )
                )

        refreshed = await workspace_service.get_thread_detail(
            staff=staff, thread_id=canonical_thread_id
        )
        return WorkspaceThreadMutationResponse(thread=refreshed)

    async def prepare_stream(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
    ) -> AsyncIterator[str]:
        """校验权限并返回产出精简进度与最终详情的 SSE 流。"""
        workspace_service = self._workspace_service()
        initial_detail = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)

        entity_type = initial_detail.entity_type
        entity_id = initial_detail.entity_id
        if entity_type not in ("Ticket", "ComplianceReview") or not entity_id:
            return self._stream_completed(initial_detail)

        plugin = self._require_workspace_plugin(entity_type)

        async with self._session_factory() as session, session.begin():
            if not await plugin.is_processing(session, entity_id):
                return self._stream_completed(initial_detail)
            claimed = (
                await plugin.claim_turn_for_run(
                    session,
                    work_item_id=entity_id,
                    turn_no=None,
                    strict_ag_ui=False,
                )
                if self._get_workflow_deps is not None
                else None
            )

        if claimed is not None:
            return self._stream_driven_run(
                staff=staff,
                thread_id=initial_detail.id,
                plugin=plugin,
                entity_id=entity_id,
                turn_no=claimed.turn_no,
            )
        return self._stream_poll_until_settled(
            staff=staff,
            thread_id=initial_detail.id,
            plugin=plugin,
            entity_id=entity_id,
        )

    async def _stream_completed(self, detail: WorkThreadDetail) -> AsyncIterator[str]:
        yield format_sse_frame({"type": "done", "thread": detail.model_dump(mode="json")})

    async def _stream_driven_run(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        plugin: WorkItemWorkspacePlugin,
        entity_id: str,
        turn_no: int,
    ) -> AsyncIterator[str]:
        assert self._get_workflow_deps is not None
        deps = self._get_workflow_deps()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        last_line: str | None = None

        async def _on_ag_ui_event(raw_event: dict[str, Any]) -> None:
            nonlocal last_line
            line = translate_ag_ui_event_to_progress(
                raw_event, entity_type=plugin.work_item_type
            )
            if line and line != last_line:
                last_line = line
                await queue.put({"type": "progress", "text": line})

        async def _drive() -> None:
            try:
                await plugin.execute_turn(
                    deps=deps,
                    work_item_id=entity_id,
                    turn_no=turn_no,
                    on_ag_ui_event=_on_ag_ui_event,
                )
                refreshed = await self._workspace_service().get_thread_detail(
                    staff=staff, thread_id=thread_id
                )
                await queue.put({"type": "done", "thread": refreshed.model_dump(mode="json")})
            except Exception:
                await queue.put({"type": "error", "message": "核查进度获取失败，请刷新重试。"})
            finally:
                await queue.put(None)

        task = asyncio.create_task(_drive())
        try:
            async for chunk in stream_ag_ui_sse(queue, keepalive_seconds=self._keepalive_seconds):
                yield chunk
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            elif not task.cancelled():
                task.exception()

    async def _stream_poll_until_settled(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        plugin: WorkItemWorkspacePlugin,
        entity_id: str,
    ) -> AsyncIterator[str]:
        yield format_sse_frame({"type": "progress", "text": "正在核查业务台账与合规规则…"})
        workspace_service = self._workspace_service()
        for _ in range(120):
            async with self._session_factory() as session:
                still_processing = await plugin.is_processing(session, entity_id)
            if not still_processing:
                break
            await asyncio.sleep(0.25)

        refreshed = await workspace_service.get_thread_detail(staff=staff, thread_id=thread_id)
        yield format_sse_frame({"type": "done", "thread": refreshed.model_dump(mode="json")})
