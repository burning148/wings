"""工单 #39 真实 PostgreSQL 集成测试：AI 执行轨迹持久化、脱敏防泄与历史回看。"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    OutboundMessageRecord,
)
from wings.domain_ledger import Ticket, TicketMessage, reset_sandbox_ledger
from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.platform.workspace import (
    StaffThreadState,
    WorkThread,
    WorkThreadMessage,
)
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    PiiRedactor,
    RiskLevel,
    TicketStatus,
)

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval_wt39"
)
FALLBACK_DEMO_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_demo"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"

FORBIDDEN_TECH_TOKENS = (
    "provider",
    "model_id",
    "input_tokens",
    "output_tokens",
    "ttft_ms",
    "latency_ms",
    "prompt_version",
    "git_sha",
    "step_spans",
    "source_type",
    "verified_facts",
    "doubao",
    "gemini",
)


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


def _parse_sse_events(body: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for frame in body.replace("\r\n", "\n").split("\n\n"):
        for line in frame.split("\n"):
            stripped = line.strip()
            if not stripped or stripped.startswith(":") or not stripped.startswith("data:"):
                continue
            events.append(json.loads(stripped[5:].strip()))
    return events


def _assert_no_forbidden_tokens(payload: Any) -> None:
    serialized = json.dumps(payload, ensure_ascii=False).lower()
    for token in FORBIDDEN_TECH_TOKENS:
        assert token not in serialized, f"检测到内部技术字段泄漏: {token}"


def _make_app(db_url: str) -> Any:
    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        handler=build_deterministic_demo_fake_handler(),
    )
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        use_fake_provider=True,
    )
    return create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        validate_gateway_on_startup=False,
    )


async def _login(client: httpx.AsyncClient, *, account: str, password: str) -> None:
    resp = await client.post("/api/v1/auth/login", json={"account": account, "password": password})
    assert resp.status_code == 200


@pytest_asyncio.fixture
async def trace_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(StaffThreadState))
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


async def test_migration_0012_adds_and_downgrades_trace_json_column(
    trace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """校验 Alembic 0012 在 work_thread_messages 增加 jsonb 列 trace_json 并支持回滚/重放。"""
    from alembic import command
    from alembic.config import Config

    db_url, session_factory = trace_db
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", to_sync_psycopg_dsn(db_url))

    async with session_factory() as session:
        col_type = (
            await session.execute(
                text(
                    "SELECT data_type, is_nullable FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'work_thread_messages' "
                    "AND column_name = 'trace_json'"
                )
            )
        ).one_or_none()
        assert col_type == ("jsonb", "YES")

    command.downgrade(alembic_cfg, "20260401_0011")
    try:
        async with session_factory() as session:
            col_after_down = (
                await session.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = 'work_thread_messages' "
                        "AND column_name = 'trace_json'"
                    )
                )
            ).scalar_one_or_none()
            assert col_after_down is None
    finally:
        command.upgrade(alembic_cfg, "head")

    async with session_factory() as session:
        col_after_up = (
            await session.execute(
                text(
                    "SELECT data_type, is_nullable FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'work_thread_messages' "
                    "AND column_name = 'trace_json'"
                )
            )
        ).one_or_none()
        assert col_after_up == ("jsonb", "YES")


async def test_copilot_lazy_and_followup_persist_sanitized_trace(
    trace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """Copilot 懒创建流式首轮与追问均持久化脱敏 trace_json 并可通过详情接口回读。"""
    db_url, session_factory = trace_db
    app = _make_app(db_url)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 1. 懒创建流式首轮（含手机号 PII）
        async with client.stream(
            "POST",
            "/api/v1/workspace/threads/messages/stream",
            json={
                "content": (
                    "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元，"
                    "联系13812345678"
                )
            },
        ) as resp:
            assert resp.status_code == 200
            raw_body = (await resp.aread()).decode("utf-8")

        events = _parse_sse_events(raw_body)
        created_evt = next(evt for evt in events if evt.get("type") == "thread_created")
        done_evt = next(evt for evt in events if evt.get("type") == "done")
        thread_id = str(created_evt["thread_id"])
        assert done_evt["thread"]["id"] == thread_id

        # 2. 刷新详情回读首轮 AI 执行轨迹
        detail_resp = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        ai_messages = [m for m in detail["messages"] if m["sender"] == "ai"]
        assert len(ai_messages) == 1
        first_trace = cast(dict[str, Any], ai_messages[0]["trace"])
        assert isinstance(first_trace, dict)
        assert first_trace["finish_reason"] == "completed"
        assert isinstance(first_trace["duration_seconds"], (int, float))
        assert first_trace["duration_seconds"] >= 0
        first_steps = cast(list[dict[str, Any]], first_trace["steps"])
        assert len(first_steps) >= 1
        for step in first_steps:
            assert step["status"] == "done"
            assert step["kind"] in ("thinking", "tool", "writing")
            assert isinstance(step["label"], str) and step["label"].strip()
        assert "13812345678" not in json.dumps(first_trace, ensure_ascii=False)
        _assert_no_forbidden_tokens(first_trace)

        # 3. 追问非流式消息同样持久化执行轨迹
        followup_resp = await client.post(
            f"/api/v1/workspace/copilot/{thread_id}/messages",
            json={"content": "今天还有哪些高危争议或拦截事项需要优先拍板？"},
        )
        assert followup_resp.status_code == 200
        followup_detail = followup_resp.json()["thread"]
        ai_messages_after = [m for m in followup_detail["messages"] if m["sender"] == "ai"]
        assert len(ai_messages_after) == 2
        second_trace = cast(dict[str, Any], ai_messages_after[1]["trace"])
        assert isinstance(second_trace, dict)
        assert second_trace["finish_reason"] == "completed"
        second_steps = cast(list[dict[str, Any]], second_trace["steps"])
        assert len(second_steps) >= 1
        _assert_no_forbidden_tokens(second_trace)

    # 校验数据库真实落盘 trace_json
    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(WorkThreadMessage)
                    .where(
                        WorkThreadMessage.thread_id == thread_id,
                        WorkThreadMessage.sender_type == "ai",
                    )
                    .order_by(WorkThreadMessage.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 2
        for row in rows:
            assert isinstance(row.trace_json, dict)
            assert row.trace_json["finish_reason"] == "completed"
            assert "13812345678" not in json.dumps(row.trace_json, ensure_ascii=False)
            _assert_no_forbidden_tokens(row.trace_json)


async def test_thread_command_stream_persists_trace_while_synthetic_first_ai_stays_none(
    trace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """业务事项 ThreadCommand 流式指令持久化轨迹，且首轮合成 ai-{plan.id} 保持 None。"""
    db_url, session_factory = trace_db
    now = datetime.now(tz=UTC)
    ticket_id = f"TKT-TRACE-{uuid.uuid4().hex[:6]}"
    plan_id = f"PLAN-TRACE-{uuid.uuid4().hex[:6]}"
    appr_id = f"APPR-TRACE-{uuid.uuid4().hex[:6]}"
    raw_phone = "13987654321"

    async with session_factory() as session, session.begin():
        session.add(
            Ticket(
                id=ticket_id,
                worker_id="WK-SH-003",
                client_id="CL-SH-001",
                site_id="SITE-SH-002",
                thread_id=f"ticket:{ticket_id}:turn:1",
                status=TicketStatus.PENDING_APPROVAL.value,
                risk_level=RiskLevel.MEDIUM.value,
                prescreen_risk_level=RiskLevel.MEDIUM.value,
                city_code="SH",
                turn_no=1,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            TicketMessage(
                id=f"TM-TRACE-{uuid.uuid4().hex[:6]}",
                ticket_id=ticket_id,
                turn_no=1,
                role="worker",
                content_redacted="昨晚下班缺卡导致结算少算了工时",
                occurred_at=now,
                created_at=now,
            )
        )
        session.add(
            DispositionPlan(
                id=plan_id,
                entity_type="Ticket",
                entity_id=ticket_id,
                turn_no=1,
                risk_level=RiskLevel.MEDIUM.value,
                intent="attendance_dispute",
                summary="考勤缺卡待专员确认补核方案。",
                proposed_reply="您好，已收到您的反馈，正在核实排班与打卡记录。",
                reconcile_action={"action": "reply"},
                evidence_citations=[],
                guardrail_reasons=[],
                auto_closable=False,
                idempotency_key=f"trace-plan-{uuid.uuid4().hex[:8]}",
                created_at=now,
            )
        )
        session.add(
            ApprovalRequest(
                id=appr_id,
                entity_type="Ticket",
                entity_id=ticket_id,
                disposition_plan_id=plan_id,
                turn_no=1,
                status=ApprovalStatus.PENDING.value,
                risk_level=RiskLevel.MEDIUM.value,
                assigned_role=ActorRole.CASE_SPECIALIST.value,
                due_at=now + timedelta(hours=2),
                guardrail_reasons=[],
                idempotency_key=f"trace-appr-{uuid.uuid4().hex[:8]}",
                created_at=now,
                updated_at=now,
            )
        )

    app = _make_app(db_url)
    thread_id = f"tkt-{ticket_id}"
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        async with client.stream(
            "POST",
            f"/api/v1/workspace/threads/{thread_id}/messages/stream",
            json={"content": f"帮我核查一下班次记录，联系电话 {raw_phone}"},
        ) as resp:
            assert resp.status_code == 200
            raw_body = (await resp.aread()).decode("utf-8")

        events = _parse_sse_events(raw_body)
        assert any(evt.get("type") == "done" for evt in events)

        detail_resp = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()

        synthetic_ai = next(m for m in detail["messages"] if m["id"] == f"ai-{plan_id}")
        assert synthetic_ai["trace"] is None

        command_ai = [
            m for m in detail["messages"] if m["sender"] == "ai" and m["id"] != f"ai-{plan_id}"
        ]
        assert len(command_ai) == 1
        cmd_trace = cast(dict[str, Any], command_ai[0]["trace"])
        assert isinstance(cmd_trace, dict)
        assert cmd_trace["finish_reason"] == "completed"
        cmd_steps = cast(list[dict[str, Any]], cmd_trace["steps"])
        assert len(cmd_steps) >= 1
        assert raw_phone not in json.dumps(cmd_trace, ensure_ascii=False)
        _assert_no_forbidden_tokens(cmd_trace)


async def test_sanitize_trace_strips_pii_and_forbidden_tokens_and_supports_stopped_reason(
    trace_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """纯函数脱敏防泄校验与 finish_reason='stopped' 持久化回读校验。"""
    from wings.platform.workspace.trace_codec import sanitize_trace_for_persistence

    db_url, session_factory = trace_db
    raw_steps = [
        {
            "step_id": "provider_step_doubao",
            "text": "正在调用 doubao model_id=ep-123 核查张三手机 13800138000",
            "status": "done",
            "kind": "thinking",
            "detail": "input_tokens=120 ttft_ms=80 verified_facts={}",
        },
        {
            "step_id": "tool:lookup-1",
            "text": "已核对张三 13800138000 的身份证 440301199001011234",
            "status": "done",
            "kind": "tool",
            "detail": "命中 2 条业务依据，联系 13911112222",
        },
        {
            "step_id": "writing:1",
            "text": "正在整理答复草稿",
            "status": "running",
            "kind": "writing",
            "detail": None,
        },
    ]

    sanitized = sanitize_trace_for_persistence(
        raw_steps,
        duration_seconds=3.456,
        finish_reason="stopped",
        redactor=PiiRedactor(),
        known_names=("张三",),
    )
    assert sanitized is not None
    assert sanitized["finish_reason"] == "stopped"
    assert abs(float(sanitized["duration_seconds"]) - 3.46) < 0.01
    assert len(sanitized["steps"]) == 3
    serialized = json.dumps(sanitized, ensure_ascii=False)
    assert "张三" not in serialized
    assert "13800138000" not in serialized
    assert "440301199001011234" not in serialized
    assert "13911112222" not in serialized
    _assert_no_forbidden_tokens(sanitized)
    # 第二个合法步骤保留人话内容且脱敏
    assert "命中 2 条业务依据" in (sanitized["steps"][1]["detail"] or "")
    # stopped 状态下允许保留 running 标记供后续 #40 按需复用
    assert sanitized["steps"][2]["status"] == "running"

    # 写入数据库后经详情接口准确回传 finish_reason="stopped"
    now = datetime.now(tz=UTC)
    thread_id = f"WT-{uuid.uuid4().hex[:12]}"
    msg_id = f"WTM-{uuid.uuid4().hex[:12]}"
    async with session_factory() as session, session.begin():
        session.add(
            WorkThread(
                id=thread_id,
                category="Copilot",
                entity_type=None,
                entity_id=None,
                owner_staff_id="STAFF-CS-001",
                assigned_role=ActorRole.CASE_SPECIALIST.value,
                title="已停止生成测试会话",
                subtitle="已手动停止",
                status="chatting",
                risk_level="neutral",
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            WorkThreadMessage(
                id=msg_id,
                thread_id=thread_id,
                sender_type="ai",
                sender_name="Wings 助手",
                content="这是手动停止前已输出的部分回复。",
                fact_card_json=None,
                evidence_json=None,
                action_confirm_json=None,
                trace_json=sanitized,
                created_at=now,
            )
        )

    app = _make_app(db_url)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        detail_resp = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        ai_msg = next(m for m in detail["messages"] if m["id"] == msg_id)
        assert ai_msg["trace"]["finish_reason"] == "stopped"
        assert abs(float(ai_msg["trace"]["duration_seconds"]) - 3.46) < 0.01
        assert len(ai_msg["trace"]["steps"]) == 3
        _assert_no_forbidden_tokens(ai_msg["trace"])
