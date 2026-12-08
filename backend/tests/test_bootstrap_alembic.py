"""Behavior tests for Alembic schema isolation, Advisory Lock migrations, and live DB readiness."""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import psycopg
import pytest
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory

from wings.api.app import create_app
from wings.api.bootstrap import (
    ALEMBIC_MIGRATION_LOCK_ID,
    alembic_include_name,
    resolve_alembic_ini_path,
    run_serialized_migrations,
    to_sync_psycopg_dsn,
)
from wings.api.config import AppSettings

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)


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

    # Create a sentinel table in langgraph schema to prove Alembic never touches it
    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS langgraph")
        conn.execute("CREATE TABLE IF NOT EXISTS langgraph._t1_sentinel (id INTEGER PRIMARY KEY)")

    # Run serialized Alembic upgrade via PostgreSQL Advisory Lock (twice for idempotency)
    run_serialized_migrations(db_url)
    run_serialized_migrations(db_url)

    with psycopg.connect(sync_dsn) as conn:
        # 1. pg_trgm extension must be enabled
        trgm = conn.execute("SELECT extname FROM pg_extension WHERE extname = 'pg_trgm'").fetchone()
        assert trgm is not None and trgm[0] == "pg_trgm"

        # 2. alembic_version exists in public schema and points to current head
        expected_head = _get_expected_alembic_head()
        rev = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev is not None and rev[0] == expected_head

        # 3. langgraph schema and its table remain completely untouched
        sentinel = conn.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'langgraph' AND table_name = '_t1_sentinel'
            """
        ).fetchone()
        assert sentinel is not None and sentinel[0] == "_t1_sentinel"

        # 4. Advisory lock was cleanly released after migration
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
