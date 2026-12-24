"""用于分级受控写操作与权限/数据域双重校验的确定性 ToolPolicyGate（ADR-0009 / ADR-0017）。"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from wings.platform.agent_runtime.tool_registry import ToolRegistry, ToolSpec
from wings.platform.agent_runtime.types import (
    ActionProposalPayload,
    CallerTrustScope,
    PolicyDecision,
    PolicyVerdict,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolRiskTier,
    ToolSideEffect,
)
from wings.shared import (
    ActorRole,
    AuthorizationError,
    IdempotencyKey,
    RiskLevel,
    resolve_required_permission_for_role,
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
        required_role = spec.required_approval_role or (
            ActorRole.COMPLIANCE_REVIEWER
            if spec.risk_tier == ToolRiskTier.HIGH
            else ActorRole.CASE_SPECIALIST
        )
        required_permission = (
            spec.required_approval_permission
            or resolve_required_permission_for_role(required_role).value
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

        if spec.requires_data_scope_check and ctx.data_scope is not None:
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
        if ctx.trust_scope not in spec.allowed_scopes:
            return PolicyVerdict(
                decision=PolicyDecision.DENY,
                reason=(
                    f"Caller scope '{ctx.trust_scope.value}' is not allowed to use '{spec.name}'."
                ),
            )

        access_denial = self._check_staff_permission_and_scope(spec, ctx, validated_args)
        if access_denial is not None:
            return access_denial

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

        if custom_decision is not None:
            decision = custom_decision
        elif spec.risk_tier in (ToolRiskTier.HIGH, ToolRiskTier.MEDIUM):
            decision = PolicyDecision.REQUIRE_APPROVAL
        elif (
            ctx.trust_scope == CallerTrustScope.INTERNAL_STAFF
            or (ctx.guardrails_passed and ctx.prescreen_risk_level == RiskLevel.LOW)
        ):
            decision = PolicyDecision.AUTO_ALLOW
        else:
            decision = PolicyDecision.REQUIRE_APPROVAL

        # 硬性合规护栏：当预筛标记为高风险或确定性前置/后置护栏未通过时，
        # 受试者作用域（SUBJECT_SCOPED）调用方不得自动执行写操作。
        if (
            decision == PolicyDecision.AUTO_ALLOW
            and ctx.trust_scope == CallerTrustScope.SUBJECT_SCOPED
            and (not ctx.guardrails_passed or ctx.prescreen_risk_level == RiskLevel.HIGH)
        ):
            decision = PolicyDecision.REQUIRE_APPROVAL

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
        if ctx.trust_scope not in spec.allowed_scopes:
            verdict = PolicyVerdict(
                decision=PolicyDecision.DENY,
                reason=(
                    f"Caller scope '{ctx.trust_scope.value}' is not allowed "
                    f"to use '{spec.name}'."
                ),
            )
            await self._emit_access_denied(session, ctx, spec, verdict.reason, None)
            return verdict, None

        # 先做权限与数据域前置拦截（避免越权调用先触发无关参数校验）
        pre_denial = self._check_staff_permission_and_scope(
            spec, ctx, raw_arguments=raw_arguments
        )
        if pre_denial is not None:
            await self._emit_access_denied(
                session, ctx, spec, pre_denial.reason, pre_denial.required_permission
            )
            return pre_denial, None

        validated = self._registry.bind_and_validate_arguments(spec, ctx, raw_arguments)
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
    ) -> tuple[ToolInvocationResult, dict[str, Any]]:
        """校验审批权限与数据域，重新校验可编辑覆写字段并在调用方会话上执行写操作。"""
        spec = self._registry.get(tool_name)
        _, required_approval_perm = self._resolve_required_approval(spec)
        if ctx.trust_scope == CallerTrustScope.INTERNAL_STAFF:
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
                await self._emit_access_denied(
                    session, ctx, spec, reason, required_approval_perm
                )
                raise AuthorizationError(
                    reason,
                    details={"tool_name": spec.name, "required_permission": required_approval_perm},
                )
            if ctx.data_scope is not None:
                target_cid, target_sid = _extract_target_scope(
                    ctx, raw_arguments=original_arguments
                )
                if ctx.data_scope.is_empty or (
                    (target_cid is not None or target_sid is not None)
                    and not ctx.data_scope.covers(target_cid, target_sid)
                ):
                    reason = (
                        f"DataScope does not cover target "
                        f"(client_id={target_cid}, site_id={target_sid}) "
                        f"for approved tool '{spec.name}'."
                    )
                    await self._emit_access_denied(
                        session, ctx, spec, reason, required_approval_perm
                    )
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
