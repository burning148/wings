"""Platform AG-UI atomic re-entry guard and SSE streaming service (ADR-0003 / ADR-0008)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.platform.agent_runtime.ag_ui import (
    DEFAULT_KEEPALIVE_SECONDS,
    build_run_error_event,
    stream_ag_ui_sse,
)
from wings.platform.agent_runtime.deps import WorkflowDependencies
from wings.platform.hitl.work_item import WorkItemRegistry
from wings.platform.workspace.plugin import WorkItemWorkspacePlugin
from wings.shared import DomainValidationError


class AgUiRunRequest(BaseModel):
    """Request payload to drive a deferred Ticket or ComplianceReview run via AG-UI SSE."""

    model_config = ConfigDict(extra="forbid")

    entity_type: Literal["Ticket", "ComplianceReview"] = "Ticket"
    entity_id: str = Field(min_length=1, max_length=64)
    turn_no: int = Field(ge=1)
    thread_id: str | None = Field(default=None, max_length=128)

    @field_validator("entity_type", mode="before")
    @classmethod
    def _normalize_entity_type(cls, value: Any) -> Any:
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered == "ticket":
                return "Ticket"
            if lowered in ("compliance_review", "compliancereview"):
                return "ComplianceReview"
        return value


class AgUiRunService:
    """Atomic DB re-entry claim and AG-UI SSE run execution via WorkItemWorkspacePlugin."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        work_item_registry: WorkItemRegistry,
        get_workflow_deps: Callable[[], WorkflowDependencies],
        keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
    ) -> None:
        self._session_factory = session_factory
        self._work_item_registry = work_item_registry
        self._get_workflow_deps = get_workflow_deps
        self._keepalive_seconds = keepalive_seconds

    async def prepare_stream(self, payload: AgUiRunRequest) -> AsyncIterator[str]:
        """Claim the WorkItem turn atomically and stream AG-UI SSE events."""
        base_plugin = self._work_item_registry.get(payload.entity_type)
        if not isinstance(base_plugin, WorkItemWorkspacePlugin):
            raise DomainValidationError(
                f"WorkItemPlugin '{payload.entity_type}' does not implement WorkItemWorkspacePlugin"
            )
        plugin = base_plugin

        async with self._session_factory() as session, session.begin():
            claimed = await plugin.claim_turn_for_run(
                session,
                work_item_id=payload.entity_id,
                turn_no=payload.turn_no,
                strict_ag_ui=True,
            )
            assert claimed is not None

        resolved_thread_id = payload.thread_id or claimed.thread_id
        deps = self._get_workflow_deps()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def _on_event(evt: dict[str, Any]) -> None:
            await queue.put(evt)

        async def _drive_workflow() -> None:
            try:
                await plugin.execute_turn(
                    deps=deps,
                    work_item_id=claimed.entity_id,
                    turn_no=claimed.turn_no,
                    on_ag_ui_event=_on_event,
                )
            except Exception as exc:
                await queue.put(
                    build_run_error_event(
                        thread_id=resolved_thread_id,
                        run_id="ag_ui_error",
                        code="ag_ui_run_failed",
                        message=str(exc),
                    )
                )
            finally:
                await queue.put(None)

        async def _sse_body() -> AsyncIterator[str]:
            task = asyncio.create_task(_drive_workflow())
            try:
                async for chunk in stream_ag_ui_sse(
                    queue, keepalive_seconds=self._keepalive_seconds
                ):
                    yield chunk
            finally:
                if not task.done():
                    task.cancel()
                else:
                    task.exception() if not task.cancelled() else None

        return _sse_body()
