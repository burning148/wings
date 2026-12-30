"""基于真实 PostgreSQL 的 ComplianceReview PromptRegistry、工具与 LangGraph 流程测试。"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.registry import build_default_tool_registry
from wings.compliance_knowledge import ComplianceKnowledgeService, sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
)
from wings.domain_ledger import ComplianceReview, reset_sandbox_ledger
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
from wings.platform.agent_runtime import (
    CallerTrustScope,
    PolicyDecision,
    PromptRegistry,
    ToolExecutionContext,
    ToolPolicyGate,
    WorkflowDependencies,
)
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.shared import (
    ActorRole,
    ComplianceReviewStatus,
    ComplianceReviewType,
    ComplianceVerdict,
    DomainValidationError,
    EvidenceSourceType,
    RiskLevel,
)
from wings.verticals.compliance_reviews import (
    COMPLIANCE_PROMPT_KEY,
    ComplianceReviewRunInput,
    get_compliance_tool_definitions,
    run_compliance_review_turn,
)
from wings.verticals.compliance_reviews.workflow import select_target_audit_rows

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
) -> WorkflowDependencies:
    gateway = ModelGateway.from_settings(
        ModelGatewaySettings(config_dir=CONFIG_DIR, use_fake_provider=True),
        spend_reader=InMemorySpendReader(),
        adapters={
            ProviderName.DOUBAO_ARK: fake_adapter,
            ProviderName.GOOGLE_GEMINI: fake_adapter,
        },
    )
    registry = PromptRegistry.load_from_dir(CONFIG_DIR / "prompts")
    return WorkflowDependencies(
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


def test_select_target_audit_rows_only_accepts_target_batch() -> None:
    rows: list[dict[str, Any]] = [
        {"batch_id": "B1", "batch_code": "BATCH-TARGET", "four_flow_gaps": []},
        {"batch_id": "B2", "batch_code": "BATCH-OTHER", "four_flow_gaps": ["CONTRACT_UNSIGNED"]},
    ]

    assert select_target_audit_rows(rows, " BATCH-TARGET ") == [rows[0]]
    assert select_target_audit_rows(rows, "BATCH-MISSING") == []
    # 未指定目标批次时保留原有汇总行为
    assert select_target_audit_rows(rows, None) == rows
    assert select_target_audit_rows(rows, "   ") == rows


async def test_compliance_tool_executor_enforces_least_privilege_and_audits_batch(
    eval_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    _, factory = eval_env

    # 严格最小权限：仅允许 3 个 B 端只读工具；严禁暴露零工（Worker）工具！
    expected_tools = frozenset(
        {
            "get_settlement_batch_audit",
            "get_client_compliance_profile",
            "search_compliance_rules",
        }
    )
    compliance_defs = get_compliance_tool_definitions(ComplianceReviewType.SETTLEMENT_BATCH)
    assert {t.name for t in compliance_defs} == expected_tools
    for tool_def in compliance_defs:
        props = tool_def.parameters_schema.get("properties", {})
        assert "client_id" not in props
        assert "worker_id" not in props

    registry = build_default_tool_registry()
    gate = ToolPolicyGate(registry)
    scoped_specs = registry.list_specs(
        scope=CallerTrustScope.SYSTEM_PIPELINE,
        tags=frozenset({"compliance_review"}),
    )
    assert {spec.name for spec in scoped_specs} == expected_tools
    assert "get_worker_shift_attendance" not in {spec.name for spec in scoped_specs}

    async with factory() as session:
        ctx = ToolExecutionContext(
            trust_scope=CallerTrustScope.SYSTEM_PIPELINE,
            client_id="CL-SZ-001",
            work_item_type="ComplianceReview",
            work_item_id="CR-TEST-001",
            turn_no=1,
        )

        # 零工（Worker）工具因缺少 worker_id 主体绑定必须被严格拒绝
        with pytest.raises(DomainValidationError):
            await gate.invoke(
                tool_name="get_worker_shift_attendance",
                ctx=ctx,
                session=session,
                raw_arguments={"date_from": "2026-04-10", "date_to": "2026-04-12"},
            )

        # 传入越权 client_id 会被剥离并覆写为 ctx.client_id（防止 IDOR 越权泄漏）
        idor_verdict, idor_result = await gate.invoke(
            tool_name="get_settlement_batch_audit",
            ctx=ctx,
            session=session,
            raw_arguments={"batch_id": "BATCH-SH-202604-01", "client_id": "CL-SH-001"},
        )
        assert idor_verdict.decision == PolicyDecision.AUTO_ALLOW
        assert idor_result is not None
        assert idor_result.data.get("data") == []
        assert idor_result.data.get("empty_reason") == "no_records_in_range"
        assert idor_result.evidence_items == []

        # 审计 SCN-10 结算批次确定性返回四流合一缺口与 2 名在册员工重叠
        audit_verdict, audit_result = await gate.invoke(
            tool_name="get_settlement_batch_audit",
            ctx=ctx,
            session=session,
            raw_arguments={"batch_id": "BATCH-SZ-202604-02"},
        )
        assert audit_verdict.decision == PolicyDecision.AUTO_ALLOW
        assert audit_result is not None
        raw_audit_items = audit_result.data.get("data")
        assert isinstance(raw_audit_items, list)
        audit_items = cast(list[dict[str, Any]], raw_audit_items)
        assert len(audit_items) == 1
        batch_audit = audit_items[0]
        four_flow_gaps = cast(list[str], batch_audit["four_flow_gaps"])
        assert len(four_flow_gaps) == 4
        assert batch_audit["active_employee_overlap_count"] == 2
        source_types = {ev.source_type for ev in audit_result.evidence_items}
        assert EvidenceSourceType.SETTLEMENT_BATCH in source_types
        assert EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY in source_types


async def test_run_compliance_review_green_light_and_immutable_revision_chaining(
    eval_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, factory = eval_env
    now = datetime.now(tz=UTC)

    # 1. 预置初始违规的合规预审单（SCN-09）并运行 -> pending_approval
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

    # 验证修订前 CR-CHAIN-001 的状态快照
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

    # 2. 提交修订后的合规岗位文本，通过 previous_review_id="CR-CHAIN-001" 关联前单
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
                                "previous_rule_ref": "NAT-DISC-002@v1.0",
                                "previous_excerpt": "35岁以下本地户籍优先",
                                "status": "resolved",
                                "note": "已删除户籍与年龄限制。",
                            },
                            {
                                "previous_rule_ref": "NAT-FEE-001@v1.0",
                                "previous_excerpt": "需缴纳200元工服押金并扣留身份证复印件",
                                "status": "resolved",
                                "note": "已改为无任何押金与报名费。",
                            },
                            {
                                "previous_rule_ref": "NAT-FEE-003@v1.0",
                                "previous_excerpt": "迟到一次罚款100元",
                                "status": "resolved",
                                "note": "已删除惩罚性罚款表述。",
                            },
                            {
                                "previous_rule_ref": "NAT-LABOR-001@v1.0",
                                "previous_excerpt": "必须服从店长全天候排班考勤考核",
                                "status": "resolved",
                                "note": "已改为按次承揽自由接单表述。",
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
    assert len(res_v2.previous_violation_checks) == 5

    # 确认前次预审单的违规项与摘要已确定性注入 LLM 请求中
    first_req_text = json.dumps(
        fake_v2.recorded_invocations[0].model_dump(mode="json"),
        ensure_ascii=False,
    )
    assert "<previous_review_context>" in first_req_text
    assert "CR-CHAIN-001" in first_req_text
    assert "NAT-DISC-001@v1.0" in first_req_text
    assert "NAT-FEE-001@v1.0" in first_req_text

    # 确认前次合规预审单（ComplianceReview）记录未被覆写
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


async def test_compliance_persist_outcome_replay_does_not_double_count_cumulative_cost(
    eval_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, factory = eval_env
    review_id = f"CR-REPLAY-{uuid.uuid4().hex[:6].upper()}"
    now = datetime.now(tz=UTC)

    async with factory() as session, session.begin():
        knowledge = ComplianceKnowledgeService(session)
        prescreen = await prescreen_compliance_review(
            raw_content="上海静安门店短期理货兼职，时薪30元，年满18周岁均可报名，无押金。",
            review_type=ComplianceReviewType.JOB_POSTING,
            known_names=[],
            city_code="SH",
            knowledge_service=knowledge,
        )
        session.add(
            ComplianceReview(
                id=review_id,
                review_code=review_id,
                client_id="CL-SH-001",
                site_id="SITE-SH-001",
                review_type=ComplianceReviewType.JOB_POSTING.value,
                target_text_redacted=prescreen.redacted_content,
                settlement_batch_code=None,
                previous_review_id=None,
                status=ComplianceReviewStatus.PROCESSING.value,
                verdict=None,
                risk_level=prescreen.risk_floor.value,
                prescreen_risk_level=prescreen.risk_floor.value,
                city_code="SH",
                thread_id=f"compliance_review:{review_id}:turn:1",
                latest_prescreen_payload=prescreen.model_dump(mode="json"),
                guardrail_reasons=list(prescreen.guardrail_reasons),
                violations_json=[],
                run_claimed_turn_no=1,
                cumulative_cost_cny=Decimal("0"),
                created_at=now,
                updated_at=now,
            )
        )

    def _make_pass_script() -> list[ScriptedResponse]:
        return [
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_cr_rep_1",
                        name="search_compliance_rules",
                        arguments={"query": "上海最低小时工资", "city_code": "SH"},
                    )
                ],
                usage=TokenUsage(input_tokens=300, output_tokens=60),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "verdict": "pass",
                        "risk_level": "low",
                        "summary": "岗位文本合规，绿灯通过。",
                        "proposed_reply": "岗位文本符合上海用工合规标准，已通过。",
                        "violations": [],
                        "citations": [
                            {
                                "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                                "record_id": "CITY-SH-MINWAGE-001@v2026.1",
                                "verified_facts": {"min_hourly_wage_cny": 25.0},
                            }
                        ],
                        "previous_violation_checks": [],
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=450, output_tokens=110),
            ),
        ]

    deps1 = _build_deps(
        db_url=db_url,
        factory=factory,
        fake_adapter=FakeLLMProviderAdapter(
            provider_name=ProviderName.DOUBAO_ARK,
            script=_make_pass_script(),
        ),
        exporter=InMemoryTelemetryExporter(),
    )
    res1 = await run_compliance_review_turn(
        deps=deps1,
        run_input=ComplianceReviewRunInput(review_id=review_id),
    )
    assert res1.estimated_cost_cny > Decimal("0")

    async with factory() as session:
        r_after_first = (
            await session.execute(select(ComplianceReview).where(ComplianceReview.id == review_id))
        ).scalar_one()
        cost_after_first = Decimal(r_after_first.cumulative_cost_cny)
        assert cost_after_first == res1.estimated_cost_cny

    deps2 = _build_deps(
        db_url=db_url,
        factory=factory,
        fake_adapter=FakeLLMProviderAdapter(
            provider_name=ProviderName.DOUBAO_ARK,
            script=_make_pass_script(),
        ),
        exporter=InMemoryTelemetryExporter(),
    )
    res2 = await run_compliance_review_turn(
        deps=deps2,
        run_input=ComplianceReviewRunInput(review_id=review_id),
    )
    assert res2.trace_id == res1.trace_id

    async with factory() as session:
        r_after_replay = (
            await session.execute(select(ComplianceReview).where(ComplianceReview.id == review_id))
        ).scalar_one()
        assert Decimal(r_after_replay.cumulative_cost_cny) == cost_after_first
        traces = (
            (
                await session.execute(
                    select(AgentRunTraceRecord).where(AgentRunTraceRecord.entity_id == review_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(traces) == 1


async def test_compliance_workflow_dynamically_routes_all_three_model_tiers(
    eval_env: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, factory = eval_env
    now = datetime.now(tz=UTC)

    async def _create_review(
        *,
        rid: str,
        review_type: ComplianceReviewType,
        text: str | None,
        batch_code: str | None = None,
        previous_review_id: str | None = None,
    ) -> None:
        async with factory() as session, session.begin():
            ps = await prescreen_compliance_review(
                raw_content=text,
                review_type=review_type,
                known_names=[],
                city_code="SH",
                knowledge_service=ComplianceKnowledgeService(session),
                settlement_batch_code=batch_code,
            )
            session.add(
                ComplianceReview(
                    id=rid,
                    review_code=rid,
                    client_id="CL-SH-001",
                    site_id="SITE-SH-001",
                    review_type=review_type.value,
                    target_text_redacted=ps.redacted_content if text is not None else None,
                    settlement_batch_code=batch_code,
                    previous_review_id=previous_review_id,
                    status=ComplianceReviewStatus.PROCESSING.value,
                    verdict=None,
                    risk_level=ps.risk_floor.value,
                    prescreen_risk_level=ps.risk_floor.value,
                    city_code="SH",
                    thread_id=f"compliance_review:{rid}:turn:1",
                    latest_prescreen_payload=ps.model_dump(mode="json"),
                    guardrail_reasons=list(ps.guardrail_reasons),
                    violations_json=[],
                    run_claimed_turn_no=1,
                    cumulative_cost_cny=Decimal("0"),
                    created_at=now,
                    updated_at=now,
                )
            )

    # 1. 绿灯初始岗位文本（job_posting）-> FAST 分级
    await _create_review(
        rid="CR-TIER-FAST",
        review_type=ComplianceReviewType.JOB_POSTING,
        text="上海静安门店周末理货协助，时薪30元，年满18周岁均可报名，无押金。",
    )
    fake_fast = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "verdict": "pass",
                        "risk_level": "low",
                        "summary": "绿灯合规。",
                        "proposed_reply": "岗位文本合规通过。",
                        "violations": [],
                        "citations": [],
                        "previous_violation_checks": [],
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=200, output_tokens=60),
            )
        ],
    )
    await run_compliance_review_turn(
        deps=_build_deps(
            db_url=db_url,
            factory=factory,
            fake_adapter=fake_fast,
            exporter=InMemoryTelemetryExporter(),
        ),
        run_input=ComplianceReviewRunInput(review_id="CR-TIER-FAST"),
    )
    assert fake_fast.recorded_invocations[0].model_id == "doubao-1-5-lite-32k-250115"

    # 2. 命中中风险规则（NAT-AI-001 强制刷脸）-> STANDARD 分级
    await _create_review(
        rid="CR-TIER-STD",
        review_type=ComplianceReviewType.MANAGEMENT_SCRIPT,
        text="门店零工考勤必须刷脸打卡，不刷脸不算工时。",
    )
    fake_std = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "verdict": "pass_with_edits",
                        "risk_level": "medium",
                        "summary": "命中强制刷脸考勤中风险规则。",
                        "proposed_reply": "请补充工牌或定位打卡替代方式。",
                        "violations": [],
                        "citations": [],
                        "previous_violation_checks": [],
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=200, output_tokens=70),
            )
        ],
    )
    await run_compliance_review_turn(
        deps=_build_deps(
            db_url=db_url,
            factory=factory,
            fake_adapter=fake_std,
            exporter=InMemoryTelemetryExporter(),
        ),
        run_input=ComplianceReviewRunInput(review_id="CR-TIER-STD"),
    )
    assert fake_std.recorded_invocations[0].model_id == "doubao-1-5-pro-32k-250115"

    # 3. 结算批次（SettlementBatch）审计 -> REASONING 分级
    await _create_review(
        rid="CR-TIER-REASON",
        review_type=ComplianceReviewType.SETTLEMENT_BATCH,
        text=None,
        batch_code="BATCH-SH-202604-01",
    )
    fake_reason = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "verdict": "block",
                        "risk_level": "high",
                        "summary": "结算批次核验。",
                        "proposed_reply": "待风控复核。",
                        "violations": [],
                        "citations": [],
                        "previous_violation_checks": [],
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=240, output_tokens=80),
            )
        ],
    )
    await run_compliance_review_turn(
        deps=_build_deps(
            db_url=db_url,
            factory=factory,
            fake_adapter=fake_reason,
            exporter=InMemoryTelemetryExporter(),
        ),
        run_input=ComplianceReviewRunInput(review_id="CR-TIER-REASON"),
    )
    assert fake_reason.recorded_invocations[0].model_id == "doubao-1-5-thinking-pro-250415"
