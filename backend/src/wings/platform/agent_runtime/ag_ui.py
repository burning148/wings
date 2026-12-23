"""AG-UI 协议事件帧构造器与带 15 秒保活心跳的 SSE 流式传输（ADR-0003）。"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any

AgUiEventCallback = Callable[[dict[str, Any]], Awaitable[None]]

DEFAULT_KEEPALIVE_SECONDS: float = 15.0


def _iso_now() -> str:
    return datetime.now(tz=UTC).isoformat()


def build_run_started_event(
    *,
    thread_id: str,
    run_id: str,
    entity_type: str,
    entity_id: str,
    turn_no: int,
) -> dict[str, Any]:
    return {
        "type": "RUN_STARTED",
        "threadId": thread_id,
        "runId": run_id,
        "entityType": entity_type,
        "entityId": entity_id,
        "turnNo": turn_no,
        "timestamp": _iso_now(),
    }


def build_step_started_event(*, step_name: str, detail: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "type": "STEP_STARTED",
        "stepName": step_name,
        "timestamp": _iso_now(),
    }
    if detail is not None:
        payload["detail"] = detail
    return payload


def build_tool_call_start_event(
    *,
    tool_call_id: str,
    tool_call_name: str,
    args: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "type": "TOOL_CALL_START",
        "toolCallId": tool_call_id,
        "toolCallName": tool_call_name,
        "args": dict(args),
        "timestamp": _iso_now(),
    }


def build_tool_call_result_event(
    *,
    tool_call_id: str,
    tool_call_name: str,
    empty_reason: str | None,
    evidence_count: int,
    summary: str,
) -> dict[str, Any]:
    return {
        "type": "TOOL_CALL_RESULT",
        "toolCallId": tool_call_id,
        "toolCallName": tool_call_name,
        "emptyReason": empty_reason,
        "evidenceCount": evidence_count,
        "summary": summary,
        "timestamp": _iso_now(),
    }


def build_state_snapshot_event(*, snapshot: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "STATE_SNAPSHOT",
        "snapshot": dict(snapshot),
        "timestamp": _iso_now(),
    }


def build_interrupt_event(*, payload: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "INTERRUPT",
        "payload": dict(payload),
        "timestamp": _iso_now(),
    }


def build_run_finished_event(
    *,
    thread_id: str,
    run_id: str,
    status: str,
    outcome: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "type": "RUN_FINISHED",
        "threadId": thread_id,
        "runId": run_id,
        "status": status,
        "outcome": dict(outcome),
        "timestamp": _iso_now(),
    }


def build_run_error_event(
    *,
    thread_id: str,
    run_id: str,
    code: str,
    message: str,
) -> dict[str, Any]:
    return {
        "type": "RUN_ERROR",
        "threadId": thread_id,
        "runId": run_id,
        "code": code,
        "message": message,
        "timestamp": _iso_now(),
    }


def format_sse_frame(
    event: Mapping[str, Any],
    *,
    event_id: str | None = None,
) -> str:
    """将 AG-UI 事件字典格式化为标准 SSE 数据帧，可选携带标准 `id:` 游标。"""
    data_line = f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
    if event_id:
        return f"id: {event_id}\n{data_line}"
    return data_line


async def stream_ag_ui_sse(
    queue: asyncio.Queue[dict[str, Any] | None],
    *,
    keepalive_seconds: float = DEFAULT_KEEPALIVE_SECONDS,
) -> AsyncIterator[str]:
    """从事件队列产出 SSE 数据帧，空闲超时时发送 `: keepalive` 保活注释。"""
    while True:
        try:
            event = await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
        except TimeoutError:
            yield ": keepalive\n\n"
            continue

        if event is None:
            break
        yield format_sse_frame(event)
