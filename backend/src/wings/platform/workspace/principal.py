"""已认证的内部员工账号（StaffAccount）主体值对象（ADR-0008）。"""

from __future__ import annotations

from dataclasses import dataclass

from wings.shared import ActorRole


@dataclass(frozen=True)
class StaffPrincipal:
    """从 PostgreSQL 解析出的已认证内部员工账号（StaffAccount）。"""

    id: str
    email: str
    phone: str | None
    display_name: str
    role: ActorRole
