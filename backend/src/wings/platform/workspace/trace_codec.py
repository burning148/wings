"""工作会话 AI 执行轨迹（trace_json）采集、脱敏防泄与反序列化纯函数。"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping, Sequence
from typing import Any, Literal, cast

from pydantic import ValidationError

from wings.platform.workspace.schemas import (
    TraceFinishReason,
    WorkThreadTrace,
    WorkThreadTraceStep,
)
from wings.shared import PiiRedactor

# 严禁落盘或暴露至工作空间前端的内部技术字段与模型标识（不区分大小写）
FORBIDDEN_TRACE_KEYWORDS: tuple[str, ...] = (
    "provider",
    "model_id",
    "input_tokens",
    "output_tokens",
    "ttft_ms",
    "latency_ms",
    "prompt_version",
    "git_sha",
    "step_spans",
    "source_type",
    "verified_facts",
    "doubao",
    "gemini",
)

_FORBIDDEN_CHECK_RE = re.compile(
    "|".join(re.escape(token) for token in FORBIDDEN_TRACE_KEYWORDS),
    re.IGNORECASE,
)
_FORBIDDEN_SCRUB_RE = re.compile(
    r"(?:"
    + "|".join(re.escape(token) for token in FORBIDDEN_TRACE_KEYWORDS)
    + r")(?:\s*[:=]\s*[^\s,;，；]+)?",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")

_VALID_STATUSES: frozenset[str] = frozenset({"running", "done"})
_VALID_KINDS: frozenset[str] = frozenset({"thinking", "tool", "writing"})


def _normalize_whitespace(text: str) -> str:
    return _WHITESPACE_RE.sub(" ", text).strip()


def _sanitize_label(
    raw_label: str,
    *,
    redactor: PiiRedactor,
    known_names: Sequence[str],
    status: Literal["running", "done"],
) -> str:
    redacted = redactor.redact_text(raw_label, known_names=known_names)
    scrubbed = _FORBIDDEN_SCRUB_RE.sub("", redacted)
    cleaned = _normalize_whitespace(scrubbed)
    if not cleaned:
        return "正在核查业务记录" if status == "running" else "已完成步骤核查"
    return cleaned


def _sanitize_detail(
    raw_detail: Any,
    *,
    redactor: PiiRedactor,
    known_names: Sequence[str],
) -> str | None:
    if not isinstance(raw_detail, str):
        return None
    stripped = raw_detail.strip()
    if not stripped:
        return None
    if _FORBIDDEN_CHECK_RE.search(stripped):
        return None
    redacted = _normalize_whitespace(redactor.redact_text(stripped, known_names=known_names))
    if not redacted or _FORBIDDEN_CHECK_RE.search(redacted):
        return None
    return redacted


class TraceStepCollector:
    """按 `step_id` 聚合单轮 Agent 执行过程中的结构化步骤与单调耗时。"""

    def __init__(self) -> None:
        self._started_mono = time.monotonic()
        self._steps: dict[str, dict[str, Any]] = {}

    def record(self, event: Mapping[str, Any]) -> None:
        """采集或原地更新单条 `on_step` 事件，保留首次出现的步骤顺序。"""
        raw_id = event.get("step_id") or event.get("id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            return
        step_id = raw_id.strip()

        raw_label = event.get("text") if event.get("text") is not None else event.get("label")
        label = raw_label.strip() if isinstance(raw_label, str) else ""

        raw_status = event.get("status")
        status: Literal["running", "done"] = (
            cast(Literal["running", "done"], raw_status)
            if isinstance(raw_status, str) and raw_status in _VALID_STATUSES
            else "running"
        )

        raw_kind = event.get("kind")
        kind: Literal["thinking", "tool", "writing"] = (
            cast(Literal["thinking", "tool", "writing"], raw_kind)
            if isinstance(raw_kind, str) and raw_kind in _VALID_KINDS
            else "thinking"
        )

        raw_detail = event.get("detail")
        detail = raw_detail.strip() if isinstance(raw_detail, str) and raw_detail.strip() else None

        existing = self._steps.get(step_id)
        if existing is None:
            self._steps[step_id] = {
                "id": step_id,
                "label": label,
                "status": status,
                "kind": kind,
                "detail": detail,
            }
            return

        if label:
            existing["label"] = label
        existing["status"] = status
        if isinstance(raw_kind, str) and raw_kind in _VALID_KINDS:
            existing["kind"] = kind
        if detail is not None:
            existing["detail"] = detail

    async def record_async(self, event: dict[str, Any]) -> None:
        """供 `on_step` 异步回调协议直接复用的采集入口。"""
        self.record(event)

    @property
    def steps(self) -> list[dict[str, Any]]:
        return [dict(step) for step in self._steps.values()]

    def elapsed_seconds(self) -> float:
        return round(max(time.monotonic() - self._started_mono, 0.0), 2)


def sanitize_trace_for_persistence(
    steps: Sequence[Mapping[str, Any] | WorkThreadTraceStep],
    *,
    duration_seconds: float,
    finish_reason: TraceFinishReason = "completed",
    redactor: PiiRedactor | None = None,
    known_names: Sequence[str] = (),
) -> dict[str, Any] | None:
    """将执行步骤脱敏并过滤内部技术字段后序列化为可落盘的 `trace_json`。"""
    active_redactor = redactor or PiiRedactor()
    sanitized_steps: list[WorkThreadTraceStep] = []
    seen_ids: set[str] = set()

    for idx, raw_item in enumerate(steps, start=1):
        item_map: Mapping[str, Any] = (
            raw_item.model_dump() if isinstance(raw_item, WorkThreadTraceStep) else raw_item
        )

        raw_id = item_map.get("id") or item_map.get("step_id")
        candidate_id = raw_id.strip() if isinstance(raw_id, str) else ""
        if not candidate_id or _FORBIDDEN_CHECK_RE.search(candidate_id):
            step_id = f"step-{idx}"
        else:
            step_id = candidate_id
        if step_id in seen_ids:
            suffix = idx
            while f"{step_id}-{suffix}" in seen_ids:
                suffix += 1
            step_id = f"{step_id}-{suffix}"
        seen_ids.add(step_id)

        raw_status = item_map.get("status")
        step_status: Literal["running", "done"]
        if finish_reason == "completed":
            step_status = "done"
        elif isinstance(raw_status, str) and raw_status in _VALID_STATUSES:
            step_status = cast(Literal["running", "done"], raw_status)
        else:
            step_status = "done"

        raw_kind = item_map.get("kind")
        step_kind: Literal["thinking", "tool", "writing"] = (
            cast(Literal["thinking", "tool", "writing"], raw_kind)
            if isinstance(raw_kind, str) and raw_kind in _VALID_KINDS
            else "thinking"
        )

        raw_label = (
            item_map.get("label") if item_map.get("label") is not None else item_map.get("text")
        )
        label_str = raw_label if isinstance(raw_label, str) else ""
        clean_label = _sanitize_label(
            label_str,
            redactor=active_redactor,
            known_names=known_names,
            status=step_status,
        )
        clean_detail = _sanitize_detail(
            item_map.get("detail"),
            redactor=active_redactor,
            known_names=known_names,
        )
        sanitized_steps.append(
            WorkThreadTraceStep(
                id=step_id,
                label=clean_label,
                status=step_status,
                kind=step_kind,
                detail=clean_detail,
            )
        )

    if not sanitized_steps:
        return None

    trace = WorkThreadTrace(
        steps=sanitized_steps,
        duration_seconds=round(max(float(duration_seconds), 0.0), 2),
        finish_reason=finish_reason,
    )
    return trace.model_dump(mode="json")


def parse_persisted_trace(raw: Any) -> WorkThreadTrace | None:
    """防御性反序列化 `work_thread_messages.trace_json` 为 `WorkThreadTrace`。"""
    if not isinstance(raw, dict):
        return None
    try:
        trace = WorkThreadTrace.model_validate(raw)
    except ValidationError:
        return None
    if not trace.steps:
        return None
    return trace
