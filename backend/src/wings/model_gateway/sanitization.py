"""Cross-provider message sanitization: strips encrypted thought signatures before fallback."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

from wings.model_gateway.types import GatewayMessage

THOUGHT_SIGNATURE_KEYS: frozenset[str] = frozenset(
    {
        "thought_signature",
        "thought_signatures",
        "thinking_signature",
        "reasoning_signature",
        "google_thought_signature",
        "ark_reasoning_signature",
        "encrypted_content",
        "encrypted_reasoning",
        "encrypted_thought",
        "signature",
        "reasoning_details",
        "thought_blocks",
    }
)


def _strip_recursive(value: Any) -> tuple[Any, bool]:
    if isinstance(value, dict):
        mapping = cast(dict[str, Any], value)
        cleaned: dict[str, Any] = {}
        stripped_any = False
        for key, item in mapping.items():
            if key in THOUGHT_SIGNATURE_KEYS:
                stripped_any = True
                continue
            cleaned_item, nested_stripped = _strip_recursive(item)
            if nested_stripped:
                stripped_any = True
            cleaned[key] = cleaned_item
        return cleaned, stripped_any

    if isinstance(value, list):
        seq = cast(list[Any], value)
        cleaned_list: list[Any] = []
        stripped_any = False
        for item in seq:
            cleaned_item, nested_stripped = _strip_recursive(item)
            if nested_stripped:
                stripped_any = True
            cleaned_list.append(cleaned_item)
        return cleaned_list, stripped_any

    return value, False


def strip_provider_thought_signatures(
    messages: Sequence[GatewayMessage],
) -> tuple[list[GatewayMessage], bool]:
    """Deep-copy messages and strip source-provider encrypted thought signatures & reasoning.

    Prevents HTTP 400 rejections when falling back across different model providers
    (e.g., Doubao Ark <-> Google Gemini).
    """
    sanitized: list[GatewayMessage] = []
    stripped_any = False

    for msg in messages:
        cleaned_meta_raw, meta_stripped = _strip_recursive(msg.provider_metadata)
        cleaned_meta = cast(dict[str, Any], cleaned_meta_raw)
        reasoning_stripped = msg.reasoning_content is not None
        if meta_stripped or reasoning_stripped:
            stripped_any = True

        sanitized.append(
            msg.model_copy(
                update={
                    "reasoning_content": None,
                    "provider_metadata": cleaned_meta,
                },
                deep=True,
            )
        )

    return sanitized, stripped_any
