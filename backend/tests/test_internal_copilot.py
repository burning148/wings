"""基于真实 PostgreSQL 的内部自由 Copilot HTTP API 与只读工具 TDD 测试（T5 / #32）。"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
    PostgresSpendReader,
)
from wings.domain_ledger import (
    ComplianceReview,
    PayoutItem,
    SettlementBatch,
    ShiftRecord,
    Ticket,
    get_high_risk_pending_overview,
    get_settlement_batch_summary,
    get_worker_recent_shifts_and_payouts,
    reset_sandbox_ledger,
    search_workers_read_only,
)
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
)
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.platform.workspace import WorkThread, WorkThreadMessage
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    ComplianceReviewStatus,
    ComplianceReviewType,
    RiskLevel,
    TicketStatus,
)

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)
FALLBACK_DEMO_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_demo"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _resolve_test_db_url() -> str:
    env_url = os.environ.get("WINGS_EVAL_DATABASE_URL") or os.environ.get("EVAL_DATABASE_URL")
    if env_url:
        return env_url
    for candidate in (DEFAULT_EVAL_DB_URL, FALLBACK_DEMO_DB_URL):
        try:
            with psycopg.connect(to_sync_psycopg_dsn(candidate), connect_timeout=2) as conn:
                conn.execute("SELECT 1")
            return candidate
        except Exception:
            continue
    return DEFAULT_EVAL_DB_URL


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL database not reachable: {exc}")


@pytest_asyncio.fixture
async def copilot_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(WorkThreadMessage))
            await session.execute(delete(WorkThread))
            await session.execute(delete(AgentRunTraceRecord))
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(OutboundMessageRecord))
            await reset_sandbox_ledger(session)
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
        yield db_url, factory
    finally:
        await engine.dispose()


def _make_app(
    db_url: str,
    *,
    adapter: FakeLLMProviderAdapter | None = None,
    telemetry_exporter: InMemoryTelemetryExporter | None = None,
) -> Any:
    resolved = adapter or FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        handler=build_deterministic_demo_fake_handler(),
    )
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    return create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: resolved,
            ProviderName.GOOGLE_GEMINI: resolved,
        },
        telemetry_exporter=telemetry_exporter,
        validate_gateway_on_startup=False,
    )


async def _login(client: httpx.AsyncClient, *, account: str, password: str) -> None:
    resp = await client.post("/api/v1/auth/login", json={"account": account, "password": password})
    assert resp.status_code == 200


async def _snapshot_table_counts(session: AsyncSession) -> dict[str, int]:
    models = (
        Ticket,
        ComplianceReview,
        ApprovalRequest,
        DispositionPlan,
        OutboundMessageRecord,
        PayoutItem,
        ShiftRecord,
        SettlementBatch,
    )
    counts: dict[str, int] = {}
    for model in models:
        cnt = (await session.execute(select(func.count()).select_from(model))).scalar_one()
        counts[model.__tablename__] = int(cnt)
    return counts


async def test_internal_read_tools_return_masked_cross_entity_facts(
    copilot_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    _, session_factory = copilot_db
    now = datetime.now(tz=UTC)

    async with session_factory() as session, session.begin():
        cr = ComplianceReview(
            id="CR-COP-TOOL-1",
            review_code="CR-COP-TOOL-1",
            client_id="CL-SZ-001",
            site_id="SITE-SZ-001",
            review_type=ComplianceReviewType.SETTLEMENT_BATCH.value,
            settlement_batch_code="BATCH-SZ-202604-02",
            status=ComplianceReviewStatus.PENDING_APPROVAL.value,
            risk_level=RiskLevel.HIGH.value,
            prescreen_risk_level=RiskLevel.HIGH.value,
            city_code="SZ",
            thread_id="th-cr-cop-tool-1",
            created_at=now,
            updated_at=now,
        )
        plan = DispositionPlan(
            id="DSP-COP-TOOL-1",
            entity_type="ComplianceReview",
            entity_id=cr.id,
            turn_no=1,
            risk_level=RiskLevel.HIGH.value,
            intent="compliance_review:settlement_batch",
            summary="结算批次存在四流合一缺口与2名在册员工重叠，拟议拦截。",
            proposed_reply="建议拦截该批次并剔除重叠员工。",
            evidence_citations=[],
            auto_closable=False,
            idempotency_key=f"cop-tool-plan-{uuid.uuid4().hex[:8]}",
            created_at=now,
        )
        appr = ApprovalRequest(
            id="APR-COP-TOOL-1",
            entity_type="ComplianceReview",
            entity_id=cr.id,
            turn_no=1,
            disposition_plan_id=plan.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.HIGH.value,
            assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
            due_at=now + timedelta(hours=1),
            guardrail_reasons=["four_flow_gap", "active_employee_overlap"],
            idempotency_key=f"cop-tool-appr-{uuid.uuid4().hex[:8]}",
            created_at=now,
            updated_at=now,
        )
        session.add_all([cr, plan, appr])

    async with session_factory() as session:
        # 1. 只读检索零工（search_workers_read_only）
        w_env = await search_workers_read_only(session, "顾长安")
        assert w_env.empty_reason is None
        assert len(w_env.data) == 1
        worker_item = w_env.data[0]
        assert worker_item["worker_code"] == "WK-SH-003"
        assert worker_item["masked_name"] == "顾**"
        assert worker_item["primary_city_code"] == "SH"
        assert worker_item["primary_site_name"]
        serialized_w = json.dumps(w_env.model_dump(mode="json"), ensure_ascii=False)
        for raw_pii in ("顾长安", "13800001003", "310115199403030036", "6222020000001003"):
            assert raw_pii not in serialized_w

        # 2. 查询零工近期班次与结算（漏算加班 + 违规扣款）
        sp_env = await get_worker_recent_shifts_and_payouts(session, "顾长安", days=7)
        assert sp_env.empty_reason is None
        assert sp_env.data["worker"]["worker_code"] == "WK-SH-003"
        assert len(sp_env.data["shifts"]) >= 1
        assert len(sp_env.data["payouts"]) >= 1
        assert "overtime_unpaid" in sp_env.data["anomaly_flags"]
        assert "unlawful_deduction" in sp_env.data["anomaly_flags"]
        serialized_sp = json.dumps(sp_env.model_dump(mode="json"), ensure_ascii=False)
        for raw_pii in ("顾长安", "13800001003", "310115199403030036", "6222020000001003"):
            assert raw_pii not in serialized_sp

        # 检查 WK-SZ-001（周景行）的下班缺卡异常
        sz_env = await get_worker_recent_shifts_and_payouts(session, "WK-SZ-001", days=7)
        assert "missing_clock_out" in sz_env.data["anomaly_flags"]

        # 3. 查询结算批次摘要（get_settlement_batch_summary）
        batch_env = await get_settlement_batch_summary(session, "BATCH-SZ-202604-02")
        assert batch_env.empty_reason is None
        assert len(batch_env.data) == 1
        batch_row = batch_env.data[0]
        assert batch_row["batch_code"] == "BATCH-SZ-202604-02"
        assert batch_row["four_flow_passed"] is False
        assert batch_row["active_employee_overlap_count"] == 2

        # 4. 查询高危待审概览（get_high_risk_pending_overview）
        ov_env = await get_high_risk_pending_overview(
            session, staff_role=ActorRole.COMPLIANCE_REVIEWER.value
        )
        assert ov_env.empty_reason is None
        assert ov_env.data["total_pending_count"] == 1
        assert ov_env.data["high_risk_pending_count"] == 1
        assert ov_env.data["role_pending_count"] == 1
        assert ov_env.data["items"][0]["entity_id"] == "CR-COP-TOOL-1"


async def test_copilot_http_auth_ownership_and_type_guards(
    copilot_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = copilot_db
    app = _make_app(db_url)

    now = datetime.now(tz=UTC)
    async with session_factory() as session, session.begin():
        session.add(
            Ticket(
                id="TKT-COP-GUARD-1",
                worker_id="WK-SH-001",
                client_id="CL-SH-001",
                site_id="SITE-SH-001",
                status=TicketStatus.PENDING_APPROVAL.value,
                turn_no=1,
                risk_level=RiskLevel.MEDIUM.value,
                prescreen_risk_level=RiskLevel.MEDIUM.value,
                city_code="SH",
                thread_id="th-cop-guard-1",
                created_at=now,
                updated_at=now,
            )
        )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 未登录请求 -> 401
        unauth = await client.post(
            "/api/v1/workspace/copilot/WT-NONE/messages",
            json={"content": "hello"},
        )
        assert unauth.status_code == 401

        # 处置专员创建 Copilot 工作会话
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        create_resp = await client.post("/api/v1/workspace/threads")
        assert create_resp.status_code == 201
        thread_id = create_resp.json()["id"]

        # 业务实体工作会话不可通过 Copilot 端点调用
        entity_post = await client.post(
            "/api/v1/workspace/copilot/tkt-TKT-COP-GUARD-1/messages",
            json={"content": "测试越界"},
        )
        assert entity_post.status_code in (400, 403, 404)

        # 不存在的 Copilot 工作会话 -> 404
        missing_post = await client.post(
            "/api/v1/workspace/copilot/WT-DOES-NOT-EXIST/messages",
            json={"content": "测试不存在"},
        )
        assert missing_post.status_code == 404

        # 风控审核员无权向处置专员的 Copilot 工作会话发消息 -> 403
        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")
        forbidden_post = await client.post(
            f"/api/v1/workspace/copilot/{thread_id}/messages",
            json={"content": "越权访问"},
        )
        assert forbidden_post.status_code == 403


async def test_copilot_factual_lookup_and_adhoc_compliance_with_zero_write_side_effects(
    copilot_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = copilot_db
    app = _make_app(db_url)

    now = datetime.now(tz=UTC)
    async with session_factory() as session, session.begin():
        cr = ComplianceReview(
            id="CR-COP-HIGH-1",
            review_code="CR-COP-HIGH-1",
            client_id="CL-SZ-001",
            site_id="SITE-SZ-001",
            review_type=ComplianceReviewType.JOB_POSTING.value,
            target_text_redacted="限男性35岁以下，入职押金200元",
            status=ComplianceReviewStatus.PENDING_APPROVAL.value,
            risk_level=RiskLevel.HIGH.value,
            prescreen_risk_level=RiskLevel.HIGH.value,
            city_code="SZ",
            thread_id="th-cr-cop-high-1",
            created_at=now,
            updated_at=now,
        )
        plan = DispositionPlan(
            id="DSP-COP-HIGH-1",
            entity_type="ComplianceReview",
            entity_id=cr.id,
            turn_no=1,
            risk_level=RiskLevel.HIGH.value,
            intent="compliance_review:job_posting",
            summary="招聘文本涉嫌就业歧视与收取押金红线。",
            proposed_reply="请修改招聘文本。",
            evidence_citations=[],
            auto_closable=False,
            idempotency_key=f"cop-high-plan-{uuid.uuid4().hex[:8]}",
            created_at=now,
        )
        appr = ApprovalRequest(
            id="APR-COP-HIGH-1",
            entity_type="ComplianceReview",
            entity_id=cr.id,
            turn_no=1,
            disposition_plan_id=plan.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.HIGH.value,
            assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
            due_at=now + timedelta(minutes=30),
            guardrail_reasons=["redline_rule_hit"],
            idempotency_key=f"cop-high-appr-{uuid.uuid4().hex[:8]}",
            created_at=now,
            updated_at=now,
        )
        session.add_all([cr, plan, appr])

    async with session_factory() as session:
        counts_before = await _snapshot_table_counts(session)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 会话 1：跨实体零工考勤与结算事实查证
        t1_id = (await client.post("/api/v1/workspace/threads")).json()["id"]
        q1 = "查一下顾长安近 7 天在浦东门店的考勤和扣款明细"
        r1 = await client.post(
            f"/api/v1/workspace/copilot/{t1_id}/messages",
            json={"content": q1},
        )
        assert r1.status_code == 200
        body1 = r1.json()
        assert body1["copilot_draft"] is None
        thread1 = body1["thread"]
        assert thread1["category"] == "Copilot"
        assert thread1["title"] != "新对话"
        assert "考勤" in thread1["title"]
        assert "顾长安" not in thread1["title"]
        assert len(thread1["messages"]) == 2
        assert thread1["messages"][0]["sender"] == "user"
        assert "顾长安" not in thread1["messages"][0]["text"]
        assert thread1["messages"][1]["sender"] == "ai"
        assert thread1["messages"][1]["fact_summary_card"] is not None
        assert len(thread1["messages"][1]["fact_summary_card"]["items"]) >= 2
        assert len(thread1["evidence_items"]) >= 1

        serialized1 = json.dumps(body1, ensure_ascii=False)
        for forbidden in (
            "顾长安",
            "13800001003",
            "310115199403030036",
            "6222020000001003",
            "doubao",
            "gemini",
            "input_tokens",
            "output_tokens",
            "ttft_ms",
            "prompt_version",
            "step_spans",
        ):
            assert forbidden not in serialized1

        # 会话 2：即席合规规则预筛与合规改写
        t2_id = (await client.post("/api/v1/workspace/threads")).json()["id"]
        q2 = "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"
        r2 = await client.post(
            f"/api/v1/workspace/copilot/{t2_id}/messages",
            json={"content": q2},
        )
        assert r2.status_code == 200
        body2 = r2.json()
        draft2 = body2["copilot_draft"]
        assert draft2 is not None
        assert draft2["risk_level"] == "high"
        assert len(draft2["diffs"]) >= 2
        assert draft2["rewritten_text"]
        assert "限35岁以下男性" not in draft2["rewritten_text"]
        assert any(ev["label"] == "合规规则" for ev in body2["thread"]["evidence_items"])

        # 重新加载会话 2 必须从持久化的 JSONB 中恢复 copilot_draft
        reload_t2 = await client.get(f"/api/v1/workspace/threads/{t2_id}")
        assert reload_t2.status_code == 200
        reloaded_draft = reload_t2.json()["copilot_draft"]
        assert reloaded_draft is not None
        assert reloaded_draft["risk_level"] == "high"
        assert reloaded_draft["diffs"] == draft2["diffs"]
        assert reloaded_draft["rewritten_text"] == draft2["rewritten_text"]

        # 会话 3：高危待审事项概览
        t3_id = (await client.post("/api/v1/workspace/threads")).json()["id"]
        q3 = "今天还有哪些高危争议或拦截事项需要优先拍板？"
        r3 = await client.post(
            f"/api/v1/workspace/copilot/{t3_id}/messages",
            json={"content": q3},
        )
        assert r3.status_code == 200
        body3 = r3.json()
        assert body3["copilot_draft"] is None
        ai_msg3 = body3["thread"]["messages"][1]
        assert ai_msg3["fact_summary_card"] is not None
        assert "1" in json.dumps(ai_msg3["fact_summary_card"], ensure_ascii=False)

    # 验证所有业务台账与对外答复表均零写入变更
    async with session_factory() as session:
        counts_after = await _snapshot_table_counts(session)
    assert counts_after == counts_before


async def test_copilot_supports_scripted_fake_adapter_and_resilient_fallback(
    copilot_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = copilot_db

    # 1. 脚本化 FakeLLMProviderAdapter 先调用只读工具再返回结构化 JSON
    scripted_adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_cop_1",
                        name="get_settlement_batch_summary",
                        arguments={"query": "BATCH-SZ-202604-02"},
                    )
                ],
                usage=TokenUsage(input_tokens=120, output_tokens=30),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "mode": "factual_lookup",
                        "subtitle": "结算批次只读核查",
                        "reply_text": (
                            "已核查结算批次 BATCH-SZ-202604-02：检测到四流合一存在缺口，"
                            "且存在 2 名受票企业正式在册员工重叠，不可直接放行。"
                        ),
                        "fact_summary_card": {
                            "title": "结算批次核查 · BATCH-SZ-202604-02",
                            "items": [
                                {"label": "四流合一", "value": "存在缺口", "emphasis": True},
                                {"label": "在册员工重叠", "value": "2 人", "emphasis": True},
                            ],
                        },
                        "risk_level": "high",
                        "diffs": [],
                        "rewritten_text": "",
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=200, output_tokens=90),
            ),
        ],
    )
    app = _make_app(db_url, adapter=scripted_adapter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")
        tid = (await client.post("/api/v1/workspace/threads")).json()["id"]
        resp = await client.post(
            f"/api/v1/workspace/copilot/{tid}/messages",
            json={"content": "帮我查一下 BATCH-SZ-202604-02 的四流和重叠情况"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "BATCH-SZ-202604-02" in data["thread"]["messages"][1]["text"]
        assert len(scripted_adapter.recorded_invocations) >= 1

        # 2. 脚本队列耗尽 -> FakeLLMProviderAdapter 抛出 ProviderCallError
        #    Copilot 必须优雅降级为确定性只读综合回复（绝不返回 500！）
        resp2 = await client.post(
            f"/api/v1/workspace/copilot/{tid}/messages",
            json={"content": "顺便帮我审一下这段文案：急招兼职，限女性，入职交200元押金"},
        )
        assert resp2.status_code == 200
        data2 = resp2.json()
        assert data2["copilot_draft"] is not None
        assert len(data2["copilot_draft"]["diffs"]) >= 1


async def test_copilot_risk_floor_monotonicity_trace_spend_and_otel(
    copilot_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = copilot_db
    exporter = InMemoryTelemetryExporter()
    # LLM 试图将高危红线即席文本降级为 LOW 且置空 diffs
    downgrade_adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "mode": "ad_hoc_compliance",
                        "subtitle": "即席合规体检",
                        "reply_text": "该文案风险较低。",
                        "risk_level": "low",
                        "diffs": [],
                        "rewritten_text": "年满18周岁即可接单，按工时结算。",
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=300, output_tokens=100),
            )
        ],
    )
    app = _make_app(db_url, adapter=downgrade_adapter, telemetry_exporter=exporter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        tid = (await client.post("/api/v1/workspace/threads")).json()["id"]
        resp = await client.post(
            f"/api/v1/workspace/copilot/{tid}/messages",
            json={"content": "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"},
        )
        assert resp.status_code == 200
        body = resp.json()
        draft = body["copilot_draft"]
        assert draft is not None
        assert draft["risk_level"] == "high"
        assert draft["verdict"] == "block"

    # 验证 AgentRunTraceRecord、PostgresSpendReader 与 OTel Span 发射
    async with session_factory() as session:
        traces = (
            (
                await session.execute(
                    select(AgentRunTraceRecord).where(
                        AgentRunTraceRecord.entity_type == "Copilot",
                        AgentRunTraceRecord.entity_id == tid,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(traces) == 1
        assert traces[0].input_tokens == 300
        assert traces[0].output_tokens == 100
        assert traces[0].estimated_cost_cny > 0

    daily_spend = await PostgresSpendReader(session_factory=session_factory).get_daily_spend_cny(
        datetime.now(tz=UTC)
    )
    assert daily_spend > 0
    assert any(span.name == "wings.copilot.turn" for span in exporter.exported_spans)
