"""平台工作会话（WorkThread）聚合、Copilot 创建与详情查询服务（ADR-0008）。"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import cast

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.platform.hitl.work_item import WorkItemRegistry
from wings.platform.workspace.models import StaffThreadState, WorkThread, WorkThreadMessage
from wings.platform.workspace.plugin import WorkItemWorkspacePlugin
from wings.platform.workspace.principal import StaffPrincipal
from wings.platform.workspace.projection import (
    RISK_SORT_ORDER,
    format_hhmm,
    make_entity_thread_id,
    message_from_row,
    parse_entity_thread_id,
    resolve_risk_label,
    to_utc,
    truncate_text,
)
from wings.platform.workspace.schemas import (
    CopilotDraftPayload,
    ThreadListView,
    ThreadRiskLevel,
    ThreadStatus,
    ThreadViewStateResponse,
    UpdateThreadViewStateRequest,
    WorkspaceEvidenceItem,
    WorkThreadDetail,
    WorkThreadListResponse,
    WorkThreadSummary,
)
from wings.shared import AuthorizationError, DomainValidationError, EntityNotFoundError


class WorkspaceService:
    """按角色作用域聚合工作会话、创建 Copilot 会话与组装脱敏详情的服务。"""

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
        view: ThreadListView = "active",
    ) -> WorkThreadListResponse:
        """返回按 `staff` 权限与视图状态（ThreadViewState）过滤的会话摘要。"""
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
            state_rows = (
                (
                    await session.execute(
                        select(StaffThreadState).where(StaffThreadState.staff_id == staff.id)
                    )
                )
                .scalars()
                .all()
            )
            view_states: dict[str, StaffThreadState] = {
                row.thread_id: row for row in state_rows
            }
            explicit_by_entity: dict[tuple[str, str], WorkThread] = {}
            copilot_threads: list[WorkThread] = []
            for wt in explicit_rows:
                if wt.category == "Copilot":
                    if wt.owner_staff_id == staff.id:
                        copilot_threads.append(wt)
                elif wt.entity_type and wt.entity_id:
                    explicit_by_entity[(wt.entity_type, wt.entity_id)] = wt

            all_candidates: list[WorkThreadSummary] = []

            for wt in copilot_threads:
                risk_val = cast(ThreadRiskLevel, wt.risk_level)
                status_val = cast(ThreadStatus, wt.status)
                all_candidates.append(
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
                all_candidates.extend(summaries)

        pending_items: list[WorkThreadSummary] = []
        recent_items: list[WorkThreadSummary] = []
        for summary_item in all_candidates:
            vs = view_states.get(summary_item.id)
            if vs is not None and vs.deleted_at is not None:
                continue
            is_archived = vs is not None and vs.archived_at is not None
            if view == "active" and is_archived:
                continue
            if view == "archived" and not is_archived:
                continue
            merged = (
                summary_item.model_copy(
                    update={
                        "title": vs.custom_title if vs.custom_title else summary_item.title,
                        "custom_title": vs.custom_title,
                        "title_locked": bool(vs.title_locked),
                        "is_pinned": vs.pinned_at is not None,
                        "pinned_at": vs.pinned_at,
                        "is_archived": is_archived,
                        "archived_at": vs.archived_at,
                    }
                )
                if vs is not None
                else summary_item
            )
            if merged.status == "pending":
                pending_items.append(merged)
            else:
                recent_items.append(merged)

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
                0 if item.is_pinned else 1,
                -to_utc(item.pinned_at).timestamp() if item.pinned_at is not None else 0.0,
                RISK_SORT_ORDER.get(item.risk_level, 9),
                -to_utc(item.updated_at).timestamp(),
                item.id,
            )
        )
        recent_items.sort(
            key=lambda item: (
                0 if item.is_pinned else 1,
                -to_utc(item.pinned_at).timestamp() if item.pinned_at is not None else 0.0,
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
        """创建由 `staff.id` 持有的空白 Copilot 工作会话（WorkThread）。"""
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

    async def _merge_detail_view_state(
        self,
        session: AsyncSession,
        *,
        staff_id: str,
        detail: WorkThreadDetail,
    ) -> WorkThreadDetail:
        vs = (
            await session.execute(
                select(StaffThreadState).where(
                    StaffThreadState.staff_id == staff_id,
                    StaffThreadState.thread_id == detail.id,
                )
            )
        ).scalar_one_or_none()
        if vs is None:
            return detail
        return detail.model_copy(
            update={
                "title": vs.custom_title if vs.custom_title else detail.title,
                "custom_title": vs.custom_title,
                "title_locked": bool(vs.title_locked),
                "is_pinned": vs.pinned_at is not None,
                "pinned_at": vs.pinned_at,
                "is_archived": vs.archived_at is not None,
                "archived_at": vs.archived_at,
            }
        )

    async def get_thread_detail(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
    ) -> WorkThreadDetail:
        """返回统一 WorkThreadDetail，同时合并当前员工账号的视图状态（ThreadViewState）。"""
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
                    detail = WorkThreadDetail(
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
                    return await self._merge_detail_view_state(
                        session, staff_id=staff.id, detail=detail
                    )

                if explicit.entity_type and explicit.entity_id:
                    plugin = self._require_workspace_plugin(explicit.entity_type)
                    detail = await plugin.build_workspace_detail(
                        session,
                        work_item_id=explicit.entity_id,
                        staff_role=staff.role,
                        explicit_thread=explicit,
                    )
                    return await self._merge_detail_view_state(
                        session, staff_id=staff.id, detail=detail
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
            detail = await plugin.build_workspace_detail(
                session,
                work_item_id=entity_id,
                staff_role=staff.role,
                explicit_thread=linked_explicit,
            )
            return await self._merge_detail_view_state(
                session, staff_id=staff.id, detail=detail
            )

    async def _ensure_work_thread_exists(
        self,
        session: AsyncSession,
        *,
        staff: StaffPrincipal,
        thread_id: str,
    ) -> WorkThread:
        """校验可见性并按需幂等写入 `work_threads` 投影元信息，不改动任何底层业务表。"""
        explicit = (
            await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
        ).scalar_one_or_none()
        if explicit is not None:
            if explicit.category == "Copilot" and explicit.owner_staff_id != staff.id:
                raise AuthorizationError("无权操作其他员工的工作会话")
            return explicit

        parsed = parse_entity_thread_id(thread_id)
        if parsed is None:
            raise EntityNotFoundError(f"WorkThread '{thread_id}' not found")
        entity_type, entity_id = parsed

        linked = (
            await session.execute(
                select(WorkThread).where(
                    WorkThread.entity_type == entity_type,
                    WorkThread.entity_id == entity_id,
                )
            )
        ).scalar_one_or_none()
        if linked is not None:
            return linked

        plugin = self._require_workspace_plugin(entity_type)
        detail = await plugin.build_workspace_detail(
            session,
            work_item_id=entity_id,
            staff_role=staff.role,
            explicit_thread=None,
        )
        canonical_id = make_entity_thread_id(entity_type, entity_id)
        now = datetime.now(tz=UTC)
        stmt = (
            pg_insert(WorkThread)
            .values(
                id=canonical_id,
                category=entity_type,
                entity_type=entity_type,
                entity_id=entity_id,
                owner_staff_id=None,
                assigned_role=(
                    detail.assigned_role.value if detail.assigned_role is not None else None
                ),
                title=detail.title,
                subtitle=truncate_text(detail.subtitle),
                status=detail.status,
                risk_level=(
                    detail.risk_level
                    if detail.risk_level in ("low", "medium", "high", "neutral")
                    else "medium"
                ),
                created_at=detail.created_at or now,
                updated_at=detail.updated_at or now,
            )
            .on_conflict_do_nothing(index_elements=["id"])
        )
        await session.execute(stmt)
        await session.flush()
        return (
            await session.execute(select(WorkThread).where(WorkThread.id == canonical_id))
        ).scalar_one()

    async def update_thread_view_state(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        payload: UpdateThreadViewStateRequest,
    ) -> ThreadViewStateResponse:
        """按当前员工账号原子更新重命名、置顶、归档与软删除/撤销状态。"""
        fields_set = payload.model_fields_set
        cleaned_title: str | None = None
        if "custom_title" in fields_set and payload.custom_title is not None:
            cleaned_title = payload.custom_title.strip()
            if not cleaned_title:
                raise DomainValidationError("会话标题不能为空")

        now = datetime.now(tz=UTC)
        async with self._session_factory() as session, session.begin():
            wt = await self._ensure_work_thread_exists(session, staff=staff, thread_id=thread_id)
            upsert_stmt = (
                pg_insert(StaffThreadState)
                .values(
                    id=f"STS-{uuid.uuid4().hex[:12]}",
                    staff_id=staff.id,
                    thread_id=wt.id,
                    custom_title=None,
                    title_locked=False,
                    pinned_at=None,
                    archived_at=None,
                    deleted_at=None,
                    created_at=now,
                    updated_at=now,
                )
                .on_conflict_do_nothing(constraint="uq_staff_thread_states_staff_thread")
            )
            await session.execute(upsert_stmt)
            await session.flush()

            state = (
                await session.execute(
                    select(StaffThreadState)
                    .where(
                        StaffThreadState.staff_id == staff.id,
                        StaffThreadState.thread_id == wt.id,
                    )
                    .with_for_update()
                )
            ).scalar_one()

            if "custom_title" in fields_set:
                if cleaned_title is not None:
                    state.custom_title = cleaned_title
                    state.title_locked = True
                else:
                    state.custom_title = None
                    state.title_locked = False
            if "pinned" in fields_set and payload.pinned is not None:
                state.pinned_at = (state.pinned_at or now) if payload.pinned else None
            if "archived" in fields_set and payload.archived is not None:
                state.archived_at = (state.archived_at or now) if payload.archived else None
            if "deleted" in fields_set and payload.deleted is not None:
                state.deleted_at = (state.deleted_at or now) if payload.deleted else None
            state.updated_at = now
            await session.flush()

            effective_title = state.custom_title if state.custom_title else wt.title
            return ThreadViewStateResponse(
                thread_id=wt.id,
                title=effective_title,
                custom_title=state.custom_title,
                title_locked=bool(state.title_locked),
                is_pinned=state.pinned_at is not None,
                pinned_at=state.pinned_at,
                is_archived=state.archived_at is not None,
                archived_at=state.archived_at,
                is_deleted=state.deleted_at is not None,
                deleted_at=state.deleted_at,
            )
