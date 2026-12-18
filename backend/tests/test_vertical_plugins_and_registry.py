"""Integration tests for vertical WorkItemPlugins, composition root registries, and policy gates."""

from __future__ import annotations

from typing import cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from wings.api.app import create_app
from wings.api.config import AppSettings
from wings.api.registry import build_default_tool_registry, build_default_work_item_registry
from wings.platform.agent_runtime import (
    CallerTrustScope,
    PolicyDecision,
    ToolExecutionContext,
    ToolPolicyGate,
    ToolRegistry,
)
from wings.platform.hitl import WorkItemPlugin, WorkItemRegistry
from wings.platform.workspace import resolve_action_success_message
from wings.shared import ActorRole, DomainValidationError
from wings.verticals.compliance_reviews import ComplianceReviewWorkItemPlugin
from wings.verticals.tickets import TicketWorkItemPlugin


class _DummySession:
    pass


def test_default_work_item_registry_mounts_ticket_and_compliance_plugins() -> None:
    registry = build_default_work_item_registry()
    assert registry.registered_types() == ("Ticket", "ComplianceReview")
    assert isinstance(registry.get("ticket"), TicketWorkItemPlugin)
    assert isinstance(registry.get("compliance-review"), ComplianceReviewWorkItemPlugin)
    assert isinstance(registry.get("tickets"), WorkItemPlugin)

    assert registry.normalize_type("tickets") == "Ticket"
    assert registry.normalize_type("compliance_review") == "ComplianceReview"
    with pytest.raises(DomainValidationError, match="Unsupported work_item_type"):
        registry.normalize_type("UnknownEntity")


async def test_default_tool_registry_and_policy_gate_cover_13_tools() -> None:
    registry = build_default_tool_registry()
    all_specs = registry.list_specs()
    assert len(all_specs) == 13

    gate = ToolPolicyGate(registry)
    session = cast(AsyncSession, _DummySession())

    # 1. Subject-scoped callers are denied internal controlled-write tools
    scoped_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.SUBJECT_SCOPED,
        worker_id="WK-1001",
        work_item_type="Ticket",
        work_item_id="TK-1001",
    )
    for write_tool, raw_args in (
        (
            "escalate_work_item",
            {"work_item_type": "Ticket", "work_item_id": "TK-1001", "reason": "r"},
        ),
        (
            "takeover_work_item",
            {"work_item_type": "Ticket", "work_item_id": "TK-1001", "reason": "r"},
        ),
        (
            "amend_outbound_reply",
            {
                "work_item_type": "Ticket",
                "work_item_id": "TK-1001",
                "amended_content": "更正内容",
                "reason": "r",
            },
        ),
    ):
        deny_verdict, deny_res = await gate.invoke(
            tool_name=write_tool,
            ctx=scoped_ctx,
            session=session,
            raw_arguments=raw_args,
        )
        assert deny_verdict.decision == PolicyDecision.DENY
        assert deny_res is None

    # 2. Internal staff callers trigger REQUIRE_APPROVAL with proper role & editable_fields
    staff_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        actor_role=ActorRole.CASE_SPECIALIST,
        staff_account_id="STAFF-1",
        thread_id="ticket:TK-1001",
        turn_no=1,
    )
    esc_verdict, esc_res = await gate.invoke(
        tool_name="escalate_work_item",
        ctx=staff_ctx,
        session=session,
        raw_arguments={"work_item_type": "Ticket", "work_item_id": "TK-1001", "reason": "争议升级"},
    )
    assert esc_verdict.decision == PolicyDecision.REQUIRE_APPROVAL
    assert esc_res is None
    assert esc_verdict.proposal is not None
    assert esc_verdict.proposal.required_role == ActorRole.CASE_SPECIALIST
    assert esc_verdict.proposal.editable_fields == ("reason",)

    amend_verdict, amend_res = await gate.invoke(
        tool_name="amend_outbound_reply",
        ctx=staff_ctx,
        session=session,
        raw_arguments={
            "work_item_type": "Ticket",
            "work_item_id": "TK-1001",
            "amended_content": "经核实，加班补贴按 2 倍计发。",
            "reason": "口径纠偏",
        },
    )
    assert amend_verdict.decision == PolicyDecision.REQUIRE_APPROVAL
    assert amend_res is None
    assert amend_verdict.proposal is not None
    assert amend_verdict.proposal.required_role == ActorRole.COMPLIANCE_REVIEWER
    assert amend_verdict.proposal.editable_fields == ("amended_content", "reason")


def test_create_app_wires_registries_and_policy_gate_into_app_state() -> None:
    app = create_app(
        AppSettings(
            app_env="local",
            use_fake_provider=True,
            frontend_dist_dir=None,
        )
    )
    assert isinstance(app.state.work_item_registry, WorkItemRegistry)
    assert isinstance(app.state.tool_registry, ToolRegistry)
    assert isinstance(app.state.tool_policy_gate, ToolPolicyGate)
    assert app.state.work_item_registry.registered_types() == ("Ticket", "ComplianceReview")
    assert len(app.state.tool_registry.list_specs()) == 13
    assert resolve_action_success_message("custom_action") == "已完成确认操作并完成存证留痕"
    assert resolve_action_success_message("escalate").startswith("已升级转交")
