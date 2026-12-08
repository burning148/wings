"""Pure domain kernel: canonical enums, PII redaction, idempotency keys, and base errors.

Zero DB imports and zero LLM imports.
"""

from wings.shared.enums import (
    ActorRole,
    ApprovalAction,
    ApprovalStatus,
    ComplianceReviewStatus,
    ComplianceVerdict,
    EvidenceSourceType,
    EvidenceVerificationStatus,
    OutboundOrigin,
    RiskLevel,
    TicketStatus,
)
from wings.shared.errors import (
    AuthorizationError,
    ConfigurationError,
    DomainValidationError,
    IdempotencyConflictError,
    WingsError,
)
from wings.shared.idempotency import IdempotencyKey
from wings.shared.pii import (
    ADDRESS_PLACEHOLDER,
    BANK_CARD_PLACEHOLDER,
    ID_CARD_PLACEHOLDER,
    NAME_PLACEHOLDER,
    PHONE_PLACEHOLDER,
    PiiRedactor,
)

__all__ = [
    "ADDRESS_PLACEHOLDER",
    "BANK_CARD_PLACEHOLDER",
    "ID_CARD_PLACEHOLDER",
    "NAME_PLACEHOLDER",
    "PHONE_PLACEHOLDER",
    "ActorRole",
    "ApprovalAction",
    "ApprovalStatus",
    "AuthorizationError",
    "ComplianceReviewStatus",
    "ComplianceVerdict",
    "ConfigurationError",
    "DomainValidationError",
    "EvidenceSourceType",
    "EvidenceVerificationStatus",
    "IdempotencyConflictError",
    "IdempotencyKey",
    "OutboundOrigin",
    "PiiRedactor",
    "RiskLevel",
    "TicketStatus",
    "WingsError",
]
