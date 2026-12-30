"""持久化四域审计归因和人工审批单主体（#87，ADR-0018）。"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20260401_0019"
down_revision: str | Sequence[str] | None = "20260401_0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ACTOR_TYPES = "('internal_staff', 'system_pipeline', 'external_worker', 'external_client')"


def upgrade() -> None:
    op.add_column(
        "audit_events",
        sa.Column("actor_type", sa.String(32), server_default="system_pipeline", nullable=False),
        schema="public",
    )
    op.add_column("audit_events", sa.Column("actor_id", sa.String(64)), schema="public")
    op.execute(
        """
        UPDATE public.audit_events
        SET actor_type = 'internal_staff',
            actor_id = CASE WHEN jsonb_typeof(payload->'actor_staff_id') = 'string'
                           THEN NULLIF(btrim(payload->>'actor_staff_id'), '')
                       END
        WHERE (
            jsonb_typeof(payload->'actor_staff_id') = 'string'
            AND NULLIF(btrim(payload->>'actor_staff_id'), '') IS NOT NULL
        )
        OR event_type IN (
            'approval_approved',
            'approval_edited_approved',
            'approval_rejected_takeover',
            'approval_escalated',
            'human_takeover_resolved',
            'reopen_and_amend'
        )
        """
    )
    op.create_check_constraint(
        "ck_audit_events_actor_type",
        "audit_events",
        f"actor_type IN {_ACTOR_TYPES}",
        schema="public",
    )
    op.create_index(
        "ix_audit_events_actor_created_at",
        "audit_events",
        ["actor_type", "actor_id", "created_at"],
        schema="public",
    )
    op.add_column(
        "approval_requests",
        sa.Column(
            "initiated_by_actor_type",
            sa.String(32),
            server_default="system_pipeline",
            nullable=False,
        ),
        schema="public",
    )
    op.add_column(
        "approval_requests", sa.Column("initiated_by_actor_id", sa.String(64)), schema="public"
    )
    op.add_column(
        "approval_requests", sa.Column("decided_by_staff_id", sa.String(64)), schema="public"
    )
    op.create_check_constraint(
        "ck_approval_requests_initiated_actor_type",
        "approval_requests",
        f"initiated_by_actor_type IN {_ACTOR_TYPES}",
        schema="public",
    )
    op.execute(
        """
        WITH decisions AS (
            SELECT DISTINCT ON (payload->>'approval_request_id')
                payload->>'approval_request_id' AS approval_id, actor_id
            FROM public.audit_events
            WHERE actor_type = 'internal_staff' AND actor_id IS NOT NULL
              AND event_type IN (
                  'approval_approved', 'approval_edited_approved', 'approval_rejected_takeover'
              )
            ORDER BY payload->>'approval_request_id', created_at DESC, id DESC
        )
        UPDATE public.approval_requests AS approval
        SET decided_by_staff_id = decisions.actor_id
        FROM decisions
        WHERE approval.id = decisions.approval_id
          AND approval.status IN ('approved', 'edited_approved', 'rejected_takeover')
        """
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_approval_requests_initiated_actor_type",
        "approval_requests",
        type_="check",
        schema="public",
    )
    op.drop_column("approval_requests", "decided_by_staff_id", schema="public")
    op.drop_column("approval_requests", "initiated_by_actor_id", schema="public")
    op.drop_column("approval_requests", "initiated_by_actor_type", schema="public")
    op.drop_index("ix_audit_events_actor_created_at", table_name="audit_events", schema="public")
    op.drop_constraint("ck_audit_events_actor_type", "audit_events", type_="check", schema="public")
    op.drop_column("audit_events", "actor_id", schema="public")
    op.drop_column("audit_events", "actor_type", schema="public")
