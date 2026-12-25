"""Spec 1A-T5（#62）滚动发布优雅排水、崩溃孤儿回收与四态 TraceFinishReason 真实 PG 集成测试。"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import psycopg
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.types import Message

from test_workspace_parallel_runs import GatedFakeAdapter
from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.api.probes import ReadinessCheckResult, ReadinessReport
from wings.delivery_and_audit import AuditEventRecord
from wings.model_gateway import (
    ProviderInvocation,
    ProviderName,
    ScriptedOutcome,
    ScriptedResponse,
)
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.jobs import SingleLeaderPeriodicScheduler
from wings.platform.workspace.models import (
    ActiveThreadRunRecord,
    RunStreamEventRecord,
    StaffThreadState,
    WorkThread,
    WorkThreadMessage,
)
from wings.platform.workspace.run_runtime import (
    PostgresThreadRunRuntime,
    extract_progress_from_events,
)
from wings.platform.workspace.schemas import TraceFinishReason, WorkThreadTrace
from wings.platform.workspace.trace_codec import (
    parse_persisted_trace,
    sanitize_trace_for_persistence,
)

DEFAULT_T5_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1a_t5"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _resolve_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_T5_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")


class _ReadyProbe:
    async def check(self) -> ReadinessReport:
        return ReadinessReport(
            ready=True,
            checks={"database": ReadinessCheckResult(ok=True, detail="ok")},
        )


def test_trace_finish_reason_supports_four_states_and_placeholders() -> None:
    """Slice 1：TraceFinishReason 扩展为四态，并正确序列化步骤状态与柔和中断占位文案。"""
    expected_states: tuple[TraceFinishReason, ...] = (
        "completed",
        "stopped",
        "interrupted_by_restart",
        "worker_crashed",
    )
    now = datetime.now(tz=UTC)
    for reason in expected_states:
        trace_dict = sanitize_trace_for_persistence(
            [
                {
                    "id": "step-1",
                    "label": "正在检索考勤台账",
                    "status": "running",
                    "kind": "tool",
                    "detail": None,
                }
            ],
            duration_seconds=1.25,
            finish_reason=reason,
        )
        assert trace_dict is not None
        assert trace_dict["finish_reason"] == reason
        # 非 completed 状态保留原 running 状态；completed 强制转为 done
        expected_step_status = "done" if reason == "completed" else "running"
        assert trace_dict["steps"][0]["status"] == expected_step_status

        validated = WorkThreadTrace.model_validate(trace_dict)
        assert validated.finish_reason == reason
        reparsed = parse_persisted_trace(trace_dict)
        assert reparsed is not None
        assert reparsed.finish_reason == reason

    # 无正文、无步骤时：重启中断与崩溃中断均生成柔和中文占位文案与兜底步骤
    restart_text, restart_trace = extract_progress_from_events(
        [],
        started_at=now,
        finished_at=now + timedelta(seconds=3),
        finish_reason="interrupted_by_restart",
    )
    assert "重启" in restart_text
    assert "Traceback" not in restart_text
    assert restart_trace is not None
    assert restart_trace["finish_reason"] == "interrupted_by_restart"
    assert len(restart_trace["steps"]) == 1

    crash_text, crash_trace = extract_progress_from_events(
        [],
        started_at=now,
        finished_at=now + timedelta(seconds=5),
        finish_reason="worker_crashed",
    )
    assert "中断" in crash_text
    assert "Traceback" not in crash_text
    assert crash_trace is not None
    assert crash_trace["finish_reason"] == "worker_crashed"
    assert len(crash_trace["steps"]) == 1


def _make_worker_app(
    db_url: str,
    adapter: GatedFakeAdapter,
    *,
    run_drain_grace_seconds: float = 0.4,
    run_heartbeat_interval_seconds: float = 10.0,
    run_heartbeat_timeout_seconds: float = 45.0,
    run_orphan_sweep_interval_seconds: float = 15.0,
    run_reserved_ttl_seconds: float = 30.0,
    listen_poll_interval_seconds: float = 0.15,
    app_role: str = "all",
) -> FastAPI:
    settings = AppSettings(
        app_env="local",
        app_role=app_role,  # type: ignore[arg-type]
        app_workers=2,
        database_url=db_url,
        config_dir=CONFIG_DIR,
        use_fake_provider=True,
        allow_single_provider_degraded=True,
        run_delta_flush_interval_ms=30,
        run_delta_flush_min_chars=4,
        run_drain_grace_seconds=run_drain_grace_seconds,
        run_heartbeat_interval_seconds=run_heartbeat_interval_seconds,
        run_heartbeat_timeout_seconds=run_heartbeat_timeout_seconds,
        run_orphan_sweep_interval_seconds=run_orphan_sweep_interval_seconds,
        run_reserved_ttl_seconds=run_reserved_ttl_seconds,
        listen_poll_interval_seconds=listen_poll_interval_seconds,
        frontend_dist_dir=None,
    )
    return create_app(
        settings=settings,
        readiness_probe=_ReadyProbe(),
        validate_gateway_on_startup=False,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
    )


async def _login(client: httpx.AsyncClient, *, account: str, password: str) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"account": account, "password": password},
    )
    assert resp.status_code == 200, resp.text
    cookie = resp.headers.get("set-cookie", "")
    assert cookie
    return cookie.split(";", 1)[0]


async def _open_raw_sse(
    app: FastAPI,
    *,
    method: str,
    path: str,
    cookie_header: str,
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[
    asyncio.Queue[tuple[str | None, dict[str, Any]]],
    asyncio.Future[int],
    asyncio.Task[None],
    asyncio.Event,
    asyncio.Event,
]:
    """直驱 ASGI 协议栈打开 SSE，实时解析 `id:` 游标与 `data:` 负载并支持主动断连。"""
    event_q: asyncio.Queue[tuple[str | None, dict[str, Any]]] = asyncio.Queue()
    status_future: asyncio.Future[int] = asyncio.get_running_loop().create_future()
    disconnected = asyncio.Event()
    eof_event = asyncio.Event()
    body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    req_sent = False
    buf = ""

    raw_headers: list[tuple[bytes, bytes]] = [
        (b"host", b"test"),
        (b"accept", b"text/event-stream"),
        (b"cookie", cookie_header.encode("utf-8")),
    ]
    if headers:
        for k, v in headers.items():
            raw_headers.append((k.lower().encode("utf-8"), v.encode("utf-8")))
    if body is not None:
        raw_headers.append((b"content-type", b"application/json"))
        raw_headers.append((b"content-length", str(len(body_bytes)).encode("utf-8")))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "headers": raw_headers,
    }

    async def receive() -> dict[str, Any]:
        nonlocal req_sent
        if not req_sent:
            req_sent = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        await disconnected.wait()
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        nonlocal buf
        msg_type = message.get("type")
        if msg_type == "http.response.start":
            if not status_future.done():
                status_future.set_result(int(message["status"]))
            return
        if msg_type == "http.response.body":
            chunk = bytes(message.get("body", b"")).decode("utf-8", errors="ignore")
            if chunk:
                buf += chunk
                while "\n\n" in buf:
                    frame, buf = buf.split("\n\n", 1)
                    frame_id: str | None = None
                    for raw_line in frame.splitlines():
                        line = raw_line.strip()
                        if line.startswith("id:"):
                            frame_id = line[3:].strip() or None
                        elif line.startswith("data:"):
                            raw_json = line[5:].strip()
                            if raw_json:
                                await event_q.put((frame_id, json.loads(raw_json)))
            if not message.get("more_body", False):
                eof_event.set()

    task = asyncio.create_task(app(scope, receive, send))
    return event_q, status_future, task, disconnected, eof_event


@pytest_asyncio.fixture
async def t5_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _clean() -> None:
        async with factory() as session, session.begin():
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(RunStreamEventRecord))
            await session.execute(delete(ActiveThreadRunRecord))
            await session.execute(delete(StaffThreadState))
            await session.execute(delete(WorkThreadMessage))
            await session.execute(delete(WorkThread))

    await _clean()
    try:
        yield db_url, factory
    finally:
        await _clean()
        await engine.dispose()


async def _wait_for_event(
    queue: asyncio.Queue[tuple[str | None, dict[str, Any]]],
    predicate: Callable[[tuple[str | None, dict[str, Any]]], bool],
    *,
    timeout: float = 5.0,
) -> tuple[str | None, dict[str, Any]]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise TimeoutError("Timed out waiting for expected SSE event")
        item = await asyncio.wait_for(queue.get(), timeout=remaining)
        if predicate(item):
            return item


@pytest.mark.asyncio
async def test_graceful_drain_waits_for_in_flight_run_to_complete_and_marks_readyz_503(
    t5_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """Slice 2a：停机时立即切 draining (readyz=503)，并在宽限期内等活跃运行自然 completed。"""
    db_url, factory = t5_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app_a = _make_worker_app(db_url, adapter, run_drain_grace_seconds=5.0)
    thread_id = ""
    async with (
        app_a.router.lifespan_context(app_a),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a),
            base_url="http://test",
        ) as client_a,
    ):
        cookie = await _login(client_a, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        create_resp = await client_a.post(
            "/api/v1/workspace/threads",
            headers={"Cookie": cookie},
            json={"title": "优雅排水自然收尾测试"},
        )
        assert create_resp.status_code == 201
        thread_id = create_resp.json()["id"]

        paused, release = adapter.create_thread_gate(thread_id)
        event_q, status_fut, sse_task, disconnected, _eof = await _open_raw_sse(
            app_a,
            method="POST",
            path=f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            cookie_header=cookie,
            body={"content": "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"},
        )
        assert await asyncio.wait_for(status_fut, timeout=5.0) == 200
        await asyncio.wait_for(paused.wait(), timeout=5.0)

        # 模拟进入优雅排水阶段：置位 draining 后 /readyz 必须立刻返回 503
        app_a.state.draining = True
        ready_resp = await client_a.get("/readyz")
        assert ready_resp.status_code == 503
        assert ready_resp.json()["checks"]["lifecycle"]["detail"] == "draining"

        # 异步启动排水等待，期间在宽限期内放行 LLM 生成
        drain_task = asyncio.create_task(
            app_a.state.run_runtime.drain_or_cancel(timeout_seconds=5.0)
        )
        await asyncio.sleep(0.15)
        assert not drain_task.done()
        release.set()
        await asyncio.wait_for(drain_task, timeout=5.0)

        done_id, done_evt = await _wait_for_event(
            event_q, lambda item: item[1].get("type") == "done", timeout=5.0
        )
        assert done_id is not None
        assert done_evt.get("interrupted") is not True
        disconnected.set()
        await asyncio.gather(sse_task, return_exceptions=True)

    async with factory() as session:
        lease = (
            await session.execute(
                select(ActiveThreadRunRecord).where(ActiveThreadRunRecord.thread_id == thread_id)
            )
        ).scalar_one()
        assert lease.status == "completed"
        ai_msg = (
            await session.execute(
                select(WorkThreadMessage).where(
                    WorkThreadMessage.thread_id == thread_id,
                    WorkThreadMessage.sender_type == "ai",
                )
            )
        ).scalar_one()
        assert ai_msg.content.strip()
        assert ai_msg.trace_json is not None
        assert ai_msg.trace_json["finish_reason"] == "completed"


@pytest.mark.asyncio
async def test_graceful_drain_timeout_flushes_partial_reply_and_notifies_remote_subscriber(
    t5_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """Slice 2b：宽限期届满协作取消，脱敏落盘 interrupted_by_restart 并通知跨 Worker 订阅者。"""
    db_url, factory = t5_db
    base_handler = build_deterministic_demo_fake_handler()

    def _pii_partial_handler(inv: ProviderInvocation) -> ScriptedOutcome:
        resp = base_handler(inv)
        if (
            inv.metadata.get("entity_type") == "Copilot"
            and isinstance(resp, ScriptedResponse)
            and not resp.tool_calls
            and resp.content
        ):
            try:
                parsed = json.loads(resp.content)
            except json.JSONDecodeError:
                return resp
            if isinstance(parsed, dict):
                parsed_dict = cast(dict[str, Any], parsed)
                reply_text = parsed_dict.get("reply_text")
                if isinstance(reply_text, str):
                    parsed_dict["reply_text"] = (
                        "已生成前半段（联系人手机 13812345678），" + reply_text
                    )
                    return dataclasses.replace(
                        resp,
                        content=json.dumps(parsed_dict, ensure_ascii=False),
                    )
        return resp

    adapter_a = GatedFakeAdapter(handler=_pii_partial_handler)
    adapter_b = GatedFakeAdapter(handler=base_handler)
    app_a = _make_worker_app(db_url, adapter_a, run_drain_grace_seconds=0.35)
    app_b = _make_worker_app(db_url, adapter_b, run_drain_grace_seconds=0.35)

    thread_id = ""
    async with (
        app_b.router.lifespan_context(app_b),
        app_a.router.lifespan_context(app_a),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a),
            base_url="http://test-a",
        ) as client_a,
    ):
        cookie = await _login(
            client_a, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
        )
        create_resp = await client_a.post(
            "/api/v1/workspace/threads",
            headers={"Cookie": cookie},
            json={"title": "优雅排水超窗中断测试"},
        )
        assert create_resp.status_code == 201
        thread_id = create_resp.json()["id"]

        paused, _release = adapter_a.create_thread_gate(thread_id)
        _eq_a, sf_a, task_a, disc_a, _eof_a = await _open_raw_sse(
            app_a,
            method="POST",
            path=f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            cookie_header=cookie,
            body={
                "content": "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"
            },
        )
        assert await asyncio.wait_for(sf_a, timeout=5.0) == 200
        await asyncio.wait_for(paused.wait(), timeout=5.0)
        await asyncio.sleep(0.1)

        # 在 Worker B 上跨进程订阅该活跃运行
        eq_b, sf_b, task_b, disc_b, _eof_b = await _open_raw_sse(
            app_b,
            method="GET",
            path=f"/api/v1/workspace/threads/{thread_id}/run/stream",
            cookie_header=cookie,
        )
        assert await asyncio.wait_for(sf_b, timeout=5.0) == 200
        await _wait_for_event(
            eq_b,
            lambda item: item[1].get("type") == "delta"
            and "已生成前半段" in str(item[1].get("text", "")),
            timeout=5.0,
        )

        # 断开 Worker A 的客户端连接，但保持 Worker B 订阅在线；随即在 A 上执行超窗排水
        disc_a.set()
        await asyncio.gather(task_a, return_exceptions=True)

        app_a.state.draining = True
        await app_a.state.run_runtime.drain_or_cancel(timeout_seconds=0.35)

        # 校验 Worker B 在线收到终态 done 事件（interrupted_by_restart）
        _done_id, done_evt = await _wait_for_event(
            eq_b, lambda item: item[1].get("type") == "done", timeout=5.0
        )
        assert done_evt.get("finish_reason") == "interrupted_by_restart"
        assert done_evt.get("interrupted") is True
        assert done_evt.get("stopped") is False
        assert done_evt.get("thread", {}).get("id") == thread_id
        disc_b.set()
        await asyncio.gather(task_b, return_exceptions=True)

    async with factory() as session:
        lease = (
            await session.execute(
                select(ActiveThreadRunRecord).where(ActiveThreadRunRecord.thread_id == thread_id)
            )
        ).scalar_one()
        assert lease.status == "interrupted_by_restart"
        assert lease.finished_at is not None

        ai_msg = (
            await session.execute(
                select(WorkThreadMessage).where(
                    WorkThreadMessage.thread_id == thread_id,
                    WorkThreadMessage.sender_type == "ai",
                )
            )
        ).scalar_one()
        assert "已生成前半段" in ai_msg.content
        assert "13812345678" not in ai_msg.content
        assert ai_msg.trace_json is not None
        assert ai_msg.trace_json["finish_reason"] == "interrupted_by_restart"


class _ManualClock:
    """可注入手动推进的 UTC 时钟。"""

    def __init__(self, initial: datetime | None = None) -> None:
        self._now = initial or datetime(2026, 4, 15, 10, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> datetime:
        self._now = self._now + timedelta(seconds=seconds)
        return self._now


@pytest.mark.asyncio
async def test_orphan_sweep_reclaims_crashed_stopped_and_expired_reserved_runs(
    t5_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """Slice 3：45s 心跳超时回收固化 worker_crashed 与审计事件，并清理过期 reserved。"""
    db_url, factory = t5_db
    clock = _ManualClock(datetime(2026, 4, 15, 10, 0, 0, tzinfo=UTC))
    base_time = clock()

    # 造 5 条不同状态的租约数据：
    # 1) WT-CRASH：running，超 45s，有脱敏进度事件和半截文本 -> worker_crashed + AuditEvent
    # 2) WT-CRASH-EMPTY：running，超 45s，无正文无步骤 -> worker_crashed + 占位文案 + AuditEvent
    # 3) WT-STOPPED：cancelling + cancel_requested=True，超 45s -> stopped（不写崩溃审计）
    # 4) WT-HEALTHY：running，心跳 20s 前（未超 45s）-> 绝不回收
    # 5) WT-RESERVED-EXP：reserved，reserved_until 已过期 -> failed
    async with factory() as session, session.begin():
        for tid in ("WT-CRASH", "WT-CRASH-EMPTY", "WT-STOPPED", "WT-HEALTHY"):
            session.add(
                WorkThread(
                    id=tid,
                    category="Copilot",
                    entity_type=None,
                    entity_id=None,
                    owner_staff_id="STAFF-CS-001",
                    assigned_role="CaseSpecialist",
                    title=f"测试会话 {tid}",
                    subtitle="孤儿回收测试",
                    status="chatting",
                    risk_level="neutral",
                    created_at=base_time - timedelta(seconds=90),
                    updated_at=base_time - timedelta(seconds=90),
                )
            )
            session.add(
                WorkThreadMessage(
                    id=f"WTM-U-{tid}",
                    thread_id=tid,
                    sender_type="user",
                    sender_name="林晓",
                    content="请核查考勤情况",
                    fact_card_json=None,
                    evidence_json=None,
                    action_confirm_json=None,
                    created_at=base_time - timedelta(seconds=80),
                )
            )

        session.add_all(
            [
                ActiveThreadRunRecord(
                    run_id="RUN-CRASH-1",
                    thread_id="WT-CRASH",
                    staff_id="STAFF-CS-001",
                    user_message_id="WTM-U-WT-CRASH",
                    worker_id="dead-worker-1",
                    status="running",
                    cancel_requested=False,
                    metadata_json=None,
                    heartbeat_at=base_time - timedelta(seconds=50),
                    reserved_until=None,
                    created_at=base_time - timedelta(seconds=80),
                    updated_at=base_time - timedelta(seconds=50),
                    finished_at=None,
                ),
                ActiveThreadRunRecord(
                    run_id="RUN-CRASH-EMPTY",
                    thread_id="WT-CRASH-EMPTY",
                    staff_id="STAFF-CS-001",
                    user_message_id="WTM-U-WT-CRASH-EMPTY",
                    worker_id="dead-worker-2",
                    status="running",
                    cancel_requested=False,
                    metadata_json=None,
                    heartbeat_at=base_time - timedelta(seconds=60),
                    reserved_until=None,
                    created_at=base_time - timedelta(seconds=80),
                    updated_at=base_time - timedelta(seconds=60),
                    finished_at=None,
                ),
                ActiveThreadRunRecord(
                    run_id="RUN-STOPPED-1",
                    thread_id="WT-STOPPED",
                    staff_id="STAFF-CS-001",
                    user_message_id="WTM-U-WT-STOPPED",
                    worker_id="dead-worker-3",
                    status="cancelling",
                    cancel_requested=True,
                    metadata_json=None,
                    heartbeat_at=base_time - timedelta(seconds=50),
                    reserved_until=None,
                    created_at=base_time - timedelta(seconds=80),
                    updated_at=base_time - timedelta(seconds=50),
                    finished_at=None,
                ),
                ActiveThreadRunRecord(
                    run_id="RUN-HEALTHY-1",
                    thread_id="WT-HEALTHY",
                    staff_id="STAFF-CS-001",
                    user_message_id="WTM-U-WT-HEALTHY",
                    worker_id="alive-worker-1",
                    status="running",
                    cancel_requested=False,
                    metadata_json=None,
                    heartbeat_at=base_time - timedelta(seconds=20),
                    reserved_until=None,
                    created_at=base_time - timedelta(seconds=60),
                    updated_at=base_time - timedelta(seconds=20),
                    finished_at=None,
                ),
                ActiveThreadRunRecord(
                    run_id="RUN-RESERVED-EXP",
                    thread_id="WT-RESERVED-EXP",
                    staff_id="STAFF-CS-001",
                    user_message_id=None,
                    worker_id="dead-worker-4",
                    status="reserved",
                    cancel_requested=False,
                    metadata_json=None,
                    heartbeat_at=base_time - timedelta(seconds=40),
                    reserved_until=base_time - timedelta(seconds=5),
                    created_at=base_time - timedelta(seconds=40),
                    updated_at=base_time - timedelta(seconds=40),
                    finished_at=None,
                ),
            ]
        )
        session.add_all(
            [
                RunStreamEventRecord(
                    run_id="RUN-CRASH-1",
                    seq=1,
                    thread_id="WT-CRASH",
                    event_type="progress",
                    payload_json={
                        "type": "progress",
                        "step_id": "s1",
                        "text": "正在检索张伟考勤台账",
                        "status": "done",
                        "kind": "tool",
                    },
                    created_at=base_time - timedelta(seconds=70),
                ),
                RunStreamEventRecord(
                    run_id="RUN-CRASH-1",
                    seq=2,
                    thread_id="WT-CRASH",
                    event_type="delta",
                    payload_json={
                        "type": "delta",
                        "text": "崩溃前已输出的脱敏回复（电话 13900001111）",
                    },
                    created_at=base_time - timedelta(seconds=55),
                ),
            ]
        )

    runtime_b = PostgresThreadRunRuntime(
        session_factory=factory,
        listen_database_url=db_url,
        worker_id="worker-sweeper-b",
        heartbeat_timeout_seconds=45.0,
        clock=clock,
    )
    scheduler = SingleLeaderPeriodicScheduler(
        database_url=db_url,
        lock_id=7_914_623_095,
        clock=clock,
        poll_interval_seconds=1.0,
    )
    scheduler.register(
        "orphan_run_sweep",
        interval_seconds=15.0,
        handler=runtime_b.reclaim_orphan_runs,
        run_immediately=True,
    )
    try:
        became_leader = await scheduler.run_once()
        assert became_leader is True
        # 重复执行一次验证完全幂等
        await runtime_b.reclaim_orphan_runs()
    finally:
        await scheduler.stop()

    async with factory() as session:
        leases = {
            r.run_id: r
            for r in (await session.execute(select(ActiveThreadRunRecord))).scalars().all()
        }
        assert leases["RUN-CRASH-1"].status == "worker_crashed"
        assert leases["RUN-CRASH-EMPTY"].status == "worker_crashed"
        assert leases["RUN-STOPPED-1"].status == "stopped"
        assert leases["RUN-HEALTHY-1"].status == "running"
        assert leases["RUN-RESERVED-EXP"].status == "failed"

        # 校验 WT-CRASH 固化半截回复、脱敏且含步骤
        crash_ai = (
            await session.execute(
                select(WorkThreadMessage).where(
                    WorkThreadMessage.thread_id == "WT-CRASH",
                    WorkThreadMessage.sender_type == "ai",
                )
            )
        ).scalars().all()
        assert len(crash_ai) == 1
        assert "崩溃前已输出的脱敏回复" in crash_ai[0].content
        assert "13900001111" not in crash_ai[0].content
        assert crash_ai[0].trace_json is not None
        assert crash_ai[0].trace_json["finish_reason"] == "worker_crashed"
        assert crash_ai[0].trace_json["steps"][0]["label"] == "正在检索张伟考勤台账"

        # 校验 WT-CRASH-EMPTY 柔和占位文案
        empty_ai = (
            await session.execute(
                select(WorkThreadMessage).where(
                    WorkThreadMessage.thread_id == "WT-CRASH-EMPTY",
                    WorkThreadMessage.sender_type == "ai",
                )
            )
        ).scalar_one()
        assert "中断" in empty_ai.content
        assert empty_ai.trace_json is not None
        assert empty_ai.trace_json["finish_reason"] == "worker_crashed"

        # 校验 WT-STOPPED 标 stopped
        stopped_ai = (
            await session.execute(
                select(WorkThreadMessage).where(
                    WorkThreadMessage.thread_id == "WT-STOPPED",
                    WorkThreadMessage.sender_type == "ai",
                )
            )
        ).scalar_one()
        assert stopped_ai.trace_json is not None
        assert stopped_ai.trace_json["finish_reason"] == "stopped"

        # 校验终态 done 事件已写入 run_stream_events
        crash_done = (
            await session.execute(
                select(RunStreamEventRecord).where(
                    RunStreamEventRecord.run_id == "RUN-CRASH-1",
                    RunStreamEventRecord.event_type == "done",
                )
            )
        ).scalar_one()
        assert crash_done.payload_json["finish_reason"] == "worker_crashed"
        assert crash_done.payload_json["interrupted"] is True

        # 校验仅 worker_crashed 写入不可变 AuditEventRecord（且幂等不重复）
        audits = (
            await session.execute(
                select(AuditEventRecord).where(AuditEventRecord.event_type == "run_worker_crashed")
            )
        ).scalars().all()
        assert len(audits) == 2
        audit_entity_ids = {a.entity_id for a in audits}
        assert audit_entity_ids == {"WT-CRASH", "WT-CRASH-EMPTY"}
        for a in audits:
            assert a.high_signal_tag == "worker_crashed"
            assert a.payload["finish_reason"] == "worker_crashed"
            assert "dead-worker" in a.payload["dead_worker_id"]


@pytest.mark.asyncio
async def test_all_and_worker_roles_register_orphan_run_sweep(
    t5_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """Slice 3e/3f：app_role='all' 与 --role=worker 均在单活周期调度器上注册 orphan_run_sweep。"""
    db_url, _factory = t5_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app_all = _make_worker_app(db_url, adapter, app_role="all")
    async with app_all.router.lifespan_context(app_all):
        scheduler = app_all.state.periodic_scheduler
        assert scheduler is not None
        assert "orphan_run_sweep" in scheduler.registered_task_names

    from wings.api.worker import run_worker_runtime

    registered_in_worker: list[str] = []
    stop_event = asyncio.Event()

    def _inspect_worker(
        _queue: Any,
        scheduler: SingleLeaderPeriodicScheduler,
        _cpu_pool: Any,
    ) -> None:
        registered_in_worker.extend(scheduler.registered_task_names)
        stop_event.set()

    settings = AppSettings(
        app_env="local",
        app_role="worker",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        use_fake_provider=True,
        allow_single_provider_degraded=True,
        frontend_dist_dir=None,
    )
    await run_worker_runtime(
        settings,
        stop_event=stop_event,
        configure_runtime=_inspect_worker,
        validate_gateway_on_startup=False,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
    )
    assert "orphan_run_sweep" in registered_in_worker


@pytest.mark.asyncio
async def test_request_stop_recovers_when_dead_host_refreshes_heartbeat_before_reclaim(
    t5_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """死宿主分支 _reclaim_dead_run 返回 None 时，仍需复核状态并补发 cancel_requested。"""
    _, factory = t5_db
    now = datetime.now(tz=UTC)
    stale_time = now - timedelta(seconds=120)
    run_id = "RUN-RACE-HEARTBEAT"
    thread_id = "WT-RACE-HEARTBEAT"

    async with factory() as session, session.begin():
        session.add(
            WorkThread(
                id=thread_id,
                category="Copilot",
                entity_type=None,
                entity_id=None,
                owner_staff_id="STAFF-CS-001",
                assigned_role=None,
                title="死宿主心跳竞态",
                subtitle="",
                status="chatting",
                risk_level="neutral",
                created_at=stale_time,
                updated_at=stale_time,
            )
        )
        session.add(
            ActiveThreadRunRecord(
                run_id=run_id,
                thread_id=thread_id,
                staff_id="STAFF-CS-001",
                user_message_id=None,
                worker_id="other-worker",
                status="running",
                cancel_requested=False,
                metadata_json=None,
                heartbeat_at=stale_time,
                reserved_until=None,
                created_at=stale_time,
                updated_at=stale_time,
                finished_at=None,
            )
        )

    runtime = PostgresThreadRunRuntime(
        session_factory=factory,
        listen_database_url="postgresql://unused",
        heartbeat_timeout_seconds=30.0,
        stop_wait_timeout_seconds=0.3,
    )

    async def _simulate_heartbeat_race(
        *,
        run_id: str,
        thread_id: str,
        force_stopped: bool = False,
        on_orphan_reclaimed: Any = None,
    ) -> None:
        del thread_id, force_stopped, on_orphan_reclaimed
        async with factory() as session, session.begin():
            row = await session.get(ActiveThreadRunRecord, run_id)
            assert row is not None
            row.heartbeat_at = datetime.now(tz=UTC)
        return None

    runtime._reclaim_dead_run = _simulate_heartbeat_race  # type: ignore[method-assign]
    stopped = await runtime.request_stop(
        thread_id=thread_id,
        staff_id="STAFF-CS-001",
        timeout_seconds=0.2,
    )
    assert stopped is True

    async with factory() as session:
        row = await session.get(ActiveThreadRunRecord, run_id)
        assert row is not None
        assert row.cancel_requested is True
        assert row.status == "cancelling"


@pytest.mark.asyncio
async def test_repeated_concurrent_stop_keeps_finalize_and_cleanup_intact(
    t5_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """连续两次并发 request_stop 不得打断 shield 收尾，_finish_local_handle 必须执行。"""
    _, factory = t5_db
    now = datetime.now(tz=UTC)
    thread_id = "WT-DOUBLE-STOP"
    async with factory() as session, session.begin():
        session.add(
            WorkThread(
                id=thread_id,
                category="Copilot",
                entity_type=None,
                entity_id=None,
                owner_staff_id="STAFF-CS-001",
                assigned_role=None,
                title="连续停止防打断",
                subtitle="",
                status="chatting",
                risk_level="neutral",
                created_at=now,
                updated_at=now,
            )
        )

    runtime = PostgresThreadRunRuntime(
        session_factory=factory,
        listen_database_url="postgresql://unused",
        stop_wait_timeout_seconds=3.0,
    )
    started = asyncio.Event()

    async def _cancellable_run(_handle: Any) -> None:
        started.set()
        await asyncio.sleep(10.0)

    handle, sub = await runtime.start_run(
        thread_id=thread_id,
        staff_id="STAFF-CS-001",
        user_message_id="MSG-1",
        coro_factory=_cancellable_run,
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)

    r1, r2 = await asyncio.gather(
        runtime.request_stop(thread_id=thread_id, staff_id="STAFF-CS-001"),
        runtime.request_stop(thread_id=thread_id, staff_id="STAFF-CS-001"),
    )
    assert r1 is True and r2 is True
    assert handle.finished is True
    assert handle.completed_event.is_set() is True
    await sub.close()

    async with factory() as session:
        row = await session.get(ActiveThreadRunRecord, handle.run_id)
        assert row is not None
        assert row.status == "stopped"

