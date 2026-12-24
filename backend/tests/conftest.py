"""共享 pytest fixture，包含适用于 psycopg3 异步模式的 Windows SelectorEventLoop 策略。"""

from __future__ import annotations

import asyncio
import os
import sys

import psycopg
import pytest

from wings.api.bootstrap import to_sync_psycopg_dsn

# 防止本地 .env 中的 ARK_MODEL_OVERRIDE 干扰确定性分级路由与成本测试。
os.environ.setdefault("ARK_MODEL_OVERRIDE", " ")

if sys.platform == "win32":
    # psycopg3 异步模式在 Windows（Python 3.12）上依赖 SelectorEventLoop
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # pyright: ignore[reportDeprecated]


@pytest.fixture(autouse=True)
def _isolate_rate_limit_buckets() -> None:
    """在用例间清空 PostgreSQL 限流窗口桶，避免跨测试共享同一 60s 登录/消息配额。"""
    db_url = (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
    )
    if not db_url:
        return
    try:
        with psycopg.connect(
            to_sync_psycopg_dsn(db_url),
            connect_timeout=1,
            autocommit=True,
        ) as conn:
            exists = conn.execute(
                """
                SELECT 1
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = 'platform_rate_limit_buckets'
                """
            ).fetchone()
            if exists is not None:
                conn.execute("DELETE FROM public.platform_rate_limit_buckets")
    except Exception:
        # 无数据库或仅运行纯单测时静默跳过
        return
