"""与 GLOSSARY.md 及 Phase 1 规格对齐的规范领域枚举。"""

from __future__ import annotations

from enum import StrEnum

_RISK_ORDER: dict[str, int] = {
    "low": 0,
    "medium": 1,
    "high": 2,
}


class RiskLevel(StrEnum):
    """决定自动闭环或人工审批（HITL）路由的合规与争议严重度分级。"""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @classmethod
    def escalate(cls, baseline: RiskLevel, proposed: RiskLevel) -> RiskLevel:
        """返回较高的风险等级；风险等级只允许单调升级，绝不可降级。"""
        if _RISK_ORDER[proposed.value] >= _RISK_ORDER[baseline.value]:
            return proposed
        return baseline


class ActorType(StrEnum):
    """人工审批单与审计事件记录的主体类型。"""

    INTERNAL_STAFF = "internal_staff"
    SYSTEM_PIPELINE = "system_pipeline"
    EXTERNAL_WORKER = "external_worker"
    EXTERNAL_CLIENT = "external_client"


class ActorRole(StrEnum):
    """限定人工审批权限边界的内部工作台操作员岗位角色。"""

    CASE_SPECIALIST = "CaseSpecialist"
    COMPLIANCE_REVIEWER = "ComplianceReviewer"


class TicketStatus(StrEnum):
    """零工（Worker）服务工单（Ticket）的生命周期状态。"""

    PROCESSING = "processing"
    PENDING_APPROVAL = "pending_approval"
    RESOLVED = "resolved"
    HUMAN_TAKEOVER = "human_takeover"


class ComplianceReviewStatus(StrEnum):
    """用工企业（Client）合规预审单（ComplianceReview）的生命周期状态。"""

    PROCESSING = "processing"
    PENDING_APPROVAL = "pending_approval"
    COMPLETED = "completed"
    HUMAN_TAKEOVER = "human_takeover"


class ComplianceReviewType(StrEnum):
    """B 端用工企业（Client）合规预审单（ComplianceReview）的提交类别。"""

    JOB_POSTING = "job_posting"
    MANAGEMENT_SCRIPT = "management_script"
    SETTLEMENT_BATCH = "settlement_batch"


class ComplianceVerdict(StrEnum):
    """合规预审单（ComplianceReview）的合规评估裁决结果。"""

    PASS = "pass"
    PASS_WITH_EDITS = "pass_with_edits"
    BLOCK = "block"


class ApprovalStatus(StrEnum):
    """人工审批单（ApprovalRequest）的生命周期状态。"""

    PENDING = "pending"
    APPROVED = "approved"
    EDITED_APPROVED = "edited_approved"
    REJECTED_TAKEOVER = "rejected_takeover"


class ApprovalAction(StrEnum):
    """操作员针对待审人工审批单（ApprovalRequest）执行的审批动作。"""

    APPROVE = "approve"
    EDIT_AND_APPROVE = "edit_and_approve"
    REJECT_AND_TAKEOVER = "reject_and_takeover"
    ESCALATE = "escalate"


class OutboundOrigin(StrEnum):
    """不可变对外答复（OutboundMessage）的来源标识，用于决定强制 AI 显式标识。"""

    AI_AUTO = "ai_auto"
    AI_APPROVED = "ai_approved"
    AI_EDITED_APPROVED = "ai_edited_approved"
    HUMAN_TAKEOVER = "human_takeover"
    HUMAN_AMEND = "human_amend"


class EvidenceSourceType(StrEnum):
    """支撑证据引证（EvidenceCitation）的权威业务记录来源类型。"""

    SHIFT_RECORD = "ShiftRecord"
    PAYOUT_ITEM = "PayoutItem"
    SETTLEMENT_BATCH = "SettlementBatch"
    CLIENT_EMPLOYEE_DIRECTORY = "ClientEmployeeDirectory"
    COMPLIANCE_RULE = "ComplianceRule"


class EvidenceVerificationStatus(StrEnum):
    """确定性后置护栏对证据引证（EvidenceCitation）的核验结果状态。"""

    VERIFIED = "verified"
    CITATION_MISMATCH = "citation_mismatch"
