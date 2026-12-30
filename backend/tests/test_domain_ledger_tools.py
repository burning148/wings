"""基于真实 PostgreSQL 的 5 个主体绑定只读 domain_ledger 工具集成测试。"""

from __future__ import annotations

import inspect
import json
import os
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import psycopg
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.registry import build_default_policy_gate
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
from wings.domain_ledger.models import ShiftRecord
from wings.platform.agent_runtime import CallerTrustScope, PolicyDecision, ToolExecutionContext
from wings.shared import ActorRole, DataScope, DomainValidationError, EvidenceSourceType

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
    """暴露给 LLM 的 5 个工具均不得接受 worker_id/worker_code/client_id/client_code。"""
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

    # 额外传入的禁用主体键必须被 Pydantic 校验拒绝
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

    # 已绑定主体工具的方法签名绝不得包含 worker_id 或 client_id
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
    # 1. WK-SH-001 的 SCN-01 正常班次记录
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

    # 2. WK-SZ-001 的 SCN-04 下班缺卡记录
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

    # 3. 空区间返回 data=[] 及 empty_reason="no_records_in_range"
    empty_env = await tools_sh1.get_worker_shift_attendance(
        date_from=date(2025, 1, 1), date_to=date(2025, 1, 31)
    )
    assert empty_env.data == []
    assert empty_env.empty_reason == "no_records_in_range"
    assert empty_env.evidence_index == []

    # 4. 非法日期区间抛出 DomainValidationError
    with pytest.raises(DomainValidationError):
        await tools_sh1.get_worker_shift_attendance(
            date_from=date(2026, 4, 15), date_to=date(2026, 4, 1)
        )


async def test_worker_payout_breakdown_failed_unlawful_deduction_and_idor_isolation(
    seeded_session: AsyncSession,
) -> None:
    # 1. WK-SH-002 的 SCN-02 银行卡退汇失败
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

    # 2. WK-SH-003 的 SCN-03 漏算加班费与违规扣款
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

    # 3. IDOR 越权隔离：WK-SH-005 绑定上下文查询深圳用工站点仅返回空结果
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

    # 且 WK-SH-005 结算明细仅包含其本人记录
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

    # 1. 合规批次 BATCH-SZ-202604-01 通过四流合一核验且零在册员工重叠
    clean_env = await sz_tools.get_settlement_batch_audit(batch_id="BATCH-SZ-202604-01")
    assert clean_env.empty_reason is None
    assert len(clean_env.data) == 1
    clean_batch = clean_env.data[0]
    assert clean_batch["four_flow_passed"] is True
    assert clean_batch["four_flow_gaps"] == []
    assert clean_batch["active_employee_overlap_count"] == 0
    assert clean_batch["audit_passed"] is True

    # 2. SCN-10 高危批次 BATCH-SZ-202604-02 四流核验失败并检出 2 名在册员工重叠
    #    （同时区分 1 名已离职前员工，不计入在册重叠人数）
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

    # 证据索引包含结算批次与两条在册员工名册记录
    source_types = [e.source_type for e in risk_env.evidence_index]
    assert EvidenceSourceType.SETTLEMENT_BATCH in source_types
    dir_evidence = [
        e
        for e in risk_env.evidence_index
        if e.source_type == EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY
    ]
    assert {e.record_id for e in dir_evidence} == {"CED-SZ-001", "CED-SZ-002"}

    # 3. 跨用工企业 IDOR 隔离：Client-SH 无法审计 Client-SZ 的批次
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
    """验收门禁：原始合成 PII 在全部工具输出载荷中严格出现 0 次。"""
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

    # 对数据库中每位零工（Worker）执行全部 3 个零工只读工具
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

    # 对数据库中每家用工企业（Client）执行全部 2 个企业只读工具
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

    # 新入驻零工 WK-SH-006 无班次与结算记录时干净返回 empty_reason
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

    # 不存在的主体触发 Fail-Closed 并返回 empty_reason="no_records_in_range"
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


async def test_shift_preflight_proposes_without_writing(seeded_session: AsyncSession) -> None:
    gate = build_default_policy_gate()
    verdict, result = await gate.invoke(
        tool_name="correct_shift_record",
        ctx=ToolExecutionContext(
            trust_scope=CallerTrustScope.INTERNAL_STAFF,
            staff_account_id="STAFF-TEST",
            actor_role=ActorRole.OPERATOR,
            data_scope=DataScope.all_access(),
            as_of=datetime(2026, 4, 19, 0, 0, tzinfo=UTC),
        ),
        session=seeded_session,
        raw_arguments={
            "shift_record_id": "SH-20260412-101",
            "worker_id": "WK-SZ-001",
            "approved_hours": "4.00",
            "overtime_hours": "0.00",
            "reason": "核查排班记录后补录",
        },
    )
    assert result is None
    assert verdict.decision is PolicyDecision.REQUIRE_APPROVAL
    assert verdict.proposal is not None
    assert verdict.proposal.high_impact_flags == ()
    assert verdict.proposal.preview["suggested_payout_delta_cny"] == "104.00"
    shift = await seeded_session.get(ShiftRecord, "SH-20260412-101")
    assert shift is not None
    assert shift.approved_hours == Decimal("0.00")


@pytest.mark.parametrize(
    ("shift_id", "worker_id", "extra", "expected_reason"),
    [
        ("SH-20260410-001", "WK-SH-001", {}, "已结清批次的班次无法更正"),
        ("SH-20260412-101", "WK-SZ-002", {}, "班次不存在或不属于绑定零工"),
        ("SH-20260412-101", "WK-SZ-001", {"hourly_rate_cny": "1.00"}, "参数无效"),
    ],
)
async def test_shift_preflight_denies_invalid_and_settled_records(
    seeded_session: AsyncSession,
    shift_id: str,
    worker_id: str,
    extra: dict[str, str],
    expected_reason: str,
) -> None:
    policy = build_default_policy_gate()
    verdict, result = await policy.invoke(
        tool_name="correct_shift_record",
        ctx=ToolExecutionContext(
            trust_scope=CallerTrustScope.INTERNAL_STAFF,
            actor_role=ActorRole.OPERATOR,
            staff_account_id="STAFF-TEST",
            data_scope=DataScope.all_access(),
        ),
        session=seeded_session,
        raw_arguments={
            "shift_record_id": shift_id,
            "worker_id": worker_id,
            "approved_hours": "6.00",
            "reason": "复核班次",
            **extra,
        },
    )
    assert verdict.decision == PolicyDecision.DENY
    assert expected_reason in verdict.reason
    assert result is None
