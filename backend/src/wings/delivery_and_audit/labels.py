"""Mandatory code-level AI explicit disclosure labels for OutboundMessage (ADR-0004)."""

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
    """Return the mandatory statutory disclosure label for an OutboundOrigin."""
    return AI_ORIGIN_LABELS[origin]


def format_outbound_content(
    body: str,
    *,
    origin: OutboundOrigin,
    known_names: Sequence[str] = (),
) -> tuple[str, str]:
    """Strip any LLM-forged disclosure tag, redact strong PII, and prepend the mandatory label."""
    label = resolve_ai_label(origin)
    stripped = _KNOWN_LABELS_RE.sub("", body.strip()).strip()
    redacted_body = PiiRedactor().redact_text(stripped, known_names=known_names)
    formatted = f"{label}\n{redacted_body}" if redacted_body else label
    return formatted, label
