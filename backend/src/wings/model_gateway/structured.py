"""三阶段结构化输出解析与降级契约。"""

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
    """经校验的结构化输出，附带降级阶段与累计成本。"""

    parsed: OutputModelT
    degradation_stage: DegradationStage
    gateway_response: GatewayResponse
    total_estimated_cost_cny: Decimal
    stage_responses: tuple[GatewayResponse, ...] = ()


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """从模型原始文本中解析 JSON 对象，安全剥离 Markdown 代码围栏。"""
    text = raw_text.strip()
    if not text:
        raise ValueError("Empty response content; expected JSON object")

    fence_match = _CODE_FENCE_RE.match(text)
    if fence_match is not None:
        text = fence_match.group("body").strip()

    try:
        parsed: Any = json.loads(text)
    except json.JSONDecodeError:
        # 尝试有界提取最外层的 {...} 对象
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
    """按 Pydantic v2 输出模型校验字典载荷。"""
    try:
        return output_model.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(str(exc)) from exc
