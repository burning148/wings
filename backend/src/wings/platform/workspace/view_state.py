"""轻量级账号级会话视图状态（ThreadViewState）外部唤醒模块。

本模块仅依赖 `sqlalchemy` 与 `wings.platform.workspace.models`，
严禁导入 `wings.platform.hitl` 或 `wings.platform.workspace.projection`，
以确保 `hitl` 与 `verticals` 同事务调用时不产生任何循环导入。
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import and_, or_, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from wings.platform.workspace.models import StaffThreadState, WorkThread

_ENTITY_THREAD_PREFIXES: dict[str, str] = {
    "Ticket": "tkt-",
    "ComplianceReview": "cr-",
}


def make_entity_thread_id(entity_type: str, entity_id: str) -> str:
    """按平台约定计算处置事项对应的工作会话（WorkThread）ID（零外部依赖版本）。

    保留 `Ticket` -> `tkt-`、`ComplianceReview` -> `cr-` 的稳定前缀映射；
    未来新增 `WorkItem` 类型统一回退至确定性小写前缀 `{entity_type.lower()}-`。
    超过 64 字符时使用 SHA-256 前 24 位截断兜底，确保不超过主键长度约束。
    """
    prefix = _ENTITY_THREAD_PREFIXES.get(entity_type, f"{entity_type.lower()}-")
    candidate = f"{prefix}{entity_id}"
    if len(candidate) <= 64:
        return candidate
    digest = hashlib.sha256(entity_id.encode("utf-8")).hexdigest()[:24]
    if len(prefix) + len(digest) <= 64:
        return f"{prefix}{digest}"
    full_digest = hashlib.sha256(f"{entity_type}:{entity_id}".encode()).hexdigest()[:24]
    return f"wi-{full_digest}"


async def wake_thread_for_pending(
    session: AsyncSession,
    *,
    entity_type: str,
    entity_id: str,
) -> int:
    """在处置事项重新进入 `pending` 时同事务清除所有员工的归档与隐藏标记。

    保留员工原有的 `custom_title`、`title_locked` 与 `pinned_at`，
    仅将 `archived_at` 与 `deleted_at` 置空并刷新 `updated_at`。
    """
    canonical_id = make_entity_thread_id(entity_type, entity_id)
    entity_cond = and_(
        WorkThread.entity_type == entity_type,
        WorkThread.entity_id == entity_id,
    )
    where_clause = or_(WorkThread.id == canonical_id, entity_cond)
    thread_ids = list((await session.execute(select(WorkThread.id).where(where_clause))).scalars())
    if not thread_ids:
        return 0

    now = datetime.now(tz=UTC)
    result = await session.execute(
        update(StaffThreadState)
        .where(
            StaffThreadState.thread_id.in_(thread_ids),
            or_(
                StaffThreadState.archived_at.is_not(None),
                StaffThreadState.deleted_at.is_not(None),
            ),
        )
        .values(
            archived_at=None,
            deleted_at=None,
            updated_at=now,
        )
    )
    rowcount = cast(CursorResult[Any], result).rowcount
    return int(rowcount or 0)
