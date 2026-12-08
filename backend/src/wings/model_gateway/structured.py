"""3-stage structured output parsing and degradation contracts."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ValidationError

from wings.model_gateway.types import GatewayResponse

DegradationStage = Literal["strict_schema", "tool_calling", "json_repair"]

_CODE_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*(?P<body>.*?)\s*```\s*$",
    re.DOTALL | re.IGNORECASE,
)


@dataclass(frozen=True)
class StructuredGatewayResponse[OutputModelT: BaseModel]:
    """Validated structured output along with degradation stage and cumulative cost."""

    parsed: OutputModelT
    degradation_stage: DegradationStage
    gateway_response: GatewayResponse
    total_estimated_cost_cny: Decimal
    stage_responses: tuple[GatewayResponse, ...] = ()


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw model text, safely stripping markdown code fences."""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty response content; expected JSON object")

    fence_match = _CODE_FENCE_RE.match(text)
    if fence_match is not None:
        text = fence_match.group("body").strip()

    try:
        parsed: Any = json.loads(text)
    except json.JSONDecodeError:
        # Attempt bounded extraction of the outermost {...} object
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            msg = f"Response does not contain a valid JSON object: {text[:120]}"
            raise ValueError(msg) from None
        parsed = json.loads(text[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed  # pyright: ignore[reportUnknownVariableType]


def validate_model_payload[OutputModelT: BaseModel](
    output_model: type[OutputModelT],
    payload: dict[str, Any],
) -> OutputModelT:
    """Validate a dictionary against a Pydantic v2 output model."""
    try:
        return output_model.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc
