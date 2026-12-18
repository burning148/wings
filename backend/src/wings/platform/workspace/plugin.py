"""Platform Workspace plugin contracts & runner protocols (ADR-0008 / ADR-0009)."""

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
from wings.shared import ActorRole, EvidenceCitation, RiskLevel


@dataclass(frozen=True, slots=True)
class WorkItemCommandContext:
    """Context loaded by a WorkItemPlugin for running a conversational ThreadCommand."""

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
    """Atomic DB claim descriptor returned when claiming a WorkItem turn for execution."""

    entity_type: str
    entity_id: str
    turn_no: int
    thread_id: str


@runtime_checkable
class WorkItemWorkspacePlugin(WorkItemPlugin, Protocol):
    """Extended WorkItemPlugin contract supporting Workspace projections & SSE execution."""

    async def list_workspace_summaries(
        self,
        session: AsyncSession,
        *,
        staff_role: ActorRole,
        explicit_by_id: Mapping[str, WorkThread],
    ) -> list[WorkThreadSummary]: ...

    async def build_workspace_detail(
        self,
        session: AsyncSession,
        *,
        work_item_id: str,
        staff_role: ActorRole,
        explicit_thread: WorkThread | None,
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


class ThreadCommandRunner(Protocol):
    """Callable protocol for executing a conversational command on a WorkItem thread."""

    async def __call__(
        self,
        *,
        deps: WorkflowDependencies,
        staff_role: ActorRole,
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
        on_progress: ProgressCallback | None = None,
        on_delta: DeltaCallback | None = None,
        on_step: StepEventCallback | None = None,
    ) -> ThreadCommandResult: ...


class CopilotTurnRunner(Protocol):
    """Callable protocol for executing a read-only free Copilot turn."""

    async def __call__(
        self,
        *,
        deps: WorkflowDependencies,
        staff_role: ActorRole,
        user_message: str,
        history: Sequence[Mapping[str, str]] = (),
        thread_id: str | None = None,
        on_progress: ProgressCallback | None = None,
        on_delta: DeltaCallback | None = None,
        on_step: StepEventCallback | None = None,
    ) -> CopilotTurnResult: ...
