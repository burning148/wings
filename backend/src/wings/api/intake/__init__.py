"""处置事项（WorkItem）接入 HTTP 路由（薄 API 边界，ADR-0008）。"""

from wings.api.routes.events import build_events_router

__all__ = ["build_events_router"]
