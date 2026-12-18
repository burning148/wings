"""Production staff workspace HTTP routers (thin API boundary, ADR-0008)."""

from wings.api.routes.auth import build_auth_router
from wings.api.routes.copilot import build_copilot_router
from wings.api.routes.workspace import build_workspace_router

__all__ = [
    "build_auth_router",
    "build_copilot_router",
    "build_workspace_router",
]
