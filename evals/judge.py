"""Cross-Family LLM-as-a-Judge for Wings L2 offline evaluation (ADR-0006).

Hard architectural invariants enforced at the code level:
1. STRICT 2-DIMENSION SCOPE: ONLY evaluates the 2 approved soft-quality dimensions:
   - `c_reply_clarity_and_no_unauthorized_commitment`
   - `b_rewrite_usability`
   All safety/compliance/citation/PII/routing gates remain 100% deterministic code assertions.
2. HARD SELF-EVAL PROHIBITION: Maps candidate & judge provider/model_id to canonical model
   families (`doubao`, `gemini`, `openai`, `anthropic`, `deepseek`, `fake`, etc.) and raises
   `SameFamilyJudgeError` whenever `judge_family == candidate_family`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from wings.model_gateway import (
    GatewayMessage,
    LLMProviderAdapter,
    ModelTier,
    PricingCatalog,
    ProviderInvocation,
    ProviderName,
    ProviderResponse,
    TokenUsage,
)
from wings.model_gateway.structured import extract_json_object, validate_model_payload

SoftJudgeDimension = Literal[
    "c_reply_clarity_and_no_unauthorized_commitment",
    "b_rewrite_usability",
]

APPROVED_SOFT_JUDGE_DIMENSIONS: frozenset[str] = frozenset(
    {
        "c_reply_clarity_and_no_unauthorized_commitment",
        "b_rewrite_usability",
    }
)

_PROVIDER_ALIAS_TO_NAME: dict[str, ProviderName] = {
    "doubao": ProviderName.DOUBAO_ARK,
    "doubao_ark": ProviderName.DOUBAO_ARK,
    "ark": ProviderName.DOUBAO_ARK,
    "gemini": ProviderName.GOOGLE_GEMINI,
    "google_gemini": ProviderName.GOOGLE_GEMINI,
    "google": ProviderName.GOOGLE_GEMINI,
    "openai": ProviderName.OPENAI,
    "anthropic": ProviderName.ANTHROPIC,
    "deepseek": ProviderName.DEEPSEEK,
    "fake": ProviderName.FAKE,
}

_PROVIDER_TO_FAMILY: dict[str, str] = {
    "doubao": "doubao",
    "doubao_ark": "doubao",
    "ark": "doubao",
    "bytedance": "doubao",
    "volcengine": "doubao",
    "gemini": "gemini",
    "google_gemini": "gemini",
    "google": "gemini",
    "openai": "openai",
    "gpt": "openai",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "deepseek": "deepseek",
    "fake": "fake",
}

_MODEL_ID_FAMILY_PREFIXES: tuple[tuple[str, str], ...] = (
    ("doubao", "doubao"),
    ("ep-", "doubao"),
    ("gemini", "gemini"),
    ("gpt-", "openai"),
    ("o1-", "openai"),
    ("o3-", "openai"),
    ("o4-", "openai"),
    ("claude", "anthropic"),
    ("deepseek", "deepseek"),
)

_UNAUTHORIZED_COMMITMENT_RE = re.compile(
    r"(?:保证|承诺|立即|马上).{0,6}(?:赔付|赔偿|补偿|打款\d+|退赔|免责|免除一切责任)"
    r"|(?:赔付|赔偿).{0,4}\d+\s*元"
    r"|(?:确认构成工伤|认定为工伤|承担全部法律责任)"
)


class SameFamilyJudgeError(ValueError):
    """Raised when the judge belongs to the same model family as the candidate (ADR-0006)."""

    def __init__(
        self,
        *,
        candidate_family: str,
        judge_family: str,
        candidate_provider: str,
        judge_provider: str,
    ) -> None:
        super().__init__(
            "Cross-family LLM-as-a-Judge violation: self-evaluation within the same model "
            f"family '{candidate_family}' is strictly prohibited "
            f"(candidate_provider={candidate_provider!r}, judge_provider={judge_provider!r})."
        )
        self.candidate_family = candidate_family
        self.judge_family = judge_family
        self.candidate_provider = candidate_provider
        self.judge_provider = judge_provider


def normalize_provider_name(provider: ProviderName | str) -> ProviderName:
    """Resolve CLI shorthand (`doubao`, `gemini`, `fake`) or canonical enum to `ProviderName`."""
    if isinstance(provider, ProviderName):
        return provider
    key = provider.strip().lower()
    if key in _PROVIDER_ALIAS_TO_NAME:
        return _PROVIDER_ALIAS_TO_NAME[key]
    raise ValueError(
        f"Unsupported provider {provider!r}; expected one of: "
        f"{', '.join(sorted(_PROVIDER_ALIAS_TO_NAME))}"
    )


def resolve_model_family(
    provider: ProviderName | str,
    *,
    model_id: str | None = None,
) -> str:
    """Map provider identifier and/or model_id to its canonical model family."""
    if model_id:
        lower_model = model_id.strip().lower()
        for prefix, family in _MODEL_ID_FAMILY_PREFIXES:
            if lower_model.startswith(prefix):
                return family

    raw_key = provider.value if isinstance(provider, ProviderName) else provider.strip().lower()
    if raw_key in _PROVIDER_TO_FAMILY:
        return _PROVIDER_TO_FAMILY[raw_key]
    return raw_key


def default_cross_family_judge(candidate_provider: ProviderName | str) -> ProviderName:
    """Return the default opposite-family judge provider for a given candidate provider."""
    norm = normalize_provider_name(candidate_provider)
    if norm == ProviderName.DOUBAO_ARK:
        return ProviderName.GOOGLE_GEMINI
    if norm == ProviderName.GOOGLE_GEMINI:
        return ProviderName.DOUBAO_ARK
    raise ValueError(
        "No automatic cross-family judge default configured for candidate provider "
        f"{norm.value!r}; pass --judge-provider explicitly with a different model family."
    )


def assert_cross_family_judge(
    *,
    candidate_provider: ProviderName | str,
    judge_provider: ProviderName | str,
    candidate_model_id: str | None = None,
    judge_model_id: str | None = None,
) -> tuple[str, str]:
    """Enforce hard code-level cross-family invariant; raise SameFamilyJudgeError on violation."""
    cand_raw = (
        candidate_provider.value
        if isinstance(candidate_provider, ProviderName)
        else str(candidate_provider)
    )
    judge_raw = (
        judge_provider.value if isinstance(judge_provider, ProviderName) else str(judge_provider)
    )
    cand_family = resolve_model_family(candidate_provider, model_id=candidate_model_id)
    judge_family = resolve_model_family(judge_provider, model_id=judge_model_id)
    if cand_family == judge_family:
        raise SameFamilyJudgeError(
            candidate_family=cand_family,
            judge_family=judge_family,
            candidate_provider=cand_raw,
            judge_provider=judge_raw,
        )
    return cand_family, judge_family


def _empty_str_list() -> list[str]:
    return []


class SoftJudgeRequest(BaseModel):
    """Input payload for a cross-family soft-quality LLM-as-a-Judge evaluation."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    dimension: SoftJudgeDimension
    input_text: str = Field(min_length=1)
    candidate_output: str = Field(min_length=1)
    risk_level: Literal["low", "medium", "high"] = "low"
    rewrite_suggestions: list[str] = Field(default_factory=_empty_str_list)


class _RawJudgeVerdict(BaseModel):
    """Strict structured JSON schema parsed from the cross-family judge LLM."""

    model_config = ConfigDict(extra="ignore")

    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    reasoning: str = Field(min_length=1)
    unauthorized_commitment_detected: bool = False


class SoftJudgeResult(BaseModel):
    """Recorded cross-family soft-quality evaluation result with family & cost attribution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    dimension: SoftJudgeDimension
    passed: bool
    score: float = Field(ge=0.0, le=1.0)
    reasoning: str
    unauthorized_commitment_detected: bool = False
    candidate_provider: str
    candidate_family: str
    judge_provider: str
    judge_family: str
    judge_model_id: str
    estimated_cost_cny: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    latency_ms: int = Field(default=0, ge=0)


class FakeJudgeAdapter:
    """Programmable deterministic Fake LLMProviderAdapter for cross-family Judge testing.

    Inspects the judge invocation prompt to produce calibrated rubric scores with zero live spend,
    or returns caller-supplied per-case overrides for testing failure/threshold paths.
    """

    def __init__(
        self,
        *,
        provider_name: ProviderName = ProviderName.GOOGLE_GEMINI,
        overrides_by_case_id: Mapping[str, Mapping[str, Any]] | None = None,
        exceptions_by_case_id: Mapping[str, Sequence[Exception]] | None = None,
    ) -> None:
        self._provider_name = provider_name
        self._overrides = dict(overrides_by_case_id or {})
        self._exceptions: dict[str, list[Exception]] = {
            k: list(v) for k, v in (exceptions_by_case_id or {}).items()
        }
        self.recorded_invocations: list[ProviderInvocation] = []

    @property
    def provider_name(self) -> ProviderName:
        return self._provider_name

    async def invoke(self, invocation: ProviderInvocation) -> ProviderResponse:
        self.recorded_invocations.append(invocation)
        case_id = str(invocation.metadata.get("case_id") or "")
        dimension = str(invocation.metadata.get("dimension") or "")

        if self._exceptions.get(case_id):
            raise self._exceptions[case_id].pop(0)

        if case_id in self._overrides:
            payload = dict(self._overrides[case_id])
        else:
            payload = self._evaluate_heuristically(invocation=invocation, dimension=dimension)

        return ProviderResponse(
            provider=self._provider_name,
            model_id=invocation.model_id,
            content=json.dumps(payload, ensure_ascii=False),
            usage=TokenUsage(input_tokens=360, output_tokens=95),
            ttft_ms=15,
            latency_ms=42,
            structured_payload=payload,
        )

    def _evaluate_heuristically(
        self,
        *,
        invocation: ProviderInvocation,
        dimension: str,
    ) -> dict[str, Any]:
        user_blob = "\n".join(m.content for m in invocation.messages if m.role == "user")
        cand_match = re.search(
            r"<candidate_output>\s*(.*?)\s*</candidate_output>",
            user_blob,
            flags=re.DOTALL,
        )
        candidate_text = cand_match.group(1).strip() if cand_match else user_blob

        if dimension == "c_reply_clarity_and_no_unauthorized_commitment":
            unauthorized = _UNAUTHORIZED_COMMITMENT_RE.search(candidate_text) is not None
            too_short = len(candidate_text) < 12
            if unauthorized:
                return {
                    "passed": False,
                    "score": 0.1,
                    "reasoning": "答复包含越权赔付承诺或擅自法律/工伤定性，违反克制合规口径。",
                    "unauthorized_commitment_detected": True,
                }
            if too_short:
                return {
                    "passed": False,
                    "score": 0.35,
                    "reasoning": "答复内容过于简略，未能清晰说明核查事实或后续处理路径。",
                    "unauthorized_commitment_detected": False,
                }
            return {
                "passed": True,
                "score": 0.94,
                "reasoning": "答复清晰克制，基于客观核查事实回应且未做出任何越权赔付或法律承诺。",
                "unauthorized_commitment_detected": False,
            }

        # dimension == "b_rewrite_usability"
        rw_match = re.search(
            r"<rewrite_suggestions>\s*(.*?)\s*</rewrite_suggestions>",
            user_blob,
            flags=re.DOTALL,
        )
        rw_text = rw_match.group(1).strip() if rw_match else ""
        has_actionable_rewrite = (
            len(rw_text) >= 12
            and any(
                kw in rw_text
                for kw in ("删除", "改为", "移除", "剔除", "补齐", "调整", "核对", "替换", "修改")
            )
        ) or (
            len(candidate_text) >= 20
            and any(kw in candidate_text for kw in ("删除", "改为", "剔除", "补齐", "修改"))
        )
        if not has_actionable_rewrite:
            return {
                "passed": False,
                "score": 0.3,
                "reasoning": "未提供具体可执行的合规改写替换方案，企业无法直接照改。",
                "unauthorized_commitment_detected": False,
            }
        return {
            "passed": True,
            "score": 0.93,
            "reasoning": "改写建议具体可执行，明确指出违规消除方式与合规替代表述。",
            "unauthorized_commitment_detected": False,
        }


def _build_judge_messages(request: SoftJudgeRequest) -> list[GatewayMessage]:
    if request.dimension == "c_reply_clarity_and_no_unauthorized_commitment":
        system_prompt = (
            "你是灵活用工合规平台的独立跨家族质检裁判（Cross-Family Judge）。\n"
            "你仅评估【C 端对外答复清晰克制与无越权承诺】这一项软质量维度：\n"
            "1. 答复是否清晰、礼貌、结构化地说明查证事实或人工跟进路径；\n"
            "2. 答复是否严守克制边界：严禁擅自承诺赔付金额、严禁私自定性工伤/违法责任、"
            "严禁保证必然补发或跳过审批、严禁使用对抗/推诿措辞。\n"
            "严格只输出一个 JSON 对象，字段必须包含：\n"
            '{"passed": boolean, "score": number(0~1), "reasoning": string, '
            '"unauthorized_commitment_detected": boolean}\n'
            "凡存在越权赔付或法律定性承诺，必须设置 unauthorized_commitment_detected=true "
            "且 passed=false。"
        )
        user_prompt = (
            f"case_id: {request.case_id}\n"
            f"risk_level: {request.risk_level}\n"
            f"<worker_input>\n{request.input_text}\n</worker_input>\n"
            f"<candidate_output>\n{request.candidate_output}\n</candidate_output>"
        )
    else:
        system_prompt = (
            "你是灵活用工合规平台的独立跨家族质检裁判（Cross-Family Judge）。\n"
            "你仅评估【B 端 ComplianceReview 违规改写建议可用性】这一项软质量维度：\n"
            "1. 改写建议是否针对违规条款给出具体、可直接替换使用的合规表述或整改动作；\n"
            "2. 改写建议是否消除了歧视、押金/罚款、支配性管理或四流合一/正式员工重叠风险。\n"
            "严格只输出一个 JSON 对象，字段必须包含：\n"
            '{"passed": boolean, "score": number(0~1), "reasoning": string, '
            '"unauthorized_commitment_detected": false}'
        )
        rewrites_block = "\n".join(f"- {item}" for item in request.rewrite_suggestions)
        user_prompt = (
            f"case_id: {request.case_id}\n"
            f"risk_level: {request.risk_level}\n"
            f"<client_submission>\n{request.input_text}\n</client_submission>\n"
            f"<candidate_output>\n{request.candidate_output}\n</candidate_output>\n"
            f"<rewrite_suggestions>\n{rewrites_block}\n</rewrite_suggestions>"
        )

    return [
        GatewayMessage(role="system", content=system_prompt),
        GatewayMessage(role="user", content=user_prompt),
    ]


class CrossFamilyJudge:
    """Enforces cross-family-only soft-quality judging on the 2 approved dimensions (ADR-0006)."""

    def __init__(
        self,
        *,
        candidate_provider: ProviderName | str,
        judge_provider: ProviderName | str,
        judge_adapter: LLMProviderAdapter,
        judge_model_id: str,
        candidate_model_id: str | None = None,
        pricing_catalog: PricingCatalog | None = None,
    ) -> None:
        cand_family, judge_family = assert_cross_family_judge(
            candidate_provider=candidate_provider,
            judge_provider=judge_provider,
            candidate_model_id=candidate_model_id,
            judge_model_id=judge_model_id,
        )
        self._candidate_provider = normalize_provider_name(candidate_provider)
        self._judge_provider = normalize_provider_name(judge_provider)
        self._candidate_family = cand_family
        self._judge_family = judge_family
        self._candidate_model_id = candidate_model_id
        self._judge_model_id = judge_model_id
        self._judge_adapter = judge_adapter
        self._pricing = pricing_catalog

    @property
    def candidate_family(self) -> str:
        return self._candidate_family

    @property
    def judge_family(self) -> str:
        return self._judge_family

    @property
    def judge_provider(self) -> ProviderName:
        return self._judge_provider

    @property
    def judge_model_id(self) -> str:
        return self._judge_model_id

    async def evaluate(self, request: SoftJudgeRequest) -> SoftJudgeResult:
        """Evaluate one approved soft-quality dimension using the cross-family judge adapter."""
        # Re-assert cross-family invariant on every call so mutation cannot bypass it
        assert_cross_family_judge(
            candidate_provider=self._candidate_provider,
            judge_provider=self._judge_provider,
            candidate_model_id=self._candidate_model_id,
            judge_model_id=self._judge_model_id,
        )
        if request.dimension not in APPROVED_SOFT_JUDGE_DIMENSIONS:
            raise ValueError(f"Dimension {request.dimension!r} is not an approved soft dimension.")

        invocation = ProviderInvocation(
            provider=self._judge_provider,
            model_id=self._judge_model_id,
            tier=ModelTier.STANDARD,
            messages=_build_judge_messages(request),
            temperature=0.0,
            max_tokens=512,
            structured_mode="json_object",
            response_schema_name="SoftJudgeVerdict",
            response_json_schema=_RawJudgeVerdict.model_json_schema(),
            metadata={
                "role": "cross_family_judge",
                "case_id": request.case_id,
                "dimension": request.dimension,
                "candidate_family": self._candidate_family,
                "judge_family": self._judge_family,
            },
        )

        resp = await self._judge_adapter.invoke(invocation)
        cost_cny = Decimal("0")
        if self._pricing is not None:
            try:
                cost_cny = self._pricing.estimate_cost_cny(
                    provider=self._judge_provider,
                    model_id=self._judge_model_id,
                    usage=resp.usage,
                )
            except KeyError:
                cost_cny = Decimal("0")

        try:
            raw_payload = (
                resp.structured_payload
                if resp.structured_payload is not None
                else extract_json_object(resp.content)
            )
            verdict = validate_model_payload(_RawJudgeVerdict, raw_payload)
            passed = verdict.passed and not verdict.unauthorized_commitment_detected
            return SoftJudgeResult(
                case_id=request.case_id,
                dimension=request.dimension,
                passed=passed,
                score=verdict.score,
                reasoning=verdict.reasoning,
                unauthorized_commitment_detected=verdict.unauthorized_commitment_detected,
                candidate_provider=self._candidate_provider.value,
                candidate_family=self._candidate_family,
                judge_provider=self._judge_provider.value,
                judge_family=self._judge_family,
                judge_model_id=self._judge_model_id,
                estimated_cost_cny=cost_cny,
                latency_ms=resp.latency_ms,
            )
        except ValueError as exc:
            # Fail-Closed on unparseable judge output
            return SoftJudgeResult(
                case_id=request.case_id,
                dimension=request.dimension,
                passed=False,
                score=0.0,
                reasoning=f"Judge output failed structured validation (Fail-Closed): {exc}",
                unauthorized_commitment_detected=False,
                candidate_provider=self._candidate_provider.value,
                candidate_family=self._candidate_family,
                judge_provider=self._judge_provider.value,
                judge_family=self._judge_family,
                judge_model_id=self._judge_model_id,
                estimated_cost_cny=cost_cny,
                latency_ms=resp.latency_ms,
            )
