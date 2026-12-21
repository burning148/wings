"""工单 #36 真实 PostgreSQL HTTP/SSE 集成测试：新对话原子懒创建与 /threads/<id> 深链回退。"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator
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
from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.workspace import WorkThread, WorkThreadMessage

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval_wt36"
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


def _make_app(db_url: str, *, frontend_dist_dir: Path | None = None) -> Any:
    adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        handler=build_deterministic_demo_fake_handler(),
    )
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=frontend_dist_dir,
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
async def lazy_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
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


async def test_lazy_create_stream_requires_auth_and_rejects_blank_without_persisting(
    lazy_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = lazy_db
    app = _make_app(db_url)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        unauth = await client.post(
            "/api/v1/workspace/threads/messages/stream",
            json={"content": "你好"},
        )
        assert unauth.status_code == 401

        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        empty_resp = await client.post(
            "/api/v1/workspace/threads/messages/stream",
            json={"content": ""},
        )
        assert empty_resp.status_code == 422

        blank_resp = await client.post(
            "/api/v1/workspace/threads/messages/stream",
            json={"content": "   \n\t  "},
        )
        assert blank_resp.status_code == 422

    async with session_factory() as session:
        threads = list((await session.execute(select(WorkThread))).scalars().all())
        assert threads == []


async def test_lazy_create_stream_emits_thread_created_first_persists_and_isolates_owner(
    lazy_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = lazy_db
    app = _make_app(db_url)
    first_message = (
        "帮我审一下这段招聘启事：\n限35岁以下男性，入职押3天工资，日薪220元，联系电话13812345678"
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
        assert resp.headers["content-type"].startswith("text/event-stream")

        events = _parse_sse_events(resp.text)
        assert len(events) >= 3

        # 首帧必须是 thread_created，携带原子创建的 thread_id 与脱敏精简标题
        first_event = events[0]
        assert first_event["type"] == "thread_created"
        thread_id = first_event["thread_id"]
        assert isinstance(thread_id, str)
        assert thread_id.startswith("WT-")
        title = first_event["title"]
        assert isinstance(title, str)
        assert 0 < len(title) <= 24
        assert "\n" not in title
        assert "13812345678" not in title

        event_types = [e["type"] for e in events]
        assert "progress" in event_types
        assert "delta" in event_types
        assert event_types[-1] == "done"

        done_event = events[-1]
        assert done_event["thread"]["id"] == thread_id
        # 工单 #41 启用后，后台 FAST 档异步提炼可能在 done 帧前已完成写回
        done_title = done_event["thread"]["title"]
        assert isinstance(done_title, str)
        assert 0 < len(done_title) <= 24
        assert "\n" not in done_title
        assert "13812345678" not in done_title
        assert done_title in {title, "招聘启事合规风险预审"}
        assert done_event["thread"]["category"] == "Copilot"
        assert len(done_event["thread"]["messages"]) == 2
        assert done_event["copilot_draft"] is not None

        # 列表中应仅出现这一条 Copilot 工作会话
        list_resp = await client.get("/api/v1/workspace/threads")
        assert list_resp.status_code == 200
        copilot_rows = [
            item for item in list_resp.json()["recent"] if item["category"] == "Copilot"
        ]
        assert [item["id"] for item in copilot_rows] == [thread_id]

        # 拥有者直连详情成功，不存在 ID 返回 404
        detail_resp = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert detail_resp.status_code == 200
        assert detail_resp.json()["id"] == thread_id
        assert detail_resp.json()["copilot_draft"] is not None

        missing_resp = await client.get("/api/v1/workspace/threads/WT-not-exists-0000")
        assert missing_resp.status_code == 404

        # 其他员工账号访问该私有 Copilot 会话返回 403 且列表不可见
        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")

        other_list = (await client.get("/api/v1/workspace/threads")).json()
        assert all(item["id"] != thread_id for item in other_list["recent"])

        forbidden_resp = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert forbidden_resp.status_code == 403

        # 兼容原显式创建端点
        compat_resp = await client.post("/api/v1/workspace/threads", json={})
        assert compat_resp.status_code == 201
        assert compat_resp.json()["id"].startswith("WT-")

    async with session_factory() as session:
        wt_rows = list((await session.execute(select(WorkThread))).scalars().all())
        assert len(wt_rows) == 2
        msg_rows = list(
            (
                await session.execute(
                    select(WorkThreadMessage).where(WorkThreadMessage.thread_id == thread_id)
                )
            )
            .scalars()
            .all()
        )
        assert len(msg_rows) == 2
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


async def test_spa_fallback_serves_index_for_thread_deeplink(tmp_path: Path) -> None:
    db_url = _resolve_test_db_url()
    index_html = "<!doctype html><html><body><div id='root'>wings-spa</div></body></html>"
    (tmp_path / "index.html").write_text(index_html, encoding="utf-8")
    app = _make_app(db_url, frontend_dist_dir=tmp_path)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        deeplink_resp = await client.get("/threads/WT-demo123456")
        assert deeplink_resp.status_code == 200
        assert "wings-spa" in deeplink_resp.text

        api_404 = await client.get("/api/v1/does-not-exist")
        assert api_404.status_code == 404
