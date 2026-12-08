"""Behavior tests for wings.shared canonical enums and domain errors."""

from wings.shared import (
    ActorRole,
    ApprovalAction,
    ApprovalStatus,
    AuthorizationError,
    ComplianceReviewStatus,
    ComplianceVerdict,
    ConfigurationError,
    DomainValidationError,
    EvidenceSourceType,
    EvidenceVerificationStatus,
    IdempotencyConflictError,
    OutboundOrigin,
    RiskLevel,
    TicketStatus,
    WingsError,
)


def test_canonical_domain_enums_match_spec_values() -> None:
    assert [e.value for e in RiskLevel] == ["low", "medium", "high"]
    assert [e.value for e in ActorRole] == ["CaseSpecialist", "ComplianceReviewer"]
    assert [e.value for e in TicketStatus] == [
        "processing",
        "pending_approval",
        "resolved",
        "human_takeover",
    ]
    assert [e.value for e in ComplianceReviewStatus] == [
        "processing",
        "pending_approval",
        "completed",
        "human_takeover",
    ]
    assert [e.value for e in ComplianceVerdict] == ["pass", "pass_with_edits", "block"]
    assert [e.value for e in ApprovalStatus] == [
        "pending",
        "approved",
        "edited_approved",
        "rejected_takeover",
    ]
    assert [e.value for e in ApprovalAction] == [
        "approve",
        "edit_and_approve",
        "reject_and_takeover",
        "escalate",
    ]
    assert [e.value for e in OutboundOrigin] == [
        "ai_auto",
        "ai_approved",
        "ai_edited_approved",
        "human_takeover",
        "human_amend",
    ]
    assert [e.value for e in EvidenceSourceType] == [
        "ShiftRecord",
        "PayoutItem",
        "SettlementBatch",
        "ClientEmployeeDirectory",
        "ComplianceRule",
    ]
    assert [e.value for e in EvidenceVerificationStatus] == [
        "verified",
        "citation_mismatch",
    ]


def test_risk_level_escalate_never_downgrades() -> None:
    assert RiskLevel.escalate(RiskLevel.LOW, RiskLevel.LOW) is RiskLevel.LOW
    assert RiskLevel.escalate(RiskLevel.HIGH, RiskLevel.LOW) is RiskLevel.HIGH
    assert RiskLevel.escalate(RiskLevel.MEDIUM, RiskLevel.HIGH) is RiskLevel.HIGH
    assert RiskLevel.escalate(RiskLevel.MEDIUM, RiskLevel.LOW) is RiskLevel.MEDIUM


def test_domain_errors_expose_structured_code_and_details() -> None:
    err = AuthorizationError(
        "ComplianceReviewer role required",
        details={"required_role": ActorRole.COMPLIANCE_REVIEWER.value},
    )
    assert isinstance(err, WingsError)
    assert err.code == "authorization_error"
    assert str(err) == "ComplianceReviewer role required"
    assert err.details == {"required_role": "ComplianceReviewer"}

    assert issubclass(DomainValidationError, WingsError)
    assert issubclass(IdempotencyConflictError, WingsError)
    assert issubclass(ConfigurationError, WingsError)
