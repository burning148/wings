"""纯领域内核：规范枚举、PII 脱敏、幂等键与基础异常定义。

零数据库导入且零 LLM 导入。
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
    AuthenticationError,
    AuthorizationError,
    ConfigurationError,
    DomainValidationError,
    EntityNotFoundError,
    IdempotencyConflictError,
    InvalidOperationError,
    ServiceUnavailableError,
    TooManyRequestsError,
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
    "AuthenticationError",
    "AuthorizationError",
    "CitationFactValue",
    "ComplianceReviewStatus",
    "ComplianceReviewType",
    "ComplianceVerdict",
    "ComplianceViolation",
    "ConfigurationError",
    "DomainValidationError",
    "EntityNotFoundError",
    "EvidenceCitation",
    "EvidenceSourceType",
    "EvidenceVerificationStatus",
    "IdempotencyConflictError",
    "IdempotencyKey",
    "InvalidOperationError",
    "OutboundOrigin",
    "PiiRedactor",
    "PreviousViolationCheck",
    "RiskLevel",
    "ServiceUnavailableError",
    "TicketStatus",
    "TooManyRequestsError",
    "WingsError",
]
