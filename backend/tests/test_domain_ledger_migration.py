"""Integration tests for domain_ledger Alembic migration (20260401_0002) on real PostgreSQL."""

from __future__ import annotations

import os

import psycopg
import pytest

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)

EXPECTED_LEDGER_TABLES: frozenset[str] = frozenset(
    {
        "clients",
        "sites",
        "workers",
        "settlement_batches",
        "shift_records",
        "payout_items",
        "client_employee_directory",
    }
)


def _get_eval_db_url() -> str:
    return (
        os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("WINGS_EVAL_DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _postgres_reachable(db_url: str) -> bool:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def test_alembic_0002_creates_all_seven_domain_ledger_tables_in_public_schema() -> None:
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL eval database not reachable in current environment")

    run_serialized_migrations(db_url)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None
        assert rev_row[0] >= "20260401_0002"

        table_rows = conn.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_name = ANY(%s)
            """,
            (sorted(EXPECTED_LEDGER_TABLES),),
        ).fetchall()
        found_tables = {row[0] for row in table_rows}
        assert found_tables == EXPECTED_LEDGER_TABLES

        # Verify key columns for ShiftRecord, PayoutItem, SettlementBatch, ClientEmployeeDirectory
        column_rows = conn.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = ANY(%s)
            """,
            (sorted(EXPECTED_LEDGER_TABLES),),
        ).fetchall()
        columns_by_table: dict[str, set[str]] = {}
        for table_name, column_name in column_rows:
            columns_by_table.setdefault(table_name, set()).add(column_name)

        assert {
            "attendance_status",
            "scheduled_hours",
            "approved_hours",
            "overtime_hours",
            "hourly_rate_cny",
            "overtime_multiplier",
        }.issubset(columns_by_table["shift_records"])

        assert {
            "gross_amount_cny",
            "overtime_pay_cny",
            "deduction_amount_cny",
            "deduction_details",
            "net_amount_cny",
            "payout_status",
            "masked_payout_receipt",
        }.issubset(columns_by_table["payout_items"])

        assert {
            "batch_code",
            "contract_signed",
            "fulfillment_records_complete",
            "payer_entity_name",
            "fund_flow_matched",
            "invoice_entity_name",
            "invoice_category",
        }.issubset(columns_by_table["settlement_batches"])

        assert {
            "client_id",
            "identity_match_key",
            "masked_name",
            "employment_status",
        }.issubset(columns_by_table["client_employee_directory"])
