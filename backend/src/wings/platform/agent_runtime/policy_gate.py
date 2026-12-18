"""Deterministic ToolPolicyGate for tiered controlled-write approval (ADR-0009)."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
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
from wings.shared import ActorRole, IdempotencyKey, RiskLevel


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
    """Deterministic policy gate deciding AUTO_ALLOW, REQUIRE_APPROVAL, or DENY."""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def evaluate(
        self,
        spec: ToolSpec,
        ctx: ToolExecutionContext,
        validated_args: BaseModel,
    ) -> PolicyVerdict:
        """Evaluate a validated tool call without executing side effects."""
        if ctx.trust_scope not in spec.allowed_scopes:
            return PolicyVerdict(
                decision=PolicyDecision.DENY,
                reason=(
                    f"Caller scope '{ctx.trust_scope.value}' is not allowed to use '{spec.name}'."
                ),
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

        # Hard compliance guardrail: subject-scoped callers cannot auto-execute writes when
        # prescreen flags HIGH risk or deterministic post/pre guardrails have not passed.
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

        required_role = spec.required_approval_role or (
            ActorRole.COMPLIANCE_REVIEWER
            if spec.risk_tier == ToolRiskTier.HIGH
            else ActorRole.CASE_SPECIALIST
        )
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
            continue_reasoning_after_approval=spec.continue_reasoning_after_approval,
            idempotency_key=key.storage_key,
        )
        return PolicyVerdict(
            decision=PolicyDecision.REQUIRE_APPROVAL,
            reason=f"Controlled-write tool '{spec.name}' requires {required_role.value} approval.",
            required_role=required_role,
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
        """Bind, validate, evaluate policy, and execute only when AUTO_ALLOW."""
        spec = self._registry.get(tool_name)
        if ctx.trust_scope not in spec.allowed_scopes:
            return (
                PolicyVerdict(
                    decision=PolicyDecision.DENY,
                    reason=(
                        f"Caller scope '{ctx.trust_scope.value}' is not allowed "
                        f"to use '{spec.name}'."
                    ),
                ),
                None,
            )

        validated = self._registry.bind_and_validate_arguments(spec, ctx, raw_arguments)
        verdict = self.evaluate(spec, ctx, validated)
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
        """Re-validate editable overrides and execute an approved write on the caller's session."""
        spec = self._registry.get(tool_name)
        validated = self._registry.validate_edited_arguments(
            spec,
            original_arguments,
            edited_fields or {},
        )
        result = await spec.handler(ctx, session, validated)
        return result, validated.model_dump(mode="json")
