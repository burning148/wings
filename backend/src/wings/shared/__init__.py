"""Pure domain kernel: canonical enums, PII redaction, idempotency keys, and base errors.

Zero DB imports and zero LLM imports.
"""

from wings.shared.citations import AllowedEvidenceItem, CitationFactValue, EvidenceCitation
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
    "AllowedEvidenceItem",
    "ApprovalAction",
    "ApprovalStatus",
    "AuthorizationError",
    "CitationFactValue",
    "ComplianceReviewStatus",
    "ComplianceVerdict",
    "ConfigurationError",
    "DomainValidationError",
    "EvidenceCitation",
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
