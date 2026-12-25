"""T1（#28）HTTP API 接缝测试：员工账号认证、签名 Cookie 与角色锁。"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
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
from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
from wings.platform.workspace.auth import (
    ensure_default_staff_accounts_sync,
    load_staff_principal,
)
from wings.platform.workspace.models import StaffAccount, StaffDataScopeRecord
from wings.shared import DataScope

DEFAULT_TEST_DB_URL = (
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
    for candidate in (DEFAULT_TEST_DB_URL, FALLBACK_DEMO_DB_URL):
        try:
            with psycopg.connect(to_sync_psycopg_dsn(candidate), connect_timeout=2) as conn:
                conn.execute("SELECT 1")
            return candidate
        except Exception:
            continue
    return DEFAULT_TEST_DB_URL


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL database not reachable: {exc}")


@pytest_asyncio.fixture
async def auth_test_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield db_url, session_factory
    finally:
        await engine.dispose()


def _make_auth_test_app(db_url: str) -> Any:
    adapter = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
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


async def test_migration_0008_creates_staff_accounts_and_seeds_defaults() -> None:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None
        assert rev_row[0] >= "20260401_0008"

        rows = conn.execute(
            "SELECT id, email, phone, role, is_active FROM public.staff_accounts ORDER BY id"
        ).fetchall()
        by_id = {row[0]: row for row in rows}
        assert "STAFF-CS-001" in by_id
        assert by_id["STAFF-CS-001"][1] == "lin.xiao@wings-hr.cn"
        assert by_id["STAFF-CS-001"][3] == "CaseSpecialist"
        assert "STAFF-CR-001" in by_id
        assert by_id["STAFF-CR-001"][2] == "13900002002"
        assert by_id["STAFF-CR-001"][3] == "ComplianceReviewer"


async def test_auth_me_requires_session_and_ignores_spoofed_headers(
    auth_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = auth_test_db
    app = _make_auth_test_app(db_url)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(
            "/api/v1/auth/me",
            headers={"X-Wings-Actor-Role": "ComplianceReviewer"},
        )
        assert resp.status_code == 401


async def test_login_email_phone_invalid_and_logout_lifecycle(
    auth_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = auth_test_db
    app = _make_auth_test_app(db_url)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 1. 密码错误 -> 401
        bad_resp = await client.post(
            "/api/v1/auth/login",
            json={"account": "lin.xiao@wings-hr.cn", "password": "wrong-password"},
        )
        assert bad_resp.status_code == 401

        # 2. 邮箱登录 -> 处置专员（CaseSpecialist）HttpOnly Cookie
        ok_resp = await client.post(
            "/api/v1/auth/login",
            json={"account": "LIN.XIAO@wings-hr.cn", "password": "wings-staff-123"},
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert body["id"] == "STAFF-CS-001"
        assert body["display_name"] == "林晓"
        assert body["role"] == "CaseSpecialist"
        assert "wings_session" in ok_resp.cookies

        me_resp = await client.get("/api/v1/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["role"] == "CaseSpecialist"

        # 3. 退出登录清除会话
        logout_resp = await client.post("/api/v1/auth/logout")
        assert logout_resp.status_code == 200
        assert (await client.get("/api/v1/auth/me")).status_code == 401

        # 4. 手机号登录 -> 风控审核员（ComplianceReviewer）
        cr_resp = await client.post(
            "/api/v1/auth/login",
            json={"account": "13900002002", "password": "wings-risk-123"},
        )
        assert cr_resp.status_code == 200
        assert cr_resp.json()["role"] == "ComplianceReviewer"
        assert cr_resp.json()["display_name"] == "陈默"


async def test_authenticated_staff_cannot_spoof_higher_role_header(
    auth_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = auth_test_db
    app = _make_auth_test_app(db_url)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"account": "lin.xiao@wings-hr.cn", "password": "wings-staff-123"},
        )
        assert login_resp.status_code == 200

        spoof_resp = await client.post(
            "/api/v1/approvals/APR-ANY/actions",
            headers={"X-Wings-Actor-Role": "ComplianceReviewer"},
            json={"action": "approve"},
        )
        assert spoof_resp.status_code == 403
        assert "conflicts" in spoof_resp.json()["detail"]


async def test_hitl_legacy_role_header_cannot_replace_staff_session(
    auth_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """仅有旧角色头时，审批、接管与重开接口都必须拒绝匿名请求。"""
    db_url, _ = auth_test_db
    app = _make_auth_test_app(db_url)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        for path, payload in (
            ("/api/v1/approvals/APR-ANY/actions", {"action": "approve"}),
            (
                "/api/v1/entities/Ticket/TKT-ANY/takeover-reply",
                {"content": "接管回复"},
            ),
            (
                "/api/v1/entities/Ticket/TKT-ANY/reopen-amend",
                {"reason": "重开原因", "amended_reply": "更正回复"},
            ),
        ):
            resp = await client.post(
                path,
                headers={"X-Wings-Actor-Role": "ComplianceReviewer"},
                json=payload,
            )
            assert resp.status_code == 401, f"{path}: {resp.text}"


async def test_existing_staff_empty_data_scope_stays_empty_after_seed_sync(
    auth_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """启动种子重复执行不得把管理员清空的数据域恢复成全局视野。"""
    db_url, session_factory = auth_test_db
    staff_id = f"STAFF-EMPTY-SCOPE-{uuid.uuid4().hex[:8]}"
    now = datetime.now(tz=UTC)

    async with session_factory() as session, session.begin():
        session.add(
            StaffAccount(
                id=staff_id,
                email=f"{staff_id.lower()}@wings-hr.cn",
                phone=None,
                display_name="空授权员工",
                role="CaseSpecialist",
                password_hash="pbkdf2_sha256$1$aa$bb",
                is_active=True,
                auth_version=7,
                must_change_password=False,
                created_at=now,
                updated_at=now,
            )
        )

    try:
        ensure_default_staff_accounts_sync(db_url)
        ensure_default_staff_accounts_sync(db_url)

        async with session_factory() as session:
            account = await session.scalar(select(StaffAccount).where(StaffAccount.id == staff_id))
            assert account is not None
            assert account.auth_version == 7
            assert (
                await session.scalar(
                    select(StaffDataScopeRecord.id).where(StaffDataScopeRecord.staff_id == staff_id)
                )
            ) is None
            principal = await load_staff_principal(session, account)
            assert principal.data_scope == DataScope.empty()
    finally:
        async with session_factory() as session, session.begin():
            await session.execute(delete(StaffAccount).where(StaffAccount.id == staff_id))


async def test_non_ascii_session_token_returns_401_without_500(
    auth_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """非 ASCII 会话令牌不得触发 UnicodeEncodeError/TypeError 500。"""
    from wings.api.auth import parse_session_token

    assert parse_session_token("wings_sess.中文载荷.签名", secret="s") is None
    assert parse_session_token("wings_sess.abc.非ascii", secret="s") is None

    db_url, _ = auth_test_db
    app = _make_auth_test_app(db_url)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        resp = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer wings_sess.abc.def"},
        )
        assert resp.status_code == 401

    # 通过原始 ASGI 字节头直传含非 ASCII 字节的 Bearer 会话令牌，确认服务端返回 401
    status_code = 0

    async def _receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message: dict[str, object]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])  # type: ignore[arg-type]

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/auth/me",
        "raw_path": b"/api/v1/auth/me",
        "query_string": b"",
        "headers": [(b"host", b"test"), (b"authorization", b"Bearer wings_sess.bad\xe9.sig")],
    }
    await app(scope, _receive, _send)
    assert status_code == 401


async def test_logout_revokes_copied_token_via_auth_version(
    auth_test_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """登出必须递增 auth_version，使此前复制的令牌立即失效返回 401。"""
    db_url, _ = auth_test_db
    app = _make_auth_test_app(db_url)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"account": "lin.xiao@wings-hr.cn", "password": "wings-staff-123"},
        )
        assert login_resp.status_code == 200
        copied_token = login_resp.cookies.get("wings_session")
        assert copied_token

        logout_resp = await client.post("/api/v1/auth/logout")
        assert logout_resp.status_code == 200

        # 复用登出前复制的 Bearer Token 或 Cookie 均应被拒绝（401）
        replay_bearer = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {copied_token}"},
        )
        assert replay_bearer.status_code == 401
        replay_cookie = await client.get(
            "/api/v1/auth/me",
            headers={"Cookie": f"wings_session={copied_token}"},
        )
        assert replay_cookie.status_code == 401
