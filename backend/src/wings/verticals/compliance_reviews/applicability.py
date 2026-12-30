"""按合规预审单类型确定工具与证据来源的适用范围。"""

from collections.abc import Iterable

from wings.intake_and_guard import (
    CompliancePostGuardInput,
    CompliancePostGuardResult,
    evaluate_compliance_post_guardrail,
)
from wings.shared import (
    AllowedEvidenceItem,
    ComplianceReviewType,
    EvidenceCitation,
    EvidenceSourceType,
)

_TOOL_TAGS = {
    ComplianceReviewType.JOB_POSTING: frozenset({"compliance_text_review"}),
    ComplianceReviewType.MANAGEMENT_SCRIPT: frozenset({"compliance_text_review"}),
    ComplianceReviewType.SETTLEMENT_BATCH: frozenset({"compliance_review"}),
}
_BATCH_ONLY_EVIDENCE = frozenset(
    {
        EvidenceSourceType.SETTLEMENT_BATCH,
        EvidenceSourceType.CLIENT_EMPLOYEE_DIRECTORY,
        EvidenceSourceType.LEDGER_ADJUSTMENT,
    }
)


def compliance_tool_tags(review_type: ComplianceReviewType) -> frozenset[str]:
    """返回该类合规预审单使用的只读工具标签。"""
    return _TOOL_TAGS[review_type]


def filter_applicable_evidence[EvidenceT: (AllowedEvidenceItem, EvidenceCitation)](
    review_type: ComplianceReviewType, evidence: Iterable[EvidenceT]
) -> list[EvidenceT]:
    """筛出适用的证据来源，保留证据顺序、内容和原核验状态。"""
    return [
        item
        for item in evidence
        if review_type == ComplianceReviewType.SETTLEMENT_BATCH
        or item.source_type not in _BATCH_ONLY_EVIDENCE
    ]


def evaluate_compliance_review_guardrail(
    data: CompliancePostGuardInput,
) -> CompliancePostGuardResult:
    """用适用的预筛和工具证据核验模型提交的全部证据引证。"""
    prescreen = data.prescreen.model_copy(
        update={
            "preinjected_evidence": filter_applicable_evidence(
                data.review_type, data.prescreen.preinjected_evidence
            )
        }
    )
    return evaluate_compliance_post_guardrail(
        data.model_copy(
            update={
                "prescreen": prescreen,
                "allowed_evidence_index": filter_applicable_evidence(
                    data.review_type, data.allowed_evidence_index
                ),
            }
        )
    )
