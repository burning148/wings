"""Pure domain kernel: canonical enums, PII redaction, idempotency keys, and base errors.

Zero DB imports and zero LLM imports.
"""

from wings.shared.citations import (
    AllowedEvidenceItem,
    CitationFactValue,
    ComplianceViolation,
    EvidenceCitation,
    PreviousViolationCheck,
)
from wings.shared.enums import (
    ActorRole,
    ApprovalAction,
    ApprovalStatus,
    ComplianceReviewStatus,
    ComplianceReviewType,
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
    "AllowedEvidenceItem",
    "ApprovalAction",
    "ApprovalStatus",
    "AuthorizationError",
    "CitationFactValue",
    "ComplianceReviewStatus",
    "ComplianceReviewType",
    "ComplianceVerdict",
    "ComplianceViolation",
    "ConfigurationError",
    "DomainValidationError",
    "EvidenceCitation",
    "EvidenceSourceType",
    "EvidenceVerificationStatus",
    "IdempotencyConflictError",
    "IdempotencyKey",
    "OutboundOrigin",
    "PiiRedactor",
    "PreviousViolationCheck",
    "RiskLevel",
    "TicketStatus",
    "WingsError",
]
