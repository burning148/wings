"""平台自持的 HITL SQLAlchemy ORM 模型（`DispositionPlan`、`ApprovalRequest`）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, cast

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wings.platform.db import JSONB_VARIANT, WingsOrmBase
from wings.shared import resolve_required_permission_for_risk


def _default_required_permission(context: Any) -> str:
    """按风险等级 动态派生默认 required_permission，避免高危单被误标为常规权限。"""
    params = cast(dict[str, Any], context.get_current_parameters() or {})
    return resolve_required_permission_for_risk(str(params["risk_level"])).value


class DispositionPlan(WingsOrmBase):
    """结构化 Agent 处置结论（拟议处置方案 / `DispositionPlan`）。"""

    __tablename__ = "disposition_plans"
    __table_args__ = (
        CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_disposition_plans_risk_level",
        ),
        Index("ix_disposition_plans_entity_turn", "entity_type", "entity_id", "turn_no"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    intent: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_reply: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, nullable=False, default=list
    )
    action_proposals: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, nullable=False, default=list, server_default=text("'[]'")
    )
    reconcile_action: Mapped[dict[str, Any] | None] = mapped_column(JSONB_VARIANT, nullable=True)
    guardrail_reasons: Mapped[list[str]] = mapped_column(
        JSONB_VARIANT, nullable=False, default=list
    )
    auto_closable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    idempotency_key: Mapped[str] = mapped_column(
        String(200), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ApprovalRequest(WingsOrmBase):
    """HITL 待审/已决审批单元（人工审批单 / `ApprovalRequest`）。"""

    __tablename__ = "approval_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'edited_approved', 'rejected_takeover')",
            name="ck_approval_requests_status",
        ),
        CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_approval_requests_risk_level",
        ),
        CheckConstraint(
            "assigned_role = 'Operator'",
            name="ck_approval_requests_assigned_role",
        ),
        CheckConstraint(
            "initiated_by_actor_type IN ('internal_staff', 'system_pipeline', "
            "'external_worker', 'external_client')",
            name="ck_approval_requests_initiated_actor_type",
        ),
        Index("ix_approval_requests_status_role_due", "status", "assigned_role", "due_at"),
        Index(
            "ix_approval_requests_status_perm_due",
            "status",
            "required_permission",
            "due_at",
        ),
        Index("ix_approval_requests_entity_turn", "entity_type", "entity_id", "turn_no"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)
    disposition_plan_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("disposition_plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False)
    assigned_role: Mapped[str] = mapped_column(String(32), nullable=False)
    required_permission: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default=_default_required_permission,
        server_default=text("'approval:ticket:standard'"),
    )
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    guardrail_reasons: Mapped[list[str]] = mapped_column(
        JSONB_VARIANT, nullable=False, default=list
    )
    high_impact_flags: Mapped[list[str]] = mapped_column(
        JSONB_VARIANT, nullable=False, default=list, server_default=text("'[]'")
    )
    has_new_pending_message: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    edited_disposition: Mapped[dict[str, Any] | None] = mapped_column(JSONB_VARIANT, nullable=True)
    initiated_by_actor_type: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default=text("'system_pipeline'")
    )
    initiated_by_actor_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_by_staff_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_by_role: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(
        String(200), unique=True, nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    disposition_plan: Mapped[DispositionPlan] = relationship()
