"""Platform HITL ORM models, WorkItem registry, and approval service exports (ADR-0008)."""

from wings.platform.hitl.models import ApprovalRequest, DispositionPlan
from wings.platform.hitl.service import (
    ApprovalActionRequest,
    ApprovalActionResponse,
    HitlApprovalService,
    ReopenAmendRequest,
    ReopenAmendResponse,
    TakeoverReplyRequest,
    TakeoverReplyResponse,
)
from wings.platform.hitl.work_item import (
    WorkItemHandle,
    WorkItemPlugin,
    WorkItemRegistry,
    WorkItemSummaryProjection,
    WorkItemType,
)

__all__ = [
    "ApprovalActionRequest",
    "ApprovalActionResponse",
    "ApprovalRequest",
    "DispositionPlan",
    "HitlApprovalService",
    "ReopenAmendRequest",
    "ReopenAmendResponse",
    "TakeoverReplyRequest",
    "TakeoverReplyResponse",
    "WorkItemHandle",
    "WorkItemPlugin",
    "WorkItemRegistry",
    "WorkItemSummaryProjection",
    "WorkItemType",
]
