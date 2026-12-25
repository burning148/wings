"""轻量级员工账号（StaffAccount）登录、个人资料、自主改密与登出 HTTP 路由（零 SQL）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from wings.api.auth import (
    SESSION_COOKIE_NAME,
    create_session_token,
    extract_session_token,
    parse_session_token,
)
from wings.api.config import AppSettings
from wings.api.rate_limit import extract_client_ip
from wings.platform.rate_limit import RateLimiter
from wings.platform.workspace import StaffAuthService, StaffPrincipal


class StaffLoginRequest(BaseModel):
    """邮箱或手机号 + 密码登录请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    account: str = Field(..., min_length=1, max_length=128)
    password: str = Field(..., min_length=1, max_length=256)


class StaffChangePasswordRequest(BaseModel):
    """已认证员工自主修改密码请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=8, max_length=256)


class DataScopeSummaryResponse(BaseModel):
    """员工账号级数据域范围（DataScope）摘要。"""

    model_config = ConfigDict(extra="forbid")

    is_all: bool
    client_ids: list[str]
    site_ids: list[str]


class StaffProfileResponse(BaseModel):
    """已认证的内部员工资料（含多角色、生效权限码、数据域摘要与强制改密标记）。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    email: str
    phone: str | None
    display_name: str
    role: str
    roles: list[str]
    permissions: list[str]
    data_scope: DataScopeSummaryResponse
    must_change_password: bool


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
        role=staff.display_role_code,
        roles=list(staff.roles),
        permissions=sorted(staff.permissions),
        data_scope=DataScopeSummaryResponse(
            is_all=staff.data_scope.is_all,
            client_ids=sorted(staff.data_scope.client_ids),
            site_ids=sorted(staff.data_scope.site_ids),
        ),
        must_change_password=staff.must_change_password,
    )


def _issue_session_cookie(
    response: Response,
    *,
    staff: StaffPrincipal,
    settings: AppSettings,
) -> None:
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


def build_auth_router(
    *,
    settings: AppSettings,
    get_auth_service: Callable[[], StaffAuthService],
    require_staff: Callable[[Request], Awaitable[StaffPrincipal]],
    get_optional_staff: Callable[[Request], Awaitable[StaffPrincipal | None]] | None = None,
    get_rate_limiter: Callable[[], RateLimiter] | None = None,
) -> APIRouter:
    """创建员工账号（StaffAccount）会话登录、资料查询、自主改密与登出路由。"""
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
        _issue_session_cookie(response, staff=staff, settings=settings)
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
        "/change-password",
        response_model=StaffProfileResponse,
        operation_id="changeStaffPassword",
        summary="Change password for the authenticated StaffAccount and reissue session cookie",
    )
    async def change_staff_password(
        payload: StaffChangePasswordRequest,
        response: Response,
        staff: StaffPrincipal = Depends(require_staff),
    ) -> StaffProfileResponse:
        updated = await get_auth_service().change_password(
            staff_id=staff.id,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )
        _issue_session_cookie(response, staff=updated, settings=settings)
        return _to_profile_response(updated)

    @router.post(
        "/logout",
        response_model=StaffLogoutResponse,
        operation_id="logoutStaffAccount",
        summary="Clear StaffAccount session cookie",
    )
    async def logout_staff_account(
        request: Request,
        response: Response,
    ) -> StaffLogoutResponse:
        # 解析当前有效会话并递增 auth_version，确保已复制令牌同步失效
        staff: StaffPrincipal | None = None
        if get_optional_staff is not None:
            staff = await get_optional_staff(request)
        else:
            raw_token = extract_session_token(request)
            if raw_token is not None:
                claims = parse_session_token(
                    raw_token,
                    secret=settings.effective_session_secret,
                )
                if claims is not None:
                    staff = await get_auth_service().get_active_staff(
                        str(claims["sub"]),
                        expected_auth_version=int(claims["av"]),
                    )
        if staff is not None:
            await get_auth_service().revoke_sessions(staff_id=staff.id)
        response.delete_cookie(
            key=SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="lax",
            secure=settings.app_env != "local",
        )
        return StaffLogoutResponse(ok=True)

    return router
