"""Spec 1A-T1（#58）：连接池硬预算、Checkpointer 共享池化、探针复用与跨实例恢复测试。"""

from __future__ import annotations

import asyncio
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import httpx
import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from wings.api.app import create_app
from wings.api.bootstrap import (
    ALEMBIC_MIGRATION_LOCK_ID,
    run_serialized_migrations,
    to_sync_psycopg_dsn,
)
from wings.api.config import AppSettings
from wings.api.probes import ReadinessCheckResult, ReadinessReport
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
)
from wings.domain_ledger import reset_sandbox_ledger
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
)
from wings.shared import ActorRole, ApprovalStatus, ConfigurationError, TicketStatus

DEFAULT_TEST_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1a_t1"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"
# pydantic-settings 运行时支持 `_env_file`，但静态签名未暴露该初始化参数
_NO_ENV_FILE: dict[str, Any] = {"_env_file": None}


def _get_test_db_url() -> str:
    return (
        os.environ.get("DATABASE_URL")
        or os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or DEFAULT_TEST_DB_URL
    )


class _AlwaysReadyProbe:
    async def check(self) -> ReadinessReport:
        return ReadinessReport(
            ready=True,
            checks={"database": ReadinessCheckResult(ok=True, detail="stub")},
        )


def test_connection_pool_budget_defaults_and_env_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in (
        "APP_WORKERS",
        "DB_POOL_SIZE",
        "DB_MAX_OVERFLOW",
        "CHECKPOINTER_POOL_MAX_SIZE",
        "DB_MAX_CONNECTIONS",
        "LISTEN_DATABASE_URL",
        "REQUIRE_PGVECTOR",
    ):
        monkeypatch.delenv(key, raising=False)

    defaults = AppSettings(**_NO_ENV_FILE, app_env="local", config_dir=CONFIG_DIR)
    assert defaults.db_pool_size == 6
    assert defaults.db_max_overflow == 4
    assert defaults.checkpointer_pool_max_size == 4
    assert defaults.db_max_connections == 200
    assert defaults.listen_database_url is None
    assert defaults.require_pgvector is False
    assert defaults.connections_per_worker_peak == 15
    assert defaults.total_connection_budget == 15
    assert defaults.effective_listen_database_url == defaults.database_url

    # 4 Worker 默认合计峰值 60 连接（<= 200）
    four_workers = AppSettings(
        **_NO_ENV_FILE,
        app_env="local",
        app_workers=4,
        config_dir=CONFIG_DIR,
    )
    assert four_workers.total_connection_budget == 60
    assert four_workers.validate_connection_pool_budget() == 60

    monkeypatch.setenv("APP_WORKERS", "2")
    monkeypatch.setenv("DB_POOL_SIZE", "8")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "2")
    monkeypatch.setenv("CHECKPOINTER_POOL_MAX_SIZE", "5")
    monkeypatch.setenv("DB_MAX_CONNECTIONS", "120")
    monkeypatch.setenv(
        "LISTEN_DATABASE_URL",
        "postgresql+psycopg://wings:pwd@127.0.0.1:5433/wings_direct",
    )
    monkeypatch.setenv("REQUIRE_PGVECTOR", "true")

    overridden = AppSettings(**_NO_ENV_FILE, app_env="local", config_dir=CONFIG_DIR)
    assert overridden.app_workers == 2
    assert overridden.db_pool_size == 8
    assert overridden.db_max_overflow == 2
    assert overridden.checkpointer_pool_max_size == 5
    assert overridden.db_max_connections == 120
    assert overridden.connections_per_worker_peak == 16
    assert overridden.total_connection_budget == 32
    assert (
        overridden.effective_listen_database_url
        == "postgresql+psycopg://wings:pwd@127.0.0.1:5433/wings_direct"
    )
    assert overridden.require_pgvector is True


def test_create_app_fails_fast_on_connection_budget_overflow_or_invalid_config() -> None:
    # 4 Worker * (30 + 20 + 10 + 1) = 244 > 200 -> 抛 ConfigurationError
    with pytest.raises(ConfigurationError, match=r"budget|connection|max_connections"):
        create_app(
            AppSettings(
                **_NO_ENV_FILE,
                app_env="local",
                app_workers=4,
                db_pool_size=30,
                db_max_overflow=20,
                checkpointer_pool_max_size=10,
                db_max_connections=200,
                config_dir=CONFIG_DIR,
                frontend_dist_dir=None,
                use_fake_provider=True,
            ),
            readiness_probe=_AlwaysReadyProbe(),
        )

    # 非法连接池参数均应快速失败
    invalid_cases: list[dict[str, int]] = [
        {"app_workers": 0},
        {"db_pool_size": 0},
        {"db_max_overflow": -1},
        {"checkpointer_pool_max_size": 0},
        {"db_max_connections": 0},
    ]
    for overrides in invalid_cases:
        with pytest.raises(ConfigurationError):
            create_app(
                # pydantic-settings 运行时支持 `_env_file`，但静态签名未暴露该初始化参数
                AppSettings(
                    _env_file=None,  # pyright: ignore[reportCallIssue]
                    app_env="local",
                    config_dir=CONFIG_DIR,
                    frontend_dist_dir=None,
                    use_fake_provider=True,
                    **overrides,
                ),
                readiness_probe=_AlwaysReadyProbe(),
            )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL test database not reachable: {exc}")


def test_run_serialized_migrations_initializes_langgraph_schema_concurrently_and_idempotently() -> (
    None
):
    """多并发启动调用 run_serialized_migrations 必须在咨询锁内幂等初始化 langgraph 表。"""
    db_url = _get_test_db_url()
    _require_postgres(db_url)
    sync_dsn = to_sync_psycopg_dsn(db_url)

    # 先清理既有 langgraph 检出表以模拟全新数据库并发启动竞态
    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS langgraph CASCADE")

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = [
            executor.submit(
                run_serialized_migrations,
                db_url,
                config_dir=CONFIG_DIR,
            )
            for _ in range(4)
        ]
        for fut in futures:
            fut.result()

    with psycopg.connect(sync_dsn) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'langgraph'
                """
            ).fetchall()
        }
        assert {
            "checkpoint_migrations",
            "checkpoints",
            "checkpoint_blobs",
            "checkpoint_writes",
        }.issubset(tables)

        lock_held = conn.execute(
            """
            SELECT count(*)
            FROM pg_locks
            WHERE locktype = 'advisory'
              AND ((classid::bigint << 32) | objid::bigint) = %s
            """,
            (ALEMBIC_MIGRATION_LOCK_ID,),
        ).fetchone()
        assert lock_held is not None and lock_held[0] == 0


def _medium_empty_shift_script() -> list[ScriptedResponse]:
    return [
        ScriptedResponse(
            tool_calls=[
                ToolCall(
                    id="tc_med_1",
                    name="get_worker_shift_attendance",
                    arguments={"date_from": "2026-01-01", "date_to": "2026-01-03"},
                )
            ],
            usage=TokenUsage(input_tokens=150, output_tokens=50),
        ),
        ScriptedResponse(
            content=json.dumps(
                {
                    "intent": "missing_shift_inquiry",
                    "risk_level": "medium",
                    "summary": "查询区间内无班次记录，需人工复核补录。",
                    "proposed_reply": "系统暂未查询到您1月2日的班次记录，已转人工专员进一步核对。",
                    "citations": [],
                    "reconcile_action": {
                        "action": "manual_shift_audit",
                        "shift_date": "2026-01-02",
                    },
                },
                ensure_ascii=False,
            ),
            usage=TokenUsage(input_tokens=200, output_tokens=70),
        ),
    ]


async def _reset_sandbox_db(db_url: str) -> None:
    run_serialized_migrations(db_url, config_dir=CONFIG_DIR)
    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(AgentRunTraceRecord))
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(OutboundMessageRecord))
            await reset_sandbox_ledger(session)
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
    finally:
        await engine.dispose()


async def test_lifespan_manages_shared_checkpointer_pool_and_releases_on_shutdown() -> None:
    """lifespan 必须创建并管理进程级共享 AsyncConnectionPool 与 AsyncPostgresSaver。"""
    db_url = _get_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, config_dir=CONFIG_DIR)

    settings = AppSettings(
        **_NO_ENV_FILE,
        app_env="local",
        database_url=db_url,
        db_pool_size=6,
        db_max_overflow=4,
        checkpointer_pool_max_size=4,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    app = create_app(settings)

    async with app.router.lifespan_context(app):
        pool: Any = app.state.checkpointer_pool
        saver: Any = app.state.checkpointer
        assert isinstance(pool, AsyncConnectionPool)
        assert not pool.closed
        assert pool.max_size == 4
        pool_kwargs = pool.kwargs
        assert isinstance(pool_kwargs, dict)
        typed_pool_kwargs = cast(dict[str, Any], pool_kwargs)
        assert typed_pool_kwargs.get("autocommit") is True
        assert typed_pool_kwargs.get("prepare_threshold") == 0
        assert typed_pool_kwargs.get("row_factory") is dict_row
        assert typed_pool_kwargs.get("options") == "-c search_path=langgraph"
        assert isinstance(saver, AsyncPostgresSaver)
        assert saver.conn is pool
        assert app.state.draining is False
        assert app.state.db_engine is not None

        # 验证从共享池借用连接确实绑定于 langgraph Schema
        typed_pool = cast(AsyncConnectionPool[psycopg.AsyncConnection[DictRow]], pool)
        async with typed_pool.connection() as conn:
            row = await (await conn.execute("SHOW search_path")).fetchone()
            assert row is not None
            assert row["search_path"] == "langgraph"

    assert pool.closed is True
    assert app.state.draining is True


async def test_concurrent_workflows_and_cross_instance_interrupt_resume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """共享 Checkpointer 池支持并发工作流执行，且 interrupt() 审批可跨应用实例无损恢复。"""
    db_url = _get_test_db_url()
    _require_postgres(db_url)
    await _reset_sandbox_db(db_url)

    # 运行期内严禁再调用无锁 AsyncPostgresSaver.setup() 或临时 open_postgres_checkpointer
    async def _forbid_setup(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("workflow must not call unlocked AsyncPostgresSaver.setup()")

    monkeypatch.setattr(AsyncPostgresSaver, "setup", _forbid_setup)

    async def _forbid_per_request_checkpointer(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("workflow must reuse injected checkpointer instead of connecting")

    import wings.verticals.tickets.workflow as ticket_workflow_mod

    monkeypatch.setattr(
        ticket_workflow_mod,
        "open_postgres_checkpointer",
        _forbid_per_request_checkpointer,
    )

    adapter_a = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[*_medium_empty_shift_script(), *_medium_empty_shift_script()],
    )
    adapter_b = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[],
    )
    settings = AppSettings(
        **_NO_ENV_FILE,
        app_env="local",
        database_url=db_url,
        checkpointer_pool_max_size=4,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    app_a = create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter_a,
            ProviderName.GOOGLE_GEMINI: adapter_a,
        },
        telemetry_exporter=InMemoryTelemetryExporter(),
    )
    app_b = create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter_b,
            ProviderName.GOOGLE_GEMINI: adapter_b,
        },
        telemetry_exporter=InMemoryTelemetryExporter(),
    )

    async with app_a.router.lifespan_context(app_a), app_b.router.lifespan_context(app_b):
        assert app_a.state.checkpointer_pool is not app_b.state.checkpointer_pool

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_a), base_url="http://app-a"
        ) as client_a:
            # 并发触发两条进入 interrupt() 的工作流，验证共享连接池并发安全
            resp1, resp2 = await asyncio.gather(
                client_a.post(
                    "/api/v1/events/ticket-messages",
                    json={
                        "event_id": "evt-t1-concurrent-1",
                        "worker_code": "WK-SH-006",
                        "content": "1月2日我明明干了班次，怎么系统漏单查不到记录也没发工资？",
                        "occurred_at": "2026-04-15T10:15:00Z",
                        "execution": "sync",
                    },
                ),
                client_a.post(
                    "/api/v1/events/ticket-messages",
                    json={
                        "event_id": "evt-t1-concurrent-2",
                        "worker_code": "WK-SH-006",
                        "content": "我1月2日另一个班次也没记录，请核对。",
                        "occurred_at": "2026-04-15T10:16:00Z",
                        "execution": "sync",
                    },
                ),
            )

        assert resp1.status_code == 200
        assert resp2.status_code == 200
        body1 = resp1.json()
        body2 = resp2.json()
        assert body1["status"] == TicketStatus.PENDING_APPROVAL.value
        assert body2["status"] == TicketStatus.PENDING_APPROVAL.value
        assert body1["approval_request_id"] is not None
        assert body2["approval_request_id"] is not None

        # 在另一个独立应用实例 app_b 上恢复审批，且零 LLM 调用
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_b), base_url="http://app-b"
        ) as client_b:
            login_resp = await client_b.post(
                "/api/v1/auth/login",
                json={"account": "lin.xiao@wings-hr.cn", "password": "wings-staff-123"},
            )
            assert login_resp.status_code == 200
            resume_resp = await client_b.post(
                f"/api/v1/approvals/{body1['approval_request_id']}/actions",
                headers={"X-Wings-Actor-Role": ActorRole.CASE_SPECIALIST.value},
                json={"action": "approve", "decision_note": "跨实例恢复审批"},
            )

        assert resume_resp.status_code == 200
        resumed = resume_resp.json()
        assert resumed["approval_status"] == ApprovalStatus.APPROVED.value
        assert resumed["entity_status"] == TicketStatus.RESOLVED.value
        assert len(adapter_b.recorded_invocations) == 0


async def test_readyz_reuses_shared_engine_and_supports_draining_and_require_pgvector(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """/readyz 复用共享引擎、排水态立即返回 503、默认不要求 pgvector 且开启时强校验。"""
    db_url = _get_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, config_dir=CONFIG_DIR)

    import wings.api.probes as probes_mod

    # 禁止 probes 模块创建或销毁临时引擎
    def _forbid_create_engine(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("DatabaseReadinessProbe must not create a temporary AsyncEngine")

    if hasattr(probes_mod, "create_async_engine"):
        monkeypatch.setattr(probes_mod, "create_async_engine", _forbid_create_engine)

    # 1. 默认 require_pgvector=False 在 postgres:16-alpine 上就绪且多次请求复用同一引擎
    settings_default = AppSettings(
        **_NO_ENV_FILE,
        app_env="local",
        database_url=db_url,
        require_pgvector=False,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    app = create_app(settings_default)

    async with app.router.lifespan_context(app):
        engine: AsyncEngine = app.state.db_engine
        dispose_calls = 0
        original_class_dispose = AsyncEngine.dispose

        async def _tracking_dispose(self: AsyncEngine, *args: Any, **kwargs: Any) -> None:
            nonlocal dispose_calls
            if self is engine:
                dispose_calls += 1
            await original_class_dispose(self, *args, **kwargs)

        monkeypatch.setattr(AsyncEngine, "dispose", _tracking_dispose)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r1 = await client.get("/readyz")
            r2 = await client.get("/readyz")
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert r1.json()["status"] == "ready"
            assert r1.json()["checks"]["database"]["ok"] is True
            assert r1.json()["checks"]["pgvector"]["ok"] is True
            assert dispose_calls == 0

            # 2. 进入 draining 排水态：/readyz 立即返回 503，/healthz 保持 200
            app.state.draining = True
            drain_readyz = await client.get("/readyz")
            drain_healthz = await client.get("/healthz")
            assert drain_readyz.status_code == 503
            assert drain_readyz.json()["status"] == "not_ready"
            assert "draining" in drain_readyz.json()["checks"]["lifecycle"]["detail"]
            assert drain_healthz.status_code == 200
            assert drain_healthz.json()["status"] == "ok"

        app.state.draining = False
        monkeypatch.setattr(AsyncEngine, "dispose", original_class_dispose)

    # 3. 开启 REQUIRE_PGVECTOR=True 时，若扩展未安装则 /readyz 返回 503
    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        has_vector = (
            conn.execute("SELECT 1 FROM pg_extension WHERE extname = 'vector'").fetchone()
            is not None
        )

    settings_vec = AppSettings(
        **_NO_ENV_FILE,
        app_env="local",
        database_url=db_url,
        require_pgvector=True,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    app_vec = create_app(settings_vec)
    async with (
        app_vec.router.lifespan_context(app_vec),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_vec), base_url="http://testserver"
        ) as client_vec,
    ):
        vec_resp = await client_vec.get("/readyz")

    if has_vector:
        assert vec_resp.status_code == 200
        assert vec_resp.json()["checks"]["pgvector"]["ok"] is True
    else:
        assert vec_resp.status_code == 503
        assert vec_resp.json()["status"] == "not_ready"
        assert vec_resp.json()["checks"]["pgvector"]["ok"] is False
        assert "pgvector" in vec_resp.json()["checks"]["pgvector"]["detail"]
