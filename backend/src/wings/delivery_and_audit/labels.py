"""面向对外答复（OutboundMessage）的强制代码级 AI 显式标识（ADR-0004）。"""

from __future__ import annotations

import re
from collections.abc import Sequence

from wings.shared import OutboundOrigin, PiiRedactor

AI_ORIGIN_LABELS: dict[OutboundOrigin, str] = {
    OutboundOrigin.AI_AUTO: "【由 AI 智能助手生成】",
    OutboundOrigin.AI_APPROVED: "【由 AI 智能助手生成】",
    OutboundOrigin.AI_EDITED_APPROVED: "【由 AI 辅助生成并经人工审核】",
    OutboundOrigin.HUMAN_TAKEOVER: "【由人工专员回复】",
    OutboundOrigin.HUMAN_AMEND: "【由人工专员回复】",
}

_KNOWN_LABELS_RE = re.compile(
    r"^\s*(?:【(?:由\s*AI\s*智能助手生成|由\s*AI\s*辅助生成并经人工审核|由人工专员回复)】\s*)+"
)


def resolve_ai_label(origin: OutboundOrigin) -> str:
    """返回指定对外答复来源（OutboundOrigin）对应的法定强制显式标识。"""
    return AI_ORIGIN_LABELS[origin]


def format_outbound_content(
    body: str,
    *,
    origin: OutboundOrigin,
    known_names: Sequence[str] = (),
) -> tuple[str, str]:
    """剥离 LLM 可能伪造的来源标签、脱敏强 PII，并在开头强制拼接法定标识。"""
    label = resolve_ai_label(origin)
    stripped = _KNOWN_LABELS_RE.sub("", body.strip()).strip()
    redacted_body = PiiRedactor().redact_text(stripped, known_names=known_names)
    formatted = f"{label}\n{redacted_body}" if redacted_body else label
    return formatted, label
