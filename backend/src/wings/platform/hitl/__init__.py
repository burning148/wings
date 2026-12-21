"""平台 HITL ORM 模型、处置事项（WorkItem）注册表与审批服务导出入口（ADR-0008）。"""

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
