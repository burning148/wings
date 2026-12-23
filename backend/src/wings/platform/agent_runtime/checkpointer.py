"""严格隔离于 PostgreSQL `langgraph` Schema 的 AsyncPostgresSaver 检查点（ADR-0003）。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection, Connection, sql
from psycopg.rows import DictRow, dict_row
from psycopg_pool import AsyncConnectionPool


def to_libpq_dsn(database_url: str) -> str:
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+psycopg://")
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+asyncpg://")
    return database_url


def ensure_langgraph_checkpointer_setup_sync(
    database_url: str,
    *,
    schema: str = "langgraph",
) -> None:
    """在隔离的 PostgreSQL Schema 中幂等初始化 LangGraph 检查点表（须在咨询锁内调用）。"""
    dsn = to_libpq_dsn(database_url)
    with Connection.connect(dsn, autocommit=True) as init_conn:
        init_conn.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema))
        )

    with Connection[DictRow].connect(
        dsn,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options=f"-c search_path={schema}",
    ) as conn:
        saver = PostgresSaver(conn=conn)
        saver.setup()


def create_checkpointer_pool(
    database_url: str,
    *,
    max_size: int = 4,
    min_size: int = 1,
    schema: str = "langgraph",
) -> AsyncConnectionPool[AsyncConnection[DictRow]]:
    """创建绑定到指定 Schema 的进程级共享 AsyncConnectionPool（兼容未来 PgBouncer）。

    返回的连接池处于未打开状态（open=False），调用方需在异步 lifespan 中执行
    `await pool.open()`，并在关闭时执行 `await pool.close()`。
    """
    dsn = to_libpq_dsn(database_url)
    effective_min = min(max(min_size, 0), max_size)
    return AsyncConnectionPool(
        conninfo=dsn,
        min_size=effective_min,
        max_size=max_size,
        open=False,
        connection_class=AsyncConnection[DictRow],
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": f"-c search_path={schema}",
        },
    )


@asynccontextmanager
async def open_postgres_checkpointer(
    database_url: str,
    *,
    schema: str = "langgraph",
) -> AsyncGenerator[AsyncPostgresSaver, None]:
    """打开仅绑定到 `langgraph` Schema 的临时 AsyncPostgresSaver（仅供无 lifespan 单测兜底）。

    建表初始化已收口至 `bootstrap.run_serialized_migrations` 咨询锁内，此处不执行无锁 `setup()`。
    """
    dsn = to_libpq_dsn(database_url)
    conn = await AsyncConnection[DictRow].connect(
        dsn,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options=f"-c search_path={schema}",
    )
    try:
        yield AsyncPostgresSaver(conn=conn)
    finally:
        await conn.close()
