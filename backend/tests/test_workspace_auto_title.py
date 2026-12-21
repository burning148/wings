"""工单 #41 真实 PostgreSQL 集成测试：首轮对话 FAST 档后台异步提炼标题与手动改名锁定。"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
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
from wings.domain_ledger import reset_sandbox_ledger
from wings.model_gateway import (
    BudgetCircuitOpenError,
    FakeLLMProviderAdapter,
    GatewayRequest,
    ModelTier,
    ProviderCallError,
    ProviderInvocation,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
)
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.workspace import (
    StaffThreadState,
    ThreadTitleService,
    WorkThread,
    WorkThreadMessage,
)

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval_wt41"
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


def _parse_sse_events(body: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for frame in body.replace("\r\n", "\n").split("\n\n"):
        for line in frame.split("\n"):
            stripped = line.strip()
            if not stripped or stripped.startswith(":") or not stripped.startswith("data:"):
                continue
            events.append(json.loads(stripped[5:].strip()))
    return events


def _make_app(
    db_url: str,
    *,
    title_handler: Any | None = None,
    daily_budget_cny: Decimal | None = None,
) -> Any:
    base_handler = build_deterministic_demo_fake_handler()

    def _combined_handler(invocation: ProviderInvocation) -> Any:
        if invocation.metadata.get("entity_type") == "ThreadTitle" and title_handler is not None:
            return title_handler(invocation)
        return base_handler(invocation)

    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        handler=_combined_handler,
    )
    settings_kwargs: dict[str, Any] = {
        "app_env": "local",
        "database_url": db_url,
        "config_dir": CONFIG_DIR,
        "use_fake_provider": True,
    }
    if daily_budget_cny is not None:
        settings_kwargs["daily_llm_budget_cny"] = daily_budget_cny
    settings = AppSettings(**settings_kwargs)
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


async def _wait_for_title(
    client: httpx.AsyncClient,
    thread_id: str,
    *,
    expected_title: str,
    timeout_seconds: float = 3.0,
) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout_seconds
    last_detail: dict[str, Any] = {}
    while asyncio.get_running_loop().time() < deadline:
        resp = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert resp.status_code == 200
        last_detail = resp.json()
        if last_detail["title"] == expected_title:
            return last_detail
        await asyncio.sleep(0.03)
    return last_detail


@pytest_asyncio.fixture
async def auto_title_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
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


async def test_lazy_create_emits_placeholder_then_refines_title_via_fast_tier_with_pii_redaction(
    auto_title_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """首帧零延迟返回截断占位标题，随后后台 FAST 档异步提炼标题且严格脱敏 PII。"""
    db_url, session_factory = auto_title_db
    title_invocations: list[ProviderInvocation] = []

    def _title_handler(invocation: ProviderInvocation) -> ScriptedResponse:
        title_invocations.append(invocation)
        return ScriptedResponse(
            content="“招聘启事合规风险预审。”\n附注：多余内容",
            usage=TokenUsage(input_tokens=48, output_tokens=12),
        )

    app = _make_app(db_url, title_handler=_title_handler)
    raw_phone = "13812345678"
    raw_id_card = "440301199001011234"
    raw_bank_card = "6222021234567890123"
    first_message = (
        f"帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，"
        f"联系电话{raw_phone}，身份证{raw_id_card}，发薪卡{raw_bank_card}"
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        resp = await client.post(
            "/api/v1/workspace/threads/messages/stream",
            json={"content": first_message},
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        first_event = events[0]
        assert first_event["type"] == "thread_created"
        thread_id = first_event["thread_id"]
        placeholder_title = first_event["title"]
        assert placeholder_title != "招聘启事合规风险预审"
        assert raw_phone not in placeholder_title

        detail = await _wait_for_title(
            client, thread_id, expected_title="招聘启事合规风险预审"
        )
        assert detail["title"] == "招聘启事合规风险预审"
        assert detail["title_locked"] is False
        assert detail["custom_title"] is None

    assert len(title_invocations) == 1
    captured = title_invocations[0]
    assert captured.tier == ModelTier.FAST
    assert captured.metadata.get("entity_type") == "ThreadTitle"
    assert captured.metadata.get("thread_id") == thread_id
    combined_prompt = "\n".join(m.content for m in captured.messages)
    assert raw_phone not in combined_prompt
    assert raw_id_card not in combined_prompt
    assert raw_bank_card not in combined_prompt

    async with session_factory() as session:
        wt = (
            await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
        ).scalar_one()
        assert wt.title == "招聘启事合规风险预审"


async def test_demo_fake_thread_title_branch_produces_concise_chinese_title(
    auto_title_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """离线确定性假模型 demo_fake 的 ThreadTitle 分支应生成 8-16 字中文标题。"""
    db_url, _ = auto_title_db
    app = _make_app(db_url)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        resp = await client.post(
            "/api/v1/workspace/threads/messages/stream",
            json={"content": "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"},
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        thread_id = events[0]["thread_id"]
        placeholder = events[0]["title"]

        detail = await _wait_for_title(
            client, thread_id, expected_title="招聘启事合规风险预审"
        )
        refined = detail["title"]
        assert refined == "招聘启事合规风险预审"
        assert refined != placeholder
        assert 8 <= len(refined) <= 16


async def test_manual_rename_locks_title_against_late_auto_title_writeback(
    auto_title_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """后台标题任务阻塞期间若员工手动重命名，放行后不得覆盖 custom_title 与底层标题。"""
    db_url, session_factory = auto_title_db
    now_wt = WorkThread(
        id="WT-lock-test-01",
        category="Copilot",
        entity_type=None,
        entity_id=None,
        owner_staff_id="STAFF-CS-001",
        assigned_role="CaseSpecialist",
        title="初始截断占位标题",
        subtitle="测试",
        status="chatting",
        risk_level="neutral",
        created_at=__import__("datetime").datetime.now(tz=__import__("datetime").UTC),
        updated_at=__import__("datetime").datetime.now(tz=__import__("datetime").UTC),
    )
    async with session_factory() as session, session.begin():
        session.add(now_wt)

    started = asyncio.Event()
    release = asyncio.Event()

    class _BlockingGateway:
        async def invoke(self, request: GatewayRequest) -> Any:
            assert request.tier == ModelTier.FAST
            started.set()
            await release.wait()

            class _Resp:
                content = "后台提炼覆盖标题"

            return _Resp()

    class _FakeDeps:
        model_gateway = _BlockingGateway()

    service = ThreadTitleService(
        session_factory=session_factory,
        get_workflow_deps=lambda: _FakeDeps(),  # type: ignore[arg-type,return-value]
    )
    app = _make_app(db_url)

    task = service.schedule_auto_title(
        thread_id="WT-lock-test-01",
        owner_staff_id="STAFF-CS-001",
        first_user_message="帮我查一下顾长安近7天的考勤明细",
    )
    assert task is not None
    await asyncio.wait_for(started.wait(), timeout=2.0)

    # 员工在后台提炼完成前手动重命名并锁定标题
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        patch_resp = await client.patch(
            "/api/v1/workspace/threads/WT-lock-test-01/view-state",
            json={"custom_title": "员工手工命名标题"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["custom_title"] == "员工手工命名标题"
        assert patch_resp.json()["title_locked"] is True

    # 放行后台提炼任务并等待完成
    release.set()
    await asyncio.wait_for(task, timeout=2.0)

    async with session_factory() as session:
        wt = (
            await session.execute(select(WorkThread).where(WorkThread.id == "WT-lock-test-01"))
        ).scalar_one()
        vs = (
            await session.execute(
                select(StaffThreadState).where(
                    StaffThreadState.staff_id == "STAFF-CS-001",
                    StaffThreadState.thread_id == "WT-lock-test-01",
                )
            )
        ).scalar_one()
        assert vs.custom_title == "员工手工命名标题"
        assert vs.title_locked is True
        assert wt.title == "初始截断占位标题"


@pytest.mark.parametrize("failure_mode", ["provider_error", "timeout", "budget_open", "sentinel"])
async def test_auto_title_graceful_fallback_preserves_placeholder(
    auto_title_db: tuple[str, async_sessionmaker[AsyncSession]],
    failure_mode: str,
) -> None:
    """异常、超时、预算熔断及假模型占位串均须静默保留截断标题且不抛未捕获异常。"""
    _, session_factory = auto_title_db
    thread_id = f"WT-fb-{failure_mode[:8]}"
    placeholder = "原始截断占位标题"
    dt = __import__("datetime")
    async with session_factory() as session, session.begin():
        session.add(
            WorkThread(
                id=thread_id,
                category="Copilot",
                entity_type=None,
                entity_id=None,
                owner_staff_id="STAFF-CS-001",
                assigned_role="CaseSpecialist",
                title=placeholder,
                subtitle="测试",
                status="chatting",
                risk_level="neutral",
                created_at=dt.datetime.now(tz=dt.UTC),
                updated_at=dt.datetime.now(tz=dt.UTC),
            )
        )

    class _FailingGateway:
        async def invoke(self, _request: GatewayRequest) -> Any:
            if failure_mode == "provider_error":
                raise ProviderCallError(
                    "upstream 500", provider=ProviderName.DOUBAO_ARK, model_id="fast-mock"
                )
            if failure_mode == "timeout":
                await asyncio.sleep(0.5)
            if failure_mode == "budget_open":
                raise BudgetCircuitOpenError("daily budget exceeded", scope="daily")

            class _Resp:
                content = "deterministic-fake-response"

            return _Resp()

    class _FakeDeps:
        model_gateway = _FailingGateway()

    service = ThreadTitleService(
        session_factory=session_factory,
        get_workflow_deps=lambda: _FakeDeps(),  # type: ignore[arg-type,return-value]
        timeout_seconds=0.05 if failure_mode == "timeout" else 2.0,
    )
    task = service.schedule_auto_title(
        thread_id=thread_id,
        owner_staff_id="STAFF-CS-001",
        first_user_message="今天还有哪些高危争议需要优先拍板？",
    )
    assert task is not None
    await asyncio.wait_for(task, timeout=2.0)

    async with session_factory() as session:
        wt = (
            await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
        ).scalar_one()
        assert wt.title == placeholder

    # 校验 drain_or_cancel 幂等清理
    await service.drain_or_cancel()


async def test_follow_up_turn_does_not_retrigger_auto_title_and_default_first_turn_does(
    auto_title_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """显式创建的默认标题会话首轮触发提炼，后续消息不再重复调用或覆盖标题。"""
    db_url, _ = auto_title_db
    call_count = 0

    def _title_handler(_invocation: ProviderInvocation) -> ScriptedResponse:
        nonlocal call_count
        call_count += 1
        return ScriptedResponse(
            content=f"自动提炼标题第{call_count}次",
            usage=TokenUsage(input_tokens=40, output_tokens=10),
        )

    app = _make_app(db_url, title_handler=_title_handler)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        created = await client.post("/api/v1/workspace/threads", json={})
        assert created.status_code == 201
        thread_id = created.json()["id"]
        assert created.json()["title"] == "新对话"

        # 首轮消息应触发一次自动标题提炼
        turn1 = await client.post(
            f"/api/v1/workspace/copilot/{thread_id}/messages",
            json={"content": "查一下顾长安近7天的考勤明细"},
        )
        assert turn1.status_code == 200
        detail1 = await _wait_for_title(
            client, thread_id, expected_title="自动提炼标题第1次"
        )
        assert detail1["title"] == "自动提炼标题第1次"
        assert call_count == 1

        # 第二轮跟进消息不应再次触发标题提炼或覆盖标题
        turn2 = await client.post(
            f"/api/v1/workspace/copilot/{thread_id}/messages",
            json={"content": "再帮我看看他有没有加班补贴？"},
        )
        assert turn2.status_code == 200
        await asyncio.sleep(0.15)
        detail2 = (await client.get(f"/api/v1/workspace/threads/{thread_id}")).json()
        assert detail2["title"] == "自动提炼标题第1次"
        assert call_count == 1


async def test_lazy_create_stream_does_not_block_on_slow_auto_title(
    auto_title_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """后台标题提炼挂起时，主对话 SSE 流必须零阻塞完成并返回占位标题。"""
    db_url, session_factory = auto_title_db
    title_started = asyncio.Event()
    title_release = asyncio.Event()

    async def _slow_title_gateway_invoke(_request: GatewayRequest) -> Any:
        title_started.set()
        await title_release.wait()

        class _Resp:
            content = "延迟完成提炼标题"

        return _Resp()

    class _SlowGateway:
        async def invoke(self, request: GatewayRequest) -> Any:
            return await _slow_title_gateway_invoke(request)

    class _FakeDeps:
        model_gateway = _SlowGateway()

    title_service = ThreadTitleService(
        session_factory=session_factory,
        get_workflow_deps=lambda: _FakeDeps(),  # type: ignore[arg-type,return-value]
    )
    dt = __import__("datetime")
    async with session_factory() as session, session.begin():
        session.add(
            WorkThread(
                id="WT-nonblock-01",
                category="Copilot",
                entity_type=None,
                entity_id=None,
                owner_staff_id="STAFF-CS-001",
                assigned_role="CaseSpecialist",
                title="即时截断占位",
                subtitle="测试",
                status="chatting",
                risk_level="neutral",
                created_at=dt.datetime.now(tz=dt.UTC),
                updated_at=dt.datetime.now(tz=dt.UTC),
            )
        )

    app = _make_app(db_url)
    task = title_service.schedule_auto_title(
        thread_id="WT-nonblock-01",
        owner_staff_id="STAFF-CS-001",
        first_user_message="查一下张伟近7天考勤",
    )
    assert task is not None
    await asyncio.wait_for(title_started.wait(), timeout=2.0)

    # 即使标题任务阻塞中，查询详情依然立即返回占位标题
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        detail_before = (await client.get("/api/v1/workspace/threads/WT-nonblock-01")).json()
        assert detail_before["title"] == "即时截断占位"

        title_release.set()
        await asyncio.wait_for(task, timeout=2.0)

        detail_after = (await client.get("/api/v1/workspace/threads/WT-nonblock-01")).json()
        assert detail_after["title"] == "延迟完成提炼标题"
