"""Spec 1A-T3（#60）双 Worker SSE 断点续传与跨进程显式停止真实 PostgreSQL 集成测试。"""

from __future__ import annotations

import asyncio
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
from wings.model_gateway import ProviderName
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.workspace.models import (
    ActiveThreadRunRecord,
    RunStreamEventRecord,
    StaffThreadState,
    WorkThread,
    WorkThreadMessage,
)
from wings.platform.workspace.run_runtime import (
    RunStreamEnvelope,
    extract_progress_from_events,
    parse_sse_event_id,
    resolve_run_stream_after_seq,
)

DEFAULT_T3_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1a_t3"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _resolve_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_T3_DB_URL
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


def _make_worker_app(
    db_url: str,
    adapter: GatedFakeAdapter,
    *,
    run_heartbeat_timeout_seconds: float = 45.0,
    run_stream_events_retention_hours: float = 24.0,
    run_stop_wait_timeout_seconds: float = 10.0,
    listen_poll_interval_seconds: float = 0.2,
) -> FastAPI:
    settings = AppSettings(
        app_env="local",
        app_workers=2,
        database_url=db_url,
        config_dir=CONFIG_DIR,
        use_fake_provider=True,
        allow_single_provider_degraded=True,
        run_delta_flush_interval_ms=30,
        run_delta_flush_min_chars=4,
        run_heartbeat_timeout_seconds=run_heartbeat_timeout_seconds,
        run_stream_events_retention_hours=run_stream_events_retention_hours,
        run_stop_wait_timeout_seconds=run_stop_wait_timeout_seconds,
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
    query_string: str = "",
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
        "query_string": query_string.encode("utf-8"),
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
async def t3_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def _clean() -> None:
        async with factory() as session, session.begin():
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


def test_parse_sse_event_id_and_cursor_priority() -> None:
    """校验 Last-Event-ID 解析、优先级高于 ?after_seq= 以及跨 run_id / 异常格式兜底。"""
    assert parse_sse_event_id("RUN-abc123:7") == ("RUN-abc123", 7)
    assert parse_sse_event_id("  RUN-abc123:0  ") == ("RUN-abc123", 0)
    assert parse_sse_event_id("12") == (None, 12)
    assert parse_sse_event_id("") is None
    assert parse_sse_event_id(None) is None
    assert parse_sse_event_id("malformed:notanint") is None
    assert parse_sse_event_id(":5") is None
    assert parse_sse_event_id("RUN-abc:-3") is None

    # Last-Event-ID 优先于 ?after_seq=
    assert (
        resolve_run_stream_after_seq(
            target_run_id="RUN-1",
            last_event_id="RUN-1:8",
            after_seq_param=2,
        )
        == 8
    )
    # 跨 run_id 游标不可跳过新运行事件，归零全量回放
    assert (
        resolve_run_stream_after_seq(
            target_run_id="RUN-2",
            last_event_id="RUN-1:8",
            after_seq_param=3,
        )
        == 0
    )
    # Last-Event-ID 格式异常时回退 ?after_seq=
    assert (
        resolve_run_stream_after_seq(
            target_run_id="RUN-1",
            last_event_id="garbage",
            after_seq_param=4,
        )
        == 4
    )
    # 两者均缺失时从 0 全量回放
    assert (
        resolve_run_stream_after_seq(
            target_run_id="RUN-1",
            last_event_id=None,
            after_seq_param=None,
        )
        == 0
    )


def test_extract_progress_from_events_redacts_pii_and_builds_trace() -> None:
    """从持久化事件提取脱敏半截文本与轨迹步骤，供死宿主停止回收及 T5 复用。"""
    now = datetime.now(tz=UTC)
    envelopes = [
        RunStreamEnvelope(
            run_id="RUN-X",
            seq=1,
            event_type="progress",
            payload={
                "type": "progress",
                "step_id": "s1",
                "text": "正在核查张三13812345678的班次",
                "status": "running",
                "kind": "tool",
            },
        ),
        RunStreamEnvelope(
            run_id="RUN-X",
            seq=2,
            event_type="delta",
            payload={"type": "delta", "text": "您好，张三的电话13812345678"},
        ),
        RunStreamEnvelope(
            run_id="RUN-X",
            seq=3,
            event_type="delta",
            payload={"type": "delta", "text": "已核查班次记录。"},
        ),
    ]
    partial_text, trace_json = extract_progress_from_events(
        envelopes,
        started_at=now - timedelta(seconds=2),
        finished_at=now,
        finish_reason="stopped",
        known_names=("张三",),
    )
    assert "13812345678" not in partial_text
    assert "张三" not in partial_text
    assert "已核查班次记录。" in partial_text
    assert trace_json is not None
    assert trace_json["finish_reason"] == "stopped"
    assert trace_json["steps"]
    assert "13812345678" not in json.dumps(trace_json, ensure_ascii=False)


async def test_cross_worker_last_event_id_resume_zero_duplication_and_terminal_done(
    t3_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """双 Worker 真实 PG 验证 Last-Event-ID / after_seq 零重零漏续传与保留期终态 done 直返。"""
    db_url, _ = t3_db
    adapter_a = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    adapter_b = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app_a = _make_worker_app(db_url, adapter_a)
    app_b = _make_worker_app(db_url, adapter_b)

    async with (
        app_a.router.lifespan_context(app_a),
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a), base_url="http://worker-a"
        ) as client_a,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://worker-b"
        ) as client_b,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://worker-b"
        ) as client_other,
    ):
        cookie_a = await _login(
            client_a, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
        )
        cookie_b = await _login(
            client_b, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
        )
        await _login(client_other, account="chen.mo@wings-hr.cn", password="wings-risk-123")

        created = await client_a.post(
            "/api/v1/workspace/threads", json={"title": "跨 Worker 断点续传测试"}
        )
        tid = str(created.json()["id"])

        paused, release = adapter_a.create_thread_gate(tid)
        q_a, st_a, task_a, disc_a, _eof_a = await _open_raw_sse(
            app_a,
            method="POST",
            path=f"/api/v1/workspace/copilot/{tid}/messages/stream",
            cookie_header=cookie_a,
            body={"content": "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"},
        )
        assert await asyncio.wait_for(st_a, timeout=5.0) == 200

        # 收集前半段帧并记录所有 id: 游标
        seen_part1: list[tuple[str, dict[str, Any]]] = []
        for _ in range(30):
            eid, evt = await asyncio.wait_for(q_a.get(), timeout=5.0)
            assert eid is not None and ":" in eid
            seen_part1.append((eid, evt))
            if evt.get("type") == "delta":
                break
        await asyncio.wait_for(paused.wait(), timeout=5.0)

        # 主动断开 Worker A 直连流
        disc_a.set()
        await asyncio.wait_for(task_a, timeout=5.0)

        last_id = seen_part1[-1][0]
        run_id, last_seq_str = last_id.rsplit(":", 1)
        last_seq = int(last_seq_str)

        # 非发起人尝试订阅活跃运行 -> 403
        forbidden_active = await client_other.get(
            f"/api/v1/workspace/threads/{tid}/run/stream"
        )
        assert forbidden_active.status_code == 403

        # 1) 在 Worker B 携带 Last-Event-ID 续流，必须零重复且从 last_seq + 1 开始
        q_b, st_b, task_b, disc_b, eof_b = await _open_raw_sse(
            app_b,
            method="GET",
            path=f"/api/v1/workspace/threads/{tid}/run/stream",
            cookie_header=cookie_b,
            headers={"Last-Event-ID": last_id},
            # 刻意传入更小的 after_seq 验证 Last-Event-ID 优先
            query_string="after_seq=0",
        )
        assert await asyncio.wait_for(st_b, timeout=5.0) == 200

        # 放行完成剩余生成
        release.set()
        seen_part2: list[tuple[str, dict[str, Any]]] = []
        while True:
            eid, evt = await asyncio.wait_for(q_b.get(), timeout=5.0)
            assert eid is not None
            seen_part2.append((eid, evt))
            if evt.get("type") == "done":
                break
        await asyncio.wait_for(eof_b.wait(), timeout=5.0)
        disc_b.set()
        await asyncio.wait_for(task_b, timeout=5.0)

        seqs_1 = [int(eid.rsplit(":", 1)[1]) for eid, _ in seen_part1]
        seqs_2 = [int(eid.rsplit(":", 1)[1]) for eid, _ in seen_part2]
        assert seqs_2[0] > last_seq
        assert set(seqs_1).isdisjoint(set(seqs_2))
        assert seqs_1 + seqs_2 == list(range(1, seqs_2[-1] + 1))

        done_id = seen_part2[-1][0]
        done_seq = int(done_id.rsplit(":", 1)[1])

        # 2) 运行刚结束（保留期内）：未带游标直接返回终态 done 帧而非 404
        q_term, st_term, task_term, disc_term, eof_term = await _open_raw_sse(
            app_b,
            method="GET",
            path=f"/api/v1/workspace/threads/{tid}/run/stream",
            cookie_header=cookie_b,
        )
        assert await asyncio.wait_for(st_term, timeout=5.0) == 200
        await asyncio.wait_for(eof_term.wait(), timeout=5.0)
        term_events: list[tuple[str | None, dict[str, Any]]] = []
        while not q_term.empty():
            term_events.append(q_term.get_nowait())
        disc_term.set()
        await asyncio.wait_for(task_term, timeout=5.0)
        assert len(term_events) == 1
        assert term_events[0][0] == done_id
        assert term_events[0][1]["type"] == "done"

        # 3) 刚结束运行携带已收完的 Last-Event-ID -> 200 空流零重复
        q_dup, st_dup, task_dup, disc_dup, eof_dup = await _open_raw_sse(
            app_b,
            method="GET",
            path=f"/api/v1/workspace/threads/{tid}/run/stream",
            cookie_header=cookie_b,
            headers={"Last-Event-ID": done_id},
        )
        assert await asyncio.wait_for(st_dup, timeout=5.0) == 200
        await asyncio.wait_for(eof_dup.wait(), timeout=5.0)
        assert q_dup.empty()
        disc_dup.set()
        await asyncio.wait_for(task_dup, timeout=5.0)

        # 4) 刚结束运行使用 ?after_seq=last_seq 增量补齐
        q_q, st_q, task_q, disc_q, eof_q = await _open_raw_sse(
            app_b,
            method="GET",
            path=f"/api/v1/workspace/threads/{tid}/run/stream",
            cookie_header=cookie_b,
            query_string=f"after_seq={done_seq - 1}",
        )
        assert await asyncio.wait_for(st_q, timeout=5.0) == 200
        await asyncio.wait_for(eof_q.wait(), timeout=5.0)
        q_events = [q_q.get_nowait() for _ in range(q_q.qsize())]
        disc_q.set()
        await asyncio.wait_for(task_q, timeout=5.0)
        assert [eid for eid, _ in q_events] == [done_id]

        # 4b) 刚结束运行显式传入 ?after_seq=0（区别于未带游标）：从 seq=1 全量增量返回至 done
        q_zero, st_zero, task_zero, disc_zero, eof_zero = await _open_raw_sse(
            app_b,
            method="GET",
            path=f"/api/v1/workspace/threads/{tid}/run/stream",
            cookie_header=cookie_b,
            query_string="after_seq=0",
        )
        assert await asyncio.wait_for(st_zero, timeout=5.0) == 200
        await asyncio.wait_for(eof_zero.wait(), timeout=5.0)
        zero_events = [q_zero.get_nowait() for _ in range(q_zero.qsize())]
        disc_zero.set()
        await asyncio.wait_for(task_zero, timeout=5.0)
        zero_seqs = [int(eid.rsplit(":", 1)[1]) for eid, _ in zero_events if eid is not None]
        assert zero_seqs == list(range(1, done_seq + 1))
        assert zero_events[-1][0] == done_id
        assert zero_events[-1][1]["type"] == "done"

        # 5) 刚结束运行携带旧 run_id 的 Last-Event-ID -> 忽略旧游标并返回终态 done
        q_old, st_old, task_old, disc_old, eof_old = await _open_raw_sse(
            app_b,
            method="GET",
            path=f"/api/v1/workspace/threads/{tid}/run/stream",
            cookie_header=cookie_b,
            headers={"Last-Event-ID": f"RUN-OLD-{run_id}:999"},
        )
        assert await asyncio.wait_for(st_old, timeout=5.0) == 200
        await asyncio.wait_for(eof_old.wait(), timeout=5.0)
        old_events = [q_old.get_nowait() for _ in range(q_old.qsize())]
        disc_old.set()
        await asyncio.wait_for(task_old, timeout=5.0)
        assert len(old_events) == 1 and old_events[0][0] == done_id

        # 6) 非发起人订阅保留期内终态运行 -> 403
        forbidden_term = await client_other.get(
            f"/api/v1/workspace/threads/{tid}/run/stream"
        )
        assert forbidden_term.status_code == 403

        # 7) 无任何运行记录的会话 -> 404
        empty_thread = await client_a.post(
            "/api/v1/workspace/threads", json={"title": "从未运行的空会话"}
        )
        empty_tid = str(empty_thread.json()["id"])
        not_found = await client_a.get(f"/api/v1/workspace/threads/{empty_tid}/run/stream")
        assert not_found.status_code == 404


async def test_stop_reclaims_dead_host_run_atomically_from_events(
    t3_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """宿主心跳超时（> 45s）判定死亡时，POST /run/stop 原子认领租约并固化脱敏进度为 stopped。"""
    db_url, session_factory = t3_db
    adapter_b = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app_b = _make_worker_app(db_url, adapter_b, run_heartbeat_timeout_seconds=45.0)
    now = datetime.now(tz=UTC)
    dead_run_id = f"RUN-DEAD-{uuid.uuid4().hex[:8]}"
    user_msg_id = f"WTM-U-{uuid.uuid4().hex[:8]}"

    async with (
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://worker-b"
        ) as client_b,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://worker-b"
        ) as client_other,
    ):
        await _login(client_b, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        await _login(client_other, account="chen.mo@wings-hr.cn", password="wings-risk-123")
        created = await client_b.post(
            "/api/v1/workspace/threads", json={"title": "死宿主停止回收测试"}
        )
        tid = str(created.json()["id"])

        async with session_factory() as session, session.begin():
            session.add(
                WorkThreadMessage(
                    id=user_msg_id,
                    thread_id=tid,
                    sender_type="user",
                    sender_name="林晓",
                    content="帮我核查考勤异常",
                    fact_card_json=None,
                    evidence_json=None,
                    action_confirm_json=None,
                    created_at=now - timedelta(seconds=60),
                )
            )
            session.add(
                ActiveThreadRunRecord(
                    run_id=dead_run_id,
                    thread_id=tid,
                    staff_id="STAFF-CS-001",
                    user_message_id=user_msg_id,
                    worker_id="dead-worker-a:999:abc",
                    status="running",
                    cancel_requested=False,
                    metadata_json={"known_names": ["李四"]},
                    heartbeat_at=now - timedelta(seconds=50),
                    reserved_until=None,
                    created_at=now - timedelta(seconds=60),
                    updated_at=now - timedelta(seconds=50),
                    finished_at=None,
                )
            )
            session.add_all(
                [
                    RunStreamEventRecord(
                        run_id=dead_run_id,
                        seq=1,
                        thread_id=tid,
                        event_type="progress",
                        payload_json={
                            "type": "progress",
                            "step_id": "p1",
                            "text": "正在核查考勤与扣款记录",
                            "status": "running",
                            "kind": "tool",
                        },
                        created_at=now - timedelta(seconds=58),
                    ),
                    RunStreamEventRecord(
                        run_id=dead_run_id,
                        seq=2,
                        thread_id=tid,
                        event_type="delta",
                        payload_json={
                            "type": "delta",
                            "text": "李四13812345678的排班核查已进行一半。",
                        },
                        created_at=now - timedelta(seconds=55),
                    ),
                ]
            )

        # 非发起人尝试停止 -> 403
        forbidden = await client_other.post(f"/api/v1/workspace/threads/{tid}/run/stop")
        assert forbidden.status_code == 403

        # 并发两次 stop 只能固化一条 stopped AI 消息
        r1, r2 = await asyncio.gather(
            client_b.post(f"/api/v1/workspace/threads/{tid}/run/stop"),
            client_b.post(f"/api/v1/workspace/threads/{tid}/run/stop"),
        )
        assert r1.status_code == 200 and r2.status_code == 200
        detail = r1.json()
        assert detail["is_running"] is False
        assert detail["run_status"] == "idle"

        ai_msgs = [m for m in detail["messages"] if m["sender"] == "ai"]
        assert len(ai_msgs) == 1
        assert "13812345678" not in ai_msgs[0]["text"]
        assert "李四" not in ai_msgs[0]["text"]
        assert "排班核查已进行一半" in ai_msgs[0]["text"]
        assert ai_msgs[0]["trace"]["finish_reason"] == "stopped"

        # 保留期内再次 GET /run/stream 应直接返回刚固化出的终态 done 帧
        cookie_b = "; ".join(f"{k}={v}" for k, v in client_b.cookies.items())
        q_t, st_t, task_t, disc_t, eof_t = await _open_raw_sse(
            app_b,
            method="GET",
            path=f"/api/v1/workspace/threads/{tid}/run/stream",
            cookie_header=cookie_b,
        )
        assert await asyncio.wait_for(st_t, timeout=5.0) == 200
        await asyncio.wait_for(eof_t.wait(), timeout=5.0)
        evs = [q_t.get_nowait() for _ in range(q_t.qsize())]
        disc_t.set()
        await asyncio.wait_for(task_t, timeout=5.0)
        assert len(evs) == 1
        assert evs[0][0] == f"{dead_run_id}:3"
        assert evs[0][1]["type"] == "done"
        assert evs[0][1]["stopped"] is True
        assert evs[0][1]["finish_reason"] == "stopped"

    async with session_factory() as session:
        lease = (
            await session.execute(
                select(ActiveThreadRunRecord).where(ActiveThreadRunRecord.run_id == dead_run_id)
            )
        ).scalar_one()
        assert lease.status == "stopped"
        assert lease.cancel_requested is True
        assert lease.finished_at is not None


async def test_stop_live_host_timeout_returns_stopping_without_504(
    t3_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """宿主存活但超等待窗口仍未收尾时，POST /run/stop 返回 200 + run_status='stopping'。"""
    db_url, session_factory = t3_db
    adapter_b = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app_b = _make_worker_app(
        db_url,
        adapter_b,
        run_heartbeat_timeout_seconds=45.0,
        run_stop_wait_timeout_seconds=0.3,
    )
    now = datetime.now(tz=UTC)
    slow_run_id = f"RUN-SLOW-{uuid.uuid4().hex[:8]}"

    async with (
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://worker-b"
        ) as client_b,
    ):
        await _login(client_b, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        created = await client_b.post(
            "/api/v1/workspace/threads", json={"title": "存活宿主慢收尾测试"}
        )
        tid = str(created.json()["id"])

        # 模拟另一存活 Worker（心跳在 2s 前刚续期）正在执行但暂未收尾
        async with session_factory() as session, session.begin():
            session.add(
                ActiveThreadRunRecord(
                    run_id=slow_run_id,
                    thread_id=tid,
                    staff_id="STAFF-CS-001",
                    user_message_id=None,
                    worker_id="live-remote-worker:123:xyz",
                    status="running",
                    cancel_requested=False,
                    metadata_json=None,
                    heartbeat_at=now - timedelta(seconds=2),
                    reserved_until=None,
                    created_at=now - timedelta(seconds=5),
                    updated_at=now - timedelta(seconds=2),
                    finished_at=None,
                )
            )

        stop_resp = await client_b.post(f"/api/v1/workspace/threads/{tid}/run/stop")
        assert stop_resp.status_code == 200
        detail = stop_resp.json()
        assert detail["is_running"] is True
        assert detail["run_status"] == "stopping"

        # 列表和详情查询均准确反映 run_status="stopping" 且保持 is_running=True
        list_resp = await client_b.get("/api/v1/workspace/threads")
        summary = next(r for r in list_resp.json()["recent"] if r["id"] == tid)
        assert summary["is_running"] is True
        assert summary["run_status"] == "stopping"

        detail_resp = await client_b.get(f"/api/v1/workspace/threads/{tid}")
        assert detail_resp.json()["is_running"] is True
        assert detail_resp.json()["run_status"] == "stopping"

        # 模拟宿主完成收尾
        async with session_factory() as session, session.begin():
            row = (
                await session.execute(
                    select(ActiveThreadRunRecord).where(
                        ActiveThreadRunRecord.run_id == slow_run_id
                    )
                )
            ).scalar_one()
            assert row.cancel_requested is True
            assert row.status == "cancelling"
            row.status = "stopped"
            row.finished_at = datetime.now(tz=UTC)

        settled = (await client_b.get(f"/api/v1/workspace/threads/{tid}")).json()
        assert settled["is_running"] is False
        assert settled["run_status"] == "idle"
