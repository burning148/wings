"""平台工作空间插件契约与运行器协议（ADR-0008 / ADR-0009）。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from sqlalchemy.ext.asyncio import AsyncSession

from wings.platform.agent_runtime.deps import WorkflowDependencies
from wings.platform.agent_runtime.stream import (
    AgUiEventCallback,
    DeltaCallback,
    ProgressCallback,
    StepEventCallback,
)
from wings.platform.hitl.work_item import WorkItemPlugin
from wings.platform.workspace.models import WorkThread
from wings.platform.workspace.schemas import (
    CopilotTurnResult,
    ThreadCommandResult,
    WorkThreadDetail,
    WorkThreadSummary,
)
from wings.platform.workspace.scope_coverage import UncoveredScopeIndex
from wings.shared import ActorRole, DataScope, EvidenceCitation, RiskLevel


@dataclass(frozen=True, slots=True)
class WorkItemCommandContext:
    """由 WorkItemPlugin 加载的、用于运行对话式 ThreadCommand 的上下文。"""

    entity_type: str
    entity_id: str
    worker_id: str | None
    client_id: str | None
    city_code: str | None
    settlement_batch_code: str | None
    known_names: list[str]
    existing_citations: list[EvidenceCitation]
    is_closed: bool
    has_pending_approval: bool
    current_draft: str | None
    sent_summary: str | None
    title_hint: str
    subtitle_hint: str


@dataclass(frozen=True, slots=True)
class ClaimedRunTarget:
    """在抢占处置事项（WorkItem）轮次执行权时返回的原子级数据库抢占描述符。"""

    entity_type: str
    entity_id: str
    turn_no: int
    thread_id: str


@runtime_checkable
class WorkItemWorkspacePlugin(WorkItemPlugin, Protocol):
    """支持工作空间投影与 SSE 执行的扩展 WorkItemPlugin 契约。"""

    async def list_workspace_summaries(
        self,
        session: AsyncSession,
        *,
        staff_role: ActorRole | None,
        explicit_by_id: Mapping[str, WorkThread],
        staff_permissions: frozenset[str] | None = None,
        data_scope: DataScope | None = None,
        uncovered_index: UncoveredScopeIndex | None = None,
    ) -> list[WorkThreadSummary]: ...

    async def build_workspace_detail(
        self,
        session: AsyncSession,
        *,
        work_item_id: str,
        staff_role: ActorRole | None,
        explicit_thread: WorkThread | None,
        staff_permissions: frozenset[str] | None = None,
        data_scope: DataScope | None = None,
        uncovered_index: UncoveredScopeIndex | None = None,
    ) -> WorkThreadDetail: ...

    async def load_summary_hints(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> tuple[str, str]: ...

    async def load_command_context(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> WorkItemCommandContext: ...

    async def claim_turn_for_run(
        self,
        session: AsyncSession,
        *,
        work_item_id: str,
        turn_no: int | None = None,
        strict_ag_ui: bool = False,
    ) -> ClaimedRunTarget | None: ...

    async def is_processing(
        self,
        session: AsyncSession,
        work_item_id: str,
    ) -> bool: ...

    async def execute_turn(
        self,
        *,
        deps: WorkflowDependencies,
        work_item_id: str,
        turn_no: int,
        on_ag_ui_event: AgUiEventCallback | None = None,
    ) -> Any: ...

    def confirm_success_message(self, *, edited: bool) -> str: ...

    async def search_workspace_matches(
        self,
        session: AsyncSession,
        *,
        query: str,
        data_scope: DataScope | None = None,
    ) -> dict[str, str]:
        """在垂直领域表中按 pg_trgm 检索命中项（注入 DataScope），返回片段映射。"""
        del session, query, data_scope
        return {}


class ThreadCommandRunner(Protocol):
    """在处置事项（WorkItem）会话上执行对话式指令的可调用协议。"""

    async def __call__(
        self,
        *,
        deps: WorkflowDependencies,
        staff_role: ActorRole | None,
        entity_type: str,
        entity_id: str,
        thread_status: str,
        risk_level: RiskLevel,
        is_read_only: bool = False,
        read_only_reason: str | None = None,
        has_pending_approval: bool,
        is_closed: bool,
        current_draft: str | None,
        existing_citations: Sequence[EvidenceCitation],
        known_names: Sequence[str],
        user_message: str,
        history: Sequence[Mapping[str, str]] = (),
        worker_id: str | None = None,
        client_id: str | None = None,
        city_code: str | None = None,
        settlement_batch_code: str | None = None,
        sent_summary: str | None = None,
        thread_id: str | None = None,
        staff_account_id: str | None = None,
        staff_permissions: frozenset[str] | None = None,
        data_scope: DataScope | None = None,
        actor_role_label: str | None = None,
        on_progress: ProgressCallback | None = None,
        on_delta: DeltaCallback | None = None,
        on_step: StepEventCallback | None = None,
    ) -> ThreadCommandResult: ...


class CopilotTurnRunner(Protocol):
    """执行只读自由 Copilot 轮次的可调用协议。"""

    async def __call__(
        self,
        *,
        deps: WorkflowDependencies,
        staff_role: ActorRole | None,
        user_message: str,
        history: Sequence[Mapping[str, str]] = (),
        thread_id: str | None = None,
        staff_account_id: str | None = None,
        staff_permissions: frozenset[str] | None = None,
        data_scope: DataScope | None = None,
        actor_role_label: str | None = None,
        on_progress: ProgressCallback | None = None,
        on_delta: DeltaCallback | None = None,
        on_step: StepEventCallback | None = None,
    ) -> CopilotTurnResult: ...
