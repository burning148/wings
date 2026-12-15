"""StaffAccount login, profile, and logout HTTP routes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.api.auth import (
    SESSION_COOKIE_NAME,
    AuthenticatedStaff,
    create_session_token,
)
from wings.api.config import AppSettings
from wings.domain_ledger import StaffAccount, verify_password
from wings.shared import ActorRole


class StaffLoginRequest(BaseModel):
    """Email or phone + password login payload."""

    model_config = ConfigDict(extra="forbid")

    account: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class StaffProfileResponse(BaseModel):
    """Authenticated internal staff profile (role determined strictly by server)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    email: str
    phone: str | None
    display_name: str
    role: ActorRole


class StaffLogoutResponse(BaseModel):
    """Logout confirmation payload."""

    model_config = ConfigDict(extra="forbid")

    ok: bool = True


def _to_profile_response(staff: AuthenticatedStaff) -> StaffProfileResponse:
    return StaffProfileResponse(
        id=staff.id,
        email=staff.email,
        phone=staff.phone,
        display_name=staff.display_name,
        role=staff.role,
    )


def build_auth_router(
    *,
    settings: AppSettings,
    get_session_factory: Callable[[], async_sessionmaker[AsyncSession]],
    require_staff: Callable[[Request], Awaitable[AuthenticatedStaff]],
) -> APIRouter:
    """Create StaffAccount session login, current-user, and logout endpoints."""
    router = APIRouter(prefix="/api/v1/auth", tags=["auth"])

    @router.post(
        "/login",
        response_model=StaffProfileResponse,
        operation_id="loginStaffAccount",
        summary=(
            "Authenticate a StaffAccount by email/phone + password "
            "and issue HttpOnly session cookie"
        ),
    )
    async def login_staff_account(
        payload: StaffLoginRequest,
        response: Response,
    ) -> StaffProfileResponse:
        normalized = payload.account.strip()
        lowered = normalized.lower()
        factory = get_session_factory()
        async with factory() as session:
            row = await session.scalar(
                select(StaffAccount).where(
                    or_(
                        func.lower(StaffAccount.email) == lowered,
                        StaffAccount.phone == normalized,
                    )
                )
            )

        if (
            row is None
            or not row.is_active
            or not verify_password(payload.password, row.password_hash)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="账号或密码错误",
            )

        staff = AuthenticatedStaff(
            id=row.id,
            email=row.email,
            phone=row.phone,
            display_name=row.display_name,
            role=ActorRole(row.role),
        )
        token = create_session_token(
            staff,
            secret=settings.effective_session_secret,
            ttl_hours=settings.session_ttl_hours,
        )
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            max_age=settings.session_ttl_hours * 3600,
            httponly=True,
            samesite="lax",
            secure=settings.app_env != "local",
            path="/",
        )
        return _to_profile_response(staff)

    @router.get(
        "/me",
        response_model=StaffProfileResponse,
        operation_id="getCurrentStaffAccount",
        summary="Return the currently authenticated StaffAccount or 401",
    )
    async def get_current_staff_account(
        staff: AuthenticatedStaff = Depends(require_staff),
    ) -> StaffProfileResponse:
        return _to_profile_response(staff)

    @router.post(
        "/logout",
        response_model=StaffLogoutResponse,
        operation_id="logoutStaffAccount",
        summary="Clear StaffAccount session cookie",
    )
    async def logout_staff_account(response: Response) -> StaffLogoutResponse:
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="lax",
        )
        return StaffLogoutResponse(ok=True)

    return router
