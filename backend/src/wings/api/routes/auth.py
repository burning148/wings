"""轻量级员工账号（StaffAccount）登录、个人资料与登出 HTTP 路由（零 SQL）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from wings.api.auth import SESSION_COOKIE_NAME, create_session_token
from wings.api.config import AppSettings
from wings.api.rate_limit import extract_client_ip
from wings.platform.rate_limit import RateLimiter
from wings.platform.workspace import StaffAuthService, StaffPrincipal
from wings.shared import ActorRole


class StaffLoginRequest(BaseModel):
    """邮箱或手机号 + 密码登录请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    account: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class StaffProfileResponse(BaseModel):
    """已认证的内部员工资料（角色严格由服务端决定）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    email: str
    phone: str | None
    display_name: str
    role: ActorRole


class StaffLogoutResponse(BaseModel):
    """登出确认响应载荷。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool = True


def _to_profile_response(staff: StaffPrincipal) -> StaffProfileResponse:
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
    get_auth_service: Callable[[], StaffAuthService],
    require_staff: Callable[[Request], Awaitable[StaffPrincipal]],
    get_rate_limiter: Callable[[], RateLimiter] | None = None,
) -> APIRouter:
    """创建员工账号（StaffAccount）会话登录、当前用户与登出接口路由。"""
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
        request: Request,
        response: Response,
    ) -> StaffProfileResponse:
        if get_rate_limiter is not None:
            client_ip = extract_client_ip(
                request,
                trust_proxy_headers=settings.rate_limit_trust_proxy_headers,
            )
            await get_rate_limiter().enforce_login(
                client_ip=client_ip,
                account=payload.account,
            )
        staff = await get_auth_service().authenticate(
            account=payload.account,
            password=payload.password,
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
        staff: StaffPrincipal = Depends(require_staff),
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
