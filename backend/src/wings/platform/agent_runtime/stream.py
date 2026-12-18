"""Unified PII-safe streaming primitives and StreamSink protocol (ADR-0009)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, runtime_checkable

from wings.platform.agent_runtime.types import ActionProposalPayload
from wings.shared import PiiRedactor

ProgressCallback = Callable[[str], Awaitable[None]]
DeltaCallback = Callable[[str], Awaitable[None]]
StepStatus = Literal["running", "done"]
StepKind = Literal["thinking", "tool", "writing"]
StepEventCallback = Callable[[dict[str, Any]], Awaitable[None]]
AgUiEventCallback = Callable[[dict[str, Any]], Awaitable[None]]

_SIMPLE_ESCAPES: dict[str, str] = {
    '"': '"',
    "\\": "\\",
    "/": "/",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
}


class IncrementalJsonStringFieldExtractor:
    """Incrementally extract and unescape a single JSON string property from streamed chunks."""

    def __init__(self, field_name: str = "reply_text") -> None:
        self._field_pattern = re.compile(rf'"{re.escape(field_name)}"\s*:\s*"')
        self._state: Literal["searching", "in_value", "done"] = "searching"
        self._buf = ""

    @property
    def done(self) -> bool:
        return self._state == "done"

    def feed(self, chunk: str) -> str:
        """Consume a raw LLM token chunk and return any newly decoded prose characters."""
        if not chunk or self._state == "done":
            return ""
        self._buf += chunk

        if self._state == "searching":
            match = self._search_field_start()
            if match is None:
                if len(self._buf) > 128:
                    self._buf = self._buf[-128:]
                return ""
            self._buf = self._buf[match.end() :]
            self._state = "in_value"

        out: list[str] = []
        idx = 0
        buf = self._buf
        length = len(buf)
        while idx < length:
            ch = buf[idx]
            if ch == '"':
                self._buf = ""
                self._state = "done"
                return "".join(out)
            if ch == "\\":
                if idx + 1 >= length:
                    break
                nxt = buf[idx + 1]
                if nxt == "u":
                    if idx + 6 > length:
                        break
                    hex_part = buf[idx + 2 : idx + 6]
                    try:
                        out.append(chr(int(hex_part, 16)))
                        idx += 6
                        continue
                    except ValueError:
                        out.append(ch)
                        idx += 1
                        continue
                mapped = _SIMPLE_ESCAPES.get(nxt)
                if mapped is not None:
                    out.append(mapped)
                    idx += 2
                    continue
                out.append(nxt)
                idx += 2
                continue
            out.append(ch)
            idx += 1

        self._buf = buf[idx:]
        return "".join(out)

    def _search_field_start(self) -> re.Match[str] | None:
        for match in self._field_pattern.finditer(self._buf):
            prefix = self._buf[: match.start()].rstrip()
            if not prefix or prefix[-1] in "{,":
                return match
        return None


class SafeReplyDeltaEmitter:
    """Redact streamed JSON prose field with a lookahead window before emitting deltas."""

    _HOLDBACK_CHARS = 20

    def __init__(
        self,
        *,
        redactor: PiiRedactor,
        known_names: tuple[str, ...] | list[str],
        on_delta: DeltaCallback | None,
        field_name: str = "reply_text",
    ) -> None:
        self._redactor = redactor
        self._known_names = list(known_names)
        self._on_delta = on_delta
        self._extractor = IncrementalJsonStringFieldExtractor(field_name=field_name)
        self._pending: str = ""
        self.emitted_any = False

    async def handle_raw_chunk(self, raw_chunk: str) -> None:
        if self._on_delta is None or not raw_chunk:
            return
        decoded = self._extractor.feed(raw_chunk)
        if not decoded:
            return
        self._pending += decoded
        if len(self._pending) <= self._HOLDBACK_CHARS:
            return
        scrubbed = self._redactor.redact_text(self._pending, known_names=self._known_names)
        if len(scrubbed) <= self._HOLDBACK_CHARS:
            self._pending = scrubbed
            return
        cut = len(scrubbed) - self._HOLDBACK_CHARS
        last_open = scrubbed.rfind("[", 0, cut)
        last_close = scrubbed.rfind("]", 0, cut)
        if last_open > last_close:
            cut = last_open
        if cut <= 0:
            self._pending = scrubbed
            return
        emit_part = scrubbed[:cut]
        self._pending = scrubbed[cut:]
        if emit_part:
            self.emitted_any = True
            await self._on_delta(emit_part)

    async def flush(self) -> None:
        if self._on_delta is None or not self._pending:
            return
        scrubbed = self._redactor.redact_text(self._pending, known_names=self._known_names)
        self._pending = ""
        if scrubbed:
            self.emitted_any = True
            await self._on_delta(scrubbed)


async def emit_chunked_reply_deltas(
    reply_text: str,
    on_delta: DeltaCallback | None,
    *,
    chunk_size: int = 16,
) -> None:
    """Emit redacted reply prose in smooth chunks when live delta extraction emitted nothing."""
    if on_delta is None or not reply_text:
        return
    for idx in range(0, len(reply_text), chunk_size):
        await on_delta(reply_text[idx : idx + chunk_size])
        await asyncio.sleep(0)


TOOL_PROGRESS_LABELS: dict[str, str] = {
    "search_workers_read_only": "正在检索零工档案与站点头像…",
    "get_worker_recent_shifts_and_payouts": "正在核对近 7 天班次与结算明细…",
    "get_worker_shift_attendance": "正在核对排班与实际打卡记录…",
    "get_worker_payout_breakdown": "正在核对报酬、加班补贴与扣款明细…",
    "get_worker_engagement_summary": "正在核对零工履约与签约状态…",
    "get_settlement_batch_summary": "正在核验企业结算批次与异常项…",
    "get_settlement_batch_audit": "正在核验企业结算批次“四流合一”明细…",
    "get_client_compliance_profile": "正在核对用工企业合规档案…",
    "get_high_risk_pending_overview": "正在汇总当前高危待确认事项…",
    "search_compliance_rules": "正在对照用工合规规则与地方口径…",
}

TOOL_DONE_LABELS: dict[str, str] = {
    "search_workers_read_only": "已检索零工档案与站点信息",
    "get_worker_recent_shifts_and_payouts": "已核对近 7 天班次与结算明细",
    "get_worker_shift_attendance": "已核对排班与实际打卡记录",
    "get_worker_payout_breakdown": "已核对报酬、加班补贴与扣款明细",
    "get_worker_engagement_summary": "已核对零工履约与签约状态",
    "get_settlement_batch_summary": "已核验企业结算批次与异常项",
    "get_settlement_batch_audit": "已核验企业结算批次“四流合一”明细",
    "get_client_compliance_profile": "已核对用工企业合规档案",
    "get_high_risk_pending_overview": "已汇总当前高危待确认事项",
    "search_compliance_rules": "已对照用工合规规则与地方口径",
}


async def emit_step_event(
    *,
    step_id: str,
    label: str,
    status: StepStatus,
    kind: StepKind,
    on_step: StepEventCallback | None = None,
    on_progress: ProgressCallback | None = None,
    detail: str | None = None,
) -> None:
    """Emit a structured business-readable progress step, falling back to plain on_progress."""
    if on_step is not None:
        event: dict[str, Any] = {
            "type": "progress",
            "text": label,
            "step_id": step_id,
            "status": status,
            "kind": kind,
        }
        if detail:
            event["detail"] = detail
        await on_step(event)
        return
    if on_progress is not None and status == "running":
        await on_progress(label)


@runtime_checkable
class StreamSink(Protocol):
    """Unified streaming event sink consumed by AgentLoopRunner."""

    async def emit_step(
        self,
        *,
        step_id: str,
        label: str,
        status: StepStatus,
        kind: StepKind,
        detail: str | None = None,
    ) -> None: ...

    async def emit_delta(self, chunk: str) -> None: ...

    async def emit_tool_start(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        args: Mapping[str, Any],
    ) -> None: ...

    async def emit_tool_result(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        summary: str,
        evidence_count: int,
        empty_reason: str | None = None,
    ) -> None: ...

    async def emit_policy_interrupt(self, proposal: ActionProposalPayload) -> None: ...


class NoOpStreamSink:
    """Silent StreamSink for headless/batch executions."""

    async def emit_step(
        self,
        *,
        step_id: str,
        label: str,
        status: StepStatus,
        kind: StepKind,
        detail: str | None = None,
    ) -> None:
        del step_id, label, status, kind, detail

    async def emit_delta(self, chunk: str) -> None:
        del chunk

    async def emit_tool_start(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        args: Mapping[str, Any],
    ) -> None:
        del tool_call_id, tool_name, args

    async def emit_tool_result(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        summary: str,
        evidence_count: int,
        empty_reason: str | None = None,
    ) -> None:
        del tool_call_id, tool_name, summary, evidence_count, empty_reason

    async def emit_policy_interrupt(self, proposal: ActionProposalPayload) -> None:
        del proposal


class CallbackStreamSink:
    """Bridge StreamSink calls onto step/progress/delta/AG-UI async callbacks."""

    def __init__(
        self,
        *,
        on_step: StepEventCallback | None = None,
        on_progress: ProgressCallback | None = None,
        on_delta: DeltaCallback | None = None,
        on_ag_ui_event: AgUiEventCallback | None = None,
        emit_tool_steps: bool = False,
    ) -> None:
        self._on_step = on_step
        self._on_progress = on_progress
        self._on_delta = on_delta
        self._on_ag_ui_event = on_ag_ui_event
        self._emit_tool_steps = emit_tool_steps

    async def emit_step(
        self,
        *,
        step_id: str,
        label: str,
        status: StepStatus,
        kind: StepKind,
        detail: str | None = None,
    ) -> None:
        if self._on_step is not None:
            event: dict[str, Any] = {
                "type": "progress",
                "text": label,
                "step_id": step_id,
                "status": status,
                "kind": kind,
            }
            if detail:
                event["detail"] = detail
            await self._on_step(event)
        elif self._on_progress is not None and status == "running":
            await self._on_progress(label)

        if self._on_ag_ui_event is not None and status == "running":
            payload: dict[str, Any] = {
                "type": "STEP_STARTED",
                "stepName": step_id,
                "timestamp": datetime.now(tz=UTC).isoformat(),
            }
            if detail:
                payload["detail"] = detail
            await self._on_ag_ui_event(payload)

    async def emit_delta(self, chunk: str) -> None:
        if self._on_delta is not None and chunk:
            await self._on_delta(chunk)

    async def emit_tool_start(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        args: Mapping[str, Any],
    ) -> None:
        if self._emit_tool_steps:
            await self.emit_step(
                step_id=f"tool:{tool_call_id}",
                label=TOOL_PROGRESS_LABELS.get(tool_name, "正在核查相关业务记录…"),
                status="running",
                kind="tool",
            )
        if self._on_ag_ui_event is not None:
            await self._on_ag_ui_event(
                {
                    "type": "TOOL_CALL_START",
                    "toolCallId": tool_call_id,
                    "toolCallName": tool_name,
                    "args": dict(args),
                    "timestamp": datetime.now(tz=UTC).isoformat(),
                }
            )

    async def emit_tool_result(
        self,
        *,
        tool_call_id: str,
        tool_name: str,
        summary: str,
        evidence_count: int,
        empty_reason: str | None = None,
    ) -> None:
        if self._emit_tool_steps:
            await self.emit_step(
                step_id=f"tool:{tool_call_id}",
                label=TOOL_DONE_LABELS.get(tool_name, "已完成相关业务记录核查"),
                status="done",
                kind="tool",
                detail=f"命中 {evidence_count} 条业务依据" if evidence_count else None,
            )
        if self._on_ag_ui_event is not None:
            await self._on_ag_ui_event(
                {
                    "type": "TOOL_CALL_RESULT",
                    "toolCallId": tool_call_id,
                    "toolCallName": tool_name,
                    "emptyReason": empty_reason,
                    "evidenceCount": evidence_count,
                    "summary": summary,
                    "timestamp": datetime.now(tz=UTC).isoformat(),
                }
            )

    async def emit_policy_interrupt(self, proposal: ActionProposalPayload) -> None:
        if self._on_ag_ui_event is not None:
            await self._on_ag_ui_event(
                {
                    "type": "INTERRUPT",
                    "payload": proposal.model_dump(mode="json"),
                    "timestamp": datetime.now(tz=UTC).isoformat(),
                }
            )
