"""统一的 PII 脱敏流式原语与 StreamSink 协议（ADR-0009）。"""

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
    """从流式分片中增量提取并反转义单个 JSON 字符串属性。"""

    def __init__(self, field_name: str = "reply_text") -> None:
        self._field_pattern = re.compile(rf'"{re.escape(field_name)}"\s*:\s*"')
        self._state: Literal["searching", "in_value", "done"] = "searching"
        self._buf = ""
        self._pending_high_surrogate: int | None = None

    @property
    def done(self) -> bool:
        return self._state == "done"

    def feed(self, chunk: str) -> str:
        """消费原始 LLM Token 分片并返回新解码的正文字符。"""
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
        def _flush_pending_surrogate() -> None:
            if self._pending_high_surrogate is not None:
                out.append("\ufffd")
                self._pending_high_surrogate = None

        while idx < length:
            ch = buf[idx]
            if ch == '"':
                _flush_pending_surrogate()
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
                        code = int(hex_part, 16)
                    except ValueError:
                        _flush_pending_surrogate()
                        out.append(ch)
                        idx += 1
                        continue
                    # 合并跨分片拆分的 UTF-16 高低代理对，孤立代理降级为替换字符避免 SSE 编码崩溃
                    if 0xD800 <= code <= 0xDBFF:
                        _flush_pending_surrogate()
                        self._pending_high_surrogate = code
                    elif 0xDC00 <= code <= 0xDFFF:
                        if self._pending_high_surrogate is not None:
                            hi = self._pending_high_surrogate
                            self._pending_high_surrogate = None
                            combined = 0x10000 + ((hi - 0xD800) << 10) + (code - 0xDC00)
                            out.append(chr(combined))
                        else:
                            out.append("\ufffd")
                    else:
                        _flush_pending_surrogate()
                        out.append(chr(code))
                    idx += 6
                    continue
                _flush_pending_surrogate()
                mapped = _SIMPLE_ESCAPES.get(nxt)
                if mapped is not None:
                    out.append(mapped)
                    idx += 2
                    continue
                out.append(nxt)
                idx += 2
                continue
            _flush_pending_surrogate()
            ord_ch = ord(ch)
            out.append("\ufffd" if 0xD800 <= ord_ch <= 0xDFFF else ch)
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
    """使用前瞻缓冲窗口对流式 JSON 正文字段进行 PII 脱敏后再发射增量。"""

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
    """当实时增量提取未产出任何内容时，按平滑分块发射已脱敏的答复正文。"""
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
    """发射结构化的业务可读进度步骤，未提供回调时回退到纯文本 on_progress。"""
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
    """由 AgentLoopRunner 消费的统一流式事件接收器协议。"""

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
    """用于无头/批处理执行的静默 StreamSink 实现。"""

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
    """将 StreamSink 调用桥接到步骤、进度、增量与 AG-UI 异步回调。"""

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
