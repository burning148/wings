"""供受控台账冲正工具读取不可变审计事件的平台层门面（保持模块 DAG 零违例）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit.models import AuditEventRecord


@dataclass(frozen=True, slots=True)
class LedgerAuditRecordView:
    """不可变台账写入审计事件的只读视图。"""

    id: str
    entity_type: str
    entity_id: str
    event_type: str
    payload: dict[str, Any]
    created_at: datetime


async def find_ledger_write_audit_event(
    session: AsyncSession,
    audit_event_id: str,
    *,
    lock: bool = False,
) -> LedgerAuditRecordView | None:
    """按主键读取 `ledger_write_executed` 审计事件；可选行锁以串行化并发冲正。"""
    query = (
        select(AuditEventRecord)
        .where(
            AuditEventRecord.id == audit_event_id,
            AuditEventRecord.event_type == "ledger_write_executed",
        )
        .execution_options(populate_existing=True)
    )
    record = (
        await session.execute(query.with_for_update() if lock else query)
    ).scalar_one_or_none()
    if record is None:
        return None
    return LedgerAuditRecordView(
        id=record.id,
        entity_type=record.entity_type,
        entity_id=record.entity_id,
        event_type=record.event_type,
        payload=dict(record.payload or {}),
        created_at=record.created_at,
    )


async def has_audit_event_reversal(
    session: AsyncSession,
    original_audit_event_id: str,
) -> bool:
    """判断指定原审计事件是否已存在对应的冲正执行审计记录。"""
    existing = await session.scalar(
        select(AuditEventRecord.id)
        .where(
            AuditEventRecord.event_type == "ledger_write_executed",
            AuditEventRecord.payload["reversal_of_audit_event_id"].as_string()
            == original_audit_event_id,
        )
        .limit(1)
    )
    return existing is not None
