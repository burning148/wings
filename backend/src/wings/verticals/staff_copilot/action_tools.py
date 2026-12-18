"""Controlled-write ToolSpecs for internal staff WorkThread commands (ADR-0009)."""

from __future__ import annotations

from typing import cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from wings.platform.agent_runtime import (
    CallerTrustScope,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolRegistry,
    ToolRiskTier,
    ToolSideEffect,
    ToolSpec,
)
from wings.shared import ActorRole


class EscalateWorkItemInput(BaseModel):
    """Controlled write input for escalating a pending WorkItem to ComplianceReviewer."""

    model_config = ConfigDict(extra="forbid")

    work_item_type: str = Field(min_length=1)
    work_item_id: str = Field(min_length=1)
    reason: str = Field(min_length=2, max_length=1000)


class TakeoverWorkItemInput(BaseModel):
    """Controlled write input for moving a WorkItem into human_takeover status."""

    model_config = ConfigDict(extra="forbid")

    work_item_type: str = Field(min_length=1)
    work_item_id: str = Field(min_length=1)
    reason: str = Field(min_length=2, max_length=1000)


class AmendOutboundReplyInput(BaseModel):
    """Controlled write input for reopening a closed WorkItem and appending an amendment."""

    model_config = ConfigDict(extra="forbid")

    work_item_type: str = Field(min_length=1)
    work_item_id: str = Field(min_length=1)
    amended_content: str = Field(min_length=2, max_length=4000)
    reason: str = Field(min_length=2, max_length=1000)


async def _handle_escalate_work_item(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    del ctx, session
    parsed = cast(EscalateWorkItemInput, args)
    return ToolInvocationResult(
        ok=True,
        tool_name="escalate_work_item",
        data={
            "action": "escalate",
            "work_item_type": parsed.work_item_type,
            "work_item_id": parsed.work_item_id,
            "reason": parsed.reason,
        },
        redacted=True,
    )


async def _handle_takeover_work_item(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    del ctx, session
    parsed = cast(TakeoverWorkItemInput, args)
    return ToolInvocationResult(
        ok=True,
        tool_name="takeover_work_item",
        data={
            "action": "takeover",
            "work_item_type": parsed.work_item_type,
            "work_item_id": parsed.work_item_id,
            "reason": parsed.reason,
        },
        redacted=True,
    )


async def _handle_amend_outbound_reply(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    del ctx, session
    parsed = cast(AmendOutboundReplyInput, args)
    return ToolInvocationResult(
        ok=True,
        tool_name="amend_outbound_reply",
        data={
            "action": "amend",
            "work_item_type": parsed.work_item_type,
            "work_item_id": parsed.work_item_id,
            "amended_content": parsed.amended_content,
            "reason": parsed.reason,
        },
        redacted=True,
    )


def register_staff_copilot_write_tools(registry: ToolRegistry) -> None:
    """Register the 3 policy-gated controlled-write tools for internal staff WorkThreads."""
    internal_only = frozenset({CallerTrustScope.INTERNAL_STAFF})
    copilot_tags = frozenset({"copilot", "thread_command"})

    specs: tuple[ToolSpec, ...] = (
        ToolSpec(
            name="escalate_work_item",
            description="Escalate a pending WorkItem to a ComplianceReviewer for high-risk review.",
            input_schema=EscalateWorkItemInput,
            handler=_handle_escalate_work_item,
            side_effect=ToolSideEffect.CONTROLLED_WRITE,
            risk_tier=ToolRiskTier.MEDIUM,
            allowed_scopes=internal_only,
            editable_fields=frozenset({"reason"}),
            required_approval_role=ActorRole.CASE_SPECIALIST,
            action_title="升级转交风控审核员",
            tags=copilot_tags,
        ),
        ToolSpec(
            name="takeover_work_item",
            description="Move a WorkItem into human_takeover status for manual handling.",
            input_schema=TakeoverWorkItemInput,
            handler=_handle_takeover_work_item,
            side_effect=ToolSideEffect.CONTROLLED_WRITE,
            risk_tier=ToolRiskTier.HIGH,
            allowed_scopes=internal_only,
            editable_fields=frozenset({"reason"}),
            required_approval_role=ActorRole.CASE_SPECIALIST,
            action_title="转为人工接管",
            tags=copilot_tags,
        ),
        ToolSpec(
            name="amend_outbound_reply",
            description="Reopen a closed WorkItem and append an immutable corrective amendment.",
            input_schema=AmendOutboundReplyInput,
            handler=_handle_amend_outbound_reply,
            side_effect=ToolSideEffect.CONTROLLED_WRITE,
            risk_tier=ToolRiskTier.HIGH,
            allowed_scopes=internal_only,
            editable_fields=frozenset({"amended_content", "reason"}),
            required_approval_role=ActorRole.COMPLIANCE_REVIEWER,
            action_title="重开并追加更正答复",
            tags=copilot_tags,
        ),
    )

    for spec in specs:
        registry.register(spec)
