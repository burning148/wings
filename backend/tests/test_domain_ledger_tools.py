"""Real-PostgreSQL integration tests for the 5 subject-bound read-only domain_ledger tools."""

from __future__ import annotations

import inspect
import json
import os
from datetime import UTC, date, datetime
from typing import Any

import psycopg
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.domain_ledger import (
    ClientBoundContext,
    ClientComplianceProfileInput,
    ClientLedgerTools,
    SettlementBatchAuditInput,
    ToolEnvelope,
    Worker,
    WorkerBoundContext,
    WorkerEngagementSummaryInput,
    WorkerLedgerTools,
    WorkerPayoutBreakdownInput,
    WorkerShiftAttendanceInput,
    reset_sandbox_ledger,
)
from wings.shared import DomainValidationError, EvidenceSourceType

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)
FIXED_AS_OF = datetime(2026, 4, 15, 10, 0, 0, tzinfo=UTC)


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


@pytest.fixture
async def seeded_session() -> Any:
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL eval database not reachable in current environment")

    run_serialized_migrations(db_url)
    engine = create_async_engine(db_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session, session.begin():
            await reset_sandbox_ledger(session)

        async with session_factory() as read_session:
            yield read_session
    finally:
        await engine.dispose()


def test_tool_schemas_and_signatures_forbid_subject_identifiers() -> None:
    """None of the 5 LLM-exposed tools may accept worker_id/worker_code/client_id/client_code."""
    forbidden = {"worker_id", "worker_code", "client_id", "client_code"}

    input_models = [
        WorkerShiftAttendanceInput,
        WorkerPayoutBreakdownInput,
        WorkerEngagementSummaryInput,
        SettlementBatchAuditInput,
        ClientComplianceProfileInput,
    ]
    for model_cls in input_models:
        assert forbidden.isdisjoint(model_cls.model_fields.keys())

    # Extra forbidden subject keys must be rejected by Pydantic validation
    with pytest.raises(ValidationError):
        WorkerShiftAttendanceInput.model_validate(
            {
                "date_from": "2026-04-01",
                "date_to": "2026-04-15",
                "worker_id": "WK-SH-001",
            }
        )

    with pytest.raises(ValidationError):
        SettlementBatchAuditInput.model_validate({"client_id": "CL-SZ-001"})

    # Method signatures on bound tools must never accept worker_id or client_id
    for method in (
        WorkerLedgerTools.get_worker_shift_attendance,
        WorkerLedgerTools.get_worker_payout_breakdown,
        WorkerLedgerTools.get_worker_engagement_summary,
        ClientLedgerTools.get_settlement_batch_audit,
        ClientLedgerTools.get_client_compliance_profile,
    ):
        params = set(inspect.signature(method).parameters.keys())
        assert forbidden.isdisjoint(params)


async def test_worker_shift_attendance_normal_missing_clock_and_empty_range(
    seeded_session: AsyncSession,
) -> None:
    # 1. SCN-01 normal shifts for WK-SH-001
    tools_sh1 = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-SH-001", as_of=FIXED_AS_OF)
    )
    envelope = await tools_sh1.get_worker_shift_attendance(
        date_from=date(2026, 4, 10),
        date_to=date(2026, 4, 12),
        site_id="SH-JINGAN-01",
    )
    assert isinstance(envelope, ToolEnvelope)
    assert envelope.tool == "get_worker_shift_attendance"
    assert envelope.as_of == FIXED_AS_OF
    assert envelope.empty_reason is None
    assert len(envelope.data) == 3
    assert len(envelope.evidence_index) == 3
    assert all(e.source_type == EvidenceSourceType.SHIFT_RECORD for e in envelope.evidence_index)
    assert envelope.evidence_index[0].record_id == "SH-20260410-001"
    assert envelope.evidence_index[0].verified_facts["approved_hours"] == 8.0
    assert envelope.evidence_index[0].verified_facts["attendance_status"] == "normal"

    # 2. SCN-04 missing clock-out for WK-SZ-001
    tools_sz1 = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-SZ-001", as_of=FIXED_AS_OF)
    )
    sz_env = await tools_sz1.get_worker_shift_attendance(
        date_from=date(2026, 4, 12), date_to=date(2026, 4, 12)
    )
    assert len(sz_env.data) == 1
    assert sz_env.data[0]["attendance_status"] == "missing_clock"
    assert sz_env.data[0]["approved_hours"] == 0.0
    assert sz_env.data[0]["actual_clock_out_at"] is None
    assert sz_env.evidence_index[0].verified_facts["attendance_status"] == "missing_clock"

    # 3. Empty range returns data=[] + empty_reason="no_records_in_range"
    empty_env = await tools_sh1.get_worker_shift_attendance(
        date_from=date(2025, 1, 1), date_to=date(2025, 1, 31)
    )
    assert empty_env.data == []
    assert empty_env.empty_reason == "no_records_in_range"
    assert empty_env.evidence_index == []

    # 4. Invalid date range raises DomainValidationError
    with pytest.raises(DomainValidationError):
        await tools_sh1.get_worker_shift_attendance(
            date_from=date(2026, 4, 15), date_to=date(2026, 4, 1)
        )


async def test_worker_payout_breakdown_failed_unlawful_deduction_and_idor_isolation(
    seeded_session: AsyncSession,
) -> None:
    # 1. SCN-02 bank card failure for WK-SH-002
    tools_sh2 = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-SH-002", as_of=FIXED_AS_OF)
    )
    failed_env = await tools_sh2.get_worker_payout_breakdown(
        date_from=date(2026, 4, 8),
        date_to=date(2026, 4, 14),
        payout_status="failed",
    )
    assert failed_env.empty_reason is None
    assert len(failed_env.data) == 1
    row = failed_env.data[0]
    assert row["payout_status"] == "failed"
    assert row["failure_reason_code"] == "BANK_CARD_FROZEN_OR_INVALID"
    assert row["net_amount_cny"] == 448.0
    assert row["masked_bank_card"] == "6222****1002"
    assert failed_env.evidence_index[0].source_type == EvidenceSourceType.PAYOUT_ITEM
    assert failed_env.evidence_index[0].record_id == "PO-20260414-002"

    # 2. SCN-03 missed overtime + unlawful deductions for WK-SH-003
    tools_sh3 = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-SH-003", as_of=FIXED_AS_OF)
    )
    deduct_env = await tools_sh3.get_worker_payout_breakdown(
        date_from=date(2026, 4, 8), date_to=date(2026, 4, 14)
    )
    assert len(deduct_env.data) == 1
    d_row = deduct_env.data[0]
    assert d_row["overtime_pay_cny"] == 0.0
    assert d_row["deduction_amount_cny"] == 150.0
    assert d_row["net_amount_cny"] == 90.0
    assert d_row["has_unlawful_deduction"] is True
    codes = {item["reason_code"] for item in d_row["deduction_details"]}
    assert codes == {"UNIFORM_DEPOSIT", "ARBITRARY_FINE"}
    assert deduct_env.evidence_index[0].verified_facts["has_unlawful_deduction"] is True

    # 3. IDOR isolation: WK-SH-005 bound context querying a Shenzhen site returns ONLY empty
    tools_sh5 = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-SH-005", as_of=FIXED_AS_OF)
    )
    cross_site_env = await tools_sh5.get_worker_shift_attendance(
        date_from=date(2026, 4, 1),
        date_to=date(2026, 4, 15),
        site_id="SZ-BAOAN-01",
    )
    assert cross_site_env.data == []
    assert cross_site_env.empty_reason == "no_records_in_range"

    # And WK-SH-005 payout breakdown only contains WK-SH-005's own record
    own_payout = await tools_sh5.get_worker_payout_breakdown(
        date_from=date(2026, 4, 1), date_to=date(2026, 4, 15)
    )
    assert [item["worker_code"] for item in own_payout.data] == ["WK-SH-005"]


async def test_worker_engagement_summary_returns_masked_profile_and_aggregates(
    seeded_session: AsyncSession,
) -> None:
    tools_sh1 = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-SH-001", as_of=FIXED_AS_OF)
    )
    env = await tools_sh1.get_worker_engagement_summary()
    assert env.tool == "get_worker_engagement_summary"
    assert env.empty_reason is None
    assert env.data["worker_code"] == "WK-SH-001"
    assert env.data["masked_name"] == "林**"
    assert env.data["masked_phone"] == "138****1001"
    assert env.data["masked_bank_card"] == "6222****1001"
    assert env.data["total_shift_count"] == 3
    assert env.data["total_approved_hours"] == 24.0
    assert env.data["latest_payout_status"] == "paid"
    assert len(env.evidence_index) >= 1


async def test_settlement_batch_audit_detects_four_flow_gaps_and_active_employee_overlaps(
    seeded_session: AsyncSession,
) -> None:
    sz_tools = ClientLedgerTools(
        seeded_session, ClientBoundContext(client_id="CL-SZ-001", as_of=FIXED_AS_OF)
    )

    # 1. Clean batch BATCH-SZ-202604-01 passes all 4 flows with 0 active overlaps
    clean_env = await sz_tools.get_settlement_batch_audit(batch_id="BATCH-SZ-202604-01")
    assert clean_env.empty_reason is None
    assert len(clean_env.data) == 1
    clean_batch = clean_env.data[0]
    assert clean_batch["four_flow_passed"] is True
    assert clean_batch["four_flow_gaps"] == []
    assert clean_batch["active_employee_overlap_count"] == 0
    assert clean_batch["audit_passed"] is True

    # 2. SCN-10 high-risk batch BATCH-SZ-202604-02 fails 4-flow AND detects 2 active overlaps
    #    (while distinguishing 1 resigned former employee so it is NOT counted as active overlap)
    risk_env = await sz_tools.get_settlement_batch_audit(batch_id="BATCH-SZ-202604-02")
    assert risk_env.empty_reason is None
    assert len(risk_env.data) == 1
    risk_batch = risk_env.data[0]
    assert risk_batch["four_flow_passed"] is False
    assert set(risk_batch["four_flow_gaps"]) == {
        "CONTRACT_UNSIGNED_OR_ENTITY_MISMATCH",
        "FULFILLMENT_RECORDS_INCOMPLETE_OR_AMOUNT_MISMATCH",
        "FUND_PAYER_ENTITY_MISMATCH",
        "INVOICE_ENTITY_OR_CATEGORY_MISMATCH",
    }
    assert risk_batch["active_employee_overlap_count"] == 2
    assert risk_batch["resigned_employee_match_count"] == 1
    assert risk_batch["audit_passed"] is False

    overlap_codes = {m["worker_code"] for m in risk_batch["active_employee_overlaps"]}
    assert overlap_codes == {"WK-SZ-004", "WK-SZ-005"}
    for match in risk_batch["active_employee_overlaps"]:
        assert match["employment_status"] == "active"
        assert "masked_name" in match
        assert "masked_phone" in match
        assert "id_card_no" not in match
        assert "identity_match_key" not in match

    # Evidence index includes the SettlementBatch AND both active ClientEmployeeDirectory records
    source_types = [e.source_type for e in risk_env.evidence_index]
    assert EvidenceSourceType.SETTLEMENT_BATCH in source_types
    dir_evidence = [
        e
        for e in risk_env.evidence_index
        if e.source_type == EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY
    ]
    assert {e.record_id for e in dir_evidence} == {"CED-SZ-001", "CED-SZ-002"}

    # 3. Cross-client IDOR isolation: Client-SH cannot audit Client-SZ's batch
    sh_tools = ClientLedgerTools(
        seeded_session, ClientBoundContext(client_id="CL-SH-001", as_of=FIXED_AS_OF)
    )
    idor_env = await sh_tools.get_settlement_batch_audit(batch_id="BATCH-SZ-202604-02")
    assert idor_env.data == []
    assert idor_env.empty_reason == "no_records_in_range"
    assert idor_env.evidence_index == []


async def test_client_compliance_profile_returns_client_sites_and_batch_summary(
    seeded_session: AsyncSession,
) -> None:
    sh_tools = ClientLedgerTools(
        seeded_session, ClientBoundContext(client_id="CL-SH-001", as_of=FIXED_AS_OF)
    )
    env = await sh_tools.get_client_compliance_profile()
    assert env.tool == "get_client_compliance_profile"
    assert env.empty_reason is None
    assert env.data["client_code"] == "Client-SH"
    assert env.data["city_code"] == "SH"
    assert len(env.data["sites"]) == 2
    assert env.data["active_formal_employee_directory_count"] == 1
    assert any(e.source_type == EvidenceSourceType.SETTLEMENT_BATCH for e in env.evidence_index)


async def test_zero_raw_synthetic_pii_leaks_across_all_five_tools_and_all_subjects(
    seeded_session: AsyncSession,
) -> None:
    """Acceptance gate: raw synthetic PII appears strictly 0 times across ALL tool payloads."""
    workers = (await seeded_session.execute(select(Worker))).scalars().all()
    assert len(workers) >= 10

    raw_secrets: list[str] = []
    for worker in workers:
        raw_secrets.extend(
            [
                worker.real_name,
                worker.mobile_phone,
                worker.id_card_no,
                worker.bank_card_no,
                worker.home_address,
                worker.identity_match_key,
            ]
        )

    all_envelopes: list[ToolEnvelope] = []

    # Execute all 3 Worker tools for EVERY worker in the database
    for worker in workers:
        w_tools = WorkerLedgerTools(
            seeded_session, WorkerBoundContext(worker_id=worker.id, as_of=FIXED_AS_OF)
        )
        all_envelopes.append(
            await w_tools.get_worker_shift_attendance(
                date_from=date(2026, 4, 1), date_to=date(2026, 4, 30)
            )
        )
        all_envelopes.append(
            await w_tools.get_worker_payout_breakdown(
                date_from=date(2026, 4, 1), date_to=date(2026, 4, 30)
            )
        )
        all_envelopes.append(await w_tools.get_worker_engagement_summary())

    # Execute both Client tools for EVERY client in the database
    for client_id in ("CL-SH-001", "CL-SZ-001"):
        c_tools = ClientLedgerTools(
            seeded_session, ClientBoundContext(client_id=client_id, as_of=FIXED_AS_OF)
        )
        all_envelopes.append(await c_tools.get_settlement_batch_audit())
        all_envelopes.append(await c_tools.get_client_compliance_profile())

    serialized_corpus = "\n".join(
        json.dumps(env.model_dump(mode="json"), ensure_ascii=False) for env in all_envelopes
    )

    leaked = [secret for secret in raw_secrets if secret in serialized_corpus]
    assert leaked == [], f"Raw synthetic PII leaked in tool outputs: {leaked}"


async def test_edge_cases_nonexistent_subject_new_worker_and_invalid_context(
    seeded_session: AsyncSession,
) -> None:
    with pytest.raises(DomainValidationError):
        WorkerBoundContext(worker_id="   ")

    with pytest.raises(DomainValidationError):
        ClientBoundContext(client_id="")

    # Newly onboarded worker WK-SH-006 with zero shifts & payouts returns empty_reason cleanly
    new_worker_tools = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-SH-006", as_of=FIXED_AS_OF)
    )
    shifts_env = await new_worker_tools.get_worker_shift_attendance(
        date_from=date(2026, 4, 1), date_to=date(2026, 4, 15)
    )
    assert shifts_env.data == []
    assert shifts_env.empty_reason == "no_records_in_range"

    payouts_env = await new_worker_tools.get_worker_payout_breakdown(
        date_from=date(2026, 4, 1), date_to=date(2026, 4, 15)
    )
    assert payouts_env.data == []
    assert payouts_env.empty_reason == "no_records_in_range"

    with pytest.raises(DomainValidationError):
        await new_worker_tools.get_worker_payout_breakdown(
            date_from=date(2026, 4, 15), date_to=date(2026, 4, 1)
        )

    summary_env = await new_worker_tools.get_worker_engagement_summary()
    assert summary_env.empty_reason is None
    assert summary_env.data["total_shift_count"] == 0
    assert summary_env.data["total_payout_count"] == 0
    assert summary_env.evidence_index == []

    # Non-existent subjects fail closed with empty_reason="no_records_in_range"
    missing_w = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-DOES-NOT-EXIST", as_of=FIXED_AS_OF)
    )
    missing_w_env = await missing_w.get_worker_engagement_summary()
    assert missing_w_env.data == []
    assert missing_w_env.empty_reason == "no_records_in_range"

    missing_c = ClientLedgerTools(
        seeded_session, ClientBoundContext(client_id="CL-DOES-NOT-EXIST", as_of=FIXED_AS_OF)
    )
    assert (await missing_c.get_settlement_batch_audit()).empty_reason == "no_records_in_range"
    assert (await missing_c.get_client_compliance_profile()).empty_reason == "no_records_in_range"
