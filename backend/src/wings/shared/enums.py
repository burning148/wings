"""Canonical domain enums aligned with GLOSSARY.md and Phase 1 Spec."""

from __future__ import annotations

from enum import StrEnum

_RISK_ORDER: dict[str, int] = {
    "low": 0,
    "medium": 1,
    "high": 2,
}


class RiskLevel(StrEnum):
    """Compliance and dispute severity tier determining auto-close vs HITL approval."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @classmethod
    def escalate(cls, baseline: RiskLevel, proposed: RiskLevel) -> RiskLevel:
        """Return the higher risk level; risk may only escalate and never downgrade."""
        if _RISK_ORDER[proposed.value] >= _RISK_ORDER[baseline.value]:
            return proposed
        return baseline


class ActorRole(StrEnum):
    """Internal workbench operator role enforcing approval boundaries."""

    CASE_SPECIALIST = "CaseSpecialist"
    COMPLIANCE_REVIEWER = "ComplianceReviewer"


class TicketStatus(StrEnum):
    """Lifecycle status of a Worker service Ticket."""

    PROCESSING = "processing"
    PENDING_APPROVAL = "pending_approval"
    RESOLVED = "resolved"
    HUMAN_TAKEOVER = "human_takeover"


class ComplianceReviewStatus(StrEnum):
    """Lifecycle status of a Client ComplianceReview."""

    PROCESSING = "processing"
    PENDING_APPROVAL = "pending_approval"
    COMPLETED = "completed"
    HUMAN_TAKEOVER = "human_takeover"


class ComplianceReviewType(StrEnum):
    """Submission category for a B-side Client ComplianceReview."""

    JOB_POSTING = "job_posting"
    MANAGEMENT_SCRIPT = "management_script"
    SETTLEMENT_BATCH = "settlement_batch"


class ComplianceVerdict(StrEnum):
    """Compliance assessment verdict for a ComplianceReview."""

    PASS = "pass"
    PASS_WITH_EDITS = "pass_with_edits"
    BLOCK = "block"


class ApprovalStatus(StrEnum):
    """Lifecycle status of an ApprovalRequest."""

    PENDING = "pending"
    APPROVED = "approved"
    EDITED_APPROVED = "edited_approved"
    REJECTED_TAKEOVER = "rejected_takeover"


class ApprovalAction(StrEnum):
    """Operator review action on a pending ApprovalRequest."""

    APPROVE = "approve"
    EDIT_AND_APPROVE = "edit_and_approve"
    REJECT_AND_TAKEOVER = "reject_and_takeover"
    ESCALATE = "escalate"


class OutboundOrigin(StrEnum):
    """Origin of an immutable OutboundMessage determining mandatory AI disclosure label."""

    AI_AUTO = "ai_auto"
    AI_APPROVED = "ai_approved"
    AI_EDITED_APPROVED = "ai_edited_approved"
    HUMAN_TAKEOVER = "human_takeover"
    HUMAN_AMEND = "human_amend"


class EvidenceSourceType(StrEnum):
    """Authoritative record source backing an EvidenceCitation."""

    SHIFT_RECORD = "ShiftRecord"
    PAYOUT_ITEM = "PayoutItem"
    SETTLEMENT_BATCH = "SettlementBatch"
    CLIENT_EMPLOYEE_DIRECTORY = "ClientEmployeeDirectory"
    COMPLIANCE_RULE = "ComplianceRule"


class EvidenceVerificationStatus(StrEnum):
    """Deterministic post-guard verification outcome for an EvidenceCitation."""

    VERIFIED = "verified"
    CITATION_MISMATCH = "citation_mismatch"
