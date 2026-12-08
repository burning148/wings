"""Create Ticket workflow domain tables and delivery_and_audit Append-Only tables in public schema.

Revision ID: 20260401_0004
Revises: 20260401_0003
Create Date: 2026-04-01 00:04:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0004"
down_revision: str | Sequence[str] | None = "20260401_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. ingested_events (global event_id idempotency)
    op.create_table(
        "ingested_events",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("stream_type", sa.String(length=32), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("execution_mode", sa.String(length=16), nullable=False),
        sa.Column("response_status_code", sa.Integer(), nullable=False),
        sa.Column(
            "response_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "execution_mode IN ('sync', 'deferred')",
            name="ck_ingested_events_execution_mode",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ingested_events"),
        sa.UniqueConstraint("event_id", name="uq_ingested_events_event_id"),
        schema="public",
    )
    op.create_index(
        "ix_ingested_events_event_id",
        "ingested_events",
        ["event_id"],
        unique=True,
        schema="public",
    )
    op.create_index(
        "ix_ingested_events_entity_turn",
        "ingested_events",
        ["entity_type", "entity_id", "turn_no"],
        unique=False,
        schema="public",
    )

    # 2. tickets
    op.create_table(
        "tickets",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("worker_id", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=True),
        sa.Column("site_id", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("run_claimed_turn_no", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("risk_level", sa.String(length=16), nullable=False),
        sa.Column("prescreen_risk_level", sa.String(length=16), nullable=False),
        sa.Column("city_code", sa.String(length=32), nullable=True),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column(
            "latest_prescreen_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "guardrail_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "cumulative_cost_cny",
            sa.Numeric(precision=12, scale=6),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("is_high_signal", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("high_signal_reason", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('processing', 'pending_approval', 'resolved', 'human_takeover')",
            name="ck_tickets_status",
        ),
        sa.CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_tickets_risk_level",
        ),
        sa.CheckConstraint(
            "prescreen_risk_level IN ('low', 'medium', 'high')",
            name="ck_tickets_prescreen_risk_level",
        ),
        sa.ForeignKeyConstraint(["worker_id"], ["public.workers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["public.clients.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["site_id"], ["public.sites.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_tickets"),
        schema="public",
    )
    op.create_index("ix_tickets_worker_id", "tickets", ["worker_id"], unique=False, schema="public")
    op.create_index("ix_tickets_thread_id", "tickets", ["thread_id"], unique=False, schema="public")
    op.create_index(
        "ix_tickets_status_risk",
        "tickets",
        ["status", "risk_level"],
        unique=False,
        schema="public",
    )

    # 3. ticket_messages
    op.create_table(
        "ticket_messages",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("ticket_id", sa.String(length=64), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content_redacted", sa.Text(), nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "role IN ('worker', 'assistant', 'operator')",
            name="ck_ticket_messages_role",
        ),
        sa.ForeignKeyConstraint(["ticket_id"], ["public.tickets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_ticket_messages"),
        schema="public",
    )
    op.create_index(
        "ix_ticket_messages_ticket_turn",
        "ticket_messages",
        ["ticket_id", "turn_no"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_ticket_messages_event_id",
        "ticket_messages",
        ["event_id"],
        unique=False,
        schema="public",
    )

    # 4. disposition_plans
    op.create_table(
        "disposition_plans",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("risk_level", sa.String(length=16), nullable=False),
        sa.Column("intent", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("proposed_reply", sa.Text(), nullable=False),
        sa.Column(
            "evidence_citations",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "reconcile_action",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "guardrail_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("auto_closable", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_disposition_plans_risk_level",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_disposition_plans"),
        sa.UniqueConstraint("idempotency_key", name="uq_disposition_plans_idempotency_key"),
        schema="public",
    )
    op.create_index(
        "ix_disposition_plans_entity_turn",
        "disposition_plans",
        ["entity_type", "entity_id", "turn_no"],
        unique=False,
        schema="public",
    )

    # 5. approval_requests
    op.create_table(
        "approval_requests",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("disposition_plan_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("risk_level", sa.String(length=16), nullable=False),
        sa.Column("assigned_role", sa.String(length=32), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "guardrail_reasons",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "has_new_pending_message",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("decided_by_role", sa.String(length=32), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'edited_approved', 'rejected_takeover')",
            name="ck_approval_requests_status",
        ),
        sa.CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_approval_requests_risk_level",
        ),
        sa.CheckConstraint(
            "assigned_role IN ('CaseSpecialist', 'ComplianceReviewer')",
            name="ck_approval_requests_assigned_role",
        ),
        sa.ForeignKeyConstraint(
            ["disposition_plan_id"],
            ["public.disposition_plans.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_approval_requests"),
        sa.UniqueConstraint("idempotency_key", name="uq_approval_requests_idempotency_key"),
        schema="public",
    )
    op.create_index(
        "ix_approval_requests_status_role_due",
        "approval_requests",
        ["status", "assigned_role", "due_at"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_approval_requests_entity_turn",
        "approval_requests",
        ["entity_type", "entity_id", "turn_no"],
        unique=False,
        schema="public",
    )

    # 6. outbound_messages (Append-Only)
    op.create_table(
        "outbound_messages",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("origin", sa.String(length=32), nullable=False),
        sa.Column("ai_label", sa.String(length=64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("amended_from_message_id", sa.String(length=64), nullable=True),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "origin IN ('ai_auto', 'ai_approved', 'ai_edited_approved', "
            "'human_takeover', 'human_amend')",
            name="ck_outbound_messages_origin",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_outbound_messages"),
        sa.UniqueConstraint("idempotency_key", name="uq_outbound_messages_idempotency_key"),
        schema="public",
    )
    op.create_index(
        "ix_outbound_messages_entity_turn",
        "outbound_messages",
        ["entity_type", "entity_id", "turn_no"],
        unique=False,
        schema="public",
    )

    # 7. audit_events (Append-Only)
    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("actor_role", sa.String(length=32), nullable=True),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_audit_events"),
        sa.UniqueConstraint("idempotency_key", name="uq_audit_events_idempotency_key"),
        schema="public",
    )
    op.create_index(
        "ix_audit_events_entity_turn",
        "audit_events",
        ["entity_type", "entity_id", "turn_no"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_audit_events_event_type",
        "audit_events",
        ["event_type"],
        unique=False,
        schema="public",
    )

    # 8. agent_run_traces (Append-Only)
    op.create_table(
        "agent_run_traces",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_id", sa.String(length=64), nullable=False),
        sa.Column("turn_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("failure_reason", sa.String(length=128), nullable=True),
        sa.Column(
            "step_spans",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("ttft_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_ms", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("input_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("output_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("cached_input_tokens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "estimated_cost_cny",
            sa.Numeric(precision=12, scale=6),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("git_sha", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.String(length=128), nullable=False),
        sa.Column("rule_set_version", sa.String(length=64), nullable=False),
        sa.Column("model_provider", sa.String(length=32), nullable=False),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("idempotency_key", sa.String(length=200), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('completed', 'interrupted', 'human_takeover', 'failed')",
            name="ck_agent_run_traces_status",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_agent_run_traces"),
        sa.UniqueConstraint("idempotency_key", name="uq_agent_run_traces_idempotency_key"),
        schema="public",
    )
    op.create_index(
        "ix_agent_run_traces_thread_id",
        "agent_run_traces",
        ["thread_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_agent_run_traces_session_id",
        "agent_run_traces",
        ["session_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_agent_run_traces_entity_turn",
        "agent_run_traces",
        ["entity_type", "entity_id", "turn_no"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "ix_agent_run_traces_created_at",
        "agent_run_traces",
        ["created_at"],
        unique=False,
        schema="public",
    )


def downgrade() -> None:
    op.drop_table("agent_run_traces", schema="public")
    op.drop_table("audit_events", schema="public")
    op.drop_table("outbound_messages", schema="public")
    op.drop_table("approval_requests", schema="public")
    op.drop_table("disposition_plans", schema="public")
    op.drop_table("ticket_messages", schema="public")
    op.drop_table("tickets", schema="public")
    op.drop_table("ingested_events", schema="public")
