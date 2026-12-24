"""串行化启动迁移（PostgreSQL Advisory Lock）与 ASGI 启动入口。"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from collections.abc import MutableMapping, Sequence
from pathlib import Path
from typing import Any, Literal

import psycopg
import uvicorn
from alembic import command
from alembic.config import Config

from wings.api.app import create_app
from wings.api.config import AppRole, AppSettings
from wings.api.worker import run_worker_runtime
from wings.compliance_knowledge import sync_compliance_rules_sync
from wings.platform.agent_runtime import ensure_langgraph_checkpointer_setup_sync
from wings.platform.workspace import ensure_default_staff_accounts_sync

ALEMBIC_MIGRATION_LOCK_ID: int = 7_914_623_001


def resolve_staff_seed_enabled(*, requested: bool | None, app_env: str) -> bool:
    """仅允许本地与演示环境写入默认员工账号，预发和生产环境强制禁用。"""
    if app_env in ("staging", "production"):
        return False
    return True if requested is None else requested


def resolve_alembic_ini_path() -> Path:
    """在容器运行时、当前工作目录及可编辑源码检出路径中定位 alembic.ini。"""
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
    """仅在 Alembic 中管理 'public' Schema，并显式忽略 'langgraph' Schema。"""
    if type_ == "schema":
        return name in (None, "public")
    schema_name = parent_names.get("schema_name")
    return schema_name in (None, "public")


def to_sync_psycopg_dsn(database_url: str) -> str:
    """将 SQLAlchemy PostgreSQL URL 转换为 libpq/psycopg DSN。"""
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+psycopg://")
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+asyncpg://")
    return database_url


def to_sqlalchemy_psycopg_url(database_url: str) -> str:
    """确保 SQLAlchemy URL 使用 psycopg3 驱动以执行同步 Alembic 迁移。"""
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql+asyncpg://")
    return database_url


def _acquire_advisory_lock(
    conn: psycopg.Connection[tuple[Any, ...]],
    lock_id: int,
    *,
    timeout_seconds: float = 120.0,
    poll_interval_seconds: float = 0.05,
) -> None:
    """使用非阻塞 pg_try_advisory_lock 轮询抢锁，避免等待方持有 virtualxid。

    langgraph PostgresSaver.setup() 会执行 CREATE INDEX CONCURRENTLY，
    若其他并发进程阻塞在 pg_advisory_lock() 上持有活跃事务 virtualxid，
    会与建索引操作形成三方死锁。轮询并在 autocommit 下休眠可使等待连接保持 idle。
    """
    deadline = time.monotonic() + timeout_seconds
    while True:
        row = conn.execute("SELECT pg_try_advisory_lock(%s)", (lock_id,)).fetchone()
        if row is not None and bool(row[0]):
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"Timed out after {timeout_seconds:.1f}s waiting for "
                f"migration advisory lock {lock_id}"
            )
        time.sleep(poll_interval_seconds)


def run_serialized_migrations(
    database_url: str,
    *,
    alembic_ini_path: Path | None = None,
    config_dir: Path | None = None,
    sync_rules: bool = True,
    seed_staff: bool | None = None,
    app_env: str | None = None,
    setup_checkpointer: bool = True,
    lock_id: int = ALEMBIC_MIGRATION_LOCK_ID,
    lock_timeout_seconds: float = 120.0,
) -> None:
    """串行执行迁移，并按运行环境决定是否初始化本地与演示员工账号。"""
    ini_path = alembic_ini_path or resolve_alembic_ini_path()
    sync_dsn = to_sync_psycopg_dsn(database_url)
    alembic_url = to_sqlalchemy_psycopg_url(database_url)
    effective_app_env = app_env or os.environ.get("APP_ENV", "local")
    effective_seed_staff = resolve_staff_seed_enabled(
        requested=seed_staff,
        app_env=effective_app_env,
    )

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        _acquire_advisory_lock(conn, lock_id, timeout_seconds=lock_timeout_seconds)
        try:
            alembic_cfg = Config(str(ini_path))
            alembic_cfg.set_main_option("sqlalchemy.url", alembic_url)
            command.upgrade(alembic_cfg, "head")
            if setup_checkpointer:
                ensure_langgraph_checkpointer_setup_sync(database_url)
            if sync_rules:
                sync_compliance_rules_sync(alembic_url, config_dir=config_dir)
            if effective_seed_staff:
                ensure_default_staff_accounts_sync(alembic_url)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (lock_id,))


def main(argv: Sequence[str] | None = None) -> int:
    """执行启动迁移并按需启动 ASGI 服务器。"""
    parser = argparse.ArgumentParser(description="Wings bootstrap & migration entrypoint")
    parser.add_argument(
        "--migrate-only",
        action="store_true",
        help="Run Alembic upgrade head under PostgreSQL Advisory Lock and exit.",
    )
    parser.add_argument(
        "--role",
        choices=("all", "web", "worker"),
        default=None,
        help="Runtime role: all (web+worker), web (HTTP/SSE only), or worker (jobs/scheduler).",
    )
    args = parser.parse_args(argv)

    settings = AppSettings()
    if args.role is not None:
        role_value: AppRole = args.role
        settings = settings.model_copy(update={"app_role": role_value})
        # 确保 uvicorn 派生的子进程继承同一角色配置
        os.environ["APP_ROLE"] = role_value

    run_serialized_migrations(
        settings.database_url,
        config_dir=settings.config_dir,
        app_env=settings.app_env,
    )

    if args.migrate_only:
        return 0

    if sys.platform == "win32":
        # psycopg3 异步模式在 Windows（Python 3.12）上需要 SelectorEventLoop；
        # 设置 loop="none" 可防止 uvicorn 的 asyncio_setup 将其重置为 ProactorEventLoop。
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # pyright: ignore[reportDeprecated]

    if settings.app_role == "worker":
        asyncio.run(run_worker_runtime(settings))
        return 0

    # 在派生 uvicorn 工作进程前对运行时配置执行快速失败校验
    create_app(settings)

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
