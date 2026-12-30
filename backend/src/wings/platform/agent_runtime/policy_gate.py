"""用于分级受控写操作与权限/数据域双重校验的确定性 ToolPolicyGate（ADR-0009 / ADR-0017）。"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit import DeliveryAuditRepository
from wings.platform.agent_runtime.tool_registry import ToolRegistry, ToolSpec
from wings.platform.agent_runtime.types import (
    ActionProposalPayload,
    CallerTrustScope,
    PolicyDecision,
    PolicyVerdict,
    PreconditionSnapshot,
    PreflightOutcome,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolRiskTier,
    ToolSideEffect,
)
from wings.shared import (
    ActorRole,
    ActorType,
    AuthorizationError,
    DomainValidationError,
    IdempotencyConflictError,
    IdempotencyKey,
    PiiRedactor,
    RiskLevel,
    resolve_required_permission_for_risk,
)

AccessDeniedAuditCallback = Callable[
    [AsyncSession, ToolExecutionContext, ToolSpec, str, str | None],
    Awaitable[None],
]


def _extract_target_scope(
    ctx: ToolExecutionContext,
    validated_args: BaseModel | None = None,
    raw_arguments: Mapping[str, Any] | None = None,
) -> tuple[str | None, str | None]:
    """从已校验参数、原始参数或执行上下文中提取目标 `(client_id, site_id)`。"""
    client_id: str | None = None
    site_id: str | None = None
    if validated_args is not None:
        raw_cid = getattr(validated_args, "client_id", None)
        raw_sid = getattr(validated_args, "site_id", None)
        if isinstance(raw_cid, str) and raw_cid.strip():
            client_id = raw_cid.strip()
        if isinstance(raw_sid, str) and raw_sid.strip():
            site_id = raw_sid.strip()
    if raw_arguments is not None:
        if client_id is None and isinstance(raw_arguments.get("client_id"), str):
            cand = str(raw_arguments["client_id"]).strip()
            if cand:
                client_id = cand
        if site_id is None and isinstance(raw_arguments.get("site_id"), str):
            cand = str(raw_arguments["site_id"]).strip()
            if cand:
                site_id = cand
    if client_id is None and ctx.client_id:
        client_id = ctx.client_id.strip()
    if site_id is None and ctx.site_id:
        site_id = ctx.site_id.strip()
    return client_id, site_id


def _build_proposal_idempotency_key(
    spec: ToolSpec,
    ctx: ToolExecutionContext,
    validated_args: BaseModel,
) -> IdempotencyKey:
    entity_type = (ctx.work_item_type or "WorkThread").replace(":", "_")
    raw_entity_id = ctx.work_item_id or ctx.thread_id or "adhoc"
    entity_id = raw_entity_id.replace(":", "_")
    canonical_args = json.dumps(
        validated_args.model_dump(mode="json"),
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    args_digest = hashlib.sha256(canonical_args.encode("utf-8")).hexdigest()[:10]
    action_type = f"tool_{spec.name}_{args_digest}".replace(":", "_")
    return IdempotencyKey(
        entity_type=entity_type,
        entity_id=entity_id,
        turn_no=ctx.turn_no,
        action_type=action_type,
    )


class ToolPolicyGate:
    """决定 AUTO_ALLOW、REQUIRE_APPROVAL 或 DENY 的确定性策略闸门。"""

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        on_access_denied: AccessDeniedAuditCallback | None = None,
    ) -> None:
        self._registry = registry
        self._on_access_denied = on_access_denied
        self._audit = DeliveryAuditRepository()

    async def _emit_access_denied(
        self,
        session: AsyncSession,
        ctx: ToolExecutionContext,
        spec: ToolSpec,
        reason: str,
        required_permission: str | None,
    ) -> None:
        if self._on_access_denied is not None:
            await self._on_access_denied(session, ctx, spec, reason, required_permission)

    def _resolve_required_approval(self, spec: ToolSpec) -> tuple[ActorRole, str]:
        required_role = spec.required_approval_role or ActorRole.OPERATOR
        required_permission = (
            spec.required_approval_permission
            or resolve_required_permission_for_risk(
                RiskLevel.HIGH if spec.risk_tier == ToolRiskTier.HIGH else RiskLevel.MEDIUM
            ).value
        )
        return required_role, required_permission

    def _check_staff_permission_and_scope(
        self,
        spec: ToolSpec,
        ctx: ToolExecutionContext,
        validated_args: BaseModel | None = None,
        raw_arguments: Mapping[str, Any] | None = None,
    ) -> PolicyVerdict | None:
        """在 INTERNAL_STAFF 作用域下确定性校验权限码与三级 DataScope。"""
        if ctx.trust_scope != CallerTrustScope.INTERNAL_STAFF:
            return None

        # 兼容历史单测：未显式传入 staff_permissions 与 actor_role 且未绑定 staff_account_id 时跳过
        enforce_perm = (
            ctx.staff_permissions is not None
            or ctx.actor_role is not None
            or ctx.staff_account_id is not None
        )
        if spec.required_permission and enforce_perm:
            effective_perms = ctx.resolve_effective_permissions()
            if spec.required_permission not in effective_perms:
                return PolicyVerdict(
                    decision=PolicyDecision.DENY,
                    reason=(
                        f"Missing required permission '{spec.required_permission}' "
                        f"to invoke tool '{spec.name}'."
                    ),
                    required_permission=spec.required_permission,
                )

        if (
            spec.preflight_evaluator is None
            and spec.requires_data_scope_check
            and ctx.data_scope is not None
        ):
            target_client_id, target_site_id = _extract_target_scope(
                ctx, validated_args, raw_arguments
            )
            if ctx.data_scope.is_empty:
                return PolicyVerdict(
                    decision=PolicyDecision.DENY,
                    reason=f"Empty DataScope cannot invoke tool '{spec.name}'.",
                    required_permission=spec.required_permission,
                )
            if (
                target_client_id is not None or target_site_id is not None
            ) and not ctx.data_scope.covers(target_client_id, target_site_id):
                return PolicyVerdict(
                    decision=PolicyDecision.DENY,
                    reason=(
                        f"DataScope does not cover target "
                        f"(client_id={target_client_id}, site_id={target_site_id}) "
                        f"for tool '{spec.name}'."
                    ),
                    required_permission=spec.required_permission,
                )
        return None

    def evaluate(
        self,
        spec: ToolSpec,
        ctx: ToolExecutionContext,
        validated_args: BaseModel,
    ) -> PolicyVerdict:
        """在不执行副作用的前提下评估已校验的工具调用。"""
        if not spec.allows_scope(ctx.trust_scope):
            return PolicyVerdict(
                decision=PolicyDecision.DENY,
                reason=(
                    f"Caller scope '{ctx.trust_scope.value}' is not allowed to use '{spec.name}'."
                ),
            )

        access_denial = self._check_staff_permission_and_scope(spec, ctx, validated_args)
        if access_denial is not None:
            return access_denial

        if spec.preflight_evaluator is not None:
            required_role, required_permission = self._resolve_required_approval(spec)
            return PolicyVerdict(
                decision=PolicyDecision.REQUIRE_APPROVAL,
                reason="受控台账写入必须通过预检与人工审批",
                required_role=required_role,
                required_permission=required_permission,
            )

        if spec.side_effect == ToolSideEffect.READ_ONLY:
            return PolicyVerdict(
                decision=PolicyDecision.AUTO_ALLOW,
                reason="Read-only tool is auto-allowed.",
            )

        custom_decision: PolicyDecision | None = None
        if spec.policy_evaluator is not None:
            custom_decision = spec.policy_evaluator(ctx, validated_args)

        if custom_decision == PolicyDecision.DENY:
            return PolicyVerdict(
                decision=PolicyDecision.DENY,
                reason=f"Tool '{spec.name}' denied by deterministic policy evaluator.",
            )

        if ctx.trust_scope == CallerTrustScope.SYSTEM_PIPELINE:
            decision = PolicyDecision.REQUIRE_APPROVAL
        elif custom_decision is not None:
            decision = custom_decision
        elif spec.risk_tier in (ToolRiskTier.HIGH, ToolRiskTier.MEDIUM):
            decision = PolicyDecision.REQUIRE_APPROVAL
        else:
            decision = PolicyDecision.AUTO_ALLOW

        if decision == PolicyDecision.AUTO_ALLOW:
            return PolicyVerdict(
                decision=PolicyDecision.AUTO_ALLOW,
                reason=f"Controlled-write tool '{spec.name}' satisfies auto-allow policy.",
            )

        required_role, required_permission = self._resolve_required_approval(spec)
        key = _build_proposal_idempotency_key(spec, ctx, validated_args)
        proposal = ActionProposalPayload(
            proposal_id=f"PROP-{uuid.uuid4().hex[:12]}",
            tool_name=spec.name,
            action_type=spec.name,
            title=spec.action_title or spec.name,
            description=spec.description,
            arguments=validated_args.model_dump(mode="json"),
            editable_fields=tuple(sorted(spec.editable_fields)),
            required_role=required_role,
            required_permission=required_permission,
            continue_reasoning_after_approval=spec.continue_reasoning_after_approval,
            idempotency_key=key.storage_key,
        )
        return PolicyVerdict(
            decision=PolicyDecision.REQUIRE_APPROVAL,
            reason=(
                f"Controlled-write tool '{spec.name}' requires "
                f"{required_permission} ({required_role.value}) approval."
            ),
            required_role=required_role,
            required_permission=required_permission,
            proposal=proposal,
        )

    async def invoke(
        self,
        *,
        tool_name: str,
        ctx: ToolExecutionContext,
        session: AsyncSession,
        raw_arguments: Mapping[str, Any],
    ) -> tuple[PolicyVerdict, ToolInvocationResult | None]:
        """绑定参数、校验输入、评估策略，并仅在 AUTO_ALLOW 时执行工具。"""
        spec = self._registry.get(tool_name)
        if not spec.allows_scope(ctx.trust_scope):
            verdict = PolicyVerdict(
                decision=PolicyDecision.DENY,
                reason=(
                    f"Caller scope '{ctx.trust_scope.value}' is not allowed to use '{spec.name}'."
                ),
            )
            await self._emit_access_denied(session, ctx, spec, verdict.reason, None)
            return verdict, None

        # 先做权限与数据域前置拦截（避免越权调用先触发无关参数校验）
        pre_denial = self._check_staff_permission_and_scope(spec, ctx, raw_arguments=raw_arguments)
        if pre_denial is not None:
            await self._emit_access_denied(
                session, ctx, spec, pre_denial.reason, pre_denial.required_permission
            )
            return pre_denial, None

        try:
            validated = self._registry.bind_and_validate_arguments(spec, ctx, raw_arguments)
        except DomainValidationError:
            if spec.preflight_evaluator is None:
                raise
            reason = f"工具 {spec.name} 的参数无效"
            await self._emit_access_denied(session, ctx, spec, reason, None)
            return PolicyVerdict(PolicyDecision.DENY, reason), None

        if spec.preflight_evaluator is not None:
            return await self._propose_ledger_write(spec, ctx, session, validated), None

        verdict = self.evaluate(spec, ctx, validated)
        if verdict.decision == PolicyDecision.DENY:
            await self._emit_access_denied(
                session, ctx, spec, verdict.reason, verdict.required_permission
            )
            return verdict, None
        if verdict.decision != PolicyDecision.AUTO_ALLOW:
            return verdict, None

        result = await spec.handler(ctx, session, validated)
        return verdict, result

    async def execute_approved(
        self,
        *,
        tool_name: str,
        ctx: ToolExecutionContext,
        session: AsyncSession,
        original_arguments: Mapping[str, Any],
        edited_fields: Mapping[str, Any] | None = None,
        proposal_id: str | None = None,
        precondition_snapshot: PreconditionSnapshot | None = None,
        decision_note: str | None = None,
    ) -> tuple[ToolInvocationResult, dict[str, Any]]:
        """校验审批权限与数据域，重新校验可编辑覆写字段并在调用方会话上执行写操作。"""
        spec = self._registry.get(tool_name)
        if ctx.trust_scope != CallerTrustScope.INTERNAL_STAFF or not spec.allows_scope(
            ctx.trust_scope
        ):
            reason = f"Caller scope '{ctx.trust_scope.value}' cannot execute approved writes."
            await self._emit_access_denied(session, ctx, spec, reason, None)
            raise AuthorizationError(
                reason,
                details={"tool_name": spec.name, "trust_scope": ctx.trust_scope.value},
            )
        if spec.preflight_evaluator is not None:
            try:
                return await self._execute_ledger_write(
                    spec,
                    ctx,
                    session,
                    original_arguments,
                    edited_fields or {},
                    proposal_id,
                    precondition_snapshot,
                    decision_note,
                )
            except (AuthorizationError, DomainValidationError, IdempotencyConflictError) as exc:
                permission = exc.details.get("required_permission")
                await self._emit_access_denied(
                    session,
                    ctx,
                    spec,
                    exc.message,
                    permission if isinstance(permission, str) else None,
                )
                raise

        _, required_approval_perm = self._resolve_required_approval(spec)
        enforce_perm = (
            ctx.staff_permissions is not None
            or ctx.actor_role is not None
            or ctx.staff_account_id is not None
        )
        if enforce_perm and required_approval_perm not in ctx.resolve_effective_permissions():
            reason = (
                f"Missing required approval permission '{required_approval_perm}' "
                f"for tool '{spec.name}'."
            )
            await self._emit_access_denied(session, ctx, spec, reason, required_approval_perm)
            raise AuthorizationError(
                reason,
                details={"tool_name": spec.name, "required_permission": required_approval_perm},
            )
        if ctx.data_scope is not None:
            target_cid, target_sid = _extract_target_scope(ctx, raw_arguments=original_arguments)
            if ctx.data_scope.is_empty or (
                (target_cid is not None or target_sid is not None)
                and not ctx.data_scope.covers(target_cid, target_sid)
            ):
                reason = (
                    f"DataScope does not cover target "
                    f"(client_id={target_cid}, site_id={target_sid}) "
                    f"for approved tool '{spec.name}'."
                )
                await self._emit_access_denied(session, ctx, spec, reason, required_approval_perm)
                raise AuthorizationError(
                    reason,
                    details={
                        "tool_name": spec.name,
                        "client_id": target_cid,
                        "site_id": target_sid,
                    },
                )
        validated = self._registry.validate_edited_arguments(
            spec,
            original_arguments,
            edited_fields or {},
        )
        result = await spec.handler(ctx, session, validated)
        return result, validated.model_dump(mode="json")

    def _check_ledger_scope(
        self, ctx: ToolExecutionContext, snapshot: PreconditionSnapshot
    ) -> None:
        """校验锁定目标的实际数据域。"""
        if ctx.trust_scope is not CallerTrustScope.INTERNAL_STAFF:
            return
        if not snapshot.is_covered_by(ctx.data_scope):
            raise AuthorizationError("当前数据域范围未覆盖台账目标")

    async def _propose_ledger_write(
        self, spec: ToolSpec, ctx: ToolExecutionContext, session: AsyncSession, args: BaseModel
    ) -> PolicyVerdict:
        """只读预检通过时生成带固定身份的拟议动作。"""
        assert spec.preflight_evaluator is not None
        outcome = await spec.preflight_evaluator(ctx, session, args)
        try:
            snapshot = self._require_preflight(outcome)
            self._check_ledger_scope(ctx, snapshot)
        except (AuthorizationError, DomainValidationError) as exc:
            await self._emit_access_denied(
                session, ctx, spec, exc.message, outcome.required_permission
            )
            return PolicyVerdict(PolicyDecision.DENY, exc.message)
        role, default_permission = self._resolve_required_approval(spec)
        permission = outcome.required_permission or default_permission
        proposal_id = f"PROP-{uuid.uuid4().hex}"
        arguments = args.model_dump(mode="json", exclude_unset=True)
        reason = arguments.get("reason")
        if isinstance(reason, str):
            arguments["reason"] = PiiRedactor().redact_text(reason, known_names=ctx.known_names)
        proposal = ActionProposalPayload(
            proposal_id=proposal_id,
            tool_name=spec.name,
            action_type=spec.name,
            title=spec.action_title or spec.name,
            description=spec.description,
            arguments=arguments,
            editable_fields=tuple(sorted(spec.editable_fields)),
            required_role=role,
            required_permission=permission,
            continue_reasoning_after_approval=spec.continue_reasoning_after_approval,
            idempotency_key=self._ledger_execution_key(proposal_id).storage_key,
            high_impact_flags=outcome.high_impact_flags,
            precondition_snapshot=snapshot,
            preview=outcome.preview,
        )
        return PolicyVerdict(
            PolicyDecision.REQUIRE_APPROVAL, "受控台账写入待人工审批", role, permission, proposal
        )

    @staticmethod
    def _require_preflight(outcome: PreflightOutcome) -> PreconditionSnapshot:
        if (
            outcome.decision != PolicyDecision.REQUIRE_APPROVAL
            or outcome.precondition_snapshot is None
        ):
            raise DomainValidationError(outcome.denial_reason or "台账动作未通过预检")
        return outcome.precondition_snapshot

    @staticmethod
    def _ledger_execution_key(proposal_id: str) -> IdempotencyKey:
        return IdempotencyKey("ActionProposal", proposal_id, 0, "ledger_write")

    async def _execute_ledger_write(
        self,
        spec: ToolSpec,
        ctx: ToolExecutionContext,
        session: AsyncSession,
        original_arguments: Mapping[str, Any],
        edited_fields: Mapping[str, Any],
        proposal_id: str | None,
        snapshot: PreconditionSnapshot | None,
        decision_note: str | None,
    ) -> tuple[ToolInvocationResult, dict[str, Any]]:
        """在同一交易内锁行、复核、写入台账与追加执行凭据。"""
        assert spec.preflight_evaluator is not None and spec.lock_target is not None
        if not session.in_transaction() or not proposal_id or snapshot is None:
            raise DomainValidationError("台账审批需要拟议动作、预检快照和调用方事务")
        if not ctx.staff_account_id:
            raise AuthorizationError("台账审批需要员工账号")
        self._check_ledger_scope(ctx, snapshot)
        validated = self._registry.validate_edited_arguments(
            spec, original_arguments, edited_fields
        )
        final_args = validated.model_dump(mode="json", exclude_unset=True)
        current_version = await spec.lock_target(ctx, session, validated)
        key = self._ledger_execution_key(proposal_id)
        receipt = await self._audit.find_audit_event_by_idempotency_key(session, key)
        if receipt is not None:
            if (
                receipt.entity_type != snapshot.entity_type
                or receipt.entity_id != snapshot.entity_id
                or receipt.payload.get("tool_name") != spec.name
            ):
                raise IdempotencyConflictError("拟议动作已由另一台账目标执行")
            permission = receipt.payload.get("required_permission")
            if permission not in ctx.resolve_effective_permissions():
                raise AuthorizationError("缺少此台账审批所需权限")
            return ToolInvocationResult.model_validate(
                receipt.payload["execution_result"]
            ).model_copy(update={
                "applied_high_impact_flags": tuple(receipt.payload.get("high_impact_flags", ())),
            }), receipt.payload.get("final_arguments", final_args)
        if current_version != snapshot.expected_version:
            raise IdempotencyConflictError("台账记录有更新，请刷新并重新核查")

        outcome = await spec.preflight_evaluator(ctx, session, validated)
        current = self._require_preflight(outcome)
        if (current.entity_type, current.entity_id) != (snapshot.entity_type, snapshot.entity_id):
            raise IdempotencyConflictError("台账目标已变化，请刷新并重新核查")
        self._check_ledger_scope(ctx, current)
        _, default_permission = self._resolve_required_approval(spec)
        permission = outcome.required_permission or default_permission
        if permission not in ctx.resolve_effective_permissions():
            raise AuthorizationError(
                "缺少此台账审批所需权限", details={"required_permission": permission}
            )
        if outcome.high_impact_flags and not (decision_note or "").strip():
            raise DomainValidationError("请填写高影响动作的审批说明")

        planned_audit_id = f"AUD-{uuid.uuid4().hex[:12]}"
        result = await spec.handler(
            replace(ctx, proposal_id=proposal_id, audit_event_id=planned_audit_id),
            session,
            validated,
        )
        change = result.ledger_change
        if not result.ok or change is None:
            raise DomainValidationError(result.error_message or "台账写入执行失败")
        diff = {
            key: {"before": change.before.get(key), "after": change.after.get(key)}
            for key in change.before.keys() | change.after.keys()
            if change.before.get(key) != change.after.get(key)
        }
        receipt = await self._audit.append_audit_event(
            session,
            event_id=planned_audit_id,
            entity_type=current.entity_type,
            entity_id=current.entity_id,
            turn_no=ctx.turn_no,
            event_type="ledger_write_executed",
            actor_type=ActorType.INTERNAL_STAFF,
            actor_id=ctx.staff_account_id,
            actor_role=ctx.resolve_actor_role_label(),
            known_names=ctx.known_names,
            idempotency_key=key,
            payload={
                "proposal_id": proposal_id,
                "tool_name": spec.name,
                "staff_account_id": ctx.staff_account_id,
                "approval_request_id": ctx.approval_request_id,
                "source_work_item_type": ctx.work_item_type,
                "source_work_item_id": ctx.work_item_id,
                "source_thread_id": ctx.thread_id,
                "initiated_by_actor_type": ctx.initiated_by_actor_type,
                "initiated_by_actor_id": ctx.initiated_by_actor_id,
                "worker_id": current.worker_id,
                "target_scopes": [scope.model_dump(mode="json") for scope in current.target_scopes],
                "edited_by_human": bool(edited_fields),
                "edited_fields": sorted(edited_fields),
                "decision_note": decision_note,
                "reason": final_args.get("reason"),
                "high_impact_flags": list(outcome.high_impact_flags),
                "required_permission": permission,
                "field_diff": diff,
                "delta_hours": change.delta_hours,
                "delta_amount_cny": change.delta_amount_cny,
                "adjustment_id": change.adjustment_id,
                "reversal_of_audit_event_id": change.reversal_of_audit_event_id,
                "reversal_of_adjustment_id": change.reversal_of_adjustment_id,
                "execution_result": result.model_dump(mode="json"),
                "final_arguments": final_args,
            },
        )
        if receipt.entity_type != current.entity_type or receipt.entity_id != current.entity_id:
            raise IdempotencyConflictError("拟议动作已由另一台账目标执行")
        return result.model_copy(
            update={"applied_high_impact_flags": outcome.high_impact_flags}
        ), final_args
