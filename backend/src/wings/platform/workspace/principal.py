"""Authenticated internal StaffAccount principal value object (ADR-0008)."""

from __future__ import annotations

from dataclasses import dataclass

from wings.shared import ActorRole


@dataclass(frozen=True)
class StaffPrincipal:
    """Authenticated internal StaffAccount resolved from PostgreSQL."""

    id: str
    email: str
    phone: str | None
    display_name: str
    role: ActorRole
