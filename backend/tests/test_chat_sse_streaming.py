"""Copilot 与服务工单/合规预审单指令的单元及 HTTP SSE 流式输出测试。"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.delivery_and_audit import AgentRunTraceRecord, OutboundMessageRecord
from wings.domain_ledger import reset_sandbox_ledger
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    GatewayMessage,
    GatewayRequest,
    InMemorySpendReader,
    ModelGateway,
    ModelTier,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
    load_pricing_catalog,
    load_routing_config,
)
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.agent_runtime import (
    IncrementalJsonStringFieldExtractor,
    SafeReplyDeltaEmitter,
)
from wings.shared import PiiRedactor
from wings.verticals.staff_copilot import CopilotAssistantDraft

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


def _parse_sse_events(raw_body: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for block in raw_body.split("\n\n"):
        for line in block.splitlines():
            stripped = line.strip()
            if stripped.startswith("data:"):
                payload = stripped[5:].strip()
                if payload:
                    events.append(json.loads(payload))
    return events


def test_incremental_json_extractor_decodes_only_reply_text_across_split_chunks() -> None:
    extractor = IncrementalJsonStringFieldExtractor("reply_text")
    raw_json = (
        '{"mode":"factual_lookup","subtitle":"查证完成","reply_text":'
        '"第一行\\n第二行\\"引号\\"\\u4f60\\u597d","risk_level":"low"}'
    )
    pieces = [raw_json[i : i + 5] for i in range(0, len(raw_json), 5)]
    collected = "".join(extractor.feed(p) for p in pieces)
    assert extractor.done is True
    assert collected == '第一行\n第二行"引号"你好'


async def test_safe_reply_delta_emitter_redacts_pii_spanning_chunk_boundaries() -> None:
    emitted: list[str] = []

    async def _on_delta(chunk: str) -> None:
        emitted.append(chunk)

    emitter = SafeReplyDeltaEmitter(
        redactor=PiiRedactor(),
        known_names=["顾长安"],
        on_delta=_on_delta,
    )
    payload = json.dumps(
        {
            "mode": "factual_lookup",
            "reply_text": (
                "经核查，顾长安预留手机号 13800001001 对应的近 7 天班次均已核对完毕，"
                "不存在其他未处理扣款异常，请知悉并按流程跟进处理。"
            ),
        },
        ensure_ascii=False,
    )
    for idx in range(0, len(payload), 7):
        await emitter.handle_raw_chunk(payload[idx : idx + 7])
    await emitter.flush()

    assert emitter.emitted_any is True
    assert len(emitted) >= 2
    joined = "".join(emitted)
    assert "13800001001" not in joined
    assert "顾长安" not in joined
    assert "{" not in joined
    assert '"reply_text"' not in joined


@pytest_asyncio.fixture
async def sse_test_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session, session.begin():
        await reset_sandbox_ledger(session)
    try:
        yield db_url, session_factory
    finally:
        await engine.dispose()


def _make_app(db_url: str, adapter: FakeLLMProviderAdapter) -> Any:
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
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        validate_gateway_on_startup=False,
    )


async def test_copilot_stream_emits_progress_deltas_done_and_persists_trace(
    sse_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = sse_test_db
    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        handler=build_deterministic_demo_fake_handler(),
    )
    app = _make_app(db_url, adapter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        unauth = await client.post(
            "/api/v1/workspace/copilot/WT-ANY/messages/stream",
            json={"content": "hello"},
        )
        assert unauth.status_code == 401

        login = await client.post(
            "/api/v1/auth/login",
            json={"account": "lin.xiao@wings-hr.cn", "password": "wings-staff-123"},
        )
        assert login.status_code == 200

        created = await client.post("/api/v1/workspace/threads", json={})
        assert created.status_code == 201
        thread_id = created.json()["id"]

        resp = await client.post(
            f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            json={"content": "帮我审一下这段招聘启事：限35岁以下男性，入职押3天工资，日薪220元"},
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")

        events = _parse_sse_events(resp.text)
        types = [e["type"] for e in events]
        assert "progress" in types
        assert "delta" in types
        assert types[-1] == "done"

        progress_events = [e for e in events if e["type"] == "progress"]
        assert any(
            e.get("kind") == "tool" and e.get("status") == "running" for e in progress_events
        )
        assert any(
            e.get("kind") == "tool" and e.get("status") == "done" for e in progress_events
        )

        deltas_joined = "".join(e["text"] for e in events if e["type"] == "delta")
        done_event = events[-1]
        assert done_event["thread"]["id"] == thread_id
        assert done_event["copilot_draft"] is not None
        assert len(deltas_joined) > 10
        assert "{" not in deltas_joined

    async with session_factory() as session:
        traces = list(
            (
                await session.execute(
                    select(AgentRunTraceRecord).where(
                        AgentRunTraceRecord.entity_type == "Copilot",
                        AgentRunTraceRecord.entity_id == thread_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(traces) == 1


async def test_thread_command_stream_emits_progress_deltas_and_never_auto_sends(
    sse_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = sse_test_db
    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="tc_sse_1",
                        name="get_worker_shift_attendance",
                        arguments={"date_from": "2026-01-01", "date_to": "2026-01-03"},
                    )
                ],
                usage=TokenUsage(input_tokens=100, output_tokens=40),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "missing_shift_inquiry",
                        "risk_level": "medium",
                        "summary": "暂未查到对应班次记录，需专员核实。",
                        "proposed_reply": "系统暂未查询到您的班次记录，专员将在核对后回复。",
                        "citations": [],
                        "reconcile_action": None,
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=120, output_tokens=60),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "rewrite_draft",
                        "reply_text": (
                            "已将草稿调整为更柔和的表达，并加入明晚前核实反馈承诺，"
                            "请点击确认后再发送。"
                        ),
                        "rewritten_draft": (
                            "您好，非常抱歉让您久等。系统暂未查询到您的班次记录，"
                            "专员正在加急核对，最迟明晚 18:00 前向您反馈结果。"
                        ),
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=130, output_tokens=70),
            ),
        ],
    )
    app = _make_app(db_url, adapter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        ingest = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"EVT-SSE-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SZ-001",
                "content": "我1月2日漏打卡了，麻烦帮忙查一下工时。",
                "occurred_at": "2026-04-15T02:00:00Z",
                "execution": "sync",
            },
        )
        assert ingest.status_code == 200
        ticket_id = ingest.json()["ticket_id"]

        login = await client.post(
            "/api/v1/auth/login",
            json={"account": "lin.xiao@wings-hr.cn", "password": "wings-staff-123"},
        )
        assert login.status_code == 200

        threads_resp = await client.get("/api/v1/workspace/threads")
        pending = threads_resp.json()["pending"]
        thread = next(t for t in pending if t["entity_id"] == ticket_id)
        thread_id = thread["id"]

        stream_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages/stream",
            json={"content": "语气更柔和一点，加上明晚 18:00 前反馈"},
        )
        assert stream_resp.status_code == 200
        assert stream_resp.headers["content-type"].startswith("text/event-stream")

        events = _parse_sse_events(stream_resp.text)
        types = [e["type"] for e in events]
        assert "progress" in types
        assert "delta" in types
        assert types[-1] == "done"

        deltas_joined = "".join(e["text"] for e in events if e["type"] == "delta")
        assert "更柔和" in deltas_joined
        assert "{" not in deltas_joined
        done_thread = events[-1]["thread"]
        assert done_thread["status"] == "pending"
        assert "明晚 18:00" in done_thread["draft"]["content"]

    async with session_factory() as session:
        outbounds = list(
            (
                await session.execute(
                    select(OutboundMessageRecord).where(
                        OutboundMessageRecord.entity_type == "Ticket",
                        OutboundMessageRecord.entity_id == ticket_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert outbounds == []


async def test_gateway_invoke_structured_forwards_text_and_reasoning_deltas_without_copy_bug() -> (
    None
):
    text_chunks: list[str] = []
    reasoning_chunks: list[str] = []

    async def _on_text(chunk: str) -> None:
        text_chunks.append(chunk)

    async def _on_reasoning(chunk: str) -> None:
        reasoning_chunks.append(chunk)

    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                reasoning_content="INTERNAL_SECRET_THOUGHT_DO_NOT_LEAK",
                content=json.dumps(
                    {
                        "reply_text": "这是结构化阶段直接流式吐出的回复正文内容。",
                        "mode": "factual_lookup",
                        "subtitle": "结构化流式验证",
                        "risk_level": "low",
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=50, output_tokens=30),
            )
        ],
    )
    gateway = ModelGateway(
        routing=load_routing_config(CONFIG_DIR / "model_routing.yaml"),
        pricing=load_pricing_catalog(CONFIG_DIR / "pricing_catalog.yaml"),
        adapters={ProviderName.DOUBAO_ARK: adapter},
        spend_reader=InMemorySpendReader(),
    )

    result = await gateway.invoke_structured(
        GatewayRequest(
            tier=ModelTier.REASONING,
            messages=[GatewayMessage(role="user", content="查一下")],
            on_text_delta=_on_text,
            on_reasoning_delta=_on_reasoning,
        ),
        CopilotAssistantDraft,
    )
    assert result.degradation_stage == "strict_schema"
    assert "结构化阶段" in result.parsed.reply_text
    assert len(text_chunks) >= 2
    assert "".join(text_chunks).startswith('{"reply_text":')
    assert reasoning_chunks == ["INTERNAL_SECRET_THOUGHT_DO_NOT_LEAK"]


async def test_copilot_stream_emits_reasoning_progress_and_structured_fallback_deltas(
    sse_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = sse_test_db
    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            # 首步输出推理过程与非 JSON 文本 -> 降级回退至 invoke_structured
            ScriptedResponse(
                reasoning_content="RAW_INTERNAL_CHAIN_OF_THOUGHT_XYZ doubao-1-5",
                content="让我先整理为标准答复。",
                usage=TokenUsage(input_tokens=40, output_tokens=15),
            ),
            # 结构化阶段率先输出包含 reply_text 的 JSON
            ScriptedResponse(
                content=json.dumps(
                    {
                        "reply_text": (
                            "已为您核实近 7 天排班记录与结算状态，所有班次考勤均已确认正常发放。"
                        ),
                        "mode": "factual_lookup",
                        "subtitle": "结构化降级流式",
                        "risk_level": "low",
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=60, output_tokens=35),
            ),
        ],
    )
    app = _make_app(db_url, adapter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login = await client.post(
            "/api/v1/auth/login",
            json={"account": "lin.xiao@wings-hr.cn", "password": "wings-staff-123"},
        )
        assert login.status_code == 200

        created = await client.post("/api/v1/workspace/threads", json={})
        assert created.status_code == 201
        thread_id = created.json()["id"]

        resp = await client.post(
            f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            json={"content": "查一下最近排班情况"},
        )
        assert resp.status_code == 200

        events = _parse_sse_events(resp.text)
        progress_events = [e for e in events if e["type"] == "progress"]
        reasoning_steps = [e for e in progress_events if e.get("step_id") == "reasoning"]
        assert any(e.get("status") == "running" for e in reasoning_steps)
        assert any(e.get("status") == "done" for e in reasoning_steps)

        # 校验推理过程未泄露且包含 done 事件
        deltas_joined = "".join(e["text"] for e in events if e["type"] == "delta")
        assert "已为您核实近 7 天排班记录与结算状态" in deltas_joined
        assert "RAW_INTERNAL_CHAIN_OF_THOUGHT_XYZ" not in resp.text
        assert "doubao-1-5" not in resp.text
        assert events[-1]["type"] == "done"


def test_incremental_json_extractor_merges_surrogate_pairs_and_replaces_lone() -> None:
    """跨分片 UTF-16 代理对必须合成合法 emoji，孤立代理降级为替换字符以兼容 UTF-8/SSE。"""
    from wings.platform.agent_runtime.stream import IncrementalJsonStringFieldExtractor

    extractor = IncrementalJsonStringFieldExtractor(field_name="reply_text")
    part1 = extractor.feed('{"reply_text":"你好 \\uD83D')
    part2 = extractor.feed('\\uDE00 世界\\uD83D结束"}')
    combined = part1 + part2
    assert combined == "你好 😀 世界\ufffd结束"
    # 确保可直接做 UTF-8 / SSE 编码而不抛 UnicodeEncodeError
    encoded = combined.encode("utf-8")
    assert "😀".encode() in encoded

    extractor_lone = IncrementalJsonStringFieldExtractor(field_name="reply_text")
    lone_out = extractor_lone.feed('{"reply_text":"\\uDE00 ok"}')
    assert lone_out == "\ufffd ok"
    lone_out.encode("utf-8")
