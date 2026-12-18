"""Platform WorkThread aggregation, Copilot creation, and detail service (ADR-0008)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.platform.hitl.work_item import WorkItemRegistry
from wings.platform.workspace.models import WorkThread, WorkThreadMessage
from wings.platform.workspace.plugin import WorkItemWorkspacePlugin
from wings.platform.workspace.principal import StaffPrincipal
from wings.platform.workspace.projection import (
    RISK_SORT_ORDER,
    format_hhmm,
    message_from_row,
    parse_entity_thread_id,
    resolve_risk_label,
    to_utc,
)
from wings.platform.workspace.schemas import (
    CopilotDraftPayload,
    ThreadRiskLevel,
    ThreadStatus,
    WorkspaceEvidenceItem,
    WorkThreadDetail,
    WorkThreadListResponse,
    WorkThreadSummary,
)
from wings.shared import AuthorizationError, DomainValidationError, EntityNotFoundError


class WorkspaceService:
    """Role-scoped WorkThread aggregation, Copilot creation, and clean detail assembly."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        work_item_registry: WorkItemRegistry,
    ) -> None:
        self._session_factory = session_factory
        self._work_item_registry = work_item_registry

    def _require_workspace_plugin(self, entity_type: str) -> WorkItemWorkspacePlugin:
        plugin = self._work_item_registry.get(entity_type)
        if not isinstance(plugin, WorkItemWorkspacePlugin):
            raise DomainValidationError(
                f"WorkItemPlugin '{entity_type}' does not implement WorkItemWorkspacePlugin"
            )
        return plugin

    async def list_threads(
        self,
        *,
        staff: StaffPrincipal,
        query: str | None = None,
    ) -> WorkThreadListResponse:
        """Return `pending` and `recent` WorkThread summaries scoped to `staff`."""
        q_norm = query.strip().lower() if query and query.strip() else None

        async with self._session_factory() as session:
            explicit_rows = (
                (
                    await session.execute(
                        select(WorkThread).order_by(WorkThread.updated_at.desc())
                    )
                )
                .scalars()
                .all()
            )
            explicit_by_entity: dict[tuple[str, str], WorkThread] = {}
            copilot_threads: list[WorkThread] = []
            for wt in explicit_rows:
                if wt.category == "Copilot":
                    if wt.owner_staff_id == staff.id:
                        copilot_threads.append(wt)
                elif wt.entity_type and wt.entity_id:
                    explicit_by_entity[(wt.entity_type, wt.entity_id)] = wt

            pending_items: list[WorkThreadSummary] = []
            recent_items: list[WorkThreadSummary] = []

            for wt in copilot_threads:
                risk_val = cast(ThreadRiskLevel, wt.risk_level)
                status_val = cast(ThreadStatus, wt.status)
                recent_items.append(
                    WorkThreadSummary(
                        id=wt.id,
                        category="Copilot",
                        entity_type=None,
                        entity_id=None,
                        assigned_role=staff.role,
                        title=wt.title,
                        subtitle=wt.subtitle,
                        status=status_val,
                        risk_level=risk_val,
                        risk_label=resolve_risk_label(status_val, risk_val),
                        updated_at=wt.updated_at,
                        updated_at_label=format_hhmm(wt.updated_at),
                    )
                )

            for base_plugin in self._work_item_registry.list_plugins():
                if not isinstance(base_plugin, WorkItemWorkspacePlugin):
                    continue
                canonical_type = base_plugin.work_item_type
                explicit_for_type = {
                    eid: wt
                    for (et, eid), wt in explicit_by_entity.items()
                    if et == canonical_type
                }
                summaries = await base_plugin.list_workspace_summaries(
                    session,
                    staff_role=staff.role,
                    explicit_by_id=explicit_for_type,
                )
                for summary_item in summaries:
                    if summary_item.status == "pending":
                        pending_items.append(summary_item)
                    else:
                        recent_items.append(summary_item)

        if q_norm is not None:
            pending_items = [
                item
                for item in pending_items
                if q_norm in item.title.lower() or q_norm in item.subtitle.lower()
            ]
            recent_items = [
                item
                for item in recent_items
                if q_norm in item.title.lower() or q_norm in item.subtitle.lower()
            ]

        pending_items.sort(
            key=lambda item: (
                RISK_SORT_ORDER.get(item.risk_level, 9),
                -to_utc(item.updated_at).timestamp(),
                item.id,
            )
        )
        recent_items.sort(
            key=lambda item: (
                -to_utc(item.updated_at).timestamp(),
                item.id,
            )
        )
        return WorkThreadListResponse(pending=pending_items, recent=recent_items)

    async def create_copilot_thread(
        self,
        *,
        staff: StaffPrincipal,
        title: str | None = None,
    ) -> WorkThreadDetail:
        """Create an empty Copilot WorkThread owned by `staff.id`."""
        now = datetime.now(tz=UTC)
        clean_title = title.strip() if title and title.strip() else "新对话"
        thread = WorkThread(
            id=f"WT-{uuid.uuid4().hex[:12]}",
            category="Copilot",
            entity_type=None,
            entity_id=None,
            owner_staff_id=staff.id,
            assigned_role=staff.role.value,
            title=clean_title,
            subtitle="随时查证班次结算或检查文案合规",
            status="chatting",
            risk_level="neutral",
            created_at=now,
            updated_at=now,
        )
        async with self._session_factory() as session, session.begin():
            session.add(thread)

        return WorkThreadDetail(
            id=thread.id,
            category="Copilot",
            entity_type=None,
            entity_id=None,
            owner_staff_id=staff.id,
            assigned_role=staff.role,
            title=thread.title,
            subtitle=thread.subtitle,
            status="chatting",
            risk_level="neutral",
            risk_label=resolve_risk_label("chatting", "neutral"),
            created_at=now,
            updated_at=now,
            updated_at_label=format_hhmm(now),
            messages=[],
            evidence_summary="",
            evidence_items=[],
            draft=None,
            sent_summary=None,
            read_only_reason=None,
        )

    async def get_thread_detail(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
    ) -> WorkThreadDetail:
        """Return unified WorkThreadDetail while enforcing Copilot ownership & zero leak."""
        async with self._session_factory() as session:
            explicit = (
                await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
            ).scalar_one_or_none()

            if explicit is not None:
                if explicit.category == "Copilot":
                    if explicit.owner_staff_id != staff.id:
                        raise AuthorizationError("无权访问其他员工的工作会话")
                    msg_rows = (
                        (
                            await session.execute(
                                select(WorkThreadMessage)
                                .where(WorkThreadMessage.thread_id == explicit.id)
                                .order_by(
                                    WorkThreadMessage.created_at.asc(),
                                    WorkThreadMessage.id.asc(),
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    ev_items: list[WorkspaceEvidenceItem] = []
                    for m in reversed(msg_rows):
                        if isinstance(m.evidence_json, list) and m.evidence_json:
                            ev_items = [
                                WorkspaceEvidenceItem.model_validate(item)
                                for item in m.evidence_json
                            ]
                            break
                    copilot_draft: CopilotDraftPayload | None = None
                    for m in reversed(msg_rows):
                        if m.sender_type == "ai":
                            if isinstance(m.fact_card_json, dict) and isinstance(
                                m.fact_card_json.get("_copilot_draft"), dict
                            ):
                                copilot_draft = CopilotDraftPayload.model_validate(
                                    m.fact_card_json["_copilot_draft"]
                                )
                            break
                    status_val = cast(ThreadStatus, explicit.status)
                    risk_val = cast(ThreadRiskLevel, explicit.risk_level)
                    return WorkThreadDetail(
                        id=explicit.id,
                        category="Copilot",
                        entity_type=None,
                        entity_id=None,
                        owner_staff_id=explicit.owner_staff_id,
                        assigned_role=staff.role,
                        title=explicit.title,
                        subtitle=explicit.subtitle,
                        status=status_val,
                        risk_level=risk_val,
                        risk_label=resolve_risk_label(status_val, risk_val),
                        created_at=explicit.created_at,
                        updated_at=explicit.updated_at,
                        updated_at_label=format_hhmm(explicit.updated_at),
                        messages=[message_from_row(m) for m in msg_rows],
                        evidence_summary=(
                            f"已核对 {len(ev_items)} 条业务与合规依据" if ev_items else ""
                        ),
                        evidence_items=ev_items,
                        draft=None,
                        copilot_draft=copilot_draft,
                        sent_messages=[],
                        sent_summary=None,
                        read_only_reason=None,
                    )

                if explicit.entity_type and explicit.entity_id:
                    plugin = self._require_workspace_plugin(explicit.entity_type)
                    return await plugin.build_workspace_detail(
                        session,
                        work_item_id=explicit.entity_id,
                        staff_role=staff.role,
                        explicit_thread=explicit,
                    )

            parsed = parse_entity_thread_id(thread_id)
            if parsed is None:
                raise EntityNotFoundError(f"WorkThread '{thread_id}' not found")
            entity_type, entity_id = parsed
            linked_explicit = (
                await session.execute(
                    select(WorkThread).where(
                        WorkThread.entity_type == entity_type,
                        WorkThread.entity_id == entity_id,
                    )
                )
            ).scalar_one_or_none()
            plugin = self._require_workspace_plugin(entity_type)
            return await plugin.build_workspace_detail(
                session,
                work_item_id=entity_id,
                staff_role=staff.role,
                explicit_thread=linked_explicit,
            )
