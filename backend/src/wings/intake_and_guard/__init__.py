"""确定性前置风控快筛与纯函数后置护栏的单一职责模块（ADR-0004 / ADR-0005）。

严格依赖 `wings.shared` 与 `wings.compliance_knowledge`。
"""

from wings.intake_and_guard.post_guard import (
    HIGH_RISK_SLA_MINUTES,
    MEDIUM_RISK_SLA_MINUTES,
    CompliancePostGuardInput,
    CompliancePostGuardResult,
    PostGuardInput,
    PostGuardResult,
    evaluate_compliance_post_guardrail,
    evaluate_post_guardrail,
)
from wings.intake_and_guard.prescreen import (
    COMPLIANCE_REVIEW_MAX_LENGTH,
    TICKET_MAX_LENGTH,
    TICKET_MAX_TURNS,
    PreScreenResult,
    prescreen_compliance_review,
    prescreen_ticket_message,
    wrap_untrusted_compliance_input,
    wrap_untrusted_user_input,
)

__all__ = [
    "COMPLIANCE_REVIEW_MAX_LENGTH",
    "HIGH_RISK_SLA_MINUTES",
    "MEDIUM_RISK_SLA_MINUTES",
    "TICKET_MAX_LENGTH",
    "TICKET_MAX_TURNS",
    "CompliancePostGuardInput",
    "CompliancePostGuardResult",
    "PostGuardInput",
    "PostGuardResult",
    "PreScreenResult",
    "evaluate_compliance_post_guardrail",
    "evaluate_post_guardrail",
    "prescreen_compliance_review",
    "prescreen_ticket_message",
    "wrap_untrusted_compliance_input",
    "wrap_untrusted_user_input",
]
