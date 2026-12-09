"""AG-UI Protocol SSE streaming endpoint (`POST /api/v1/ag-ui/runs`) with DB re-entry guard."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow import (
    DEFAULT_KEEPALIVE_SECONDS,
    ComplianceReviewRunInput,
    TicketTurnInput,
    TicketWorkflowDependencies,
    build_run_error_event,
    run_compliance_review_turn,
    run_ticket_turn,
    stream_ag_ui_sse,
)
from wings.domain_ledger import ComplianceReview, Ticket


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


def build_ag_ui_router(
    *,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    get_workflow_deps: Callable[[], TicketWorkflowDependencies],
    verify_token: Callable[[Request], Awaitable[None]],
    keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
) -> APIRouter:
    """Create the AG-UI SSE streaming router with atomic PostgreSQL re-entry protection."""
    router = APIRouter(prefix="/api/v1/ag-ui", tags=["ag-ui"])

    @router.post(
        "/runs",
        operation_id="streamAgUiRun",
        responses={
            200: {
                "content": {"text/event-stream": {}},
                "description": "AG-UI SSE event stream with 15s keepalive heartbeats.",
            },
            404: {"description": "Entity not found."},
            409: {"description": "Turn already claimed or executed (DB re-entry guard)."},
        },
        dependencies=[Depends(verify_token)],
    )
    async def stream_ag_ui_run(payload: AgUiRunRequest) -> StreamingResponse:
        session_factory = get_session_factory()

        # 1. Atomic PostgreSQL re-entry guard on (entity_type, entity_id, turn_no)
        async with session_factory() as session, session.begin():
            if payload.entity_type == "Ticket":
                ticket = (
                    await session.execute(select(Ticket).where(Ticket.id == payload.entity_id))
                ).scalar_one_or_none()
                if ticket is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"Ticket '{payload.entity_id}' not found",
                    )

                claim_stmt = (
                    update(Ticket)
                    .where(
                        Ticket.id == payload.entity_id,
                        Ticket.turn_no == payload.turn_no,
                        Ticket.run_claimed_turn_no < payload.turn_no,
                    )
                    .values(run_claimed_turn_no=payload.turn_no)
                    .returning(Ticket.id)
                )
                claimed_id = (await session.execute(claim_stmt)).scalar_one_or_none()
                if claimed_id is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "code": "turn_already_claimed",
                            "message": (
                                f"Ticket '{payload.entity_id}' turn {payload.turn_no} "
                                "is already running or completed; recover UI from domain tables."
                            ),
                            "entity_type": payload.entity_type,
                            "entity_id": payload.entity_id,
                            "turn_no": payload.turn_no,
                            "status": ticket.status,
                        },
                    )
                resolved_thread_id = payload.thread_id or ticket.thread_id
            else:
                review = (
                    await session.execute(
                        select(ComplianceReview).where(ComplianceReview.id == payload.entity_id)
                    )
                ).scalar_one_or_none()
                if review is None:
                    raise HTTPException(
                        status_code=status.HTTP_404_NOT_FOUND,
                        detail=f"ComplianceReview '{payload.entity_id}' not found",
                    )
                if payload.turn_no != 1:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "code": "invalid_compliance_review_turn",
                            "message": (
                                f"ComplianceReview '{payload.entity_id}' is immutable and only "
                                "supports turn 1; submit a new revision with previous_review_id."
                            ),
                            "entity_type": payload.entity_type,
                            "entity_id": payload.entity_id,
                            "turn_no": payload.turn_no,
                            "status": review.status,
                        },
                    )
                claim_cr_stmt = (
                    update(ComplianceReview)
                    .where(
                        ComplianceReview.id == payload.entity_id,
                        ComplianceReview.run_claimed_turn_no < payload.turn_no,
                    )
                    .values(run_claimed_turn_no=payload.turn_no)
                    .returning(ComplianceReview.id)
                )
                claimed_cr_id = (await session.execute(claim_cr_stmt)).scalar_one_or_none()
                if claimed_cr_id is None:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail={
                            "code": "turn_already_claimed",
                            "message": (
                                f"ComplianceReview '{payload.entity_id}' turn {payload.turn_no} "
                                "is already running or completed; recover UI from domain tables."
                            ),
                            "entity_type": payload.entity_type,
                            "entity_id": payload.entity_id,
                            "turn_no": payload.turn_no,
                            "status": review.status,
                        },
                    )
                resolved_thread_id = payload.thread_id or review.thread_id

        deps = get_workflow_deps()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def _on_event(evt: dict[str, Any]) -> None:
            await queue.put(evt)

        async def _drive_workflow() -> None:
            try:
                if payload.entity_type == "Ticket":
                    await run_ticket_turn(
                        deps=deps,
                        turn_input=TicketTurnInput(
                            ticket_id=payload.entity_id,
                            turn_no=payload.turn_no,
                        ),
                        on_ag_ui_event=_on_event,
                    )
                else:
                    await run_compliance_review_turn(
                        deps=deps,
                        run_input=ComplianceReviewRunInput(
                            review_id=payload.entity_id,
                            turn_no=payload.turn_no,
                        ),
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
                async for chunk in stream_ag_ui_sse(queue, keepalive_seconds=keepalive_seconds):
                    yield chunk
            finally:
                if not task.done():
                    task.cancel()
                else:
                    # Retrieve any unhandled exception cleanly
                    task.exception() if not task.cancelled() else None

        return StreamingResponse(
            _sse_body(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router
