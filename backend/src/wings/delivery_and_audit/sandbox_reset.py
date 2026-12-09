"""Sandbox-only cleanup helper for delivery_and_audit & demo LangGraph checkpoints.

NEVER imported by `domain_ledger` (module DAG stays strictly uncoupled).
Called ONLY from the dual-gated `POST /api/v1/sandbox/reset` composition root inside the same
ACID PostgreSQL transaction as `reset_sandbox_ledger`. NEVER touches `public.compliance_rules`.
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
    """Clear sandbox outbound_messages, audit_events, agent_run_traces, and demo checkpoints.

    Caller must hold an active transaction (e.g. `async with session.begin():`) and enforce the
    dual-gate `APP_ENV in ('local', 'demo')` + `ALLOW_SANDBOX_RESET=true` guard.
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
