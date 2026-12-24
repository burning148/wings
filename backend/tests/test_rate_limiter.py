"""Spec 1B-T2（#67）单库 PostgreSQL 三道可配置轻量频次限流器与 TTL 清理集成测试。"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import psycopg
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.api.errors import register_domain_error_handlers
from wings.domain_ledger.sandbox_seed import reset_sandbox_ledger
from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
from wings.platform.rate_limit import RateLimiter, RateLimitPolicies, RateLimitRule
from wings.shared import TooManyRequestsError

DEFAULT_T2_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1b_t2"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _resolve_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_T2_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")


class _MutableClock:
    """可推进的测试用 UTC 时钟。"""

    def __init__(self, initial: datetime) -> None:
        self._current = initial.astimezone(UTC)

    def __call__(self) -> datetime:
        return self._current

    def advance(self, seconds: float) -> None:
        self._current = self._current + timedelta(seconds=seconds)


@pytest_asyncio.fixture(scope="module")
async def t2_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, config_dir=CONFIG_DIR, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield db_url, factory
    finally:
        await engine.dispose()


@pytest.fixture(autouse=True)
def _clean_rate_limit_buckets(t2_db: tuple[str, async_sessionmaker[AsyncSession]]) -> None:
    db_url, _ = t2_db
    with psycopg.connect(to_sync_psycopg_dsn(db_url), autocommit=True) as conn:
        exists = conn.execute(
            """
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = 'platform_rate_limit_buckets'
            """
        ).fetchone()
        if exists is not None:
            conn.execute("DELETE FROM public.platform_rate_limit_buckets")


@pytest.mark.asyncio
async def test_migration_0016_creates_rate_limit_buckets_and_index(
    t2_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证 Alembic 迁移创建 platform_rate_limit_buckets 表与 expires_at 索引。"""
    db_url, _ = t2_db
    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None and rev_row[0] >= "20260401_0016"

        tbl_row = conn.execute(
            """
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = 'platform_rate_limit_buckets'
            """
        ).fetchone()
        assert tbl_row is not None

        idx_row = conn.execute(
            """
            SELECT indexname FROM pg_indexes
            WHERE schemaname = 'public'
              AND tablename = 'platform_rate_limit_buckets'
              AND indexname = 'ix_platform_rate_limit_buckets_expires_at'
            """
        ).fetchone()
        assert idx_row is not None


@pytest.mark.asyncio
async def test_rate_limiter_atomic_concurrent_hits_and_window_recovery(
    t2_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证并发请求下原子计数精确、超限返回精确 Retry-After，窗口推进后恢复放行。"""
    db_url, session_factory = t2_db
    clock = _MutableClock(datetime(2026, 5, 1, 10, 0, 15, tzinfo=UTC))
    limiter = RateLimiter(
        session_factory=session_factory,
        policies=RateLimitPolicies(
            login_ip=RateLimitRule(limit=5, window_seconds=60),
        ),
        clock=clock,
    )
    rule = RateLimitRule(limit=5, window_seconds=60)

    # 8 个并发请求争抢同一个窗口（上限 5），必须严格 5 次放行、3 次拦截
    async def _attempt() -> tuple[bool, int | None]:
        try:
            await limiter.check_or_raise("test:atomic:key", rule)
            return True, None
        except TooManyRequestsError as exc:
            return False, exc.retry_after_seconds

    results = await asyncio.gather(*[_attempt() for _ in range(8)])
    allowed = [ok for ok, _ in results if ok]
    denied_retries = [retry for ok, retry in results if not ok]
    assert len(allowed) == 5
    assert len(denied_retries) == 3
    # 10:00:15 在 60s 固定窗口 [10:00:00, 10:01:00) 内，剩余 45 秒
    assert all(r == 45 for r in denied_retries)

    # 校验 PG 表中原子递增后的准确总数
    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        row = conn.execute(
            """
            SELECT hit_count FROM public.platform_rate_limit_buckets
            WHERE bucket_key = 'test:atomic:key'
            """
        ).fetchone()
        assert row is not None and row[0] == 8

    # 推进时钟到下一个窗口 [10:01:00, 10:02:00)，应立即恢复放行
    clock.advance(46)
    decision = await limiter.check_or_raise("test:atomic:key", rule)
    assert decision.allowed is True
    assert decision.count == 1

    # 阈值为 0 或窗口为 0 时视为禁用，不限流
    disabled_rule = RateLimitRule(limit=0, window_seconds=60)
    disabled_decision = await limiter.check_or_raise("test:disabled:key", disabled_rule)
    assert disabled_decision.allowed is True


@pytest.mark.asyncio
async def test_too_many_requests_handler_returns_429_and_retry_after_header() -> None:
    """验证 TooManyRequestsError 携带 retry_after_seconds 时返回 429 及正整数 Retry-After。"""
    app = FastAPI()
    register_domain_error_handlers(app)

    @app.get("/limited")
    async def limited() -> dict[str, str]:
        raise TooManyRequestsError(
            "请求过于频繁，请稍后再试",
            code="rate_limit_exceeded",
            retry_after_seconds=42,
        )

    @app.get("/limited-no-retry")
    async def limited_no_retry() -> dict[str, str]:
        raise TooManyRequestsError("并发运行数已达上限")

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.get("/limited")
        assert resp.status_code == 429
        assert resp.headers.get("Retry-After") == "42"
        assert resp.json() == {"detail": "请求过于频繁，请稍后再试"}

        resp_no_retry = await client.get("/limited-no-retry")
        assert resp_no_retry.status_code == 429
        assert "Retry-After" not in resp_no_retry.headers
        assert resp_no_retry.json() == {"detail": "并发运行数已达上限"}


def _make_rate_limit_app(
    db_url: str,
    *,
    limiter: RateLimiter,
    trust_proxy_headers: bool = False,
) -> FastAPI:
    adapter = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
        allow_single_provider_degraded=True,
        rate_limit_trust_proxy_headers=trust_proxy_headers,
    )
    return create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        validate_gateway_on_startup=False,
        rate_limiter=limiter,
    )


def _assert_429_with_retry_after(resp: httpx.Response, expected_retry_after: int) -> None:
    assert resp.status_code == 429
    raw_header = resp.headers.get("Retry-After")
    assert raw_header is not None and raw_header.isdigit()
    assert int(raw_header) == expected_retry_after


@pytest.mark.asyncio
async def test_login_rate_limit_enforces_account_and_ip_dimensions(
    t2_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证登录接口同时受归一化账号与客户端 IP 双维度防爆破限流保护。"""
    db_url, session_factory = t2_db
    clock = _MutableClock(datetime(2026, 5, 1, 10, 0, 20, tzinfo=UTC))
    limiter = RateLimiter(
        session_factory=session_factory,
        policies=RateLimitPolicies(
            login_ip=RateLimitRule(limit=3, window_seconds=60),
            login_account=RateLimitRule(limit=2, window_seconds=60),
        ),
        clock=clock,
    )
    app = _make_rate_limit_app(db_url, limiter=limiter, trust_proxy_headers=True)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # 账号维度：大小写与首尾空白归一化后共享同一限流桶（上限 2）
        r1 = await client.post(
            "/api/v1/auth/login",
            json={"account": "LIN.XIAO@wings-hr.cn", "password": "bad"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert r1.status_code == 401
        r2 = await client.post(
            "/api/v1/auth/login",
            json={"account": "  lin.xiao@wings-hr.cn  ", "password": "bad"},
            headers={"X-Forwarded-For": "203.0.113.11"},
        )
        assert r2.status_code == 401
        # 第 3 次即使换了 IP，仍被归一化账号维度拦截
        r3 = await client.post(
            "/api/v1/auth/login",
            json={"account": "lin.xiao@wings-hr.cn", "password": "bad"},
            headers={"X-Forwarded-For": "203.0.113.12"},
        )
        _assert_429_with_retry_after(r3, 40)

        # 推进时钟至新窗口后恢复放行，再验证 IP 维度（上限 3）
        clock.advance(45)
        for idx in range(3):
            ok_ip = await client.post(
                "/api/v1/auth/login",
                json={"account": f"user{idx}@wings-hr.cn", "password": "bad"},
                headers={"X-Forwarded-For": "198.51.100.7"},
            )
            assert ok_ip.status_code == 401
        blocked_ip = await client.post(
            "/api/v1/auth/login",
            json={"account": "user9@wings-hr.cn", "password": "bad"},
            headers={"X-Forwarded-For": "198.51.100.7"},
        )
        _assert_429_with_retry_after(blocked_ip, 55)

        # 不同 IP 独立计数，不受已触发限流 IP 的影响
        other_ip = await client.post(
            "/api/v1/auth/login",
            json={"account": "other@wings-hr.cn", "password": "bad"},
            headers={"X-Forwarded-For": "198.51.100.8"},
        )
        assert other_ip.status_code == 401


@pytest.mark.asyncio
async def test_login_ignores_spoofed_forwarded_for_when_untrusted(
    t2_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """默认不信任 X-Forwarded-For 时，伪造代理头无法绕过 IP 限流。"""
    db_url, session_factory = t2_db
    clock = _MutableClock(datetime(2026, 5, 1, 10, 5, 0, tzinfo=UTC))
    limiter = RateLimiter(
        session_factory=session_factory,
        policies=RateLimitPolicies(
            login_ip=RateLimitRule(limit=2, window_seconds=60),
            login_account=RateLimitRule(limit=10, window_seconds=60),
        ),
        clock=clock,
    )
    app = _make_rate_limit_app(db_url, limiter=limiter, trust_proxy_headers=False)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        for idx in range(2):
            resp = await client.post(
                "/api/v1/auth/login",
                json={"account": f"spoof{idx}@wings-hr.cn", "password": "bad"},
                headers={"X-Forwarded-For": f"10.0.0.{idx + 1}"},
            )
            assert resp.status_code == 401
        blocked = await client.post(
            "/api/v1/auth/login",
            json={"account": "spoof2@wings-hr.cn", "password": "bad"},
            headers={"X-Forwarded-For": "10.0.0.99"},
        )
        _assert_429_with_retry_after(blocked, 60)


@pytest.mark.asyncio
async def test_event_ingest_rate_limit_returns_429_without_polluting_idempotency_ledger(
    t2_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证工单消息与合规预审单事件接入限流超限返回 429 且不写入 ingested_events 幂等表。"""
    db_url, session_factory = t2_db
    async with session_factory() as session, session.begin():
        await reset_sandbox_ledger(session)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        worker_row = conn.execute("SELECT worker_code FROM public.workers LIMIT 1").fetchone()
        client_row = conn.execute("SELECT client_code FROM public.clients LIMIT 1").fetchone()
        assert worker_row is not None and client_row is not None
        worker_code = str(worker_row[0])
        client_code = str(client_row[0])

    clock = _MutableClock(datetime(2026, 5, 1, 10, 10, 10, tzinfo=UTC))
    limiter = RateLimiter(
        session_factory=session_factory,
        policies=RateLimitPolicies(
            event_ingest=RateLimitRule(limit=1, window_seconds=60),
        ),
        clock=clock,
    )
    app = _make_rate_limit_app(db_url, limiter=limiter)

    blocked_tkt_event_id = "evt-t2-tkt-blocked"
    blocked_cr_event_id = "evt-t2-cr-blocked"
    occurred_at = "2026-05-01T10:10:10Z"

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        # ticket-messages：第 1 次通过限流（deferred 仅落库不依赖复杂 LLM 响应），第 2 次 429
        tkt_ok = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": "evt-t2-tkt-ok",
                "worker_code": worker_code,
                "content": "想确认一下上个月的考勤工时。",
                "occurred_at": occurred_at,
                "execution": "deferred",
            },
        )
        assert tkt_ok.status_code in (200, 202)
        tkt_429 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": blocked_tkt_event_id,
                "worker_code": worker_code,
                "content": "重试风暴消息",
                "occurred_at": occurred_at,
                "execution": "deferred",
            },
        )
        _assert_429_with_retry_after(tkt_429, 50)

        # compliance-reviews：独立限流桶，第 1 次放行，第 2 次 429
        cr_ok = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": "evt-t2-cr-ok",
                "client_code": client_code,
                "review_type": "job_posting",
                "target_text": "招聘夜班分拣员，按小时合规结算。",
                "occurred_at": occurred_at,
                "execution": "deferred",
            },
        )
        assert cr_ok.status_code in (200, 202)
        cr_429 = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": blocked_cr_event_id,
                "client_code": client_code,
                "review_type": "job_posting",
                "target_text": "风暴重试预审单",
                "occurred_at": occurred_at,
                "execution": "deferred",
            },
        )
        _assert_429_with_retry_after(cr_429, 50)

    # 校验被限流拦截的事件绝不污染 ingested_events 幂等台账
    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        blocked_rows = conn.execute(
            "SELECT event_id FROM public.ingested_events WHERE event_id = ANY(%s)",
            ([blocked_tkt_event_id, blocked_cr_event_id],),
        ).fetchall()
        assert blocked_rows == []

    # 推进窗口后，之前被拦截的事件可正常接入
    clock.advance(55)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        recovered = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": blocked_tkt_event_id,
                "worker_code": worker_code,
                "content": "恢复后重发消息",
                "occurred_at": occurred_at,
                "execution": "deferred",
            },
        )
        assert recovered.status_code in (200, 202)


@pytest.mark.asyncio
async def test_workspace_and_copilot_message_rate_limit_and_upload_slot(
    t2_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证单员工每分钟发消息限流覆盖同步与流式接口，且预留附件上传限流槽位可用。"""
    db_url, session_factory = t2_db
    clock = _MutableClock(datetime(2026, 5, 1, 10, 20, 30, tzinfo=UTC))
    limiter = RateLimiter(
        session_factory=session_factory,
        policies=RateLimitPolicies(
            staff_message=RateLimitRule(limit=2, window_seconds=60),
            staff_upload=RateLimitRule(limit=1, window_seconds=60),
        ),
        clock=clock,
    )
    app = _make_rate_limit_app(db_url, limiter=limiter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as cs_client:
        login_resp = await cs_client.post(
            "/api/v1/auth/login",
            json={"account": "lin.xiao@wings-hr.cn", "password": "wings-staff-123"},
        )
        assert login_resp.status_code == 200

        create_resp = await cs_client.post("/api/v1/workspace/threads", json={"title": "限流测试"})
        assert create_resp.status_code == 201
        thread_id = create_resp.json()["id"]

        # 前 2 次通过（分别走 copilot 同步消息与 copilot 流式消息，消耗 STAFF-CS-001 限额）
        m1 = await cs_client.post(
            f"/api/v1/workspace/copilot/{thread_id}/messages",
            json={"content": "查询规则"},
        )
        assert m1.status_code == 200
        m2 = await cs_client.post(
            f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            json={"content": "继续查询"},
        )
        assert m2.status_code == 200

        # 其余全部同步与 SSE 流式发消息接口均共享同一员工限流桶，立即返回 429 + Retry-After
        for path in (
            f"/api/v1/workspace/copilot/{thread_id}/messages",
            f"/api/v1/workspace/copilot/{thread_id}/messages/stream",
            "/api/v1/workspace/threads/messages/stream",
            f"/api/v1/workspace/threads/{thread_id}/messages",
            f"/api/v1/workspace/threads/{thread_id}/messages/stream",
        ):
            blocked = await cs_client.post(path, json={"content": "超限消息"})
            _assert_429_with_retry_after(blocked, 30)

    # 另一员工（STAFF-CR-001）使用独立限流桶，不受影响
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as cr_client:
        login_cr = await cr_client.post(
            "/api/v1/auth/login",
            json={"account": "chen.mo@wings-hr.cn", "password": "wings-risk-123"},
        )
        assert login_cr.status_code == 200
        cr_thread = await cr_client.post("/api/v1/workspace/threads", json={"title": "风控测试"})
        assert cr_thread.status_code == 201
        cr_msg = await cr_client.post(
            f"/api/v1/workspace/copilot/{cr_thread.json()['id']}/messages",
            json={"content": "正常查询"},
        )
        assert cr_msg.status_code == 200

    # 预留的附件上传限流策略槽位验证
    await limiter.enforce_staff_upload(staff_id="STAFF-CS-001")
    with pytest.raises(TooManyRequestsError) as exc_info:
        await limiter.enforce_staff_upload(staff_id="STAFF-CS-001")
    assert exc_info.value.retry_after_seconds == 30


@pytest.mark.asyncio
async def test_rate_limit_buckets_ttl_cleanup_removes_only_expired_rows(
    t2_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证平台 TTL 清理任务仅删除过期限流桶，保留活跃窗口桶，且支持 dry-run。"""
    from wings.platform.agent_runtime import run_ttl_cleanup

    db_url, session_factory = t2_db
    clock = _MutableClock(datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC))
    limiter = RateLimiter(
        session_factory=session_factory,
        policies=RateLimitPolicies(login_ip=RateLimitRule(limit=5, window_seconds=60)),
        clock=clock,
    )

    # 在 12:00 写入过期桶（expires_at = 12:01）
    await limiter.enforce_login(client_ip="192.0.2.1", account="old@wings-hr.cn")
    # 推进 2 小时到 14:00 写入新鲜桶（expires_at = 14:01）
    clock.advance(7200)
    await limiter.enforce_login(client_ip="192.0.2.2", account="fresh@wings-hr.cn")

    # dry-run：以 14:00 和默认 1h 宽限期（cutoff = 13:00）统计，仅命中 2 条旧桶（ip+account）
    dry_report = run_ttl_cleanup(
        db_url,
        targets=["rate_limit_buckets"],
        rate_limit_buckets_retention_hours=1.0,
        dry_run=True,
        now_utc=clock(),
    )
    assert dry_report.rate_limit_buckets is not None
    assert dry_report.rate_limit_buckets.dry_run is True
    assert dry_report.rate_limit_buckets.deleted_rows == 2

    # 真实清理
    real_report = run_ttl_cleanup(
        db_url,
        targets=["rate_limit_buckets"],
        rate_limit_buckets_retention_hours=1.0,
        dry_run=False,
        now_utc=clock(),
    )
    assert real_report.rate_limit_buckets is not None
    assert real_report.rate_limit_buckets.deleted_rows == 2

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        remaining = {
            r[0]
            for r in conn.execute(
                "SELECT bucket_key FROM public.platform_rate_limit_buckets"
            ).fetchall()
        }
        assert remaining == {
            "login:ip:192.0.2.2",
            "login:account:fresh@wings-hr.cn",
        }
