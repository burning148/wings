"""平台工作会话（WorkThread）聚合、Copilot 创建与详情查询服务（ADR-0008）。"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.delivery_and_audit import SecurityAuditService
from wings.platform.agent_runtime.ag_ui import DEFAULT_KEEPALIVE_SECONDS
from wings.platform.hitl.work_item import WorkItemRegistry
from wings.platform.workspace.models import StaffThreadState, WorkThread, WorkThreadMessage
from wings.platform.workspace.plugin import WorkItemWorkspacePlugin
from wings.platform.workspace.principal import StaffPrincipal
from wings.platform.workspace.projection import (
    RISK_SORT_ORDER,
    build_match_snippet,
    decode_thread_cursor,
    encode_thread_cursor,
    escape_ilike_pattern,
    format_hhmm,
    make_entity_thread_id,
    message_from_row,
    parse_entity_thread_id,
    resolve_risk_label,
    to_utc,
    truncate_text,
)
from wings.platform.workspace.run_runtime import (
    ThreadRunRuntime,
    stream_run_envelopes_sse,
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
from wings.platform.workspace.scope_coverage import load_uncovered_scope_index
from wings.shared import (
    AuthorizationError,
    DataScope,
    DomainValidationError,
    EntityNotFoundError,
    PermissionCode,
)


class WorkspaceService:
    """按权限码与三级 DataScope 聚合工作会话、创建 Copilot 会话与组装脱敏详情的服务。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        work_item_registry: WorkItemRegistry,
        run_runtime: ThreadRunRuntime | None = None,
        security_audit: SecurityAuditService | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._work_item_registry = work_item_registry
        self._run_runtime = run_runtime
        self._security_audit = security_audit or SecurityAuditService()

    async def _record_access_denied(
        self,
        *,
        staff: StaffPrincipal,
        resource_type: str,
        resource_id: str,
        reason: str,
        required_permission: str | None = None,
        data_scope: DataScope | None = None,
    ) -> None:
        async with self._session_factory() as audit_session, audit_session.begin():
            await self._security_audit.record_access_denied(
                audit_session,
                actor_staff_id=staff.id,
                actor_role=staff.audit_actor_role,
                resource_type=resource_type,
                resource_id=resource_id,
                reason=reason,
                required_permission=required_permission,
                data_scope_summary=(data_scope or staff.data_scope).to_summary_dict(),
            )

    async def _ensure_workspace_use(self, staff: StaffPrincipal, *, resource_id: str) -> None:
        if not staff.has_permission(PermissionCode.WORKSPACE_USE):
            reason = "当前账号缺少 workspace:use 权限，无法访问工作空间"
            await self._record_access_denied(
                staff=staff,
                resource_type="Workspace",
                resource_id=resource_id,
                reason=reason,
                required_permission=PermissionCode.WORKSPACE_USE.value,
            )
            raise AuthorizationError(reason, code="workspace_role_required")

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
        cursor: str | None = None,
        limit: int = 30,
    ) -> WorkThreadListResponse:
        """返回按 `staff` 权限、三级 DataScope、视图状态与游标分页切片的会话摘要。"""
        await self._ensure_workspace_use(staff, resource_id="threads:list")
        q_clean = query.strip() if query and query.strip() else None
        cursor_key = decode_thread_cursor(cursor) if cursor is not None else None
        page_limit = max(1, min(limit, 100))

        wt_meta_snippets: dict[str, str] = {}
        custom_title_snippets: dict[str, str] = {}
        msg_snippets: dict[str, str] = {}
        plugin_entity_snippets: dict[tuple[str, str], str] = {}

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

            if q_clean is not None:
                like_pattern = f"%{escape_ilike_pattern(q_clean)}%"
                visible_wt_cond = or_(
                    WorkThread.category != "Copilot",
                    WorkThread.owner_staff_id == staff.id,
                )

                # 1. work_threads 默认标题/副标题（命中 GIN trigram 索引）
                wt_hit_rows = (
                    await session.execute(
                        select(WorkThread.id, WorkThread.title, WorkThread.subtitle).where(
                            visible_wt_cond,
                            or_(
                                WorkThread.title.ilike(like_pattern, escape="\\"),
                                WorkThread.subtitle.ilike(like_pattern, escape="\\"),
                            ),
                        )
                    )
                ).all()
                for wt_id, wt_title, wt_subtitle in wt_hit_rows:
                    snippet = build_match_snippet(wt_title, q_clean) or build_match_snippet(
                        wt_subtitle, q_clean
                    )
                    if snippet is not None:
                        wt_meta_snippets[str(wt_id)] = snippet

                # 2. 当前员工自定义标题（排除软删除）
                custom_hit_rows = (
                    await session.execute(
                        select(
                            StaffThreadState.thread_id,
                            StaffThreadState.custom_title,
                        ).where(
                            StaffThreadState.staff_id == staff.id,
                            StaffThreadState.deleted_at.is_(None),
                            StaffThreadState.custom_title.ilike(like_pattern, escape="\\"),
                        )
                    )
                ).all()
                for th_id, custom_title in custom_hit_rows:
                    snippet = build_match_snippet(custom_title, q_clean)
                    if snippet is not None:
                        custom_title_snippets[str(th_id)] = snippet

                # 3. work_thread_messages 消息正文（按最新命中优先，严格隔离私有 Copilot）
                msg_hit_rows = (
                    await session.execute(
                        select(WorkThreadMessage.thread_id, WorkThreadMessage.content)
                        .join(WorkThread, WorkThreadMessage.thread_id == WorkThread.id)
                        .where(
                            visible_wt_cond,
                            WorkThreadMessage.content.ilike(like_pattern, escape="\\"),
                        )
                        .order_by(
                            WorkThreadMessage.created_at.desc(),
                            WorkThreadMessage.id.desc(),
                        )
                    )
                ).all()
                for th_id, content in msg_hit_rows:
                    th_id_str = str(th_id)
                    if th_id_str in msg_snippets:
                        continue
                    snippet = build_match_snippet(content, q_clean)
                    if snippet is not None:
                        msg_snippets[th_id_str] = snippet

            uncovered_index = await load_uncovered_scope_index(session)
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
                    staff_permissions=staff.permissions,
                    data_scope=staff.data_scope,
                    uncovered_index=uncovered_index,
                )
                all_candidates.extend(summaries)
                if q_clean is not None:
                    vertical_hits = await base_plugin.search_workspace_matches(
                        session,
                        query=q_clean,
                        data_scope=staff.data_scope,
                    )
                    for entity_id, snippet in vertical_hits.items():
                        plugin_entity_snippets[(canonical_type, entity_id)] = snippet

        running_statuses = (
            await self._run_runtime.running_thread_statuses(staff_id=staff.id)
            if self._run_runtime is not None
            else {}
        )
        visible_items: list[WorkThreadSummary] = []
        for summary_item in all_candidates:
            vs = view_states.get(summary_item.id)
            if vs is not None and vs.deleted_at is not None:
                continue
            is_archived = vs is not None and vs.archived_at is not None
            if view == "active" and is_archived:
                continue
            if view == "archived" and not is_archived:
                continue
            run_status = running_statuses.get(summary_item.id, "idle")
            is_running = run_status != "idle"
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
                        "is_running": is_running,
                        "run_status": run_status,
                    }
                )
                if vs is not None
                else (
                    summary_item.model_copy(
                        update={"is_running": True, "run_status": run_status}
                    )
                    if is_running
                    else summary_item
                )
            )
            if q_clean is not None:
                entity_snippet = (
                    plugin_entity_snippets.get((merged.entity_type, merged.entity_id))
                    if merged.entity_type and merged.entity_id
                    else None
                )
                # 片段优先级：会话消息 > 业务消息 > 自定义标题 > 投影标题/副标题 > 落盘元信息
                resolved_snippet = (
                    msg_snippets.get(merged.id)
                    or entity_snippet
                    or custom_title_snippets.get(merged.id)
                    or build_match_snippet(merged.title, q_clean)
                    or build_match_snippet(merged.subtitle, q_clean)
                    or wt_meta_snippets.get(merged.id)
                )
                if resolved_snippet is None:
                    continue
                merged = merged.model_copy(update={"match_snippet": resolved_snippet})
            visible_items.append(merged)

        if view == "archived":
            visible_items.sort(
                key=lambda item: (to_utc(item.updated_at), item.id),
                reverse=True,
            )
            if cursor_key is not None:
                visible_items = [
                    item
                    for item in visible_items
                    if (to_utc(item.updated_at), item.id) < cursor_key
                ]
            has_more = len(visible_items) > page_limit
            page_items = visible_items[:page_limit]
            next_cursor = (
                encode_thread_cursor(page_items[-1].updated_at, page_items[-1].id)
                if has_more and page_items
                else None
            )
            return WorkThreadListResponse(
                pending=[item for item in page_items if item.status == "pending"],
                pinned=[],
                recent=[item for item in page_items if item.status != "pending"],
                next_cursor=next_cursor,
                has_more=has_more,
            )

        pinned_items = [item for item in visible_items if item.is_pinned]
        pending_items = [item for item in visible_items if item.status == "pending"]
        regular_items = [
            item for item in visible_items if not item.is_pinned and item.status != "pending"
        ]

        pinned_items.sort(
            key=lambda item: (
                to_utc(item.pinned_at) if item.pinned_at is not None else to_utc(item.updated_at),
                to_utc(item.updated_at),
                item.id,
            ),
            reverse=True,
        )
        pending_items.sort(
            key=lambda item: (
                0 if item.risk_level == "high" else 1,
                0 if item.is_pinned else 1,
                -to_utc(item.pinned_at).timestamp() if item.pinned_at is not None else 0.0,
                RISK_SORT_ORDER.get(item.risk_level, 9),
                -to_utc(item.updated_at).timestamp(),
                item.id,
            )
        )
        regular_items.sort(
            key=lambda item: (to_utc(item.updated_at), item.id),
            reverse=True,
        )
        if cursor_key is not None:
            regular_items = [
                item
                for item in regular_items
                if (to_utc(item.updated_at), item.id) < cursor_key
            ]

        has_more = len(regular_items) > page_limit
        page_recent = regular_items[:page_limit]
        next_cursor = (
            encode_thread_cursor(page_recent[-1].updated_at, page_recent[-1].id)
            if has_more and page_recent
            else None
        )
        if cursor_key is not None:
            return WorkThreadListResponse(
                pending=[],
                pinned=[],
                recent=page_recent,
                next_cursor=next_cursor,
                has_more=has_more,
            )
        return WorkThreadListResponse(
            pending=pending_items,
            pinned=pinned_items,
            recent=page_recent,
            next_cursor=next_cursor,
            has_more=has_more,
        )

    async def create_copilot_thread(
        self,
        *,
        staff: StaffPrincipal,
        title: str | None = None,
    ) -> WorkThreadDetail:
        """创建由 `staff.id` 持有的空白 Copilot 工作会话（WorkThread）。"""
        await self._ensure_workspace_use(staff, resource_id="copilot:create")
        now = datetime.now(tz=UTC)
        clean_title = title.strip() if title and title.strip() else "新对话"
        thread = WorkThread(
            id=f"WT-{uuid.uuid4().hex[:12]}",
            category="Copilot",
            entity_type=None,
            entity_id=None,
            owner_staff_id=staff.id,
            assigned_role=staff.role.value if staff.role is not None else None,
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
        staff: StaffPrincipal,
        detail: WorkThreadDetail,
    ) -> WorkThreadDetail:
        staff_id = staff.id
        # 单据可见范围与拟议台账目标可见范围分别以实际授权校验。
        if detail.draft and any(
            not proposal.can_view(staff.data_scope) for proposal in detail.draft.action_proposals
        ):
            detail.draft = None
            detail.read_only_reason = "当前数据域范围未覆盖待审批的台账目标"
        for message in detail.messages:
            card = message.action_confirm
            if card and card.proposal and not card.proposal.can_view(staff.data_scope):
                message.action_confirm = None
        vs = (
            await session.execute(
                select(StaffThreadState).where(
                    StaffThreadState.staff_id == staff_id,
                    StaffThreadState.thread_id == detail.id,
                )
            )
        ).scalar_one_or_none()
        run_status = (
            await self._run_runtime.get_run_status(detail.id, staff_id=staff_id)
            if self._run_runtime is not None
            else "idle"
        )
        is_running = run_status != "idle"
        if vs is None:
            return (
                detail.model_copy(update={"is_running": is_running, "run_status": run_status})
                if is_running
                else detail
            )
        return detail.model_copy(
            update={
                "title": vs.custom_title if vs.custom_title else detail.title,
                "custom_title": vs.custom_title,
                "title_locked": bool(vs.title_locked),
                "is_pinned": vs.pinned_at is not None,
                "pinned_at": vs.pinned_at,
                "is_archived": vs.archived_at is not None,
                "archived_at": vs.archived_at,
                "is_running": is_running,
                "run_status": run_status,
            }
        )

    async def get_thread_detail(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
    ) -> WorkThreadDetail:
        """返回统一 WorkThreadDetail，强制执行私有 Copilot 隔离与三级 DataScope 硬校验。"""
        await self._ensure_workspace_use(staff, resource_id=thread_id)
        denied_info: tuple[str, str, str, str | None] | None = None
        async with self._session_factory() as session:
            explicit = (
                await session.execute(select(WorkThread).where(WorkThread.id == thread_id))
            ).scalar_one_or_none()
            uncovered_index = await load_uncovered_scope_index(session)

            if explicit is not None:
                if explicit.category == "Copilot":
                    if explicit.owner_staff_id != staff.id:
                        denied_info = (
                            "WorkThread",
                            explicit.id,
                            "无权访问其他员工的工作会话",
                            None,
                        )
                    else:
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
                            session, staff=staff, detail=detail
                        )

                elif explicit.entity_type and explicit.entity_id:
                    plugin = self._require_workspace_plugin(explicit.entity_type)
                    try:
                        detail = await plugin.build_workspace_detail(
                            session,
                            work_item_id=explicit.entity_id,
                            staff_role=staff.role,
                            explicit_thread=explicit,
                            staff_permissions=staff.permissions,
                            data_scope=staff.data_scope,
                            uncovered_index=uncovered_index,
                        )
                        return await self._merge_detail_view_state(
                            session, staff=staff, detail=detail
                        )
                    except AuthorizationError as exc:
                        denied_info = (
                            explicit.entity_type,
                            explicit.entity_id,
                            exc.message,
                            None,
                        )

            if denied_info is None:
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
                try:
                    detail = await plugin.build_workspace_detail(
                        session,
                        work_item_id=entity_id,
                        staff_role=staff.role,
                        explicit_thread=linked_explicit,
                        staff_permissions=staff.permissions,
                        data_scope=staff.data_scope,
                        uncovered_index=uncovered_index,
                    )
                    return await self._merge_detail_view_state(
                        session, staff=staff, detail=detail
                    )
                except AuthorizationError as exc:
                    denied_info = (entity_type, entity_id, exc.message, None)

        res_type, res_id, reason, req_perm = denied_info
        await self._record_access_denied(
            staff=staff,
            resource_type=res_type,
            resource_id=res_id,
            reason=reason,
            required_permission=req_perm,
        )
        raise AuthorizationError(reason)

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
            if explicit.entity_type and explicit.entity_id:
                plugin = self._require_workspace_plugin(explicit.entity_type)
                await plugin.build_workspace_detail(
                    session,
                    work_item_id=explicit.entity_id,
                    staff_role=staff.role,
                    explicit_thread=explicit,
                    staff_permissions=staff.permissions,
                    data_scope=staff.data_scope,
                )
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
            staff_permissions=staff.permissions,
            data_scope=staff.data_scope,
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

        await self._ensure_workspace_use(staff, resource_id=thread_id)
        now = datetime.now(tz=UTC)
        denied_reason: str | None = None
        async with self._session_factory() as session, session.begin():
            try:
                wt = await self._ensure_work_thread_exists(
                    session, staff=staff, thread_id=thread_id
                )
            except AuthorizationError as exc:
                denied_reason = exc.message
                wt = None
            if wt is not None:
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

        assert denied_reason is not None
        await self._record_access_denied(
            staff=staff,
            resource_type="WorkThread",
            resource_id=thread_id,
            reason=denied_reason,
        )
        raise AuthorizationError(denied_reason)

    async def prepare_run_reconnect_stream(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
        last_event_id: str | None = None,
        after_seq: int | None = None,
        keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    ) -> AsyncIterator[str]:
        """校验权限并按游标重连后台运行（或保留期内直返终态帧），输出标准 `id:` SSE。"""
        detail = await self.get_thread_detail(staff=staff, thread_id=thread_id)
        if self._run_runtime is None:
            raise EntityNotFoundError("当前会话没有正在运行的后台任务")
        run_runtime = self._run_runtime
        run_runtime.acquire_sse_slot()
        try:
            subscription = await run_runtime.subscribe(
                thread_id=detail.id,
                staff_id=staff.id,
                after_seq=after_seq,
                last_event_id=last_event_id,
                include_terminal=True,
            )
        except BaseException:
            run_runtime.release_sse_slot()
            raise

        return stream_run_envelopes_sse(
            subscription,
            keepalive_seconds=keepalive_seconds,
            on_close=run_runtime.release_sse_slot,
        )

    async def stop_thread_run(
        self,
        *,
        staff: StaffPrincipal,
        thread_id: str,
    ) -> WorkThreadDetail:
        """显式中止指定会话后台运行；死宿主就地回收固化为 `stopped`，慢宿主返回 `stopping`。"""
        detail = await self.get_thread_detail(staff=staff, thread_id=thread_id)
        if self._run_runtime is not None:

            async def _build_orphan_done_event(_run_id: str) -> dict[str, Any]:
                refreshed = await self.get_thread_detail(staff=staff, thread_id=detail.id)
                settled = refreshed.model_copy(update={"is_running": False, "run_status": "idle"})
                return {
                    "type": "done",
                    "stopped": True,
                    "finish_reason": "stopped",
                    "thread": settled.model_dump(mode="json"),
                }

            await self._run_runtime.request_stop(
                thread_id=detail.id,
                staff_id=staff.id,
                on_orphan_reclaimed=_build_orphan_done_event,
            )
        return await self.get_thread_detail(staff=staff, thread_id=detail.id)
