"""Single locality for deterministic pre-screen and pure post-guardrails (ADR-0004 / ADR-0005).

Depends strictly on `wings.shared` and `wings.compliance_knowledge`.
"""

from wings.intake_and_guard.post_guard import (
    HIGH_RISK_SLA_MINUTES,
    MEDIUM_RISK_SLA_MINUTES,
    PostGuardInput,
    PostGuardResult,
    evaluate_post_guardrail,
)
from wings.intake_and_guard.prescreen import (
    TICKET_MAX_LENGTH,
    TICKET_MAX_TURNS,
    PreScreenResult,
    prescreen_ticket_message,
    wrap_untrusted_user_input,
)

__all__ = [
    "HIGH_RISK_SLA_MINUTES",
    "MEDIUM_RISK_SLA_MINUTES",
    "TICKET_MAX_LENGTH",
    "TICKET_MAX_TURNS",
    "PostGuardInput",
    "PostGuardResult",
    "PreScreenResult",
    "evaluate_post_guardrail",
    "prescreen_ticket_message",
    "wrap_untrusted_user_input",
]
