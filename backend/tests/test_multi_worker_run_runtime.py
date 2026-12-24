"""Spec 1A-T2 双实例（模拟多 Worker）共享真实 PostgreSQL 集成测试（#59 / ADR-0016）。"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

# 复用相邻集成测试模块封装好的登录与原始 SSE 驱动辅助函数
from test_workspace_parallel_runs import (
    GatedFakeAdapter,
    _login,  # pyright: ignore[reportPrivateUsage]
    _open_raw_sse,  # pyright: ignore[reportPrivateUsage]
)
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
from wings.model_gateway import ProviderName
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.agent_runtime.checkpointer import to_libpq_dsn
from wings.platform.workspace import (
    RUN_EVENTS_NOTIFY_CHANNEL,
    ActiveThreadRunRecord,
    PostgresThreadRunRuntime,
    RunStreamEventRecord,
    StaffThreadState,
    WorkThread,
    WorkThreadMessage,
)
from wings.platform.workspace.run_runtime import LISTEN_BACKOFF_SCHEDULE_SECONDS

DEFAULT_TEST_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1a_t2"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _resolve_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_TEST_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")


def _make_worker_app(
    db_url: str,
    adapter: GatedFakeAdapter,
    *,
    max_concurrent_runs_per_staff: int = 3,
    max_active_sse_per_worker: int = 64,
    listen_poll_interval_seconds: float = 0.5,
) -> Any:
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
        db_pool_size=2,
        db_max_overflow=2,
        checkpointer_pool_max_size=2,
        max_concurrent_runs_per_staff=max_concurrent_runs_per_staff,
        max_active_sse_per_worker=max_active_sse_per_worker,
        listen_poll_interval_seconds=listen_poll_interval_seconds,
    )
    return create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        validate_gateway_on_startup=False,
    )


async def _open_raw_sse_with_ids(
    app: Any,
    *,
    method: str,
    path: str,
    cookie_header: str,
    body: dict[str, Any] | None = None,
) -> tuple[asyncio.Queue[tuple[str | None, dict[str, Any]]], asyncio.Task[None], asyncio.Event]:
    """驱动 ASGI 协议栈并同时保留每帧的标准 SSE `id:` 游标与 JSON 事件体。"""
    chunks: asyncio.Queue[tuple[str | None, dict[str, Any]]] = asyncio.Queue()
    disconnected = asyncio.Event()
    body_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    request_sent = False
    status_holder: dict[str, int] = {}
    headers_done = asyncio.Event()

    async def receive() -> dict[str, Any]:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {"type": "http.request", "body": body_bytes, "more_body": False}
        await disconnected.wait()
        return {"type": "http.disconnect"}

    raw_buffer = ""

    def _emit_frame(frame: str) -> None:
        event_id: str | None = None
        data_evt: dict[str, Any] | None = None
        for line in frame.split("\n"):
            stripped = line.strip()
            if not stripped or stripped.startswith(":"):
                continue
            if stripped.startswith("id:"):
                event_id = stripped[3:].strip()
            elif stripped.startswith("data:"):
                data_evt = json.loads(stripped[5:].strip())
        if data_evt is not None:
            chunks.put_nowait((event_id, data_evt))

    async def send(message: dict[str, Any]) -> None:
        nonlocal raw_buffer
        if message["type"] == "http.response.start":
            status_holder["code"] = int(message["status"])
            headers_done.set()
            return
        if message["type"] == "http.response.body":
            chunk_text = message.get("body", b"").decode("utf-8")
            if chunk_text:
                raw_buffer += chunk_text
                while "\n\n" in raw_buffer.replace("\r\n", "\n"):
                    normalized = raw_buffer.replace("\r\n", "\n")
                    frame, rest = normalized.split("\n\n", 1)
                    raw_buffer = rest
                    _emit_frame(frame)
            if not message.get("more_body", False):
                if raw_buffer.strip():
                    _emit_frame(raw_buffer)
                    raw_buffer = ""
                chunks.put_nowait(
                    (None, {"__eof__": True, "__status__": status_holder.get("code", 0)})
                )

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [
            (b"host", b"test"),
            (b"cookie", cookie_header.encode("latin-1")),
            (b"content-type", b"application/json"),
            (b"accept", b"text/event-stream"),
        ],
    }

    task = asyncio.create_task(app(scope, receive, send))
    await asyncio.wait_for(headers_done.wait(), timeout=5.0)
    assert status_holder.get("code") == 200, f"Unexpected SSE HTTP status: {status_holder}"
    return chunks, task, disconnected


@pytest_asyncio.fixture
async def mw_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(RunStreamEventRecord))
            await session.execute(delete(ActiveThreadRunRecord))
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


async def test_cross_worker_mutex_staff_limit_is_running_and_fanout(
    mw_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """双实例验证跨 Worker 互斥、限额、全局 is_running、脱敏微批与门铃扇出。"""
    db_url, session_factory = mw_db
    adapter_a = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    adapter_b = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app_a = _make_worker_app(db_url, adapter_a)
    app_b = _make_worker_app(db_url, adapter_b)

    # 独立旁听 LISTEN 验证 pg_notify 门铃载荷 < 100B 且仅含 {run_id, seq}
    received_notifies: list[str] = []
    listener_ready = asyncio.Event()
    listener_stop = asyncio.Event()

    async def _tap_notify() -> None:
        async with await psycopg.AsyncConnection.connect(
            to_libpq_dsn(db_url), autocommit=True
        ) as conn:
            await conn.execute(f"LISTEN {RUN_EVENTS_NOTIFY_CHANNEL}")
            listener_ready.set()
            async for notify in conn.notifies(timeout=30.0, stop_after=50):
                received_notifies.append(notify.payload)
                if listener_stop.is_set():
                    break

    async with app_a.router.lifespan_context(app_a), app_b.router.lifespan_context(app_b):
        tap_task = asyncio.create_task(_tap_notify())
        await asyncio.wait_for(listener_ready.wait(), timeout=5.0)

        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_a),
                base_url="http://worker-a",
            ) as client_a, httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app_b),
                base_url="http://worker-b",
            ) as client_b:
                # 两 Worker /readyz 均就绪且 event_bus 处于 listen 模式
                ra = await client_a.get("/readyz")
                rb = await client_b.get("/readyz")
                assert ra.status_code == 200
                assert rb.status_code == 200
                assert ra.json()["checks"]["event_bus"]["ok"] is True
                assert "listen connected" in ra.json()["checks"]["event_bus"]["detail"]
                assert "listen connected" in rb.json()["checks"]["event_bus"]["detail"]

                cookie_a = await _login(
                    client_a, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
                )
                cookie_b = await _login(
                    client_b, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
                )

                # 创建 4 个会话
                tids: list[str] = []
                for idx in range(4):
                    resp = await client_a.post(
                        "/api/v1/workspace/threads",
                        json={"title": f"跨 Worker 测试 {idx}"},
                    )
                    assert resp.status_code == 201
                    tids.append(str(resp.json()["id"]))

                # 1) 在 Worker A 启动第 1 个带 PII 的长任务
                paused_0, release_0 = adapter_a.create_thread_gate(tids[0])
                q_a, task_a, disc_a = await _open_raw_sse(
                    app_a,
                    method="POST",
                    path=f"/api/v1/workspace/copilot/{tids[0]}/messages/stream",
                    cookie_header=cookie_a,
                    body={
                        "content": (
                            "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元，"
                            "联系13812345678"
                        )
                    },
                )
                await asyncio.wait_for(paused_0.wait(), timeout=5.0)
                seen_delta_a = False
                for _ in range(30):
                    evt = await asyncio.wait_for(q_a.get(), timeout=5.0)
                    if evt.get("type") == "delta":
                        seen_delta_a = True
                        break
                assert seen_delta_a

                # 2) Worker B 上查列表与详情 -> 全局聚合 is_running=True
                detail_b = (await client_b.get(f"/api/v1/workspace/threads/{tids[0]}")).json()
                assert detail_b["is_running"] is True
                list_b = (await client_b.get("/api/v1/workspace/threads")).json()
                summary_b = next(row for row in list_b["recent"] if row["id"] == tids[0])
                assert summary_b["is_running"] is True

                # 3) Worker B 尝试重复启动同一会话 -> 409 互斥冲突
                conflict_resp = await client_b.post(
                    f"/api/v1/workspace/copilot/{tids[0]}/messages/stream",
                    json={"content": "跨 Worker 重复启动"},
                )
                assert conflict_resp.status_code == 409

                # 4) Worker B 通过 GET /run/stream 跨进程订阅实时扇出（含标准 id: 游标）
                sub_b_q, sub_b_task, sub_b_disc = await _open_raw_sse_with_ids(
                    app_b,
                    method="GET",
                    path=f"/api/v1/workspace/threads/{tids[0]}/run/stream",
                    cookie_header=cookie_b,
                )
                replayed_progress = 0
                replayed_delta = ""
                seen_ids: list[str] = []
                for _ in range(25):
                    eid, evt = await asyncio.wait_for(sub_b_q.get(), timeout=5.0)
                    if eid is not None:
                        seen_ids.append(eid)
                    if evt.get("type") == "progress":
                        replayed_progress += 1
                    elif evt.get("type") == "delta":
                        replayed_delta += str(evt.get("text") or "")
                        break
                assert replayed_progress >= 1
                assert replayed_delta
                assert "13812345678" not in replayed_delta
                assert seen_ids and ":" in seen_ids[0]

                # 5) 占满 3 槽位后，第 4 个请求在任意 Worker 均返回 429
                p1, r1 = adapter_a.create_thread_gate(tids[1])
                _q1, t1, d1 = await _open_raw_sse(
                    app_a,
                    method="POST",
                    path=f"/api/v1/workspace/copilot/{tids[1]}/messages/stream",
                    cookie_header=cookie_a,
                    body={"content": "第二个并行任务（Worker A）"},
                )
                p2, r2 = adapter_b.create_thread_gate(tids[2])
                _q2, t2, d2 = await _open_raw_sse(
                    app_b,
                    method="POST",
                    path=f"/api/v1/workspace/copilot/{tids[2]}/messages/stream",
                    cookie_header=cookie_b,
                    body={"content": "第三个并行任务（Worker B）"},
                )
                await asyncio.wait_for(asyncio.gather(p1.wait(), p2.wait()), timeout=5.0)

                over_limit = await client_b.post(
                    f"/api/v1/workspace/copilot/{tids[3]}/messages/stream",
                    json={"content": "第四个超限并行任务"},
                )
                assert over_limit.status_code == 429

                # 6) 放行 tids[0]，Worker B 订阅流实时收到后续 delta 与 done
                release_0.set()
                done_b: dict[str, Any] | None = None
                for _ in range(80):
                    _eid, evt = await asyncio.wait_for(sub_b_q.get(), timeout=5.0)
                    if evt.get("type") == "done":
                        done_b = evt
                        break
                assert done_b is not None
                assert done_b["thread"]["id"] == tids[0]
                assert done_b["thread"]["is_running"] is False

                # 7) 跨 Worker 显式停止 tids[1]（宿主在 Worker A，停止请求发往 Worker B）
                stop_b = await client_b.post(f"/api/v1/workspace/threads/{tids[1]}/run/stop")
                assert stop_b.status_code == 200
                stopped_detail = stop_b.json()
                assert stopped_detail["is_running"] is False
                ai_stopped = [m for m in stopped_detail["messages"] if m["sender"] == "ai"]
                assert len(ai_stopped) == 1
                assert ai_stopped[0]["trace"]["finish_reason"] == "stopped"

                # 清理 tids[2]
                r2.set()
                r1.set()
                for d in (disc_a, sub_b_disc, d1, d2):
                    d.set()
                await asyncio.gather(task_a, sub_b_task, t1, t2, return_exceptions=True)

            # 8) 校验 run_stream_events 中零原始 PII 泄漏
            async with session_factory() as session:
                events = (
                    (await session.execute(select(RunStreamEventRecord))).scalars().all()
                )
                assert len(events) > 0
                raw_payloads = json.dumps(
                    [e.payload_json for e in events], ensure_ascii=False
                )
                assert "13812345678" not in raw_payloads
                # 确认至少存在一次 pg_notify 门铃且全部载荷 < 100B、仅含 run_id 与 seq
                assert len(received_notifies) > 0
                for raw in received_notifies:
                    assert len(raw.encode("utf-8")) < 100
                    parsed = json.loads(raw)
                    assert set(parsed.keys()) == {"run_id", "seq"}
        finally:
            listener_stop.set()
            tap_task.cancel()
            await asyncio.gather(tap_task, return_exceptions=True)


async def test_expired_reserved_slot_reclaimed_across_workers(
    mw_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """超过 30s 的 reserved 预占行在跨 Worker 新请求抢占槽位时被自动清理释放。"""
    db_url, session_factory = mw_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app_b = _make_worker_app(db_url, adapter)
    now = datetime.now(tz=UTC)

    async with (
        app_b.router.lifespan_context(app_b),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b),
            base_url="http://worker-b",
        ) as client,
    ):
        cookie = await _login(
            client, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
        )
        create_resp = await client.post(
            "/api/v1/workspace/threads", json={"title": "过期预占测试"}
        )
        thread_id = str(create_resp.json()["id"])

        # 模拟另一已崩溃 Worker 留下的超过 30s 的 reserved 槽位
        async with session_factory() as session, session.begin():
            session.add(
                ActiveThreadRunRecord(
                    run_id="RUN-EXPIRED-001",
                    thread_id=thread_id,
                    staff_id="STAFF-CS-001",
                    user_message_id=None,
                    worker_id="dead-worker-a",
                    status="reserved",
                    cancel_requested=False,
                    metadata_json=None,
                    heartbeat_at=now - timedelta(seconds=35),
                    reserved_until=now - timedelta(seconds=5),
                    created_at=now - timedelta(seconds=35),
                    updated_at=now - timedelta(seconds=35),
                    finished_at=None,
                )
            )

        paused, release = adapter.create_thread_gate(thread_id)
        _q, req_task, disc = await _open_raw_sse(
            app_b,
            method="POST",
            path=f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            cookie_header=cookie,
            body={"content": "过期预占清理后重新发起"},
        )
        await asyncio.wait_for(paused.wait(), timeout=5.0)
        release.set()
        disc.set()
        await asyncio.wait_for(req_task, timeout=5.0)

        async with session_factory() as session:
            old_row = (
                await session.execute(
                    select(ActiveThreadRunRecord).where(
                        ActiveThreadRunRecord.run_id == "RUN-EXPIRED-001"
                    )
                )
            ).scalar_one()
            assert old_row.status == "failed"


async def test_single_listen_connection_degraded_polling_and_backoff_reconnect(
    mw_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """单 Worker 仅维护 1 条常驻 LISTEN；断连降级 500ms 轮询且 /readyz 报 degraded 保持 200。"""
    db_url, session_factory = mw_db
    adapter_a = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    adapter_b = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app_a = _make_worker_app(db_url, adapter_a)
    app_b = _make_worker_app(db_url, adapter_b, listen_poll_interval_seconds=0.5)

    async with app_a.router.lifespan_context(app_a), app_b.router.lifespan_context(app_b):
        rt_b: PostgresThreadRunRuntime = app_b.state.run_runtime
        # 验证退避策略为 1s -> 2s -> 5s -> 10s
        assert LISTEN_BACKOFF_SCHEDULE_SECONDS == (1.0, 2.0, 5.0, 10.0)
        assert rt_b.listen_connected is True

        # 确认每个 Worker 仅占用 1 条 LISTEN 连接
        listen_conn_b = rt_b._listen_conn  # pyright: ignore[reportPrivateUsage]
        assert listen_conn_b is not None
        listen_pid_b = listen_conn_b.info.backend_pid
        assert isinstance(listen_pid_b, int) and listen_pid_b > 0

        async with session_factory() as session:
            db_listen_count = (
                await session.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() "
                        "AND query ILIKE 'LISTEN wings_run_%'"
                    )
                )
            ).scalar_one()
            assert int(db_listen_count) <= 2

        # 强制终止 Worker B 的 LISTEN 后端连接，模拟网络闪断
        async with await psycopg.AsyncConnection.connect(
            to_libpq_dsn(db_url), autocommit=True
        ) as admin_conn:
            await admin_conn.execute("SELECT pg_terminate_backend(%s)", (listen_pid_b,))

        # 等待断连被检测
        for _ in range(30):
            if not rt_b.listen_connected:
                break
            await asyncio.sleep(0.05)
        assert rt_b.listen_connected is False

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b),
            base_url="http://worker-b",
        ) as client_b, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a),
            base_url="http://worker-a",
        ) as client_a:
            # /readyz 必须汇报 degraded 告警但仍保持 HTTP 200 就绪
            readyz_degraded = await client_b.get("/readyz")
            assert readyz_degraded.status_code == 200
            ev_check = readyz_degraded.json()["checks"]["event_bus"]
            assert ev_check["ok"] is True
            assert "degraded" in ev_check["detail"]
            assert "polling fallback" in ev_check["detail"]

            # 断连期间跨 Worker 事件订阅仍通过 500ms 短轮询兜底正常接收
            cookie_a = await _login(
                client_a, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
            )
            cookie_b = await _login(
                client_b, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
            )
            created = await client_a.post(
                "/api/v1/workspace/threads", json={"title": "降级轮询"}
            )
            tid = str(created.json()["id"])
            paused, release = adapter_a.create_thread_gate(tid)
            _qa, task_a, disc_a = await _open_raw_sse(
                app_a,
                method="POST",
                path=f"/api/v1/workspace/copilot/{tid}/messages/stream",
                cookie_header=cookie_a,
                body={"content": "断连降级轮询验证"},
            )
            await asyncio.wait_for(paused.wait(), timeout=5.0)
            sub_b_q, sub_b_task, sub_b_disc = await _open_raw_sse(
                app_b,
                method="GET",
                path=f"/api/v1/workspace/threads/{tid}/run/stream",
                cookie_header=cookie_b,
            )
            release.set()
            done_seen = False
            for _ in range(80):
                evt = await asyncio.wait_for(sub_b_q.get(), timeout=5.0)
                if evt.get("type") == "done":
                    done_seen = True
                    break
            assert done_seen is True
            disc_a.set()
            sub_b_disc.set()
            await asyncio.gather(task_a, sub_b_task, return_exceptions=True)

        # 等待指数退避首轮（1s）自动重连恢复
        for _ in range(50):
            if rt_b.listen_connected:
                break
            await asyncio.sleep(0.1)
        assert rt_b.listen_connected is True
        assert rt_b.listen_reconnect_backoff_history[0] == 1.0
        assert rt_b.event_bus_status().degraded is False


async def test_per_worker_sse_concurrency_limit_and_disconnect_release(
    mw_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """强制执行每 Worker 活跃 SSE 并发上限（超限 429 且断连必释放计数）。"""
    db_url, _ = mw_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app = _make_worker_app(
        db_url,
        adapter,
        max_concurrent_runs_per_staff=5,
        max_active_sse_per_worker=2,
    )

    async with app.router.lifespan_context(app):
        rt: PostgresThreadRunRuntime = app.state.run_runtime
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://worker-sse",
        ) as client:
            cookie = await _login(
                client, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
            )
            tids: list[str] = []
            for idx in range(3):
                tids.append(
                    str(
                        (
                            await client.post(
                                "/api/v1/workspace/threads", json={"title": f"SSE限流 {idx}"}
                            )
                        ).json()["id"]
                    )
                )

            p0, r0 = adapter.create_thread_gate(tids[0])
            p1, r1 = adapter.create_thread_gate(tids[1])
            _q0, t0, d0 = await _open_raw_sse(
                app,
                method="POST",
                path=f"/api/v1/workspace/copilot/{tids[0]}/messages/stream",
                cookie_header=cookie,
                body={"content": "SSE 连接 1"},
            )
            _q1, t1, d1 = await _open_raw_sse(
                app,
                method="POST",
                path=f"/api/v1/workspace/copilot/{tids[1]}/messages/stream",
                cookie_header=cookie,
                body={"content": "SSE 连接 2"},
            )
            await asyncio.wait_for(asyncio.gather(p0.wait(), p1.wait()), timeout=5.0)
            connected_sse_count = rt.active_sse_count
            assert connected_sse_count == 2

            # 第 3 条 SSE 连接超限 -> 429
            over_sse = await client.post(
                f"/api/v1/workspace/copilot/{tids[2]}/messages/stream",
                json={"content": "SSE 连接 3"},
            )
            assert over_sse.status_code == 429

            # 断开第 1 条 SSE 连接后计数自动释放
            d0.set()
            await asyncio.wait_for(t0, timeout=5.0)
            for _ in range(20):
                if rt.active_sse_count == 1:
                    break
                await asyncio.sleep(0.05)
            assert rt.active_sse_count == 1

            # 释放计数后第 3 条可正常建立
            p2, r2 = adapter.create_thread_gate(tids[2])
            _q2, t2, d2 = await _open_raw_sse(
                app,
                method="POST",
                path=f"/api/v1/workspace/copilot/{tids[2]}/messages/stream",
                cookie_header=cookie,
                body={"content": "SSE 连接 3 恢复"},
            )
            await asyncio.wait_for(p2.wait(), timeout=5.0)
            assert rt.active_sse_count == 2

            for rel in (r0, r1, r2):
                rel.set()
            for disc in (d1, d2):
                disc.set()
            await asyncio.gather(t1, t2, return_exceptions=True)

        assert rt.active_sse_count == 0
