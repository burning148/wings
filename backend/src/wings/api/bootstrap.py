"""Serialized startup migration (PostgreSQL Advisory Lock) and ASGI entrypoint."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections.abc import MutableMapping, Sequence
from pathlib import Path
from typing import Literal

import psycopg
import uvicorn
from alembic import command
from alembic.config import Config

from wings.api.app import create_app
from wings.api.config import AppSettings
from wings.compliance_knowledge import sync_compliance_rules_sync
from wings.platform.workspace import ensure_default_staff_accounts_sync

ALEMBIC_MIGRATION_LOCK_ID: int = 7_914_623_001


def resolve_alembic_ini_path() -> Path:
    """Locate alembic.ini across container runtime, cwd, and editable source checkout."""
    env_override = os.environ.get("ALEMBIC_INI_PATH")
    if env_override:
        return Path(env_override)
    cwd_candidate = Path.cwd() / "alembic.ini"
    if cwd_candidate.is_file():
        return cwd_candidate
    return Path(__file__).resolve().parents[3] / "alembic.ini"


def alembic_include_name(
    name: str | None,
    type_: Literal[
        "schema",
        "table",
        "column",
        "index",
        "unique_constraint",
        "foreign_key_constraint",
    ]
    | str,
    parent_names: MutableMapping[str, str | None],
) -> bool:
    """Manage only the 'public' schema in Alembic and explicitly ignore 'langgraph'."""
    if type_ == "schema":
        return name in (None, "public")
    schema_name = parent_names.get("schema_name")
    return schema_name in (None, "public")


def to_sync_psycopg_dsn(database_url: str) -> str:
    """Convert SQLAlchemy PostgreSQL URL to a libpq/psycopg DSN."""
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+psycopg://")
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+asyncpg://")
    return database_url


def to_sqlalchemy_psycopg_url(database_url: str) -> str:
    """Ensure SQLAlchemy URL uses psycopg3 driver for sync Alembic migrations."""
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql+asyncpg://")
    return database_url


def run_serialized_migrations(
    database_url: str,
    *,
    alembic_ini_path: Path | None = None,
    config_dir: Path | None = None,
    sync_rules: bool = True,
    seed_staff: bool = True,
    lock_id: int = ALEMBIC_MIGRATION_LOCK_ID,
) -> None:
    """Acquire a PostgreSQL advisory lock, run `alembic upgrade head`, sync rules, and release."""
    ini_path = alembic_ini_path or resolve_alembic_ini_path()
    sync_dsn = to_sync_psycopg_dsn(database_url)
    alembic_url = to_sqlalchemy_psycopg_url(database_url)

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (lock_id,))
        try:
            alembic_cfg = Config(str(ini_path))
            alembic_cfg.set_main_option("sqlalchemy.url", alembic_url)
            command.upgrade(alembic_cfg, "head")
            if sync_rules:
                sync_compliance_rules_sync(alembic_url, config_dir=config_dir)
            if seed_staff:
                ensure_default_staff_accounts_sync(alembic_url)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (lock_id,))


def main(argv: Sequence[str] | None = None) -> int:
    """Run startup migrations and optionally launch the ASGI server."""
    parser = argparse.ArgumentParser(description="Wings bootstrap & migration entrypoint")
    parser.add_argument(
        "--migrate-only",
        action="store_true",
        help="Run Alembic upgrade head under PostgreSQL Advisory Lock and exit.",
    )
    args = parser.parse_args(argv)

    settings = AppSettings()
    run_serialized_migrations(settings.database_url, config_dir=settings.config_dir)

    if args.migrate_only:
        return 0

    # Fail-Fast validation of runtime configuration before spawning uvicorn workers
    create_app(settings)

    if sys.platform == "win32":
        # psycopg3 async requires SelectorEventLoop on Windows (Python 3.12);
        # loop="none" prevents uvicorn's asyncio_setup from resetting ProactorEventLoop.
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # pyright: ignore[reportDeprecated]

    uvicorn.run(
        "wings.api.app:create_app",
        factory=True,
        host=settings.app_host,
        port=settings.app_port,
        workers=settings.app_workers,
        loop="none" if sys.platform == "win32" else "auto",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
