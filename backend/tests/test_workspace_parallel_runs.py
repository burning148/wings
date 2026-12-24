"""工单 #40 真实 PostgreSQL 集成测试：多会话后台并行执行、SSE 重连续看与显式停止落盘。"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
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
from wings.domain_ledger import Ticket, TicketMessage, reset_sandbox_ledger
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    ProviderInvocation,
    ProviderName,
    ProviderResponse,
    ScriptedError,
    ScriptedResponse,
)
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.platform.workspace import (
    ActiveThreadRunRecord,
    RunStreamEventRecord,
    StaffAccount,
    StaffDataScopeRecord,
    StaffRoleRecord,
    StaffThreadState,
    WorkThread,
    WorkThreadMessage,
)
from wings.platform.workspace.auth import hash_password
from wings.shared import ActorRole, ApprovalStatus, RiskLevel, TicketStatus

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval_wt40"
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


def _parse_sse_frames(raw_chunk: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for frame in raw_chunk.replace("\r\n", "\n").split("\n\n"):
        for line in frame.split("\n"):
            stripped = line.strip()
            if not stripped or stripped.startswith(":") or not stripped.startswith("data:"):
                continue
            events.append(json.loads(stripped[5:].strip()))
    return events


class GatedFakeAdapter(FakeLLMProviderAdapter):
    """可控门控的伪造 LLM 适配器：在首次流式输出后暂停，等待测试事件放行或取消。"""

    def __init__(
        self,
        *,
        provider_name: ProviderName = ProviderName.DOUBAO_ARK,
        handler: Callable[[ProviderInvocation], ScriptedResponse | ScriptedError] | None = None,
    ) -> None:
        super().__init__(provider_name=provider_name, handler=handler)
        self.gate_by_thread: dict[str, asyncio.Event] = {}
        self.paused_by_thread: dict[str, asyncio.Event] = {}
        self.any_paused: asyncio.Event = asyncio.Event()
        self.default_gate: asyncio.Event | None = None
        self.tail_released: dict[str, asyncio.Event] = {}

    def create_thread_gate(self, thread_id: str) -> tuple[asyncio.Event, asyncio.Event]:
        paused = asyncio.Event()
        release = asyncio.Event()
        self.paused_by_thread[thread_id] = paused
        self.gate_by_thread[thread_id] = release
        return paused, release

    def set_global_gate(self, release: asyncio.Event) -> None:
        self.default_gate = release

    async def invoke(self, invocation: ProviderInvocation) -> ProviderResponse:
        entity_type = str(invocation.metadata.get("entity_type") or "")
        entity_id = str(invocation.metadata.get("entity_id") or "")

        # 标题提炼与其它非主体调用直接走确定性响应，不阻塞主测试门控
        if entity_type not in ("Copilot", "ThreadCommand"):
            return await super().invoke(invocation)

        outcome = self._handler(invocation) if self._handler is not None else None
        if isinstance(outcome, ScriptedError):
            raise outcome.error
        if outcome is None:
            return await super().invoke(invocation)

        # 第一轮工具调用直接放行，仅在最终回复生成阶段触发流式分片与门控暂停
        if outcome.tool_calls:
            return await super().invoke(invocation)

        release_evt = (
            self.gate_by_thread.get(entity_id)
            or self.gate_by_thread.get(f"tkt-{entity_id}")
            or self.default_gate
        )
        paused_evt = self.paused_by_thread.get(entity_id) or self.paused_by_thread.get(
            f"tkt-{entity_id}"
        )
        if release_evt is None:
            return await super().invoke(invocation)

        if outcome.reasoning_content and invocation.on_reasoning_delta is not None:
            maybe_r = invocation.on_reasoning_delta(outcome.reasoning_content)
            if inspect.isawaitable(maybe_r):
                await maybe_r

        # 将 JSON 或文本按前后两段拆开，确保前段超过 SafeReplyDeltaEmitter 的 20 字符回看窗口
        content = outcome.content
        split_idx = max(len(content) // 2, min(len(content), 140))
        first_part = content[:split_idx]
        second_part = content[split_idx:]

        if invocation.on_text_delta is not None and first_part:
            step = 18
            for idx in range(0, len(first_part), step):
                maybe_a = invocation.on_text_delta(first_part[idx : idx + step])
                if inspect.isawaitable(maybe_a):
                    await maybe_a

        if paused_evt is not None:
            paused_evt.set()
        self.any_paused.set()

        await release_evt.wait()

        if invocation.on_text_delta is not None and second_part:
            step = 18
            for idx in range(0, len(second_part), step):
                maybe_b = invocation.on_text_delta(second_part[idx : idx + step])
                if inspect.isawaitable(maybe_b):
                    await maybe_b

        tail_evt = self.tail_released.get(entity_id)
        if tail_evt is not None:
            tail_evt.set()

        return ProviderResponse(
            provider=self._provider_name,
            model_id=invocation.model_id,
            content=outcome.content,
            tool_calls=list(outcome.tool_calls),
            reasoning_content=outcome.reasoning_content,
            thought_signature=outcome.thought_signature,
            provider_metadata=dict(outcome.provider_metadata),
            usage=outcome.usage,
            ttft_ms=outcome.ttft_ms,
            latency_ms=outcome.latency_ms,
            structured_payload=outcome.structured_payload,
        )


def _make_app(
    db_url: str,
    adapter: FakeLLMProviderAdapter,
) -> Any:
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


async def _login(client: httpx.AsyncClient, *, account: str, password: str) -> str:
    resp = await client.post("/api/v1/auth/login", json={"account": account, "password": password})
    assert resp.status_code == 200
    cookie = resp.headers.get("set-cookie", "")
    assert cookie
    return cookie.split(";", 1)[0]


async def _open_raw_sse(
    app: Any,
    *,
    method: str,
    path: str,
    cookie_header: str,
    body: dict[str, Any] | None = None,
) -> tuple[asyncio.Queue[dict[str, Any]], asyncio.Task[None], asyncio.Event]:
    """直接驱动 ASGI 协议栈，支持在收到首段 delta 后真实模拟客户端断连。"""
    chunks: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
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
                    for evt in _parse_sse_frames(frame + "\n\n"):
                        await chunks.put(evt)
            if not message.get("more_body", False):
                if raw_buffer.strip():
                    for evt in _parse_sse_frames(raw_buffer):
                        await chunks.put(evt)
                    raw_buffer = ""
                await chunks.put({"__eof__": True, "__status__": status_holder.get("code", 0)})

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
async def parallel_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_test_db_url()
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


async def test_disconnect_keeps_background_run_alive_and_persists_completed_reply(
    parallel_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """SSE 断连仅取消订阅不中止后台运行；放行假模型后完整回复与 completed 轨迹自动落盘。"""
    db_url, session_factory = parallel_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app = _make_app(db_url, adapter)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        cookie = await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        create_resp = await client.post("/api/v1/workspace/threads", json={"title": "断连续跑测试"})
        assert create_resp.status_code == 201
        thread_id = str(create_resp.json()["id"])

        paused, release = adapter.create_thread_gate(thread_id)
        events_q, req_task, disconnected = await _open_raw_sse(
            app,
            method="POST",
            path=f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            cookie_header=cookie,
            body={
                "content": (
                    "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元，"
                    "联系13812345678"
                )
            },
        )

        # 等到收到首段 delta 且假模型已在门控处暂停
        seen_delta = False
        for _ in range(30):
            evt = await asyncio.wait_for(events_q.get(), timeout=5.0)
            if evt.get("type") == "delta" and str(evt.get("text") or ""):
                seen_delta = True
                break
        assert seen_delta
        await asyncio.wait_for(paused.wait(), timeout=5.0)

        # 主动模拟客户端断开 SSE 连接
        disconnected.set()
        await asyncio.wait_for(req_task, timeout=5.0)

        # 断连后后台运行必须仍处于活跃态，详情与列表摘要均返回 is_running=True
        detail_running = (await client.get(f"/api/v1/workspace/threads/{thread_id}")).json()
        assert detail_running["is_running"] is True
        list_running = (await client.get("/api/v1/workspace/threads")).json()
        summary_row = next(
            row for row in list_running["recent"] if row["id"] == thread_id
        )
        assert summary_row["is_running"] is True

        # 放行假模型完成后续输出
        release.set()

        # 等待后台任务自然完成并落盘
        detail_after: dict[str, Any] = {}
        for _ in range(60):
            detail_after = (await client.get(f"/api/v1/workspace/threads/{thread_id}")).json()
            if not detail_after["is_running"]:
                break
            await asyncio.sleep(0.05)

        assert detail_after["is_running"] is False
        all_msgs: list[dict[str, Any]] = detail_after["messages"]
        ai_msgs = [m for m in all_msgs if m["sender"] == "ai"]
        user_msgs = [m for m in all_msgs if m["sender"] == "user"]
        assert len(user_msgs) == 1
        assert len(ai_msgs) == 1
        assert "13812345678" not in user_msgs[0]["text"]
        assert ai_msgs[0]["trace"]["finish_reason"] == "completed"
        assert len(ai_msgs[0]["trace"]["steps"]) >= 1

    async with session_factory() as session:
        db_msgs = (
            (
                await session.execute(
                    select(WorkThreadMessage).where(WorkThreadMessage.thread_id == thread_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(db_msgs) == 2


async def test_reconnect_replays_steps_and_partial_text_then_streams_live_completion(
    parallel_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """运行中调用 GET /run/stream 重连，先回放已产生步骤与前半段 delta，再续推后半段与 done。"""
    db_url, _ = parallel_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app = _make_app(db_url, adapter)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        cookie = await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        create_resp = await client.post("/api/v1/workspace/threads", json={"title": "重连回放测试"})
        thread_id = str(create_resp.json()["id"])

        paused, release = adapter.create_thread_gate(thread_id)
        events_q, req_task, disconnected = await _open_raw_sse(
            app,
            method="POST",
            path=f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            cookie_header=cookie,
            body={"content": "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"},
        )

        # 读取至少一条 progress 和一条 delta 后主动断开
        first_delta = ""
        for _ in range(30):
            evt = await asyncio.wait_for(events_q.get(), timeout=5.0)
            if evt.get("type") == "delta":
                first_delta += str(evt.get("text") or "")
                if first_delta:
                    break
        assert first_delta
        await asyncio.wait_for(paused.wait(), timeout=5.0)

        disconnected.set()
        await asyncio.wait_for(req_task, timeout=5.0)

        # 调用重连端点订阅活跃运行
        re_q, re_task, _re_disc = await _open_raw_sse(
            app,
            method="GET",
            path=f"/api/v1/workspace/threads/{thread_id}/run/stream",
            cookie_header=cookie,
        )

        # 先收到回放的 progress 步骤与前半段 delta
        replayed_progress = 0
        replayed_delta = ""
        for _ in range(20):
            evt = await asyncio.wait_for(re_q.get(), timeout=5.0)
            if evt.get("type") == "progress":
                replayed_progress += 1
            elif evt.get("type") == "delta":
                replayed_delta += str(evt.get("text") or "")
                break
        assert replayed_progress >= 1
        assert first_delta in replayed_delta

        # 放行假模型完成剩余内容，重连流应继续收到后续 delta 与 done 帧
        release.set()
        all_delta = replayed_delta
        done_evt: dict[str, Any] | None = None
        for _ in range(80):
            evt = await asyncio.wait_for(re_q.get(), timeout=5.0)
            if evt.get("type") == "delta":
                all_delta += str(evt.get("text") or "")
            elif evt.get("type") == "done":
                done_evt = evt
                break
        await asyncio.wait_for(re_task, timeout=5.0)
        assert done_evt is not None
        assert done_evt["thread"]["id"] == thread_id
        assert done_evt["thread"]["is_running"] is False
        assert len(all_delta) > len(replayed_delta)

        # 已结束后保留期内再调重连接口直接返回终态 done 帧而非 404
        retained = await client.get(f"/api/v1/workspace/threads/{thread_id}/run/stream")
        assert retained.status_code == 200
        assert "id: " in retained.text
        assert '"type": "done"' in retained.text

        # 无任何运行记录的会话调用重连接口返回 404
        empty_resp = await client.post("/api/v1/workspace/threads", json={"title": "无运行记录"})
        empty_tid = str(empty_resp.json()["id"])
        gone = await client.get(f"/api/v1/workspace/threads/{empty_tid}/run/stream")
        assert gone.status_code == 404


async def test_single_thread_mutex_and_staff_concurrency_limit(
    parallel_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """同一会话重复提交返回 409，单账号默认最多 3 个并行会话（第 4 个返回 429），完成后释放额度。"""
    db_url, _ = parallel_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app = _make_app(db_url, adapter)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        cookie = await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        thread_ids: list[str] = []
        releases: list[asyncio.Event] = []
        tasks: list[asyncio.Task[None]] = []
        discs: list[asyncio.Event] = []

        for idx in range(4):
            resp = await client.post("/api/v1/workspace/threads", json={"title": f"并发会话 {idx}"})
            assert resp.status_code == 201
            thread_ids.append(str(resp.json()["id"]))

        # 启动 3 个并行运行占满默认并发上限
        for idx in range(3):
            tid = thread_ids[idx]
            paused, rel = adapter.create_thread_gate(tid)
            releases.append(rel)
            _q, task, disc = await _open_raw_sse(
                app,
                method="POST",
                path=f"/api/v1/workspace/copilot/{tid}/messages/stream",
                cookie_header=cookie,
                body={
                    "content": (
                        "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"
                    )
                },
            )
            tasks.append(task)
            discs.append(disc)
            await asyncio.wait_for(paused.wait(), timeout=5.0)

        # 同一 thread_id 重复提交 -> 409
        dup_resp = await client.post(
            f"/api/v1/workspace/copilot/{thread_ids[0]}/messages/stream",
            json={"content": "重复提交消息"},
        )
        assert dup_resp.status_code == 409
        assert "正在执行" in dup_resp.json()["detail"]

        # 第 4 个新会话 -> 429 清晰中文提示
        limit_resp = await client.post(
            f"/api/v1/workspace/copilot/{thread_ids[3]}/messages/stream",
            json={"content": "第四个并行会话"},
        )
        assert limit_resp.status_code == 429
        assert "上限" in limit_resp.json()["detail"]

        # 懒创建接口也应受并发上限约束且不写入空会话
        lazy_limit_resp = await client.post(
            "/api/v1/workspace/threads/messages/stream",
            json={"content": "超限懒创建"},
        )
        assert lazy_limit_resp.status_code == 429

        # 释放第 1 个任务并等待完成
        releases[0].set()
        d0: dict[str, Any] = {}
        for _ in range(60):
            d0 = (await client.get(f"/api/v1/workspace/threads/{thread_ids[0]}")).json()
            if not d0["is_running"]:
                break
            await asyncio.sleep(0.05)
        assert d0["is_running"] is False

        # 额度释放后第 4 个会话可正常启动
        p4, r4 = adapter.create_thread_gate(thread_ids[3])
        _q4, t4, d4 = await _open_raw_sse(
            app,
            method="POST",
            path=f"/api/v1/workspace/copilot/{thread_ids[3]}/messages/stream",
            cookie_header=cookie,
            body={"content": "释放额度后启动第四个会话"},
        )
        await asyncio.wait_for(p4.wait(), timeout=5.0)

        # 清理全部剩余任务并等待后台 run 完整收尾，避免跨文件锁阻塞
        for rel in (releases[1], releases[2], r4):
            rel.set()
        for tid in (thread_ids[1], thread_ids[2], thread_ids[3]):
            for _ in range(60):
                detail = (await client.get(f"/api/v1/workspace/threads/{tid}")).json()
                if not detail["is_running"]:
                    break
                await asyncio.sleep(0.05)
        for disc in (*discs, d4):
            disc.set()
        await asyncio.gather(*tasks, t4, return_exceptions=True)


async def test_explicit_stop_persists_user_message_partial_reply_and_stopped_trace(
    parallel_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """显式停止活跃运行后，用户提问、脱敏半截回复与 finish_reason='stopped' 轨迹均原子落盘。"""
    db_url, session_factory = parallel_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app = _make_app(db_url, adapter)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        cookie = await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        create_resp = await client.post("/api/v1/workspace/threads", json={"title": "显式停止测试"})
        thread_id = str(create_resp.json()["id"])

        paused, _release = adapter.create_thread_gate(thread_id)
        events_q, req_task, disconnected = await _open_raw_sse(
            app,
            method="POST",
            path=f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            cookie_header=cookie,
            body={
                "content": (
                    "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元，"
                    "联系电话13911112222"
                )
            },
        )

        partial_seen = ""
        for _ in range(30):
            evt = await asyncio.wait_for(events_q.get(), timeout=5.0)
            if evt.get("type") == "delta":
                partial_seen += str(evt.get("text") or "")
                if partial_seen:
                    break
        assert partial_seen
        await asyncio.wait_for(paused.wait(), timeout=5.0)

        # 调用显式停止接口
        stop_resp = await client.post(f"/api/v1/workspace/threads/{thread_id}/run/stop")
        assert stop_resp.status_code == 200
        stopped_detail = stop_resp.json()
        assert stopped_detail["is_running"] is False

        user_msgs = [m for m in stopped_detail["messages"] if m["sender"] == "user"]
        ai_msgs = [m for m in stopped_detail["messages"] if m["sender"] == "ai"]
        assert len(user_msgs) == 1
        assert "13911112222" not in user_msgs[0]["text"]
        assert len(ai_msgs) == 1
        assert len(ai_msgs[0]["text"].strip()) > 0
        assert "13911112222" not in ai_msgs[0]["text"]
        assert ai_msgs[0]["trace"]["finish_reason"] == "stopped"
        assert len(ai_msgs[0]["trace"]["steps"]) >= 1

        disconnected.set()
        await asyncio.wait_for(req_task, timeout=5.0)

        # 刷新详情依然保留半截回复与 stopped 轨迹
        reloaded = (await client.get(f"/api/v1/workspace/threads/{thread_id}")).json()
        assert reloaded["is_running"] is False
        reloaded_ai = [m for m in reloaded["messages"] if m["sender"] == "ai"]
        assert len(reloaded_ai) == 1
        assert reloaded_ai[0]["trace"]["finish_reason"] == "stopped"

        # 再次调用 stop 保持幂等 200
        idempotent_stop = await client.post(f"/api/v1/workspace/threads/{thread_id}/run/stop")
        assert idempotent_stop.status_code == 200

    async with session_factory() as session:
        rows = (
            (
                await session.execute(
                    select(WorkThreadMessage).where(WorkThreadMessage.thread_id == thread_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 2
        ai_row = next(r for r in rows if r.sender_type == "ai")
        assert isinstance(ai_row.trace_json, dict)
        assert ai_row.trace_json["finish_reason"] == "stopped"


async def test_thread_command_stop_and_cross_account_isolation(
    parallel_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """ThreadCommand 显式停止同样落盘提问与半截回复，且其他员工无权订阅或停止他人运行。"""
    db_url, session_factory = parallel_db
    now = datetime.now(tz=UTC)
    ticket_id = f"TKT-PAR-{uuid.uuid4().hex[:6]}"
    plan_id = f"PLAN-PAR-{uuid.uuid4().hex[:6]}"
    appr_id = f"APPR-PAR-{uuid.uuid4().hex[:6]}"
    thread_id = f"tkt-{ticket_id}"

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
                id=f"TM-PAR-{uuid.uuid4().hex[:6]}",
                ticket_id=ticket_id,
                turn_no=1,
                role="worker",
                content_redacted="昨晚下班缺卡导致结算异常",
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
                idempotency_key=f"par-plan-{uuid.uuid4().hex[:8]}",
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
                idempotency_key=f"par-appr-{uuid.uuid4().hex[:8]}",
                created_at=now,
                updated_at=now,
            )
        )

    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app = _make_app(db_url, adapter)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client_cs,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client_cr,
    ):
        cookie_cs = await _login(
            client_cs, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
        )
        await _login(client_cr, account="chen.mo@wings-hr.cn", password="wings-risk-123")

        paused, _release = adapter.create_thread_gate(ticket_id)
        events_q, req_task, disconnected = await _open_raw_sse(
            app,
            method="POST",
            path=f"/api/v1/workspace/threads/{thread_id}/messages/stream",
            cookie_header=cookie_cs,
            body={"content": "帮我核查一下班次记录并解释扣款原因"},
        )
        await asyncio.wait_for(paused.wait(), timeout=5.0)
        # 至少等待一条 delta/progress 可被观察到
        evt = await asyncio.wait_for(events_q.get(), timeout=5.0)
        assert evt.get("type") in ("progress", "delta")

        # 另一账号无权订阅或中止该运行
        forbidden_sub = await client_cr.get(f"/api/v1/workspace/threads/{thread_id}/run/stream")
        assert forbidden_sub.status_code == 403
        forbidden_stop = await client_cr.post(f"/api/v1/workspace/threads/{thread_id}/run/stop")
        assert forbidden_stop.status_code == 403

        # 发起人显式停止，保留用户指令、半截或占位回复与 stopped 轨迹
        stop_resp = await client_cs.post(f"/api/v1/workspace/threads/{thread_id}/run/stop")
        assert stop_resp.status_code == 200
        detail = stop_resp.json()
        assert detail["is_running"] is False

        cmd_users = [m for m in detail["messages"] if m["sender"] == "user"]
        cmd_ais = [
            m for m in detail["messages"] if m["sender"] == "ai" and m["id"] != f"ai-{plan_id}"
        ]
        assert len(cmd_users) == 1
        assert len(cmd_ais) == 1
        assert cmd_ais[0]["trace"]["finish_reason"] == "stopped"

        disconnected.set()
        await asyncio.wait_for(req_task, timeout=5.0)


async def test_same_role_peer_sees_is_running_false_on_shared_thread(
    parallel_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """同岗位另一员工查看共享业务会话时，列表与详情的 is_running 必须为 False。"""
    db_url, session_factory = parallel_db
    now = datetime.now(tz=UTC)
    peer_id = f"STAFF-CS-PEER-{uuid.uuid4().hex[:6]}"
    peer_email = f"peer.{uuid.uuid4().hex[:6]}@wings-hr.cn"
    peer_password = "wings-peer-123"
    ticket_id = f"TKT-PEER-{uuid.uuid4().hex[:6]}"
    plan_id = f"PLAN-PEER-{uuid.uuid4().hex[:6]}"
    appr_id = f"APPR-PEER-{uuid.uuid4().hex[:6]}"
    thread_id = f"tkt-{ticket_id}"

    async with session_factory() as session, session.begin():
        session.add(
            StaffAccount(
                id=peer_id,
                email=peer_email,
                phone=f"139{uuid.uuid4().int % 100000000:08d}",
                display_name="周明",
                role=ActorRole.CASE_SPECIALIST.value,
                password_hash=hash_password(peer_password),
                is_active=True,
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        session.add(
            StaffRoleRecord(
                staff_id=peer_id,
                role_id="ROLE-CASE-SPECIALIST",
                created_at=now,
            )
        )
        session.add(
            StaffDataScopeRecord(
                id=f"SDS-{peer_id}-ALL",
                staff_id=peer_id,
                scope_type="all",
                client_id=None,
                site_id=None,
                created_at=now,
            )
        )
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
                id=f"TM-PEER-{uuid.uuid4().hex[:6]}",
                ticket_id=ticket_id,
                turn_no=1,
                role="worker",
                content_redacted="昨晚下班缺卡导致结算异常",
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
                idempotency_key=f"peer-plan-{uuid.uuid4().hex[:8]}",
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
                idempotency_key=f"peer-appr-{uuid.uuid4().hex[:8]}",
                created_at=now,
                updated_at=now,
            )
        )

    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    app = _make_app(db_url, adapter)

    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client_a,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client_b,
        ):
            cookie_a = await _login(
                client_a, account="lin.xiao@wings-hr.cn", password="wings-staff-123"
            )
            await _login(client_b, account=peer_email, password=peer_password)

            paused, _release = adapter.create_thread_gate(ticket_id)
            _q, req_task, disconnected = await _open_raw_sse(
                app,
                method="POST",
                path=f"/api/v1/workspace/threads/{thread_id}/messages/stream",
                cookie_header=cookie_a,
                body={"content": "帮我核查一下班次记录并解释扣款原因"},
            )
            await asyncio.wait_for(paused.wait(), timeout=5.0)

            # 发起账号在列表与详情中均可见 is_running=True
            detail_a = (await client_a.get(f"/api/v1/workspace/threads/{thread_id}")).json()
            assert detail_a["is_running"] is True
            list_a = (await client_a.get("/api/v1/workspace/threads")).json()
            row_a = next(row for row in list_a["pending"] if row["id"] == thread_id)
            assert row_a["is_running"] is True

            # 同岗位同事账号在列表与详情中均必须看到 is_running=False，避免前端误重连触发 403
            detail_b = (await client_b.get(f"/api/v1/workspace/threads/{thread_id}")).json()
            assert detail_b["is_running"] is False
            list_b = (await client_b.get("/api/v1/workspace/threads")).json()
            row_b = next(row for row in list_b["pending"] if row["id"] == thread_id)
            assert row_b["is_running"] is False

            # 直接调重连端点仍应拒绝跨账号订阅
            peer_sub = await client_b.get(f"/api/v1/workspace/threads/{thread_id}/run/stream")
            assert peer_sub.status_code == 403

            stop_resp = await client_a.post(f"/api/v1/workspace/threads/{thread_id}/run/stop")
            assert stop_resp.status_code == 200
            disconnected.set()
            await asyncio.wait_for(req_task, timeout=5.0)
    finally:
        async with session_factory() as session, session.begin():
            await session.execute(delete(StaffAccount).where(StaffAccount.id == peer_id))


async def test_concurrent_lazy_stream_requests_prevent_toctou_and_orphans(
    parallel_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """并发发起 4 个懒创建流式请求时，原子槽位预占确保至多 3 个成功、第 4 个 429 且无孤儿会话。"""
    db_url, session_factory = parallel_db
    adapter = GatedFakeAdapter(handler=build_deterministic_demo_fake_handler())
    release = asyncio.Event()
    adapter.set_global_gate(release)
    app = _make_app(db_url, adapter)

    async def _send_lazy(
        cookie_header: str, content: str
    ) -> tuple[int, asyncio.Event, asyncio.Task[None]]:
        disconnected = asyncio.Event()
        headers_done = asyncio.Event()
        status_holder: dict[str, int] = {}
        body_bytes = json.dumps({"content": content}, ensure_ascii=False).encode("utf-8")
        request_sent = False

        async def receive() -> dict[str, Any]:
            nonlocal request_sent
            if not request_sent:
                request_sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            await disconnected.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status_holder["code"] = int(message["status"])
                headers_done.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/workspace/threads/messages/stream",
            "raw_path": b"/api/v1/workspace/threads/messages/stream",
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
        return status_holder["code"], disconnected, task

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client,
    ):
        cookie = await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        results = await asyncio.gather(
            *(
                _send_lazy(
                    cookie,
                    f"帮我审一下这段招聘启事 #{idx}：限35岁以下男性，入职押3天工资，日薪220元",
                )
                for idx in range(4)
            )
        )
        statuses = sorted(status for status, _, _ in results)
        assert statuses == [200, 200, 200, 429]

        # 确认数据库中仅落盘 3 条会话与 3 条用户提问，无第 4 条孤儿会话/无回复提问
        async with session_factory() as session:
            threads = (
                (
                    await session.execute(
                        select(WorkThread).where(WorkThread.owner_staff_id == "STAFF-CS-001")
                    )
                )
                .scalars()
                .all()
            )
            user_msgs = (
                (
                    await session.execute(
                        select(WorkThreadMessage).where(WorkThreadMessage.sender_type == "user")
                    )
                )
                .scalars()
                .all()
            )
            assert len(threads) == 3
            assert len(user_msgs) == 3

        release.set()
        for thread in threads:
            for _ in range(60):
                detail = (await client.get(f"/api/v1/workspace/threads/{thread.id}")).json()
                if not detail["is_running"]:
                    break
                await asyncio.sleep(0.05)
        for _, disc, _ in results:
            disc.set()
        await asyncio.gather(*(task for _, _, task in results), return_exceptions=True)
