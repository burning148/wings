"""严格隔离于 PostgreSQL `langgraph` Schema 的 AsyncPostgresSaver 检查点（ADR-0003）。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg import AsyncConnection, sql
from psycopg.rows import DictRow, dict_row


def to_libpq_dsn(database_url: str) -> str:
    if database_url.startswith("postgresql+psycopg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+psycopg://")
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + database_url.removeprefix("postgresql+asyncpg://")
    return database_url


@asynccontextmanager
async def open_postgres_checkpointer(
    database_url: str,
    *,
    schema: str = "langgraph",
) -> AsyncGenerator[AsyncPostgresSaver, None]:
    """打开仅绑定到 `langgraph` PostgreSQL Schema 的 AsyncPostgresSaver。"""
    dsn = to_libpq_dsn(database_url)

    # 确保专用 Schema 存在且不触及 `public` Schema
    async with await AsyncConnection.connect(dsn, autocommit=True) as init_conn:
        await init_conn.execute(
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema))
        )

    conn = await AsyncConnection[DictRow].connect(
        dsn,
        autocommit=True,
        prepare_threshold=0,
        row_factory=dict_row,
        options=f"-c search_path={schema}",
    )
    try:
        saver = AsyncPostgresSaver(conn=conn)
        await saver.setup()
        yield saver
    finally:
        await conn.close()
