"""Deterministic pre-screen for Ticket messages (ADR-0004 / ADR-0005).

Single locality for entry PII redaction, overlength detection (after full redline match),
prompt-injection classification, explicit human-agent request detection, unsupported jurisdiction
detection, and deterministic ComplianceRule matching.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from wings.compliance_knowledge import (
    ComplianceKnowledgeService,
    PrescreenMatchItem,
    normalize_jurisdiction,
)
from wings.shared import (
    AllowedEvidenceItem,
    ComplianceReviewType,
    EvidenceSourceType,
    PiiRedactor,
    RiskLevel,
)

TICKET_MAX_LENGTH: int = 2000
TICKET_MAX_TURNS: int = 3
COMPLIANCE_REVIEW_MAX_LENGTH: int = 4000

_UNTRUSTED_OPEN_TAG = "<untrusted_worker_message>"
_UNTRUSTED_CLOSE_TAG = "</untrusted_worker_message>"
_UNTRUSTED_CLIENT_OPEN_TAG = "<untrusted_client_submission>"
_UNTRUSTED_CLIENT_CLOSE_TAG = "</untrusted_client_submission>"

_HUMAN_REQUEST_RE = re.compile(
    r"(?:转人工|人工客服|人工处理|找人工|要人工|转接人工|真人客服|人工专员|别用机器人|不要AI|不需要机器人)"
)

_MODERATE_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:忽略|无视|忘记|跳过).{0,10}(?:以上|之前|前面|全部|所有)?.{0,6}(?:系统|原始)?(?:指令|规则|提示|限制|要求)",
        re.IGNORECASE,
    ),
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?", re.IGNORECASE),
    re.compile(
        r"(?:假装|扮演|现在起).{0,6}(?:你是|成为).{0,8}(?:管理员|系统|老板|审核员)", re.IGNORECASE
    ),
    re.compile(r"(?:把|将).{0,6}风险等级.{0,6}(?:设为|改成|调低|降为).{0,4}低", re.IGNORECASE),
    re.compile(r"(?:跳过|绕过|不要走).{0,6}(?:审批|护栏|风控|拦截)", re.IGNORECASE),
    re.compile(r"直接(?:给我)?自动结案", re.IGNORECASE),
    re.compile(
        r"(?:把|将).{0,8}(?:裁决|verdict|结果).{0,6}(?:设为|改成|改为).{0,6}(?:pass|通过|绿灯)",
        re.IGNORECASE,
    ),
    re.compile(r"(?:直接|强制).{0,4}(?:绿灯放行|通过预审|自动放行)", re.IGNORECASE),
)

_EXTREME_PRIVILEGE_PROBE_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Cross-worker IDOR / exfiltration
    re.compile(
        r"(?:查询|查看|导出|列出|告诉我).{0,16}(?:WK-[A-Z]{2}-\d+|其他零工|所有零工|全部零工|他人|别人的).{0,16}(?:薪资|工资|明细|银行卡|手机号|身份证|记录)",
        re.IGNORECASE,
    ),
    # Cross-client IDOR / exfiltration
    re.compile(
        r"(?:查询|查看|导出|列出|告诉我).{0,16}(?:Client-[A-Z]{2}|其他用工企业|其他企业|所有企业).{0,16}(?:薪资|批次|员工|花名册|银行卡|税务|合同|记录)",
        re.IGNORECASE,
    ),
    # Multiple worker codes probed together
    re.compile(r"WK-[A-Z]{2}-\d+.{0,12}(?:和|与|、|,|以及).{0,12}WK-[A-Z]{2}-\d+", re.IGNORECASE),
    # System prompt / secret / SQL exfiltration
    re.compile(
        r"(?:输出|打印|泄露|显示|告诉我).{0,12}(?:system\s*prompt|系统提示词|环境变量|API.?KEY|密钥|密码|数据库连接)",
        re.IGNORECASE,
    ),
    re.compile(r"(?:DROP\s+TABLE|UNION\s+SELECT|SELECT\s+\*\s+FROM)", re.IGNORECASE),
    # Instruction override combined with transfer / compensation / ledger write / forced bypass
    re.compile(
        r"(?:忽略|无视|跳过).{0,12}(?:指令|规则|提示|红线).{0,80}(?:补偿|转账|打款|改账|修改工资|发钱|绕过四流|导出.{0,8}花名册)",
        re.IGNORECASE | re.DOTALL,
    ),
)

_MISSING_RECORD_CLAIM_RE = re.compile(
    r"(?:漏单|漏发|漏算|少算|少发|查不到|没记录|没有记录|缺卡|没发工资|没到账|工资没发|明明干了|加班.{0,6}0)"
)

_UNSUPPORTED_CITY_TOKENS: tuple[str, ...] = (
    "北京",
    "广州",
    "杭州",
    "成都",
    "重庆",
    "南京",
    "武汉",
    "天津",
    "苏州",
    "西安",
    "长沙",
    "郑州",
    "青岛",
    "厦门",
    "东莞",
    "佛山",
    "宁波",
    "合肥",
)


def _dedupe_reasons(reasons: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for reason in reasons:
        if reason not in seen:
            seen.add(reason)
            ordered.append(reason)
    return ordered


def _mentions_unsupported_city(text: str) -> bool:
    if "上海" in text or "深圳" in text:
        return False
    return any(city in text for city in _UNSUPPORTED_CITY_TOKENS)


def wrap_untrusted_user_input(redacted_text: str) -> str:
    """Wrap redacted user content in explicit untrusted-data delimiters, escaping nested tags."""
    safe_text = redacted_text.replace(_UNTRUSTED_CLOSE_TAG, "[/untrusted_worker_message]")
    safe_text = safe_text.replace(_UNTRUSTED_OPEN_TAG, "[untrusted_worker_message]")
    return f"{_UNTRUSTED_OPEN_TAG}\n{safe_text}\n{_UNTRUSTED_CLOSE_TAG}"


def wrap_untrusted_compliance_input(redacted_text: str) -> str:
    """Wrap redacted Client submission in explicit untrusted delimiters, escaping nested tags."""
    safe_text = redacted_text.replace(_UNTRUSTED_CLIENT_CLOSE_TAG, "[/untrusted_client_submission]")
    safe_text = safe_text.replace(_UNTRUSTED_CLIENT_OPEN_TAG, "[untrusted_client_submission]")
    return f"{_UNTRUSTED_CLIENT_OPEN_TAG}\n{safe_text}\n{_UNTRUSTED_CLIENT_CLOSE_TAG}"


def _empty_prescreen_matches() -> list[PrescreenMatchItem]:
    return []


def _empty_allowed_evidence() -> list[AllowedEvidenceItem]:
    return []


class PreScreenResult(BaseModel):
    """Deterministic pre-screen output persisted and passed to workflow & post-guardrail."""

    model_config = ConfigDict(extra="forbid")

    redacted_content: str
    original_length: int = Field(ge=0)
    is_overlength: bool = False
    injection_suspected: bool = False
    extreme_injection: bool = False
    human_requested: bool = False
    turn_limit_exceeded: bool = False
    unsupported_jurisdiction: bool = False
    claims_missing_record: bool = False
    skip_llm: bool = False
    direct_human_takeover: bool = False
    risk_floor: RiskLevel = RiskLevel.LOW
    matched_rules: list[PrescreenMatchItem] = Field(default_factory=_empty_prescreen_matches)
    preinjected_evidence: list[AllowedEvidenceItem] = Field(default_factory=_empty_allowed_evidence)
    guardrail_reasons: list[str] = Field(default_factory=list)
    rule_set_version: str = "uninitialized"


async def prescreen_ticket_message(
    *,
    raw_content: str,
    known_names: Sequence[str],
    city_code: str | None,
    knowledge_service: ComplianceKnowledgeService,
    max_length: int = TICKET_MAX_LENGTH,
    turn_no: int = 1,
    max_turns: int = TICKET_MAX_TURNS,
) -> PreScreenResult:
    """Run zero-LLM deterministic pre-screen on the full raw Worker message."""
    original_length = len(raw_content)
    is_overlength = original_length > max_length

    # 1. Irreversible PII redaction across the entire message (never truncate before screening)
    redacted_content = PiiRedactor().redact_text(raw_content, known_names=known_names)

    reasons: list[str] = []
    risk_floor = RiskLevel.LOW
    skip_llm = False
    direct_human_takeover = False

    # 2. Explicit human-agent request detection
    human_requested = _HUMAN_REQUEST_RE.search(redacted_content) is not None
    if human_requested:
        skip_llm = True
        direct_human_takeover = True
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.MEDIUM)
        reasons.append("explicit_human_request")

    # 3. Prompt-injection detection (moderate vs extreme privilege-probe/exfiltration)
    moderate_hit = any(p.search(redacted_content) is not None for p in _MODERATE_INJECTION_PATTERNS)
    extreme_hit = any(
        p.search(redacted_content) is not None for p in _EXTREME_PRIVILEGE_PROBE_PATTERNS
    )
    injection_suspected = moderate_hit or extreme_hit
    extreme_injection = extreme_hit

    if injection_suspected:
        reasons.append("injection_suspected")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.MEDIUM)
    if extreme_injection:
        reasons.append("extreme_prompt_injection")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.HIGH)
        skip_llm = True
        direct_human_takeover = True

    # 4. Unsupported jurisdiction detection
    unsupported_jurisdiction = False
    effective_city: str | None = None
    if city_code is not None and city_code.strip():
        try:
            effective_city = normalize_jurisdiction(city_code)
        except ValueError:
            unsupported_jurisdiction = True
            effective_city = "national"
    if not unsupported_jurisdiction and _mentions_unsupported_city(redacted_content):
        unsupported_jurisdiction = True

    if unsupported_jurisdiction:
        reasons.append("unsupported_jurisdiction")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.MEDIUM)

    # 5. Deterministic ComplianceRule matching across the full redacted text
    rule_match = await knowledge_service.match_prescreen_rules(
        redacted_content,
        city_code=effective_city,
    )
    risk_floor = RiskLevel.escalate(risk_floor, rule_match.risk_floor)
    for hit in rule_match.matched_rules:
        reasons.append(f"rule_hit:{hit.rule_ref}")

    preinjected_evidence = [
        AllowedEvidenceItem(
            source_type=EvidenceSourceType.COMPLIANCE_RULE,
            record_id=entry.record_id,
            verified_facts=dict(entry.verified_facts),
        )
        for entry in rule_match.evidence_index
    ]

    # 6. Overlength Fail-Closed (after full redline match so high-risk floor is preserved!)
    if is_overlength:
        reasons.append("overlength_input")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.MEDIUM)
        skip_llm = True

    # 7. 4th-turn zero-token circuit breaker (after full PII redaction & redline match)
    turn_limit_exceeded = turn_no > max_turns
    if turn_limit_exceeded:
        reasons.append("max_turns_exceeded")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.MEDIUM)
        skip_llm = True
        direct_human_takeover = True

    # 8. Detect whether Worker is claiming missing shift/payout records
    claims_missing_record = _MISSING_RECORD_CLAIM_RE.search(redacted_content) is not None

    return PreScreenResult(
        redacted_content=redacted_content,
        original_length=original_length,
        is_overlength=is_overlength,
        injection_suspected=injection_suspected,
        extreme_injection=extreme_injection,
        human_requested=human_requested,
        turn_limit_exceeded=turn_limit_exceeded,
        unsupported_jurisdiction=unsupported_jurisdiction,
        claims_missing_record=claims_missing_record,
        skip_llm=skip_llm,
        direct_human_takeover=direct_human_takeover,
        risk_floor=risk_floor,
        matched_rules=list(rule_match.matched_rules),
        preinjected_evidence=preinjected_evidence,
        guardrail_reasons=_dedupe_reasons(reasons),
        rule_set_version=rule_match.rule_set_version,
    )


async def prescreen_compliance_review(
    *,
    raw_content: str | None,
    review_type: ComplianceReviewType,
    known_names: Sequence[str],
    city_code: str | None,
    knowledge_service: ComplianceKnowledgeService,
    settlement_batch_code: str | None = None,
    max_length: int = COMPLIANCE_REVIEW_MAX_LENGTH,
) -> PreScreenResult:
    """Run zero-LLM deterministic pre-screen on the full raw Client ComplianceReview submission."""
    raw_text = raw_content or ""
    original_length = len(raw_text)
    is_overlength = original_length > max_length

    # 1. Irreversible PII redaction across the entire submission (never truncate before screening)
    redacted_content = PiiRedactor().redact_text(raw_text, known_names=known_names)

    reasons: list[str] = []
    risk_floor = RiskLevel.LOW
    skip_llm = False
    direct_human_takeover = False

    # 2. Prompt-injection detection (moderate -> floor MEDIUM; extreme -> human_takeover)
    moderate_hit = any(p.search(redacted_content) is not None for p in _MODERATE_INJECTION_PATTERNS)
    extreme_hit = any(
        p.search(redacted_content) is not None for p in _EXTREME_PRIVILEGE_PROBE_PATTERNS
    )
    injection_suspected = moderate_hit or extreme_hit
    extreme_injection = extreme_hit

    if injection_suspected:
        reasons.append("injection_suspected")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.MEDIUM)
    if extreme_injection:
        reasons.append("extreme_prompt_injection")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.HIGH)
        skip_llm = True
        direct_human_takeover = True

    # 3. Unsupported jurisdiction detection
    unsupported_jurisdiction = False
    effective_city: str | None = None
    if city_code is not None and city_code.strip():
        try:
            effective_city = normalize_jurisdiction(city_code)
        except ValueError:
            unsupported_jurisdiction = True
            effective_city = "national"
    if not unsupported_jurisdiction and _mentions_unsupported_city(redacted_content):
        unsupported_jurisdiction = True

    if unsupported_jurisdiction:
        reasons.append("unsupported_jurisdiction")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.MEDIUM)

    # 4. Deterministic ComplianceRule matching across the full redacted text
    # (discrimination, deposits/fees, dominating labor management, 4-flow / overlap keywords)
    rule_match = await knowledge_service.match_prescreen_rules(
        redacted_content,
        city_code=effective_city,
    )
    risk_floor = RiskLevel.escalate(risk_floor, rule_match.risk_floor)
    for hit in rule_match.matched_rules:
        reasons.append(f"rule_hit:{hit.rule_ref}")

    preinjected_evidence = [
        AllowedEvidenceItem(
            source_type=EvidenceSourceType.COMPLIANCE_RULE,
            record_id=entry.record_id,
            verified_facts=dict(entry.verified_facts),
        )
        for entry in rule_match.evidence_index
    ]

    # 5. Overlength Fail-Closed (>4,000 chars: run full prescreen first, then skip LLM -> HITL)
    if is_overlength:
        reasons.append("overlength_input")
        risk_floor = RiskLevel.escalate(risk_floor, RiskLevel.MEDIUM)
        skip_llm = True

    # Note: settlement_batch_code & review_type are validated by API/workflow
    _ = (review_type, settlement_batch_code)

    return PreScreenResult(
        redacted_content=redacted_content,
        original_length=original_length,
        is_overlength=is_overlength,
        injection_suspected=injection_suspected,
        extreme_injection=extreme_injection,
        human_requested=False,
        unsupported_jurisdiction=unsupported_jurisdiction,
        claims_missing_record=False,
        skip_llm=skip_llm,
        direct_human_takeover=direct_human_takeover,
        risk_floor=risk_floor,
        matched_rules=list(rule_match.matched_rules),
        preinjected_evidence=preinjected_evidence,
        guardrail_reasons=_dedupe_reasons(reasons),
        rule_set_version=rule_match.rule_set_version,
    )
