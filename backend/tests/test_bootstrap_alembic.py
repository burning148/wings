"""Alembic Schema 隔离、PostgreSQL Advisory Lock 迁移与真实数据库就绪探针行为测试。"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from psycopg import conninfo, sql
from sqlalchemy.engine import make_url

from wings.api.app import create_app
from wings.api.bootstrap import (
    ALEMBIC_MIGRATION_LOCK_ID,
    alembic_include_name,
    resolve_alembic_ini_path,
    resolve_staff_seed_enabled,
    run_serialized_migrations,
    to_sync_psycopg_dsn,
)
from wings.api.config import AppSettings

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)


@pytest.mark.parametrize(
    ("requested", "app_env", "expected"),
    [
        (None, "local", True),
        (False, "local", False),
        (None, "demo", True),
        (None, "staging", False),
        (True, "staging", False),
        (None, "production", False),
        (True, "production", False),
    ],
)
def test_default_staff_seed_is_forced_off_in_staging_and_production(
    requested: bool | None,
    app_env: str,
    expected: bool,
) -> None:
    """预发与生产即使显式请求种子也不得创建固定密码员工。"""
    assert resolve_staff_seed_enabled(requested=requested, app_env=app_env) is expected


def _get_expected_alembic_head() -> str:
    script_dir = ScriptDirectory.from_config(AlembicConfig(str(resolve_alembic_ini_path())))
    head = script_dir.get_current_head()
    assert head is not None
    return head


def _get_eval_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _postgres_reachable(db_url: str) -> bool:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def test_alembic_include_name_manages_public_and_ignores_langgraph() -> None:
    assert alembic_include_name("public", "schema", {}) is True
    assert alembic_include_name(None, "schema", {}) is True
    assert alembic_include_name("langgraph", "schema", {}) is False
    assert alembic_include_name("pg_catalog", "schema", {}) is False

    assert alembic_include_name("tickets", "table", {"schema_name": "public"}) is True
    assert alembic_include_name("tickets", "table", {"schema_name": None}) is True
    assert alembic_include_name("checkpoints", "table", {"schema_name": "langgraph"}) is False


def test_serialized_alembic_upgrade_and_schema_isolation_on_real_wings_eval() -> None:
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL wings_eval not reachable in current environment")

    sync_dsn = to_sync_psycopg_dsn(db_url)

    # 在 langgraph schema 中创建哨兵表，证明 Alembic 迁移绝不触碰该 schema
    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS langgraph")
        conn.execute("CREATE TABLE IF NOT EXISTS langgraph._t1_sentinel (id INTEGER PRIMARY KEY)")

    # 通过 PostgreSQL Advisory Lock 串行执行 Alembic 升级（执行两次以验证幂等性）
    run_serialized_migrations(db_url)
    run_serialized_migrations(db_url)

    with psycopg.connect(sync_dsn) as conn:
        # 1. 必须已启用 pg_trgm 扩展
        trgm = conn.execute("SELECT extname FROM pg_extension WHERE extname = 'pg_trgm'").fetchone()
        assert trgm is not None and trgm[0] == "pg_trgm"

        # 2. alembic_version 位于 public schema 且指向当前 head 版本
        expected_head = _get_expected_alembic_head()
        rev = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev is not None and rev[0] == expected_head

        # 3. langgraph schema 及其表保持完全不受影响
        sentinel = conn.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'langgraph' AND table_name = '_t1_sentinel'
            """
        ).fetchone()
        assert sentinel is not None and sentinel[0] == "_t1_sentinel"

        # 4. 迁移完成后当前库的 Advisory Lock 已被干净释放（按 database 过滤避免多库并行误报）
        lock_held = conn.execute(
            """
            SELECT count(*)
            FROM pg_locks
            WHERE locktype = 'advisory'
              AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
              AND ((classid::bigint << 32) | objid::bigint) = %s
            """,
            (ALEMBIC_MIGRATION_LOCK_ID,),
        ).fetchone()
        assert lock_held is not None and lock_held[0] == 0

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS langgraph._t1_sentinel")


async def test_live_readyz_passes_against_migrated_wings_eval() -> None:
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL wings_eval not reachable in current environment")

    run_serialized_migrations(db_url)

    repo_root = Path(__file__).resolve().parents[2]
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=repo_root / "config",
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    app = create_app(settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get("/readyz")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready"
    assert body["checks"]["database"]["ok"] is True
    expected_head = _get_expected_alembic_head()
    assert expected_head in body["checks"]["database"]["detail"]
    assert body["checks"]["config"]["ok"] is True
    assert body["checks"]["model_gateway"]["ok"] is True


def test_operator_upgrade_preserves_legacy_work_and_custom_grants() -> None:
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL wings_eval 未启动")
    sync_dsn = to_sync_psycopg_dsn(db_url)
    db_name = f"wings_operator_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(sync_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db_name)))
        try:
            test_dsn = conninfo.make_conninfo(sync_dsn, dbname=db_name)
            config = AlembicConfig(str(resolve_alembic_ini_path()))
            config.set_main_option(
                "sqlalchemy.url",
                make_url(db_url)
                .set(database=db_name)
                .render_as_string(hide_password=False)
                .replace("%", "%%"),
            )
            command.upgrade(config, "20260401_0017")
            with psycopg.connect(test_dsn) as conn:
                conn.execute("""
                    INSERT INTO staff_accounts (
                        id, email, display_name, role, password_hash, created_at, updated_at
                    ) VALUES
                        ('legacy-dual', 'dual@example.org', '双角色员工', 'CaseSpecialist',
                         'test', now(), now()),
                        ('legacy-risk', 'risk@example.org', '风险审批员工', 'ComplianceReviewer',
                         'test', now(), now())
                    """)
                conn.execute("""
                    INSERT INTO roles (id, code, name, created_at, updated_at)
                    VALUES ('custom-role', 'ScopeReviewer', '自定义复核', now(), now())
                    """)
                conn.execute("""
                    INSERT INTO staff_roles (staff_id, role_id, created_at) VALUES
                        ('legacy-dual', 'ROLE-CASE-SPECIALIST', now()),
                        ('legacy-dual', 'ROLE-COMPLIANCE-REVIEWER', now()),
                        ('legacy-dual', 'custom-role', now()),
                        ('legacy-risk', 'ROLE-COMPLIANCE-REVIEWER', now())
                    """)
                conn.execute("""
                    INSERT INTO staff_data_scopes (id, staff_id, scope_type, site_id, created_at)
                    VALUES ('legacy-scope', 'legacy-dual', 'site', 'authorized-site', now())
                    """)
                conn.execute("""
                    INSERT INTO disposition_plans (
                        id, entity_type, entity_id, turn_no, risk_level, intent, summary,
                        proposed_reply, idempotency_key, created_at
                    ) VALUES (
                        'legacy-plan', 'Ticket', 'legacy-ticket', 1, 'high', 'review',
                        '历史方案', '历史答复', 'legacy-plan-key', now()
                    )
                    """)
                conn.execute("""
                    INSERT INTO approval_requests (
                        id, entity_type, entity_id, turn_no, disposition_plan_id, status,
                        risk_level, assigned_role, decided_by_role, decision_note, due_at,
                        idempotency_key, created_at, updated_at, required_permission
                    ) VALUES (
                        'legacy-approval', 'Ticket', 'legacy-ticket', 1, 'legacy-plan', 'approved',
                        'high', 'ComplianceReviewer', 'CaseSpecialist', '历史审批说明',
                        now(), 'legacy-approval-key', now(), now(), 'approval:risk:high'
                    )
                    """)
                conn.execute("""
                    INSERT INTO work_threads (
                        id, category, owner_staff_id, assigned_role, title, subtitle, status,
                        risk_level, created_at, updated_at
                    ) VALUES (
                        'legacy-thread', 'Ticket', 'legacy-dual', 'ComplianceReviewer',
                        '历史会话', '摘要', 'escalated', 'high', now(), now()
                    )
                    """)
            command.upgrade(config, "head")
            with psycopg.connect(test_dsn) as conn:
                assert conn.execute("""
                    SELECT sa.role, array_agg(r.code ORDER BY r.code)
                    FROM staff_accounts sa
                    JOIN staff_roles sr ON sr.staff_id = sa.id
                    JOIN roles r ON r.id = sr.role_id
                    GROUP BY sa.id ORDER BY sa.id
                    """).fetchall() == [
                    ("Operator", ["Operator", "ScopeReviewer"]),
                    ("Operator", ["Operator"]),
                ]
                assert conn.execute("""
                    SELECT assigned_role, decided_by_role, decision_note, required_permission
                    FROM approval_requests WHERE id = 'legacy-approval'
                    """).fetchone() == (
                    "Operator",
                    "Operator",
                    "历史审批说明",
                    "approval:risk:high",
                )
                assert conn.execute("""
                    SELECT owner_staff_id, assigned_role, title, status
                    FROM work_threads WHERE id = 'legacy-thread'
                    """).fetchone() == ("legacy-dual", "Operator", "历史会话", "pending")
                assert conn.execute("""
                    SELECT site_id FROM staff_data_scopes WHERE id = 'legacy-scope'
                    """).fetchone() == ("authorized-site",)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(db_name)))
