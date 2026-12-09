"""Real-PostgreSQL migration & sandbox reset tests for Alembic 20260401_0007 (ComplianceReview)."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from decimal import Decimal

import psycopg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.compliance_knowledge import sync_compliance_rules
from wings.domain_ledger import ComplianceReview, reset_sandbox_ledger

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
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


def test_alembic_0007_creates_compliance_reviews_table_in_public_schema() -> None:
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL eval database not reachable in current environment")

    run_serialized_migrations(db_url)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None
        assert rev_row[0] >= "20260401_0007"

        col_rows = conn.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name = 'compliance_reviews'
            """
        ).fetchall()
        columns = {row[0] for row in col_rows}
        expected_columns = {
            "id",
            "review_code",
            "client_id",
            "site_id",
            "review_type",
            "target_text_redacted",
            "settlement_batch_code",
            "previous_review_id",
            "status",
            "verdict",
            "risk_level",
            "prescreen_risk_level",
            "city_code",
            "thread_id",
            "latest_prescreen_payload",
            "guardrail_reasons",
            "violations_json",
            "run_claimed_turn_no",
            "cumulative_cost_cny",
            "is_high_signal",
            "high_signal_reason",
            "created_at",
            "updated_at",
        }
        assert expected_columns.issubset(columns)


async def test_reset_sandbox_ledger_cleans_chained_compliance_reviews_without_touching_rules() -> (
    None
):
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL eval database not reachable in current environment")

    run_serialized_migrations(db_url)
    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await reset_sandbox_ledger(session)
            await sync_compliance_rules(session)

        rules_before = 0
        async with factory() as session:
            rules_before = (
                await session.execute(text("SELECT count(*) FROM public.compliance_rules"))
            ).scalar_one()
        assert rules_before >= 30

        # Insert a parent ComplianceReview and a chained child revision via previous_review_id
        now = datetime.now(tz=UTC)
        async with factory() as session, session.begin():
            parent = ComplianceReview(
                id="CR-TEST-001",
                review_code="CR-TEST-001",
                client_id="CL-SH-001",
                site_id="SITE-SH-001",
                review_type="job_posting",
                target_text_redacted="测试岗位文本第一版",
                settlement_batch_code=None,
                previous_review_id=None,
                status="pending_approval",
                verdict=None,
                risk_level="high",
                prescreen_risk_level="high",
                city_code="SH",
                thread_id="compliance_review:CR-TEST-001:turn:1",
                latest_prescreen_payload={},
                guardrail_reasons=["rule_hit:NAT-DISC-001@v1.0"],
                violations_json=[{"rule_ref": "NAT-DISC-001@v1.0", "excerpt": "限男性"}],
                run_claimed_turn_no=1,
                cumulative_cost_cny=Decimal("0.001000"),
                created_at=now,
                updated_at=now,
            )
            session.add(parent)
            await session.flush()

            child = ComplianceReview(
                id="CR-TEST-002",
                review_code="CR-TEST-002",
                client_id="CL-SH-001",
                site_id="SITE-SH-001",
                review_type="job_posting",
                target_text_redacted="测试岗位文本整改复审版",
                settlement_batch_code=None,
                previous_review_id="CR-TEST-001",
                status="completed",
                verdict="pass",
                risk_level="low",
                prescreen_risk_level="low",
                city_code="SH",
                thread_id="compliance_review:CR-TEST-002:turn:1",
                latest_prescreen_payload={},
                guardrail_reasons=[],
                violations_json=[],
                run_claimed_turn_no=1,
                cumulative_cost_cny=Decimal("0.001000"),
                created_at=now,
                updated_at=now,
            )
            session.add(child)

        # Reset sandbox ledger must cleanly clear compliance_reviews and preserve compliance_rules
        async with factory() as session, session.begin():
            await reset_sandbox_ledger(session)

        async with factory() as session:
            cr_count = (
                await session.execute(text("SELECT count(*) FROM public.compliance_reviews"))
            ).scalar_one()
            rules_after = (
                await session.execute(text("SELECT count(*) FROM public.compliance_rules"))
            ).scalar_one()

        assert cr_count == 0
        assert rules_after == rules_before
    finally:
        await engine.dispose()
