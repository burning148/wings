"""Backend-driven confirmation action projection helpers (ADR-0008)."""

from __future__ import annotations

DEFAULT_ACTION_SUCCESS_MESSAGES: dict[str, str] = {
    "escalate": "已升级转交风控审核员，当前工作会话切换为只读跟进",
    "takeover": "已确认转为人工接管",
    "amend": "已追加发出更正说明并完成存证留痕",
}

FALLBACK_ACTION_SUCCESS_MESSAGE = "已完成确认操作并完成存证留痕"


def resolve_action_success_message(
    kind: str,
    custom_message: str | None = None,
) -> str:
    """Resolve UI confirmation toast text from backend action metadata."""
    if custom_message is not None and custom_message.strip():
        return custom_message.strip()
    return DEFAULT_ACTION_SUCCESS_MESSAGES.get(kind.strip(), FALLBACK_ACTION_SUCCESS_MESSAGE)
