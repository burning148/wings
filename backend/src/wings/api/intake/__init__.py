"""WorkItem intake HTTP routers (thin API boundary, ADR-0008)."""

from wings.api.routes.events import build_events_router

__all__ = ["build_events_router"]
