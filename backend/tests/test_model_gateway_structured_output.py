"""三阶段结构化输出降级与 Fail-Closed 耗尽兜底的行为测试。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, Field

from wings.model_gateway import (
    FakeLLMProviderAdapter,
    GatewayMessage,
    GatewayRequest,
    InMemorySpendReader,
    ModelGateway,
    ModelTier,
    ProviderName,
    ScriptedResponse,
    StructuredOutputDegradationError,
    TokenUsage,
    ToolCall,
    load_pricing_catalog,
    load_routing_config,
)
from wings.shared import RiskLevel

REPO_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


class SampleDispositionDraft(BaseModel):
    """代表拟议处置方案（DispositionPlan）草稿的标准结构化输出契约。"""

    model_config = ConfigDict(extra="forbid")

    risk_level: RiskLevel
    summary: str = Field(min_length=1)
    requires_human_approval: bool


def _make_gateway(primary: FakeLLMProviderAdapter) -> ModelGateway:
    routing = load_routing_config(REPO_CONFIG_DIR / "model_routing.yaml")
    pricing = load_pricing_catalog(REPO_CONFIG_DIR / "pricing_catalog.yaml")
    return ModelGateway(
        routing=routing,
        pricing=pricing,
        adapters={
            ProviderName.DOUBAO_ARK: primary,
            ProviderName.GOOGLE_GEMINI: FakeLLMProviderAdapter(
                provider_name=ProviderName.GOOGLE_GEMINI
            ),
        },
        spend_reader=InMemorySpendReader(),
    )


async def test_stage1_native_strict_schema_succeeds_directly() -> None:
    primary = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=(
                    '{"risk_level": "low", "summary": "已核验班次与发薪一致", '
                    '"requires_human_approval": false}'
                ),
                usage=TokenUsage(input_tokens=1_000, output_tokens=200),
            )
        ],
    )
    gateway = _make_gateway(primary)

    result = await gateway.invoke_structured(
        GatewayRequest(
            tier=ModelTier.STANDARD,
            messages=[GatewayMessage(role="user", content="核对班次工时")],
        ),
        SampleDispositionDraft,
    )

    assert result.degradation_stage == "strict_schema"
    assert result.parsed == SampleDispositionDraft(
        risk_level=RiskLevel.LOW,
        summary="已核验班次与发薪一致",
        requires_human_approval=False,
    )
    assert len(primary.recorded_invocations) == 1
    assert primary.recorded_invocations[0].structured_mode == "strict_schema"
    assert primary.recorded_invocations[0].response_schema_name == "SampleDispositionDraft"
    assert result.total_estimated_cost_cny > Decimal("0")


async def test_degrades_from_strict_schema_to_stage2_tool_calling_extraction() -> None:
    primary = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            # 第 1 阶段返回纯文本而非 JSON -> 严格校验失败
            ScriptedResponse(
                content="抱歉，该工单存在扣款争议，建议转交人工审批。",
                usage=TokenUsage(input_tokens=1_000, output_tokens=100),
            ),
            # 第 2 阶段返回合法的工具调用抽取载荷
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="extract_1",
                        name="extract_SampleDispositionDraft",
                        arguments={
                            "risk_level": "medium",
                            "summary": "扣款原因需人工复核",
                            "requires_human_approval": True,
                        },
                    )
                ],
                usage=TokenUsage(input_tokens=1_200, output_tokens=150),
            ),
        ],
    )
    gateway = _make_gateway(primary)

    result = await gateway.invoke_structured(
        GatewayRequest(
            tier=ModelTier.STANDARD,
            messages=[GatewayMessage(role="user", content="为什么扣了我50元？")],
        ),
        SampleDispositionDraft,
    )

    assert result.degradation_stage == "tool_calling"
    assert result.parsed.risk_level == RiskLevel.MEDIUM
    assert result.parsed.requires_human_approval is True
    assert [inv.structured_mode for inv in primary.recorded_invocations] == [
        "strict_schema",
        "tool_calling",
    ]
    assert any(
        tool.name == "extract_SampleDispositionDraft"
        for tool in primary.recorded_invocations[1].tools
    )
    assert result.total_estimated_cost_cny > result.gateway_response.estimated_cost_cny


async def test_degrades_to_stage3_controlled_json_repair_retry_with_markdown_fence() -> None:
    primary = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            # 第 1 阶段返回非法 JSON
            ScriptedResponse(content="{not valid json"),
            # 第 2 阶段工具调用缺少必填字段
            ScriptedResponse(
                tool_calls=[
                    ToolCall(
                        id="extract_bad",
                        name="extract_SampleDispositionDraft",
                        arguments={"risk_level": "high"},
                    )
                ]
            ),
            # 第 3 阶段受控 JSON 修复返回包裹在 Markdown 代码块中的有效 JSON
            ScriptedResponse(
                content=(
                    "```json\n"
                    '{"risk_level": "high", "summary": "涉及工伤投诉，强制风控审批", '
                    '"requires_human_approval": true}\n'
                    "```"
                )
            ),
        ],
    )
    gateway = _make_gateway(primary)

    result = await gateway.invoke_structured(
        GatewayRequest(
            tier=ModelTier.REASONING,
            messages=[GatewayMessage(role="user", content="在门店摔伤了没人管")],
        ),
        SampleDispositionDraft,
    )

    assert result.degradation_stage == "json_repair"
    assert result.parsed.risk_level == RiskLevel.HIGH
    assert result.parsed.requires_human_approval is True
    assert [inv.structured_mode for inv in primary.recorded_invocations] == [
        "strict_schema",
        "tool_calling",
        "json_object",
    ]


async def test_all_three_stages_failing_raises_degradation_error_for_hitl() -> None:
    primary = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(content="plain text 1"),
            ScriptedResponse(content="no tool call emitted"),
            ScriptedResponse(content='{"risk_level": "unknown_level", "summary": ""}'),
        ],
    )
    gateway = _make_gateway(primary)

    with pytest.raises(StructuredOutputDegradationError) as exc_info:
        await gateway.invoke_structured(
            GatewayRequest(
                tier=ModelTier.STANDARD,
                messages=[GatewayMessage(role="user", content="解析争议")],
            ),
            SampleDispositionDraft,
        )

    assert exc_info.value.code == "structured_output_degradation_failed"
    assert exc_info.value.schema_name == "SampleDispositionDraft"
    assert exc_info.value.stages_tried == ["strict_schema", "tool_calling", "json_repair"]
    assert exc_info.value.last_error
    assert len(primary.recorded_invocations) == 3
