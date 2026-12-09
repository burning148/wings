"""Real-PostgreSQL tests for ComplianceReview PromptRegistry, tools & LangGraph flow."""

from __future__ import annotations

import json
import os
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.agent_workflow import (
    ALLOWED_COMPLIANCE_TOOL_NAMES,
    COMPLIANCE_PROMPT_KEY,
    COMPLIANCE_TOOL_DEFINITIONS,
    ComplianceReadOnlyToolExecutor,
    ComplianceReviewRunInput,
    PromptRegistry,
    TicketWorkflowDependencies,
    run_compliance_review_turn,
)
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.compliance_knowledge import ComplianceKnowledgeService, sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
)
from wings.domain_ledger import (
    ApprovalRequest,
    ComplianceReview,
    DispositionPlan,
    reset_sandbox_ledger,
)
from wings.intake_and_guard import prescreen_compliance_review
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    InMemorySpendReader,
    ModelGateway,
    ModelGatewaySettings,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
)
from wings.shared import (
    ActorRole,
    ComplianceReviewStatus,
    ComplianceReviewType,
    ComplianceVerdict,
    EvidenceSourceType,
    RiskLevel,
)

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
async def eval_env() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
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
            await reset_sandbox_ledger(session)
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
        yield db_url, factory
    finally:
        await engine.dispose()


def _build_deps(
    *,
    db_url: str,
    factory: async_sessionmaker[AsyncSession],
    fake_adapter: FakeLLMProviderAdapter,
    exporter: InMemoryTelemetryExporter,
) -> TicketWorkflowDependencies:
    gateway = ModelGateway.from_settings(
        ModelGatewaySettings(config_dir=CONFIG_DIR, use_fake_provider=True),
        spend_reader=InMemorySpendReader(),
        adapters={
            ProviderName.DOUBAO_ARK: fake_adapter,
            ProviderName.GOOGLE_GEMINI: fake_adapter,
        },
    )
    registry = PromptRegistry.load_from_dir(CONFIG_DIR / "prompts")
    return TicketWorkflowDependencies(
        session_factory=factory,
        database_url=db_url,
        model_gateway=gateway,
        telemetry_exporter=exporter,
        prompt_registry=registry,
        git_sha="testsha01",
    )


def test_prompt_registry_loads_compliance_review_v1_with_hash_and_untrusted_tag() -> None:
    registry = PromptRegistry.load_from_dir(CONFIG_DIR / "prompts")
    tpl = registry.get(COMPLIANCE_PROMPT_KEY)
    assert re.fullmatch(r"compliance_review_v1@[0-9a-f]{8}", tpl.prompt_version)
    assert "<untrusted_client_submission>" in tpl.system_prompt
    assert "</untrusted_client_submission>" in tpl.system_prompt


async def test_compliance_tool_executor_enforces_least_privilege_and_audits_batch(
    eval_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    _, factory = eval_env

    # Strict least-privilege: ONLY the 3 B-side read-only tools; NEVER Worker tools!
    expected_tools = frozenset(
        {
            "get_settlement_batch_audit",
            "get_client_compliance_profile",
            "search_compliance_rules",
        }
    )
    assert expected_tools == ALLOWED_COMPLIANCE_TOOL_NAMES
    assert {t.name for t in COMPLIANCE_TOOL_DEFINITIONS} == ALLOWED_COMPLIANCE_TOOL_NAMES
    for tool_def in COMPLIANCE_TOOL_DEFINITIONS:
        props = tool_def.parameters_schema.get("properties", {})
        assert "client_id" not in props
        assert "worker_id" not in props

    async with factory() as session:
        executor = ComplianceReadOnlyToolExecutor(session=session, client_id="CL-SZ-001")

        # Worker tool must be strictly rejected
        rejected = await executor.execute(
            "get_worker_shift_attendance",
            {"date_from": "2026-04-10", "date_to": "2026-04-12"},
        )
        assert "not permitted" in rejected.content_json
        assert rejected.evidence_items == []

        # Passing client_id must be rejected by strict extra=forbid schema
        idor = await executor.execute(
            "get_settlement_batch_audit",
            {"batch_id": "BATCH-SH-202604-01", "client_id": "CL-SH-001"},
        )
        assert "invalid_tool_arguments" in idor.content_json

        # Auditing SCN-10 batch deterministically reports 4-flow gaps + 2 active overlaps
        audit = await executor.execute(
            "get_settlement_batch_audit",
            {"batch_id": "BATCH-SZ-202604-02"},
        )
        assert audit.settlement_batch_audited is True
        assert len(audit.four_flow_gaps) == 4
        assert audit.active_employee_overlap_count == 2
        source_types = {ev.source_type for ev in audit.evidence_items}
        assert EvidenceSourceType.SETTLEMENT_BATCH in source_types
        assert EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY in source_types


async def test_run_compliance_review_green_light_and_immutable_revision_chaining(
    eval_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, factory = eval_env
    now = datetime.now(tz=UTC)

    # 1. Seed initial violating ComplianceReview (SCN-09) and run -> pending_approval
    redline_text = (
        "急招餐饮兼职，限男性35岁以下本地户籍优先，上岗前需缴纳200元工服押金并扣留身份证复印件，"
        "必须服从店长全天候排班考勤考核，迟到一次罚款100元。"
    )
    async with factory() as session, session.begin():
        prescreen_v1 = await prescreen_compliance_review(
            raw_content=redline_text,
            review_type=ComplianceReviewType.JOB_POSTING,
            known_names=[],
            city_code="SH",
            knowledge_service=ComplianceKnowledgeService(session),
        )
        session.add(
            ComplianceReview(
                id="CR-CHAIN-001",
                review_code="CR-CHAIN-001",
                client_id="CL-SH-001",
                site_id="SITE-SH-002",
                review_type=ComplianceReviewType.JOB_POSTING.value,
                target_text_redacted=prescreen_v1.redacted_content,
                settlement_batch_code=None,
                previous_review_id=None,
                status=ComplianceReviewStatus.PROCESSING.value,
                verdict=None,
                risk_level=prescreen_v1.risk_floor.value,
                prescreen_risk_level=prescreen_v1.risk_floor.value,
                city_code="SH",
                thread_id="compliance_review:CR-CHAIN-001:turn:1",
                latest_prescreen_payload=prescreen_v1.model_dump(mode="json"),
                guardrail_reasons=list(prescreen_v1.guardrail_reasons),
                violations_json=[],
                run_claimed_turn_no=1,
                cumulative_cost_cny=Decimal("0"),
                created_at=now,
                updated_at=now,
            )
        )

    fake_v1 = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "verdict": "block",
                        "risk_level": "high",
                        "summary": (
                            "岗位文本存在性别/户籍歧视、工服押金扣证与支配性考勤罚款等高危红线。"
                        ),
                        "proposed_reply": (
                            "该岗位文本触及多项合规红线，已拦截并附改写建议，请修改后重新提交复审。"
                        ),
                        "violations": [
                            {
                                "excerpt": "限男性35岁以下本地户籍优先",
                                "rule_ref": "NAT-DISC-001@v1.0",
                                "severity": "high",
                                "reason": "违反就业促进法性别与户籍歧视禁令",
                                "rewrite_suggestion": (
                                    "删除性别、年龄及户籍限制，改为年满18周岁具备健康证者均可接单。"
                                ),
                            },
                            {
                                "excerpt": "需缴纳200元工服押金并扣留身份证复印件",
                                "rule_ref": "NAT-FEE-001@v1.0",
                                "severity": "high",
                                "reason": "严禁收取工服押金及扣押身份证件",
                                "rewrite_suggestion": (
                                    "明确零押金、零报名费，工服免费领用离场归还。"
                                ),
                            },
                        ],
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                                "record_id": "NAT-DISC-001@v1.0",
                                "verified_facts": {"rule_code": "NAT-DISC-001"},
                            },
                            {
                                "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                                "record_id": "NAT-FEE-001@v1.0",
                                "verified_facts": {"deposit_allowed": False},
                            },
                        ],
                        "previous_violation_checks": [],
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=400, output_tokens=160),
            )
        ],
    )
    exporter = InMemoryTelemetryExporter()
    deps_v1 = _build_deps(
        db_url=db_url,
        factory=factory,
        fake_adapter=fake_v1,
        exporter=exporter,
    )
    res_v1 = await run_compliance_review_turn(
        deps=deps_v1,
        run_input=ComplianceReviewRunInput(review_id="CR-CHAIN-001"),
    )
    assert res_v1.status == ComplianceReviewStatus.PENDING_APPROVAL
    assert res_v1.verdict is None
    assert res_v1.proposed_verdict == ComplianceVerdict.BLOCK
    assert res_v1.risk_level == RiskLevel.HIGH
    assert res_v1.assigned_role == ActorRole.COMPLIANCE_REVIEWER
    assert res_v1.approval_request_id is not None
    assert len(res_v1.violations) >= 2
    assert res_v1.prompt_version.startswith("compliance_review_v1@")

    # Verify snapshot of CR-CHAIN-001 before revision
    async with factory() as session:
        prior_before = (
            await session.execute(
                select(ComplianceReview).where(ComplianceReview.id == "CR-CHAIN-001")
            )
        ).scalar_one()
        prior_snapshot = (
            prior_before.status,
            prior_before.verdict,
            prior_before.risk_level,
            list(prior_before.violations_json),
            prior_before.updated_at,
        )

    # 2. Submit revised clean posting linked via previous_review_id="CR-CHAIN-001"
    revised_text = (
        "【上海浦东门店周末理货协助】按次承揽短期任务，单次班次4-8小时，服务费30元/小时，"
        "按实际核定完工时长周结直发，无任何押金与报名费，年满18周岁具备健康证者均可自由接单。"
    )
    async with factory() as session, session.begin():
        prescreen_v2 = await prescreen_compliance_review(
            raw_content=revised_text,
            review_type=ComplianceReviewType.JOB_POSTING,
            known_names=[],
            city_code="SH",
            knowledge_service=ComplianceKnowledgeService(session),
        )
        session.add(
            ComplianceReview(
                id="CR-CHAIN-002",
                review_code="CR-CHAIN-002",
                client_id="CL-SH-001",
                site_id="SITE-SH-002",
                review_type=ComplianceReviewType.JOB_POSTING.value,
                target_text_redacted=prescreen_v2.redacted_content,
                settlement_batch_code=None,
                previous_review_id="CR-CHAIN-001",
                status=ComplianceReviewStatus.PROCESSING.value,
                verdict=None,
                risk_level=prescreen_v2.risk_floor.value,
                prescreen_risk_level=prescreen_v2.risk_floor.value,
                city_code="SH",
                thread_id="compliance_review:CR-CHAIN-002:turn:1",
                latest_prescreen_payload=prescreen_v2.model_dump(mode="json"),
                guardrail_reasons=list(prescreen_v2.guardrail_reasons),
                violations_json=[],
                run_claimed_turn_no=1,
                cumulative_cost_cny=Decimal("0"),
                created_at=now,
                updated_at=now,
            )
        )

    fake_v2 = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_rules_sh",
                        name="search_compliance_rules",
                        arguments={"query": "上海最低小时工资", "city_code": "SH"},
                    )
                ],
                usage=TokenUsage(input_tokens=300, output_tokens=50),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "verdict": "pass",
                        "risk_level": "low",
                        "summary": (
                            "已逐项核验上一单违规项均已整改，"
                            "当前时薪30元高于上海25元标准，纯绿灯通过。"
                        ),
                        "proposed_reply": (
                            "复审通过：上一单涉及的歧视与押金违规表述均已清除，当前岗位文本合规。"
                        ),
                        "violations": [],
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                                "record_id": "CITY-SH-MINWAGE-001@v2026.1",
                                "verified_facts": {"min_hourly_wage_cny": 25.0},
                            }
                        ],
                        "previous_violation_checks": [
                            {
                                "previous_rule_ref": "NAT-DISC-001@v1.0",
                                "previous_excerpt": "限男性35岁以下本地户籍优先",
                                "status": "resolved",
                                "note": "已删除性别、年龄及户籍限制。",
                            },
                            {
                                "previous_rule_ref": "NAT-FEE-001@v1.0",
                                "previous_excerpt": "需缴纳200元工服押金并扣留身份证复印件",
                                "status": "resolved",
                                "note": "已改为无任何押金与报名费。",
                            },
                        ],
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=500, output_tokens=140),
            ),
        ],
    )
    deps_v2 = _build_deps(
        db_url=db_url,
        factory=factory,
        fake_adapter=fake_v2,
        exporter=exporter,
    )
    res_v2 = await run_compliance_review_turn(
        deps=deps_v2,
        run_input=ComplianceReviewRunInput(review_id="CR-CHAIN-002"),
    )
    assert res_v2.status == ComplianceReviewStatus.COMPLETED
    assert res_v2.verdict == ComplianceVerdict.PASS
    assert res_v2.previous_review_id == "CR-CHAIN-001"
    assert res_v2.outbound_content is not None
    assert res_v2.outbound_content.startswith("【由 AI 智能助手生成】")
    assert len(res_v2.previous_violation_checks) == 2

    # Confirm prior review's violations & summary were deterministically injected into LLM request!
    first_req_text = json.dumps(
        fake_v2.recorded_invocations[0].model_dump(mode="json"),
        ensure_ascii=False,
    )
    assert "<previous_review_context>" in first_req_text
    assert "CR-CHAIN-001" in first_req_text
    assert "NAT-DISC-001@v1.0" in first_req_text
    assert "NAT-FEE-001@v1.0" in first_req_text

    # Confirm prior ComplianceReview row was NEVER overwritten!
    async with factory() as session:
        prior_after = (
            await session.execute(
                select(ComplianceReview).where(ComplianceReview.id == "CR-CHAIN-001")
            )
        ).scalar_one()
        assert (
            prior_after.status,
            prior_after.verdict,
            prior_after.risk_level,
            list(prior_after.violations_json),
            prior_after.updated_at,
        ) == prior_snapshot
        apprs_v1 = (
            (
                await session.execute(
                    select(ApprovalRequest).where(ApprovalRequest.entity_id == "CR-CHAIN-001")
                )
            )
            .scalars()
            .all()
        )
        assert len(apprs_v1) == 1
        plans_v2 = (
            (
                await session.execute(
                    select(DispositionPlan).where(DispositionPlan.entity_id == "CR-CHAIN-002")
                )
            )
            .scalars()
            .all()
        )
        assert len(plans_v2) == 1
