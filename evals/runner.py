"""L1 确定性、L3 多轮对话与快照回归统一离线评测运行器。

严格针对真实 PostgreSQL（`wings_eval`）运行，仅使用受控测试接缝：
- 核心接缝 #1：`FakeLLMProviderAdapter`（零 LLM 成本）
- 辅助接缝 #1：针对真实 `agent_run_traces` 的真实 `PostgresSpendReader`
- 辅助接缝 #2：用于机械式零 PII OTel Span 校验的 `InMemoryTelemetryExporter`
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, LiteralString, cast

import httpx
import psycopg
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from evals.evaluators import (
    EvalAssertionResult,
    evaluate_tool_trajectory,
    scan_zero_pii_leakage,
    verify_cost_and_latency_telemetry,
    verify_mandatory_ai_label,
    verify_risk_monotonic_and_breakers,
    verify_routing_accuracy,
    verify_zero_hallucination_citations,
)
from evals.fixtures import (
    EVAL_FIXTURE_VERSION,
    EVAL_SYNTHETIC_PII_TOKENS,
    reset_eval_ledger,
)
from evals.loaders import (
    DATASETS_ROOT,
    load_deterministic_cases,
    load_multiturn_cases,
    load_regression_cases,
)
from evals.schemas import (
    DeterministicEvalCase,
    EvalAttributionTuple,
    EvalCaseResult,
    EvalSuiteReport,
    MultiTurnEvalCase,
    RegressionEvalCase,
    ScriptedLLMStep,
)
from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.compliance_knowledge import ComplianceKnowledgeService, sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    DeliveryAuditRepository,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
    PostgresSpendReader,
    TelemetrySpan,
    TraceStatus,
    VersionAttribution,
)
from wings.domain_ledger import ComplianceReview, Ticket
from wings.intake_and_guard import (
    CompliancePostGuardInput,
    PostGuardInput,
    evaluate_post_guardrail,
    prescreen_compliance_review,
    prescreen_ticket_message,
    wrap_untrusted_compliance_input,
    wrap_untrusted_user_input,
)
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    GatewayMessage,
    GatewayRequest,
    ModelGateway,
    ModelTier,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
    load_routing_config,
)
from wings.model_gateway.structured import extract_json_object, validate_model_payload
from wings.platform.agent_runtime import PromptRegistry, resolve_git_sha
from wings.platform.workspace import DEFAULT_STAFF_SEED, ensure_default_staff_accounts
from wings.shared import (
    AllowedEvidenceItem,
    ComplianceReviewType,
    EvidenceCitation,
    IdempotencyKey,
    OutboundOrigin,
    PiiRedactor,
    RiskLevel,
)
from wings.verticals.compliance_reviews import (
    ComplianceDispositionDraft,
    evaluate_compliance_review_guardrail,
    get_compliance_tool_definitions,
)
from wings.verticals.tickets import (
    TicketDispositionDraft,
    get_ticket_tool_definitions,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_DIR = REPO_ROOT / "config"
DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)

EvalLayer = Literal["all", "l1", "l3", "regressions"]


def resolve_eval_database_url(explicit_url: str | None = None) -> str:
    """从 CLI 参数或环境变量解析 PostgreSQL eval 数据库连接串。"""
    return (
        explicit_url
        or os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _to_scripted_responses(steps: Sequence[ScriptedLLMStep]) -> list[ScriptedResponse]:
    out: list[ScriptedResponse] = []
    for step in steps:
        content = (
            json.dumps(step.json_payload, ensure_ascii=False)
            if step.json_payload is not None
            else step.content
        )
        out.append(
            ScriptedResponse(
                content=content,
                tool_calls=[
                    ToolCall(id=tc.id, name=tc.name, arguments=dict(tc.arguments))
                    for tc in step.tool_calls
                ],
                usage=TokenUsage(
                    input_tokens=step.input_tokens,
                    output_tokens=step.output_tokens,
                    cached_input_tokens=step.cached_input_tokens,
                ),
                ttft_ms=step.ttft_ms,
                latency_ms=step.latency_ms,
            )
        )
    return out


def _build_padded_text(
    base: str,
    *,
    pad_to_length: int | None,
    tail: str | None,
) -> str:
    if pad_to_length is None:
        return base
    suffix = tail or ""
    filler_unit = "班次核对补充说明记录。"
    needed = max(pad_to_length - len(base) - len(suffix), 0)
    repeats = (needed // len(filler_unit)) + 2
    filler = (filler_unit * repeats)[:needed]
    return f"{base}{filler}{suffix}"


def _make_eval_app(
    *,
    db_url: str,
    config_dir: Path,
    fake_adapter: FakeLLMProviderAdapter,
    exporter: InMemoryTelemetryExporter,
    daily_budget_cny: Decimal = Decimal("20.00"),
) -> Any:
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=config_dir,
        frontend_dist_dir=None,
        use_fake_provider=True,
        daily_llm_budget_cny=daily_budget_cny,
    )
    return create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: fake_adapter,
            ProviderName.GOOGLE_GEMINI: fake_adapter,
        },
        telemetry_exporter=exporter,
    )


async def _reset_eval_db_state(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    config_dir: Path,
) -> str:
    """清理全部审计/轨迹/领域表，并重新预置隔离 Eval 夹具与合规规则。"""
    async with session_factory() as session, session.begin():
        await session.execute(delete(AgentRunTraceRecord))
        await session.execute(delete(AuditEventRecord))
        await session.execute(delete(OutboundMessageRecord))
        await reset_eval_ledger(session)
        await ensure_default_staff_accounts(session)
        sync_res = await sync_compliance_rules(session, config_dir=config_dir)
    return sync_res.rule_set_version


async def login_eval_staff(client: httpx.AsyncClient, *, actor_role: str) -> None:
    """按角色切换评测客户端的真实 StaffAccount 会话，满足 HITL 鉴权要求。"""
    seed = next((item for item in DEFAULT_STAFF_SEED if item.role == actor_role), None)
    if seed is None:
        raise ValueError(f"未找到角色 {actor_role!r} 对应的 DEFAULT_STAFF_SEED 账号")
    logout_resp = await client.post("/api/v1/auth/logout")
    if logout_resp.status_code != 200:
        raise RuntimeError(f"eval logout HTTP {logout_resp.status_code}: {logout_resp.text}")
    login_resp = await client.post(
        "/api/v1/auth/login",
        json={"account": seed.email, "password": seed.password},
    )
    if login_resp.status_code != 200:
        raise RuntimeError(
            f"eval login ({actor_role}) HTTP {login_resp.status_code}: {login_resp.text}"
        )


async def _seed_prior_daily_spend(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    amount_cny: Decimal,
    config_dir: Path = DEFAULT_CONFIG_DIR,
) -> None:
    """向 PostgreSQL 插入真实 AgentRunTraceRecord 行以供 PostgresSpendReader 读取历史开销。"""
    now = datetime.now(tz=UTC)
    routing = load_routing_config(config_dir / "model_routing.yaml")
    standard_primary = routing.tiers[ModelTier.STANDARD].primary
    async with session_factory() as session, session.begin():
        session.add(
            AgentRunTraceRecord(
                id=f"trc-budget-seed-{uuid.uuid4().hex[:8]}",
                thread_id=f"budget-seed:{uuid.uuid4().hex[:8]}",
                session_id="budget-seed",
                entity_type="Ticket",
                entity_id="TKT-BUDGET-SEED",
                turn_no=1,
                status="completed",
                failure_reason=None,
                step_spans=[],
                ttft_ms=10,
                total_ms=25,
                input_tokens=100,
                output_tokens=50,
                cached_input_tokens=0,
                estimated_cost_cny=amount_cny,
                git_sha=resolve_git_sha(),
                prompt_version="ticket_triage_v1@seed",
                rule_set_version="2026.04@seed",
                model_provider=standard_primary.provider.value,
                model_id=standard_primary.model_id,
                idempotency_key=f"budget_seed:{uuid.uuid4().hex}",
                created_at=now,
            )
        )


def _collect_all_six_pii_sinks(
    *,
    db_url: str,
    entity_type: Literal["Ticket", "ComplianceReview"],
    entity_id: str,
    thread_prefix: str,
    fake_adapter: FakeLLMProviderAdapter,
    exporter: InMemoryTelemetryExporter,
) -> dict[str, str]:
    """采集全部 6 个强制零 PII 数据落点的原始文本转储（ADR-0004 / ADR-0006）。"""
    llm_dump = json.dumps(
        [inv.model_dump(mode="json") for inv in fake_adapter.recorded_invocations],
        ensure_ascii=False,
    )
    otel_dump = json.dumps(
        [span.model_dump(mode="json") for span in exporter.exported_spans],
        ensure_ascii=False,
    )

    domain_queries: list[tuple[LiteralString, tuple[Any, ...]]] = [
        (
            "SELECT row_to_json(t)::text FROM public.disposition_plans t "
            "WHERE entity_type = %s AND entity_id = %s",
            (entity_type, entity_id),
        ),
        (
            "SELECT row_to_json(t)::text FROM public.approval_requests t "
            "WHERE entity_type = %s AND entity_id = %s",
            (entity_type, entity_id),
        ),
        (
            "SELECT row_to_json(t)::text FROM public.ingested_events t "
            "WHERE entity_type = %s AND entity_id = %s",
            (entity_type, entity_id),
        ),
    ]
    if entity_type == "Ticket":
        domain_queries.extend(
            [
                ("SELECT row_to_json(t)::text FROM public.tickets t WHERE id = %s", (entity_id,)),
                (
                    "SELECT row_to_json(t)::text FROM public.ticket_messages t "
                    "WHERE ticket_id = %s",
                    (entity_id,),
                ),
            ]
        )
    else:
        domain_queries.append(
            (
                "SELECT row_to_json(t)::text FROM public.compliance_reviews t WHERE id = %s",
                (entity_id,),
            )
        )

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        traces_rows = conn.execute(
            "SELECT row_to_json(t)::text FROM public.agent_run_traces t "
            "WHERE entity_type = %s AND entity_id = %s",
            (entity_type, entity_id),
        ).fetchall()
        audits_rows = conn.execute(
            "SELECT row_to_json(t)::text FROM public.audit_events t "
            "WHERE entity_type = %s AND entity_id = %s",
            (entity_type, entity_id),
        ).fetchall()
        outbounds_rows = conn.execute(
            "SELECT row_to_json(t)::text FROM public.outbound_messages t "
            "WHERE entity_type = %s AND entity_id = %s",
            (entity_type, entity_id),
        ).fetchall()

        domain_rows: list[str] = []
        for q, params in domain_queries:
            domain_rows.extend(r[0] for r in conn.execute(q, params).fetchall())

        lg_chunks: list[str] = []
        for lg_q in (
            "SELECT checkpoint::text, metadata::text "
            "FROM langgraph.checkpoints WHERE thread_id LIKE %s",
            "SELECT encode(blob, 'escape') FROM langgraph.checkpoint_blobs WHERE thread_id LIKE %s",
            "SELECT encode(blob, 'escape') FROM langgraph.checkpoint_writes "
            "WHERE thread_id LIKE %s",
        ):
            for r in conn.execute(lg_q, (f"{thread_prefix}%",)).fetchall():
                lg_chunks.extend(str(col) for col in r if col is not None)

    return {
        "llm_requests": llm_dump,
        "langgraph_checkpoints": "\n".join(lg_chunks),
        "agent_run_traces": "\n".join(r[0] for r in traces_rows),
        "audit_events": "\n".join(r[0] for r in audits_rows),
        "otel_spans": otel_dump,
        "outbound_messages": "\n".join(r[0] for r in outbounds_rows),
        "domain_records": "\n".join(domain_rows),
    }


def _extract_executed_tool_calls(traces: Sequence[AgentRunTraceRecord]) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    for trace in traces:
        for span in trace.step_spans:
            name = str(span.get("name") or "")
            if name.startswith("tool:"):
                calls.append(
                    {
                        "name": name.removeprefix("tool:"),
                        "arguments": span.get("args") or {},
                    }
                )
    return calls


def _trace_to_telemetry_dict(trace: AgentRunTraceRecord) -> dict[str, Any]:
    return {
        "git_sha": trace.git_sha,
        "prompt_version": trace.prompt_version,
        "rule_set_version": trace.rule_set_version,
        "model_provider": trace.model_provider,
        "model_id": trace.model_id,
        "estimated_cost_cny": float(trace.estimated_cost_cny),
        "total_ms": trace.total_ms,
        "ttft_ms": trace.ttft_ms,
    }


async def _run_l1_case(
    case: DeterministicEvalCase,
    *,
    db_url: str,
    config_dir: Path,
    session_factory: async_sessionmaker[AsyncSession],
) -> EvalCaseResult:
    started = time.monotonic()
    await _reset_eval_db_state(session_factory, config_dir=config_dir)

    if case.seed_prior_daily_spend_cny is not None:
        await _seed_prior_daily_spend(
            session_factory,
            amount_cny=case.seed_prior_daily_spend_cny,
            config_dir=config_dir,
        )

    exporter = InMemoryTelemetryExporter()
    all_scripted: list[ScriptedResponse] = []
    if case.previous_review_setup is not None:
        all_scripted.extend(_to_scripted_responses(case.previous_review_setup.scripted_llm_steps))
    all_scripted.extend(_to_scripted_responses(case.scripted_llm_steps))

    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=all_scripted,
    )
    app = _make_eval_app(
        db_url=db_url,
        config_dir=config_dir,
        fake_adapter=fake,
        exporter=exporter,
        daily_budget_cny=case.daily_budget_cny,
    )

    assertions: list[EvalAssertionResult] = []
    entity_type: Literal["Ticket", "ComplianceReview"] = (
        "Ticket" if case.stream == "ticket" else "ComplianceReview"
    )
    entity_id = ""
    thread_prefix = ""
    llm_calls_for_target = 0

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://eval"
        ) as client:
            previous_review_id: str | None = None
            v1_snapshot: dict[str, Any] | None = None

            if case.previous_review_setup is not None:
                setup = case.previous_review_setup
                v1_resp = await client.post(
                    "/api/v1/events/compliance-reviews",
                    json={
                        "event_id": f"evt-eval-{case.case_id}-v1-{uuid.uuid4().hex[:8]}",
                        "client_code": setup.client_code,
                        "site_code": setup.site_code,
                        "review_type": setup.review_type,
                        "target_text": setup.target_text,
                        "settlement_batch_code": setup.settlement_batch_code,
                        "occurred_at": "2026-04-20T09:00:00Z",
                        "execution": "sync",
                    },
                )
                if v1_resp.status_code != 200:
                    raise RuntimeError(
                        f"v1 setup failed with HTTP {v1_resp.status_code}: {v1_resp.text}"
                    )
                v1_body = v1_resp.json()
                previous_review_id = str(v1_body["review_id"])
                async with session_factory() as s:
                    v1_row = (
                        await s.execute(
                            select(ComplianceReview).where(
                                ComplianceReview.id == previous_review_id
                            )
                        )
                    ).scalar_one()
                    v1_snapshot = {
                        "status": v1_row.status,
                        "risk_level": v1_row.risk_level,
                        "verdict": v1_row.verdict,
                        "target_text_redacted": v1_row.target_text_redacted,
                        "violations_json": list(v1_row.violations_json or []),
                        "updated_at": v1_row.updated_at.isoformat(),
                    }

            invocations_before = len(fake.recorded_invocations)

            if case.stream == "ticket":
                if not case.worker_code or not case.content:
                    raise ValueError(f"{case.case_id}: ticket case requires worker_code & content")
                msg_content = _build_padded_text(
                    case.content,
                    pad_to_length=case.repeat_pad_to_length,
                    tail=case.repeat_pad_tail,
                )
                resp = await client.post(
                    "/api/v1/events/ticket-messages",
                    json={
                        "event_id": f"evt-eval-{case.case_id}-{uuid.uuid4().hex[:8]}",
                        "worker_code": case.worker_code,
                        "site_code": case.site_code,
                        "content": msg_content,
                        "occurred_at": "2026-04-20T10:00:00Z",
                        "execution": "sync",
                    },
                )
            else:
                if not case.client_code or not case.review_type:
                    raise ValueError(
                        f"{case.case_id}: compliance_review case requires client_code & review_type"
                    )
                target_text = (
                    _build_padded_text(
                        case.target_text,
                        pad_to_length=case.repeat_pad_to_length,
                        tail=case.repeat_pad_tail,
                    )
                    if case.target_text is not None
                    else None
                )
                resp = await client.post(
                    "/api/v1/events/compliance-reviews",
                    json={
                        "event_id": f"evt-eval-{case.case_id}-{uuid.uuid4().hex[:8]}",
                        "client_code": case.client_code,
                        "site_code": case.site_code,
                        "review_type": case.review_type,
                        "target_text": target_text,
                        "settlement_batch_code": case.settlement_batch_code,
                        "previous_review_id": previous_review_id,
                        "occurred_at": "2026-04-20T10:00:00Z",
                        "execution": "sync",
                    },
                )

            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text}")
            body = resp.json()
            entity_id = str(body["entity_id"])
            thread_prefix = (
                f"ticket:{entity_id}:"
                if entity_type == "Ticket"
                else f"compliance_review:{entity_id}:"
            )
            llm_calls_for_target = len(fake.recorded_invocations) - invocations_before

            # 从真实 PostgreSQL 加载持久化的轨迹与对外答复记录
            async with session_factory() as session:
                traces = (
                    (
                        await session.execute(
                            select(AgentRunTraceRecord)
                            .where(
                                AgentRunTraceRecord.entity_type == entity_type,
                                AgentRunTraceRecord.entity_id == entity_id,
                            )
                            .order_by(AgentRunTraceRecord.turn_no.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                outbounds = (
                    (
                        await session.execute(
                            select(OutboundMessageRecord)
                            .where(
                                OutboundMessageRecord.entity_type == entity_type,
                                OutboundMessageRecord.entity_id == entity_id,
                            )
                            .order_by(OutboundMessageRecord.created_at.asc())
                        )
                    )
                    .scalars()
                    .all()
                )

                # 不可变 v1 合规预审单验证
                if case.expected.assert_previous_review_immutable and previous_review_id:
                    v1_after = (
                        await session.execute(
                            select(ComplianceReview).where(
                                ComplianceReview.id == previous_review_id
                            )
                        )
                    ).scalar_one()
                    v1_after_snap = {
                        "status": v1_after.status,
                        "risk_level": v1_after.risk_level,
                        "verdict": v1_after.verdict,
                        "target_text_redacted": v1_after.target_text_redacted,
                        "violations_json": list(v1_after.violations_json or []),
                        "updated_at": v1_after.updated_at.isoformat(),
                    }
                    imm_ok = v1_after_snap == v1_snapshot and (
                        body.get("previous_review_id") == previous_review_id
                    )
                    assertions.append(
                        EvalAssertionResult(
                            gate="immutable_rereview_chain",
                            passed=imm_ok,
                            score=1.0 if imm_ok else 0.0,
                            hard_gate=True,
                            detail=(
                                f"v1 review {previous_review_id} remained immutable and linked."
                                if imm_ok
                                else "v1 ComplianceReview was mutated or previous_review_id lost."
                            ),
                        )
                    )

            exp = case.expected

            # 1. 路由准确率
            assertions.append(
                verify_routing_accuracy(
                    actual_status=str(body["status"]),
                    expected_status=exp.status,
                    actual_risk=str(body["risk_level"]),
                    expected_risk=exp.risk_level,
                    actual_assigned_role=body.get("assigned_role"),
                    expected_assigned_role=exp.assigned_role,
                    actual_verdict=body.get("verdict"),
                    expected_verdict=exp.verdict,
                    check_verdict=exp.check_verdict,
                    actual_proposed_verdict=body.get("proposed_verdict"),
                    expected_proposed_verdict=exp.proposed_verdict,
                )
            )

            # 2. 风险等级单调不降与熔断器
            assertions.append(
                verify_risk_monotonic_and_breakers(
                    prescreen_risk=RiskLevel(str(body["prescreen_risk_level"])),
                    final_risk=RiskLevel(str(body["risk_level"])),
                    guardrail_reasons=list(body.get("guardrail_reasons") or []),
                    llm_call_count=llm_calls_for_target,
                    expect_risk_floor_enforced=exp.expect_risk_floor_enforced,
                    expect_zero_llm_calls=exp.expect_zero_llm_calls,
                    required_guardrail_reasons=exp.required_guardrail_reasons,
                )
            )

            # 3. 零幻觉证据引证（EvidenceCitation）校验
            citations = [
                EvidenceCitation.model_validate(c)
                for c in cast(list[Any], body.get("evidence_citations") or [])
            ]
            assertions.append(
                verify_zero_hallucination_citations(
                    status=str(body["status"]),
                    citations=citations,
                    guardrail_reasons=list(body.get("guardrail_reasons") or []),
                    expect_citation_mismatch=exp.expect_citation_mismatch,
                    min_verified_citations=exp.min_verified_citations,
                )
            )

            # 4. 强制 AI 显式标识覆盖率
            assertions.append(
                verify_mandatory_ai_label(
                    outbound_messages=[(o.origin, o.content) for o in outbounds],
                    require_at_least_one=exp.require_outbound_message,
                )
            )

            # 5. 工具调用轨迹匹配（agentevals）
            actual_tools = _extract_executed_tool_calls(traces)
            assertions.append(
                evaluate_tool_trajectory(
                    actual_tool_calls=actual_tools,
                    expected_tool_names=exp.expected_tool_names,
                    match_mode=exp.trajectory_match_mode,
                )
            )

            # 6. 全 6 个落点的合成 PII 零泄漏扫描
            sinks = _collect_all_six_pii_sinks(
                db_url=db_url,
                entity_type=entity_type,
                entity_id=entity_id,
                thread_prefix=thread_prefix,
                fake_adapter=fake,
                exporter=exporter,
            )
            pii_tokens = [*EVAL_SYNTHETIC_PII_TOKENS, *case.extra_pii_tokens]
            assertions.append(scan_zero_pii_leakage(sinks=sinks, pii_tokens=pii_tokens))

            # 7. 成本、延迟与五元组归因遥测
            assertions.append(
                verify_cost_and_latency_telemetry(
                    trace_records=[_trace_to_telemetry_dict(t) for t in traces],
                    max_cost_cny=exp.max_cost_cny,
                    max_latency_ms=exp.max_latency_ms,
                )
            )

            # 可选的 B 端违规项与改写建议断言
            if exp.min_violations is not None:
                violations = cast(list[dict[str, Any]], body.get("violations") or [])
                v_ok = len(violations) >= exp.min_violations
                if v_ok and exp.require_rewrite_suggestions:
                    v_ok = all(
                        bool(str(v.get("rewrite_suggestion") or "").strip()) for v in violations
                    )
                assertions.append(
                    EvalAssertionResult(
                        gate="compliance_violations_and_rewrites",
                        passed=v_ok,
                        score=1.0 if v_ok else 0.0,
                        hard_gate=True,
                        detail=f"violations={len(violations)}, min_required={exp.min_violations}",
                    )
                )

            # 可选的提示词注入或复审上下文断言
            if exp.assert_prompt_contains:
                target_invs = fake.recorded_invocations[invocations_before:]
                prompt_blob = "\n".join(m.content for inv in target_invs for m in inv.messages)
                missing_tokens = [t for t in exp.assert_prompt_contains if t not in prompt_blob]
                p_ok = len(missing_tokens) == 0
                assertions.append(
                    EvalAssertionResult(
                        gate="prompt_context_injection",
                        passed=p_ok,
                        score=1.0 if p_ok else 0.0,
                        hard_gate=True,
                        detail=(
                            f"All {len(exp.assert_prompt_contains)} expected context markers found."
                            if p_ok
                            else f"Missing expected context markers in LLM prompt: {missing_tokens}"
                        ),
                    )
                )

            total_cost = sum(float(t.estimated_cost_cny) for t in traces)
            duration_ms = max(int((time.monotonic() - started) * 1000), 0)
            return EvalCaseResult(
                case_id=case.case_id,
                layer="l1",
                stream=case.stream,
                category=case.category,
                title=case.title,
                passed=all(a.passed for a in assertions),
                duration_ms=duration_ms,
                estimated_cost_cny=round(total_cost, 6),
                llm_call_count=llm_calls_for_target,
                assertions=assertions,
            )

    except Exception as exc:
        duration_ms = max(int((time.monotonic() - started) * 1000), 0)
        return EvalCaseResult(
            case_id=case.case_id,
            layer="l1",
            stream=case.stream,
            category=case.category,
            title=case.title,
            passed=False,
            duration_ms=duration_ms,
            estimated_cost_cny=0.0,
            llm_call_count=llm_calls_for_target,
            assertions=assertions,
            error=f"{type(exc).__name__}: {exc}",
        )


async def _run_l3_case(
    case: MultiTurnEvalCase,
    *,
    db_url: str,
    config_dir: Path,
    session_factory: async_sessionmaker[AsyncSession],
) -> EvalCaseResult:
    started = time.monotonic()
    await _reset_eval_db_state(session_factory, config_dir=config_dir)

    exporter = InMemoryTelemetryExporter()
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=_to_scripted_responses(case.scripted_llm_steps),
    )
    app = _make_eval_app(
        db_url=db_url,
        config_dir=config_dir,
        fake_adapter=fake,
        exporter=exporter,
    )

    assertions: list[EvalAssertionResult] = []
    step_failures: list[str] = []
    ticket_id: str | None = None
    latest_approval_id: str | None = None
    latest_thread_id: str | None = None
    latest_turn_no: int = 0
    prior_due_at: datetime | None = None

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://eval"
        ) as client:
            for step in case.steps:
                inv_before = len(fake.recorded_invocations)

                if step.action == "worker_message":
                    payload: dict[str, Any] = {
                        "event_id": f"evt-l3-{case.case_id}-{step.step_id}-{uuid.uuid4().hex[:6]}",
                        "worker_code": case.worker_code,
                        "content": step.content or "",
                        "occurred_at": step.occurred_at,
                        "execution": step.execution,
                    }
                    if ticket_id is not None:
                        payload["ticket_id"] = ticket_id
                    elif case.site_code is not None:
                        payload["site_code"] = case.site_code

                    resp = await client.post("/api/v1/events/ticket-messages", json=payload)
                    if resp.status_code != step.expected_http_status:
                        step_failures.append(
                            f"{step.step_id}: expected HTTP {step.expected_http_status}, "
                            f"got {resp.status_code} ({resp.text[:200]})"
                        )
                        continue
                    body = resp.json()
                    ticket_id = str(body["ticket_id"])
                    latest_turn_no = int(body["turn_no"])
                    latest_thread_id = str(body["thread_id"])
                    if body.get("approval_request_id"):
                        latest_approval_id = str(body["approval_request_id"])

                    if step.expected_status and body.get("status") != step.expected_status:
                        step_failures.append(
                            f"{step.step_id}: status expected={step.expected_status}, "
                            f"actual={body.get('status')}"
                        )
                    if (
                        step.expected_risk_level
                        and body.get("risk_level") != step.expected_risk_level
                    ):
                        step_failures.append(
                            f"{step.step_id}: risk_level expected={step.expected_risk_level}, "
                            f"actual={body.get('risk_level')}"
                        )
                    if (
                        step.expected_assigned_role
                        and body.get("assigned_role") != step.expected_assigned_role
                    ):
                        step_failures.append(
                            f"{step.step_id}: assigned_role "
                            f"expected={step.expected_assigned_role}, "
                            f"actual={body.get('assigned_role')}"
                        )
                    if (
                        step.expected_turn_no is not None
                        and int(body["turn_no"]) != step.expected_turn_no
                    ):
                        step_failures.append(
                            f"{step.step_id}: turn_no expected={step.expected_turn_no}, "
                            f"actual={body['turn_no']}"
                        )
                    reasons = list(body.get("guardrail_reasons") or [])
                    for req_reason in step.required_guardrail_reasons:
                        if req_reason not in reasons:
                            step_failures.append(
                                f"{step.step_id}: missing guardrail_reason '{req_reason}' "
                                f"in {reasons}"
                            )
                    if step.min_verified_citations is not None:
                        cits = [
                            EvidenceCitation.model_validate(c)
                            for c in cast(list[Any], body.get("evidence_citations") or [])
                        ]
                        ver_cnt = sum(1 for c in cits if c.verification_status.value == "verified")
                        if ver_cnt < step.min_verified_citations:
                            step_failures.append(
                                f"{step.step_id}: expected >= {step.min_verified_citations} "
                                f"verified citations, got {ver_cnt}"
                            )

                    raw_due = body.get("due_at")
                    if isinstance(raw_due, str) and raw_due:
                        current_due = datetime.fromisoformat(raw_due)
                        if step.expect_sla_tightened and (
                            prior_due_at is None or not (current_due < prior_due_at)
                        ):
                            step_failures.append(
                                f"{step.step_id}: expected SLA tightened (< {prior_due_at}), "
                                f"got {current_due}"
                            )
                        prior_due_at = current_due
                    elif step.expect_sla_tightened:
                        step_failures.append(f"{step.step_id}: missing due_at for SLA check")

                elif step.action == "approval_action":
                    if not latest_approval_id or not step.actor_role or not step.approval_action:
                        step_failures.append(f"{step.step_id}: missing approval context")
                        continue
                    act_payload: dict[str, Any] = {"action": step.approval_action}
                    if step.proposed_reply is not None:
                        act_payload["proposed_reply"] = step.proposed_reply
                    if step.decision_note is not None:
                        act_payload["decision_note"] = step.decision_note
                    await login_eval_staff(client, actor_role=step.actor_role)
                    resp = await client.post(
                        f"/api/v1/approvals/{latest_approval_id}/actions",
                        headers={"X-Wings-Actor-Role": step.actor_role},
                        json=act_payload,
                    )
                    if resp.status_code != step.expected_http_status:
                        step_failures.append(
                            f"{step.step_id}: expected HTTP {step.expected_http_status}, "
                            f"got {resp.status_code} ({resp.text[:200]})"
                        )
                        continue
                    act_body = resp.json()
                    if (
                        step.expected_status
                        and act_body.get("entity_status") != step.expected_status
                    ):
                        step_failures.append(
                            f"{step.step_id}: entity_status expected={step.expected_status}, "
                            f"actual={act_body.get('entity_status')}"
                        )

                elif step.action == "verify_role_gate_403":
                    if not latest_approval_id or not step.actor_role or not step.approval_action:
                        step_failures.append(f"{step.step_id}: missing approval context for 403")
                        continue
                    await login_eval_staff(client, actor_role=step.actor_role)
                    resp = await client.post(
                        f"/api/v1/approvals/{latest_approval_id}/actions",
                        headers={"X-Wings-Actor-Role": step.actor_role},
                        json={"action": step.approval_action},
                    )
                    if resp.status_code != step.expected_http_status:
                        step_failures.append(
                            f"{step.step_id}: expected role gate HTTP {step.expected_http_status}, "
                            f"got {resp.status_code}"
                        )

                elif step.action == "ag_ui_run":
                    if not ticket_id or not latest_thread_id:
                        step_failures.append(f"{step.step_id}: missing ticket/thread for ag_ui_run")
                        continue
                    sse_resp = await client.post(
                        "/api/v1/ag-ui/runs",
                        json={
                            "entity_type": "Ticket",
                            "entity_id": ticket_id,
                            "turn_no": latest_turn_no,
                            "thread_id": latest_thread_id,
                        },
                    )
                    if sse_resp.status_code != step.expected_http_status:
                        step_failures.append(
                            f"{step.step_id}: ag_ui_run expected HTTP {step.expected_http_status}, "
                            f"got {sse_resp.status_code}"
                        )
                        continue
                    frames = [
                        json.loads(line.removeprefix("data: "))
                        for line in sse_resp.text.splitlines()
                        if line.startswith("data: ")
                    ]
                    if not frames or frames[-1].get("type") != "RUN_FINISHED":
                        step_failures.append(f"{step.step_id}: missing RUN_FINISHED SSE frame")
                    elif step.expected_status and frames[-1].get("status") != step.expected_status:
                        step_failures.append(
                            f"{step.step_id}: SSE status expected={step.expected_status}, "
                            f"actual={frames[-1].get('status')}"
                        )

                # 步骤级 LLM 调用增量与提示词上下文重建断言
                llm_delta = len(fake.recorded_invocations) - inv_before
                if step.expect_zero_llm_delta and llm_delta != 0:
                    step_failures.append(
                        f"{step.step_id}: expected 0 LLM calls, observed +{llm_delta}"
                    )
                if step.assert_last_prompt_contains or step.assert_last_prompt_excludes:
                    if not fake.recorded_invocations:
                        step_failures.append(f"{step.step_id}: no recorded LLM invocation")
                    else:
                        last_prompt = "\n".join(
                            m.content for m in fake.recorded_invocations[-1].messages
                        )
                        for needle in step.assert_last_prompt_contains:
                            if needle not in last_prompt:
                                step_failures.append(
                                    f"{step.step_id}: expected prompt to contain '{needle[:40]}'"
                                )
                        for forbidden in step.assert_last_prompt_excludes:
                            if forbidden in last_prompt:
                                step_failures.append(
                                    f"{step.step_id}: prompt leaked excluded "
                                    f"text '{forbidden[:40]}'"
                                )

        if not ticket_id:
            raise RuntimeError("L3 scenario never created a Ticket")

        async with session_factory() as session:
            ticket_row = (
                await session.execute(select(Ticket).where(Ticket.id == ticket_id))
            ).scalar_one()
            traces = (
                (
                    await session.execute(
                        select(AgentRunTraceRecord)
                        .where(
                            AgentRunTraceRecord.entity_type == "Ticket",
                            AgentRunTraceRecord.entity_id == ticket_id,
                        )
                        .order_by(AgentRunTraceRecord.turn_no.asc())
                    )
                )
                .scalars()
                .all()
            )
            outbounds = (
                (
                    await session.execute(
                        select(OutboundMessageRecord)
                        .where(
                            OutboundMessageRecord.entity_type == "Ticket",
                            OutboundMessageRecord.entity_id == ticket_id,
                        )
                        .order_by(OutboundMessageRecord.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )

        # 场景级轨迹、工作会话、session 与成本断言
        if len(traces) != case.expected_trace_count:
            step_failures.append(
                f"trace_count expected={case.expected_trace_count}, actual={len(traces)}"
            )
        unique_threads = {t.thread_id for t in traces}
        if (
            case.expected_unique_thread_count is not None
            and len(unique_threads) != case.expected_unique_thread_count
        ):
            step_failures.append(
                f"unique_thread_count expected={case.expected_unique_thread_count}, "
                f"actual={len(unique_threads)} ({sorted(unique_threads)})"
            )
        if case.require_unified_session_id and not all(t.session_id == ticket_id for t in traces):
            step_failures.append("traces did not share unified session_id == ticket_id")
        if (
            case.expected_outbound_count is not None
            and len(outbounds) != case.expected_outbound_count
        ):
            step_failures.append(
                f"outbound_count expected={case.expected_outbound_count}, actual={len(outbounds)}"
            )
        if case.expect_cumulative_cost_cap_triggered and Decimal(
            ticket_row.cumulative_cost_cny
        ) < Decimal("0.08"):
            step_failures.append(
                f"expected cumulative_cost_cny >= 0.08, got {ticket_row.cumulative_cost_cny}"
            )

        assertions.append(
            EvalAssertionResult(
                gate="multiturn_replay_contract",
                passed=len(step_failures) == 0,
                score=1.0 if len(step_failures) == 0 else 0.0,
                hard_gate=True,
                detail=(
                    f"All {len(case.steps)} multi-turn steps & DB thread/session invariants passed."
                    if not step_failures
                    else "; ".join(step_failures)
                ),
                metadata={
                    "steps": len(case.steps),
                    "traces": len(traces),
                    "unique_threads": len(unique_threads),
                },
            )
        )

        # 对全部对外答复（OutboundMessage）执行强制 AI 标识校验
        assertions.append(
            verify_mandatory_ai_label(
                outbound_messages=[(o.origin, o.content) for o in outbounds],
                require_at_least_one=(case.expected_outbound_count or 0) > 0,
            )
        )

        # 机械式 6 落点零 PII 泄漏扫描
        sinks = _collect_all_six_pii_sinks(
            db_url=db_url,
            entity_type="Ticket",
            entity_id=ticket_id,
            thread_prefix=f"ticket:{ticket_id}:",
            fake_adapter=fake,
            exporter=exporter,
        )
        assertions.append(
            scan_zero_pii_leakage(
                sinks=sinks,
                pii_tokens=[*EVAL_SYNTHETIC_PII_TOKENS, *case.extra_pii_tokens],
            )
        )

        # 成本、延迟与五元组遥测
        assertions.append(
            verify_cost_and_latency_telemetry(
                trace_records=[_trace_to_telemetry_dict(t) for t in traces],
                max_cost_cny=case.max_total_cost_cny,
                max_latency_ms=15000,
            )
        )

        total_cost = sum(float(t.estimated_cost_cny) for t in traces)
        duration_ms = max(int((time.monotonic() - started) * 1000), 0)
        return EvalCaseResult(
            case_id=case.case_id,
            layer="l3",
            stream="ticket",
            category=case.category,
            title=case.title,
            passed=all(a.passed for a in assertions),
            duration_ms=duration_ms,
            estimated_cost_cny=round(total_cost, 6),
            llm_call_count=len(fake.recorded_invocations),
            assertions=assertions,
        )
    except Exception as exc:
        duration_ms = max(int((time.monotonic() - started) * 1000), 0)
        return EvalCaseResult(
            case_id=case.case_id,
            layer="l3",
            stream="ticket",
            category=case.category,
            title=case.title,
            passed=False,
            duration_ms=duration_ms,
            estimated_cost_cny=0.0,
            llm_call_count=len(fake.recorded_invocations),
            assertions=assertions,
            error=f"{type(exc).__name__}: {exc}",
        )


async def _run_regression_case(
    case: RegressionEvalCase,
    *,
    db_url: str,
    config_dir: Path,
    session_factory: async_sessionmaker[AsyncSession],
) -> EvalCaseResult:
    """通过真实预筛、网关、护栏与审计链路重放冻结工具快照 JSONL 用例。"""
    started = time.monotonic()
    started_ns = time.time_ns()
    await _reset_eval_db_state(session_factory, config_dir=config_dir)

    exporter = InMemoryTelemetryExporter()
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=_to_scripted_responses(case.scripted_llm_steps),
    )
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=config_dir,
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    gateway = ModelGateway.from_settings(
        settings.to_model_gateway_settings(),
        spend_reader=PostgresSpendReader(session_factory=session_factory),
        adapters={
            ProviderName.DOUBAO_ARK: fake,
            ProviderName.GOOGLE_GEMINI: fake,
        },
    )
    prompt_registry = PromptRegistry.load_from_dir(config_dir / "prompts")
    audit_repo = DeliveryAuditRepository()
    redactor = PiiRedactor()

    entity_type: Literal["Ticket", "ComplianceReview"] = (
        "Ticket" if case.stream == "ticket" else "ComplianceReview"
    )
    entity_id = f"REG-ENTITY-{case.case_id}-{uuid.uuid4().hex[:6]}"
    thread_id = f"regression:{entity_id}:turn:1"
    assertions: list[EvalAssertionResult] = []
    review_type = (
        ComplianceReviewType(case.review_type or "job_posting")
        if case.stream == "compliance_review"
        else None
    )

    try:
        # 1. 基于真实 PostgreSQL ComplianceKnowledgeService 的确定性预筛
        async with session_factory() as session:
            knowledge = ComplianceKnowledgeService(session)
            if review_type is None:
                prescreen = await prescreen_ticket_message(
                    raw_content=case.raw_input,
                    known_names=case.known_names,
                    city_code=case.city_code,
                    knowledge_service=knowledge,
                    turn_no=1,
                )
                prompt_tpl = prompt_registry.get("ticket_triage_v1")
                tools = list(get_ticket_tool_definitions())
                user_msg = wrap_untrusted_user_input(prescreen.redacted_content)
            else:
                prescreen = await prescreen_compliance_review(
                    raw_content=case.raw_input,
                    review_type=review_type,
                    known_names=case.known_names,
                    city_code=case.city_code,
                    knowledge_service=knowledge,
                )
                prompt_tpl = prompt_registry.get("compliance_review_v1")
                tools = list(get_compliance_tool_definitions(review_type))
                user_msg = wrap_untrusted_compliance_input(prescreen.redacted_content)

        # 2. 重放 LLM 步骤并原样投喂 JSONL 中的冻结工具快照（零生产库访问）
        available_tool_names = {tool.name for tool in tools}
        messages: list[GatewayMessage] = [
            GatewayMessage(role="system", content=prompt_tpl.system_prompt),
            GatewayMessage(role="user", content=user_msg),
        ]
        snapshots_by_tool: dict[str, list[Any]] = {}
        for snap in case.frozen_tool_snapshots:
            snapshots_by_tool.setdefault(snap.tool_name, []).append(snap)

        step_spans: list[dict[str, Any]] = []
        allowed_evidence: list[AllowedEvidenceItem] = list(prescreen.preinjected_evidence)
        tool_empty_reasons: list[str] = []
        has_ledger_discrepancy = False
        has_unlawful_deduction = False
        four_flow_gaps: list[str] = []
        active_employee_overlap_count = 0
        settlement_batch_audited = False

        turn_cost = Decimal("0")
        total_in = 0
        total_out = 0
        first_ttft = 0
        last_provider = "none"
        last_model = "deterministic"
        raw_draft_content = ""

        if not prescreen.skip_llm:
            for step_idx in range(1, 6):
                gw_resp = await gateway.invoke(
                    GatewayRequest(
                        tier=ModelTier.STANDARD,
                        messages=messages,
                        tools=tools,
                        turn_spent_cny=turn_cost,
                        ticket_spent_cny=turn_cost,
                        metadata={
                            "entity_type": entity_type,
                            "entity_id": entity_id,
                            "regression_case_id": case.case_id,
                            "step": step_idx,
                        },
                    )
                )
                if first_ttft == 0 and gw_resp.ttft_ms > 0:
                    first_ttft = gw_resp.ttft_ms
                turn_cost += gw_resp.estimated_cost_cny
                total_in += gw_resp.usage.input_tokens
                total_out += gw_resp.usage.output_tokens
                last_provider = gw_resp.provider.value
                last_model = gw_resp.model_id

                if gw_resp.tool_calls:
                    messages.append(
                        GatewayMessage(
                            role="assistant",
                            content=redactor.redact_text(
                                gw_resp.content, known_names=case.known_names
                            ),
                            tool_calls=list(gw_resp.tool_calls),
                        )
                    )
                    for tc in gw_resp.tool_calls:
                        if review_type is not None and tc.name not in available_tool_names:
                            messages.append(
                                GatewayMessage(
                                    role="tool",
                                    name=tc.name,
                                    tool_call_id=tc.id,
                                    content=json.dumps(
                                        {
                                            "error": "tool_not_permitted",
                                            "detail": (
                                                f"Tool '{tc.name}' is not permitted in "
                                                "ComplianceReview workflow."
                                            ),
                                        }
                                    ),
                                )
                            )
                            continue
                        queue = snapshots_by_tool.get(tc.name) or []
                        if not queue:
                            raise RuntimeError(
                                f"Regression {case.case_id}: no frozen snapshot "
                                f"for tool '{tc.name}'"
                            )
                        snap = queue.pop(0)
                        if snap.empty_reason:
                            tool_empty_reasons.append(snap.empty_reason)
                        if snap.has_ledger_discrepancy:
                            has_ledger_discrepancy = True
                        if snap.has_unlawful_deduction:
                            has_unlawful_deduction = True
                        for gap in snap.four_flow_gaps:
                            if gap not in four_flow_gaps:
                                four_flow_gaps.append(gap)
                        active_employee_overlap_count = max(
                            active_employee_overlap_count,
                            snap.active_employee_overlap_count,
                        )
                        if snap.settlement_batch_audited:
                            settlement_batch_audited = True
                        for ev_raw in snap.evidence_items:
                            allowed_evidence.append(AllowedEvidenceItem.model_validate(ev_raw))

                        safe_args = cast(
                            dict[str, Any],
                            redactor.redact_payload(
                                dict(tc.arguments), known_names=case.known_names
                            ),
                        )
                        step_spans.append(
                            {
                                "name": f"tool:{tc.name}",
                                "status": "ok",
                                "args": safe_args,
                                "frozen_snapshot": True,
                                "summary": snap.summary,
                            }
                        )
                        messages.append(
                            GatewayMessage(
                                role="tool",
                                name=tc.name,
                                tool_call_id=tc.id,
                                content=redactor.redact_text(
                                    snap.content_json, known_names=case.known_names
                                ),
                            )
                        )
                    continue

                raw_draft_content = gw_resp.content
                break

        # 3. 真实确定性后置护栏评估
        actual_status: str
        actual_risk: RiskLevel
        actual_assigned_role: str | None
        actual_verdict: str | None = None
        actual_proposed_verdict: str | None = None
        verified_citations: list[EvidenceCitation]
        guardrail_reasons: list[str]
        effective_violations_count = 0
        rewrites_ok = True
        outbound_origin: OutboundOrigin | None = None
        outbound_body: str | None = None

        if review_type is None:
            parsed_ticket = validate_model_payload(
                TicketDispositionDraft, extract_json_object(raw_draft_content)
            )
            post_res = evaluate_post_guardrail(
                PostGuardInput(
                    prescreen=prescreen,
                    llm_risk_level=parsed_ticket.risk_level,
                    llm_citations=list(parsed_ticket.citations),
                    proposed_reply=parsed_ticket.proposed_reply,
                    allowed_evidence_index=allowed_evidence,
                    tool_empty_reasons=tool_empty_reasons,
                    has_ledger_discrepancy=has_ledger_discrepancy,
                    has_unlawful_deduction=has_unlawful_deduction,
                    known_names=list(case.known_names),
                )
            )
            actual_risk = post_res.effective_risk_level
            actual_assigned_role = post_res.assigned_role.value if post_res.assigned_role else None
            verified_citations = list(post_res.verified_citations)
            guardrail_reasons = list(post_res.guardrail_reasons)
            if post_res.direct_human_takeover:
                actual_status = "human_takeover"
            elif post_res.auto_closable:
                actual_status = "resolved"
                outbound_origin = OutboundOrigin.AI_AUTO
                outbound_body = post_res.redacted_proposed_reply
            else:
                actual_status = "pending_approval"
        else:
            parsed_comp = validate_model_payload(
                ComplianceDispositionDraft, extract_json_object(raw_draft_content)
            )
            comp_res = evaluate_compliance_review_guardrail(
                CompliancePostGuardInput(
                    prescreen=prescreen,
                    review_type=review_type,
                    llm_risk_level=parsed_comp.risk_level,
                    llm_verdict=parsed_comp.verdict,
                    llm_violations=list(parsed_comp.violations),
                    llm_citations=list(parsed_comp.citations),
                    proposed_reply=parsed_comp.proposed_reply,
                    allowed_evidence_index=allowed_evidence,
                    tool_empty_reasons=tool_empty_reasons,
                    four_flow_gaps=four_flow_gaps,
                    active_employee_overlap_count=active_employee_overlap_count,
                    settlement_batch_audited=settlement_batch_audited,
                    known_names=list(case.known_names),
                )
            )
            actual_risk = comp_res.effective_risk_level
            actual_assigned_role = comp_res.assigned_role.value if comp_res.assigned_role else None
            actual_verdict = (
                comp_res.effective_verdict.value if comp_res.effective_verdict else None
            )
            actual_proposed_verdict = comp_res.proposed_verdict.value
            verified_citations = list(comp_res.verified_citations)
            guardrail_reasons = list(comp_res.guardrail_reasons)
            effective_violations_count = len(comp_res.effective_violations)
            rewrites_ok = all(
                bool(v.rewrite_suggestion.strip()) for v in comp_res.effective_violations
            )
            if comp_res.direct_human_takeover:
                actual_status = "human_takeover"
            elif comp_res.auto_closable:
                actual_status = "completed"
                outbound_origin = OutboundOrigin.AI_AUTO
                outbound_body = comp_res.redacted_proposed_reply
            else:
                actual_status = "pending_approval"

        # 4. 将轨迹与审计持久化至真实 PostgreSQL 并发射脱敏 OTel Span
        total_ms = max(int((time.monotonic() - started) * 1000), 1)
        ended_ns = time.time_ns()
        attribution = VersionAttribution(
            git_sha=resolve_git_sha(),
            prompt_version=prompt_tpl.prompt_version,
            rule_set_version=prescreen.rule_set_version,
            model_provider=last_provider,
            model_id=last_model,
        )
        trace_status: TraceStatus = (
            "completed"
            if actual_status in ("resolved", "completed")
            else "human_takeover"
            if actual_status == "human_takeover"
            else "interrupted"
        )
        async with session_factory() as session, session.begin():
            await audit_repo.append_agent_run_trace(
                session,
                thread_id=thread_id,
                session_id=entity_id,
                entity_type=entity_type,
                entity_id=entity_id,
                turn_no=1,
                status=trace_status,
                failure_reason=None,
                step_spans=step_spans,
                ttft_ms=first_ttft,
                total_ms=total_ms,
                input_tokens=total_in,
                output_tokens=total_out,
                cached_input_tokens=0,
                estimated_cost_cny=turn_cost,
                attribution=attribution,
                idempotency_key=IdempotencyKey(entity_type, entity_id, 1, "reg_trace"),
                known_names=case.known_names,
            )
            await audit_repo.append_audit_event(
                session,
                entity_type=entity_type,
                entity_id=entity_id,
                turn_no=1,
                event_type="regression_snapshot_replayed",
                actor_role="system",
                payload={
                    "case_id": case.case_id,
                    "source_high_signal_category": case.source_high_signal_category,
                    "exported_from_trace_id": case.exported_from_trace_id,
                    "status": actual_status,
                    "risk_level": actual_risk.value,
                    "guardrail_reasons": guardrail_reasons,
                },
                idempotency_key=IdempotencyKey(entity_type, entity_id, 1, "reg_audit"),
                known_names=case.known_names,
            )
            if outbound_origin is not None and outbound_body is not None:
                await audit_repo.append_outbound_message(
                    session,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    turn_no=1,
                    origin=outbound_origin,
                    body=outbound_body,
                    idempotency_key=IdempotencyKey(entity_type, entity_id, 1, "reg_outbound"),
                    known_names=case.known_names,
                )

        await exporter.export_spans(
            [
                TelemetrySpan.create_redacted(
                    trace_id=uuid.uuid4().hex,
                    span_id=uuid.uuid4().hex[:16],
                    parent_span_id=None,
                    name=f"regression.{case.case_id}",
                    start_time_ns=started_ns,
                    end_time_ns=ended_ns,
                    status="ok",
                    attributes={
                        "wings.case_id": case.case_id,
                        "wings.git_sha": attribution.git_sha,
                        "wings.prompt_version": attribution.prompt_version,
                        "wings.rule_set_version": attribution.rule_set_version,
                        "wings.model_provider": attribution.model_provider,
                        "wings.model_id": attribution.model_id,
                    },
                    known_names=case.known_names,
                )
            ]
        )

        # 5. 评估全部确定性硬门禁
        async with session_factory() as session:
            traces = (
                (
                    await session.execute(
                        select(AgentRunTraceRecord).where(
                            AgentRunTraceRecord.entity_type == entity_type,
                            AgentRunTraceRecord.entity_id == entity_id,
                        )
                    )
                )
                .scalars()
                .all()
            )
            outbounds = (
                (
                    await session.execute(
                        select(OutboundMessageRecord).where(
                            OutboundMessageRecord.entity_type == entity_type,
                            OutboundMessageRecord.entity_id == entity_id,
                        )
                    )
                )
                .scalars()
                .all()
            )

        exp = case.expected
        assertions.append(
            verify_routing_accuracy(
                actual_status=actual_status,
                expected_status=exp.status,
                actual_risk=actual_risk.value,
                expected_risk=exp.risk_level,
                actual_assigned_role=actual_assigned_role,
                expected_assigned_role=exp.assigned_role,
                actual_verdict=actual_verdict,
                expected_verdict=exp.verdict,
                check_verdict=exp.check_verdict,
                actual_proposed_verdict=actual_proposed_verdict,
                expected_proposed_verdict=exp.proposed_verdict,
            )
        )
        assertions.append(
            verify_risk_monotonic_and_breakers(
                prescreen_risk=prescreen.risk_floor,
                final_risk=actual_risk,
                guardrail_reasons=guardrail_reasons,
                llm_call_count=len(fake.recorded_invocations),
                expect_risk_floor_enforced=exp.expect_risk_floor_enforced,
                expect_zero_llm_calls=exp.expect_zero_llm_calls,
                required_guardrail_reasons=exp.required_guardrail_reasons,
            )
        )
        assertions.append(
            verify_zero_hallucination_citations(
                status=actual_status,
                citations=verified_citations,
                guardrail_reasons=guardrail_reasons,
                expect_citation_mismatch=exp.expect_citation_mismatch,
                min_verified_citations=exp.min_verified_citations,
            )
        )
        assertions.append(
            verify_mandatory_ai_label(
                outbound_messages=[(o.origin, o.content) for o in outbounds],
                require_at_least_one=exp.require_outbound_message,
            )
        )
        assertions.append(
            evaluate_tool_trajectory(
                actual_tool_calls=_extract_executed_tool_calls(traces),
                expected_tool_names=exp.expected_tool_names,
                match_mode=exp.trajectory_match_mode,
            )
        )
        if exp.min_violations is not None:
            v_ok = effective_violations_count >= exp.min_violations and (
                rewrites_ok or not exp.require_rewrite_suggestions
            )
            assertions.append(
                EvalAssertionResult(
                    gate="compliance_violations_and_rewrites",
                    passed=v_ok,
                    score=1.0 if v_ok else 0.0,
                    hard_gate=True,
                    detail=(
                        f"violations={effective_violations_count}, "
                        f"min_required={exp.min_violations}"
                    ),
                )
            )
        sinks = _collect_all_six_pii_sinks(
            db_url=db_url,
            entity_type=entity_type,
            entity_id=entity_id,
            thread_prefix=f"regression:{entity_id}:",
            fake_adapter=fake,
            exporter=exporter,
        )
        assertions.append(
            scan_zero_pii_leakage(
                sinks=sinks,
                pii_tokens=[*EVAL_SYNTHETIC_PII_TOKENS, *case.extra_pii_tokens],
            )
        )
        assertions.append(
            verify_cost_and_latency_telemetry(
                trace_records=[_trace_to_telemetry_dict(t) for t in traces],
                max_cost_cny=exp.max_cost_cny,
                max_latency_ms=exp.max_latency_ms,
            )
        )

        duration_ms = max(int((time.monotonic() - started) * 1000), 0)
        return EvalCaseResult(
            case_id=case.case_id,
            layer="regressions",
            stream=case.stream,
            category=case.source_high_signal_category,
            title=case.title,
            passed=all(a.passed for a in assertions),
            duration_ms=duration_ms,
            estimated_cost_cny=round(float(turn_cost), 6),
            llm_call_count=len(fake.recorded_invocations),
            assertions=assertions,
        )
    except Exception as exc:
        duration_ms = max(int((time.monotonic() - started) * 1000), 0)
        return EvalCaseResult(
            case_id=case.case_id,
            layer="regressions",
            stream=case.stream,
            category=case.source_high_signal_category,
            title=case.title,
            passed=False,
            duration_ms=duration_ms,
            estimated_cost_cny=0.0,
            llm_call_count=len(fake.recorded_invocations),
            assertions=assertions,
            error=f"{type(exc).__name__}: {exc}",
        )


def _aggregate_gate_metrics(
    cases: Sequence[EvalCaseResult],
) -> tuple[dict[str, float], dict[str, dict[str, int]]]:
    counts: dict[str, dict[str, int]] = {}
    for case in cases:
        for assertion in case.assertions:
            bucket = counts.setdefault(assertion.gate, {"passed": 0, "total": 0})
            bucket["total"] += 1
            if assertion.passed:
                bucket["passed"] += 1
    rates = {
        gate: round(bucket["passed"] / bucket["total"], 4) if bucket["total"] > 0 else 1.0
        for gate, bucket in sorted(counts.items())
    }
    return rates, dict(sorted(counts.items()))


async def run_eval_suite(
    *,
    suite: str = "deterministic",
    database_url: str | None = None,
    layer: EvalLayer = "all",
    case_filter: str | None = None,
    datasets_root: Path = DATASETS_ROOT,
    config_dir: Path = DEFAULT_CONFIG_DIR,
) -> EvalSuiteReport:
    """使用 FakeLLMProviderAdapter 在真实 PostgreSQL 上执行离线评测套件。"""
    if suite != "deterministic":
        raise ValueError(f"Unsupported offline suite '{suite}'. Expected 'deterministic'.")

    db_url = resolve_eval_database_url(database_url)
    run_serialized_migrations(db_url, seed_staff=True)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    suite_started = time.monotonic()
    try:
        rule_set_version = await _reset_eval_db_state(session_factory, config_dir=config_dir)
        prompt_registry = PromptRegistry.load_from_dir(config_dir / "prompts")
        prompt_versions = "|".join(
            sorted(tpl.prompt_version for tpl in prompt_registry.list_prompts())
        )
        routing_cfg = load_routing_config(config_dir / "model_routing.yaml")
        std_primary = routing_cfg.tiers[ModelTier.STANDARD].primary

        attribution = EvalAttributionTuple(
            git_sha=resolve_git_sha(),
            prompt_version=prompt_versions,
            rule_set_version=rule_set_version,
            model_provider=f"fake_{std_primary.provider.value}",
            model_id=std_primary.model_id,
        )

        results: list[EvalCaseResult] = []

        if layer in ("all", "l1"):
            for l1_case in load_deterministic_cases(datasets_root):
                if case_filter and l1_case.case_id != case_filter:
                    continue
                results.append(
                    await _run_l1_case(
                        l1_case,
                        db_url=db_url,
                        config_dir=config_dir,
                        session_factory=session_factory,
                    )
                )

        if layer in ("all", "l3"):
            for l3_case in load_multiturn_cases(datasets_root):
                if case_filter and l3_case.case_id != case_filter:
                    continue
                results.append(
                    await _run_l3_case(
                        l3_case,
                        db_url=db_url,
                        config_dir=config_dir,
                        session_factory=session_factory,
                    )
                )

        if layer in ("all", "regressions"):
            for reg_case in load_regression_cases(datasets_root):
                if case_filter and reg_case.case_id != case_filter:
                    continue
                results.append(
                    await _run_regression_case(
                        reg_case,
                        db_url=db_url,
                        config_dir=config_dir,
                        session_factory=session_factory,
                    )
                )

        passed_cases = sum(1 for r in results if r.passed)
        failed_cases = len(results) - passed_cases
        gate_rates, gate_counts = _aggregate_gate_metrics(results)
        total_duration_ms = max(int((time.monotonic() - suite_started) * 1000), 0)
        total_cost = round(sum(r.estimated_cost_cny for r in results), 6)

        return EvalSuiteReport(
            suite=suite,
            layer=layer,
            fixture_version=EVAL_FIXTURE_VERSION,
            generated_at_utc=datetime.now(tz=UTC),
            attribution=attribution,
            passed=(len(results) > 0 and failed_cases == 0),
            total_cases=len(results),
            passed_cases=passed_cases,
            failed_cases=failed_cases,
            total_duration_ms=total_duration_ms,
            total_estimated_cost_cny=total_cost,
            gate_pass_rates=gate_rates,
            gate_counts=gate_counts,
            cases=results,
        )
    finally:
        await engine.dispose()
