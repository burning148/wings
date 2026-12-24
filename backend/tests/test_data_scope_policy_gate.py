"""Spec 1B-T4：ToolPolicyGate 权限码 + 三级 DataScope 双重校验与越权审计单元测试。"""

from __future__ import annotations

from typing import cast

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from wings.platform.agent_runtime import (
    CallerTrustScope,
    PolicyDecision,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolPolicyGate,
    ToolRegistry,
    ToolRiskTier,
    ToolSideEffect,
    ToolSpec,
)
from wings.shared import ActorRole, DataScope, PermissionCode


class _DummySession:
    pass


class _ClientBatchInput(BaseModel):
    client_id: str = Field(min_length=1)
    batch_id: str | None = None


class _AmendInput(BaseModel):
    work_item_type: str = Field(min_length=1)
    work_item_id: str = Field(min_length=1)
    amended_content: str = Field(min_length=1)
    reason: str = Field(min_length=1)


def _build_registry() -> tuple[ToolRegistry, list[str]]:
    executed: list[str] = []
    registry = ToolRegistry()

    async def handle_batch(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        del ctx, session
        parsed = cast(_ClientBatchInput, args)
        executed.append(f"batch:{parsed.client_id}")
        return ToolInvocationResult(
            ok=True,
            tool_name="get_client_batch",
            data={"client_id": parsed.client_id},
        )

    async def handle_amend(
        ctx: ToolExecutionContext,
        session: AsyncSession,
        args: BaseModel,
    ) -> ToolInvocationResult:
        del ctx, session
        parsed = cast(_AmendInput, args)
        executed.append(f"amend:{parsed.work_item_id}")
        return ToolInvocationResult(
            ok=True,
            tool_name="amend_work_item",
            data={"work_item_id": parsed.work_item_id, "amended_content": parsed.amended_content},
        )

    registry.register(
        ToolSpec(
            name="get_client_batch",
            description="查询指定企业的结算批次审计结果。",
            input_schema=_ClientBatchInput,
            handler=handle_batch,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF}),
            subject_bound_fields=("client_id",),
            required_permission=PermissionCode.LEDGER_READ.value,
            requires_data_scope_check=True,
        )
    )
    registry.register(
        ToolSpec(
            name="amend_work_item",
            description="重开并追加更正已闭环事项。",
            input_schema=_AmendInput,
            handler=handle_amend,
            side_effect=ToolSideEffect.CONTROLLED_WRITE,
            risk_tier=ToolRiskTier.HIGH,
            allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF}),
            editable_fields=frozenset({"amended_content", "reason"}),
            required_permission=PermissionCode.WORKSPACE_USE.value,
            required_approval_permission=PermissionCode.WORK_ITEM_REOPEN_AMEND.value,
            required_approval_role=ActorRole.COMPLIANCE_REVIEWER,
            action_title="重开并追加更正",
        )
    )
    return registry, executed


async def test_policy_gate_denies_missing_permission_and_emits_audit() -> None:
    registry, executed = _build_registry()
    denied_events: list[dict[str, object]] = []

    async def on_denied(
        session: AsyncSession,
        ctx: ToolExecutionContext,
        spec: ToolSpec,
        reason: str,
        required_permission: str | None,
    ) -> None:
        del session
        denied_events.append(
            {
                "staff_id": ctx.staff_account_id,
                "tool": spec.name,
                "reason": reason,
                "required_permission": required_permission,
            }
        )

    gate = ToolPolicyGate(registry, on_access_denied=on_denied)
    session = cast(AsyncSession, _DummySession())

    # 仅有工作空间权限、缺少 ledger:read 权限的员工调用台账工具必须被拒绝
    ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-CUSTOM-01",
        staff_permissions=frozenset({PermissionCode.WORKSPACE_USE.value}),
        data_scope=DataScope.all_access(),
    )
    verdict, result = await gate.invoke(
        tool_name="get_client_batch",
        ctx=ctx,
        session=session,
        raw_arguments={"client_id": "CLI-A"},
    )
    assert verdict.decision == PolicyDecision.DENY
    assert verdict.required_permission == PermissionCode.LEDGER_READ.value
    assert result is None
    assert executed == []
    assert len(denied_events) == 1
    assert denied_events[0]["staff_id"] == "STAFF-CUSTOM-01"
    assert denied_events[0]["tool"] == "get_client_batch"
    assert denied_events[0]["required_permission"] == PermissionCode.LEDGER_READ.value


async def test_policy_gate_denies_cross_client_data_scope_and_allows_covered_client() -> None:
    registry, executed = _build_registry()
    denied_events: list[str] = []

    async def on_denied(
        session: AsyncSession,
        ctx: ToolExecutionContext,
        spec: ToolSpec,
        reason: str,
        required_permission: str | None,
    ) -> None:
        del session, ctx, reason, required_permission
        denied_events.append(spec.name)

    gate = ToolPolicyGate(registry, on_access_denied=on_denied)
    session = cast(AsyncSession, _DummySession())

    ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-SCOPED-A",
        staff_permissions=frozenset({PermissionCode.LEDGER_READ.value}),
        data_scope=DataScope.restricted(client_ids={"CLI-A"}),
    )

    # 授权企业 CLI-A -> 放行
    allow_verdict, allow_res = await gate.invoke(
        tool_name="get_client_batch",
        ctx=ctx,
        session=session,
        raw_arguments={"client_id": "CLI-A"},
    )
    assert allow_verdict.decision == PolicyDecision.AUTO_ALLOW
    assert allow_res is not None and allow_res.ok is True
    assert executed == ["batch:CLI-A"]

    # 未授权企业 CLI-B -> 拒绝并触发越权审计
    deny_verdict, deny_res = await gate.invoke(
        tool_name="get_client_batch",
        ctx=ctx,
        session=session,
        raw_arguments={"client_id": "CLI-B"},
    )
    assert deny_verdict.decision == PolicyDecision.DENY
    assert deny_res is None
    assert executed == ["batch:CLI-A"]
    assert denied_events == ["get_client_batch"]


async def test_policy_gate_proposal_carries_required_permission_for_custom_roles() -> None:
    registry, _ = _build_registry()
    gate = ToolPolicyGate(registry)
    session = cast(AsyncSession, _DummySession())

    ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-CUSTOM-02",
        staff_permissions=frozenset({PermissionCode.WORKSPACE_USE.value}),
        data_scope=DataScope.restricted(client_ids={"CLI-A"}),
        client_id="CLI-A",
        work_item_type="Ticket",
        work_item_id="TK-100",
    )
    verdict, result = await gate.invoke(
        tool_name="amend_work_item",
        ctx=ctx,
        session=session,
        raw_arguments={
            "work_item_type": "Ticket",
            "work_item_id": "TK-100",
            "amended_content": "更正后内容",
            "reason": "核实补差",
        },
    )
    assert verdict.decision == PolicyDecision.REQUIRE_APPROVAL
    assert result is None
    assert verdict.proposal is not None
    assert verdict.proposal.required_permission == PermissionCode.WORK_ITEM_REOPEN_AMEND.value
    assert verdict.required_permission == PermissionCode.WORK_ITEM_REOPEN_AMEND.value
