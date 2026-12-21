"""仅用于沙盒环境的 delivery_and_audit 与演示用 LangGraph 检查点清理助手。

绝不被 `domain_ledger` 导入（保持模块依赖有向无环图严格解耦）。
仅由双重门控的 `POST /api/v1/sandbox/reset` 组合根在与 `reset_sandbox_ledger` 相同的
ACID PostgreSQL 事务中调用，绝不触碰 `public.compliance_rules`。
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy import CursorResult, delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit.models import (
    AgentRunTraceRecord,
    AuditEventRecord,
    OutboundMessageRecord,
)

_LANGGRAPH_CHECKPOINT_TABLES: tuple[str, ...] = (
    "langgraph.checkpoint_writes",
    "langgraph.checkpoint_blobs",
    "langgraph.checkpoints",
)


def _cursor_rowcount(result: Any) -> int:
    cursor_res = cast(CursorResult[Any], result)
    return int(cursor_res.rowcount or 0)


async def reset_sandbox_audit_and_traces(session: AsyncSession) -> dict[str, int]:
    """清理沙盒环境的 outbound_messages、audit_events、agent_run_traces 与演示检查点。

    调用方必须持有活动事务（如 `async with session.begin():`）并强制执行
    `APP_ENV in ('local', 'demo')` 与 `ALLOW_SANDBOX_RESET=true` 双重门控守卫。
    """
    deleted_outbounds = _cursor_rowcount(await session.execute(delete(OutboundMessageRecord)))
    deleted_audits = _cursor_rowcount(await session.execute(delete(AuditEventRecord)))
    deleted_traces = _cursor_rowcount(await session.execute(delete(AgentRunTraceRecord)))

    deleted_checkpoints = 0
    for table_name in _LANGGRAPH_CHECKPOINT_TABLES:
        reg = (
            await session.execute(text("SELECT to_regclass(:tbl)"), {"tbl": table_name})
        ).scalar_one_or_none()
        if reg is not None:
            deleted_checkpoints += _cursor_rowcount(
                await session.execute(text(f"DELETE FROM {table_name}"))
            )

    return {
        "outbound_messages": deleted_outbounds,
        "audit_events": deleted_audits,
        "agent_run_traces": deleted_traces,
        "langgraph_checkpoints": deleted_checkpoints,
    }
