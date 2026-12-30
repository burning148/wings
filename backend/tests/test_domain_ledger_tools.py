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


async def test_payout_adjustment_preflight_in_place_and_append_only_contracts(
    seeded_session: AsyncSession,
) -> None:
    """验证结算明细调账预检红线、未结清重算与已发薪/已结清追加式账本契约。"""
    gate = build_default_policy_gate()
    staff_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-TEST",
        actor_role=ActorRole.OPERATOR,
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )

    # 1. 禁止直接传入 net_amount_cny / gross_amount_cny
    denied_net, _ = await gate.invoke(
        tool_name="adjust_payout_item",
        ctx=staff_ctx,
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-101",
            "worker_id": "WK-SZ-001",
            "adjustment_type": "base_pay_supplement",
            "delta_amount_cny": "50.00",
            "net_amount_cny": "258.00",
            "reason": "试图直接传净额",
        },
    )
    assert denied_net.decision is PolicyDecision.DENY

    # 2. 零额、超 ¥5,000、调后净额为负硬拒绝
    for bad_args, expected in (
        (
            {
                "payout_item_id": "PO-20260414-101",
                "worker_id": "WK-SZ-001",
                "adjustment_type": "base_pay_supplement",
                "delta_amount_cny": "0.00",
                "reason": "零额测试",
            },
            "参数无效",
        ),
        (
            {
                "payout_item_id": "PO-20260414-101",
                "worker_id": "WK-SZ-001",
                "adjustment_type": "base_pay_supplement",
                "delta_amount_cny": "5000.01",
                "reason": "超额测试",
            },
            "超过 ¥5,000 上限",
        ),
        (
            {
                "payout_item_id": "PO-20260414-101",
                "worker_id": "WK-SZ-001",
                "adjustment_type": "deduction",
                "delta_amount_cny": "-300.00",
                "reason": "负净额测试",
            },
            "不能为负",
        ),
    ):
        verdict, _ = await gate.invoke(
            tool_name="adjust_payout_item",
            ctx=staff_ctx,
            session=seeded_session,
            raw_arguments=bad_args,
        )
        assert verdict.decision is PolicyDecision.DENY
        assert expected in verdict.reason

    # 3. 绑定零工的系统流水线可提出低额未结清调账提案（标准权限、零高影响）
    pipeline_verdict, res = await gate.invoke(
        tool_name="adjust_payout_item",
        ctx=ToolExecutionContext(
            trust_scope=CallerTrustScope.SYSTEM_PIPELINE,
            worker_id="WK-SZ-001",
            work_item_type="Ticket",
            work_item_id="TKT-TEST-ADJ",
            as_of=FIXED_AS_OF,
        ),
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-101",
            "worker_id": "WK-OTHER",
            "adjustment_type": "overtime_supplement",
            "delta_amount_cny": "104.00",
            "reason": "补发加班费",
        },
    )
    assert res is None
    assert pipeline_verdict.decision is PolicyDecision.REQUIRE_APPROVAL
    assert pipeline_verdict.proposal is not None
    assert pipeline_verdict.proposal.arguments["worker_id"] == "WK-SZ-001"
    assert pipeline_verdict.proposal.high_impact_flags == ()
    assert pipeline_verdict.proposal.required_permission == "approval:ticket:standard"
    assert pipeline_verdict.proposal.preview["write_mode"] == "in_place"
    assert pipeline_verdict.proposal.preview["projected_net_amount_cny"] == "312.00"

    # 4. 已发薪/已结清明细自动走 append_only 并触发高影响与台账写权限
    paid_verdict, _ = await gate.invoke(
        tool_name="adjust_payout_item",
        ctx=staff_ctx,
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-001",
            "worker_id": "WK-SH-001",
            "adjustment_type": "overtime_supplement",
            "delta_amount_cny": "600.00",
            "reason": "补发已结清周期加班差额",
        },
    )
    assert paid_verdict.decision is PolicyDecision.REQUIRE_APPROVAL
    assert paid_verdict.proposal is not None
    assert set(paid_verdict.proposal.high_impact_flags) == {
        "amount_over_500",
        "paid_or_settled_adjustment",
    }
    assert paid_verdict.proposal.required_permission == "approval:ledger:write"
    assert paid_verdict.proposal.preview["write_mode"] == "append_only"
    assert paid_verdict.proposal.preview["projected_net_amount_cny"] == "1272.00"

    # 5. 外部域默认零写权限拒绝
    for ext_scope in (CallerTrustScope.EXTERNAL_WORKER, CallerTrustScope.EXTERNAL_CLIENT):
        ext_verdict, _ = await gate.invoke(
            tool_name="adjust_payout_item",
            ctx=ToolExecutionContext(trust_scope=ext_scope, worker_id="WK-SZ-001"),
            session=seeded_session,
            raw_arguments={
                "payout_item_id": "PO-20260414-101",
                "adjustment_type": "base_pay_supplement",
                "delta_amount_cny": "20.00",
                "reason": "越权写入",
            },
        )
        assert ext_verdict.decision is PolicyDecision.DENY


async def test_payout_adjustment_execution_in_place_append_only_conflict_and_idempotency(
    seeded_session: AsyncSession,
) -> None:
    """在真实 PG 事务中验证原地重算、追加保护、审计锚定、改参升档、冲突与幂等。"""
    from wings.delivery_and_audit.models import AuditEventRecord
    from wings.domain_ledger.models import LedgerAdjustment, PayoutItem
    from wings.shared import AuthorizationError, IdempotencyConflictError, PermissionCode

    gate = build_default_policy_gate()
    staff_full = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-OP",
        actor_role=ActorRole.OPERATOR,
        staff_permissions=frozenset(
            {
                PermissionCode.LEDGER_READ.value,
                PermissionCode.APPROVAL_TICKET_STANDARD.value,
                PermissionCode.APPROVAL_LEDGER_WRITE.value,
            }
        ),
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )
    staff_standard_only = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-STD",
        actor_role=ActorRole.OPERATOR,
        staff_permissions=frozenset(
            {
                PermissionCode.LEDGER_READ.value,
                PermissionCode.APPROVAL_TICKET_STANDARD.value,
            }
        ),
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )

    # A. 未结清明细原地重算 + 版本递增 + 重复执行幂等
    v_in_place, _ = await gate.invoke(
        tool_name="adjust_payout_item",
        ctx=staff_full,
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-101",
            "worker_id": "WK-SZ-001",
            "adjustment_type": "overtime_supplement",
            "delta_amount_cny": "104.00",
            "reason": "漏计加班补差",
        },
    )
    prop = v_in_place.proposal
    assert prop is not None
    # 改参越过 ¥500 时，仅持标准权限会被动态拒执
    with pytest.raises(AuthorizationError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="adjust_payout_item",
                ctx=staff_standard_only,
                session=seeded_session,
                original_arguments=prop.arguments,
                edited_fields={"delta_amount_cny": "600.00"},
                proposal_id=prop.proposal_id,
                precondition_snapshot=prop.precondition_snapshot,
                decision_note="改参超阈值",
            )
    # 改参越过 ¥500 且未填审批说明会被拒执
    with pytest.raises(DomainValidationError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="adjust_payout_item",
                ctx=staff_full,
                session=seeded_session,
                original_arguments=prop.arguments,
                edited_fields={"delta_amount_cny": "600.00"},
                proposal_id=prop.proposal_id,
                precondition_snapshot=prop.precondition_snapshot,
                decision_note="   ",
            )

    # 正常原地执行（208.00 + 104.00 = 312.00）
    async with seeded_session.begin_nested():
        exec_res, _ = await gate.execute_approved(
            tool_name="adjust_payout_item",
            ctx=staff_full,
            session=seeded_session,
            original_arguments=prop.arguments,
            proposal_id=prop.proposal_id,
            precondition_snapshot=prop.precondition_snapshot,
        )
    assert exec_res.data["write_mode"] == "in_place"
    assert exec_res.data["net_amount_cny"] == "312.00"
    assert exec_res.data["version"] == 2

    # 重复执行幂等返回，不二次累加
    async with seeded_session.begin_nested():
        replay_res, _ = await gate.execute_approved(
            tool_name="adjust_payout_item",
            ctx=staff_full,
            session=seeded_session,
            original_arguments=prop.arguments,
            proposal_id=prop.proposal_id,
            precondition_snapshot=prop.precondition_snapshot,
        )
    assert replay_res.data["version"] == 2
    refreshed = await seeded_session.get(PayoutItem, "PO-20260414-101")
    assert refreshed is not None
    assert refreshed.net_amount_cny == Decimal("312.00")
    assert refreshed.version == 2

    # 用旧版本快照发起新提案必须触发并发版本冲突
    with pytest.raises(IdempotencyConflictError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="adjust_payout_item",
                ctx=staff_full,
                session=seeded_session,
                original_arguments=prop.arguments,
                proposal_id="PROP-STALE-VERSION",
                precondition_snapshot=prop.precondition_snapshot,
            )

    # B. 已发薪明细追加不可变 LedgerAdjustment，原行金额与版本硬保护，且 audit_event_id 精确锚定
    v_paid, _ = await gate.invoke(
        tool_name="adjust_payout_item",
        ctx=staff_full,
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-001",
            "worker_id": "WK-SH-001",
            "adjustment_type": "base_pay_supplement",
            "delta_amount_cny": "120.00",
            "reason": "已发薪周期补发基础薪资差额",
        },
    )
    paid_prop = v_paid.proposal
    assert paid_prop is not None
    async with seeded_session.begin_nested():
        paid_exec, _ = await gate.execute_approved(
            tool_name="adjust_payout_item",
            ctx=staff_full,
            session=seeded_session,
            original_arguments=paid_prop.arguments,
            proposal_id=paid_prop.proposal_id,
            precondition_snapshot=paid_prop.precondition_snapshot,
            decision_note="复核原始考勤后确认补差",
        )
    adj_id = paid_exec.data["adjustment_id"]
    paid_row = await seeded_session.get(PayoutItem, "PO-20260414-001")
    assert paid_row is not None
    assert paid_row.net_amount_cny == Decimal("672.00")
    assert paid_row.version == 1

    adj_row = await seeded_session.get(LedgerAdjustment, adj_id)
    assert adj_row is not None
    assert adj_row.delta_amount_cny == Decimal("120.00")
    assert adj_row.proposal_id == paid_prop.proposal_id
    assert adj_row.audit_event_id is not None
    audit_row = await seeded_session.get(AuditEventRecord, adj_row.audit_event_id)
    assert audit_row is not None
    assert audit_row.event_type == "ledger_write_executed"
    assert audit_row.payload["adjustment_id"] == adj_id
    assert audit_row.payload["proposal_id"] == paid_prop.proposal_id


async def test_requeue_failed_payout_preflight_execution_and_idempotency(
    seeded_session: AsyncSession,
) -> None:
    """验证失败发薪重发的资格红线、金额不可改、状态重置、版本冲突与重复审批幂等。"""
    from wings.domain_ledger.models import PayoutItem, SettlementBatch
    from wings.shared import IdempotencyConflictError, PermissionCode

    gate = build_default_policy_gate()
    staff_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-OP",
        actor_role=ActorRole.OPERATOR,
        staff_permissions=frozenset(
            {
                PermissionCode.LEDGER_READ.value,
                PermissionCode.APPROVAL_TICKET_STANDARD.value,
            }
        ),
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )

    # 1. PO-20260414-002 初始批次已结清且银行卡未核验 -> 硬拒绝
    settled_denied, _ = await gate.invoke(
        tool_name="requeue_failed_payout",
        ctx=staff_ctx,
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-002",
            "worker_id": "WK-SH-002",
            "reason": "尝试重发已结清批次失败明细",
        },
    )
    assert settled_denied.decision is PolicyDecision.DENY
    assert "已结清" in settled_denied.reason

    # 将批次改回 approved 但银行卡仍非 verified -> 硬拒绝
    batch = await seeded_session.get(SettlementBatch, "SB-SH-202604-01")
    assert batch is not None
    batch.batch_status = "approved"
    await seeded_session.flush()
    worker = await seeded_session.get(Worker, "WK-SH-002")
    assert worker is not None
    worker.bank_card_status = "frozen"
    await seeded_session.flush()
    card_denied, _ = await gate.invoke(
        tool_name="requeue_failed_payout",
        ctx=staff_ctx,
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-002",
            "worker_id": "WK-SH-002",
            "reason": "银行卡异常尝试重发",
        },
    )
    assert card_denied.decision is PolicyDecision.DENY
    assert "未核验" in card_denied.reason

    # 非失败态 -> 硬拒绝
    status_denied, _ = await gate.invoke(
        tool_name="requeue_failed_payout",
        ctx=staff_ctx,
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-101",
            "worker_id": "WK-SZ-001",
            "reason": "非失败态尝试重发",
        },
    )
    assert status_denied.decision is PolicyDecision.DENY
    assert "打款失败" in status_denied.reason

    # 试图传入金额字段 -> 硬拒绝
    extra_denied, _ = await gate.invoke(
        tool_name="requeue_failed_payout",
        ctx=staff_ctx,
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-002",
            "worker_id": "WK-SH-002",
            "net_amount_cny": "999.00",
            "reason": "尝试夹带金额",
        },
    )
    assert extra_denied.decision is PolicyDecision.DENY

    # 银行卡核验后，SYSTEM_PIPELINE 与 INTERNAL_STAFF 均可提案；仅允许编辑 reason
    worker.bank_card_status = "verified"
    await seeded_session.flush()
    verdict, res = await gate.invoke(
        tool_name="requeue_failed_payout",
        ctx=ToolExecutionContext(
            trust_scope=CallerTrustScope.SYSTEM_PIPELINE,
            worker_id="WK-SH-002",
            work_item_type="Ticket",
            work_item_id="TKT-REQUEUE",
            as_of=FIXED_AS_OF,
        ),
        session=seeded_session,
        raw_arguments={
            "payout_item_id": "PO-20260414-002",
            "worker_id": "WK-OTHER",
            "reason": "零工已更换核验卡",
        },
    )
    assert res is None
    assert verdict.decision is PolicyDecision.REQUIRE_APPROVAL
    prop = verdict.proposal
    assert prop is not None
    assert prop.arguments["worker_id"] == "WK-SH-002"
    assert prop.editable_fields == ("reason",)
    assert prop.required_permission == PermissionCode.APPROVAL_TICKET_STANDARD.value

    # 执行前允许改 reason；审批后进入 pending_retry、清除旧失败码、金额不变、版本 +1
    async with seeded_session.begin_nested():
        exec_res, _ = await gate.execute_approved(
            tool_name="requeue_failed_payout",
            ctx=staff_ctx,
            session=seeded_session,
            original_arguments=prop.arguments,
            edited_fields={"reason": "人工复核银行卡已核验，重新打款"},
            proposal_id=prop.proposal_id,
            precondition_snapshot=prop.precondition_snapshot,
        )
    assert exec_res.data["payout_status"] == "pending_retry"
    assert exec_res.data["version"] == 2
    assert exec_res.data["net_amount_cny"] == "448.00"
    payout = await seeded_session.get(PayoutItem, "PO-20260414-002")
    assert payout is not None
    assert payout.payout_status == "pending_retry"
    assert payout.failure_reason_code is None
    assert payout.failure_reason_detail is None
    assert payout.net_amount_cny == Decimal("448.00")
    assert payout.version == 2

    # 重复审批幂等，不会二次递增版本
    async with seeded_session.begin_nested():
        replay, _ = await gate.execute_approved(
            tool_name="requeue_failed_payout",
            ctx=staff_ctx,
            session=seeded_session,
            original_arguments=prop.arguments,
            proposal_id=prop.proposal_id,
            precondition_snapshot=prop.precondition_snapshot,
        )
    assert replay.data["version"] == 2

    # 新提案使用旧快照 -> 版本冲突
    with pytest.raises(IdempotencyConflictError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="requeue_failed_payout",
                ctx=staff_ctx,
                session=seeded_session,
                original_arguments=prop.arguments,
                proposal_id="PROP-REQUEUE-STALE",
                precondition_snapshot=prop.precondition_snapshot,
            )


async def test_decide_settlement_batch_preflight_guardrails_and_edit_recheck(
    seeded_session: AsyncSession,
) -> None:
    """验证批次放行四流合一/在册重叠/已结清硬拒绝及拦截改放行时复跑校验。"""
    from wings.domain_ledger.models import SettlementBatch
    from wings.shared import AuthorizationError, PermissionCode

    gate = build_default_policy_gate()
    staff_high = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-HIGH",
        actor_role=ActorRole.OPERATOR,
        staff_permissions=frozenset(
            {
                PermissionCode.LEDGER_READ.value,
                PermissionCode.APPROVAL_RISK_HIGH.value,
            }
        ),
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )
    staff_no_high = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-STD",
        actor_role=ActorRole.OPERATOR,
        staff_permissions=frozenset(
            {
                PermissionCode.LEDGER_READ.value,
                PermissionCode.APPROVAL_TICKET_STANDARD.value,
            }
        ),
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )

    # 1. 已结清批次硬拒绝
    settled_v, _ = await gate.invoke(
        tool_name="decide_settlement_batch",
        ctx=staff_high,
        session=seeded_session,
        raw_arguments={
            "batch_id": "SB-SH-202604-01",
            "client_id": "CL-SH-001",
            "decision": "blocked",
            "reason": "尝试拦截已结清批次",
        },
    )
    assert settled_v.decision is PolicyDecision.DENY
    assert "已结清" in settled_v.reason

    # 2. 高危批次（四流缺口 + 在册员工重叠）直接放行 -> 硬拒绝
    risk_approve, _ = await gate.invoke(
        tool_name="decide_settlement_batch",
        ctx=staff_high,
        session=seeded_session,
        raw_arguments={
            "batch_id": "SB-SZ-202604-02",
            "client_id": "CL-SZ-001",
            "decision": "approved",
            "reason": "强行放行高危批次",
        },
    )
    assert risk_approve.decision is PolicyDecision.DENY
    assert "未满足放行条件" in risk_approve.reason

    # 3. 拦截提案允许进入审批，但人工改参为放行时强制复跑红线并硬拒绝
    risk_block, _ = await gate.invoke(
        tool_name="decide_settlement_batch",
        ctx=staff_high,
        session=seeded_session,
        raw_arguments={
            "batch_id": "SB-SZ-202604-02",
            "client_id": "CL-SZ-001",
            "decision": "blocked",
            "reason": "检出四流缺口与在册员工重叠",
        },
    )
    block_prop = risk_block.proposal
    assert block_prop is not None
    assert block_prop.editable_fields == ("decision", "reason")
    assert block_prop.high_impact_flags == ("settlement_batch_decision",)
    assert block_prop.required_permission == PermissionCode.APPROVAL_RISK_HIGH.value

    with pytest.raises(DomainValidationError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="decide_settlement_batch",
                ctx=staff_high,
                session=seeded_session,
                original_arguments=block_prop.arguments,
                edited_fields={"decision": "approved"},
                proposal_id=block_prop.proposal_id,
                precondition_snapshot=block_prop.precondition_snapshot,
                decision_note="尝试绕过四流校验",
            )

    # 缺少高风险权限 -> 拒执
    with pytest.raises(AuthorizationError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="decide_settlement_batch",
                ctx=staff_no_high,
                session=seeded_session,
                original_arguments=block_prop.arguments,
                proposal_id=block_prop.proposal_id,
                precondition_snapshot=block_prop.precondition_snapshot,
                decision_note="尝试越权审批",
            )

    # 正常拦截执行并递增版本
    async with seeded_session.begin_nested():
        exec_res, _ = await gate.execute_approved(
            tool_name="decide_settlement_batch",
            ctx=staff_high,
            session=seeded_session,
            original_arguments=block_prop.arguments,
            proposal_id=block_prop.proposal_id,
            precondition_snapshot=block_prop.precondition_snapshot,
            decision_note="确认拦截高危批次",
        )
    assert exec_res.data["batch_status"] == "blocked"
    assert exec_res.data["version"] == 2
    batch = await seeded_session.get(SettlementBatch, "SB-SZ-202604-02")
    assert batch is not None and batch.batch_status == "blocked" and batch.version == 2

    # 4. 局部站点 DataScope 不得掩盖同批次其他站点的在册员工重叠（全量重叠校验）
    # SB-SZ-202604-01 本身四流合规，但若存在同企业其他站点在册员工重叠亦会阻断
    clean_v, _ = await gate.invoke(
        tool_name="decide_settlement_batch",
        ctx=ToolExecutionContext(
            trust_scope=CallerTrustScope.SYSTEM_PIPELINE,
            client_id="CL-SZ-001",
            work_item_type="ComplianceReview",
            work_item_id="CR-CLEAN",
            as_of=FIXED_AS_OF,
        ),
        session=seeded_session,
        raw_arguments={
            "batch_id": "SB-SZ-202604-01",
            "client_id": "CL-OTHER",
            "decision": "approved",
            "reason": "四流一致且零重叠",
        },
    )
    assert clean_v.decision is PolicyDecision.REQUIRE_APPROVAL
    assert clean_v.proposal is not None
    assert clean_v.proposal.arguments["client_id"] == "CL-SZ-001"


async def test_update_client_compliance_profile_append_only_scopes_and_recheck(
    seeded_session: AsyncSession,
) -> None:
    """验证企业合规档案维护仅追加备注、改参升档权限、白名单及信任域硬隔离。"""
    from wings.domain_ledger.models import Client
    from wings.shared import AuthorizationError, IdempotencyConflictError, PermissionCode

    gate = build_default_policy_gate()
    staff_high = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-HIGH",
        actor_role=ActorRole.OPERATOR,
        staff_permissions=frozenset(
            {
                PermissionCode.LEDGER_READ.value,
                PermissionCode.APPROVAL_TICKET_STANDARD.value,
                PermissionCode.APPROVAL_RISK_HIGH.value,
            }
        ),
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )
    staff_std = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-STD",
        actor_role=ActorRole.OPERATOR,
        staff_permissions=frozenset(
            {
                PermissionCode.LEDGER_READ.value,
                PermissionCode.APPROVAL_TICKET_STANDARD.value,
            }
        ),
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )

    # 1. 系统流水线及外部两域硬拒绝
    for forbidden_scope in (
        CallerTrustScope.SYSTEM_PIPELINE,
        CallerTrustScope.EXTERNAL_WORKER,
        CallerTrustScope.EXTERNAL_CLIENT,
    ):
        denied_scope, _ = await gate.invoke(
            tool_name="update_client_compliance_profile",
            ctx=ToolExecutionContext(trust_scope=forbidden_scope, client_id="CL-SH-001"),
            session=seeded_session,
            raw_arguments={
                "client_id": "CL-SH-001",
                "compliance_notes": "越权备注",
                "reason": "越权测试",
            },
        )
        assert denied_scope.decision is PolicyDecision.DENY

    # 2. 清空历史备注硬拒绝
    clear_denied, _ = await gate.invoke(
        tool_name="update_client_compliance_profile",
        ctx=staff_std,
        session=seeded_session,
        raw_arguments={
            "client_id": "CL-SH-001",
            "compliance_notes": "   ",
            "reason": "尝试清空历史备注",
        },
    )
    assert clear_denied.decision is PolicyDecision.DENY
    assert "禁止清空" in clear_denied.reason

    # 3. 仅追加备注 -> 标准权限、无高影响；执行后保留原备注并追加新备注
    note_v, _ = await gate.invoke(
        tool_name="update_client_compliance_profile",
        ctx=staff_std,
        session=seeded_session,
        raw_arguments={
            "client_id": "CL-SH-001",
            "compliance_notes": "已完成季度合规回访",
            "reason": "季度常规留痕",
        },
    )
    note_prop = note_v.proposal
    assert note_prop is not None
    assert note_prop.editable_fields == ("compliance_notes", "reason", "risk_tier")
    assert note_prop.required_permission == PermissionCode.APPROVAL_TICKET_STANDARD.value
    assert note_prop.high_impact_flags == ()

    # 改参触及 contract_status 被白名单拒绝
    with pytest.raises(DomainValidationError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="update_client_compliance_profile",
                ctx=staff_high,
                session=seeded_session,
                original_arguments=note_prop.arguments,
                edited_fields={"contract_status": "suspended"},
                proposal_id=note_prop.proposal_id,
                precondition_snapshot=note_prop.precondition_snapshot,
                decision_note="试图越白名单改合同状态",
            )

    # 改参变更 risk_tier -> 仅标准权限被动态拒绝
    with pytest.raises(AuthorizationError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="update_client_compliance_profile",
                ctx=staff_std,
                session=seeded_session,
                original_arguments=note_prop.arguments,
                edited_fields={"risk_tier": "high"},
                proposal_id=note_prop.proposal_id,
                precondition_snapshot=note_prop.precondition_snapshot,
                decision_note="改参升风险档位",
            )

    # 正常仅追加备注成功
    client_before = await seeded_session.get(Client, "CL-SH-001")
    assert client_before is not None
    original_notes = client_before.compliance_notes
    async with seeded_session.begin_nested():
        res_note, _ = await gate.execute_approved(
            tool_name="update_client_compliance_profile",
            ctx=staff_std,
            session=seeded_session,
            original_arguments=note_prop.arguments,
            proposal_id=note_prop.proposal_id,
            precondition_snapshot=note_prop.precondition_snapshot,
        )
    assert res_note.data["version"] == 2
    assert "已完成季度合规回访" in res_note.data["compliance_notes"]
    if original_notes.strip():
        assert res_note.data["compliance_notes"].startswith(original_notes)

    # 4. 变更 risk_tier/contract_status 触发高影响与高风险权限；旧版本触发冲突
    with pytest.raises(IdempotencyConflictError):
        async with seeded_session.begin_nested():
            await gate.execute_approved(
                tool_name="update_client_compliance_profile",
                ctx=staff_high,
                session=seeded_session,
                original_arguments=note_prop.arguments,
                proposal_id="PROP-CLIENT-STALE",
                precondition_snapshot=note_prop.precondition_snapshot,
            )

    risk_v, _ = await gate.invoke(
        tool_name="update_client_compliance_profile",
        ctx=staff_high,
        session=seeded_session,
        raw_arguments={
            "client_id": "CL-SH-001",
            "risk_tier": "high",
            "contract_status": "suspended",
            "reason": "重大合规预警",
        },
    )
    risk_prop = risk_v.proposal
    assert risk_prop is not None
    assert risk_prop.required_permission == PermissionCode.APPROVAL_RISK_HIGH.value
    assert set(risk_prop.high_impact_flags) == {
        "client_risk_tier_change",
        "client_contract_status_change",
    }
    async with seeded_session.begin_nested():
        res_risk, _ = await gate.execute_approved(
            tool_name="update_client_compliance_profile",
            ctx=staff_high,
            session=seeded_session,
            original_arguments=risk_prop.arguments,
            proposal_id=risk_prop.proposal_id,
            precondition_snapshot=risk_prop.precondition_snapshot,
            decision_note="风控复核确认上调风险并暂停合同",
        )
    assert res_risk.data["risk_tier"] == "high"
    assert res_risk.data["contract_status"] == "suspended"
    assert res_risk.data["version"] == 3


async def test_reverse_ledger_adjustment_paths_constraints_and_concurrency(
    seeded_session: AsyncSession,
) -> None:
    """验证冲正硬拒绝、原地还原、自动转红字、部分唯一索引与双路径并发防重。"""
    import asyncio

    from sqlalchemy.exc import IntegrityError

    from wings.delivery_and_audit.models import AuditEventRecord
    from wings.domain_ledger.models import LedgerAdjustment, PayoutItem, ShiftRecord
    from wings.shared import IdempotencyConflictError, PermissionCode

    db_url = _get_eval_db_url()
    gate = build_default_policy_gate()
    staff_ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id="STAFF-REV",
        actor_role=ActorRole.OPERATOR,
        staff_permissions=frozenset(
            {
                PermissionCode.LEDGER_READ.value,
                PermissionCode.APPROVAL_TICKET_STANDARD.value,
                PermissionCode.APPROVAL_LEDGER_WRITE.value,
                PermissionCode.APPROVAL_RISK_HIGH.value,
            }
        ),
        data_scope=DataScope.all_access(),
        as_of=FIXED_AS_OF,
    )

    # 1. 找不到原记录硬拒绝
    missing_v, _ = await gate.invoke(
        tool_name="reverse_ledger_adjustment",
        ctx=staff_ctx,
        session=seeded_session,
        raw_arguments={"original_audit_event_id": "AUD-NONEXISTENT", "reason": "核查冲正"},
    )
    assert missing_v.decision is PolicyDecision.DENY

    # 先执行一次独立事务的班次原地更正、一次企业档案变更、一次已发薪追加调整
    engine = create_async_engine(db_url, pool_pre_ping=True)
    sf = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sf() as s, s.begin():
            s_v, _ = await gate.invoke(
                tool_name="correct_shift_record",
                ctx=staff_ctx,
                session=s,
                raw_arguments={
                    "shift_record_id": "SH-20260412-101",
                    "worker_id": "WK-SZ-001",
                    "approved_hours": "4.00",
                    "reason": "初始更正",
                },
            )
            assert s_v.proposal is not None
            await gate.execute_approved(
                tool_name="correct_shift_record",
                ctx=staff_ctx,
                session=s,
                original_arguments=s_v.proposal.arguments,
                proposal_id=s_v.proposal.proposal_id,
                precondition_snapshot=s_v.proposal.precondition_snapshot,
            )
            shift_audit = await s.scalar(
                select(AuditEventRecord)
                .where(
                    AuditEventRecord.event_type == "ledger_write_executed",
                    AuditEventRecord.entity_id == "SH-20260412-101",
                )
                .order_by(AuditEventRecord.created_at.desc())
            )
            assert shift_audit is not None

            c_v, _ = await gate.invoke(
                tool_name="update_client_compliance_profile",
                ctx=staff_ctx,
                session=s,
                raw_arguments={
                    "client_id": "CL-SH-001",
                    "compliance_notes": "合规备注",
                    "reason": "记录",
                },
            )
            assert c_v.proposal is not None
            await gate.execute_approved(
                tool_name="update_client_compliance_profile",
                ctx=staff_ctx,
                session=s,
                original_arguments=c_v.proposal.arguments,
                proposal_id=c_v.proposal.proposal_id,
                precondition_snapshot=c_v.proposal.precondition_snapshot,
            )
            client_audit = await s.scalar(
                select(AuditEventRecord)
                .where(
                    AuditEventRecord.event_type == "ledger_write_executed",
                    AuditEventRecord.entity_id == "CL-SH-001",
                )
                .order_by(AuditEventRecord.created_at.desc())
            )
            assert client_audit is not None

            p_v, _ = await gate.invoke(
                tool_name="adjust_payout_item",
                ctx=staff_ctx,
                session=s,
                raw_arguments={
                    "payout_item_id": "PO-20260414-001",
                    "worker_id": "WK-SH-001",
                    "adjustment_type": "base_pay_supplement",
                    "delta_amount_cny": "100.00",
                    "reason": "已发薪补差",
                },
            )
            assert p_v.proposal is not None
            p_res, _ = await gate.execute_approved(
                tool_name="adjust_payout_item",
                ctx=staff_ctx,
                session=s,
                original_arguments=p_v.proposal.arguments,
                proposal_id=p_v.proposal.proposal_id,
                precondition_snapshot=p_v.proposal.precondition_snapshot,
                decision_note="复核确认",
            )
            orig_adj_id = p_res.data["adjustment_id"]

            # 2. 不支持冲正 Client 变更
            bad_client_v, _ = await gate.invoke(
                tool_name="reverse_ledger_adjustment",
                ctx=staff_ctx,
                session=s,
                raw_arguments={
                    "original_audit_event_id": client_audit.id,
                    "reason": "尝试冲正企业",
                },
            )
            assert bad_client_v.decision is PolicyDecision.DENY

            # 3. 并发验证路径 A（原地恢复）：两个独立会话并发冲正同一班次审计事件
            rv1, _ = await gate.invoke(
                tool_name="reverse_ledger_adjustment",
                ctx=staff_ctx,
                session=s,
                raw_arguments={"original_audit_event_id": shift_audit.id, "reason": "并发冲正1"},
            )
            rv2, _ = await gate.invoke(
                tool_name="reverse_ledger_adjustment",
                ctx=staff_ctx,
                session=s,
                raw_arguments={"original_audit_event_id": shift_audit.id, "reason": "并发冲正2"},
            )
            assert rv1.proposal is not None and rv2.proposal is not None
            assert rv1.proposal.preview["reversal_mode"] == "in_place_restore"

        async def _run_exec(prop: Any) -> str:
            async with sf() as s, s.begin():
                try:
                    await gate.execute_approved(
                        tool_name="reverse_ledger_adjustment",
                        ctx=staff_ctx,
                        session=s,
                        original_arguments=prop.arguments,
                        proposal_id=prop.proposal_id,
                        precondition_snapshot=prop.precondition_snapshot,
                        decision_note="并发冲正审批",
                    )
                    return "ok"
                except (IdempotencyConflictError, DomainValidationError):
                    return "conflict"

        outcomes_a = await asyncio.gather(_run_exec(rv1.proposal), _run_exec(rv2.proposal))
        assert sorted(outcomes_a) == ["conflict", "ok"]

        async with sf() as s:
            restored = await s.get(ShiftRecord, "SH-20260412-101")
            assert restored is not None
            assert restored.approved_hours == Decimal("0.00")
            assert restored.version == 3

            # 再次提案冲正 -> 已被冲正硬拒绝
            again_v, _ = await gate.invoke(
                tool_name="reverse_ledger_adjustment",
                ctx=staff_ctx,
                session=s,
                raw_arguments={"original_audit_event_id": shift_audit.id, "reason": "重复冲正"},
            )
            assert again_v.decision is PolicyDecision.DENY

        # 4. 并发验证路径 B（追加红字）：两个独立会话并发冲正同一 LedgerAdjustment
        async with sf() as s:
            ar1, _ = await gate.invoke(
                tool_name="reverse_ledger_adjustment",
                ctx=staff_ctx,
                session=s,
                raw_arguments={"original_adjustment_id": orig_adj_id, "reason": "红字冲正1"},
            )
            ar2, _ = await gate.invoke(
                tool_name="reverse_ledger_adjustment",
                ctx=staff_ctx,
                session=s,
                raw_arguments={"original_adjustment_id": orig_adj_id, "reason": "红字冲正2"},
            )
            assert ar1.proposal is not None and ar2.proposal is not None
            assert ar1.proposal.preview["reversal_mode"] == "append_only"

        outcomes_b = await asyncio.gather(_run_exec(ar1.proposal), _run_exec(ar2.proposal))
        assert sorted(outcomes_b) == ["conflict", "ok"]

        async with sf() as s:
            paid = await s.get(PayoutItem, "PO-20260414-001")
            assert paid is not None and paid.net_amount_cny == Decimal("672.00")
            revs = (
                await s.scalars(
                    select(LedgerAdjustment).where(
                        LedgerAdjustment.reversal_of_adjustment_id == orig_adj_id
                    )
                )
            ).all()
            assert len(revs) == 1
            assert revs[0].delta_amount_cny == Decimal("-100.00")
            assert revs[0].adjustment_type == "reversal"

            # 5. 验证数据库部分唯一索引直接拦阻重复插入红字冲正
            with pytest.raises(IntegrityError):
                async with s.begin_nested():
                    s.add(
                        LedgerAdjustment(
                            id="ADJ-DUP-TEST",
                            target_entity_type="PayoutItem",
                            target_entity_id="PO-20260414-001",
                            worker_id="WK-SH-001",
                            client_id="CL-SH-001",
                            site_id="SITE-SH-001",
                            settlement_batch_id="SB-SH-202604-01",
                            adjustment_type="reversal",
                            delta_amount_cny=Decimal("-100.00"),
                            reason="绕过应用层重复插入",
                            proposal_id="PROP-DUP-DB-INDEX",
                            reversal_of_adjustment_id=orig_adj_id,
                            created_at=FIXED_AS_OF,
                        )
                    )
                    await s.flush()

        # 6. 原地变更后发生后续叠改 -> 自动转为追加反向红字，保留原行
        async with sf() as s, s.begin():
            s2_v1, _ = await gate.invoke(
                tool_name="correct_shift_record",
                ctx=staff_ctx,
                session=s,
                raw_arguments={
                    "shift_record_id": "SH-20260412-101",
                    "worker_id": "WK-SZ-001",
                    "approved_hours": "2.00",
                    "reason": "第一次新更正",
                },
            )
            assert s2_v1.proposal is not None
            await gate.execute_approved(
                tool_name="correct_shift_record",
                ctx=staff_ctx,
                session=s,
                original_arguments=s2_v1.proposal.arguments,
                proposal_id=s2_v1.proposal.proposal_id,
                precondition_snapshot=s2_v1.proposal.precondition_snapshot,
            )
            first_new_audit = await s.scalar(
                select(AuditEventRecord)
                .where(
                    AuditEventRecord.event_type == "ledger_write_executed",
                    AuditEventRecord.entity_id == "SH-20260412-101",
                )
                .order_by(AuditEventRecord.created_at.desc())
            )
            assert first_new_audit is not None
            # 后续叠改使版本不再连续
            s2_v2, _ = await gate.invoke(
                tool_name="correct_shift_record",
                ctx=staff_ctx,
                session=s,
                raw_arguments={
                    "shift_record_id": "SH-20260412-101",
                    "worker_id": "WK-SZ-001",
                    "approved_hours": "3.00",
                    "reason": "叠改工时",
                },
            )
            assert s2_v2.proposal is not None
            await gate.execute_approved(
                tool_name="correct_shift_record",
                ctx=staff_ctx,
                session=s,
                original_arguments=s2_v2.proposal.arguments,
                proposal_id=s2_v2.proposal.proposal_id,
                precondition_snapshot=s2_v2.proposal.precondition_snapshot,
            )
            rev_stacked_v, _ = await gate.invoke(
                tool_name="reverse_ledger_adjustment",
                ctx=staff_ctx,
                session=s,
                raw_arguments={
                    "original_audit_event_id": first_new_audit.id,
                    "reason": "叠改后冲正",
                },
            )
            assert rev_stacked_v.proposal is not None
            assert rev_stacked_v.proposal.preview["reversal_mode"] == "append_only"
            stacked_res, _ = await gate.execute_approved(
                tool_name="reverse_ledger_adjustment",
                ctx=staff_ctx,
                session=s,
                original_arguments=rev_stacked_v.proposal.arguments,
                proposal_id=rev_stacked_v.proposal.proposal_id,
                precondition_snapshot=rev_stacked_v.proposal.precondition_snapshot,
                decision_note="叠改后追加红字冲正",
            )
            assert stacked_res.data["reversal_mode"] == "append_only"
            assert stacked_res.data["delta_hours"] == "-2.00"
            stacked_shift = await s.get(ShiftRecord, "SH-20260412-101")
            assert stacked_shift is not None and stacked_shift.approved_hours == Decimal("3.00")
    finally:
        await engine.dispose()


async def test_all_nine_read_tools_echo_ledger_adjustments_with_scope_and_guard(
    seeded_session: AsyncSession,
) -> None:
    """验证 9 个只读台账工具统一回显台账调整、差额与净额，严守数据域并支持护栏与证据展示。"""
    from wings.domain_ledger.internal_read_tools import (
        get_high_risk_pending_overview,
        get_settlement_batch_summary,
        get_worker_recent_shifts_and_payouts,
        search_workers_read_only,
    )
    from wings.domain_ledger.models import LedgerAdjustment
    from wings.intake_and_guard import evaluate_post_guardrail
    from wings.intake_and_guard.post_guard import PostGuardInput
    from wings.intake_and_guard.prescreen import PreScreenResult
    from wings.platform.hitl.models import ApprovalRequest, DispositionPlan
    from wings.platform.workspace.projection import humanize_evidence
    from wings.shared import (
        AllowedEvidenceItem,
        EvidenceCitation,
        EvidenceVerificationStatus,
        RiskLevel,
    )
    from wings.verticals.staff_copilot.workflow import humanize_copilot_evidence

    # 在 SH-20260410-001（WK-SH-001）与 PO-20260414-001（WK-SH-001 / SB-SH-202604-01）插入调整
    shift_adj = LedgerAdjustment(
        id="ADJ-ECHO-SH-1",
        target_entity_type="ShiftRecord",
        target_entity_id="SH-20260410-001",
        worker_id="WK-SH-001",
        client_id="CL-SH-001",
        site_id="SITE-SH-001",
        settlement_batch_id="SB-SH-202604-01",
        adjustment_type="overtime_supplement",
        delta_hours=Decimal("1.50"),
        delta_amount_cny=Decimal("42.00"),
        reason="核实加班漏计补录",
        proposal_id="PROP-ECHO-SH-1",
        created_at=FIXED_AS_OF,
    )
    payout_adj = LedgerAdjustment(
        id="ADJ-ECHO-PO-1",
        target_entity_type="PayoutItem",
        target_entity_id="PO-20260414-001",
        worker_id="WK-SH-001",
        client_id="CL-SH-001",
        site_id="SITE-SH-001",
        settlement_batch_id="SB-SH-202604-01",
        adjustment_type="base_pay_supplement",
        delta_hours=None,
        delta_amount_cny=Decimal("120.00"),
        reason="补发基础薪资差额",
        proposal_id="PROP-ECHO-PO-1",
        created_at=FIXED_AS_OF,
    )
    seeded_session.add_all([shift_adj, payout_adj])
    await seeded_session.flush()

    w_tools = WorkerLedgerTools(
        seeded_session, WorkerBoundContext(worker_id="WK-SH-001", as_of=FIXED_AS_OF)
    )
    # 1. get_worker_shift_attendance
    s_env = await w_tools.get_worker_shift_attendance(
        date_from=date(2026, 4, 10), date_to=date(2026, 4, 12)
    )
    s_hit = next(r for r in s_env.data if r["shift_id"] == "SH-20260410-001")
    assert s_hit["adjustment_delta_hours"] == 1.5
    assert s_hit["adjustment_delta_amount_cny"] == 42.0
    assert s_hit["adjusted_total_hours"] == 9.5
    assert any(e.source_type == EvidenceSourceType.LEDGER_ADJUSTMENT for e in s_env.evidence_index)
    # 无调整班次
    s_clean = next(r for r in s_env.data if r["shift_id"] != "SH-20260410-001")
    assert s_clean["ledger_adjustments"] == []

    # 2. get_worker_payout_breakdown
    p_env = await w_tools.get_worker_payout_breakdown(
        date_from=date(2026, 4, 8), date_to=date(2026, 4, 14)
    )
    p_hit = p_env.data[0]
    assert p_hit["adjustment_delta_amount_cny"] == 120.0
    assert p_hit["adjusted_net_amount_cny"] == 792.0
    assert any(e.record_id == "ADJ-ECHO-PO-1" for e in p_env.evidence_index)

    # 3. get_worker_engagement_summary
    e_env = await w_tools.get_worker_engagement_summary()
    assert e_env.data["ledger_adjustment_count"] == 2
    assert e_env.data["adjustment_delta_hours"] == 1.5
    assert e_env.data["adjustment_delta_amount_cny"] == 162.0
    assert any(e.source_type == EvidenceSourceType.LEDGER_ADJUSTMENT for e in e_env.evidence_index)

    # 4. get_settlement_batch_audit & 5. get_client_compliance_profile
    c_tools = ClientLedgerTools(
        seeded_session, ClientBoundContext(client_id="CL-SH-001", as_of=FIXED_AS_OF)
    )
    b_env = await c_tools.get_settlement_batch_audit(batch_id="BATCH-SH-202604-01")
    assert b_env.data[0]["adjustment_delta_amount_cny"] == 162.0
    assert abs(
        b_env.data[0]["adjusted_total_amount_cny"] - (b_env.data[0]["total_amount_cny"] + 162.0)
    ) < 1e-6
    prof_env = await c_tools.get_client_compliance_profile()
    assert prof_env.data["recent_settlement_batches"][0]["ledger_adjustment_count"] == 2

    # 6. search_workers_read_only & 7. get_worker_recent_shifts_and_payouts
    sw_env = await search_workers_read_only(seeded_session, "WK-SH-001")
    assert sw_env.data[0]["ledger_adjustment_count"] == 2
    assert sw_env.data[0]["adjustment_delta_amount_cny"] == 162.0
    recent_env = await get_worker_recent_shifts_and_payouts(seeded_session, "WK-SH-001", days=14)
    assert any(p["adjustment_delta_amount_cny"] == 120.0 for p in recent_env.data["payouts"])

    # 8. get_settlement_batch_summary
    bs_env = await get_settlement_batch_summary(seeded_session, "BATCH-SH-202604-01")
    assert bs_env.data[0]["adjustment_delta_amount_cny"] == 162.0

    # 9. get_high_risk_pending_overview（挂接一条待审工单验证调整计数与证据）
    from wings.domain_ledger.models import Ticket

    ticket = Ticket(
        id="TKT-ECHO-1",
        worker_id="WK-SH-001",
        client_id="CL-SH-001",
        site_id="SITE-SH-001",
        status="pending_approval",
        turn_no=1,
        risk_level="medium",
        prescreen_risk_level="medium",
        thread_id="tkt-TKT-ECHO-1",
        created_at=FIXED_AS_OF,
        updated_at=FIXED_AS_OF,
    )
    plan = DispositionPlan(
        id="DSP-ECHO-1",
        entity_type="Ticket",
        entity_id="TKT-ECHO-1",
        turn_no=1,
        risk_level="medium",
        intent="pay_audit",
        summary="核对台账调整",
        proposed_reply="已核对",
        evidence_citations=[],
        guardrail_reasons=[],
        auto_closable=False,
        idempotency_key="echo:plan:1",
        created_at=FIXED_AS_OF,
    )
    appr = ApprovalRequest(
        id="APR-ECHO-1",
        entity_type="Ticket",
        entity_id="TKT-ECHO-1",
        turn_no=1,
        disposition_plan_id="DSP-ECHO-1",
        status="pending",
        risk_level="medium",
        assigned_role="Operator",
        due_at=FIXED_AS_OF,
        guardrail_reasons=[],
        idempotency_key="echo:appr:1",
        created_at=FIXED_AS_OF,
        updated_at=FIXED_AS_OF,
    )
    seeded_session.add_all([ticket, plan, appr])
    await seeded_session.flush()
    ov_env = await get_high_risk_pending_overview(seeded_session, "Operator")
    ov_hit = next(it for it in ov_env.data["items"] if it["entity_id"] == "TKT-ECHO-1")
    assert ov_hit["ledger_adjustment_count"] == 2
    assert any(e.source_type == EvidenceSourceType.LEDGER_ADJUSTMENT for e in ov_env.evidence_index)

    # DataScope 隔离：深圳站点范围不可看到上海调整记录
    sz_scope = DataScope.restricted(client_ids=["CL-SZ-001"])
    sz_bs_env = await get_settlement_batch_summary(
        seeded_session, "BATCH-SH-202604-01", data_scope=sz_scope
    )
    assert sz_bs_env.data == []
    sz_w_tools = WorkerLedgerTools(
        seeded_session,
        WorkerBoundContext(worker_id="WK-SH-001", as_of=FIXED_AS_OF, data_scope=sz_scope),
    )
    sz_sum_env = await sz_w_tools.get_worker_engagement_summary()
    assert sz_sum_env.empty_reason == "no_records_in_range"

    # 后置护栏校验 LEDGER_ADJUSTMENT 证据与工作空间/Copilot 人类可读展示
    adj_ev = next(e for e in p_env.evidence_index if e.record_id == "ADJ-ECHO-PO-1")
    guard_ok = evaluate_post_guardrail(
        PostGuardInput(
            prescreen=PreScreenResult(
                risk_floor=RiskLevel.LOW,
                redacted_content="核对补发差额",
                original_length=6,
                rule_set_version="v1",
            ),
            llm_risk_level=RiskLevel.LOW,
            llm_citations=[
                EvidenceCitation(
                    source_type=EvidenceSourceType.LEDGER_ADJUSTMENT,
                    record_id=adj_ev.record_id,
                    verified_facts=dict(adj_ev.verified_facts),
                )
            ],
            proposed_reply="已核实此前存在补差记录。",
            allowed_evidence_index=[
                AllowedEvidenceItem(
                    source_type=adj_ev.source_type,
                    record_id=adj_ev.record_id,
                    verified_facts=dict(adj_ev.verified_facts),
                )
            ],
        )
    )
    assert (
        guard_ok.verified_citations[0].verification_status == EvidenceVerificationStatus.VERIFIED
    )
    ws_summary, ws_items = humanize_evidence(guard_ok.verified_citations)
    cp_summary, cp_items = humanize_copilot_evidence(
        [
            AllowedEvidenceItem(
                source_type=adj_ev.source_type,
                record_id=adj_ev.record_id,
                verified_facts=dict(adj_ev.verified_facts),
            )
        ]
    )
    assert "台账调整记录" in ws_summary and ws_items[0].label == "台账调整记录"
    assert "台账调整记录" in cp_summary and cp_items[0].label == "台账调整记录"
