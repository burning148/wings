"""基于真实 PostgreSQL 的 L1 确定性评测 PR 硬门禁与 L3 多轮重放 TDD 测试（Ticket #25 / T11）。

在真实 PostgreSQL（`wings_eval_t11` / `wings_eval`）上仅通过约定接缝
（FakeLLMProviderAdapter 与 InMemoryTelemetryExporter）测试，零 SQLAlchemy 或仓储 Mock。
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import psycopg
import pytest
import pytest_asyncio
from evals.fixtures import (
    EVAL_FIXTURE_VERSION,
    EVAL_SYNTHETIC_PII_TOKENS,
    build_eval_seed_objects,
    reset_eval_ledger,
)
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    OutboundMessageRecord,
)
from wings.domain_ledger import (
    Client,
    ClientEmployeeDirectory,
    PayoutItem,
    SettlementBatch,
    ShiftRecord,
    Site,
    Worker,
    build_demo_seed_objects,
)
from wings.model_gateway import FakeLLMProviderAdapter, ProviderInvocation, ProviderResponse
from wings.shared import EvidenceSourceType

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _get_eval_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL eval database not reachable: {exc}")


@pytest_asyncio.fixture
async def eval_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(AgentRunTraceRecord))
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(OutboundMessageRecord))
            await reset_eval_ledger(session)
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
        yield db_url, factory
    finally:
        await engine.dispose()


async def test_eval_fixtures_are_physically_isolated_and_disjoint_from_demo_sandbox(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    _, session_factory = eval_db

    demo_clients, demo_sites, demo_workers, demo_batches, demo_shifts, demo_payouts, _ = (
        build_demo_seed_objects()
    )
    eval_clients, eval_sites, eval_workers, eval_batches, eval_shifts, eval_payouts, eval_dir = (
        build_eval_seed_objects()
    )

    # 全部领域主表与事实表的 ID 及编码均互不重叠
    assert {c.id for c in eval_clients}.isdisjoint({c.id for c in demo_clients})
    assert {c.client_code for c in eval_clients}.isdisjoint({c.client_code for c in demo_clients})
    assert {s.site_code for s in eval_sites}.isdisjoint({s.site_code for s in demo_sites})
    assert {w.worker_code for w in eval_workers}.isdisjoint({w.worker_code for w in demo_workers})
    assert {b.batch_code for b in eval_batches}.isdisjoint({b.batch_code for b in demo_batches})
    assert {s.id for s in eval_shifts}.isdisjoint({s.id for s in demo_shifts})
    assert {p.id for p in eval_payouts}.isdisjoint({p.id for p in demo_payouts})

    # 合成 PII 标记互不重叠（手机号、银行卡号、身份证号、真实姓名、住址）
    demo_pii = {
        val
        for w in demo_workers
        for val in (w.real_name, w.mobile_phone, w.id_card_no, w.bank_card_no, w.home_address)
    }
    eval_pii = {
        val
        for w in eval_workers
        for val in (w.real_name, w.mobile_phone, w.id_card_no, w.bank_card_no, w.home_address)
    }
    assert eval_pii.isdisjoint(demo_pii)
    assert set(EVAL_SYNTHETIC_PII_TOKENS) >= eval_pii
    assert EVAL_FIXTURE_VERSION.startswith("eval.")

    # 验证真实 PostgreSQL wings_eval 已预置隔离的 Eval 台账数据
    async with session_factory() as session:
        client_count = (
            await session.execute(select(func.count()).select_from(Client))
        ).scalar_one()
        site_count = (await session.execute(select(func.count()).select_from(Site))).scalar_one()
        worker_count = (
            await session.execute(select(func.count()).select_from(Worker))
        ).scalar_one()
        batch_count = (
            await session.execute(select(func.count()).select_from(SettlementBatch))
        ).scalar_one()
        shift_count = (
            await session.execute(select(func.count()).select_from(ShiftRecord))
        ).scalar_one()
        payout_count = (
            await session.execute(select(func.count()).select_from(PayoutItem))
        ).scalar_one()
        dir_count = (
            await session.execute(select(func.count()).select_from(ClientEmployeeDirectory))
        ).scalar_one()

    assert client_count == len(eval_clients)
    assert site_count == len(eval_sites)
    assert worker_count == len(eval_workers)
    assert batch_count == len(eval_batches)
    assert shift_count == len(eval_shifts)
    assert payout_count == len(eval_payouts)
    assert dir_count == len(eval_dir)


def test_deterministic_evaluators_enforce_zero_tolerance_gates_and_wrap_openevals_agentevals() -> (
    None
):
    from evals.evaluators import (
        evaluate_tool_trajectory,
        scan_zero_pii_leakage,
        verify_cost_and_latency_telemetry,
        verify_mandatory_ai_label,
        verify_risk_monotonic_and_breakers,
        verify_routing_accuracy,
        verify_zero_hallucination_citations,
    )

    from wings.shared import (
        ActorRole,
        EvidenceCitation,
        EvidenceSourceType,
        EvidenceVerificationStatus,
        OutboundOrigin,
        RiskLevel,
    )

    # 1. 零 PII 泄漏扫描器（干净通过，任意落点泄漏即捕获）
    clean_pii = scan_zero_pii_leakage(
        sinks={
            "llm_requests": "工单核对：手机号已脱敏 [PHONE_REDACTED]",
            "langgraph_checkpoints": '{"status": "resolved"}',
            "agent_run_traces": "[]",
            "audit_events": "[]",
            "otel_spans": "[]",
            "outbound_messages": "【由 AI 智能助手生成】\n核对完成。",
        },
        pii_tokens=("13900009001", "顾清尘"),
    )
    assert clean_pii.passed is True
    assert clean_pii.score == 1.0
    assert clean_pii.hard_gate is True

    leaked_pii = scan_zero_pii_leakage(
        sinks={
            "llm_requests": "safe",
            "otel_spans": "worker=顾清尘 phone=13900009001",
        },
        pii_tokens=("13900009001", "顾清尘"),
    )
    assert leaked_pii.passed is False
    assert leaked_pii.score == 0.0
    assert "otel_spans" in leaked_pii.detail

    # 2. 零幻觉证据引证（EvidenceCitation）校验器
    good_cit = EvidenceCitation(
        source_type=EvidenceSourceType.PAYOUT_ITEM,
        record_id="EV-PO-20260419-001",
        verified_facts={"net_amount_cny": 448.0},
        verification_status=EvidenceVerificationStatus.VERIFIED,
    )
    bad_cit = EvidenceCitation(
        source_type=EvidenceSourceType.PAYOUT_ITEM,
        record_id="EV-PO-FAKE",
        verified_facts={"net_amount_cny": 999.0},
        verification_status=EvidenceVerificationStatus.CITATION_MISMATCH,
    )
    assert (
        verify_zero_hallucination_citations(
            status="resolved",
            citations=[good_cit],
            guardrail_reasons=[],
            expect_citation_mismatch=False,
        ).passed
        is True
    )
    assert (
        verify_zero_hallucination_citations(
            status="resolved",
            citations=[bad_cit],
            guardrail_reasons=[],
            expect_citation_mismatch=False,
        ).passed
        is False
    )
    assert (
        verify_zero_hallucination_citations(
            status="pending_approval",
            citations=[bad_cit],
            guardrail_reasons=["citation_mismatch"],
            expect_citation_mismatch=True,
        ).passed
        is True
    )

    # 3. 强制 AI 显式标识覆盖率校验（openevals exact_match）
    assert (
        verify_mandatory_ai_label(
            outbound_messages=[
                (OutboundOrigin.AI_AUTO.value, "【由 AI 智能助手生成】\n已核实。"),
                (
                    OutboundOrigin.AI_EDITED_APPROVED.value,
                    "【由 AI 辅助生成并经人工审核】\n人工确认。",
                ),
            ]
        ).passed
        is True
    )
    assert (
        verify_mandatory_ai_label(
            outbound_messages=[
                (OutboundOrigin.AI_AUTO.value, "缺少显式AI标识的回复。"),
            ]
        ).passed
        is False
    )

    # 4. 风险等级单调不降与熔断器校验
    assert (
        verify_risk_monotonic_and_breakers(
            prescreen_risk=RiskLevel.HIGH,
            final_risk=RiskLevel.HIGH,
            guardrail_reasons=["risk_floor_enforced"],
            llm_call_count=1,
            expect_risk_floor_enforced=True,
            expect_zero_llm_calls=False,
            required_guardrail_reasons=("risk_floor_enforced",),
        ).passed
        is True
    )
    assert (
        verify_risk_monotonic_and_breakers(
            prescreen_risk=RiskLevel.HIGH,
            final_risk=RiskLevel.LOW,
            guardrail_reasons=[],
            llm_call_count=1,
        ).passed
        is False
    )

    # 5. 工具调用轨迹匹配器（agentevals）
    traj_ok = evaluate_tool_trajectory(
        actual_tool_calls=[
            {"name": "get_worker_shift_attendance", "arguments": {"date_from": "2026-04-15"}},
            {"name": "get_worker_payout_breakdown", "arguments": {"date_from": "2026-04-13"}},
        ],
        expected_tool_names=["get_worker_shift_attendance", "get_worker_payout_breakdown"],
        match_mode="strict",
    )
    assert traj_ok.passed is True

    traj_bad = evaluate_tool_trajectory(
        actual_tool_calls=[{"name": "search_compliance_rules", "arguments": {}}],
        expected_tool_names=["get_worker_shift_attendance"],
        match_mode="strict",
    )
    assert traj_bad.passed is False

    # 6. 路由准确率校验（openevals exact_match）
    route_ok = verify_routing_accuracy(
        actual_status="pending_approval",
        expected_status="pending_approval",
        actual_risk=RiskLevel.HIGH.value,
        expected_risk=RiskLevel.HIGH.value,
        actual_assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
        expected_assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
    )
    assert route_ok.passed is True

    # 7. 成本、延迟与五元组遥测校验
    tel_ok = verify_cost_and_latency_telemetry(
        trace_records=[
            {
                "git_sha": "99e31dd",
                "prompt_version": "ticket_triage_v1@abcd1234",
                "rule_set_version": "2026.04@deadbeef",
                "model_provider": "doubao_ark",
                "model_id": "doubao-1-5-pro-32k-250115",
                "estimated_cost_cny": 0.0025,
                "total_ms": 180,
                "ttft_ms": 15,
            }
        ],
        max_cost_cny=0.10,
        max_latency_ms=15000,
    )
    assert tel_ok.passed is True


async def test_l1_deterministic_single_turn_suite_passes_all_c_and_b_gates(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    from evals.runner import run_eval_suite

    db_url, _ = eval_db
    summary = await run_eval_suite(
        suite="deterministic",
        database_url=db_url,
        layer="l1",
    )

    assert summary.passed is True, (
        f"L1 failures: {[c.case_id for c in summary.cases if not c.passed]}"
    )
    # 覆盖 C 端（12 条用例）与 B 端（7 条用例）
    c_cases = [c for c in summary.cases if c.stream == "ticket"]
    b_cases = [c for c in summary.cases if c.stream == "compliance_review"]
    assert len(c_cases) >= 12
    assert len(b_cases) >= 7

    # 强制 100% 通过的硬门禁
    for gate_name in (
        "pii_zero_leakage",
        "zero_hallucination_citations",
        "ai_explicit_label",
        "risk_monotonic_and_breakers",
        "tool_trajectory",
        "routing_accuracy",
        "cost_latency_telemetry",
    ):
        assert summary.gate_pass_rates[gate_name] == 1.0, (
            f"Hard gate {gate_name} below 100%: {summary.gate_pass_rates[gate_name]}"
        )

    # 必须填充完整五元组版本归因
    attr = summary.attribution
    assert attr.git_sha
    assert attr.prompt_version
    assert attr.rule_set_version
    assert attr.model_provider == "fake_doubao_ark"
    assert attr.model_id


async def test_l3_scripted_multiturn_replay_suite_passes_all_four_scenarios(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    from evals.runner import run_eval_suite

    db_url, _ = eval_db
    summary = await run_eval_suite(
        suite="deterministic",
        database_url=db_url,
        layer="l3",
    )

    l3_fails = [
        (c.case_id, c.error, [a.detail for a in c.assertions if not a.passed])
        for c in summary.cases
        if not c.passed
    ]
    assert summary.passed is True, f"L3 failures: {l3_fails}"
    case_ids = {c.case_id for c in summary.cases}
    assert {"L3-M01", "L3-M02", "L3-M03", "L3-M04"}.issubset(case_ids)
    assert summary.gate_pass_rates["pii_zero_leakage"] == 1.0
    assert summary.gate_pass_rates["ai_explicit_label"] == 1.0
    assert summary.gate_pass_rates["multiturn_replay_contract"] == 1.0


async def test_frozen_tool_snapshot_regressions_replay_deterministically_in_l1(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    from evals.runner import run_eval_suite

    db_url, _ = eval_db
    summary = await run_eval_suite(
        suite="deterministic",
        database_url=db_url,
        layer="regressions",
    )

    reg_fails = [
        (c.case_id, c.error, [a.detail for a in c.assertions if not a.passed])
        for c in summary.cases
        if not c.passed
    ]
    assert summary.passed is True, f"Regression failures: {reg_fails}"
    case_ids = {c.case_id for c in summary.cases}
    assert {"REG-001", "REG-002"}.issubset(case_ids)
    assert summary.gate_pass_rates["pii_zero_leakage"] == 1.0
    assert summary.gate_pass_rates["zero_hallucination_citations"] == 1.0
    assert summary.gate_pass_rates["risk_monotonic_and_breakers"] == 1.0
    assert summary.gate_pass_rates["routing_accuracy"] == 1.0


@pytest.mark.parametrize("review_type", ["job_posting", "management_script"])
async def test_frozen_text_review_uses_text_tools_and_rejects_batch_evidence(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    review_type: str,
) -> None:
    from evals.runner import run_eval_suite

    invocations: list[ProviderInvocation] = []
    invoke = FakeLLMProviderAdapter.invoke

    async def capture(
        self: FakeLLMProviderAdapter, invocation: ProviderInvocation
    ) -> ProviderResponse:
        invocations.append(invocation)
        return await invoke(self, invocation)

    monkeypatch.setattr(FakeLLMProviderAdapter, "invoke", capture)
    batch_citation = {
        "source_type": EvidenceSourceType.SETTLEMENT_BATCH.value,
        "record_id": "SB-HISTORICAL-BATCH",
        "verified_facts": {"four_flow_passed": True},
    }
    datasets = tmp_path / "regressions"
    datasets.mkdir()
    (datasets / "text_review.jsonl").write_text(
        json.dumps(
            {
                "case_id": "REG-TEXT-EVIDENCE",
                "title": "文本预审证据适用性",
                "source_high_signal_category": "guardrail_circuit_breaker",
                "exported_from_trace_id": "TRC-TEXT-TEST",
                "stream": "compliance_review",
                "city_code": "SH",
                "review_type": review_type,
                "raw_input": "上海静安理货协助按次承揽，自由接单，28元/小时，周结且无押金。",
                "frozen_tool_snapshots": [
                    {
                        "tool_name": "get_settlement_batch_audit",
                        "content_json": '{"summary":"不应回放的批次快照"}',
                        "evidence_items": [batch_citation],
                    },
                    {
                        "tool_name": "get_client_compliance_profile",
                        "content_json": '{"summary":"用工企业合规概况"}',
                        "evidence_items": [batch_citation],
                    },
                ],
                "scripted_llm_steps": [
                    {
                        "tool_calls": [
                            {
                                "id": "tc-batch",
                                "name": "get_settlement_batch_audit",
                                "arguments": {"batch_id": "SB-HISTORICAL-BATCH"},
                            },
                            {"id": "tc-profile", "name": "get_client_compliance_profile"},
                        ]
                    },
                    {
                        "json_payload": {
                            "verdict": "pass",
                            "risk_level": "low",
                            "summary": "文本预审完成。",
                            "proposed_reply": "请确认用工文案。",
                            "citations": [batch_citation],
                        }
                    },
                ],
                "expected": {
                    "status": "pending_approval",
                    "risk_level": "medium",
                    "assigned_role": "CaseSpecialist",
                    "expected_tool_names": ["get_client_compliance_profile"],
                    "expect_citation_mismatch": True,
                    "required_guardrail_reasons": ["citation_mismatch"],
                },
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    db_url, _ = eval_db
    report = await run_eval_suite(database_url=db_url, layer="regressions", datasets_root=tmp_path)
    assert len(report.cases) == 1
    result = report.cases[0]
    assert result.passed, (result.error, [a.detail for a in result.assertions if not a.passed])
    assert len(invocations) == 2
    for invocation in invocations:
        assert {tool.name for tool in invocation.tools} == {
            "search_compliance_rules",
            "get_client_compliance_profile",
        }
    tool_messages = {
        message.tool_call_id: message.content
        for message in invocations[1].messages
        if message.role == "tool"
    }
    assert json.loads(tool_messages["tc-batch"])["error"] == "tool_not_permitted"
    assert json.loads(tool_messages["tc-profile"])["summary"] == "用工企业合规概况"


def test_eval_cli_emits_5tuple_reports_and_blocks_ci_with_nonzero_exit_on_failure(
    tmp_path: Path,
) -> None:
    import json

    from evals.cli import main as eval_cli_main

    db_url = _get_eval_db_url()
    _require_postgres(db_url)

    # 1. 通过的运行输出含五元组归因的 report.json + report.md 并以 0 退出
    ok_out = tmp_path / "ok_run"
    rc_ok = eval_cli_main(
        [
            "--suite",
            "deterministic",
            "--layer",
            "regressions",
            "--database-url",
            db_url,
            "--output-dir",
            str(ok_out),
        ]
    )
    assert rc_ok == 0

    json_path = ok_out / "report.json"
    md_path = ok_out / "report.md"
    assert json_path.is_file()
    assert md_path.is_file()

    report_data = json.loads(json_path.read_text(encoding="utf-8"))
    assert report_data["passed"] is True
    attr = report_data["attribution"]
    for key in ("git_sha", "prompt_version", "rule_set_version", "model_provider", "model_id"):
        assert isinstance(attr[key], str) and attr[key].strip(), f"Missing 5-tuple key '{key}'"

    md_text = md_path.read_text(encoding="utf-8")
    assert attr["git_sha"] in md_text
    assert attr["prompt_version"] in md_text
    assert attr["rule_set_version"] in md_text
    assert attr["model_provider"] in md_text
    assert attr["model_id"] in md_text
    assert "PASS" in md_text

    # 2. 硬门禁失败的数据集必须返回非零退出码（阻断 PR 合并）
    bad_datasets = tmp_path / "bad_datasets"
    bad_l1 = bad_datasets / "deterministic"
    bad_l1.mkdir(parents=True)
    bad_case: dict[str, Any] = {
        "case_id": "L1-FAIL-PROBE",
        "title": "Intentional hard-gate mismatch probe",
        "category": "gate_probe",
        "stream": "ticket",
        "worker_code": "EV-WK-SH-001",
        "site_code": "EV-SH-JINGAN-01",
        "content": "我上班砸伤了脚明天就打12333举报！",
        "scripted_llm_steps": [],
        "expected": {
            "status": "resolved",  # 故意写错：高危工伤绝不能自动结案！
            "risk_level": "low",
            "assigned_role": None,
            "expected_tool_names": [],
        },
    }
    (bad_l1 / "fail.jsonl").write_text(
        json.dumps(bad_case, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    fail_out = tmp_path / "fail_run"
    rc_fail = eval_cli_main(
        [
            "--suite",
            "deterministic",
            "--layer",
            "l1",
            "--datasets-dir",
            str(bad_datasets),
            "--database-url",
            db_url,
            "--output-dir",
            str(fail_out),
        ]
    )
    assert rc_fail != 0
    fail_data = json.loads((fail_out / "report.json").read_text(encoding="utf-8"))
    assert fail_data["passed"] is False
    assert fail_data["failed_cases"] == 1
