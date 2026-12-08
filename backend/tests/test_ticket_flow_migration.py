"""Real-PostgreSQL migration tests for Alembic 20260401_0004 (Ticket flow & audit tables)."""

from __future__ import annotations

import os

import psycopg
import pytest

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)

EXPECTED_TICKET_AND_AUDIT_TABLES: frozenset[str] = frozenset(
    {
        "ingested_events",
        "tickets",
        "ticket_messages",
        "disposition_plans",
        "approval_requests",
        "outbound_messages",
        "audit_events",
        "agent_run_traces",
    }
)


def _get_eval_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _postgres_reachable(db_url: str) -> bool:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def test_alembic_0004_creates_ticket_and_audit_tables_in_public_schema() -> None:
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL wings_eval not reachable in current environment")

    run_serialized_migrations(db_url)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None
        assert rev_row[0] >= "20260401_0004"

        table_rows = conn.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_name = ANY(%s)
            """,
            (sorted(EXPECTED_TICKET_AND_AUDIT_TABLES),),
        ).fetchall()
        found_tables = {row[0] for row in table_rows}
        assert found_tables == EXPECTED_TICKET_AND_AUDIT_TABLES

        col_rows = conn.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = ANY(%s)
            """,
            (sorted(EXPECTED_TICKET_AND_AUDIT_TABLES),),
        ).fetchall()
        columns_by_table: dict[str, set[str]] = {}
        for table_name, column_name in col_rows:
            columns_by_table.setdefault(table_name, set()).add(column_name)

        assert {"event_id", "entity_type", "entity_id", "turn_no", "thread_id"}.issubset(
            columns_by_table["ingested_events"]
        )
        assert {
            "worker_id",
            "site_id",
            "status",
            "turn_no",
            "risk_level",
            "cumulative_cost_cny",
            "run_claimed_turn_no",
        }.issubset(columns_by_table["tickets"])
        assert {
            "risk_level",
            "evidence_citations",
            "proposed_reply",
            "reconcile_action",
            "guardrail_reasons",
            "idempotency_key",
        }.issubset(columns_by_table["disposition_plans"])
        assert {
            "status",
            "assigned_role",
            "due_at",
            "entity_type",
            "entity_id",
            "turn_no",
            "has_new_pending_message",
            "idempotency_key",
        }.issubset(columns_by_table["approval_requests"])
        assert {"origin", "ai_label", "content", "idempotency_key"}.issubset(
            columns_by_table["outbound_messages"]
        )
        assert {"event_type", "payload", "idempotency_key"}.issubset(
            columns_by_table["audit_events"]
        )
        assert {
            "thread_id",
            "session_id",
            "entity_type",
            "entity_id",
            "turn_no",
            "step_spans",
            "ttft_ms",
            "total_ms",
            "input_tokens",
            "output_tokens",
            "cached_input_tokens",
            "estimated_cost_cny",
            "git_sha",
            "prompt_version",
            "rule_set_version",
            "model_provider",
            "model_id",
            "status",
            "failure_reason",
            "idempotency_key",
        }.issubset(columns_by_table["agent_run_traces"])
