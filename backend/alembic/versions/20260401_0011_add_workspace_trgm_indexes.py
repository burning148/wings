"""为工作空间标题、自定义标题与消息正文创建 pg_trgm GIN 全文检索索引。

Revision ID: 20260401_0011
Revises: 20260401_0010
Create Date: 2026-04-01 00:11:00
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "20260401_0011"
down_revision: str | Sequence[str] | None = "20260401_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TRGM_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("ix_work_threads_title_trgm", "work_threads", "title"),
    ("ix_work_threads_subtitle_trgm", "work_threads", "subtitle"),
    ("ix_staff_thread_states_custom_title_trgm", "staff_thread_states", "custom_title"),
    ("ix_work_thread_messages_content_trgm", "work_thread_messages", "content"),
    ("ix_ticket_messages_content_redacted_trgm", "ticket_messages", "content_redacted"),
    (
        "ix_compliance_reviews_target_text_redacted_trgm",
        "compliance_reviews",
        "target_text_redacted",
    ),
)


def upgrade() -> None:
    for index_name, table_name, column_name in _TRGM_INDEXES:
        op.create_index(
            index_name,
            table_name,
            [column_name],
            unique=False,
            schema="public",
            postgresql_using="gin",
            postgresql_ops={column_name: "gin_trgm_ops"},
        )


def downgrade() -> None:
    for index_name, table_name, _ in reversed(_TRGM_INDEXES):
        op.drop_index(index_name, table_name=table_name, schema="public")
