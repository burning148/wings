"""4 类高敏不可变审计事件（AuditEvent）与结构化安全告警日志统一入口（ADR-0017）。

严格依赖 Python 标准库、SQLAlchemy 与 `wings.shared`（零 `domain_ledger` / `model_gateway` 导入）。
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, cast

from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit.models import AuditEventRecord
from wings.delivery_and_audit.repository import DeliveryAuditRepository, SecurityAuditPage
from wings.shared import ActorType, IdempotencyKey, PiiRedactor

security_audit_logger = logging.getLogger("wings.security.audit")

EVENT_SECURITY_PERMISSION_CHANGED = "security_permission_changed"
EVENT_SECURITY_BULK_QUERY = "security_bulk_query"
EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED = "security_attachment_original_viewed"
EVENT_SECURITY_ACCESS_DENIED = "security_access_denied"

SECURITY_AUDIT_EVENT_TYPES: frozenset[str] = frozenset(
    {
        EVENT_SECURITY_PERMISSION_CHANGED,
        EVENT_SECURITY_BULK_QUERY,
        EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED,
        EVENT_SECURITY_ACCESS_DENIED,
    }
)

_SENSITIVE_KEY_MARKERS: tuple[str, ...] = (
    "password",
    "secret",
    "token",
    "hash",
    "api_key",
    "cookie",
    "authorization",
)

# 仅表示账号状态或时间戳的元数据字段，不包含凭证原文
_NON_SECRET_AUDIT_KEYS: frozenset[str] = frozenset(
    {
        "must_change_password",
        "password_changed_at",
    }
)


class SecurityAuditCategory(StrEnum):
    """4 类高敏安全审计事件规范分类（ADR-0017）。"""

    PERMISSION_CHANGE = "permission_change"
    BULK_DATA_QUERY = "bulk_data_query"
    ATTACHMENT_ORIGINAL_VIEW = "attachment_original_view"
    ACCESS_DENIED = "access_denied"


def _scrub_sensitive_mapping(mapping: Mapping[str, Any]) -> dict[str, Any]:
    """脱敏映射表中的高敏凭证字段，保留非凭证状态字段。"""
    cleaned: dict[str, Any] = {}
    for key_str, raw_val in mapping.items():
        lowered = key_str.lower()
        if lowered not in _NON_SECRET_AUDIT_KEYS and any(
            marker in lowered for marker in _SENSITIVE_KEY_MARKERS
        ):
            cleaned[key_str] = "[REDACTED]"
        else:
            cleaned[key_str] = _scrub_sensitive_keys(raw_val)
    return cleaned


def _scrub_sensitive_keys(value: Any) -> Any:
    """递归将密码、哈希、令牌与密钥等高敏字段值替换为 `[REDACTED]`。"""
    if isinstance(value, Mapping):
        typed_map = cast(Mapping[Any, Any], value)
        return _scrub_sensitive_mapping({str(k): v for k, v in typed_map.items()})
    if isinstance(value, list):
        return [_scrub_sensitive_keys(item) for item in cast(list[Any], value)]
    if isinstance(value, tuple):
        return [_scrub_sensitive_keys(item) for item in cast(tuple[Any, ...], value)]
    return value


def compute_field_diff(
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """计算权限治理变更前后的字段级 Diff，仅保留发生变化的字段。"""
    before_map: dict[str, Any] = (
        _scrub_sensitive_mapping(dict(before)) if before is not None else {}
    )
    after_map: dict[str, Any] = _scrub_sensitive_mapping(dict(after)) if after is not None else {}
    diff: dict[str, dict[str, Any]] = {}
    all_keys = sorted(set(before_map.keys()) | set(after_map.keys()))
    for key in all_keys:
        old_val = before_map.get(key)
        new_val = after_map.get(key)
        if old_val != new_val:
            diff[key] = {"before": old_val, "after": new_val}
    return diff


class SecurityAuditService:
    """高敏不可变审计事件（AuditEvent）脱敏写入与结构化安全告警日志服务。"""

    def __init__(
        self,
        *,
        audit_repo: DeliveryAuditRepository | None = None,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self._redactor = redactor or PiiRedactor()
        self._audit_repo = audit_repo or DeliveryAuditRepository(redactor=self._redactor)

    def _emit_security_alert(
        self,
        *,
        audit_event_id: str,
        category: SecurityAuditCategory,
        event_type: str,
        actor_staff_id: str | None,
        actor_type: str,
        actor_id: str | None,
        actor_role: str | None,
        entity_type: str,
        entity_id: str,
        payload: Mapping[str, Any],
        timestamp: datetime,
    ) -> None:
        """向标准安全告警日志通道输出脱敏后的单行 JSON 结构化记录。"""
        log_entry: dict[str, Any] = {
            "audit_event_id": audit_event_id,
            "security_category": category.value,
            "event_type": event_type,
            "actor_staff_id": actor_staff_id,
            "actor_type": actor_type,
            "actor_id": actor_id,
            "actor_role": actor_role,
            "entity_type": entity_type,
            "entity_id": entity_id,
            "timestamp": timestamp.isoformat(),
            "details": dict(payload),
        }
        security_audit_logger.warning(
            json.dumps(log_entry, ensure_ascii=False, sort_keys=True, default=str)
        )

    async def _write_security_event(
        self,
        session: AsyncSession,
        *,
        category: SecurityAuditCategory,
        event_type: str,
        entity_type: str,
        entity_id: str,
        actor_staff_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        actor_role: str | None,
        payload: Mapping[str, Any],
        idempotency_key: IdempotencyKey | None,
        known_names: Sequence[str],
        created_at: datetime | None,
    ) -> AuditEventRecord:
        now = created_at or datetime.now(tz=UTC)
        scrubbed = _scrub_sensitive_mapping(dict(payload))
        scrubbed["security_category"] = category.value
        scrubbed["actor_staff_id"] = actor_staff_id

        key_entity_type = entity_type.replace(":", "_")
        key_entity_id = entity_id.replace(":", "_")
        key = idempotency_key or IdempotencyKey(
            key_entity_type,
            key_entity_id,
            0,
            f"{event_type}_{uuid.uuid4().hex[:12]}",
        )
        record = await self._audit_repo.append_audit_event(
            session,
            entity_type=entity_type,
            entity_id=entity_id,
            turn_no=0,
            event_type=event_type,
            actor_role=actor_role,
            actor_type=actor_type,
            actor_id=actor_id,
            payload=scrubbed,
            idempotency_key=key,
            high_signal_tag=category.value,
            known_names=known_names,
            created_at=now,
        )
        self._emit_security_alert(
            audit_event_id=record.id,
            category=category,
            event_type=event_type,
            actor_staff_id=record.actor_id
            if record.actor_type == ActorType.INTERNAL_STAFF
            else None,
            actor_type=record.actor_type,
            actor_id=record.actor_id,
            actor_role=record.actor_role,
            entity_type=entity_type,
            entity_id=entity_id,
            payload=record.payload,
            timestamp=record.created_at,
        )
        return record

    async def record_permission_change(
        self,
        session: AsyncSession,
        *,
        actor_staff_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        actor_role: str | None,
        action: str,
        target_type: str,
        target_id: str,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
        reason: str | None = None,
        idempotency_key: IdempotencyKey | None = None,
        known_names: Sequence[str] = (),
        created_at: datetime | None = None,
    ) -> AuditEventRecord:
        """记录账号/角色/权限/数据域变更事件（强制附带脱敏字段级 Diff）。"""
        field_diff = compute_field_diff(before, after)
        payload: dict[str, Any] = {
            "action": action,
            "target_type": target_type,
            "target_id": target_id,
            "field_diff": field_diff,
            "reason": reason,
        }
        return await self._write_security_event(
            session,
            category=SecurityAuditCategory.PERMISSION_CHANGE,
            event_type=EVENT_SECURITY_PERMISSION_CHANGED,
            entity_type=target_type,
            entity_id=target_id,
            actor_staff_id=actor_staff_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_role=actor_role,
            payload=payload,
            idempotency_key=idempotency_key,
            known_names=known_names,
            created_at=created_at,
        )

    async def record_bulk_data_query(
        self,
        session: AsyncSession,
        *,
        actor_staff_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        actor_role: str | None,
        tool_name: str,
        query_criteria: Mapping[str, Any],
        data_scope_summary: Mapping[str, Any],
        result_count: int,
        entity_type: str = "BulkQuery",
        entity_id: str | None = None,
        idempotency_key: IdempotencyKey | None = None,
        known_names: Sequence[str] = (),
        created_at: datetime | None = None,
    ) -> AuditEventRecord:
        """记录内部 AI 只读工具执行的批量明细查询安全审计事件。"""
        resolved_entity_id = entity_id or f"{tool_name}-{uuid.uuid4().hex[:8]}"
        payload: dict[str, Any] = {
            "tool_name": tool_name,
            "query_criteria": dict(query_criteria),
            "data_scope": dict(data_scope_summary),
            "result_count": max(result_count, 0),
        }
        return await self._write_security_event(
            session,
            category=SecurityAuditCategory.BULK_DATA_QUERY,
            event_type=EVENT_SECURITY_BULK_QUERY,
            entity_type=entity_type,
            entity_id=resolved_entity_id,
            actor_staff_id=actor_staff_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_role=actor_role,
            payload=payload,
            idempotency_key=idempotency_key,
            known_names=known_names,
            created_at=created_at,
        )

    async def record_attachment_original_view(
        self,
        session: AsyncSession,
        *,
        actor_staff_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        actor_role: str | None,
        attachment_id: str,
        entity_type: str,
        entity_id: str,
        purpose: str | None = None,
        idempotency_key: IdempotencyKey | None = None,
        known_names: Sequence[str] = (),
        created_at: datetime | None = None,
    ) -> AuditEventRecord:
        """Phase 3 统一契约：记录显式查看加密附件原件的不可变安全审计事件。"""
        payload: dict[str, Any] = {
            "attachment_id": attachment_id,
            "host_entity_type": entity_type,
            "host_entity_id": entity_id,
            "purpose": purpose,
        }
        return await self._write_security_event(
            session,
            category=SecurityAuditCategory.ATTACHMENT_ORIGINAL_VIEW,
            event_type=EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED,
            entity_type=entity_type,
            entity_id=entity_id,
            actor_staff_id=actor_staff_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_role=actor_role,
            payload=payload,
            idempotency_key=idempotency_key,
            known_names=known_names,
            created_at=created_at,
        )

    async def record_access_denied(
        self,
        session: AsyncSession,
        *,
        actor_staff_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        actor_role: str | None,
        resource_type: str,
        resource_id: str,
        reason: str,
        required_permission: str | None = None,
        data_scope_summary: Mapping[str, Any] | None = None,
        idempotency_key: IdempotencyKey | None = None,
        known_names: Sequence[str] = (),
        created_at: datetime | None = None,
    ) -> AuditEventRecord:
        """记录越权拦截安全事件（API 403、伪造角色头或 ToolPolicyGate 拒绝）。"""
        payload: dict[str, Any] = {
            "resource_type": resource_type,
            "resource_id": resource_id,
            "reason": reason,
            "required_permission": required_permission,
            "data_scope": dict(data_scope_summary) if data_scope_summary is not None else None,
        }
        return await self._write_security_event(
            session,
            category=SecurityAuditCategory.ACCESS_DENIED,
            event_type=EVENT_SECURITY_ACCESS_DENIED,
            entity_type=resource_type,
            entity_id=resource_id,
            actor_staff_id=actor_staff_id,
            actor_type=actor_type,
            actor_id=actor_id,
            actor_role=actor_role,
            payload=payload,
            idempotency_key=idempotency_key,
            known_names=known_names,
            created_at=created_at,
        )

    async def list_security_events(
        self,
        session: AsyncSession,
        *,
        category: str | None = None,
        event_type: str | None = None,
        actor_staff_id: str | None = None,
        actor_type: ActorType | None = None,
        actor_id: str | None = None,
        target_type: str | None = None,
        target_id: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> SecurityAuditPage:
        """按高敏分类、事件类型、操作者、目标实体与时间范围分页检索安全审计事件。"""
        return await self._audit_repo.query_security_audit_events(
            session,
            allowed_event_types=sorted(SECURITY_AUDIT_EVENT_TYPES),
            category=category,
            event_type=event_type,
            actor_staff_id=actor_staff_id,
            actor_type=actor_type,
            actor_id=actor_id,
            target_type=target_type,
            target_id=target_id,
            since=since,
            until=until,
            limit=limit,
            offset=offset,
        )
