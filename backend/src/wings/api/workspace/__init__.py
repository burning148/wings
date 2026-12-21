"""生产环境内部员工工作空间 HTTP 路由（薄 API 边界，ADR-0008）。"""

from wings.api.routes.auth import build_auth_router
from wings.api.routes.copilot import build_copilot_router
from wings.api.routes.workspace import build_workspace_router

__all__ = [
    "build_auth_router",
    "build_copilot_router",
    "build_workspace_router",
]
